"""운영 서버 진입점(D-039): 시작 전 점검 → DB 마이그레이션 → waitress(단일 프로세스·다중 스레드).

    .venv\\Scripts\\python -m src.serve

진단 작업 스레드가 웹 프로세스 안에 있으므로 프로세스를 여러 개 띄우지 않는다(gunicorn 다중 워커 금지).
HTTPS는 앞단 리버스 프록시가 맡는다. 자세한 절차: docs/DEPLOYMENT.md
"""

from __future__ import annotations

import os
import sys


def main() -> None:
    from . import platform_db, server_config
    try:
        from .web_app import PROJECT_ROOT, app
    except RuntimeError as e:  # 로그인 모드 서명 키 없음 등(access.ensure_secret)
        raise SystemExit(f"[점검] {e}") from None

    problems = server_config.check(PROJECT_ROOT)
    for p in problems:
        print(f"[점검] {p}", file=sys.stderr)
    if problems and server_config.production():
        raise SystemExit("시작 전 점검에 실패해 서버를 띄우지 않습니다.")
    conn = platform_db.connect(PROJECT_ROOT)  # 마이그레이션 적용
    print(f"DB 스키마 버전 {platform_db.schema_version(conn)}")
    conn.close()

    from waitress import serve
    host = os.environ.get("DETOUR_HOST", "127.0.0.1")
    port = int(os.environ.get("DETOUR_PORT", "8000"))
    threads = int(os.environ.get("DETOUR_THREADS", "8"))
    print(f"DETOUR AI: http://{host}:{port} (환경={'production' if server_config.production() else 'development'}, "
          f"로그인 모드={'켜짐' if os.environ.get('DETOUR_AUTH') else '꺼짐'})")
    # 프록시 헤더는 앱의 ProxyFix(DETOUR_TRUST_PROXY=1)가 한 번만 처리한다
    serve(app, host=host, port=port, threads=threads, ident="DETOUR")


if __name__ == "__main__":
    main()
