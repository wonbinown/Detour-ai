"""UXA-01 화면·접근성 규칙 검사(src/ui_audit.py).

- 브라우저: 의도적으로 문제를 넣은 로컬 시험 페이지(tests/fixtures_ui_audit)마다 미리 정한 '나와야 할 항목'과
  '나오면 안 되는 항목'을 실제 결과와 비교한다(외부 네트워크 없음).
- 순수 함수: analyze()가 검사하지 못한 것을 통과로 보지 않는지, 예전 기록에는 아무것도 그리지 않는지 등.
"""
import functools
import http.server
import json
import os
import threading
from pathlib import Path

import pytest

from src import ui_audit

FIX = Path(__file__).resolve().parent / "fixtures_ui_audit"

# 시험 페이지 → (반드시 '문제 후보'인 항목, 반드시 '사람 확인 필요'인 항목). 그 밖의 항목은 문제 후보가 아니어야 한다.
EXPECTED = {
    "good": (set(), set()),
    "low_contrast": ({"A11Y-CONTRAST"}, set()),
    "nameless_button": ({"A11Y-NAME"}, set()),
    "small_target": ({"A11Y-TARGET"}, set()),
    "clipped_text": ({"READ-CLIPPED"}, set()),
    "vague_menu": (set(), set()),            # 이름이 모호한 링크는 이 검사 대상이 아니다(빠른 점검·AI 분석 몫)
    "broken_link": (set(), {"NAV-ANCHOR-MISSING"}),
    "hscroll": ({"RESP-DESKTOP-SCROLL", "RESP-REFLOW"}, set()),
    "mobile_layout": ({"RESP-REFLOW", "RESP-META-VIEWPORT"}, set()),
    "overlap": (set(), {"READ-OVERLAP"}),
    # 예외에 해당하는 정상 UI: 큰 글자 3:1, 비활성 버튼, 화면 낭독기 전용 글자, 꾸밈 이미지 alt="", 문장 속 링크,
    # 말줄임, 가로 스크롤 상자 안의 표, 회전 목록, #top·주소 라우터 링크, 화면 밖 서랍 메뉴 → 문제 후보 0
    "exceptions": (set(), {"READ-CLIPPED"}),
}


@pytest.fixture(scope="module")
def results():
    from playwright.sync_api import sync_playwright

    handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=str(FIX))
    handler.log_message = lambda *a, **k: None
    httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{httpd.server_address[1]}"
    out = {}
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch()
            for name in EXPECTED:
                ctx = browser.new_context(viewport={"width": 1280, "height": 800})
                page = ctx.new_page()
                page.goto(f"{base}/{name}.html")
                raw = ui_audit.collect(page, ui_audit.masked_jpeg, mode="detailed")
                out[name] = {"raw": raw, "view": ui_audit.analyze(json.loads(json.dumps({k: v for k, v in raw.items() if k != "_mobile_png"}))),
                             "viewport_after": page.viewport_size}
                ctx.close()
            browser.close()
    finally:
        httpd.shutdown()
    return out


def _by_status(view, status):
    return {i["id"] for i in view["items"] if i["status"] == status}


@pytest.mark.parametrize("name", list(EXPECTED))
def test_expected_vs_actual(results, name):
    must_candidate, must_review = EXPECTED[name]
    view = results[name]["view"]
    cands, reviews = _by_status(view, "candidate"), _by_status(view, "needs_review")
    assert must_candidate <= cands, f"{name}: 찾아야 할 문제 후보 누락 {must_candidate - cands}"
    assert cands <= must_candidate, f"{name}: 정상 요소를 문제 후보로 잘못 표시 {cands - must_candidate}"
    assert must_review <= reviews, f"{name}: 확인 필요 항목 누락 {must_review - reviews}"
    assert not _by_status(view, "not_checked"), f"{name}: 검사하지 못한 항목이 있음"


