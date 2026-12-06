"""UXA-04 탐색 행동 확장(D-102): 스크롤·뒤로 가기·반복 감지·단계 계산 방식. 실제 모델 없이 정해 둔 결정으로 로컬 페이지를 탐색한다."""
import functools
import http.server
import json
import threading
from pathlib import Path

import pytest

from src import path_executor

FIX = Path(__file__).resolve().parent / "fixtures_nav"


@pytest.fixture(scope="module")
def base():
    handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=str(FIX))
    handler.log_message = lambda *a, **k: None
    httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{httpd.server_address[1]}"
    httpd.shutdown()


def _elements(prompt: str) -> list:
    block = prompt.rsplit("<<<PAGE_DATA", 1)[1].split("PAGE_DATA>>>", 1)[0]
    return json.loads(block[block.index("["):])


def scripted(plan):
    """plan: [('click', '글자') | ('scroll_down',) | ('go_back',) | ('finish_success',) ...]. 받은 프롬프트도 모아 둔다."""
    seen = {"prompts": [], "schemas": []}
    it = iter(plan)

    def fn(system_prompt, user_prompt, schema):
        seen["prompts"].append(user_prompt)
        seen["schemas"].append(schema)
        step = next(it, ("finish_failure",))
        if step[0] == "click":
            eid = next(e["element_id"] for e in _elements(user_prompt) if (e.get("text") or "").strip() == step[1])
            return {"action": "click", "element_id": eid, "reason": "시험"}
        if step[0] == "finish_success":  # D-104: 완료에는 화면 문구 근거가 필요하다
            return {"action": "finish_success", "element_id": None, "reason": "시험", "evidence": [
                {"target": "모집요강", "kind": "fact", "quotes": ["2026학년도 편입학 모집 인원은 120명이며 원서 접수는 1월 5일부터입니다."]}]}
        return {"action": step[0], "element_id": None, "reason": "시험"}
    fn.seen = seen
    return fn


def _run(tmp_path, base, plan, **kw):
    llm = scripted(plan)
    r = path_executor.execute_path(tmp_path, "PR_NAV", {"task_method": "constrained", "task_id": "T-001", "task": "편입학 모집요강을 찾는다",
                                    "start_url": f"{base}/long.html", "source_observation_run_id": "RUN-NAV"},
                                   llm_call=llm, **kw)
    return r, llm.seen


def test_flag_off_keeps_old_actions(tmp_path, base, monkeypatch):
    monkeypatch.setenv("DETOUR_DIAGNOSIS_NAV", "0")
    r, seen = _run(tmp_path, base, [("scroll_down",)] * 3)  # 잘못된 결정은 재시도 2번까지 한다
    assert r["status"] == "error" and "지원하지 않는 action" in r["stop_reason"]
    assert seen["schemas"][0]["properties"]["action"]["enum"] == list(path_executor.VALID_ACTIONS)
    assert "scroll_down" not in path_executor.SYSTEM_PROMPT


def test_scroll_then_click_then_finish(tmp_path, base):
    r, seen = _run(tmp_path, base, [("scroll_down",), ("scroll_down",), ("scroll_down",), ("click", "편입학 모집요강"), ("finish_success",)], nav=True)
    acts = [s["action"] for s in r["steps"]]
    assert acts == ["scroll_down", "scroll_down", "scroll_down", "click", "finish_success"] and r["status"] == "success"
    o = r["steps"][0]["outcome"]
    assert o["action_effect"] == "scrolled" and o["scroll_y_after"] > o["scroll_y_before"]
    assert r["steps"][3]["outcome"]["action_effect"] == "navigation"
    assert "scroll_down" in seen["schemas"][0]["properties"]["action"]["enum"]
    assert "직전 scroll_down의 결과: scrolled" in seen["prompts"][1]
    assert r["steps"][0]["after_screenshot_path"], "스크롤 뒤 화면도 남긴다(입력칸 가림 정책 그대로)"


