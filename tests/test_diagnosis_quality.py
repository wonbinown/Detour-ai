"""D-044: 진단 로직 회귀 — 실사용 detourai.co.kr 자체 진단(D20261104T135618_bbbd9d, 2026-11-04)에서 드러난 결함.

- 서비스 소개 문장('사용자가 하려는 과제를 찾아 에이전트가 실제로 수행할 수 있는지 확인한다')이 과제가 됐다.
- '로그인 버튼을 찾는다'가 실제 로그인과 혼동돼 검증에서 제외됐다.
- '새 진단'을 눌러 진단 화면으로 갔는데도 이름 명확성 18점과 개선 권고가 나왔다(과제 문장과의 유사성으로 매긴 점수).
"""
import json
import unittest

import pytest

from src import outcome_judge, result_view, step_friction_analyzer as sfa, task_validator
from src.step_friction_analyzer_prompts import LABEL_CLARITY_SYSTEM_PROMPT, build_label_clarity_user_prompt
from src.task_discovery_prompts import SYSTEM_PROMPT as DISCOVERY_PROMPT

pytestmark = pytest.mark.unit

TAGLINE = "웹사이트에서 사용자가 하려는 과제를 찾아, 에이전트가 실제로 수행할 수 있는지 확인합니다."
EVIDENCE = {
    "page": {"url": "https://www.detourai.co.kr/", "title": "DETOUR AI"},
    "elements": [{"element_id": "E-0001", "tag": "a", "role": "link", "text": "새 진단", "href": "/diagnoses", "in_viewport": True},
                 {"element_id": "E-0002", "tag": "a", "role": "link", "text": "로그인", "href": "/login", "in_viewport": True}],
    "content_blocks": [{"content_id": "C-0001", "tag": "p", "text": TAGLINE, "in_viewport": True}],
}
DISCOVERY = {"run_id": "R", "task_candidates": [
    {"task_id": "T-001", "task": "웹사이트에서 사용자가 하려는 과제를 찾아 에이전트가 실제로 수행할 수 있는지 확인한다",
     "confidence": "high", "evidence_ids": ["C-0001"], "rationale": "r"},
    {"task_id": "T-002", "task": "로그인 버튼을 찾는다", "confidence": "medium", "evidence_ids": ["E-0002"], "rationale": "r"},
    {"task_id": "T-003", "task": "내 사이트 진단을 시작하는 화면을 찾는다", "confidence": "high", "evidence_ids": ["E-0001"], "rationale": "r"},
    {"task_id": "T-004", "task": "로그인한다", "confidence": "low", "evidence_ids": ["E-0002"], "rationale": "r"},
]}


def _criteria_llm(*_):
    return {"success_criteria": [{"criterion": "해당 화면이 보인다", "observable_signal": "진단", "evidence_ids": ["E-0001"]}],
            "already_met_on_start_page": False}


class TaskQualityTest(unittest.TestCase):
    def setUp(self):
        self.specs = {s["task_id"]: s for s in task_validator.validate_tasks(DISCOVERY, EVIDENCE, llm_call=_criteria_llm)["task_specs"]}

    def test_service_description_is_not_a_task(self):
        s = self.specs["T-001"]
        self.assertEqual(s["status"], "rejected")
        self.assertIn("meta_goal_not_user_action", s["validation"]["issues"])
        self.assertIn("restates_page_copy", s["validation"]["issues"])

    def test_finding_login_is_not_logging_in(self):
        self.assertNotEqual(self.specs["T-002"]["status"], "rejected")
        self.assertFalse(self.specs["T-002"]["validation"]["requires_restricted_action"])
        self.assertIn("requires_restricted_action", self.specs["T-004"]["validation"]["issues"])

    def test_spec_separates_start_action_and_success(self):
        s = self.specs["T-003"]
        self.assertEqual(s["status"], "accepted")
        self.assertEqual(s["start_condition"]["url"], "https://www.detourai.co.kr/")
        self.assertEqual(s["goal"], "내 사이트 진단을 시작하는 화면을 찾는다")
        self.assertTrue(s["success_criteria"])

    def test_discovery_prompt_forbids_abstract_and_self_description(self):
        for rule in ("[규칙 2] 구체적인 행동", "[규칙 2-1] 사이트가 스스로를 소개하는 문장", "[규칙 2-2] 찾기와 실제로 하기"):
            self.assertIn(rule, DISCOVERY_PROMPT)
        self.assertNotIn("추상화한다", DISCOVERY_PROMPT)