def test_every_stage_ran_and_viewport_restored(results):
    for name, r in results.items():
        raw = r["raw"]
        for stage in ("axe", "axe_preload", "measure", "overflow_desktop", "overflow_reflow", "mobile_axe", "mobile_measure"):
            assert raw[stage].get("status") != "error", (name, stage, raw[stage])
        assert raw["axe"]["version"] == ui_audit.AXE_VERSION
        assert r["viewport_after"] == {"width": 1280, "height": 800}, "검사 뒤 창 크기를 원래대로 돌려야 한다"
        assert raw["_mobile_png"][:3] == b"\xff\xd8\xff", "모바일 화면은 JPEG"


def test_measured_values_are_real(results):
    """문제 후보에는 실제 측정값이 붙는다(지어낸 문장이 아니다)."""
    c = next(i for i in results["low_contrast"]["view"]["items"] if i["id"] == "A11Y-CONTRAST")
    assert c["count"] == 2 and "1.98:1" in c["evidence"][0]["detail"] and "#b8b8b8" in c["evidence"][0]["detail"]
    assert c["criteria"] == ["1.4.3"] and c["level"] == "AA" and c["guides"] == ["WCAG22-1.4.3-CONTRAST"]
    t = next(i for i in results["small_target"]["view"]["items"] if i["id"] == "A11Y-TARGET")
    assert t["count"] == 4, "PC·휴대폰 폭에서 같은 요소를 두 번 세지 않는다"
    assert "14×14px" in t["evidence"][0]["detail"] and t["evidence"][0]["box"]
    r = next(i for i in results["mobile_layout"]["view"]["items"] if i["id"] == "RESP-REFLOW")
    assert "456px" in r["fact"] and r["evidence"][0]["viewport"] == "reflow"


def test_personal_info_masked_but_years_kept(results):
    small = next(i for i in results["exceptions"]["view"]["items"] if i["id"] == "READ-SMALL-TEXT")
    texts = " ".join(e["text"] for e in small["evidence"])
    assert "02-1234-5678" not in texts and "help@example.com" not in texts
    assert texts.count("(가림)") == 2 and "2001-2026" in texts


def test_no_input_values_read():
    """입력칸의 값(value)은 읽지 않는다: 이름은 aria-label·placeholder·title만."""
    assert ".value" not in ui_audit._HELPERS_JS


# ── 순수 함수 ───────────────────────────────────────────────────────────

def _raw(**over):
    raw = {"schema": ui_audit.SCHEMA, "axe_version": "4.14.1",
           "axe": {"status": "ok", "version": "4.14.1", "violations": [], "incomplete": [], "passes": ["color-contrast"], "inapplicable": ["image-alt"]},
           "measure": {"doc": {"meta_viewport": "width=device-width, initial-scale=1"}, "clipped": {"items": []}, "overlaps": [],
                       "text": {"chars": 100, "small_chars": 0, "small": []}, "paragraphs": [], "anchors": {"missing": []}},
           "overflow_desktop": {"inner_width": 1280, "overflow_px": 0, "offenders": []},
           "overflow_reflow": {"inner_width": 320, "overflow_px": 0, "offenders": [], "page_clips_x": False}}
    raw.update(over)
    return raw


def test_old_records_render_nothing():
    assert ui_audit.analyze(None) is None
    assert ui_audit.analyze({"elements": []}) is None
    assert ui_audit.priority(None) == []


def test_unmeasured_is_never_pass():
    v = ui_audit.analyze(_raw(axe={"status": "error", "error": "timeout"}, measure={"status": "error", "error": "x"},
                              overflow_reflow={"status": "error", "error": "y"}))
    st = {i["id"]: i["status"] for i in v["items"]}
    assert st["A11Y-CONTRAST"] == "not_checked" and st["READ-CLIPPED"] == "not_checked" and st["RESP-REFLOW"] == "not_checked"
    assert "pass" not in {s for k, s in st.items() if k.startswith(("A11Y", "READ")) or k == "RESP-REFLOW"}
    assert any("A11Y-CONTRAST" not in n and "명도 대비" in n for n in v["not_checked"])


