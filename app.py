"""Vercel 진입점: Vercel의 Flask 지원은 최상위 app.py의 `app`을 찾는다. 로컬 실행은 그대로 src.web_app / src.serve."""

from src.web_app import app  # noqa: F401
