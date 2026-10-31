"""path_executor.py에 대한 unittest 테스트.

로컬 HTML fixture를 간단한 HTTP 서버로 띄워서 실제 Playwright로 검증한다
(test_observer.py와 같은 패턴). 실제 Gemini API는 호출하지 않는다 — 전부
fake_llm 함수를 주입한다. 실제 공개 사이트나 외부 네트워크에 의존하지 않는다.
"""

from __future__ import annotations

import builtins
import http.server
import json
import shutil
import socket
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

PROJECT_ROOT = Path(__file__).resolve().parents[1]
FIXTURES_DIR = Path(__file__).resolve().parent / "fixtures_path_executor"

sys.path.insert(0, str(PROJECT_ROOT))

from src import path_executor  # noqa: E402


def _free_port() -> int:
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


class _FixtureHandler(http.server.SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=str(FIXTURES_DIR), **kwargs)

    def log_message(self, format, *args):  # noqa: A002
        pass


# ---------------------------------------------------------------------------
# fake LLM 빌더들 (실제 API 호출 없음)
# ---------------------------------------------------------------------------


def fake_llm_click_then_finish_success(element_id: str):
    state = {"n": 0}

    def fn(system_prompt, user_prompt, schema):
        state["n"] += 1
        if state["n"] == 1:
            return {"action": "click", "element_id": element_id, "reason": "목표로 이동한다."}
        return {"action": "finish_success", "element_id": None, "reason": "목표 지점에 도달했다."}

    fn.__name__ = "fake_llm_click_then_finish_success"
    return fn


def fake_llm_always_finish_success(system_prompt, user_prompt, schema):
    return {"action": "finish_success", "element_id": None, "reason": "이미 목표 지점이다."}


def fake_llm_always_finish_failure(system_prompt, user_prompt, schema):
    return {"action": "finish_failure", "element_id": None, "reason": "근거 있는 다음 행동이 없다."}


def fake_llm_always_click(element_id: str):
    def fn(system_prompt, user_prompt, schema):
        return {"action": "click", "element_id": element_id, "reason": "계속 진행한다."}

    fn.__name__ = "fake_llm_always_click"
    return fn


def fake_llm_unknown_element_id(system_prompt, user_prompt, schema):
    return {"action": "click", "element_id": "E-9999", "reason": "존재하지 않는 요소를 고른다."}


def fake_llm_unsupported_action(system_prompt, user_prompt, schema):
    return {"action": "type", "element_id": None, "reason": "지원하지 않는 행동."}


def fake_llm_error_once_then_success(element_id: str):
    state = {"n": 0}

    def fn(system_prompt, user_prompt, schema):
        state["n"] += 1
        if state["n"] == 1:
            raise RuntimeError("일시적인 API 오류(테스트용)")
        if state["n"] == 2:
            return {"action": "click", "element_id": element_id, "reason": "재시도 후 성공."}
        return {"action": "finish_success", "element_id": None, "reason": "목표 도달."}

    fn.__name__ = "fake_llm_error_once_then_success"
    return fn


class PathExecutorTestCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.port = _free_port()
        cls.httpd = http.server.HTTPServer(("127.0.0.1", cls.port), _FixtureHandler)
        cls.thread = threading.Thread(target=cls.httpd.serve_forever, daemon=True)
        cls.thread.start()
        cls.base_url = f"http://127.0.0.1:{cls.port}"

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        cls.httpd.server_close()

    def setUp(self):
        self.tmp_dir = Path(tempfile.mkdtemp(prefix="path_executor_test_"))

    def tearDown(self):
        shutil.rmtree(self.tmp_dir, ignore_errors=True)

    def _write_task_candidates(
        self, run_id: str, method: str, start_url: str, task_id="T-001", task="테스트 목표"
    ) -> Path:
        filename = "constrained_v0.1.json" if method == "constrained" else "open_v0.1.json"
        out_dir = self.tmp_dir / "data" / "task_candidates" / run_id
        out_dir.mkdir(parents=True, exist_ok=True)
        out_path = out_dir / filename
        payload = {
            "run_id": run_id,
            "page": {"url": start_url, "title": "Fixture"},
            "method": "llm_single_pass_v0.1" if method == "constrained" else "open_v0.1",
            "task_candidates": [
                {
                    "task_id": task_id,
                    "task": task,
                    "confidence": "high",
                    "evidence_ids": ["C-0001"],
                    "rationale": "테스트용",
                }
            ],
        }
        with open(out_path, "w", encoding="utf-8") as f:
            json.dump(payload, f, ensure_ascii=False)
        return out_path

    # ---- 1. 기존 Task Candidate 정상 로드 ----

    def test_load_task_candidate_success(self):
        start_url = f"{self.base_url}/start.html"
        self._write_task_candidates("RUN-1", "constrained", start_url)

        task_info = path_executor.load_task_candidate(self.tmp_dir, "RUN-1", "constrained", "T-001")

        self.assertEqual(task_info["task"], "테스트 목표")
        self.assertEqual(task_info["start_url"], start_url)
        self.assertEqual(task_info["task_method"], "constrained")
        self.assertEqual(task_info["task_id"], "T-001")
        self.assertEqual(task_info["source_observation_run_id"], "RUN-1")

    def test_load_task_candidate_open_method(self):
        start_url = f"{self.base_url}/start.html"
        self._write_task_candidates("RUN-1B", "open", start_url)

        task_info = path_executor.load_task_candidate(self.tmp_dir, "RUN-1B", "open", "T-001")
        self.assertEqual(task_info["task_method"], "open")

    # ---- 2. 존재하지 않는 task_id 명확한 실패 ----

    def test_load_task_candidate_missing_task_id_fails_clearly(self):
        start_url = f"{self.base_url}/start.html"
        self._write_task_candidates("RUN-2", "constrained", start_url)

        with self.assertRaises(path_executor.PathExecutorError):
            path_executor.load_task_candidate(self.tmp_dir, "RUN-2", "constrained", "T-999")

    def test_load_task_candidate_missing_run_fails_clearly(self):
        with self.assertRaises(path_executor.PathExecutorError):
            path_executor.load_task_candidate(self.tmp_dir, "NO-SUCH-RUN", "constrained", "T-001")

    # ---- 3. click decision 정상 검증 + finish_success 정상 종료 ----

    def test_click_then_finish_success(self):
        task_info = {
            "task_method": "constrained",
            "task_id": "T-001",
            "task": "다운로드 페이지로 이동한다",
            "start_url": f"{self.base_url}/start.html",
            "source_observation_run_id": "RUN-3",
        }
        llm_call = fake_llm_click_then_finish_success("E-0001")

        result = path_executor.execute_path(
            self.tmp_dir, "PATHRUN-3", task_info, llm_call=llm_call, headless=True
        )

        self.assertEqual(result["status"], "success")
        self.assertTrue(result["success"])
        self.assertEqual(result["total_steps"], 2)
        self.assertEqual(result["steps"][0]["action"], "click")
        self.assertEqual(result["steps"][0]["element_id"], "E-0001")
        self.assertEqual(result["steps"][0]["element_text"], "Go to Downloads")
        self.assertEqual(result["steps"][1]["action"], "finish_success")
        self.assertIsNone(result["steps"][1]["element_id"])
        self.assertIn("download_target.html", result["steps"][1]["url"])

    def test_browser_error_after_click_keeps_the_record(self):
        """실사용(aws.amazon.com, 2026-10-31): 클릭 뒤 관찰이 페이지 이동과 겹쳐 PlaywrightError로 실패하자
        실행 기록(path_result) 없이 중단됐다. 이제는 '오류'로 끝내되 지난 단계와 도착 화면을 남긴다."""
        from playwright.sync_api import Error as PlaywrightError

        task_info = {"task_method": "constrained", "task_id": "T-001", "task": "다운로드 페이지로 이동한다",
                     "start_url": f"{self.base_url}/start.html", "source_observation_run_id": "RUN-X"}
        real_observe = path_executor.observe_step
        calls = {"n": 0}

        def flaky(page):
            calls["n"] += 1
            if calls["n"] >= 2:  # 첫 관찰은 정상, 클릭 뒤 관찰(재시도 포함)은 계속 실패
                raise PlaywrightError("Execution context was destroyed, most likely because of a navigation")
            return real_observe(page)

        with patch.object(path_executor, "observe_step", flaky):
            result = path_executor.execute_path(self.tmp_dir, "PATHRUN-X", task_info,
                                                llm_call=fake_llm_click_then_finish_success("E-0001"), headless=True)
        self.assertEqual(result["status"], "error")
        self.assertIn("브라우저 오류로 중단했습니다(Error)", result["stop_reason"])
        self.assertTrue((self.tmp_dir / "data" / "path_runs" / "PATHRUN-X" / "path_result.json").exists())
        self.assertTrue(result["final_state"]["captured"])
        # 실제로 실행된 클릭은 기록에 남는다(독립 검토 N3): 주소가 바뀌었으므로 '페이지 이동'
        self.assertEqual(result["steps"][0]["action"], "click")
        self.assertEqual(result["steps"][0]["outcome"]["action_effect"], "navigation")
        self.assertEqual(result["steps"][0]["outcome"]["observation_failed"], "Error")

    # ---- 5. finish_success 정상 종료(첫 Step에서 바로) ----

    def test_finish_success_on_first_step(self):
        task_info = {
            "task_method": "constrained",
            "task_id": "T-001",
            "task": "아무 목표",
            "start_url": f"{self.base_url}/start.html",
            "source_observation_run_id": "RUN-5",
        }
        result = path_executor.execute_path(
            self.tmp_dir,
            "PATHRUN-5",
            task_info,
            llm_call=fake_llm_always_finish_success,
            headless=True,
        )
        self.assertEqual(result["status"], "success")
        self.assertTrue(result["success"])
        self.assertEqual(result["total_steps"], 1)

    # ---- 6. finish_failure 정상 종료 ----

    def test_finish_failure_on_first_step(self):
        task_info = {
            "task_method": "constrained",
            "task_id": "T-001",
            "task": "아무 목표",
            "start_url": f"{self.base_url}/start.html",
            "source_observation_run_id": "RUN-6",
        }
        result = path_executor.execute_path(
            self.tmp_dir,
            "PATHRUN-6",
            task_info,
            llm_call=fake_llm_always_finish_failure,
            headless=True,
        )
        self.assertEqual(result["status"], "finished_failure")
        self.assertFalse(result["success"])
        self.assertEqual(result["total_steps"], 1)

    # ---- 4. 존재하지 않는 element_id 거부 ----

    def test_unknown_element_id_is_rejected(self):
        task_info = {
            "task_method": "constrained",
            "task_id": "T-001",
            "task": "아무 목표",
            "start_url": f"{self.base_url}/start.html",
            "source_observation_run_id": "RUN-4",
        }
        result = path_executor.execute_path(
            self.tmp_dir,
            "PATHRUN-4",
            task_info,
            llm_call=fake_llm_unknown_element_id,
            headless=True,
        )
        self.assertEqual(result["status"], "error")
        self.assertFalse(result["success"])
        self.assertIn("존재하지 않는", result["stop_reason"])
        self.assertEqual(result["total_steps"], 1)

    # ---- 8. 지원하지 않는 action 거부 ----

    def test_unsupported_action_is_rejected(self):
        task_info = {
            "task_method": "constrained",
            "task_id": "T-001",
            "task": "아무 목표",
            "start_url": f"{self.base_url}/start.html",
            "source_observation_run_id": "RUN-8",
        }
        result = path_executor.execute_path(
            self.tmp_dir,
            "PATHRUN-8",
            task_info,
            llm_call=fake_llm_unsupported_action,
            headless=True,
        )
        self.assertEqual(result["status"], "error")
        self.assertFalse(result["success"])

    # ---- 7. MAX_STEPS 종료 ----

    def test_max_steps_exceeded(self):
        task_info = {
            "task_method": "constrained",
            "task_id": "T-001",
            "task": "끝없이 순환하는 목표",
            "start_url": f"{self.base_url}/cycle_a.html",
            "source_observation_run_id": "RUN-7",
        }
        result = path_executor.execute_path(
            self.tmp_dir,
            "PATHRUN-7",
            task_info,
            llm_call=fake_llm_always_click("E-0001"),
            headless=True,
            max_steps=4,
        )
        self.assertEqual(result["status"], "max_steps_exceeded")
        self.assertFalse(result["success"])
        self.assertEqual(result["total_steps"], 4)
        for step in result["steps"]:
            self.assertEqual(step["action"], "click")

    # ---- 반복 행동 감지(8. 무한 루프 방지 관련) ----

    def test_repeated_action_is_detected_and_stops_early(self):
        task_info = {
            "task_method": "constrained",
            "task_id": "T-001",
            "task": "같은 자리를 맴도는 목표",
            "start_url": f"{self.base_url}/self_loop.html",
            "source_observation_run_id": "RUN-REPEAT",
        }
        result = path_executor.execute_path(
            self.tmp_dir,
            "PATHRUN-REPEAT",
            task_info,
            llm_call=fake_llm_always_click("E-0001"),
            headless=True,
            max_steps=8,
        )
        self.assertEqual(result["status"], "repeated_action_detected")
        self.assertFalse(result["success"])
        self.assertLess(result["total_steps"], 8)

    # ---- 제한된 retry: 일시적 오류 후 회복 ----

    def test_transient_llm_error_recovers_within_retry_limit(self):
        task_info = {
            "task_method": "constrained",
            "task_id": "T-001",
            "task": "다운로드 페이지로 이동한다",
            "start_url": f"{self.base_url}/start.html",
            "source_observation_run_id": "RUN-RETRY",
        }
        result = path_executor.execute_path(
            self.tmp_dir,
            "PATHRUN-RETRY",
            task_info,
            llm_call=fake_llm_error_once_then_success("E-0001"),
            headless=True,
        )
        self.assertEqual(result["status"], "success")
        self.assertTrue(result["success"])

    # ---- 9. path_result.json 저장 + 스크린숏/Step evidence 보존 ----

    def test_path_result_and_artifacts_are_saved(self):
        task_info = {
            "task_method": "open",
            "task_id": "T-002",
            "task": "다운로드 페이지로 이동한다",
            "start_url": f"{self.base_url}/start.html",
            "source_observation_run_id": "RUN-9",
        }
        result = path_executor.execute_path(
            self.tmp_dir,
            "PATHRUN-9",
            task_info,
            llm_call=fake_llm_click_then_finish_success("E-0001"),
            headless=True,
        )

        run_dir = self.tmp_dir / "data" / "path_runs" / "PATHRUN-9"
        result_path = run_dir / "path_result.json"
        self.assertTrue(result_path.exists())

        saved = json.loads(result_path.read_text(encoding="utf-8"))
        self.assertEqual(saved, result)
        self.assertEqual(saved["task_method"], "open")
        self.assertEqual(saved["task_id"], "T-002")

        self.assertTrue((run_dir / "step_001.png").exists())
        self.assertTrue((run_dir / "step_002.png").exists())

        step1_evidence = json.loads((run_dir / "steps" / "step_001.json").read_text(encoding="utf-8"))
        self.assertEqual(step1_evidence["step_no"], 1)
        self.assertIn("elements", step1_evidence)
        self.assertIn("headings", step1_evidence)
        self.assertTrue(any(e["element_id"] == "E-0001" for e in step1_evidence["elements"]))

    # ---- Human Reference 비접근 (프로젝트 관례) ----

    def test_never_opens_human_reference_files(self):
        hr_dir = self.tmp_dir / "data" / "human_reference"
        hr_dir.mkdir(parents=True, exist_ok=True)
        with open(hr_dir / "python_org_v0.1.json", "w", encoding="utf-8") as f:
            json.dump({"pages": []}, f, ensure_ascii=False)

        task_info = {
            "task_method": "constrained",
            "task_id": "T-001",
            "task": "다운로드 페이지로 이동한다",
            "start_url": f"{self.base_url}/start.html",
            "source_observation_run_id": "RUN-HR",
        }

        opened_paths: list[str] = []
        original_open = builtins.open

        def tracking_open(file, *args, **kwargs):
            opened_paths.append(str(file))
            return original_open(file, *args, **kwargs)

        with patch("builtins.open", side_effect=tracking_open):
            path_executor.execute_path(
                self.tmp_dir,
                "PATHRUN-HR",
                task_info,
                llm_call=fake_llm_click_then_finish_success("E-0001"),
                headless=True,
            )

        leaked = [p for p in opened_paths if "human_reference" in p]
        self.assertEqual(leaked, [], f"human_reference 경로가 열렸습니다: {leaked}")

    # =========================================================================
    # v0.1.1: A. Action 전에 Success 여부 우선 판단
    # =========================================================================

    def test_system_prompt_prioritizes_success_check_before_click(self):
        # 별도 API 호출을 추가하지 않고, 기존 SYSTEM_PROMPT 안에서 "클릭 후보를
        # 고르기 전에 이미 목표 상태인지 먼저 판단하라"는 순서를 명시했는지 확인한다.
        self.assertIn("finish_success", path_executor.SYSTEM_PROMPT)
        self.assertIn("판단 순서", path_executor.SYSTEM_PROMPT)
        self.assertIn("먼저", path_executor.SYSTEM_PROMPT)

    def test_no_extra_click_when_already_at_goal_on_first_step(self):
        # fake_llm이 첫 Step에서 바로 finish_success를 선택하면 click이 전혀
        # 실행되지 않고(= 쓸데없는 한 Step 추가 없이) 즉시 종료돼야 한다.
        task_info = {
            "task_method": "constrained",
            "task_id": "T-001",
            "task": "이미 도달한 목표",
            "start_url": f"{self.base_url}/download_target.html",
            "source_observation_run_id": "RUN-A1",
        }
        result = path_executor.execute_path(
            self.tmp_dir,
            "PATHRUN-A1",
            task_info,
            llm_call=fake_llm_always_finish_success,
            headless=True,
        )
        self.assertEqual(result["status"], "success")
        self.assertEqual(result["total_steps"], 1)
        self.assertIsNone(result["steps"][0]["element_id"])

    # =========================================================================
    # v0.1.1: B. Action Outcome Verification
    # =========================================================================

    def test_click_navigation_is_detected_as_url_changed(self):
        task_info = {
            "task_method": "constrained",
            "task_id": "T-001",
            "task": "다운로드 페이지로 이동한다",
            "start_url": f"{self.base_url}/start.html",
            "source_observation_run_id": "RUN-B1",
        }
        result = path_executor.execute_path(
            self.tmp_dir,
            "PATHRUN-B1",
            task_info,
            llm_call=fake_llm_click_then_finish_success("E-0001"),
            headless=True,
        )
        outcome = result["steps"][0]["outcome"]
        self.assertIsNotNone(outcome)
        self.assertTrue(outcome["url_changed"])
        self.assertEqual(outcome["action_effect"], "navigation")
        self.assertIn("start.html", outcome["before_url"])
        self.assertIn("download_target.html", outcome["after_url"])

    def test_click_dom_change_without_navigation_is_detected(self):
        task_info = {
            "task_method": "constrained",
            "task_id": "T-001",
            "task": "숨겨진 링크를 드러낸다",
            "start_url": f"{self.base_url}/spa_toggle.html",
            "source_observation_run_id": "RUN-B2",
        }
        result = path_executor.execute_path(
            self.tmp_dir,
            "PATHRUN-B2",
            task_info,
            llm_call=fake_llm_click_then_finish_success("E-0001"),
            headless=True,
        )
        outcome = result["steps"][0]["outcome"]
        self.assertIsNotNone(outcome)
        self.assertFalse(outcome["url_changed"])
        self.assertTrue(outcome["dom_changed"])
        self.assertEqual(outcome["action_effect"], "dom_changed")

    def test_click_with_no_change_is_detected(self):
        task_info = {
            "task_method": "constrained",
            "task_id": "T-001",
            "task": "아무 효과 없는 버튼을 눌러본다",
            "start_url": f"{self.base_url}/noop_button.html",
            "source_observation_run_id": "RUN-B3",
        }
        result = path_executor.execute_path(
            self.tmp_dir,
            "PATHRUN-B3",
            task_info,
            llm_call=fake_llm_click_then_finish_success("E-0001"),
            headless=True,
        )
        outcome = result["steps"][0]["outcome"]
        self.assertIsNotNone(outcome)
        self.assertFalse(outcome["url_changed"])
        self.assertFalse(outcome["title_changed"])
        self.assertFalse(outcome["dom_changed"])
        self.assertEqual(outcome["action_effect"], "no_observable_change")

    def test_next_prompt_includes_previous_action_outcome(self):
        # click을 선택했다는 사실과 실제로 변화가 있었다는 사실이 분리돼 다음
        # Step의 프롬프트에 그대로 전달되는지 확인한다(no_observable_change를
        # 성공으로 오해하도록 방치하지 않는지가 핵심).
        captured_prompts: list[str] = []

        def spy_llm(system_prompt, user_prompt, schema):
            captured_prompts.append(user_prompt)
            if len(captured_prompts) == 1:
                return {"action": "click", "element_id": "E-0001", "reason": "눌러본다."}
            return {"action": "finish_failure", "element_id": None, "reason": "효과가 없었다."}

        task_info = {
            "task_method": "constrained",
            "task_id": "T-001",
            "task": "아무 효과 없는 버튼을 눌러본다",
            "start_url": f"{self.base_url}/noop_button.html",
            "source_observation_run_id": "RUN-B4",
        }
        path_executor.execute_path(
            self.tmp_dir, "PATHRUN-B4", task_info, llm_call=spy_llm, headless=True
        )

        self.assertEqual(len(captured_prompts), 2)
        second_prompt = captured_prompts[1]
        self.assertIn("관찰된 결과", second_prompt)
        self.assertIn("action_effect=no_observable_change", second_prompt)
        self.assertIn("URL 변경 없음", second_prompt)
        self.assertIn("Title 변경 없음", second_prompt)

    def test_popup_click_reports_popup_blocked(self):
        task_info = {
            "task_method": "constrained",
            "task_id": "T-001",
            "task": "새 탭을 열어보려는 링크를 눌러본다",
            "start_url": f"{self.base_url}/popup_link.html",
            "source_observation_run_id": "RUN-B5",
        }
        result = path_executor.execute_path(
            self.tmp_dir,
            "PATHRUN-B5",
            task_info,
            llm_call=fake_llm_click_then_finish_success("E-0001"),
            headless=True,
        )
        outcome = result["steps"][0]["outcome"]
        self.assertIsNotNone(outcome)
        self.assertEqual(outcome["action_effect"], "popup_blocked")

    # =========================================================================
    # v0.1.1: C. Step latency 측정
    # =========================================================================

    def test_timing_fields_are_saved_per_step_and_aggregated(self):
        task_info = {
            "task_method": "constrained",
            "task_id": "T-001",
            "task": "다운로드 페이지로 이동한다",
            "start_url": f"{self.base_url}/start.html",
            "source_observation_run_id": "RUN-C1",
        }
        result = path_executor.execute_path(
            self.tmp_dir,
            "PATHRUN-C1",
            task_info,
            llm_call=fake_llm_click_then_finish_success("E-0001"),
            headless=True,
        )

        for key in ("total_duration_ms", "total_llm_ms", "total_browser_ms"):
            self.assertIn(key, result)
            self.assertIsInstance(result[key], (int, float))
            self.assertGreaterEqual(result[key], 0)

        required_step_timing_keys = {
            "observe_ms", "llm_ms", "click_ms", "settle_ms",
            "screenshot_ms", "outcome_check_ms", "total_ms",
        }
        for step in result["steps"]:
            self.assertIn("timing", step)
            self.assertEqual(set(step["timing"].keys()), required_step_timing_keys)
            self.assertIsInstance(step["timing"]["observe_ms"], (int, float))
            self.assertIsInstance(step["timing"]["llm_ms"], (int, float))
            self.assertIsInstance(step["timing"]["total_ms"], (int, float))

        # click 단계(step 0)는 click/settle/outcome_check 시간도 채워져야 한다.
        click_timing = result["steps"][0]["timing"]
        self.assertIsNotNone(click_timing["click_ms"])
        self.assertIsNotNone(click_timing["settle_ms"])
        self.assertIsNotNone(click_timing["outcome_check_ms"])
        # finish_success 단계(step 1)는 click을 하지 않았으므로 None이어야 한다.
        finish_timing = result["steps"][1]["timing"]
        self.assertIsNone(finish_timing["click_ms"])
        self.assertIsNone(finish_timing["settle_ms"])
        self.assertIsNone(finish_timing["outcome_check_ms"])


