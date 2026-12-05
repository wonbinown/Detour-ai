"""규칙 검사용 공식 지침 카드(ux_cards_rules_v0.2) 만들기 — WCAG 2.2 권고안(2024-12-12 날짜 버전) 원문에서 그대로 옮긴다(UXA-02).

실행:
  .venv\\Scripts\\python.exe tools\\build_ux_cards_rules.py --fetch   # W3C에서 원문을 받아 data/sources/wcag22_sections.json을 새로 만든 뒤 카드 생성
  .venv\\Scripts\\python.exe tools\\build_ux_cards_rules.py           # 저장된 원문 발췌로 카드만 다시 생성
출력: src/knowledge/ux_cards_rules_v02.json (서비스가 읽는 읽기 전용 파일)

- 카드는 src/ui_audit.py의 평가 항목(ITEMS)과 카드 ID로 바로 잇는다(검색하지 않는다). 기존 ux_cards_v01.json(BM25, 행동 발견용)은 그대로 둔다.
- 인용(excerpts)은 원문 절의 글자 그대로여야 한다. 없으면 실패한다(지어낸 인용 금지).
- 출처·버전·URL·수준(A/AA/AAA)·원문 해시는 원문에서 가져온다. 손으로 쓰지 않는다.
- 요약·적용 조건·필요 증거·예외·개선 방향은 DETOUR가 쓴 해석이며 카드에 그렇게 표시한다.
- 이용 조건: W3C Document License(https://www.w3.org/copyright/document-license/) — 출처·링크·저작권 고지를 붙이면 인용할 수 있다.
"""
from __future__ import annotations

import hashlib
import html
import json
import re
import sys
import urllib.request
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC_URL = "https://www.w3.org/TR/2024/REC-WCAG22-20241212/"
SECTIONS = ROOT / "data" / "sources" / "wcag22_sections.json"
OUT = ROOT / "src" / "knowledge" / "ux_cards_rules_v02.json"
VERSION = "W3C Recommendation 12 December 2024"
ATTRIBUTION = ("This document includes material copied from Web Content Accessibility Guidelines (WCAG) 2.2, "
               "https://www.w3.org/TR/2024/REC-WCAG22-20241212/. Copyright © 2020-2024 World Wide Web Consortium. "
               "https://www.w3.org/copyright/document-license/")