def test_go_back_returns_and_is_recorded(tmp_path, base):
    r, _ = _run(tmp_path, base, [("click", "학교 소식"), ("go_back",), ("scroll_down",), ("scroll_down",), ("scroll_down",),
                                 ("click", "편입학 모집요강"), ("finish_success",)], nav=True)
    back = r["steps"][1]
    assert back["action"] == "go_back" and back["outcome"]["action_effect"] == "went_back"
    assert back["outcome"]["after_url"].endswith("/long.html") and r["status"] == "success"


def test_go_back_without_history(tmp_path, base):
    r, _ = _run(tmp_path, base, [("go_back",), ("go_back",)], nav=True)
    assert r["steps"][0]["outcome"]["action_effect"] == "no_history", "시작 페이지에서는 사이트 밖(about:blank)으로 돌아가지 않는다"
    assert r["steps"][0]["outcome"]["after_url"].endswith("/long.html")
    assert r["status"] == "repeated_action_detected" and "돌아갈 기록이 없는데" in r["stop_reason"]


def test_scroll_at_bottom_stops(tmp_path, base):
    r, _ = _run(tmp_path, base, [("scroll_down",)] * 8, nav=True)
    assert r["status"] == "repeated_action_detected" and "더 내려갈 곳이 없는데" in r["stop_reason"]
    assert r["steps"][-1]["outcome"]["action_effect"] == "scroll_end"


def test_ping_pong_between_two_pages_stops(tmp_path, base):
    r, _ = _run(tmp_path, base, [("click", "학교 소식"), ("click", "학교 소개로"), ("click", "학교 소식"), ("click", "학교 소개로"),
                                 ("click", "학교 소식")], nav=True)
    assert r["status"] == "repeated_action_detected"
    assert "오가기만" in r["stop_reason"] or "동일한 행동" in r["stop_reason"]
    assert len(r["steps"]) <= 4


def test_recent_window_repeat_and_tried_list(tmp_path, base):
    r, seen = _run(tmp_path, base, [("click", "학교 소식"), ("go_back",), ("click", "학교 소식")], nav=True)
    assert r["status"] == "repeated_action_detected" and r["steps"][-1]["repeated_action_detected"]
    assert "이 주소에서 이미 시도한 요소(다시 고르지 말 것): 학교 소식" in seen["prompts"][2]


@pytest.mark.parametrize("mode,decisions", [("shared", 3), ("separate", 7)])
def test_step_counting_modes(tmp_path, base, mode, decisions):
    """shared: 스크롤도 한 단계. separate: 스크롤 4회까지 단계 수에 세지 않는다(전체 결정 수 상한 = max_steps + 4)."""
    plan = [("scroll_down",), ("scroll_up",)] * 6
    r, seen = _run(tmp_path, base, plan, nav=True, step_mode=mode, max_steps=3)
    assert r["status"] == "max_steps_exceeded" and len(r["steps"]) == decisions == len(seen["prompts"])


def test_time_budget_still_applies(tmp_path, base):
    r, _ = _run(tmp_path, base, [("scroll_down",), ("scroll_up",)] * 6, nav=True, step_mode="separate", max_run_seconds=0)
    assert r["status"] == "time_budget_exceeded"


def test_network_guard_and_policy_unchanged(tmp_path, base):
    r, _ = _run(tmp_path, base, [("click", "학교 소식"), ("go_back",), ("finish_failure",)], nav=True)
    assert r["safety"]["network_guard"] == r["network_guard"] if "network_guard" in r else r["safety"]["network_guard"] is not None
    assert r["screenshot_policy"]["masked"] == "form_fields"


def test_feature_flags_reach_sandbox():
    """Sandbox에는 DETOUR_DIAGNOSIS_* 변수만 넘어간다(cloud_runner.PASS_ENV). 새 기능 플래그는 모두 이 이름이어야 한다."""
    from src import cloud_runner

    for k in ("DETOUR_DIAGNOSIS_NAV", "DETOUR_DIAGNOSIS_STEP_MODE", "DETOUR_DIAGNOSIS_VISUAL", "DETOUR_DIAGNOSIS_UI_AUDIT",
              "DETOUR_DIAGNOSIS_DETAILED"):
        assert cloud_runner.PASS_ENV.match(k), k


