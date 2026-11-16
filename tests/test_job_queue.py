"""D-044 다중 사용자 진단 대기열(클라우드 모드). Blob은 로컬 폴더(DETOUR_BLOB_DIR), Sandbox는 띄우지 않는다(_launch를 기록만).

- 다른 방문자의 진단이 돌고 있어도 새 진단은 거절되지 않고 대기열에 들어가며, 자리가 비면 먼저 온 순서로 시작한다.
- 여러 인스턴스가 같은 작업·같은 자리를 동시에 잡지 않는다(원자적 할당). 하루 전체 한도도 원자적으로 센다.
- 비정상 종료·버려진 자리는 회수한다. 대기 중 취소, 방문자별 한도·연속 요청 차단.
"""
import json
import os
import shutil
import tempfile
import threading
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

import pytest

from src import cloud_runner, cloud_store, diagnosis, web_app
from tests.test_cloud import reset_instance

pytestmark = pytest.mark.unit


class QueueTestBase(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="queue_"))
        self.root = self.tmp / "web"
        self.launched = []
        self.patches = [
            patch.dict(os.environ, {"DETOUR_BLOB_DIR": str(self.tmp / "blob"), "DETOUR_SYNC_TTL": "0",
                                    "DETOUR_CREATE_INTERVAL": "0", "DETOUR_MAX_ACTIVE": "1"}),  # 이 파일은 자리 1개 전제(기본은 3, D-058)
            patch("src.web_app.PROJECT_ROOT", self.root),
            patch("src.web_app._unsafe_url_reason", lambda url: None),
            patch.object(cloud_runner, "QUEUE_TICK", 0),
            patch.object(cloud_runner.CloudWorker, "_launch", lambda w, name, kind, d: self.launched.append((d["diagnosis_id"], kind))),
        ]
        for p in self.patches:
            p.start()
        for k in ("DETOUR_DAILY_LIMIT", "DETOUR_USER_DAILY_LIMIT", "DETOUR_MAX_WAITING",
                  "DETOUR_MONTHLY_LIMIT", "VERCEL_ENV", "DETOUR_LLM_PROVIDER"):
            os.environ.pop(k, None)
        reset_instance()

    def tearDown(self):
        for p in self.patches:
            p.stop()
        reset_instance()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def visitor(self):
        c = web_app.app.test_client()
        c.environ_base["HTTP_ORIGIN"] = "http://localhost"
        return c

    def create(self, client):
        r = client.post("/diagnoses", data={"url": "https://example.com"})
        return r, (r.headers.get("Location") or "").rstrip("/").rsplit("/", 1)[-1]

    def store(self):
        return diagnosis.runtime(self.root)[0]

    def finish(self, did):
        self.store().update(did, lambda d: d.update(status="completed"))


