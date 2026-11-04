"""Task Validator / Outcome Judge / Failure Classification 단위 테스트(fake LLM 주입, 브라우저 없음)."""

import json
import shutil
import tempfile
import unittest
from pathlib import Path

from src import outcome_judge, task_validator

EVIDENCE = {
    "page": {"url": "https://ex.example/", "title": "Example"},
    "elements": [
        {"element_id": "E-0001", "tag": "a", "text": "Downloads", "in_viewport": True},
        {"element_id": "E-0002", "tag": "a", "text": "Documentation", "in_viewport": True},
    ],
    "content_blocks": [{"content_id": "C-0001", "tag": "p", "text": "Get the latest release", "in_viewport": True}],
}


def _criteria_llm(criteria=None):
    calls = []

    def fake(system_prompt, user_prompt, schema):
        calls.append(user_prompt)
        return {"success_criteria": criteria if criteria is not None else [
            {"criterion": "설치 파일을 받을 수 있는 페이지가 열려 있다", "observable_signal": "Download", "evidence_ids": ["E-0001", "E-9999"]}
        ]}

    fake.calls = calls
    return fake


def _task(tid, text, ids=("E-0001",), confidence="high"):
    return {"task_id": tid, "task": text, "confidence": confidence, "evidence_ids": list(ids), "rationale": "r"}


class QuoteCheckTest(unittest.TestCase):
    """실사용(dongyang.ac.kr 자퇴 과제): 판정자가 두 구간을 ';'로 이어 인용해 검증에 실패, '판정 불가'로 잘못 강등됐다."""

    FINAL = {"title": "제적/자퇴", "url": "https://www.dongyang.ac.kr/dmu/4788/subview.do", "headings": ["자퇴안내"],
             "visible_text_excerpt": "자퇴절차\n1. 자퇴원서 작성 및 본인 날인 또는 서명\n2. 보호자 확인"}

    def test_joined_fragments_each_on_screen_are_accepted(self):
        self.assertTrue(outcome_judge._quote_found("자퇴절차; 자퇴원서 작성 및 본인 날인 또는 서명", self.FINAL))
        self.assertTrue(outcome_judge._quote_found("자퇴절차 … 보호자 확인", self.FINAL))

    def test_fragment_not_on_screen_is_still_rejected(self):
        self.assertFalse(outcome_judge._quote_found("자퇴절차; 온라인으로 즉시 처리", self.FINAL))
        self.assertFalse(outcome_judge._quote_found("휴학 신청", self.FINAL))


