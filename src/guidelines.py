"""발견한 점 → 공식 UX 지침 카드 연결(D-043). 지침은 발견을 설명하는 근거층이지 발견을 만드는 엔진이 아니다.

흐름: 발견(code·단계·요소) → BM25 검색(승인 카드의 corpus 원문 색인) → 적용 범위 확인(카드의 applies_to·요소 종류)
     → 필요 증거 대조(이 실행에서 실제로 모은 것 / 모으지 않은 것) → 표시.
- 카드는 src/knowledge/ux_cards_v01.json(tools/build_ux_cards.py가 corpus에서 원문 그대로 만든다)만 쓴다.
- 맞는 카드가 없으면 억지로 붙이지 않고 '관련 지침 없음'과 이유를 낸다.
- 어떤 경우에도 '위반'이라고 쓰지 않는다. 규범 기준(WCAG)은 '검토 대상'까지만 말한다(적합성 검사를 하지 않았다).
- BM25는 knowledge_rag/retrieval_baseline.py와 같은 토크나이저·색인 필드를 쓰고, rank_bm25 0.2.2의 BM25Okapi와
  같은 식이다(k1=1.5, b=0.75, epsilon=0.25). 서비스 번들에 numpy를 넣지 않으려고 식만 옮겼다(일치는 테스트로 확인).
"""
from __future__ import annotations

import json
import math
import re
from collections import Counter
from functools import lru_cache
from pathlib import Path

CARDS_PATH = Path(__file__).resolve().parent / "knowledge" / "ux_cards_v01.json"
TOP_K = 5          # 검색 후보 chunk 수
MAX_CARDS = 2      # 발견 하나에 붙이는 카드 수
_TOKEN_RE = re.compile(r"[a-z0-9]+|[가-힣]+")


def tokenize(text: str) -> list[str]:
    return _TOKEN_RE.findall((text or "").lower())


class BM25Okapi:
    def __init__(self, corpus: list[list[str]], k1: float = 1.5, b: float = 0.75, epsilon: float = 0.25):
        self.k1, self.b = k1, b
        self.doc_freqs = [Counter(d) for d in corpus]
        self.doc_len = [len(d) for d in corpus]
        self.avgdl = sum(self.doc_len) / len(corpus)
        nd = Counter(w for d in corpus for w in set(d))
        self.idf, negative = {}, []
        for word, freq in nd.items():
            self.idf[word] = math.log(len(corpus) - freq + 0.5) - math.log(freq + 0.5)
            if self.idf[word] < 0:
                negative.append(word)
        eps = epsilon * sum(self.idf.values()) / len(self.idf)
        for word in negative:
            self.idf[word] = eps

    def get_scores(self, query: list[str]) -> list[float]:
        scores = [0.0] * len(self.doc_len)
        for q in query:
            idf = self.idf.get(q, 0)
            for i, freqs in enumerate(self.doc_freqs):
                f = freqs.get(q, 0)
                scores[i] += idf * (f * (self.k1 + 1) / (f + self.k1 * (1 - self.b + self.b * self.doc_len[i] / self.avgdl)))
        return scores


@lru_cache(maxsize=1)
def _load():
    data = json.loads(CARDS_PATH.read_text(encoding="utf-8"))
    cards = {c["card_id"]: c for c in data["cards"] if c.get("status") == "active"}
    rows = [(c["card_id"], i["chunk_id"], tokenize(i["text"])) for c in cards.values() for i in c["index"]]
    return data, cards, rows, BM25Okapi([r[2] for r in rows])


# 발견 종류별 검색어(영어 원문과 맞도록 영어 핵심어를 함께 둔다: EXP-002 Q06의 한영 불일치 대책)
FINDING_QUERY = {
    "no_change": "click no observable change clickable controls recognizable not clickable look like links 클릭 반응 없음",
    "repeat": "repeated same action orientation current step breadcrumbs controls 반복 현재 위치",
    "backtrack": "go back revisit site hierarchy menu structure sub menu detour minimal steps 되돌아옴 메뉴 구조 우회",
    "nav_failure": "find important tasks features site hierarchy menu findable main navigation 찾지 못함 목적지",
    "label_unclear": "link purpose link text labels describe purpose button label 이름 명확 버튼 레이블 링크 이름",
    "choice_crowded": "many choices key content stand out primary action default button call to action 선택지 많음 강조",
    "click_failed": "click failed element covered overlay obscured target 클릭 실패 가려짐",
    "new_window": "link opens new window tab popup 새 창 새 탭",
    "popup_overlay": "modal dialog overlay popup obscures content close button accessible name focus 팝업 가림 닫기 버튼 이름",
}
# 맞는 카드가 없을 때 그 이유(지식 자료의 범위를 밝힌다)
NO_CARD_REASON = {
    "click_failed": "가림 관련 기준(WCAG 2.4.11 등)은 현재 지식 자료(v0.1)에 없습니다. 누름 영역 크기 기준(WCAG 2.5.8)은 "
                    "이 실행에서 크기·간격을 재지 않아 연결하지 않았습니다.",
    "new_window": "새 창 안내 지침(GOV.UK Links, WCAG 3.2.5)은 현재 지식 자료(v0.1)에 없습니다.",
}