class MultiVisitorQueueTest(QueueTestBase):
    def test_second_visitor_waits_instead_of_being_rejected_then_starts_in_order(self):
        a, b, c = self.visitor(), self.visitor(), self.visitor()
        ra, da = self.create(a)
        rb, db = self.create(b)
        rc, dc = self.create(c)
        self.assertEqual((ra.status_code, rb.status_code, rc.status_code), (303, 303, 303))
        self.assertEqual(self.launched, [(da, "prepare")])  # 동시 실행 1건: 나머지는 대기
        store, worker = diagnosis.runtime(self.root)
        self.assertEqual((store.load(db)["job"]["state"], store.load(db)["stage"]), ("waiting", "waiting"))
        self.assertEqual((worker.position(db), worker.position(dc)), (1, 2))  # 숫자만
        page = b.get(f"/d/{db}").get_data(as_text=True)
        self.assertIn("앞에 진행 중인 진단이 1개", page)
        self.assertNotIn(da, page)  # 다른 방문자의 진단 정보는 보이지 않는다
        self.assertEqual(c.get(f"/d/{db}").status_code, 404)

        self.finish(da)
        self.assertEqual(b.get(f"/api/diagnoses/{db}").status_code, 200)  # 대기 화면의 상태 물음이 할당을 다시 시도
        self.assertEqual(self.launched[1], (db, "prepare"))
        self.assertEqual(store.load(dc)["job"]["state"], "waiting")
        self.finish(db)
        c.get(f"/api/diagnoses/{dc}")
        self.assertEqual([x[0] for x in self.launched], [da, db, dc])

    @patch.dict(os.environ, {"DETOUR_USER_DAILY_LIMIT": "2"})
    def test_same_visitor_one_at_a_time_and_daily_limits(self):
        a = self.visitor()
        r1, d1 = self.create(a)
        busy, _ = self.create(a)
        self.assertEqual(busy.status_code, 429)
        self.assertIn("이미 진행 중이거나 차례를 기다리는", busy.get_data(as_text=True))
        done = [{"task_id": "T-001", "goal": "g", "status": "done", "enabled": True, "source": "ai"}]  # 결과가 나온 진단만 센다(D-058)
        self.store().update(d1, lambda d: d.update(status="completed", tasks=done))
        r2, d2 = self.create(a)
        self.assertEqual(r2.status_code, 303)
        self.store().update(d2, lambda d: d.update(status="completed", tasks=done))
        over, _ = self.create(a)
        self.assertEqual(over.status_code, 429)
        self.assertIn("오늘 AI 진단 2회를 모두 사용했습니다", over.get_data(as_text=True))
        self.assertEqual(len(diagnosis.DiagnosisStore(self.root).list()), 2)  # 막힌 요청은 진단을 만들지 않는다

    @patch.dict(os.environ, {"DETOUR_DAILY_LIMIT": "3"})
    def test_global_daily_cap_and_rapid_repeat(self):
        clients = [self.visitor() for _ in range(4)]
        codes = []
        for cl in clients:
            r, did = self.create(cl)
            codes.append(r.status_code)
            if r.status_code == 303:
                self.finish(did)
        self.assertEqual(codes, [303, 303, 303, 429])  # 하루 전체 3건
        with patch.dict(os.environ, {"DETOUR_CREATE_INTERVAL": "600", "DETOUR_DAILY_LIMIT": "0"}):
            again, _ = self.create(clients[0])
        self.assertIn("방금 진단을 만들었습니다", again.get_data(as_text=True))

    def test_cancel_while_waiting(self):
        a, b = self.visitor(), self.visitor()
        _, da = self.create(a)
        _, db = self.create(b)
        store, worker = diagnosis.runtime(self.root)
        worker.request_cancel(db)
        self.assertEqual((store.load(db)["status"], store.load(db)["job"]["state"]), ("failed", "cancelled"))
        self.finish(da)
        worker.dispatch()
        self.assertEqual(self.launched, [(da, "prepare")])  # 취소된 작업은 시작하지 않는다


