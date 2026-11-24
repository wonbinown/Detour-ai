"""운영 설정·보안 헤더·시작 전 점검(D-039). docs/DEPLOYMENT.md

환경 변수
- DETOUR_ENV=production   운영 모드. 시작 전 점검이 하나라도 실패하면 서버를 띄우지 않는다.
- DETOUR_AUTH=on          로그인 모드(운영에서는 필수).
- DETOUR_SECRET_KEY       세션 서명 키. 운영에서는 32자 이상.
- DETOUR_COOKIE_SECURE=1  HTTPS에서만 세션 쿠키를 보낸다(운영 기본 켜짐, 0으로 끌 수 있음).
- DETOUR_TRUST_PROXY=1    리버스 프록시(X-Forwarded-Proto/Host)를 믿는다. 프록시 뒤에서만 켠다.
- DETOUR_PLATFORM_ADMINS / DETOUR_LOCAL_OPERATORS  관리자·운영자 이메일(쉼표).
- DETOUR_HOST / DETOUR_PORT / DETOUR_THREADS  waitress 바인딩(기본 127.0.0.1:8000, 8스레드).
"""

from __future__ import annotations

import hashlib
import os
import sqlite3
from datetime import timedelta
from functools import lru_cache
from pathlib import Path

from werkzeug.security import safe_join

# Google AdSense: 광고 스크립트·광고 틀(iframe)·광고 이미지·측정 요청이 Google 도메인에서 온다
_ADS = "https://*.googlesyndication.com https://*.doubleclick.net https://*.google.com https://*.gstatic.com https://*.adtrafficquality.google"
# img-src blob: — 60초 챌린지 플레이가 미리 받은 저장 화면을 메모리(blob)에서 보여 준다(화면 전환 중 다시 받지 않게, D-067)
CSP = ("default-src 'self'; img-src 'self' data: blob: https:; style-src 'self' 'unsafe-inline'; "
       f"script-src 'self' 'unsafe-inline' {_ADS}; connect-src 'self' {_ADS}; frame-src {_ADS}; "
       "font-src 'self'; frame-ancestors 'none'; base-uri 'self'; form-action 'self'")


def production() -> bool:
    return os.environ.get("DETOUR_ENV", "development").strip().lower() == "production"


def cookie_secure() -> bool:
    default = "1" if production() else "0"
    return os.environ.get("DETOUR_COOKIE_SECURE", default).strip() in ("1", "true", "yes", "on")


# 정적 파일 캐시(gstack 감사 2026-11-16, docs/audits/gstack/04-lighthouse-report.md). 예전에는 Flask 기본값(no-cache)이라
# 방문할 때마다 함수가 정적 파일을 다시 확인했고 Vercel CDN에도 남지 않았다.
# - 템플릿이 url_for('static')로 만든 주소에는 내용 해시(?v=)가 붙는다 → 파일이 바뀌면 주소도 바뀌므로 1년 캐시해도 옛 파일을 쓰지 않는다.
# - CSS가 상대 경로로 부르는 글꼴처럼 ?v=가 없는 주소는 하루만 캐시한다.
# - s-maxage는 Vercel CDN용(함수 응답은 max-age만으로는 CDN에 남지 않는다). 쿠키를 심는 응답은 CDN에 올리지 않는다:
#   다른 방문자에게 같은 익명 공간 쿠키가 가면 안 된다.
STATIC_CACHE_VERSIONED = "public, max-age=31536000, s-maxage=31536000, immutable"
STATIC_CACHE_PLAIN = "public, max-age=86400, s-maxage=86400"
STATIC_CACHE_NO_CDN = "public, max-age=86400"


@lru_cache(maxsize=1024)
def _file_digest(path: str, mtime_ns: int, size: int) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()[:12]


def static_version(static_folder: str, filename: str) -> str | None:
    """정적 파일 내용의 짧은 해시(없는 파일·폴더 밖 경로는 None). 수정 시각·크기가 같으면 다시 읽지 않는다."""
    path = safe_join(static_folder, filename)
    if not path:
        return None
    try:
        st = os.stat(path)
    except OSError:
        return None
    return _file_digest(path, st.st_mtime_ns, st.st_size)