class TaskValidatorTest(unittest.TestCase):
    def run_validator(self, tasks, llm=None):
        return task_validator.validate_tasks({"run_id": "R1", "task_candidates": tasks}, EVIDENCE, llm_call=llm or _criteria_llm())

    def status_of(self, result, tid):
        return next(s for s in result["task_specs"] if s["task_id"] == tid)

    def test_accepts_goal_with_criteria_and_filters_unknown_criterion_evidence(self):
        r = self.run_validator([_task("T-001", "최신 Python 설치 파일을 받는다")])
        spec = self.status_of(r, "T-001")
        self.assertEqual(spec["status"], "accepted")
        self.assertEqual(spec["success_criteria"][0]["evidence_ids"], ["E-0001"])
        self.assertEqual(spec["goal"], "최신 Python 설치 파일을 받는다")

    def test_rejects_ui_command_restricted_and_unknown_evidence(self):
        r = self.run_validator([
            _task("T-001", "상단의 Downloads 메뉴를 클릭한다"),
            _task("T-002", "회원가입을 완료한다"),
            _task("T-003", "학습 자료를 찾는다", ids=("E-7777",)),
        ])
        self.assertIn("ui_command_not_user_goal", self.status_of(r, "T-001")["validation"]["issues"])
        self.assertIn("requires_restricted_action", self.status_of(r, "T-002")["validation"]["issues"])
        self.assertIn("evidence_missing_or_unknown", self.status_of(r, "T-003")["validation"]["issues"])
        self.assertTrue(all(s["status"] == "rejected" for s in r["task_specs"]))

    def test_rejected_tasks_do_not_call_llm(self):
        llm = _criteria_llm()
        self.run_validator([_task("T-001", "Downloads 버튼을 누른다")], llm)
        self.assertEqual(llm.calls, [])

    def test_duplicate_detected(self):
        r = self.run_validator([_task("T-001", "Python 공식 문서를 찾는다"), _task("T-002", "Python 공식 문서를 찾는다.")])
        self.assertEqual(self.status_of(r, "T-002")["validation"]["duplicate_of"], "T-001")
        self.assertEqual(self.status_of(r, "T-002")["status"], "rejected")

    def test_label_leakage_is_flagged_for_review(self):
        r = self.run_validator([_task("T-001", "Documentation 페이지에서 사용법을 찾는다")])
        spec = self.status_of(r, "T-001")
        self.assertEqual(spec["status"], "needs_review")
        self.assertEqual(spec["validation"]["leaked_labels"], ["Documentation"])

    def test_site_name_is_not_leakage(self):
        """실측 결함 재현(python.org): 로고 링크 'Python'과 페이지 제목의 사이트 이름 때문에
        Task 5개가 전부 needs_review가 됐다. 사이트 이름은 주제어이지 경로 단서가 아니다."""
        page = {"url": "https://www.python.org/", "title": "Welcome to Python.org"}
        elements = [
            {"element_id": "E-0002", "text": "Python", "href": "https://www.python.org/"},
            {"element_id": "E-0010", "text": "Downloads", "href": "https://www.python.org/downloads/"},
        ]
        self.assertEqual(task_validator.find_label_leakage("Python을 배우기 시작할 자료를 찾는다.", elements, page), [])
        self.assertEqual(task_validator.find_label_leakage("Downloads에서 Python을 받는다", elements, page), ["Downloads"])

    def test_no_criteria_means_not_verifiable(self):
        r = self.run_validator([_task("T-001", "최신 Python 설치 파일을 받는다")], _criteria_llm(criteria=[]))
        spec = self.status_of(r, "T-001")
        self.assertEqual(spec["status"], "rejected")
        self.assertIn("no_verifiable_success_criteria", spec["validation"]["issues"])

    def test_save_and_load_spec(self):
        tmp = Path(tempfile.mkdtemp())
        try:
            r = self.run_validator([_task("T-001", "최신 Python 설치 파일을 받는다")])
            task_validator.save_task_specs(tmp, "R1", r)
            spec = task_validator.load_task_spec(tmp, "R1", "T-001")
            self.assertEqual(spec["status"], "accepted")
            self.assertIsNone(task_validator.load_task_spec(tmp, "R1", "T-404"))
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


SPEC = {"task_id": "T-001", "goal": "최신 Python 설치 파일을 받는다", "success_criteria": [
    {"criterion_id": "SC-1", "criterion": "다운로드 페이지가 열려 있다", "observable_signal": "Download"},
    {"criterion_id": "SC-2", "criterion": "최신 버전 번호가 보인다", "observable_signal": "3.x"},
]}
FINAL = {"captured": True, "url": "https://ex.example/downloads/", "title": "Download Python",
         "headings": ["Download the latest version"], "visible_text_excerpt": "Download Python 3.14.0 for Windows",
         "has_password_input": False}


def _path_result(status="success", success=True, final=FINAL, steps=None):
    return {"task_id": "T-001", "task": SPEC["goal"], "status": status, "success": success, "final_state": final,
            "steps": steps if steps is not None else [
                {"step_no": 1, "url": "https://ex.example/", "action": "click", "reason": "EXECUTOR_SECRET_REASONING",
                 "outcome": {"action_effect": "navigation"}},
                {"step_no": 2, "url": "https://ex.example/downloads/", "action": "finish_success",
                 "reason": "EXECUTOR_SECRET_REASONING 완료", "outcome": None}],
            "safety": {"network_guard": {"fetch_failures": 0, "blocked_requests": 0}, "action_gateway_blocks": []}}


