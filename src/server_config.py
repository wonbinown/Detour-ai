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

import os
import sqlite3
from datetime import timedelta
from pathlib import Path

# Google AdSense: 광고 스크립트·광고 틀(iframe)·광고 이미지·측정 요청이 Google 도메인에서 온다
_ADS = "https://*.googlesyndication.com https://*.doubleclick.net https://*.google.com https://*.gstatic.com https://*.adtrafficquality.google"
CSP = ("default-src 'self'; img-src 'self' data: https:; style-src 'self' 'unsafe-inline'; "
       f"script-src 'self' 'unsafe-inline' {_ADS}; connect-src 'self' {_ADS}; frame-src {_ADS}; "
       "font-src 'self'; frame-ancestors 'none'; base-uri 'self'; form-action 'self'")


def production() -> bool:
    return os.environ.get("DETOUR_ENV", "development").strip().lower() == "production"


def cookie_secure() -> bool:
    default = "1" if production() else "0"
    return os.environ.get("DETOUR_COOKIE_SECURE", default).strip() in ("1", "true", "yes", "on")


def apply(app) -> None:
    """앱 설정과 응답 보안 헤더. 로컬·운영 모두 같은 헤더를 쓴다(로컬에서 먼저 깨지는 것을 보도록)."""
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
        return resp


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