# ── D-104 완료 근거 ─────────────────────────────────────────────────────

def evidence_llm(plan):
    """plan: ('click', 글자) | ('finish', kind, [인용]) | ('finish_failure',). 받은 프롬프트를 모아 둔다."""
    seen = {"prompts": []}
    it = iter(plan)

    def fn(system_prompt, user_prompt, schema):
        seen["prompts"].append(user_prompt)
        step = next(it, ("finish_failure",))
        if step[0] == "click":
            eid = next(e["element_id"] for e in _elements(user_prompt) if (e.get("text") or "").strip() == step[1])
            return {"action": "click", "element_id": eid, "reason": "시험", "evidence": []}
        if step[0] == "finish":
            return {"action": "finish_success", "element_id": None, "reason": "시험",
                    "evidence": [{"target": t, "kind": step[1], "quotes": q} for t, q in step[2]]}
        return {"action": step[0], "element_id": None, "reason": "시험", "evidence": []}
    fn.seen = seen
    return fn


def _run_ev(tmp_path, base, page, plan, task="연말 행사의 추천 제품과 특가 상품을 찾아본다"):
    llm = evidence_llm(plan)
    r = path_executor.execute_path(tmp_path, "PR_EV", {"task_method": "constrained", "task_id": "T-001", "task": task,
                                                       "start_url": f"{base}/{page}", "source_observation_run_id": "RUN-EV"},
                                   llm_call=llm, nav=True)
    return r, llm.seen


def test_list_task_menu_names_only_is_held_then_items_allow_finish(tmp_path, base):
    menu_only = ("finish", "list", [("추천 제품 목록", ["행사 추천제품"]), ("특가 상품 목록", ["스페셜 특가"])])
    items = ("finish", "list", [("추천 제품 목록", ["무선 청소기 A100", "공기청정기 P20"]), ("특가 상품 목록", ["노트북 L15 특가", "모니터 M27 특가"])])
    r, seen = _run_ev(tmp_path, base, "event_list.html", [menu_only, ("click", "행사 추천제품"), ("click", "스페셜 특가"), items])
    acts = [s["action"] for s in r["steps"]]
    assert acts == ["finish_held", "click", "click", "finish_success"] and r["status"] == "success"
    held = r["steps"][0]["outcome"]
    assert held["action_effect"] == "finish_held" and any("실제 항목 문구" in x for x in held["held_reasons"])
    assert "직전 완료 선언은 근거가 부족해 보류됐습니다" in seen["prompts"][1]
    ev = r["steps"][-1]["finish_evidence"]
    assert all(t["ok"] for t in ev) and not any(q["label_only"] for t in ev for q in t["quotes"])


def test_list_task_hidden_items_cannot_be_claimed(tmp_path, base):
    """목록이 아직 화면 기록에 없을 때 상품명을 지어내 인용하면 보류된다(관찰한 글자에 없는 문구)."""
    fake_items = ("finish", "list", [("추천 제품 목록", ["무선 청소기 A100", "공기청정기 P20"])])
    r, _ = _run_ev(tmp_path, base, "event_list.html", [fake_items, fake_items, fake_items])
    # D-110: 첫 완료(클릭 0번)는 탐색을 이어 가라고 한 번 보류하고(보류 한도에 세지 않음), 그다음 근거 부족 보류 두 번이면 멈춘다
    assert r["status"] == "finished_failure" and [s["action"] for s in r["steps"]] == ["finish_held", "finish_held", "finish_held"]
    assert any("이번 화면 기록에 없습니다" in x for x in r["steps"][1]["outcome"]["held_reasons"])
    assert "두 번 보류" in r["stop_reason"]