def _judge_llm(answers):
    calls = []

    def fake(system_prompt, user_prompt, schema):
        calls.append(user_prompt)
        return {"criteria": [{"criterion_id": cid, "met": met, "evidence_quote": q, "reason": "r"} for cid, met, q in answers]}

    fake.calls = calls
    return fake


class OutcomeJudgeTest(unittest.TestCase):
    def test_success_requires_all_criteria_with_verified_quotes(self):
        llm = _judge_llm([("SC-1", "yes", "Download Python"), ("SC-2", "yes", "Python 3.14.0")])
        j = outcome_judge.judge_outcome(SPEC, _path_result(), llm_call=llm)
        self.assertEqual(j["verdict"], "SUCCESS")
        self.assertTrue(all(r["quote_verified"] for r in j["criteria_results"]))

    def test_fabricated_quote_is_downgraded(self):
        llm = _judge_llm([("SC-1", "yes", "Download Python"), ("SC-2", "yes", "Python 9.99 출시")])
        j = outcome_judge.judge_outcome(SPEC, _path_result(), llm_call=llm)
        self.assertEqual(j["verdict"], "INDETERMINATE")
        self.assertTrue(j["criteria_results"][1]["downgraded_unverified_quote"])

    def test_one_unmet_criterion_is_failure_even_if_executor_claimed_success(self):
        llm = _judge_llm([("SC-1", "yes", "Download Python"), ("SC-2", "no", "Download the latest version")])
        j = outcome_judge.judge_outcome(SPEC, _path_result(status="success", success=True), llm_call=llm)
        self.assertEqual(j["verdict"], "FAILURE")

    def test_judge_prompt_excludes_executor_reasoning(self):
        llm = _judge_llm([("SC-1", "yes", "Download Python"), ("SC-2", "yes", "Python 3.14.0")])
        outcome_judge.judge_outcome(SPEC, _path_result(), llm_call=llm)
        self.assertNotIn("EXECUTOR_SECRET_REASONING", llm.calls[0])
        self.assertIn("<<<PAGE_DATA", llm.calls[0])

    def test_no_spec_or_no_final_state_is_indeterminate(self):
        llm = _judge_llm([])
        self.assertEqual(outcome_judge.judge_outcome(None, _path_result(), llm_call=llm)["verdict"], "INDETERMINATE")
        j = outcome_judge.judge_outcome(SPEC, _path_result(final={"captured": False, "error": "x"}), llm_call=llm)
        self.assertEqual(j["verdict"], "INDETERMINATE")
        self.assertEqual(llm.calls, [])

    def test_login_wall_is_blocked(self):
        final = dict(FINAL, has_password_input=True, visible_text_excerpt="Sign in to continue", title="Sign in")
        llm = _judge_llm([("SC-1", "no", "Sign in"), ("SC-2", "unclear", "")])
        j = outcome_judge.judge_outcome(SPEC, _path_result(status="finished_failure", success=False, final=final), llm_call=llm)
        self.assertEqual(j["verdict"], "BLOCKED")

    def test_invalid_llm_response_is_indeterminate(self):
        j = outcome_judge.judge_outcome(SPEC, _path_result(), llm_call=lambda *a: {"nope": 1})
        self.assertEqual(j["verdict"], "INDETERMINATE")


