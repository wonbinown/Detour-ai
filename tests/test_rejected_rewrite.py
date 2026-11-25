"""D-090: 검증에서 빠진 과제를 사용자가 문장을 고쳐 다시 확인받는다. 이유는 내부 코드가 아니라 쉬운 말과 고쳐 쓴 예시로 보인다."""
import re
import shutil
import unittest
from pathlib import Path
from unittest.mock import patch

import pytest

from src import diagnosis, diagnosis_view, result_view, task_validator, web_app
from test_diagnosis_flow import ScriptedEngine
from test_r1_review_regressions import new_store, prepared

pytestmark = pytest.mark.unit


class RewriteRejectedTest(unittest.TestCase):
    def setUp(self):
        self.root, self.store = new_store()
        self.addCleanup(shutil.rmtree, self.root, True)
        self.engine = ScriptedEngine(self.root)
        self.worker, _, diag = prepared(self.root, self.store, self.engine)
        self.did = diag["diagnosis_id"]

    def review(self, form):
        self.store.update(self.did, lambda d: diagnosis.apply_task_review(d, {"enabled": ["T-001"], **form}))
        return {t["task_id"]: t for t in self.store.load(self.did)["tasks"]}

    def test_unchanged_rejected_task_cannot_be_turned_on(self):
        with self.assertRaises(diagnosis.ReviewError) as e:
            self.review({"enabled": ["T-001", "T-003"], "goal": {"T-003": "로그인한다 "}})
        self.assertIn("문장을 고쳐야", str(e.exception))

    def test_rejected_task_left_off_stays_rejected(self):
        by = self.review({"goal": {"T-003": "로그인 방법 안내를 찾는다"}})
        self.assertEqual((by["T-003"]["status"], by["T-003"]["goal"]), ("rejected", "로그인한다"))

    def test_rewritten_task_is_revalidated_then_run(self):
        by = self.review({"enabled": ["T-001", "T-003"], "goal": {"T-003": "회원 혜택 안내 화면을 연다"}})
        self.assertEqual((by["T-003"]["status"], by["T-003"]["goal"], by["T-003"]["original_goal"]),
                         ("queued", "회원 혜택 안내 화면을 연다", "로그인한다"))
        self.worker.submit("run", self.did)
        self.assertTrue(self.worker.join_idle(10))
        self.assertIn("회원 혜택 안내 화면을 연다", self.engine.validated_user)  # 고친 문장으로 다시 확인
        self.assertIn("T-003", [r[0] for r in self.engine.ran])
        t3 = next(t for t in self.store.load(self.did)["tasks"] if t["task_id"] == "T-003")
        self.assertEqual(t3["status"], "done")

    def test_rewrite_that_still_fails_is_rejected_again_not_run(self):
        self.review({"enabled": ["T-001", "T-003"], "goal": {"T-003": "로그인해서 내 정보를 본다"}})
        self.worker.submit("run", self.did)
        self.assertTrue(self.worker.join_idle(10))
        self.assertNotIn("T-003", [r[0] for r in self.engine.ran])
        t3 = next(t for t in self.store.load(self.did)["tasks"] if t["task_id"] == "T-003")
        self.assertEqual((t3["status"], t3["validation"]["issues"]), ("rejected", ["requires_restricted_action"]))

    def test_review_page_offers_rewrite_with_plain_reason_and_example(self):
        client = web_app.app.test_client()
        with patch("src.web_app.PROJECT_ROOT", self.root), patch.object(diagnosis, "runtime", lambda r: (self.store, self.worker)):
            body = client.get(f"/d/{self.did}").data.decode("utf-8")
        self.assertIn('data-testid="task-reject"', body)
        self.assertIn("문장 고쳐서 다시 확인", body)
        self.assertIn(result_view.VALIDATION_TEXT["requires_restricted_action"], body)
        self.assertIn("회원가입 방법 안내를 찾는다", body)  # 고쳐 쓴 예시
        self.assertNotIn("requires_restricted_action</", body)
        self.assertNotIn("검증에서 제외", body)


class ReasonTextTest(unittest.TestCase):
    def test_every_validator_issue_code_has_plain_text_and_help(self):
        src = Path(task_validator.__file__).read_text(encoding="utf-8")
        codes = set(re.findall(r'issues\.append\("([a-z_]+)"\)', src))
        self.assertTrue(codes)
        for c in codes:
            self.assertIn(c, result_view.VALIDATION_TEXT, c)  # 영어 코드가 화면에 그대로 나오지 않는다
            self.assertIn(c, diagnosis_view.REASON_HELP, c)
        for c in re.findall(r'warnings\.append\("([a-z_]+)"\)', src):
            self.assertIn(c, diagnosis_view.VALIDATION_TEXT, c)

    def test_restricted_tasks_are_not_suggested_for_human_tests(self):
        self.assertFalse(diagnosis_view.reason_help(["requires_restricted_action"])[0]["human"])
        self.assertTrue(diagnosis_view.reason_help(["needs_text_input"])[0]["human"])
        self.assertEqual(diagnosis_view.reason_help(["unknown_code"])[0]["title"], "unknown_code")  # 모르는 코드는 지어내지 않는다


if __name__ == "__main__":
    unittest.main()