def apply(app) -> None:
    """앱 설정과 응답 보안 헤더. 로컬·운영 모두 같은 헤더를 쓴다(로컬에서 먼저 깨지는 것을 보도록)."""
    from flask import request
    app.config.update(
        PERMANENT_SESSION_LIFETIME=timedelta(hours=12),
        SESSION_COOKIE_HTTPONLY=True, SESSION_COOKIE_SAMESITE="Lax", SESSION_COOKIE_SECURE=cookie_secure(),
        MAX_CONTENT_LENGTH=1024 * 1024,  # 폼만 받는다(파일 업로드 없음)
    )
    if os.environ.get("DETOUR_TRUST_PROXY", "0").strip() in ("1", "true", "yes", "on"):
        from werkzeug.middleware.proxy_fix import ProxyFix
        app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1)

    @app.after_request
    def _security_headers(resp):
        resp.headers.setdefault("Content-Security-Policy", CSP)
        resp.headers.setdefault("X-Content-Type-Options", "nosniff")
        resp.headers.setdefault("X-Frame-Options", "DENY")
        resp.headers.setdefault("Referrer-Policy", "same-origin")
        resp.headers.setdefault("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
        if cookie_secure():
            resp.headers.setdefault("Strict-Transport-Security", "max-age=31536000")
        if request.endpoint == "static" and resp.status_code in (200, 304):
            if "Set-Cookie" in resp.headers:
                resp.headers["Cache-Control"] = STATIC_CACHE_NO_CDN
            elif request.args.get("v"):
                resp.headers["Cache-Control"] = STATIC_CACHE_VERSIONED
            else:
                resp.headers["Cache-Control"] = STATIC_CACHE_PLAIN
        return resp

    @app.url_defaults
    def _static_cache_bust(endpoint, values):
        if endpoint == "static" and "v" not in values and values.get("filename") and app.static_folder:
            v = static_version(app.static_folder, values["filename"])
            if v:
                values["v"] = v


def check(project_root: Path) -> list:
    """시작 전 점검. 문제 문장 목록(비면 통과). 운영 모드에서만 엄격한 항목을 본다."""
    problems = []
    data = Path(project_root) / "data"
    try:
        data.mkdir(parents=True, exist_ok=True)
        probe = data / ".write_probe"
        probe.write_text("ok", encoding="utf-8")
        probe.unlink()
    except OSError as e:
        problems.append(f"data 폴더에 쓸 수 없습니다: {e}")
    try:
        from . import platform_db
        conn = platform_db.connect(project_root)
        try:
            if conn.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                problems.append("data/detour.db 무결성 검사에 실패했습니다. 백업에서 복원하세요(tools/db_backup.py).")
        finally:
            conn.close()
    except sqlite3.Error as e:
        problems.append(f"DB를 열 수 없습니다: {e}")
    if production():
        if os.environ.get("DETOUR_AUTH", "off").strip().lower() not in ("on", "1", "true", "yes"):
            problems.append("운영 모드에는 DETOUR_AUTH=on이 필요합니다.")
        if len(os.environ.get("DETOUR_SECRET_KEY", "")) < 32:
            problems.append("운영 모드에는 32자 이상의 DETOUR_SECRET_KEY가 필요합니다.")
        if not os.environ.get("DETOUR_PLATFORM_ADMINS", "").strip():
            problems.append("DETOUR_PLATFORM_ADMINS(사이트·제공 검토 관리자)를 한 명 이상 정해 주세요.")
        if not cookie_secure():
            problems.append("운영 모드에서 DETOUR_COOKIE_SECURE=0입니다. HTTPS 앞단 없이 공개하지 마세요.")
        if os.environ.get("DETOUR_LLM_PROVIDER", "").strip().lower() == "fake":
            problems.append("운영 모드에서 DETOUR_LLM_PROVIDER=fake입니다(가짜 결과).")
    return problems
