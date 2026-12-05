"""UXA-02 규칙 검사용 공식 지침 카드(src/knowledge/ux_cards_rules_v02.json)의 정확성.

- 인용은 저장된 원문(data/sources)에 글자 그대로 있다(지어낸 인용 금지).
- 평가 항목 ↔ 카드 연결이 양쪽에서 같다(관련 없는 지침을 붙이지 않는다).
- 기존 카드(v0.1)와 BM25 검색 결과는 바뀌지 않는다(기존 리포트 호환).
"""
import json
from pathlib import Path

from src import guidelines, ui_audit

ROOT = Path(__file__).resolve().parents[1]
CARDS = json.loads((ROOT / "src" / "knowledge" / "ux_cards_rules_v02.json").read_text(encoding="utf-8"))
WCAG = json.loads((ROOT / "data" / "sources" / "wcag22_sections.json").read_text(encoding="utf-8"))
KRDS = json.loads((ROOT / "data" / "sources" / "krds_sections.json").read_text(encoding="utf-8"))
COGA = json.loads((ROOT / "data" / "sources" / "coga_sections.json").read_text(encoding="utf-8"))
USWDS = json.loads((ROOT / "data" / "sources" / "uswds_sections.json").read_text(encoding="utf-8"))


def test_quotes_are_verbatim_from_saved_sources():
    for c in CARDS["cards"]:
        org = c["source"]["organization"]
        if org == "W3C":
            anchor = c["source"]["url"].split("#")[1]
            text = WCAG["sections"][anchor]["text"]
            assert c["source"]["level"] == WCAG["sections"][anchor]["level"]
        elif "COGA" in org:
            text = COGA["sections"][c["source"]["url"].split("#")[1]]
        elif org.startswith("GSA"):
            text = next(p["text"] for p in USWDS["pages"].values() if p["url"] == c["source"]["url"])
        else:
            text = next(p["text"] for p in KRDS["pages"].values() if p["url"] == c["source"]["url"])
        for e in c["excerpts"]:
            assert e in text, (c["card_id"], e[:50])


def test_required_fields_present():
    for c in CARDS["cards"]:
        s, d = c["source"], c["detour"]
        for k in ("organization", "document", "version", "url", "verified_on", "authority_ko", "attribution"):
            assert s[k], (c["card_id"], k)
        for k in ("summary_ko", "auto_check_ko", "applies_when_ko", "required_evidence_ko", "exceptions_ko", "recommendation_ko"):
            assert d[k], (c["card_id"], k)
        assert d["items"] or d.get("ai_categories"), f"{c['card_id']}: 연결된 분석 기능(규칙 항목·AI 분류)이 없다"
        assert "사람 전문가 검토 전" in c["review"]
        assert s["url"].startswith(("https://www.w3.org/TR/2024/REC-WCAG22-20241212/#", "https://www.krds.go.kr/",
                                    "https://www.w3.org/TR/2021/NOTE-coga-usable-20210429/#", "https://designsystem.digital.gov/"))


def test_item_card_links_agree_both_ways():
    by_id = {c["card_id"]: c for c in CARDS["cards"]}
    for item_id, d in ui_audit.ITEMS.items():
        for g in d["guides"]:
            card = by_id.get(g) or guidelines._rule_cards().get(g)
            assert card, f"{item_id}: 없는 카드 {g}"
            if g in by_id:
                assert item_id in card["detour"]["items"], f"{g} 카드가 {item_id}를 대상으로 하지 않는다"
    for c in CARDS["cards"]:
        for item_id in c["detour"]["items"]:
            assert c["card_id"] in ui_audit.ITEMS[item_id]["guides"], f"{c['card_id']} → {item_id} 연결이 항목 쪽에 없다"


def test_criterion_matches_item_criteria():
    by_id = {c["card_id"]: c for c in CARDS["cards"]}
    for item_id, d in ui_audit.ITEMS.items():
        for g in d["guides"]:
            crit = (by_id.get(g) or {}).get("source", {}).get("criterion_id")
            if crit and d["criteria"]:
                assert crit in d["criteria"], (item_id, g, crit)


def test_kwcag_is_reference_only_no_quotes():
    for c in CARDS["cards"]:
        for r in c["detour"].get("related_kr") or []:
            assert r["standard"] == "KWCAG 2.2" and r["item"] and r["name"]
        if c["detour"].get("related_kr"):
            assert "공식 대응표가 없어" in c["detour"]["related_kr_note"]


def test_rule_card_view_and_cautions():
    c = guidelines.rule_card("WCAG22-1.4.3-CONTRAST")
    assert "적합성 평가를 한 것이 아닙니다" in c["caution"] and c["level"] == "AA"
    assert "AAA" in guidelines.rule_card("WCAG22-1.4.8-VISUAL-PRESENTATION")["caution"]
    k = guidelines.rule_card("KRDS-TYPO-BODY-SIZE")
    assert not k["normative"] and "법적 의무" in k["caution"] and "공공누리 제1유형" in k["attribution"]
    assert guidelines.rule_card("NO-SUCH-CARD") is None
    assert guidelines.rule_cards(["NO-SUCH-CARD", "WCAG22-2.4.2-PAGE-TITLED"])[0]["card_id"] == "WCAG22-2.4.2-PAGE-TITLED"


def test_v01_cards_and_bm25_untouched():
    data, cards, rows, _ = guidelines._load()
    assert data["cards_version"] == "ux_cards_v0.1" and len(cards) == 10
    assert not any(cid.startswith("KRDS-TYPO") or cid == "WCAG22-1.4.3-CONTRAST" for cid in cards)


def test_ai_category_cards_agree_both_ways():
    """AI 화면 분석 분류 ↔ 카드의 ai_categories가 양쪽에서 같다(관련 없는 지침을 의견에 붙이지 않는다)."""
    from src import visual_review

    by_id = {c["card_id"]: c for c in CARDS["cards"]}
    all_cards = guidelines._rule_cards()
    for cat, ids in visual_review.CATEGORY_CARDS.items():
        for cid in ids:
            assert cid in all_cards, f"{cat}: 없는 카드 {cid}"
            if cid in by_id:
                assert cat in by_id[cid]["detour"]["ai_categories"], (cat, cid)
    for c in CARDS["cards"]:
        for cat in c["detour"].get("ai_categories") or []:
            assert c["card_id"] in visual_review.CATEGORY_CARDS[cat], (c["card_id"], cat)
    assert set(visual_review.CATEGORY_HEURISTIC) == set(visual_review.CATEGORIES)


def test_government_and_design_cards_are_not_norms():
    """정부 서비스 디자인 권고를 의무 기준처럼 쓰지 않는다: KRDS·USWDS·GOV.UK·COGA 카드는 규범 아님, 예외에 적용 범위를 적는다."""
    for c in CARDS["cards"]:
        org = c["source"]["organization"]
        if not org.startswith("W3C") or "COGA" in org:
            assert c["source"]["is_normative"] is False, c["card_id"]
        if org.startswith("행정안전부") or org.startswith("GSA"):
            assert any("참고 기준" in e for e in c["detour"]["exceptions_ko"]), c["card_id"]
