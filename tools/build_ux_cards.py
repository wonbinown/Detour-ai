"""UX 평가 카드 v0.1 만들기 — DETOUR_UX_Knowledge_RAG_v01 corpus(zip)에서 공식 원문을 그대로 옮긴다(D-043).

실행: .venv\\Scripts\\python.exe tools\\build_ux_cards.py
출력: src/knowledge/ux_cards_v01.json (서비스가 읽는 읽기 전용 파일. data/·knowledge_rag/는 배포 번들에 없다)

- 원문(excerpts)은 corpus parent의 raw_text 안에 글자 그대로 있어야 한다. 없으면 실패한다(지어낸 인용 금지).
- 출처·버전·URL·라이선스 고지·원문 해시는 corpus 메타데이터에서 가져온다. 손으로 쓰지 않는다.
- 적용 조건·필요 증거·예외·개선 권고·한국어 요약은 DETOUR가 쓴 해석이며 카드에 그렇게 표시한다.
- 검색 색인은 카드가 쓰는 corpus child(raw_text + section_title + derived_tags + topics)와 카드 별칭이다.
"""
from __future__ import annotations

import hashlib
import json
import re
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CORPUS_ZIP = ROOT / "data" / "DETOUR_UX_Knowledge_RAG_v01_minimum_corpus.zip"
CORPUS_DIR = "DETOUR_UX_Knowledge_RAG_v01_minimum_corpus/"
OUT = ROOT / "src" / "knowledge" / "ux_cards_v01.json"