def test_axe_incomplete_is_review_not_candidate():
    inc = [{"id": "color-contrast", "tags": ["wcag2aa", "wcag143"], "help": "h", "count": 3,
            "nodes": [{"text": "a", "box": [0, 0, 10, 10], "in_view": True, "data": {"message_key": "bgImage"}}]}]
    v = ui_audit.analyze(_raw(axe={"status": "ok", "version": "4.14.1", "violations": [], "incomplete": inc, "passes": [], "inapplicable": []}))
    c = next(i for i in v["items"] if i["id"] == "A11Y-CONTRAST")
    assert c["status"] == "needs_review" and "이미지" in c["evidence"][0]["detail"]
    assert ui_audit.priority(v) == [], "확인 필요는 우선 검토 목록(문제 후보)에 올리지 않는다"


def test_inapplicable_and_pass_are_distinct():
    st = {i["id"]: i["status"] for i in ui_audit.analyze(_raw())["items"]}
    assert st["A11Y-CONTRAST"] == "pass" and st["A11Y-IMG-ALT"] == "not_applicable"


def test_reflow_exempt_content_needs_review():
    r = {"inner_width": 320, "overflow_px": 380, "total": 1, "page_clips_x": False,
         "offenders": [{"text": "표", "tag": "table", "box": None, "in_view": False, "right": 700, "exempt": "table"}]}
    item = next(i for i in ui_audit.analyze(_raw(overflow_reflow=r))["items"] if i["id"] == "RESP-REFLOW")
    assert item["status"] == "needs_review" and "예외" in item["fact"]


def test_priority_prefers_norms_and_never_scores():
    v = ui_audit.analyze(_raw(overflow_desktop={"inner_width": 1280, "overflow_px": 50, "total": 1,
                                                "offenders": [{"text": "x", "box": [0, 0, 1, 1], "in_view": True, "right": 1330}]},
                              axe={"status": "ok", "version": "4.14.1", "passes": [], "inapplicable": [], "incomplete": [],
                                   "violations": [{"id": "image-alt", "tags": ["wcag2a", "wcag111"], "help": "h", "count": 1,
                                                   "nodes": [{"text": "", "box": None, "in_view": False}]}]}))
    p = ui_audit.priority(v)
    assert [i["id"] for i in p] == ["A11Y-IMG-ALT", "RESP-DESKTOP-SCROLL"]
    assert all("score" not in i for i in v["items"])


def test_axe_file_pinned_and_hash_checked(monkeypatch):
    assert ui_audit.axe_source().startswith("/*! axe v4.14.1")
    ui_audit.axe_source.cache_clear()
    monkeypatch.setattr(ui_audit, "AXE_SHA256", "0" * 64)
    try:
        assert ui_audit.axe_source() is None, "파일이 바뀌었으면 검사하지 않는다"
    finally:
        ui_audit.axe_source.cache_clear()


def test_mask_selector_matches_executor_policy():
    from src import path_executor

    assert ui_audit.MASK_SELECTOR == path_executor.SCREENSHOT_MASK_SELECTOR
    assert ui_audit.MASK_COLOR == path_executor.SCREENSHOT_MASK_COLOR


def test_flag_defaults_on_in_production(monkeypatch):
    """D-103: 환경 변수가 없으면(운영 기본) 네 기능이 켜지고, 0·off로 끌 수 있다."""
    from src import path_executor, visual_review

    for k in ("DETOUR_DIAGNOSIS_UI_AUDIT", "DETOUR_DIAGNOSIS_DETAILED", "DETOUR_DIAGNOSIS_VISUAL", "DETOUR_DIAGNOSIS_NAV"):
        monkeypatch.delenv(k, raising=False)
    assert ui_audit.enabled() and ui_audit.detailed_available() and visual_review.enabled() and path_executor.nav_enabled()
    monkeypatch.setenv("DETOUR_DIAGNOSIS_UI_AUDIT", "0")
    monkeypatch.setenv("DETOUR_DIAGNOSIS_VISUAL", "off")
    monkeypatch.setenv("DETOUR_DIAGNOSIS_NAV", "false")
    assert not ui_audit.enabled() and not ui_audit.detailed_available() and not visual_review.enabled() and not path_executor.nav_enabled()