class AtomicAssignmentTest(QueueTestBase):
    def _waiting_diag(self, root: Path) -> str:
        store = diagnosis.DiagnosisStore(root)
        d = store.create("https://example.com", "ws_x")
        store.update(d["diagnosis_id"], lambda x: x.update(job={"kind": "prepare", "seq": 1, "state": "waiting",
                                                                 "enqueued_at": datetime.now(timezone.utc).isoformat()},
                                                            stage="waiting"))
        return d["diagnosis_id"]

    def test_two_instances_never_launch_the_same_job_twice(self):
        """두 인스턴스가 같은 대기 작업을 동시에 본다(각자 기록 사본). 자리가 넉넉해도 한 번만 시작한다."""
        os.environ["DETOUR_MAX_ACTIVE"] = "3"
        r1, r2 = self.tmp / "i1", self.tmp / "i2"
        did = self._waiting_diag(r1)
        shutil.copytree(r1, r2)
        workers = [cloud_runner.CloudWorker(cloud_runner.CloudStore(r), diagnosis.Engine(r)) for r in (r1, r2)]
        gate = threading.Barrier(2)

        def go(w):
            gate.wait()
            w.dispatch()
        ts = [threading.Thread(target=go, args=(w,)) for w in workers]
        [t.start() for t in ts]
        [t.join() for t in ts]
        self.assertEqual(self.launched, [(did, "prepare")])

    def test_slot_is_exclusive_across_instances(self):
        """자리 1개에 서로 다른 작업 둘이 동시에: 하나만 시작하고 다른 하나는 대기로 남는다."""
        r1, r2 = self.tmp / "i1", self.tmp / "i2"
        d1, d2 = self._waiting_diag(r1), self._waiting_diag(r2)
        workers = [cloud_runner.CloudWorker(cloud_runner.CloudStore(r), diagnosis.Engine(r)) for r in (r1, r2)]
        gate = threading.Barrier(2)

        def go(w):
            gate.wait()
            w.dispatch()
        ts = [threading.Thread(target=go, args=(w,)) for w in workers]
        [t.start() for t in ts]
        [t.join() for t in ts]
        self.assertEqual(len(self.launched), 1)

    def test_daily_tickets_are_atomic(self):
        os.environ["DETOUR_DAILY_LIMIT"] = "3"
        workers = [cloud_runner.CloudWorker(cloud_runner.CloudStore(self.tmp / f"i{i}"), diagnosis.Engine(self.tmp / f"i{i}"))
                   for i in range(6)]
        got, gate = [], threading.Barrier(6)

        def go(w, i):
            gate.wait()
            got.append(w._take_daily_ticket(f"D{i}"))
        ts = [threading.Thread(target=go, args=(w, i)) for i, w in enumerate(workers)]
        [t.start() for t in ts]
        [t.join() for t in ts]
        self.assertEqual(sorted(got), [False, False, False, True, True, True])

    def test_abandoned_slot_is_recovered(self):
        """자리를 잡은 인스턴스가 사라졌다: 만료된 자리는 회수해 다음 작업을 시작한다."""
        old = datetime.now(timezone.utc) - timedelta(hours=2)
        cloud_store.create_exclusive(cloud_runner._q("slot-0.json"), json.dumps({
            "sandbox": "gone", "acquired_at": old.isoformat(), "expires_at": (old + timedelta(minutes=45)).isoformat()}).encode())
        did = self._waiting_diag(self.root)
        diagnosis.runtime(self.root)[1].dispatch()
        self.assertEqual(self.launched, [(did, "prepare")])

    def test_live_slot_is_not_stolen(self):
        now = datetime.now(timezone.utc)
        cloud_store.create_exclusive(cloud_runner._q("slot-0.json"), json.dumps({
            "sandbox": "running-elsewhere", "acquired_at": now.isoformat(),
            "expires_at": (now + timedelta(minutes=45)).isoformat()}).encode())
        self._waiting_diag(self.root)
        diagnosis.runtime(self.root)[1].dispatch()
        self.assertEqual(self.launched, [])

    def test_crashed_job_is_failed_safely_and_slot_released(self):
        """Sandbox가 결과 없이 사라졌다(START_GRACE 지남): 진단은 실패로, 자리는 돌려주고 다음 작업이 시작한다."""
        store, worker = diagnosis.runtime(self.root)
        first = self._waiting_diag(self.root)
        worker.dispatch()
        second = self._waiting_diag(self.root)
        worker.dispatch()
        self.assertEqual(len(self.launched), 1)
        past = (datetime.now(timezone.utc) - timedelta(seconds=cloud_runner.START_GRACE + 5)).isoformat(timespec="seconds")
        store.update(first, lambda d: d["cloud_job"].update(started_at=past))
        store._checked.clear()
        worker.dispatch()  # 돌고 있는 작업 확인 → Sandbox 없음·결과 없음 → 실패 처리·자리 반환 → 다음 작업
        self.assertEqual(store.load(first)["status"], "failed")
        self.assertEqual(self.launched[-1], (second, "prepare"))

    def _prepared_long_ago(self, store) -> str:
        """준비가 끝난 진단(ready). 준비 Sandbox 기록(cloud_job)이 남아 있고, 준비는 START_GRACE보다 오래전에 시작했다."""
        did = self._waiting_diag(self.root)
        past = (datetime.now(timezone.utc) - timedelta(seconds=cloud_runner.START_GRACE + 60)).isoformat(timespec="seconds")
        store.update(did, lambda d: d.update(
            status="ready", job={**d["job"], "state": "assigned"},
            cloud_job={"sandbox": "dx-prepare-done", "kind": "prepare", "started_at": past},
            tasks=[{"task_id": f"T-00{i}", "goal": f"과제 {i}", "status": "pending", "source": "ai", "enabled": True}
                   for i in range(1, 6)]))
        return did

    def test_run_started_minutes_after_prepare_is_not_interrupted(self):
        """회귀(2026-11-15 K-MOOC): 과제 검토에 4분 넘게 걸린 뒤 수행을 시작하면, 끝난 준비 Sandbox 기록 때문에
        '결과 없이 사라진 작업'으로 오인해 수행 Sandbox를 띄우기도 전에 과제 5개가 모두 중단됐다."""
        store, worker = diagnosis.runtime(self.root)
        did = self._prepared_long_ago(store)
        store.update(did, lambda d: diagnosis.apply_task_review(d, {"enabled": [f"T-00{i}" for i in range(1, 6)]}))
        store._checked.clear()
        worker.submit("run", did)
        d = store.load(did)
        self.assertEqual(d["status"], "queued")
        self.assertNotIn("interrupt_reason", d)
        self.assertTrue(all(t["status"] == "queued" for t in d["tasks"]))
        self.assertEqual(self.launched[-1], (did, "run"))

    def test_lost_and_unlaunched_jobs_get_their_own_reason(self):
        """시스템 오류를 한 문구로 뭉치지 않는다: 결과 없이 사라진 작업(job_lost)과 시작하지 못한 작업(launch_failed)."""
        store, worker = diagnosis.runtime(self.root)
        did = self._prepared_long_ago(store)
        store.update(did, lambda d: diagnosis.apply_task_review(d, {"enabled": ["T-001"]}))
        worker._fail(did, "run", "진단 작업 환경을 시작하지 못했습니다(RuntimeError). 잠시 뒤 다시 시도해 주세요.")
        d = store.load(did)
        self.assertEqual((d["status"], d["interrupt_reason"]), ("interrupted", "launch_failed"))
        self.assertIn("시작하지 못해", diagnosis.INTERRUPT_TEXT["launch_failed"])
        self.assertIn("결과를 남기지 못하고", diagnosis.INTERRUPT_TEXT["job_lost"])



