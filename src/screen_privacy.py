"""화면·글자 개인정보 가림 정책(D-030 → D-100에서 모든 저장·전송 경로로 넓힘). 스크린샷을 찍는 모든 곳과 AI에 보내는 글자가 이 모듈을 쓴다.

- 스크린샷: 입력칸·텍스트 영역·선택 상자·편집 가능 영역을 회색으로 가린다(값을 담는 요소). 버튼·체크박스처럼 값을 담지 않는
  입력과 화면 본문 글자는 가리지 않는다(공개 첫 화면의 안내 글은 분석 대상이다).
  쓰는 곳: 관찰 첫 화면(observer), 실행 단계 화면(path_executor), 휴대폰 폭 화면(ui_audit), AI 화면 분석에 보내는 이미지(visual_review).
- 글자: 전자우편·전화번호 모양을 '(가림)'으로 바꾼다. 연도 범위(2001-2026) 같은 숫자는 그대로 둔다.
  쓰는 곳: 규칙 검사 근거 글자(ui_audit, 브라우저 안에서 같은 규칙), AI 화면 분석에 보내는 요소 글자(visual_review).
- 입력칸의 값(value)은 어디서도 읽지 않는다(observer·path_executor·ui_audit).
"""
from __future__ import annotations

import os
import re

MASK_SELECTOR = (
    "input:not([type=hidden]):not([type=submit]):not([type=button]):not([type=reset]):not([type=image])"
    ":not([type=checkbox]):not([type=radio]), textarea, select, [contenteditable=''], [contenteditable='true']"
)
MASK_COLOR = "#7A827C"
POLICY = {"version": 2, "masked": "form_fields", "selector": MASK_SELECTOR,
          "applies_to": ["observation", "steps", "mobile", "ai_visual_input"]}

_MAIL = re.compile(r"[\w.+-]+@[\w-]+\.[\w.]+")
_PHONE = re.compile(r"(?:\+\d{1,3}[\s-]?\d{1,4}[\s-]?\d{3,4}[\s-]?\d{4}|\b0\d{1,2}[\s.-]?\d{3,4}[\s.-]?\d{4}\b|\b1[5-9]\d{2}-\d{4}\b)")


def flag_on(name: str) -> bool:
    """D-103: 새 진단 기능은 운영 기본값이 켜짐이다. 환경 변수에 0·false·off·no를 넣으면 끈다(긴급 끄기). Sandbox에도 같은 규칙."""
    v = os.environ.get(name)
    return True if v is None or not v.strip() else v.strip().lower() not in ("0", "false", "off", "no")


def masked_png(page) -> bytes:
    """보이는 영역만, 입력 영역을 가린 PNG."""
    return page.screenshot(full_page=False, mask=[page.locator(MASK_SELECTOR)], mask_color=MASK_COLOR)


def masked_jpeg(page, quality: int = 70) -> bytes:
    """보이는 영역만, 입력 영역을 가린 JPEG(휴대폰 폭 화면처럼 PNG보다 작게 둘 때)."""
    return page.screenshot(full_page=False, type="jpeg", quality=quality, mask=[page.locator(MASK_SELECTOR)], mask_color=MASK_COLOR)


def redact_text(text) -> str:
    """전자우편·전화번호 모양을 가린다."""
    return _PHONE.sub("(가림)", _MAIL.sub("(가림)", str(text or "")))