def test_sandbox_bundle_and_lazy_sync():
    import io
    import tarfile

    from src import cloud_runner, neon_store

    names = tarfile.open(fileobj=io.BytesIO(cloud_runner.code_tarball())).getnames()
    assert "src/ui_audit.py" in names and "src/vendor/axe_core/axe.min.js" in names and "src/vendor/axe_core/LICENSE" in names
    assert "src/knowledge/ux_cards_v01.json" in names and "src/knowledge/ux_cards_rules_v02.json" in names, "AI 화면 분석이 Sandbox에서 카드로 검증한다"
    assert neon_store.LAZY_RE.match("runs/20261205T000000Z_abcd1234/ui_audit.json")
    assert neon_store.LAZY_RE.match("runs/20261205T000000Z_abcd1234/evidence.json")


def test_every_item_has_korean_fix_and_exceptions():
    for item_id, d in ui_audit.ITEMS.items():
        assert d["fix"] and d["exceptions"] and d["title"], item_id
        assert d["nature"] in ui_audit.NATURE_TEXT and d["area"] in ui_audit.AREA_TEXT
        if d["nature"] == "fact":
            assert not d["guides"], f"{item_id}: 공식 기준이 없는 측정 항목에 지침 카드를 붙이지 않는다"


# ── 관찰기 연결 ─────────────────────────────────────────────────────────

@pytest.fixture()
def fixture_url():
    handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=str(FIX))
    handler.log_message = lambda *a, **k: None
    httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{httpd.server_address[1]}"
    httpd.shutdown()


def test_observer_saves_audit_only_when_flag_on(tmp_path, fixture_url, monkeypatch):
    from src import observer

    monkeypatch.setenv("DETOUR_DIAGNOSIS_UI_AUDIT", "0")
    off = observer.run_observer(f"{fixture_url}/low_contrast.html", True, tmp_path)
    assert not (Path(off["run_dir"]) / "ui_audit.json").exists(), "플래그가 꺼져 있으면 기존 관찰과 똑같다"
    assert not (Path(off["run_dir"]) / "screenshot_mobile.jpg").exists()

    monkeypatch.setenv("DETOUR_DIAGNOSIS_UI_AUDIT", "1")
    basic = observer.run_observer(f"{fixture_url}/low_contrast.html", True, tmp_path)
    braw = json.loads((Path(basic["run_dir"]) / "ui_audit.json").read_text(encoding="utf-8"))
    assert braw["mode"] == "basic" and not (Path(basic["run_dir"]) / "screenshot_mobile.jpg").exists(), "기본 진단은 휴대폰 화면을 찍지 않는다"
    on = observer.run_observer(f"{fixture_url}/low_contrast.html", True, tmp_path, audit_mode="detailed")
    run_dir = Path(on["run_dir"])
    raw = json.loads((run_dir / "ui_audit.json").read_text(encoding="utf-8"))
    assert "_mobile_png" not in raw and raw["mobile_screenshot_path"].endswith("screenshot_mobile.jpg")
    assert (run_dir / "screenshot_mobile.jpg").read_bytes()[:3] == b"\xff\xd8\xff"
    assert raw["page"]["title"].startswith("낮은 명도 대비")
    assert "A11Y-CONTRAST" in {i["id"] for i in ui_audit.priority(ui_audit.analyze(raw))}
    # 관찰 결과(evidence.json)의 모양은 바뀌지 않는다
    ev = json.loads((run_dir / "evidence.json").read_text(encoding="utf-8"))
    assert set(ev) == {"run_id", "page", "network_guard", "elements", "excluded_elements", "content_blocks"}