# finding 코드는 src/result_view.py build_findings의 code와 같다.
SPEC = [
    {
        "card_id": "COGA-4.2.5-CLEAR-CONTROLS", "parent_id": "S07-P-4.2.5", "title_ko": "누를 수 있는 요소와 그 쓰임을 분명히",
        "excerpts": ["Use a clear and recognizable design for controls. Make it clear what elements are controls and how to use them.",
                     "Ensuring items that are not clickable do not look like links or controls."],
        "summary_ko": "누를 수 있는 요소는 알아보기 쉬운 모양이어야 하고, 누를 수 없는 것은 링크·버튼처럼 보이면 안 된다.",
        "applies_to": ["no_change", "repeat"],
        "applies_when_ko": "클릭한 요소가 누를 수 있는 것처럼 보였는데 누른 뒤 화면이 바뀌지 않았거나, 같은 요소를 다시 눌렀다.",
        "required_evidence": ["interaction_trace", "step_screens", "change_check", "element_text"],
        "exceptions_ko": ["요소가 실제로 동작했지만 이 서비스가 비교하지 않는 부분(본문 글·이미지·스크롤 위치)만 바뀌었을 수 있다.",
                          "기다린 시간 뒤에 바뀌었을 수 있다."],
        "recommendation_ko": "그 요소가 동작한다면 누른 결과가 화면에 바로 보이게 하고, 동작하지 않는다면 링크·버튼처럼 보이지 않게 바꾼다.",
        "terms": ["클릭 반응 없음", "누를 수 있는 요소", "recognizable controls", "clickable", "control purpose", "no feedback"],
    },
    {
        "card_id": "COGA-4.2.4-EACH-STEP-CLEAR", "parent_id": "S07-P-4.2.4", "title_ko": "지금 어디에 있는지, 다음 단계가 무엇인지 분명히",
        "excerpts": ["Provide breadcrumbs, a “how I got here” button, or heading to help the user orientate themselves inside a site or task."],
        "summary_ko": "이동 경로(breadcrumb)·제목 등으로 사이트나 과제 안에서 현재 위치를 알 수 있게 한다.",
        "applies_to": ["repeat"],
        "applies_when_ko": "같은 요소를 연속으로 다시 골랐다. 지금 위치나 다음에 할 일이 화면에서 드러나지 않았을 가능성이 있다.",
        "required_evidence": ["interaction_trace", "step_screens", "orientation_cues"],
        "exceptions_ko": ["에이전트가 화면을 잘못 읽어 반복했을 수 있다(사람에게 같은 문제가 있는지는 모름)."],
        "recommendation_ko": "반복된 요소를 누른 뒤의 화면에 현재 위치(제목·이동 경로)와 다음 행동이 보이는지 확인하고, 없다면 추가한다.",
        "terms": ["반복", "같은 행동", "현재 위치", "breadcrumb", "orientation", "where am I", "step progress"],
    },
    {
        "card_id": "COGA-4.3.2-SITE-HIERARCHY", "parent_id": "S07-P-4.3.2", "title_ko": "사이트 구조와 메뉴를 이해하고 따라가기 쉽게",
        "excerpts": ["Make it easy to understand and use the site hierarchy and the menu structure.",
                     "Users should guess correctly, the first time, where to find sub menu items."],
        "summary_ko": "사이트 구조와 메뉴 구성이 이해하기 쉬워야 하며, 사용자가 하위 메뉴의 위치를 처음에 맞게 추측할 수 있어야 한다.",
        "applies_to": ["backtrack", "nav_failure"],
        "applies_when_ko": "메뉴를 골라 들어갔다가 이미 지나온 주소로 되돌아왔거나, 목적지로 가는 메뉴를 끝내 찾지 못했다.",
        "required_evidence": ["interaction_trace", "revisit_trace", "step_screens", "menu_structure"],
        "exceptions_ko": ["여러 곳을 비교하려고 일부러 돌아온 것일 수 있다.", "에이전트의 탐색 전략 오류일 수 있다."],
        "recommendation_ko": "되돌아오기 직전에 고른 메뉴의 이름과 그 아래 내용이 맞는지 확인하고, 사용자가 처음에 고를 곳에 하위 메뉴를 둔다.",
        "terms": ["되돌아옴", "재방문", "메뉴 구조", "사이트 구조", "site hierarchy", "menu structure", "go back", "navigation"],
    },
    {
        "card_id": "COGA-4.6.2-SHORT-CRITICAL-PATHS", "parent_id": "S07-P-4.6.2", "title_ko": "핵심 경로를 짧게",
        "excerpts": ["Streamline processes and workflows so that they include only the minimally necessary steps."],
        "summary_ko": "과정과 흐름에는 꼭 필요한 단계만 두고, 선택 단계는 따로 뺀다.",
        "applies_to": ["backtrack"],
        "applies_when_ko": "목적지까지 가는 동안 지나온 곳으로 되돌아오는 우회가 있었다.",
        "required_evidence": ["interaction_trace", "revisit_trace", "reference_path"],
        "exceptions_ko": ["더 짧은 경로가 실제로 있는지는 이 실행만으로 알 수 없다(기준 경로가 없음)."],
        "recommendation_ko": "이 과제의 가장 짧은 경로를 사람이 정해 두고, 에이전트가 거친 우회 단계가 왜 생겼는지 비교한다.",
        "terms": ["우회", "단계 수", "짧은 경로", "critical path", "minimal steps", "detour"],
    },
    {
        "card_id": "COGA-4.3.1-FIND-KEY-TASKS", "parent_id": "S07-P-4.3.1", "title_ko": "중요한 과제와 기능을 찾기 쉽게",
        "excerpts": ["Make important tasks and features on the site stand out and easy to find.",
                     "Including key tasks at a top level of the main navigation."],
        "summary_ko": "중요한 과제·기능은 눈에 띄고 찾기 쉬워야 하며, 주 메뉴의 최상위에 두는 것을 포함한다.",
        "applies_to": ["nav_failure"],
        "applies_when_ko": "실행 오류나 정책 차단 없이, 성공 기준에 맞는 화면에 도달하지 못했다.",
        "required_evidence": ["interaction_trace", "judge_criteria", "step_screens", "human_check"],
        "exceptions_ko": ["에이전트 판단 오류일 수 있다.", "과제가 이 사이트의 주요 과제가 아닐 수 있다."],
        "recommendation_ko": "이 과제가 사이트의 주요 과제라면 첫 화면이나 주 메뉴 최상위에서 바로 보이게 한다.",
        "terms": ["찾지 못함", "목적지", "주요 과제", "findable", "important tasks", "key features", "main navigation"],
    },
    {
        "card_id": "WCAG22-2.4.4-LINK-PURPOSE", "parent_id": "S01-P-sc-2.4.4", "title_ko": "링크 목적(맥락 안)",
        "excerpts": ["The purpose of each link can be determined from the link text alone or from the link text together with its "
                     "programmatically determined link context, except where the purpose of the link would be ambiguous to users in general."],
        "summary_ko": "링크 텍스트만으로, 또는 프로그램으로 결정되는 링크 문맥과 함께 링크의 목적을 알 수 있어야 한다.",
        "applies_to": ["label_unclear"], "element_roles": ["link"],
        "applies_when_ko": "클릭한 요소가 링크이고, 그 이름만으로 목적을 알기 어렵다는 추정이 나왔다.",
        "required_evidence": ["element_text", "element_role", "destination", "link_context", "human_check"],
        "exceptions_ko": ["같은 문장·목록 항목·표 머리글 같은 프로그램으로 결정되는 문맥이 목적을 설명하면 충족될 수 있다.",
                          "일반 사용자에게도 목적이 모호할 수밖에 없는 링크는 예외다."],
        "recommendation_ko": "링크 문맥을 검토한 뒤에도 목적이 불분명하면, 링크 이름에 목적지를 드러내거나 연결된 설명을 붙인다.",
        "terms": ["링크 이름", "링크 목적", "더보기", "link purpose", "link text", "in context"],
    },
    {
        "card_id": "WCAG22-2.4.6-HEADINGS-LABELS", "parent_id": "S01-P-sc-2.4.6", "title_ko": "제목과 레이블",
        "excerpts": ["Headings and labels describe topic or purpose."],
        "summary_ko": "제목과 레이블은 주제나 목적을 설명해야 한다.",
        "applies_to": ["label_unclear"],
        "applies_when_ko": "클릭한 메뉴·버튼의 이름이 과제와 관련된 목적을 설명하지 못한다는 추정이 나왔다.",
        "required_evidence": ["element_text", "element_role", "human_check"],
        "exceptions_ko": ["이 기준은 레이블이 있을 때 그것이 목적을 설명하는지를 본다. 레이블 유무는 다른 기준(3.3.2 등)이다."],
        "recommendation_ko": "사용자가 과제를 말할 때 쓰는 단어로 이름을 바꾸거나 짧은 설명을 붙인다.",
        "terms": ["메뉴 이름", "레이블", "이름 명확성", "headings", "labels", "describe purpose"],
    },
    {
        "card_id": "KRDS-BUTTON-LABEL-VERB", "parent_id": "S19-P-usability", "chunk_ids": ["S19-C-usability-005"],
        "title_ko": "버튼 레이블은 실행될 기능을 예측할 수 있게",
        "excerpts": ["버튼의 텍스트 레이블은 버튼을 통해 실행되는 기능을 예측할 수 있는 명확한 내용을 동사형으로 제공한다."],
        "summary_ko": "버튼 이름은 눌렀을 때 실행되는 기능을 예측할 수 있도록 명확하게, 원칙적으로 동사형으로 쓴다.",
        "applies_to": ["label_unclear"], "element_roles": ["button"],
        "applies_when_ko": "클릭한 요소가 버튼이고, 그 이름만으로 무엇을 하는지 알기 어렵다는 추정이 나왔다.",
        "required_evidence": ["element_text", "element_role", "human_check"],
        "exceptions_ko": ["‘완료’·‘닫기’·‘취소’ 같은 일반 작업이나, 동사형이 오히려 길고 모호해지는 경우는 원문이 예외로 둔다."],
        "recommendation_ko": "버튼 이름을 실행되는 기능을 나타내는 동사형으로 바꾼다(예: ‘신청’ → ‘신청서 작성하기’).",
        "terms": ["버튼 이름", "버튼 레이블", "동사형", "button label"],
    },
    {
        "card_id": "COGA-4.3.4-KEY-ACTIONS-STAND-OUT", "parent_id": "S07-P-4.3.4", "title_ko": "페이지의 가장 중요한 행동·정보를 찾기 쉽게",
        "excerpts": ["Make key content visually stand out. Key content should be visible to users without needing to scroll the page "
                     "or hover over content."],
        "summary_ko": "핵심 내용은 시각적으로 두드러져야 하고, 스크롤이나 마우스 올리기 없이 보여야 한다.",
        "applies_to": ["choice_crowded"],
        "applies_when_ko": "목표로 가는 요소 주변의 보이는 영역에 클릭할 수 있는 요소가 많아 구분이 어렵다는 추정이 나왔다.",
        "required_evidence": ["nearby_controls", "step_screens", "visual_prominence", "human_check"],
        "exceptions_ko": ["선택지가 많다는 사실만으로 사람이 헤맨다고 단정할 수 없다."],
        "recommendation_ko": "이 과제에 중요한 항목을 묶거나 강조해 주변 선택지와 구분하고, 스크롤 없이 보이는 곳에 둔다.",
        "terms": ["선택지 많음", "강조", "주요 행동", "stand out", "key content", "visual hierarchy", "primary action"],
    },
    {
        "card_id": "GOVUK-BUTTON-ONE-DEFAULT", "parent_id": "S12-P-default-buttons", "title_ko": "주 행동 버튼은 한 화면에 하나",
        "excerpts": ["Avoid using multiple default buttons on a single page. Having more than one main call to action reduces their impact, "
                     "and makes it harder for users to know what to do next."],
        "summary_ko": "한 페이지에 주 행동 버튼(default button)을 여러 개 두지 않는다. 주 행동이 여럿이면 다음에 할 일을 알기 어렵다.",
        "applies_to": ["choice_crowded"], "element_roles": ["button"],
        "applies_when_ko": "목표 요소가 버튼이고 주변에 경쟁하는 버튼이 많다는 추정이 나왔다.",
        "required_evidence": ["nearby_controls", "element_role", "button_styles"],
        "exceptions_ko": ["GOV.UK 디자인 시스템 권고이며, 다른 나라·민간 사이트에는 참고 기준이다."],
        "recommendation_ko": "한 화면의 주 행동 버튼을 하나로 줄이고, 나머지는 보조 버튼 모양으로 구분한다.",
        "terms": ["주 버튼", "기본 버튼", "default button", "call to action", "competing actions"],
    },
]

