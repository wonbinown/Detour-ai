"""Friction Analyzer v0.2 회귀 테스트 — 2026-10-26 감사에서 실제 데이터로 확인한 결함을 고정한다.

1. 실패한 실행(finished_failure, repeated_action_detected)의 요약에 "Task 완료 지점에 도달했다"가
   들어가던 결함 (rebodis, jobkorea 실제 사례).
2. 실패한 실행에서 종합 friction이 성공 실행보다 낮게 나오던 문제(kmooc F=20) -> 실패 실행에는
   종합 점수를 내지 않는다.
3. 같은 URL에 머문 Step(SPA DOM 변화)을 되돌아감으로 세던 결함.
4. 독립 판정(judge_verdict)이 Executor 자기 판정보다 우선한다.
"""

import json
import shutil
import tempfile
import unittest
from pathlib import Path

from src import step_friction_analyzer as sfa
from test_step_friction_analyzer import (  # tests/ 는 패키지가 아니라 pytest가 경로에 추가한다
    _el,
    _write_path_run,
    fake_llm_goal_candidates_and_label_score,
    fake_multimodal_good,
)


def _click(step_no, url, eid, text, effect="navigation", after_url=None):
    return {
        "step_no": step_no, "url": url, "title": "t", "action": "click", "element_id": eid, "element_text": text,
        "reason": "r", "screenshot_path": "x", "repeated_action_detected": False,
        "outcome": {"before_url": url, "after_url": after_url or url, "before_title": "t", "after_title": "t",
                    "url_changed": (after_url or url) != url, "title_changed": False, "dom_changed": True,
                    "action_effect": effect},
    }


def _finish(step_no, url, action):
    return {"step_no": step_no, "url": url, "title": "t", "action": action, "element_id": None, "element_text": None,
            "reason": "r", "screenshot_path": "y", "repeated_action_detected": False, "outcome": None}


class FrictionRegressionTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _run(self, run_id, steps, status, success, judge_verdict=None, repeated_last=False):
        elements = {s["step_no"]: [_el("E-0001", "메뉴", y=100), _el("E-0002", "다른 메뉴", y=140)] for s in steps}
        if repeated_last:
            steps[-1]["repeated_action_detected"] = True
        run_dir = _write_path_run(self.tmp, run_id, "제품 정보를 확인한다", steps, elements)
        pr = json.loads((run_dir / "path_result.json").read_text(encoding="utf-8"))
        pr["status"], pr["success"] = status, success
        (run_dir / "path_result.json").write_text(json.dumps(pr, ensure_ascii=False), encoding="utf-8")
        return sfa.analyze_path_run(
            self.tmp, run_id,
            llm_call=fake_llm_goal_candidates_and_label_score(["E-0001"], primary_id="E-0001", score=95),
            multimodal_llm_call=fake_multimodal_good(score=95),
            judge_verdict=judge_verdict,
        )

    def test_failed_run_summary_never_claims_completion(self):
        # rebodis형: 메뉴를 두 번 눌렀지만 변화가 없었고, 에이전트가 실패를 선언.
        steps = [
            _click(1, "https://a.example/", "E-0001", "메뉴", effect="no_observable_change"),
            _click(2, "https://a.example/", "E-0002", "다른 메뉴", effect="no_observable_change"),
            _finish(3, "https://a.example/", "finish_failure"),
        ]
        r = self._run("FAIL1", steps, "finished_failure", False)
        self.assertNotIn("도달했다", r["summary"])
        self.assertNotIn("완료를", r["summary"])
        self.assertIn("실패를 선언", r["summary"])
        self.assertIsNone(r["overall"]["estimated_ux_friction"])
        self.assertEqual(r["overall"]["composite_status"], "withheld_task_not_completed")
        self.assertFalse(r["task_outcome"]["task_completed"])
        # 개별 지표는 보존된다(높은 label 점수가 있어도 종합 점수로 '좋은 UX'처럼 보이지 않음).
        self.assertIsNotNone(r["overall"]["label_clarity"])

    def test_repeated_action_run_summary_never_claims_completion(self):
        # jobkorea형: 같은 클릭 반복으로 중단.
        steps = [
            _click(1, "https://j.example/", "E-0001", "메뉴", after_url="https://j.example/list"),
            _click(2, "https://j.example/list", "E-0001", "메뉴", effect="no_observable_change"),
        ]
        r = self._run("FAIL2", steps, "repeated_action_detected", False, repeated_last=True)
        self.assertNotIn("도달했다", r["summary"])
        self.assertIn("반복", r["summary"])
        self.assertIsNone(r["overall"]["estimated_ux_ease"])

    def test_success_without_judge_is_marked_self_report(self):
        steps = [
            _click(1, "https://s.example/", "E-0001", "메뉴", after_url="https://s.example/info"),
            _click(2, "https://s.example/info", "E-0002", "다른 메뉴", after_url="https://s.example/detail"),
            _finish(3, "https://s.example/detail", "finish_success"),
        ]
        r = self._run("OK1", steps, "success", True)
        self.assertEqual(r["task_outcome"]["completion_basis"], "executor_self_report")
        self.assertIn("독립 확인 전", r["summary"])
        self.assertEqual(r["overall"]["composite_status"], "computed_heuristic_unvalidated")
        self.assertIn("검증되지 않은", r["summary"])

    def test_judge_failure_overrides_executor_success(self):
        steps = [
            _click(1, "https://s.example/", "E-0001", "메뉴", after_url="https://s.example/info"),
            _finish(2, "https://s.example/info", "finish_success"),
        ]
        r = self._run("OK2", steps, "success", True, judge_verdict="FAILURE")
        self.assertFalse(r["task_outcome"]["task_completed"])
        self.assertEqual(r["task_outcome"]["completion_basis"], "independent_judge")
        self.assertIsNone(r["overall"]["estimated_ux_friction"])
        self.assertTrue(r["summary"].startswith("독립 판정: FAILURE."))

    def test_judge_success_allows_confirmed_wording(self):
        steps = [
            _click(1, "https://s.example/", "E-0001", "메뉴", after_url="https://s.example/info"),
            _click(2, "https://s.example/info", "E-0002", "다른 메뉴", after_url="https://s.example/detail"),
            _finish(3, "https://s.example/detail", "finish_success"),
        ]
        r = self._run("OK3", steps, "success", True, judge_verdict="SUCCESS")
        self.assertIn("확인됐다", r["summary"])
        self.assertNotIn("'다", r["summary"])  # 실측: "'수익률순'다(" 조사 오류
        self.assertTrue(r["task_outcome"]["task_completed"])

    def test_zero_click_success_is_not_a_navigation_result(self):
        """실측 결함 재현(stock.naver.com, 2026-10-29): 시작 화면에 이미 목표가 있어 클릭 0회로 SUCCESS.
        Navigation Effort 100점과 종합 점수가 '탐색이 쉬운 사이트'처럼 보였다."""
        r = self._run("ZERO", [_finish(1, "https://s.example/", "finish_success")], "success", True,
                      judge_verdict="SUCCESS")
        self.assertFalse(r["task_outcome"]["navigation_required"])
        self.assertEqual(r["overall"]["composite_status"], "withheld_no_navigation_required")
        self.assertIsNone(r["overall"]["estimated_ux_friction"])
        self.assertIn("시작 페이지에서 이미 목표 상태", r["summary"])

    def test_same_url_dom_change_is_not_backtracking(self):
        path = {"steps": [
            _click(1, "https://spa.example/", "E-0001", "탭 A", effect="dom_changed"),
            _click(2, "https://spa.example/", "E-0002", "탭 B", effect="dom_changed"),
            _finish(3, "https://spa.example/", "finish_success"),
        ]}
        ne = sfa.compute_navigation_effort(path)
        self.assertEqual(ne["backtracking_count"], 0)
        self.assertEqual(ne["same_url_step_count"], 2)
        self.assertEqual(ne["score"], 97)  # click 2회 -> (2-1)*3 감점만

    def test_policy_blocked_click_is_not_ux_penalty(self):
        path = {"steps": [
            _click(1, "https://p.example/", "E-0001", "로그인", effect="blocked_by_policy"),
            _finish(2, "https://p.example/", "finish_failure"),
        ]}
        ne = sfa.compute_navigation_effort(path)
        self.assertEqual(ne["blocked_by_policy_count"], 1)
        self.assertEqual(ne["no_effect_count"], 0)
        self.assertIn("안전 정책 차단 1회", ne["reason"])

    def test_metric_definitions_disclose_heuristic_basis(self):
        steps = [_click(1, "https://s.example/", "E-0001", "메뉴", after_url="https://s.example/x"), _finish(2, "https://s.example/x", "finish_success")]
        r = self._run("DEF", steps, "success", True)
        self.assertFalse(r["validated_human_metric"])
        self.assertEqual(r["metric_definitions"]["target_findability"]["kind"], "rule_heuristic")
        self.assertIn("임의", r["metric_definitions"]["target_findability"]["weights_basis"])


if __name__ == "__main__":
    unittest.main()