def test_observer_survives_audit_crash(tmp_path, fixture_url, monkeypatch):
    from src import observer

    monkeypatch.setenv("DETOUR_DIAGNOSIS_UI_AUDIT", "1")
    monkeypatch.setattr(ui_audit, "collect", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("boom")))
    r = observer.run_observer(f"{fixture_url}/good.html", True, tmp_path)
    raw = json.loads((Path(r["run_dir"]) / "ui_audit.json").read_text(encoding="utf-8"))
    view = ui_audit.analyze(raw)
    assert r["element_count"] > 0
    assert {i["status"] for i in view["items"] if i["id"].startswith("A11Y")} == {"not_checked"}


# ── 진단 리포트 화면 ────────────────────────────────────────────────────

def test_report_shows_audit_only_when_record_exists(results, tmp_path, monkeypatch):
    from src import diagnosis, web_app
    from tests.test_motion import completed_diagnosis

    monkeypatch.setattr(web_app, "PROJECT_ROOT", tmp_path)
    monkeypatch.setattr(diagnosis.Worker, "submit", lambda *a, **k: None)
    store = diagnosis.DiagnosisStore(tmp_path)
    with_audit, old = completed_diagnosis(tmp_path, {}), completed_diagnosis(tmp_path, {})
    run_id = "20261205T000000000000Z_abcd1234"
    run_dir = tmp_path / "data" / "runs" / run_id
    run_dir.mkdir(parents=True)
    raw = {k: v for k, v in results["low_contrast"]["raw"].items() if k != "_mobile_png"}
    raw["mobile_screenshot_path"] = f"data/runs/{run_id}/screenshot_mobile.jpg"
    (run_dir / "ui_audit.json").write_text(json.dumps(raw, ensure_ascii=False), encoding="utf-8")
    (run_dir / "screenshot_mobile.jpg").write_bytes(results["low_contrast"]["raw"]["_mobile_png"])
    store.update(with_audit["diagnosis_id"], lambda d: d.update(observation_run_id=run_id))

    c = web_app.app.test_client()
    html = c.get(f"/d/{with_audit['diagnosis_id']}").get_data(as_text=True)
    assert 'data-testid="ui-audit"' in html and "글자와 배경의 명도 대비" in html and "1.98:1" in html
    assert 'data-card="WCAG22-1.4.3-CONTRAST"' in html and "적합성 평가를 한 것이 아닙니다" in html
    assert "위반 판정이 아닙니다" in html or "위반 판정" in html
    assert "점수" not in html.split('data-testid="ui-audit"')[1].split("</section>")[0], "검사 영역에 점수를 만들지 않는다"
    old_html = c.get(f"/d/{old['diagnosis_id']}").get_data(as_text=True)
    assert 'data-testid="ui-audit"' not in old_html, "검사 기록이 없는 예전 진단에는 그리지 않는다"
    r = c.get(f"/observations/{run_id}/screenshot_mobile.jpg")
    assert r.status_code == 200 and r.data[:3] == b"\xff\xd8\xff"
    assert c.get("/observations/bad..id/screenshot_mobile.jpg").status_code == 404


# ── 기본·상세 진단(D-100) ───────────────────────────────────────────────