EVIDENCE_TEXT = {
    "interaction_trace": "단계별 행동·주소 실행 기록",
    "step_screens": "해당 단계의 직전·직후 화면",
    "change_check": "클릭 전후 주소·제목·요소 목록 비교",
    "revisit_trace": "다시 돌아온 주소 기록",
    "element_text": "클릭한 요소의 보이는 이름",
    "element_role": "요소 종류(링크·버튼)",
    "destination": "클릭 뒤 도착한 주소",
    "nearby_controls": "보이는 영역의 클릭 가능한 요소 수",
    "judge_criteria": "독립 판정의 성공 기준 결과",
    # 지금 서비스가 모으지 않는 것
    "link_context": "링크 주변 문맥(같은 문장·목록·제목과의 연결)",
    "menu_structure": "사이트 전체 메뉴 구조(이 실행은 지나간 화면만 봄)",
    "reference_path": "사람이 정한 기준 경로",
    "orientation_cues": "현재 위치 표시(이동 경로·단계 표시) 확인",
    "visual_prominence": "시각적 두드러짐 측정값(지금은 LLM 추정뿐)",
    "button_styles": "버튼 모양(주 버튼·보조 버튼) 구분",
    "human_check": "사람 사용자 관찰 또는 평가자 확인",
}


def _available(finding: dict, run: dict) -> set:
    """이 발견에 대해 이 실행이 실제로 가진 증거."""
    pr = run["path_result"]
    steps = {s.get("step_no"): s for s in pr.get("steps") or []}
    refs = [steps[n] for n in finding.get("steps") or [] if n in steps]
    have = {"interaction_trace"} if steps else set()
    if refs and all(s.get("screenshot_path") for s in refs):
        have.add("step_screens")
    if refs and all(isinstance((s.get("outcome") or {}).get("url_changed"), bool) for s in refs):
        have.add("change_check")
    if finding.get("code") == "backtrack":
        have.add("revisit_trace")
    el = finding.get("element") or {}
    if el.get("text"):
        have.add("element_text")
    if el.get("role"):
        have.add("element_role")
    if any((s.get("outcome") or {}).get("after_url") for s in refs):
        have.add("destination")
    if finding.get("code") == "choice_crowded":
        have.add("nearby_controls")
    if run.get("criteria_checked"):
        have.add("judge_criteria")
    return have


def element_role(el: dict | None) -> str | None:
    if not el:
        return None
    tag, role = (el.get("tag") or "").lower(), (el.get("role") or "").lower()
    if role in ("link", "button"):
        return role
    if tag == "a":
        return "link"
    if tag == "button" or (tag == "input" and el.get("is_submit")):
        return "button"
    return None


def match(finding: dict, run: dict) -> dict | None:
    """발견 하나에 붙일 지침. UX 후보 발견(code가 FINDING_QUERY에 있음)만 대상. 반환 None이면 지침 칸을 그리지 않는다."""
    code = finding.get("code")
    if code not in FINDING_QUERY:
        return None
    data, cards, rows, bm25 = _load()
    el = finding.get("element") or {}
    query = tokenize(" ".join([FINDING_QUERY[code], el.get("text") or ""]))
    scores = bm25.get_scores(query)
    ranked = sorted(range(len(rows)), key=lambda i: -scores[i])[:TOP_K]
    picked, seen = [], set()
    for rank, i in enumerate(ranked, 1):
        card_id = rows[i][0]
        card = cards[card_id]
        if card_id in seen or scores[i] <= 0 or code not in card["detour"]["applies_to"]:
            continue
        roles = card["detour"].get("element_roles")
        if roles and el.get("role") not in roles:
            continue  # 링크용 기준을 버튼에(또는 그 반대로) 붙이지 않는다. 종류를 모르면 붙이지 않는다
        seen.add(card_id)
        picked.append(_render(card, finding, run, rank, scores[i]))
        if len(picked) == MAX_CARDS:
            break
    out = {"cards": picked, "index_version": data["cards_version"], "method": f"BM25 상위 {TOP_K}개 후보 → 적용 범위 확인"}
    if not picked:
        out["none_reason"] = NO_CARD_REASON.get(code, "이 발견에 맞는 지침이 현재 지식 자료(v0.1)에 없습니다.")
    return out


