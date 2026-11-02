# DETOUR AI 운영 컨테이너(Railway/Render 등). Playwright 버전과 이미지 태그를 맞춘다(requirements.txt).
# 실행 기록·DB는 /app/data에 쌓이므로 호스팅 쪽에서 이 경로에 영구 볼륨을 붙인다.
FROM mcr.microsoft.com/playwright/python:v1.63.0-noble

WORKDIR /app
ENV PYTHONUNBUFFERED=1 PYTHONIOENCODING=utf-8 \
    DETOUR_HOST=0.0.0.0 DETOUR_ENV=production DETOUR_AUTH=on \
    DETOUR_TRUST_PROXY=1 DETOUR_COOKIE_SECURE=1

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt && python -m playwright install chromium

COPY . .

# 호스팅이 주는 $PORT로 띄운다(없으면 8000).
CMD ["sh", "-c", "DETOUR_PORT=${PORT:-8000} python -m src.serve"]