# card_id, 원문 절 id, 기준 번호, 제목, 인용, 연결 평가 항목, 자동 검사 가능, 요약, 적용 조건, 필요 증거, 예외, 개선 방향
SPEC = [
    {"card_id": "WCAG22-1.1.1-NON-TEXT", "anchor": "non-text-content", "criterion": "1.1.1", "title_ko": "이미지 등 글자가 아닌 콘텐츠의 대체 텍스트",
     "excerpts": ["All non-text content that is presented to the user has a text alternative that serves the equivalent purpose, except for the situations listed below."],
     "items": ["A11Y-IMG-ALT"], "auto": "partial",
     "summary_ko": "이미지처럼 글자가 아닌 콘텐츠에는 같은 목적을 전하는 대체 텍스트가 있어야 한다. 꾸밈용은 보조 기술이 무시할 수 있게 둔다.",
     "applies_when_ko": "자동 검사(axe-core)에서 대체 텍스트가 없는 이미지가 나왔다.",
     "required_evidence": ["axe_result", "element_location", "human_check"],
     "exceptions_ko": ["꾸밈용 이미지는 빈 alt(alt=\"\")가 맞다.", "대체 텍스트가 있어도 내용이 맞는지는 자동으로 판단할 수 없다."],
     "recommendation_ko": "뜻이 있는 이미지에는 이미지가 전하는 내용을 alt로 쓰고, 꾸밈용 이미지는 alt=\"\"로 둔다."},
    {"card_id": "WCAG22-1.3.1-INFO-RELATIONSHIPS", "anchor": "info-and-relationships", "criterion": "1.3.1", "title_ko": "보이는 구조를 코드로도 전달",
     "excerpts": ["Information, structure, and relationships conveyed through presentation can be programmatically determined or are available in text."],
     "items": ["A11Y-STRUCTURE", "A11Y-LABEL"], "auto": "partial",
     "summary_ko": "목록·표·제목·입력칸과 이름의 관계처럼 화면 모양으로 전하는 구조는 코드(HTML)로도 알 수 있어야 한다.",
     "applies_when_ko": "자동 검사에서 목록·표·입력칸 이름 연결 같은 구조 규칙에 어긋나는 요소가 나왔다.",
     "required_evidence": ["axe_result", "element_location", "human_check"],
     "exceptions_ko": ["구조 규칙을 지켜도 읽는 순서가 자연스러운지는 사람이 확인해야 한다."],
     "recommendation_ko": "목록은 ul/ol과 li로, 표 제목은 th로, 입력칸 이름은 label로 연결해 화면의 구조를 코드에도 담는다."},
    {"card_id": "WCAG22-1.4.1-USE-OF-COLOR", "anchor": "use-of-color", "criterion": "1.4.1", "title_ko": "색만으로 정보를 구분하지 않기",
     "excerpts": ["Color is not used as the only visual means of conveying information, indicating an action, prompting a response, or distinguishing a visual element."],
     "items": ["A11Y-LINK-DISTINCT"], "auto": "partial",
     "summary_ko": "색만으로 정보·행동·구분을 전하지 않는다. 문장 속 링크는 밑줄 등 색 말고도 알아볼 단서가 있어야 한다.",
     "applies_when_ko": "자동 검사에서 문장 속 링크가 주변 글자와 색으로만 구분된다는 결과(또는 확인 필요)가 나왔다.",
     "required_evidence": ["axe_result", "element_location", "human_check"],
     "exceptions_ko": ["마우스를 올리거나 초점이 갔을 때 밑줄이 생기는 경우는 사람이 확인해야 한다."],
     "recommendation_ko": "문장 속 링크에 밑줄을 두거나, 주변 글자와 3:1 이상 대비가 나는 색과 함께 초점·마우스 올림 표시를 준다."},
    {"card_id": "WCAG22-1.4.3-CONTRAST", "anchor": "contrast-minimum", "criterion": "1.4.3", "title_ko": "글자와 배경의 명도 대비(최소)",
     "excerpts": ["The visual presentation of text and images of text has a contrast ratio of at least 4.5:1, except for the following:",
                  "Large-scale text and images of large-scale text have a contrast ratio of at least 3:1;",
                  "Text that is part of a logo or brand name has no contrast requirement."],
     "items": ["A11Y-CONTRAST"], "auto": "yes",
     "summary_ko": "글자와 배경의 명도 대비는 4.5:1 이상이어야 한다. 큰 글자는 3:1, 로고·비활성 요소·장식 글자는 기준이 없다.",
     "applies_when_ko": "자동 검사에서 계산된 글자색·배경색 대비가 기준보다 낮은 요소가 나왔다.",
     "required_evidence": ["axe_result", "computed_colors", "font_size", "element_location"],
     "exceptions_ko": ["로고·브랜드 이름의 글자, 비활성 요소, 꾸밈용 글자, 보이지 않는 글자는 기준이 없다.",
                       "배경이 이미지·그라데이션이면 자동 계산이 안 되어 사람이 확인해야 한다."],
     "recommendation_ko": "글자색이나 배경색을 조정해 대비를 4.5:1(큰 글자 3:1) 이상으로 맞춘다. 같은 색 조합을 쓰는 다른 곳도 함께 고친다."},
    {"card_id": "WCAG22-1.4.4-RESIZE-TEXT", "anchor": "resize-text", "criterion": "1.4.4", "title_ko": "글자 200% 확대",
     "excerpts": ["Except for captions and images of text, text can be resized without assistive technology up to 200 percent without loss of content or functionality."],
     "items": ["A11Y-ZOOM"], "auto": "partial",
     "summary_ko": "보조 기술 없이 글자를 200%까지 키워도 내용과 기능을 잃지 않아야 한다. 화면 확대를 막는 설정은 이를 방해한다.",
     "applies_when_ko": "자동 검사에서 meta viewport가 확대를 막는(user-scalable=no, maximum-scale 제한) 설정이 나왔다.",
     "required_evidence": ["axe_result", "meta_viewport"],
     "exceptions_ko": ["일부 브라우저는 이 설정을 무시하지만 모든 사용자에게 그렇지는 않다.", "200% 확대 뒤 내용이 잘리는지는 이 검사에서 확인하지 않았다."],
     "recommendation_ko": "meta viewport에서 user-scalable=no와 maximum-scale 제한을 뺀다."},
    {"card_id": "WCAG22-1.4.8-VISUAL-PRESENTATION", "anchor": "visual-presentation", "criterion": "1.4.8", "title_ko": "글 덩어리의 보이는 모양(AAA)",
     "excerpts": ["Width is no more than 80 characters or glyphs (40 if CJK).",
                  "Line spacing (leading) is at least space-and-a-half within paragraphs, and paragraph spacing is at least 1.5 times larger than the line spacing."],
     "items": ["READ-LINE-LENGTH", "READ-LINE-HEIGHT"], "auto": "partial",
     "summary_ko": "글 덩어리는 한 줄이 80자(한중일 문자는 40자) 이하, 문단 안 줄 간격은 1.5배 이상이 되게 할 방법이 있어야 한다(가장 높은 수준인 AAA).",
     "applies_when_ko": "120자 이상인 문단에서 한 줄 글자 수나 줄 간격을 재었더니 권장 범위를 벗어났다.",
     "required_evidence": ["paragraph_measure", "element_location"],
     "exceptions_ko": ["AAA 기준이라 대부분의 사이트에 요구되지 않는다. 참고 수준이다.",
                       "이 기준은 사용자가 바꿀 '방법'이 있으면 충족한다. 이 검사는 기본 화면만 쟀다."],
     "recommendation_ko": "문단 상자에 max-width를 두어 한 줄을 한글 40자 안팎으로 줄이고, line-height를 1.5 이상으로 둔다."},
    {"card_id": "WCAG22-1.4.10-REFLOW", "anchor": "reflow", "criterion": "1.4.10", "title_ko": "좁은 화면에서 다시 흐르기(가로 스크롤 없이)",
     "excerpts": ["Vertical scrolling content at a width equivalent to 320 CSS pixels;",
                  "Except for parts of the content which require two-dimensional layout for usage or meaning."],
     "items": ["RESP-REFLOW"], "auto": "partial",
     "summary_ko": "세로로 스크롤하는 콘텐츠는 폭 320 CSS px(1280px 화면을 400% 확대한 것과 같음)에서 가로 스크롤 없이 보여야 한다.",
     "applies_when_ko": "창 폭을 320px로 줄였을 때 문서가 창보다 넓어 가로 스크롤이 생겼다.",
     "required_evidence": ["reflow_measure", "element_location", "human_check"],
     "exceptions_ko": ["표·지도·도표·동영상·게임·도구 막대처럼 2차원 배치가 꼭 필요한 부분은 예외다.",
                       "이 검사는 창 폭만 줄였다. 실제 400% 확대·휴대폰 브라우저와 다를 수 있다."],
     "recommendation_ko": "넘치는 요소의 고정 너비를 max-width: 100%와 유연한 배치(flex-wrap, grid)로 바꾼다."},
    {"card_id": "WCAG22-2.1.1-KEYBOARD", "anchor": "keyboard", "criterion": "2.1.1", "title_ko": "키보드로 모든 기능 조작",
     "excerpts": ["All functionality of the content is operable through a keyboard interface without requiring specific timings for individual keystrokes,"],
     "items": ["A11Y-KEYBOARD"], "auto": "partial",
     "summary_ko": "모든 기능을 키보드로 쓸 수 있어야 한다. 스크롤되는 상자에 키보드 초점이 닿지 않으면 키보드 사용자는 안의 내용을 볼 수 없다.",
     "applies_when_ko": "자동 검사에서 키보드 초점이 닿지 않는 스크롤 영역이 나왔다.",
     "required_evidence": ["axe_result", "element_location", "human_check"],
     "exceptions_ko": ["손글씨처럼 움직임 경로가 필요한 기능은 예외다.", "키보드 조작 전체는 이 검사로 확인하지 않았다."],
     "recommendation_ko": "스크롤 상자에 tabindex=\"0\"을 주거나 안에 초점이 갈 수 있는 요소를 둔다."},
    {"card_id": "WCAG22-2.4.1-BYPASS", "anchor": "bypass-blocks", "criterion": "2.4.1", "title_ko": "반복되는 영역 건너뛰기",
     "excerpts": ["A mechanism is available to bypass blocks of content that are repeated on multiple web pages."],
     "items": ["A11Y-BYPASS"], "auto": "partial",
     "summary_ko": "여러 페이지에 반복되는 메뉴 등을 건너뛸 방법(본문 바로가기, 구역 요소 등)이 있어야 한다.",
     "applies_when_ko": "자동 검사에서 본문 바로가기·구역 요소·제목 같은 건너뛰기 수단이 나오지 않았다.",
     "required_evidence": ["axe_result", "human_check"],
     "exceptions_ko": ["main·nav 같은 구역 요소가 있으면 충족으로 볼 수 있다."],
     "recommendation_ko": "맨 앞에 '본문 바로가기' 링크를 두고, 본문을 main 요소로 감싼다."},
    {"card_id": "WCAG22-2.4.2-PAGE-TITLED", "anchor": "page-titled", "criterion": "2.4.2", "title_ko": "페이지 제목",
     "excerpts": ["Web pages have titles that describe topic or purpose."],
     "items": ["A11Y-TITLE"], "auto": "partial",
     "summary_ko": "웹 페이지에는 주제나 목적을 설명하는 제목(<title>)이 있어야 한다.",
     "applies_when_ko": "자동 검사에서 페이지 제목이 없거나 비어 있었다.",
     "required_evidence": ["axe_result", "page_title"],
     "exceptions_ko": ["제목이 있어도 목적을 잘 설명하는지는 사람이 확인해야 한다."],
     "recommendation_ko": "이 페이지가 하는 일과 사이트 이름을 함께 적은 제목을 넣는다(예: 신입생 모집요강 - ○○대학교)."},
    {"card_id": "WCAG22-2.5.8-TARGET-SIZE", "anchor": "target-size-minimum", "criterion": "2.5.8", "title_ko": "누를 곳의 크기(최소)",
     "excerpts": ["The size of the target for pointer inputs is at least 24 by 24 CSS pixels, except when:",
                  "The target is in a sentence or its size is otherwise constrained by the line-height of non-target text;"],
     "items": ["A11Y-TARGET"], "auto": "partial",
     "summary_ko": "마우스·손가락으로 누르는 곳은 24×24 CSS px 이상이어야 한다. 간격이 충분하거나, 같은 기능의 큰 요소가 있거나, 문장 속 링크 등은 예외다.",
     "applies_when_ko": "자동 검사에서 24px보다 작고 이웃과의 간격도 부족한 누를 곳이 나왔다.",
     "required_evidence": ["axe_result", "element_size", "element_location"],
     "exceptions_ko": ["같은 기능을 하는 충분히 큰 요소가 같은 페이지에 있으면 예외다(자동 확인 안 함).",
                       "브라우저 기본 컨트롤, 크기가 꼭 필요한 경우도 예외다."],
     "recommendation_ko": "누를 곳에 padding을 더해 24×24px 이상으로 넓히거나, 이웃한 누를 곳 사이에 간격을 둔다."},
    {"card_id": "WCAG22-3.1.1-LANGUAGE", "anchor": "language-of-page", "criterion": "3.1.1", "title_ko": "페이지 언어",
     "excerpts": ["The default human language of each web page can be programmatically determined."],
     "items": ["A11Y-LANG"], "auto": "partial",
     "summary_ko": "페이지의 기본 언어를 코드(html lang)로 알 수 있어야 한다. 화면 낭독기가 알맞은 발음으로 읽게 된다.",
     "applies_when_ko": "자동 검사에서 html 요소에 lang이 없거나 값이 올바르지 않았다.",
     "required_evidence": ["axe_result"],
     "exceptions_ko": ["lang 값이 실제 본문 언어와 맞는지는 사람이 확인해야 한다."],
     "recommendation_ko": "<html lang=\"ko\">처럼 본문 언어를 지정한다."},
    {"card_id": "WCAG22-3.3.2-LABELS", "anchor": "labels-or-instructions", "criterion": "3.3.2", "title_ko": "입력칸 이름이나 안내",
     "excerpts": ["Labels or instructions are provided when content requires user input."],
     "items": ["A11Y-LABEL"], "auto": "partial",
     "summary_ko": "사용자 입력이 필요한 곳에는 이름(레이블)이나 안내가 있어야 한다.",
     "applies_when_ko": "자동 검사에서 이름이 연결되지 않은 입력칸이 나왔다.",
     "required_evidence": ["axe_result", "element_location", "human_check"],
     "exceptions_ko": ["안내 문구가 충분한지는 사람이 확인해야 한다."],
     "recommendation_ko": "입력칸마다 보이는 이름을 두고 <label for>로 연결한다. placeholder만으로 이름을 대신하지 않는다."},
    {"card_id": "WCAG22-4.1.2-NAME-ROLE-VALUE", "anchor": "name-role-value", "criterion": "4.1.2", "title_ko": "요소의 이름·역할·값",
     "excerpts": ["For all user interface components (including but not limited to: form elements, links and components generated by scripts), the name and role can be programmatically determined;"],
     "items": ["A11Y-NAME", "A11Y-ARIA"], "auto": "partial",
     "summary_ko": "링크·버튼·입력칸 같은 요소는 이름과 역할을 코드로 알 수 있어야 한다. 아이콘만 있는 버튼은 화면 낭독기에서 이름 없이 읽힌다.",
     "applies_when_ko": "자동 검사에서 이름이 없는 버튼·링크, 또는 잘못된 ARIA 속성·역할이 나왔다.",
     "required_evidence": ["axe_result", "element_location", "human_check"],
     "exceptions_ko": ["표준 HTML 요소를 규격대로 쓰면 대개 충족한다.", "이름이 있어도 목적을 잘 설명하는지는 사람이 확인해야 한다."],
     "recommendation_ko": "아이콘 버튼에 aria-label을 넣거나, 같은 일을 하는 기본 HTML 요소(button, a)를 쓴다."},
]