AUTHORITY = {
    "normative_standard": "규범 기준(WCAG 성공 기준)",
    "accessibility_guidance": "접근성 지침(W3C 노트, 규범 아님)",
    "design_recommendation": "디자인 시스템 권고",
}


def _read_jsonl(zf: zipfile.ZipFile, name: str) -> list:
    return [json.loads(line) for line in zf.read(CORPUS_DIR + name).decode("utf-8").splitlines() if line.strip()]


def build() -> dict:
    with zipfile.ZipFile(CORPUS_ZIP) as zf:
        parents = {p["parent_id"]: p for p in _read_jsonl(zf, "knowledge_parents.jsonl")}
        chunks = _read_jsonl(zf, "knowledge_chunks.jsonl")
    zip_sha256 = hashlib.sha256(CORPUS_ZIP.read_bytes()).hexdigest()
    cards = []
    for s in SPEC:
        p = parents[s["parent_id"]]
        for e in s["excerpts"]:
            if e not in p["raw_text"]:
                raise SystemExit(f"{s['card_id']}: 원문에 없는 인용입니다: {e[:60]}")
        ids = s.get("chunk_ids") or [c["chunk_id"] for c in chunks if c["parent_id"] == s["parent_id"]]
        index = [{"chunk_id": c["chunk_id"],
                  "text": " ".join([c["section_title"], " ".join(c.get("derived_tags") or []), " ".join(c.get("topics") or []), c["raw_text"]])}
                 for c in chunks if c["chunk_id"] in ids]
        if len(index) != len(ids):
            raise SystemExit(f"{s['card_id']}: corpus에 없는 chunk가 있습니다")
        level = re.search(r"\(Level (A{1,3})\)", p["raw_text"])
        versioned = p.get("published_version_url") or p["source_url"]
        if "#" not in versioned and p.get("section_anchor"):
            versioned = f"{versioned}#{p['section_anchor']}"
        cards.append({
            "card_id": s["card_id"], "revision": 1, "status": "active",
            "review": "DETOUR v0.1 작성·원문 대조(자동). 사람 전문가 검토 전.",
            "title_ko": s["title_ko"],
            "source": {
                "organization": p["organization"], "document": p["title"], "section": p["section_title"],
                "criterion_id": p.get("criterion_id"), "level": level.group(1) if level else None,
                "version": p.get("document_status"), "url": versioned, "verified_on": p.get("source_verified_on"),
                "authority": p["document_type"], "authority_ko": AUTHORITY[p["document_type"]],
                "is_normative": bool(p.get("is_normative")), "language": p.get("language"),
                "parent_id": p["parent_id"], "source_hash": p.get("source_hash"),
                "attribution": p.get("attribution_notice"),
            },
            "excerpts": s["excerpts"],
            "detour": {  # 아래는 DETOUR의 해석이다(원문 아님)
                "summary_ko": s["summary_ko"], "applies_to": s["applies_to"], "element_roles": s.get("element_roles"),
                "applies_when_ko": s["applies_when_ko"], "required_evidence": s["required_evidence"],
                "exceptions_ko": s["exceptions_ko"], "recommendation_ko": s["recommendation_ko"],
            },
            "index": [{**i, "text": i["text"] + " " + " ".join(s["terms"])} for i in index],
        })
    return {"cards_version": "ux_cards_v0.1", "corpus": "DETOUR_UX_Knowledge_RAG_v01_minimum_corpus",
            "corpus_zip_sha256": zip_sha256, "legal_note": "법적 의무 여부는 판단하지 않는다. 출처 유형(규범 기준/지침/권고)만 구분한다.",
            "cards": cards}


if __name__ == "__main__":
    data = build()
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(data, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print(f"{OUT.relative_to(ROOT)}: 카드 {len(data['cards'])}개, 색인 chunk {sum(len(c['index']) for c in data['cards'])}개")