def test_fact_task_on_start_page_finishes_without_moving(tmp_path, base):
    fact = ("finish", "fact", [("동시구매 혜택", ["가전 제품 2품목 이상 함께 구매하면 최대 60만 포인트를 적립해 드립니다."])])
    r, seen = _run_ev(tmp_path, base, "event_fact.html", [fact, fact], task="여러 제품을 함께 살 때의 혜택을 확인한다")
    # D-110: 클릭 0번 완료는 한 번 보류해 탐색을 권하고, 시작 페이지 문구가 정말 근거면 다시 선언해 끝난다(이동 없이)
    assert r["status"] == "success" and [s["action"] for s in r["steps"]] == ["finish_held", "finish_success"]
    assert "클릭 0번" in r["steps"][0]["outcome"]["held_reasons"][0]
    assert r["steps"][1]["finish_evidence"][0]["quotes"][0]["visible_now"] is True
    assert "지금 화면에 보이는 본문 글자" in seen["prompts"][0] and "가전 제품 2품목 이상" in seen["prompts"][0]


def test_fact_task_heading_only_is_held(tmp_path, base):
    head_only = ("finish", "fact", [("동시구매 혜택", ["동시구매 혜택"])])
    r, _ = _run_ev(tmp_path, base, "event_fact.html", [head_only, ("finish_failure",)], task="여러 제품을 함께 살 때의 혜택을 확인한다")
    assert r["steps"][0]["action"] == "finish_held" and r["status"] == "finished_failure"


def test_judge_sees_final_viewport_text_first(tmp_path, base):
    items = ("finish", "list", [("추천 제품 목록", ["무선 청소기 A100", "공기청정기 P20"])])
    r, _ = _run_ev(tmp_path, base, "event_list.html", [("click", "행사 추천제품"), items])
    text = r["final_state"]["visible_text_excerpt"]
    assert text.startswith("[마지막 화면에 보이던 글자]") and "무선 청소기 A100" in text.split("[페이지 전체 글자]")[0]


def test_check_finish_evidence_unit():
    obs = {"elements": [{"text": "행사 추천제품", "nav_like": True, "in_viewport": True}],
           "headings": ["스페셜 특가"], "content": [{"text": "무선 청소기 A100", "in_viewport": False}, {"text": "공기청정기 P20", "in_viewport": False}]}
    ok, probs, rec = path_executor.check_finish_evidence(
        {"evidence": [{"target": "추천", "kind": "list", "quotes": ["무선 청소기 A100", "공기청정기 P20"]}]}, obs)
    assert ok and rec[0]["quotes"][0]["visible_now"] is False, "스크롤해야 보이는 글자인지 기록한다"
    ok, probs, _ = path_executor.check_finish_evidence({"evidence": [{"target": "추천", "kind": "list", "quotes": ["행사 추천제품", "스페셜 특가"]}]}, obs)
    assert not ok
    ok, probs, _ = path_executor.check_finish_evidence({"evidence": []}, obs)
    assert not ok and "적지 않았습니다" in probs[0]


# ── D-106: 화면을 덮은 팝업·이름 없는 닫기 버튼·새 탭 링크 ──
def _run_at(tmp_path, base, page, plan, **kw):
    llm = scripted(plan)
    r = path_executor.execute_path(tmp_path, "PR_POP", {"task_method": "constrained", "task_id": "T-001", "task": "편입학 모집요강을 찾는다",
                                    "start_url": f"{base}/{page}", "source_observation_run_id": "RUN-POP"},
                                   llm_call=llm, **kw)
    return r, llm.seen