def test_basic_mode_runs_light_checks_once(fixture_url):
    """기본 진단: 느린 두 규칙·320px·390px를 돌리지 않고, 사이트 파일을 더 받지 않는다. 같은 페이지에서 결과가 상세 진단의 기본 부분과 같다."""
    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        b = p.chromium.launch()
        pg = b.new_page(viewport={"width": 1280, "height": 800})
        pg.goto(f"{fixture_url}/mobile_layout.html")
        basic = ui_audit.collect(pg, ui_audit.masked_jpeg, mode="basic")
        pg.goto(f"{fixture_url}/mobile_layout.html")
        detailed = ui_audit.collect(pg, ui_audit.masked_jpeg, mode="detailed")
        b.close()
    assert basic["mode"] == "basic" and "_mobile_png" not in basic
    for stage in ("axe_preload", "overflow_reflow", "mobile_axe", "mobile_measure"):
        assert stage not in basic and stage in detailed
    ran = set(basic["axe"]["passes"]) | set(basic["axe"]["inapplicable"]) | {r["id"] for r in basic["axe"]["violations"] + basic["axe"]["incomplete"]}
    assert not ran & set(ui_audit.PRELOAD_RULES), "기본 진단은 사이트 파일을 더 받는 규칙을 돌리지 않는다"
    pre = detailed["axe_preload"]
    pre_ran = set(pre["passes"]) | set(pre["inapplicable"]) | {r["id"] for r in pre["violations"] + pre["incomplete"]}
    assert pre_ran <= set(ui_audit.PRELOAD_RULES), "상세 진단의 추가 실행은 두 규칙만(같은 검사를 다시 돌리지 않음)"
    vb, vd = ui_audit.analyze(basic), ui_audit.analyze(detailed)
    ids_b = {i["id"] for i in vb["items"]}
    assert "RESP-REFLOW" not in ids_b and "RESP-REFLOW" in {i["id"] for i in vd["items"]}
    assert not any(i["status"] == "not_checked" for i in vb["items"]), "기본 진단에서 일부러 안 한 검사를 '검사하지 못함'으로 늘어놓지 않는다"
    assert vb["not_checked"][0].startswith("상세 진단에서만 확인하는 것") and vb["mode"] == "basic"
    common = {i["id"]: i["status"] for i in vb["items"]}
    assert all(common[k] == s for k, s in ((i["id"], i["status"]) for i in vd["items"]) if k in common and k not in ("READ-SMALL-TEXT", "A11Y-OTHER", "A11Y-TARGET"))  # 상세 진단의 추가 규칙·휴대폰 결과가 더해지는 항목만 다를 수 있다


def test_mode_of_and_flags(monkeypatch):
    assert ui_audit.mode_of(None) == "basic" and ui_audit.mode_of({"mode": "detailed"}) == "detailed" and ui_audit.mode_of({"mode": "x"}) == "basic"
    monkeypatch.setenv("DETOUR_DIAGNOSIS_UI_AUDIT", "1")
    monkeypatch.setenv("DETOUR_DIAGNOSIS_DETAILED", "0")
    assert ui_audit.detailed_available() is False
    monkeypatch.setenv("DETOUR_DIAGNOSIS_DETAILED", "1")
    assert ui_audit.detailed_available() is True
    monkeypatch.setenv("DETOUR_DIAGNOSIS_UI_AUDIT", "0")
    assert ui_audit.detailed_available() is False, "규칙 검사가 꺼져 있으면 상세 진단도 고를 수 없다"


def test_create_form_mode_only_when_available(tmp_path, monkeypatch):
    from src import diagnosis, web_app

    monkeypatch.setattr(web_app, "PROJECT_ROOT", tmp_path)
    monkeypatch.setattr(diagnosis.Worker, "submit", lambda *a, **k: None)
    monkeypatch.setattr(web_app, "_unsafe_url_reason", lambda url: None)
    c = web_app.app.test_client()
    monkeypatch.setenv("DETOUR_DIAGNOSIS_UI_AUDIT", "1")
    monkeypatch.setenv("DETOUR_DIAGNOSIS_DETAILED", "0")
    assert 'data-testid="mode-pick"' not in c.get("/").get_data(as_text=True)
    r = c.post("/diagnoses", data={"url": "https://a.example/", "mode": "detailed"}, headers={"Origin": "http://localhost"})
    did = r.headers["Location"].rsplit("/", 1)[-1]
    assert "mode" not in diagnosis.DiagnosisStore(tmp_path).load(did), "쓸 수 없는 환경에서는 상세 진단 요청을 무시한다"
    monkeypatch.setenv("DETOUR_DIAGNOSIS_DETAILED", "1")
    assert 'data-testid="mode-pick"' in c.get("/").get_data(as_text=True)
    r = c.post("/diagnoses", data={"url": "https://b.example/", "mode": "detailed"}, headers={"Origin": "http://localhost"})
    did = r.headers["Location"].rsplit("/", 1)[-1]
    assert diagnosis.DiagnosisStore(tmp_path).load(did)["mode"] == "detailed"