# KRDS(범정부 UI/UX 디자인시스템) — 공공누리 제1유형(출처 표시). 페이지가 스크립트로 그려져 Playwright로 받은 본문 글자와 대조한다.
KRDS_SECTIONS = ROOT / "data" / "sources" / "krds_sections.json"
KRDS_PAGES = {"style_03": "https://www.krds.go.kr/html/site/style/style_03.html",
              "component_10_02": "https://www.krds.go.kr/html/site/component/component_10_02.html"}
KRDS_ATTRIBUTION = ("본 저작물은 행정안전부가 공공누리 제1유형으로 개방한 '범정부 UI/UX 디자인시스템(KRDS)'을 이용하였으며, "
                    "해당 저작물은 KRDS 누리집(https://www.krds.go.kr)에서 무료로 내려받을 수 있습니다.")
KRDS_SPEC = [
    {"card_id": "KRDS-TYPO-BODY-SIZE", "page": "style_03", "section": "타이포그래피 > 기본 사이즈", "title_ko": "본문 글자 크기 16px 이상",
     "excerpts": ["본문 폰트 크기는 모든 사용자가 쉽게 읽을 수 있도록 최소 16px 이상으로 설정한다."],
     "items": ["READ-SMALL-TEXT"], "auto": "yes",
     "summary_ko": "KRDS는 본문 글자를 최소 16px 이상으로 두도록 권고한다(디지털 취약계층 고려).",
     "applies_when_ko": "본문 문단의 대표 글자 크기가 16px보다 작거나, 12px보다 작은 글자가 있다.",
     "required_evidence": ["font_size", "element_location"],
     "exceptions_ko": ["한국 공공 서비스용 디자인 시스템 권고이며, 민간 사이트에는 참고 기준이다.",
                       "날짜·저작권 표기처럼 본문이 아닌 보조 글자는 대상이 아니다.", "같은 px라도 서체에 따라 커 보이는 정도가 다르다(KRDS 설명)."],
     "recommendation_ko": "본문 글자를 16px 이상(Pretendard GOV는 KRDS 기본 17px)으로 두고, 작은 글자는 보조 정보에만 쓴다."},
    {"card_id": "KRDS-TYPO-LINE-HEIGHT", "page": "style_03", "section": "타이포그래피 > 줄 간격", "title_ko": "줄 간격 150% 이상",
     "excerpts": ["줄 간격(line-height)은 가독성과 접근성을 위해 최소 150% 이상으로 설정하여, 시각적 피로를 줄이고 시각장애나 난독증 사용자의 읽기 편의를 높인다."],
     "items": ["READ-LINE-HEIGHT"], "auto": "yes",
     "summary_ko": "KRDS는 줄 간격을 글자 크기의 150% 이상으로 두고, 상대 단위(em, %)를 쓰도록 권고한다.",
     "applies_when_ko": "여러 줄 문단의 줄 간격이 글자 크기의 1.5배보다 좁다.",
     "required_evidence": ["paragraph_measure", "element_location"],
     "exceptions_ko": ["한국 공공 서비스용 디자인 시스템 권고이며, 민간 사이트에는 참고 기준이다.", "제목·한 줄짜리 글자는 대상이 아니다."],
     "recommendation_ko": "본문 문단의 line-height를 1.5 이상으로 둔다(예: line-height: 1.6)."},
    {"card_id": "KRDS-RESIZE-RESPONSIVE", "page": "component_10_02", "section": "화면 크기 조정 > 사용성 가이드라인", "title_ko": "확대에 대비한 반응형 레이아웃",
     "excerpts": ["반응형 레이아웃 사용을 고려한다.",
                  "사용자 에이전트의 확대 기능을 사용하여 화면을 400%까지 확대했을 때, 1920 x 1080 해상도의 모니터를 기준으로 뷰포트 너비가 480px로 줄어들어 모바일 레이아웃으로 전환된다."],
     "items": ["RESP-REFLOW", "RESP-META-VIEWPORT"], "auto": "partial",
     "summary_ko": "KRDS는 화면을 크게 확대하면 뷰포트가 좁아져 모바일 배치로 바뀌므로, 반응형 레이아웃을 쓰도록 권고한다.",
     "applies_when_ko": "좁은 폭에서 가로 스크롤이 생기거나, 휴대폰 화면 설정(meta viewport)이 없다.",
     "required_evidence": ["reflow_measure", "meta_viewport"],
     "exceptions_ko": ["한국 공공 서비스용 디자인 시스템 권고이며, 민간 사이트에는 참고 기준이다.",
                       "모바일 전용 주소로 따로 보내는 사이트는 이 페이지만으로 판단할 수 없다."],
     "recommendation_ko": "고정 너비 배치를 유연한 배치로 바꾸고, meta viewport(width=device-width)를 넣어 좁은 화면 배치를 확인한다."},
]