def test_popup_is_announced_and_closing_it_is_not_counted(tmp_path, base):
    """팝업이 있으면 AI가 알고(이름·닫기 후보·가려진 요소), close_popup으로 닫으면 단계 수에 세지 않는다.
    max_steps=2: 닫기(무료) → 클릭(1) → 완료. 닫기를 세면 클릭 뒤 상한에 걸려 멈춘다."""
    r, seen = _run_at(tmp_path, base, "popup.html", [("close_popup",), ("click", "편입학 모집요강"), ("finish_success",)],
                      nav=True, max_steps=2)
    assert [s["action"] for s in r["steps"]] == ["close_popup", "click", "finish_success"] and r["status"] == "success"
    first = seen["prompts"][0]
    assert "팝업이 열려 있음: ‘신규 회원 쿠폰 안내’" in first and "covered=true" in first
    els = _elements(first)
    assert any(e.get("covered") and e.get("text") == "편입학 모집요강" for e in els), "팝업 밑 링크는 가려졌다고 표시한다"
    icon = next(e for e in els if e.get("in_popup") and "아이콘" in (e.get("name_hint") or ""))
    assert "오른쪽 위" in icon["name_hint"], "이름 없는 X 버튼도 후보로 보인다"
    o = r["steps"][0]["outcome"]
    assert o["action_effect"] == "popup_closed" and "아이콘" in o["closed_with"]
    assert r["steps"][0]["popup"]["label"] == "신규 회원 쿠폰 안내" and r["steps"][0]["popup"]["blocks_page"]
    assert "팝업이 열려 있음" not in seen["prompts"][1], "닫은 뒤에는 팝업 안내가 없다"
    assert "close_popup" in seen["schemas"][0]["properties"]["action"]["enum"]


def test_close_popup_presses_escape_when_no_close_button(tmp_path, base):
    r, seen = _run_at(tmp_path, base, "popup_esc.html", [("close_popup",), ("finish_failure",)], nav=True)
    assert "팝업이 열려 있음: ‘점검 안내’" in seen["prompts"][0]
    o = r["steps"][0]["outcome"]
    assert o["action_effect"] == "popup_closed" and o["closed_with"] == "Esc 키"


def test_no_popup_means_no_notice_and_close_does_nothing(tmp_path, base):
    """팝업이 없는 페이지(고정 머리말·긴 본문)에서는 팝업이라고 하지 않는다. 닫기를 고르면 아무것도 하지 않고 한 단계로 센다."""
    r, seen = _run_at(tmp_path, base, "long.html", [("close_popup",), ("finish_failure",)], nav=True)
    assert "팝업이 열려 있음" not in seen["prompts"][0]
    assert not any(e.get("covered") or e.get("in_popup") for e in _elements(seen["prompts"][0]))
    assert r["steps"][0]["outcome"]["action_effect"] == "no_popup" and "popup" not in r["steps"][0]


def test_new_tab_link_opens_in_same_tab(tmp_path, base):
    r, _ = _run_at(tmp_path, base, "newtab.html", [("click", "편입학 모집요강"), ("finish_success",)], nav=True)
    o = r["steps"][0]["outcome"]
    assert o["action_effect"] == "navigation" and o.get("opened_in_same_tab") and o["after_url"].endswith("/target.html")
    assert r["status"] == "success"


def test_new_tab_link_without_nav_keeps_old_behavior(tmp_path, base):
    r, _ = _run_at(tmp_path, base, "newtab.html", [("click", "편입학 모집요강"), ("finish_failure",)], nav=False)
    assert r["steps"][0]["outcome"]["action_effect"] == "popup_blocked"


def test_popup_finding_and_gateway_reads_image_names():
    from src import browser_safety, result_view

    steps = [{"step_no": 1, "url": "u", "action": "close_popup", "element_text": None,
              "outcome": {"action_effect": "popup_closed"},
              "popup": {"label": "쿠폰 안내", "blocks_page": True, "covered_count": 3, "close_candidates": 0, "dialog": True}},
             {"step_no": 2, "url": "u", "action": "finish_failure", "element_text": None, "outcome": None}]
    v = {"code": "FAILURE", "navigation_required": True, "zero_click_confirmed": False}
    f = next(x for x in result_view.build_findings({"steps": steps}, v, None, None) if x["code"] == "popup_overlay")
    assert f["origin"] == "site" and f["basis"] == "measured"
    assert "‘쿠폰 안내’ 팝업" in f["evidence"] and "1단계를 썼습니다" in f["evidence"] and "이름이 있는 닫기 버튼을 찾지 못했습니다" in f["evidence"]
    # 이미지 alt·title로만 이름이 있는 요소도 위험 문구 검사를 거친다
    assert not browser_safety.check_action("click", {"text": "", "aria_label": None, "name_hint": "바로 구매"}).allowed