class LabelClarityTest(unittest.TestCase):
    def test_prompt_uses_destination_not_task(self):
        step = {"step_no": 1, "action": "click", "title": "DETOUR AI",
                "outcome": {"url_changed": True, "after_title": "새 진단 — DETOUR AI", "after_url": "https://www.detourai.co.kr/diagnoses"}}
        el = {"element_id": "E-0001", "text": "새 진단", "tag": "a", "role": "link", "href": "/diagnoses"}
        ctx = sfa.label_context(step, el)
        prompt = build_label_clarity_user_prompt(el, ctx)
        self.assertIn("새 진단 — DETOUR AI", prompt)
        self.assertNotIn("목표 Task", prompt)
        self.assertNotIn("고려하지 마라", LABEL_CLARITY_SYSTEM_PROMPT)  # 예전: 실제 목적지를 고려하지 말라고 했다
        seen = {}

        def llm(system, user, schema):
            seen["user"] = user
            return {"score": 90, "reason": "이름과 도착 화면이 맞다"}
        result, errors = sfa.compute_label_clarity(el, llm, ctx)
        self.assertIsNone(errors)
        self.assertEqual((result["basis"], result["destination_known"]), (sfa.LABEL_BASIS, True))


def _run(label_metric, competition=70, steps=None):
    pr = {"path_run_id": "X", "status": "success", "success": True, "start_url": "https://www.detourai.co.kr/",
          "steps": steps or [
              {"step_no": 1, "action": "click", "element_text": "새 진단", "url": "https://www.detourai.co.kr/",
               "outcome": {"action_effect": "navigation", "url_changed": True, "after_url": "https://www.detourai.co.kr/diagnoses"}},
              {"step_no": 2, "action": "finish_success", "url": "https://www.detourai.co.kr/diagnoses", "outcome": None}],
          "final_state": {"captured": True}}
    judgement = {"judgement": {"verdict": "SUCCESS", "criteria_results": [{"criterion": "c", "met": "yes"}]},
                 "failure_classification": {"category": None}}
    friction = {"scoring_version": "heuristic_v0.3", "overall": {}, "steps": [
        {"step_no": 1, "target": {"text": "새 진단", "target_type": "next_action"},
         "metrics": {"target_findability": {"score": 80}, "label_clarity": label_metric,
                     "choice_competition": {"score": competition, "reason": "보이는 요소 41개"}, "visual_clarity": {"score": 70}}}]}
    return result_view.build_result_view({"path_result": pr, "judgement": judgement, "friction": friction}, lambda f: f)


class EvidenceBackedFindingsTest(unittest.TestCase):
    def codes(self, view):
        return [f["code"] for f in view["findings"]]

    def test_old_task_similarity_score_makes_no_finding(self):
        v = _run({"score": 18, "reason": "과제와 관련이 불분명"})  # basis 없음 = 예전 방식
        self.assertNotIn("label_unclear", self.codes(v))
        row = next(r for r in v["heuristics"]["per_step"][0]["rows"] if r[0] == "이름의 명확성")
        self.assertIn("이전 방식", row[2])

    def test_new_low_score_compared_with_destination_is_a_candidate(self):
        v = _run({"score": 20, "reason": "이름과 도착 화면이 다르다", "basis": sfa.LABEL_BASIS})
        self.assertIn("label_unclear", self.codes(v))

    def test_choice_count_alone_is_not_a_problem(self):
        self.assertNotIn("choice_crowded", self.codes(_run({"score": 90, "basis": sfa.LABEL_BASIS}, competition=80)))
        stuck = [{"step_no": 1, "action": "click", "element_text": "메뉴", "url": "u",
                  "outcome": {"action_effect": "no_observable_change", "url_changed": False}},
                 {"step_no": 2, "action": "finish_failure", "url": "u", "outcome": None}]
        self.assertIn("choice_crowded", self.codes(_run({"score": 90, "basis": sfa.LABEL_BASIS}, competition=80, steps=stuck)))


class CauseSeparationTest(unittest.TestCase):
    def test_llm_failure_is_service_error_not_site_or_agent(self):
        pr = {"status": "error", "success": False, "final_state": {"captured": False},
              "steps": [{"step_no": 1, "action": None, "reason": "LLM 호출 실패: timeout", "outcome": None}]}
        c = outcome_judge.classify_failure(pr, {"verdict": "INDETERMINATE"})
        self.assertEqual(c["category"], "service_error")
        cause = result_view.build_cause({"failure_classification": c})
        self.assertEqual(result_view.CAUSE_KIND[cause["code"]], "service")

    def test_judge_call_failure_is_service_error(self):
        j = {"verdict": "INDETERMINATE", "verification_level": "none", "notes": ["판정 호출 실패: Timeout", "유효한 판정 응답을 받지 못했습니다."]}
        pr = {"status": "success", "success": True, "final_state": {"captured": True}, "steps": []}
        self.assertEqual(outcome_judge.classify_failure(pr, j)["category"], "service_error")

    def test_stored_classification_is_recomputed(self):
        pr = {"status": "error", "success": False, "final_state": {"captured": False},
              "steps": [{"step_no": 1, "action": None, "reason": "LLM 호출 실패: x", "outcome": None}]}
        old = {"judgement": {"verdict": "INDETERMINATE", "criteria_results": []},
               "failure_classification": {"category": "environment_failure"}}
        self.assertEqual(outcome_judge.reconcile(old, pr)["failure_classification"]["category"], "service_error")
        self.assertEqual(old["failure_classification"]["category"], "environment_failure")


if __name__ == "__main__":
    unittest.main()