class ResourceLimitTest(QueueTestBase):
    """D-045: '하루 3건' 하드코딩 제거. 사용자별 한도와 전체 자원(한 달 Sandbox 예산) 한도를 나누고, Preview(개발자 시험)는 따로."""

    def test_defaults_separate_users_resources_and_preview(self):
        self.assertEqual((cloud_runner._monthly_limit(), cloud_runner._daily_limit(), cloud_runner._user_daily_limit(),
                          cloud_runner._min_interval()), (100, 10, 3, 0))  # 간격 0은 이 테스트의 설정
        with patch.dict(os.environ, {"VERCEL_ENV": "preview"}):
            self.assertEqual((cloud_runner._monthly_limit(), cloud_runner._daily_limit(), cloud_runner._user_daily_limit()), (20, 20, 0))
        with patch.dict(os.environ, {"DETOUR_LLM_PROVIDER": "fake"}):
            self.assertTrue(cloud_runner._is_preview())
        with patch.dict(os.environ, {"DETOUR_DAILY_LIMIT": "0", "DETOUR_MONTHLY_LIMIT": "500"}):
            self.assertEqual((cloud_runner._daily_limit(), cloud_runner._monthly_limit()), (0, 500))

    @patch.dict(os.environ, {"DETOUR_MONTHLY_LIMIT": "2", "DETOUR_DAILY_LIMIT": "0"})
    def test_monthly_resource_budget_stops_new_diagnoses_safely(self):
        codes = []
        for cl in [self.visitor() for _ in range(3)]:
            r, did = self.create(cl)
            codes.append(r.status_code)
            if r.status_code == 303:
                self.finish(did)
        self.assertEqual(codes, [303, 303, 429])
        self.assertIn("이번 달 무료 실행 자원", r.get_data(as_text=True))

    @patch.dict(os.environ, {"DETOUR_MONTHLY_LIMIT": "3", "DETOUR_DAILY_LIMIT": "0"})
    def test_monthly_tickets_are_atomic_across_instances(self):
        workers = [cloud_runner.CloudWorker(cloud_runner.CloudStore(self.tmp / f"i{i}"), diagnosis.Engine(self.tmp / f"i{i}"))
                   for i in range(5)]
        got, gate = [], threading.Barrier(5)

        def go(w, i):
            gate.wait()
            got.append(w._take_budget_tickets(f"D{i}"))
        ts = [threading.Thread(target=go, args=(w, i)) for i, w in enumerate(workers)]
        [t.start() for t in ts]
        [t.join() for t in ts]
        self.assertEqual(sum(1 for r in got if r is None), 3)

    def test_prepare_sandbox_gets_a_short_time_limit_and_its_own_name(self):
        self.assertEqual((cloud_runner._timeout("prepare"), cloud_runner._timeout("run")), (900, 2400))
        self.assertIn("DETOUR_SANDBOX_NAME=dx-1", cloud_runner._env_file({"DETOUR_SANDBOX_NAME": "dx-1"}).decode())

    def test_status_polling_does_not_list_blob_while_running(self):
        a = self.visitor()
        _, did = self.create(a)
        calls = []
        real = cloud_store.pull
        from types import SimpleNamespace
        running = SimpleNamespace(get_sandbox=lambda name: SimpleNamespace(status="running", fs=SimpleNamespace(exists=lambda p: False)))
        with patch.object(cloud_store, "pull", lambda root, force=False: calls.append(force) or real(root, force)),                 patch.object(cloud_runner, "_sandbox_api", lambda: running):
            a.get(f"/api/diagnoses/{did}")  # 실행 중(작업 기록 있음): Sandbox에서 상태를 본다
        self.assertEqual(calls, [])
        b = self.visitor()
        _, waiting = self.create(b)
        with patch.object(cloud_store, "pull", lambda root, force=False: calls.append(force) or real(root, force)):
            b.get(f"/api/diagnoses/{waiting}")  # 대기 중: 다른 인스턴스가 맡았는지 보려고 TTL 동기화만
        self.assertEqual(calls, [False])


if __name__ == "__main__":
    unittest.main()