# ── 규칙 검사 항목 → 공식 지침 카드(UXA-02): 기준 번호가 정해진 항목은 검색하지 않고 카드 ID로 바로 잇는다 ──
RULE_CARDS_PATH = Path(__file__).resolve().parent / "knowledge" / "ux_cards_rules_v02.json"


@lru_cache(maxsize=1)
def _rule_cards() -> dict:
    """규칙 검사용 카드(v0.2)와 기존 카드(v0.1)를 ID로 찾는 표. 기존 카드 파일과 BM25 색인은 바꾸지 않는다."""
    out = {}
    try:
        data = json.loads(RULE_CARDS_PATH.read_text(encoding="utf-8"))
        out.update({c["card_id"]: c for c in data["cards"] if c.get("status") == "active"})
    except (OSError, ValueError):
        pass
    out.update({k: v for k, v in _load()[1].items() if k not in out})
    return out


def rule_card(card_id: str) -> dict | None:
    """규칙 검사 항목에 붙일 카드 하나(화면용). 없는 ID면 None(지어내지 않는다)."""
    card = _rule_cards().get(card_id)
    if not card:
        return None
    d, src = card["detour"], card["source"]
    label = ", ".join(filter(None, [
        src["organization"], src["document"],
        f"성공 기준 {src['criterion_id']} (수준 {src['level']})" if src.get("criterion_id") and src.get("level") else src["section"],
    ]))
    if src["is_normative"]:
        caution = ("자동 검사 결과를 이 기준에 연결했을 뿐, WCAG 적합성 평가를 한 것이 아닙니다. 충족·위반은 예외와 맥락을 사람이 확인한 뒤에 판단합니다."
                   if src.get("level") != "AAA" else
                   "AAA는 가장 높은 수준이라 대부분의 사이트에 요구되지 않습니다. 참고로만 연결했습니다.")
    else:
        caution = f"{src['authority_ko']}입니다. 법적 의무 여부는 판단하지 않았습니다."
    return {"card_id": card["card_id"], "title": card["title_ko"], "source_label": label, "url": src["url"], "version": src["version"],
            "verified_on": src["verified_on"], "authority_text": src["authority_ko"], "normative": src["is_normative"],
            "level": src.get("level"), "lang": src["language"], "excerpts": card["excerpts"], "summary": d["summary_ko"],
            "applies_when": d.get("applies_when_ko") or "", "exceptions": d.get("exceptions_ko") or [],
            "recommendation": d.get("recommendation_ko") or "", "auto_check": d.get("auto_check_ko") or "",
            "evidence_needed": d.get("required_evidence_ko") or [], "related_kr": d.get("related_kr") or [],
            "related_kr_note": d.get("related_kr_note") or "", "attribution": src.get("attribution") or "",
            "review": card.get("review") or "", "caution": caution}


def rule_cards(card_ids) -> list:
    return [c for c in (rule_card(i) for i in card_ids or []) if c]


def _render(card: dict, finding: dict, run: dict, rank: int, score: float) -> dict:
    d, src = card["detour"], card["source"]
    have = _available(finding, run)
    req = d["required_evidence"]
    met = [EVIDENCE_TEXT[k] for k in req if k in have]
    missing = [EVIDENCE_TEXT[k] for k in req if k not in have]
    gaps = list(missing)
    if finding.get("basis") == "estimated":
        gaps.append("이 발견은 측정값이 아니라 추정(LLM·규칙)에서 나왔습니다")
    status = "supported" if not gaps else "needs_evidence"
    caution = ("WCAG 적합성 검사를 하지 않았습니다. 이 기준의 충족·위반을 판정하지 않았고, 검토할 기준으로만 연결했습니다."
               if src["is_normative"] else
               f"{src['authority_ko']}입니다. 법적 의무 여부는 판단하지 않았습니다.")
    label = " · ".join(filter(None, [
        src["organization"], src["document"],
        f"성공 기준 {src['criterion_id']} (수준 {src['level']})" if src.get("criterion_id") and src.get("level") else src["section"],
    ]))
    return {
        "card_id": card["card_id"], "title": card["title_ko"], "source_label": label, "section": src["section"],
        "version": src["version"], "url": src["url"], "verified_on": src["verified_on"], "authority": src["authority"],
        "authority_text": src["authority_ko"], "normative": src["is_normative"], "lang": src["language"],
        "excerpts": card["excerpts"], "summary": d["summary_ko"], "attribution": src["attribution"],
        "applies_when": d["applies_when_ko"], "evidence_met": met, "evidence_missing": missing, "gaps": gaps,
        "exceptions": d["exceptions_ko"], "recommendation": d["recommendation_ko"],
        "status": status, "status_text": "적용 근거 확인" if status == "supported" else "관련 지침 · 증거 부족",
        "caution": caution, "rank": rank, "score": round(score, 2),
    }