class FailureClassificationTest(unittest.TestCase):
    def cls(self, pr, verdict):
        return outcome_judge.classify_failure(pr, {"verdict": verdict})

    def test_success_is_not_classified(self):
        self.assertIsNone(self.cls(_path_result(), "SUCCESS")["category"])

    def test_premature_success_is_reasoning_error_not_ux(self):
        c = self.cls(_path_result(status="success", success=True), "FAILURE")
        self.assertEqual(c["category"], "reasoning_error")
        self.assertTrue(c["alternative_explanations"])

    def test_llm_api_failure_is_service_error(self):  # D-044: DETOUR 자체 오류는 환경 문제와 나눈다
        pr = _path_result(status="error", success=False, steps=[
            {"step_no": 1, "url": "u", "action": None, "reason": "LLM 호출 실패: timeout", "outcome": None}])
        self.assertEqual(self.cls(pr, "INDETERMINATE")["category"], "service_error")

    def test_policy_block_is_access_restriction(self):
        pr = _path_result(status="finished_failure", success=False, steps=[
            {"step_no": 1, "url": "u", "action": "click", "reason": "r", "outcome": {"action_effect": "blocked_by_policy"}},
            {"step_no": 2, "url": "u", "action": "finish_failure", "reason": "r", "outcome": None}])
        self.assertEqual(self.cls(pr, "BLOCKED")["category"], "access_restriction")

    def test_click_error_is_action_execution(self):
        pr = _path_result(status="error", success=False, steps=[
            {"step_no": 1, "url": "u", "action": "click", "reason": "r", "outcome": {"action_effect": "error"}}])
        self.assertEqual(self.cls(pr, "FAILURE")["category"], "action_execution_error")

    def test_popup_is_environment_with_ux_alternative(self):
        pr = _path_result(status="finished_failure", success=False, steps=[
            {"step_no": 1, "url": "u", "action": "click", "reason": "r", "outcome": {"action_effect": "popup_blocked"}}])
        c = self.cls(pr, "FAILURE")
        self.assertEqual(c["category"], "environment_failure")
        self.assertTrue(any("potential_ux_friction" in a for a in c["alternative_explanations"]))

    def test_clean_failure_is_only_a_low_confidence_ux_candidate(self):
        pr = _path_result(status="finished_failure", success=False, steps=[
            {"step_no": 1, "url": "u", "action": "click", "reason": "r", "outcome": {"action_effect": "no_observable_change"}},
            {"step_no": 2, "url": "u", "action": "finish_failure", "reason": "r", "outcome": None}])
        c = self.cls(pr, "FAILURE")
        self.assertEqual(c["category"], "potential_ux_friction")
        self.assertEqual(c["confidence"], "low")
        self.assertGreaterEqual(len(c["alternative_explanations"]), 2)

    def test_indeterminate_is_unknown_not_ux(self):
        pr = _path_result(status="finished_failure", success=False)
        self.assertEqual(self.cls(pr, "INDETERMINATE")["category"], "unknown_ambiguous")

    def test_time_budget_is_ambiguous(self):
        self.assertEqual(self.cls(_path_result(status="time_budget_exceeded", success=False), "FAILURE")["category"],
                         "unknown_ambiguous")


class JudgementFileAndExportTest(unittest.TestCase):
    def test_judge_and_classify_writes_record_and_exports_csv(self):
        tmp = Path(tempfile.mkdtemp())
        try:
            run_dir = tmp / "data" / "path_runs" / "PR1"
            run_dir.mkdir(parents=True)
            (run_dir / "path_result.json").write_text(json.dumps(_path_result(), ensure_ascii=False), encoding="utf-8")
            llm = _judge_llm([("SC-1", "yes", "Download Python"), ("SC-2", "yes", "Python 3.14.0")])
            rec = outcome_judge.judge_and_classify(tmp, "PR1", SPEC, llm_call=llm)
            self.assertEqual(rec["judgement"]["verdict"], "SUCCESS")
            self.assertEqual(rec["human_review"]["status"], "not_reviewed")
            self.assertTrue((tmp / "data" / "judgements" / "PR1" / "judgement.json").exists())
            n = outcome_judge.export_for_human_review(tmp, tmp / "review.csv")
            self.assertEqual(n, 1)
            text = (tmp / "review.csv").read_text(encoding="utf-8-sig")
            self.assertIn("human_verdict", text)
            self.assertIn("SUCCESS", text)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
