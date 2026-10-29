"""독립 검토(2026-10-29, 5개 관점 + 반박 검증)에서 확인된 결함의 회귀 테스트.

각 테스트 이름 옆 주석은 검토 항목 번호(docs/TRACEABILITY.md의 R-번호)다.
"""

import json
import os
import shutil
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import pytest

from src import llm_client, result_view, step_friction_analyzer as sfa, task_validator as tv

pytestmark = pytest.mark.unit


def _view(path_result, judgement=None, friction=None):
    pr = {"path_run_id": "X", "task": "t", "start_url": "https://s.example/", **path_result}
    return result_view.build_result_view({"path_result": pr, "judgement": judgement, "friction": friction}, lambda f: f)


def _judgement(verdict, category=None, alternatives=None):
    return {"judgement": {"verdict": verdict, "criteria_results": [], "notes": []},
            "failure_classification": {"category": category, "confidence": "low", "rationale": "r",
                                       "alternative_explanations": alternatives or []}}


CLICK_NAV = {"step_no": 1, "url": "https://s.example/", "action": "click", "element_text": "요금",
             "outcome": {"action_effect": "navigation"}}
FINISH_OK = {"step_no": 2, "url": "https://s.example/p", "action": "finish_success"}
FINISH_FAIL = {"step_no": 2, "url": "https://s.example/p", "action": "finish_failure"}
LEGACY_V01_FRICTION = {  # heuristic_v0.1 저장본: composite_status 없음, 실패 실행에도 종합 점수가 저장돼 있음
    "scoring_version": "heuristic_v0.1",
    "overall": {"analysis_complete": True, "estimated_ux_ease": 80, "estimated_ux_friction": 20,
                "navigation_effort": 88},
    "navigation_effort_detail": {"backtracking_count": 1},
    "steps": [],
}


class ReportHeuristicsTest(unittest.TestCase):
    def test_legacy_failed_run_shows_no_composite(self):  # R-04, R-12, R-25, R-29
        v = _view({"steps": [CLICK_NAV, FINISH_FAIL], "success": False, "status": "finished_failure"},
                  friction=LEGACY_V01_FRICTION)
        self.assertIsNone(v["heuristics"]["friction"])
        self.assertIn("독립 판정이 없는", v["heuristics"]["withheld"])

    def test_failed_run_with_judge_shows_no_composite(self):
        v = _view({"steps": [CLICK_NAV, FINISH_FAIL], "success": False}, _judgement("FAILURE", "potential_ux_friction"),
                  LEGACY_V01_FRICTION)
        self.assertIsNone(v["heuristics"]["friction"])
        self.assertIn("도달하지 못한", v["heuristics"]["withheld"])

    def test_zero_click_has_no_scores_at_all(self):  # R-00, R-08, R-11, R-30
        friction = {"scoring_version": "heuristic_v0.2", "overall": {"composite_status": "computed_heuristic_unvalidated",
                    "estimated_ux_friction": 33, "navigation_effort": 100}, "steps": [
                    {"metrics": {"target_findability": {"score": 49}, "label_clarity": {"score": 68},
                                 "choice_competition": {"score": 69}, "visual_clarity": {"score": 88}},
                     "target": {"text": "수익률순", "target_type": "goal_completion"}}]}
        v = _view({"steps": [{"step_no": 1, "url": "https://s.example/", "action": "finish_success"}], "success": True},
                  _judgement("SUCCESS"), friction)
        h = v["heuristics"]
        self.assertFalse(v["verdict"]["navigation_required"])
        self.assertEqual((h["friction"], h["navigation_effort"], h["per_step"]), (None, None, []))

    def test_navigation_effort_uses_recomputed_counts(self):  # R-05
        v = _view({"steps": [CLICK_NAV, FINISH_OK], "success": True}, _judgement("SUCCESS"), LEGACY_V01_FRICTION)
        self.assertEqual(v["heuristics"]["navigation_effort"], sfa.compute_navigation_effort(
            {"steps": [CLICK_NAV, FINISH_OK]})["score"])
        self.assertNotEqual(v["heuristics"]["navigation_effort"], 88)

    def test_stored_summary_is_not_rendered(self):  # R-07, R-16
        self.assertNotIn("summary", _view({"steps": [CLICK_NAV, FINISH_OK]}, friction={"summary": "'수익률순'다"}))


class ZeroClickVerdictTest(unittest.TestCase):
    def test_zero_click_without_judge_is_not_called_confirmed(self):  # R-01, R-06, R-28
        v = _view({"steps": [{"step_no": 1, "url": "https://s.example/", "action": "finish_success"}], "success": True})
        self.assertFalse(v["verdict"]["navigation_required"])
        self.assertFalse(v["verdict"]["zero_click_confirmed"])
        text = " ".join(f["title"] + f["evidence"] for f in v["findings"])
        self.assertNotIn("독립 판정도", text)
        self.assertIn("확인되지 않았습니다", text)

    def test_zero_click_judge_failure_is_a_real_failure(self):
        v = _view({"steps": [{"step_no": 1, "url": "https://s.example/", "action": "finish_success"}], "success": True},
                  _judgement("FAILURE", "reasoning_error"))
        self.assertTrue(v["verdict"]["navigation_required"])

    def test_friction_summary_wording_depends_on_judge(self):
        steps = [{"step_no": 1, "url": "https://s.example/", "title": "t", "action": "finish_success", "element_id": None,
                  "element_text": None, "reason": "r", "repeated_action_detected": False, "outcome": None}]
        overall = sfa.compute_overall([], sfa.compute_navigation_effort({"steps": steps}), task_completed=True,
                                      navigation_required=False)
        self.assertIsNone(overall["navigation_effort"])
        self.assertNotIn("navigation_effort", overall["missing_metrics"])
        ne = sfa.compute_navigation_effort({"steps": steps})
        self.assertIn("독립 확인 전", sfa.build_summary("t", [], overall, ne, "success", None))
        self.assertIn("독립 판정 확인", sfa.build_summary("t", [], overall, ne, "success", "SUCCESS"))