# 한국형 웹 콘텐츠 접근성 지침 2.2(KS X OT0003:2022) 대응 검사항목. 표준 안에 공식 WCAG 대응표가 없어 DETOUR가 원문을 비교해 붙였다.
# KWCAG 원문은 공공누리 표시가 없어 인용하지 않고 항목 번호·이름만 적는다(조사 2026-12-05, 국립전파연구원 원본 문서).
KWCAG = {
    "1.1.1": [("5.1.1", "적절한 대체 텍스트 제공")], "1.3.1": [("5.3.2", "콘텐츠의 선형구조(일부)"), ("7.3.2", "레이블 제공(일부)")],
    "1.4.1": [("5.4.1", "색에 무관한 콘텐츠 인식")], "1.4.3": [("5.4.3", "텍스트 콘텐츠의 명도 대비")],
    "2.1.1": [("6.1.1", "키보드 사용 보장")], "2.4.1": [("6.4.1", "반복 영역 건너뛰기")], "2.4.2": [("6.4.2", "제목 제공")],
    "2.5.8": [("6.1.3", "조작 가능(관련, 기준 수치가 다름)")], "3.1.1": [("7.1.1", "기본 언어 표시")],
    "3.3.2": [("7.3.2", "레이블 제공")], "4.1.2": [("8.2.1", "웹 애플리케이션 접근성 준수(관련)")],
}
KWCAG_NOTE = "한국형 웹 콘텐츠 접근성 지침 2.2(KS X OT0003:2022) 검사항목. 공식 대응표가 없어 DETOUR가 원문을 비교해 붙인 대응입니다."
KWCAG_DIFF = {"1.4.3": "KWCAG 2.2(5.4.3)는 화면 확대가 가능하도록 구현한 텍스트에 3:1을 허용하는 점이 WCAG와 다릅니다."}