if __name__ == "__main__":
    unittest.main()


class StepEvidenceTest(unittest.TestCase):
    """C1(D-030): 클릭 단계의 직후 화면 저장, 기록 없음 사유, 입력 영역 마스킹. 가짜 결정 함수만 쓴다(LLM 호출 없음).
    fixture 서버 준비만 PathExecutorTestCase에서 빌린다(상속하면 그 테스트들이 한 번 더 돈다)."""
    setUpClass = classmethod(PathExecutorTestCase.setUpClass.__func__)
    tearDownClass = classmethod(PathExecutorTestCase.tearDownClass.__func__)
    setUp = PathExecutorTestCase.setUp
    tearDown = PathExecutorTestCase.tearDown

    def _run(self, page_name, run_id):
        task_info = {"task_method": "constrained", "task_id": "T-001", "task": "다운로드 페이지로 이동한다",
                     "start_url": f"{self.base_url}/{page_name}", "source_observation_run_id": "RUN-C1"}
        return path_executor.execute_path(self.tmp_dir, run_id, task_info,
                                          llm_call=fake_llm_click_then_finish_success("E-0001"), headless=True)

    def test_click_step_saves_after_screenshot_and_other_steps_say_why_not(self):
        result = self._run("start.html", "PATHRUN-C1")
        run_dir = self.tmp_dir / "data" / "path_runs" / "PATHRUN-C1"
        click, finish = result["steps"]
        self.assertEqual(result["evidence_version"], 2)
        self.assertEqual(result["screenshot_policy"]["masked"], "form_fields")
        after = run_dir / "step_001_after.png"
        self.assertTrue(after.exists())
        self.assertEqual(after.read_bytes()[:8], b"\x89PNG\r\n\x1a\n")
        self.assertNotEqual(after.read_bytes(), (run_dir / "step_001.png").read_bytes())  # 다운로드 페이지로 바뀐 화면
        self.assertTrue(click["after_screenshot_path"].endswith("step_001_after.png"))
        self.assertIsNone(click["after_missing_reason"])
        self.assertIsNone(finish["after_screenshot_path"])
        self.assertIn("화면을 바꾸는 행동을 하지 않았습니다", finish["after_missing_reason"])
        self.assertFalse((run_dir / "step_002_after.png").exists())  # 없는 화면을 만들지 않는다

    def test_form_fields_are_masked_in_saved_screenshots(self):
        self._run("form_page.html", "PATHRUN-C2")
        png = (self.tmp_dir / "data" / "path_runs" / "PATHRUN-C2" / "step_001.png").read_bytes()
        from playwright.sync_api import sync_playwright
        import base64
        with sync_playwright() as p:
            b = p.chromium.launch()
            page = b.new_page()
            page.set_content("<canvas id=c></canvas>")
            pixels = page.evaluate("""async (src) => {
                const img = new Image(); img.src = src; await img.decode();
                const c = document.getElementById('c'); c.width = img.width; c.height = img.height;
                const g = c.getContext('2d'); g.drawImage(img, 0, 0);
                const at = (x, y) => Array.from(g.getImageData(x, y, 1, 1).data.slice(0, 3));
                return {input: at(220, 160), textarea: at(220, 280), page: at(700, 400)};
            }""", "data:image/png;base64," + base64.b64encode(png).decode())
            b.close()
        mask = [0x7A, 0x82, 0x7C]
        self.assertEqual(pixels["input"], mask)      # 입력값(SECRET-1234)이 있던 자리
        self.assertEqual(pixels["textarea"], mask)
        self.assertEqual(pixels["page"], [255, 255, 255])  # 본문 바탕은 그대로
