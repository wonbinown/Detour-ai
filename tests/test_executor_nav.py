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
    monkeypatch.delenv("DETOUR_DIAGNOSIS_NAV", raising=False)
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
