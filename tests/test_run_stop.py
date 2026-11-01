"""U7 실행 모니터 — 수행 멈추기(D-040, specs/U7-run-monitor-stop.md).

멈추기는 과제 사이에서만 일어난다: 지금 과제는 끝까지 기록·판정하고, 남은 과제는 '중단됨'으로 둔다.
끝난 결과는 남고, 기존 '이어서 수행'(resume)으로 계속할 수 있다.
"""

import shutil
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import pytest

from src import diagnosis, web_app
from test_diagnosis_flow import ScriptedEngine

pytestmark = pytest.mark.unit


class RunStopTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.root, True)
        self.store = diagnosis.DiagnosisStore(self.root)

    def prepared(self, engine):
        worker = diagnosis.Worker(self.store, engine)
        diag = self.store.create("https://s.example/")
        worker.submit("prepare", diag["diagnosis_id"])
        self.assertTrue(worker.join_idle(10))
        self.store.update(diag["diagnosis_id"], lambda d: diagnosis.apply_task_review(d, {"enabled": ["T-001", "T-002"]}))
        return worker, diag["diagnosis_id"]

    def wait_running(self, did, task_id, timeout=5):
        end = time.time() + timeout
        while time.time() < end:
            d = self.store.load(did)
            if any(t["task_id"] == task_id and t["status"] == "running" for t in d["tasks"]):
                return
            time.sleep(0.02)
        self.fail(f"{task_id}가 수행 중이 되지 않았습니다")

    def test_stop_finishes_current_task_and_skips_the_rest(self):  # AC-1, AC-2
        gate = threading.Event()
        engine = ScriptedEngine(self.root, gate=gate)
        worker, did = self.prepared(engine)
        worker.submit("run", did)
        self.wait_running(did, "T-001")
        worker.request_cancel(did)
        self.assertTrue(worker.cancel_requested(did))
        gate.set()
        self.assertTrue(worker.join_idle(10))
        d = self.store.load(did)
        self.assertEqual(d["status"], "interrupted")
        self.assertEqual(d["interrupt_reason"], "user_cancel")
        by = {t["task_id"]: t for t in d["tasks"]}
        self.assertEqual(by["T-001"]["status"], "done")          # 지금 과제는 끝까지 기록·판정
        self.assertEqual(by["T-002"]["status"], "interrupted")   # 남은 과제는 수행하지 않음
        self.assertEqual([r[0] for r in engine.ran], ["T-001"])
        self.assertFalse(worker.cancel_requested(did))            # 요청은 한 번 쓰고 지운다
        self.assertIn("요청", diagnosis.INTERRUPT_TEXT["user_cancel"])

    def test_resume_after_stop_runs_only_the_rest(self):  # AC-3
        gate = threading.Event()
        engine = ScriptedEngine(self.root, gate=gate)
        worker, did = self.prepared(engine)
        worker.submit("run", did)
        self.wait_running(did, "T-001")
        worker.request_cancel(did)
        gate.set()
        self.assertTrue(worker.join_idle(10))
        self.store.update(did, diagnosis.resume)
        worker.submit("run", did)
        self.assertTrue(worker.join_idle(10))
        d = self.store.load(did)
        self.assertEqual(d["status"], "completed")
        self.assertEqual([r[0] for r in engine.ran], ["T-001", "T-002"])

    def test_stop_before_start_runs_nothing(self):  # AC-4
        engine = ScriptedEngine(self.root)
        worker, did = self.prepared(engine)
        worker.request_cancel(did)
        worker.submit("run", did)
        self.assertTrue(worker.join_idle(10))
        d = self.store.load(did)
        self.assertEqual((d["status"], d["interrupt_reason"]), ("interrupted", "user_cancel"))
        self.assertEqual(engine.ran, [])

    def test_route_marks_waiting_diagnosis_and_page_shows_monitor(self):  # AC-4, AC-5
        engine = ScriptedEngine(self.root)
        worker, did = self.prepared(engine)
        # 다른 진단이 앞에 있어 아직 차례가 아닌 대기 상태를 만든다
        self.store.update(did, lambda d: d.update(status="queued"))
        worker.pending_ids.extend(["D-AHEAD", did])
        client = web_app.app.test_client()
        with patch("src.web_app.PROJECT_ROOT", self.root), patch("src.web_app._diag_runtime", return_value=(self.store, worker)):
            page = client.get(f"/d/{did}").get_data(as_text=True)
            self.assertIn('data-testid="run-monitor"', page)
            self.assertIn('data-testid="cancel-run"', page)
            self.assertIn("마지막 기록", page)
            resp = client.post(f"/d/{did}/cancel", headers={"Origin": "http://localhost"})
            self.assertEqual(resp.status_code, 303)
            d = self.store.load(did)
            self.assertEqual((d["status"], d["interrupt_reason"]), ("interrupted", "user_cancel"))
            page = client.get(f"/d/{did}").get_data(as_text=True)
            self.assertIn("멈춰 달라는 요청으로 멈췄습니다", page)
            self.assertIn("남은 과제 이어서 수행", page)

    def test_route_on_running_shows_stopping_notice(self):  # AC-5
        engine = ScriptedEngine(self.root)
        worker, did = self.prepared(engine)
        self.store.update(did, lambda d: d.update(status="running"))
        client = web_app.app.test_client()
        with patch("src.web_app.PROJECT_ROOT", self.root), patch("src.web_app._diag_runtime", return_value=(self.store, worker)):
            self.assertEqual(client.post(f"/d/{did}/cancel", headers={"Origin": "http://localhost"}).status_code, 303)
            self.assertTrue(worker.cancel_requested(did))
            page = client.get(f"/d/{did}").get_data(as_text=True)
            self.assertIn('data-testid="run-stopping"', page)
            self.assertNotIn('data-testid="cancel-run"', page)
            self.assertEqual(self.store.load(did)["status"], "running")   # 수행 중인 과제를 끊지 않는다


if __name__ == "__main__":
    unittest.main()