# ── D-107: 에이전트가 연 메뉴·창은 팝업이 아니다 / 닫기는 실제 닫기만 / 완료 보류는 경로 점이 아니다 ──
def test_menu_opened_by_agent_is_not_a_popup(tmp_path, base):
    """'모바일메뉴열기'로 연 전체 메뉴(닫기 버튼·메뉴 목록 있음)는 팝업 안내·기록에 들어가지 않는다."""
    r, seen = _run_at(tmp_path, base, "menu.html", [("click", "모바일메뉴열기"), ("click", "입학"), ("finish_success",)], nav=True)
    assert [s["action"] for s in r["steps"]] == ["click", "click", "finish_success"]
    assert all("팝업이 열려 있음" not in p for p in seen["prompts"])
    assert not any(s.get("popup") for s in r["steps"])
    assert not any(e.get("covered") or e.get("in_popup") for e in _elements(seen["prompts"][1]))


def test_window_opened_by_agent_click_is_recorded_but_not_announced(tmp_path, base):
    """메뉴가 아닌 창이라도 같은 주소에서 에이전트 클릭 직후 나타났으면 '에이전트가 연 창'으로만 남긴다."""
    r, seen = _run_at(tmp_path, base, "menu.html", [("click", "학과 소개 보기"), ("finish_failure",)], nav=True)
    assert "팝업이 열려 있음" not in seen["prompts"][1]
    assert r["steps"][1].get("opened_layer", {}).get("label") == "학과 소개" and "popup" not in r["steps"][1]


def test_clicking_through_a_popup_is_not_counted_as_closing(tmp_path, base):
    """처음부터 떠 있던 팝업 아래 링크를 눌러 페이지가 바뀐 것은 '팝업 닫기'가 아니다."""
    from src import result_view

    r, _ = _run_at(tmp_path, base, "popup.html", [("click", "편입학 모집요강"), ("finish_failure",)], nav=True)
    o = r["steps"][0]["outcome"]
    assert o["action_effect"] == "navigation" and not o.get("popup_closed") and o.get("clicked_covered")
    v = {"code": "FAILURE", "navigation_required": True, "zero_click_confirmed": False}
    f = next(x for x in result_view.build_findings({"steps": r["steps"]}, v, None, None) if x["code"] == "popup_overlay")
    assert "단계를 썼습니다" not in f["evidence"]


def test_finish_held_is_not_a_route_stop():
    from src import diagnosis_view

    journey = [{"title": "홈", "action": "click", "label": "‘공지’ 클릭", "effect": "navigation"},
               {"title": "공지", "action": "finish_held", "label": "완료라고 판단했지만 근거가 부족해 계속 확인", "effect": "finish_held"},
               {"title": "공지", "action": "scroll_down", "label": "아래로 스크롤", "effect": "scrolled"},
               {"title": "공지", "action": "finish_success", "label": "여기서 목표를 이룰 수 있다고 판단", "effect": None}]
    stops = diagnosis_view.route_stops(journey)
    assert len(stops) == 3 and not any("근거가 부족" in (s["hop"] or "") for s in stops)
    assert len(diagnosis_view.trail_stops(journey)) == 3



# ── D-110: 가로챈 클릭은 label·부모로 다시 시도하고, 같은 드롭다운 안이면 기록한다 ──
def test_intercepted_click_retries_on_parent_and_records_interceptor(tmp_path, base):
    r, _ = _run_at(tmp_path, base, "dropdown.html", [("click", "지역 선택"), ("finish_failure",)], nav=True)
    o = r["steps"][0]["outcome"]
    rec = o.get("click_recovery") or {}
    assert rec.get("kind") == "parent_click_when_covered" and rec.get("same_dropdown") is True
    assert rec.get("interceptor", "").startswith("span") and o["action_effect"] == "dom_changed"