EVIDENCE_KO = {
    "axe_result": "자동 접근성 검사(axe-core) 결과", "computed_colors": "계산된 글자색·배경색", "font_size": "글자 크기·굵기",
    "element_location": "화면 속 요소 위치", "element_size": "요소 크기와 이웃까지 거리", "meta_viewport": "meta viewport 값",
    "paragraph_measure": "문단의 글자 수·줄 수·줄 간격", "reflow_measure": "320px 폭에서의 문서 너비", "page_title": "페이지 제목",
    "human_check": "사람의 확인(맥락·예외)",
}
AUTO_KO = {"yes": "자동 검사 가능", "partial": "일부 자동 검사(예외·맥락은 사람 확인)", "no": "자동 검사 불가"}


def norm(text: str) -> str:
    text = re.sub(r"<[^>]+>", " ", text)
    text = html.unescape(re.sub(r"\s+", " ", text)).strip()
    return re.sub(r"\s+([,.;:)])", r"\1", text)


def fetch() -> dict:
    req = urllib.request.Request(SRC_URL, headers={"User-Agent": "Mozilla/5.0 (compatible; detour-card-builder)"})
    with urllib.request.urlopen(req, timeout=60) as r:  # noqa: S310 — 공식 W3C 주소
        raw = r.read()
    page = raw.decode("utf-8")
    out = {"source_url": SRC_URL, "fetched_on": date.today().isoformat(), "page_sha256": hashlib.sha256(raw).hexdigest(),
           "license": "https://www.w3.org/copyright/document-license/", "sections": {}}
    for s in SPEC:
        m = re.search(r'<section id="%s" class="guideline">(.*?)</section>' % re.escape(s["anchor"]), page, re.S)
        if not m:
            raise SystemExit(f"원문에서 절을 찾지 못했습니다: {s['anchor']}")
        body = re.sub(r'<div class="doclinks">.*?</div>', "", m.group(1), flags=re.S)
        level = re.search(r'class="conformance-level">\(Level (A{1,3})\)', m.group(1))
        out["sections"][s["anchor"]] = {"text": norm(body), "level": level.group(1) if level else None}
    SECTIONS.parent.mkdir(parents=True, exist_ok=True)
    SECTIONS.write_text(json.dumps(out, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    return out


def fetch_krds() -> dict:
    """KRDS 페이지 본문 글자(스크립트로 그려짐)를 Playwright로 받는다. 읽기만 한다."""
    from playwright.sync_api import sync_playwright

    out = {"fetched_on": date.today().isoformat(), "pages": {}}
    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page()
        for key, url in KRDS_PAGES.items():
            page.goto(url, wait_until="load", timeout=60_000)
            page.wait_for_timeout(1500)
            text = page.evaluate("() => document.body.innerText")
            out["pages"][key] = {"url": url, "text": text, "sha256": hashlib.sha256(text.encode("utf-8")).hexdigest()}
        browser.close()
    KRDS_SECTIONS.write_text(json.dumps(out, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    return out


def build(src: dict, krds: dict | None = None) -> dict:
    cards = []
    for s in SPEC:
        sec = src["sections"][s["anchor"]]
        for e in s["excerpts"]:
            if e not in sec["text"]:
                raise SystemExit(f"{s['card_id']}: 원문에 없는 인용입니다: {e[:70]}")
        if f"Success Criterion {s['criterion']} " not in sec["text"]:
            raise SystemExit(f"{s['card_id']}: 기준 번호가 원문 절과 맞지 않습니다")
        cards.append({
            "card_id": s["card_id"], "revision": 1, "status": "active",
            "review": f"DETOUR v0.2 작성·원문 대조(자동, {src['fetched_on']}). 사람 전문가 검토 전.",
            "title_ko": s["title_ko"],
            "source": {
                "organization": "W3C", "document": "Web Content Accessibility Guidelines (WCAG) 2.2",
                "section": f"Success Criterion {s['criterion']}", "criterion_id": s["criterion"], "level": sec["level"],
                "version": VERSION, "url": f"{SRC_URL}#{s['anchor']}", "verified_on": src["fetched_on"],
                "authority": "normative_standard",
                "authority_ko": "규범 기준(WCAG 성공 기준)" if sec["level"] != "AAA" else "규범 기준(WCAG 성공 기준, AAA·권장 수준)",
                "is_normative": True, "language": "en",
                "source_hash": hashlib.sha256(sec["text"].encode("utf-8")).hexdigest(), "page_sha256": src["page_sha256"],
                "attribution": ATTRIBUTION,
            },
            "excerpts": s["excerpts"],
            "detour": {  # 아래는 DETOUR의 해석이다(원문 아님)
                "summary_ko": s["summary_ko"], "items": s["items"], "auto_check": s["auto"], "auto_check_ko": AUTO_KO[s["auto"]],
                "applies_when_ko": s["applies_when_ko"], "required_evidence": s["required_evidence"],
                "required_evidence_ko": [EVIDENCE_KO[k] for k in s["required_evidence"]],
                "exceptions_ko": s["exceptions_ko"] + ([KWCAG_DIFF[s["criterion"]]] if s["criterion"] in KWCAG_DIFF else []),
                "recommendation_ko": s["recommendation_ko"],
                "related_kr": [{"standard": "KWCAG 2.2", "item": i, "name": n} for i, n in KWCAG.get(s["criterion"], [])],
                "related_kr_note": KWCAG_NOTE if s["criterion"] in KWCAG else "",
            },
        })
    for s in KRDS_SPEC if krds else []:
        page = krds["pages"][s["page"]]
        for e in s["excerpts"]:
            if e not in page["text"]:
                raise SystemExit(f"{s['card_id']}: KRDS 원문에 없는 인용입니다: {e[:60]}")
        cards.append({
            "card_id": s["card_id"], "revision": 1, "status": "active",
            "review": f"DETOUR v0.2 작성·원문 대조(자동, {krds['fetched_on']}). 사람 전문가 검토 전.",
            "title_ko": s["title_ko"],
            "source": {
                "organization": "행정안전부 KRDS", "document": "범정부 UI/UX 디자인시스템(KRDS)", "section": s["section"],
                "criterion_id": None, "level": None, "version": "KRDS 누리집 게시본(문서 버전 표기 없음)",
                "url": KRDS_PAGES[s["page"]], "verified_on": krds["fetched_on"], "authority": "design_recommendation",
                "authority_ko": "디자인 시스템 권고(한국 공공 서비스용, 규범 기준 아님)", "is_normative": False, "language": "ko",
                "source_hash": page["sha256"], "attribution": KRDS_ATTRIBUTION,
            },
            "excerpts": s["excerpts"],
            "detour": {
                "summary_ko": s["summary_ko"], "items": s["items"], "auto_check": s["auto"], "auto_check_ko": AUTO_KO[s["auto"]],
                "applies_when_ko": s["applies_when_ko"], "required_evidence": s["required_evidence"],
                "required_evidence_ko": [EVIDENCE_KO[k] for k in s["required_evidence"]],
                "exceptions_ko": s["exceptions_ko"], "recommendation_ko": s["recommendation_ko"],
            },
        })
    return {"cards_version": "ux_cards_rules_v0.2", "source": SRC_URL, "source_fetched_on": src["fetched_on"],
            "page_sha256": src["page_sha256"], "license": src["license"],
            "other_sources": [{"name": "KRDS", "fetched_on": krds["fetched_on"], "license": "공공누리 제1유형(출처 표시)",
                               "license_url": "https://www.krds.go.kr/html/site/utility/utility_06.html"}] if krds else [],
            "legal_note": "법적 의무 여부는 판단하지 않는다. 출처 유형(규범 기준/지침/권고)과 수준(A·AA·AAA)만 구분한다.",
            "cards": cards}


if __name__ == "__main__":
    src = fetch() if "--fetch" in sys.argv else json.loads(SECTIONS.read_text(encoding="utf-8"))
    krds = fetch_krds() if "--fetch" in sys.argv else json.loads(KRDS_SECTIONS.read_text(encoding="utf-8"))
    data = build(src, krds)
    OUT.write_text(json.dumps(data, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print(f"{OUT.relative_to(ROOT)}: 카드 {len(data['cards'])}개 (원문 {src['fetched_on']}, sha256 {src['page_sha256'][:12]}…)")