class ReportCopyTest(unittest.TestCase):
    def test_codes_translated_in_cause(self):  # R-14
        v = _view({"steps": [CLICK_NAV, FINISH_FAIL]}, _judgement("FAILURE", "potential_ux_friction",
                  ["reasoning_error(목표 해석 오류)", "perception_error"]))
        self.assertEqual(v["cause"]["alternatives"], ["에이전트의 판단 오류(목표 해석 오류)", "화면 내용을 잘못 읽음"])

    def test_no_element_ids_as_names(self):  # R-09, R-18
        v = _view({"steps": [{"step_no": 1, "url": "https://s.example/", "action": "click", "element_id": "E-0042",
                              "element_text": "", "outcome": {"action_effect": "no_observable_change"}}, FINISH_FAIL]})
        page_text = json.dumps(v, ensure_ascii=False)
        self.assertNotIn("E-0042", page_text)
        self.assertIn("이름 없는 요소 클릭", v["journey"][0]["label"])
        self.assertNotIn("‘이름 없는 요소’", page_text)

    def test_error_steps_hide_raw_api_text(self):  # R-19, R-31
        secret_ish = "LLM 호출 실패: OPENAI_API_KEY 환경변수가 없습니다"
        v = _view({"status": "error", "stop_reason": secret_ish,
                   "steps": [{"step_no": 1, "url": "https://s.example/", "action": None, "reason": secret_ish}]})
        self.assertEqual(v["journey"][0]["label"], "다음 행동을 정하지 못함")
        self.assertIsNone(v["journey"][0]["reason"])
        self.assertNotIn("OPENAI_API_KEY", v["executor"]["stop_reason"])

    def test_findings_never_empty(self):  # R-10, R-20
        for verdict in ("FAILURE", "INDETERMINATE", None):
            v = _view({"steps": [CLICK_NAV, FINISH_FAIL]}, _judgement(verdict) if verdict else None)
            self.assertTrue(v["findings"], verdict)

    def test_label_clarity_title_has_no_particle_guess(self):  # R-17
        friction = {"steps": [{"metrics": {"target_findability": {"score": 50}, "label_clarity": {"score": 20, "reason": "모호"},
                                           "choice_competition": {"score": 10}, "visual_clarity": {"score": 80}},
                               "target": {"text": "CUSTOMER", "target_type": "navigation"}}]}
        v = _view({"steps": [CLICK_NAV, FINISH_OK], "success": True}, _judgement("SUCCESS"), friction)
        titles = [f["title"] for f in v["findings"]]
        self.assertIn("‘CUSTOMER’ — 이름이 목적을 잘 설명하지 못할 수 있습니다", titles)

    def test_environment_finding_does_not_repeat_rationale(self):  # R-22
        j = _judgement("FAILURE", "environment_failure")
        j["failure_classification"]["rationale"] = "LLM API 호출이 실패해 실행이 중단됐습니다(인프라 문제)."
        v = _view({"steps": [CLICK_NAV, FINISH_FAIL]}, j)
        env = next(f for f in v["findings"] if "환경 문제" in f["title"])
        self.assertNotEqual(env["evidence"], j["failure_classification"]["rationale"])


class LeakageTest(unittest.TestCase):  # R-03
    def test_fragment_menu_and_title_listed_menu_are_leaks(self):
        self.assertEqual(tv.find_label_leakage("Find the Pricing section",
                                               [{"text": "Pricing", "href": "https://acme.io/#pricing"}],
                                               {"url": "https://acme.io/", "title": "Acme"}), ["Pricing"])
        self.assertEqual(tv.find_label_leakage("로켓배송 상품 목록으로 이동", [{"text": "로켓배송", "href": "/np/x"}],
                                               {"url": "https://www.coupang.com/", "title": "쿠팡! | 로켓배송으로"}), ["로켓배송"])

    def test_missing_page_does_not_exempt_root_links(self):
        self.assertEqual(tv.find_label_leakage("Find Pricing", [{"text": "Pricing", "href": "https://x.io/"}], None),
                         ["Pricing"])


class DeadlineTest(unittest.TestCase):  # R-02
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def test_abandoned_call_is_daemon_and_late_usage_is_recorded(self):
        release = threading.Event()
        late = []

        def slow():
            release.wait(5)
            return "late-response"

        t0 = time.perf_counter()
        with self.assertRaises(llm_client.LLMDeadlineExceeded):
            llm_client._call_with_deadline(slow, 0.2, on_late=late.append)
        self.assertLess(time.perf_counter() - t0, 1.5)
        worker = next(t for t in threading.enumerate() if t.name == "llm-call")
        self.assertTrue(worker.daemon, "버려진 호출이 프로세스 종료를 막지 않아야 한다")
        release.set()
        worker.join(2)
        self.assertEqual(late, ["late-response"])

    def test_deadline_error_is_not_retried(self):
        calls = []

        def fn():
            calls.append(1)
            raise llm_client.LLMDeadlineError("상한 초과")

        with patch.object(sfa, "RETRY_BACKOFF_SECONDS", 0):
            raw, errors = sfa._with_retry(fn, lambda r: [])
        self.assertIsNone(raw)
        self.assertEqual(len(calls), 1)
        self.assertIn("상한 초과", errors[0])
