"""D-058 진단 이용 횟수: 비로그인 하루 3회, 로그인 하루 30회(계정별), 한국 날짜 기준.
결과를 못 받으면(사이트 접속 차단·시스템 오류 등) 돌려주고, 과제가 하나라도 판정까지 끝나면 1회. 이어서 수행은 다시 세지 않는다.
실패를 되풀이하는 남용은 하루 시작 수 상한(한도의 2배)과 전체 자원 예산(실패 포함)으로 막는다.
운영과 같은 조건: 내장 Postgres(로그인 선택 모드) + 클라우드 대기열(Sandbox 실행만 가짜). 유료 호출 없음."""
import os
import re
from unittest.mock import patch

import pytest

from src import cloud_runner, diagnosis
from tests import test_accounts_pg as pgmod
from tests.test_accounts_pg import PgLoginBase

pytest.importorskip("pgserver")
pytestmark = pytest.mark.unit


def setUpModule():
    pgmod.setUpModule()


def tearDownModule():
    pgmod.tearDownModule()


DONE = [{"task_id": "T-001", "goal": "g", "status": "done", "enabled": True, "source": "ai"}]


class QuotaPolicyTest(PgLoginBase):
    @staticmethod
    def left_of(client):
        m = re.search(r'data-testid="quota-note" data-left="(\d+)"', client.get("/diagnoses/new").get_data(as_text=True))
        return int(m.group(1)) if m else None

    def note(self, client):
        page = client.get("/diagnoses/new").get_data(as_text=True)
        m = re.search(r'data-testid="quota-note" data-left="(\d+)" data-limit="(\d+)"', page)
        return (int(m.group(1)), int(m.group(2))) if m else None, page

    def make(self, client):
        r, did = self.create(client)
        self.assertEqual(r.status_code, 303, r.get_data(as_text=True)[:300])
        return did

    def test_guest_refunds_charges_and_resume(self):
        a, store = self.visitor(), diagnosis.runtime(self.root)[0]
        q, page = self.note(a)
        self.assertEqual(q, (3, 3))
        self.assertIn('data-testid="login-benefit"', page)  # 로그인 기능이 켜져 있으니 혜택 안내
        self.assertIn("하루 최대 30회", page)
        d1 = self.make(a)
        store.update(d1, lambda d: d.update(status="failed", error_kind="site_blocked"))  # 사이트 접속 차단
        self.assertEqual(self.note(a)[0], (3, 3))  # 돌려받음
        self.assertIn('data-testid="quota-refunded"', a.get(f"/d/{d1}").get_data(as_text=True))  # 복구 사실 안내
        d2 = self.make(a)
        cloud_runner.CloudWorker._fail(diagnosis.runtime(self.root)[1], d2, "prepare", "작업 환경 시작 실패", system=True)
        self.assertEqual(self.note(a)[0], (3, 3))  # 시스템 오류도 돌려받음
        d3 = self.make(a)
        store.update(d3, lambda d: d.update(status="completed", tasks=[{**DONE[0], "outcome": "failure"}]))
        self.assertEqual(self.note(a)[0], (2, 3))  # 결과가 나오면 과제 성공 여부와 관계없이 1회
        self.assertNotIn('data-testid="quota-refunded"', a.get(f"/d/{d3}").get_data(as_text=True))
        d4 = self.make(a)
        store.update(d4, lambda d: d.update(status="interrupted", interrupt_reason="job_lost", tasks=DONE + [
            {"task_id": "T-002", "goal": "g2", "status": "interrupted", "enabled": True, "source": "ai"}]))
        self.assertEqual(self.note(a)[0], (1, 3))
        a.post(f"/d/{d4}/resume")
        self.assertEqual(store.load(d4)["status"], "queued")
        self.assertEqual(self.note(a)[0], (1, 3))  # 이어서 수행은 다시 세지 않는다
        store.update(d4, lambda d: d.update(status="completed"))
        d5 = self.make(a)
        store.update(d5, lambda d: d.update(status="completed", tasks=DONE))
        q, page = self.note(a)
        self.assertEqual(q, (0, 3))
        self.assertIn("모두 사용했습니다", page)
        self.assertIn('href="/explore"', page)  # 다 쓴 뒤의 대안
        r = self.create(a)[0]
        self.assertEqual(r.status_code, 429)
        self.assertIn("로그인하면 하루 최대 30회", r.get_data(as_text=True))
        self.assertEqual(self.note(self.visitor())[0], (3, 3))  # 다른 방문자는 따로
        for did in (d3, d4, d5):
            store.update(did, lambda d: d.update(cloud_started_day="2000-01-01"))  # 한국 날짜가 바뀌면
        self.assertEqual(self.note(a)[0], (3, 3))

    def test_member_gets_30_per_account(self):
        m = self.visitor()
        m.post("/auth/signup", data={"email": "q30@example.com", "password": "password123", "name": "회원"})
        q, page = self.note(m)
        self.assertEqual(q, (30, 30))
        self.assertIn("오늘 남은 AI 진단", page)
        self.assertNotIn('data-testid="login-benefit"', page)  # 이미 로그인
        did = self.make(m)
        rec = diagnosis.runtime(self.root)[0].load(did)
        self.assertTrue(rec["quota_owner"].startswith("u:"))  # 공간이 아니라 계정으로 센다
        diagnosis.runtime(self.root)[0].update(did, lambda d: d.update(status="completed", tasks=DONE))
        self.assertEqual(self.note(m)[0], (29, 30))
        other = self.visitor()
        other.post("/auth/signup", data={"email": "q30b@example.com", "password": "password123", "name": "다른 회원"})
        self.assertEqual(self.note(other)[0], (30, 30))  # 계정마다 독립

    def test_repeated_failures_cannot_bypass_limits(self):
        a, store = self.visitor(), diagnosis.runtime(self.root)[0]
        for _ in range(cloud_runner._attempt_cap(3)):  # 결과 없는 실패는 돌려주지만
            did = self.make(a)
            store.update(did, lambda d: d.update(status="failed", error_kind="site_blocked"))
        self.assertEqual(self.note(a)[0], (3, 3))
        r = self.create(a)[0]
        self.assertEqual(r.status_code, 429)  # 하루 시작 수 상한(한도의 2배)에서 멈춘다
        self.assertIn("결과를 받지 못한 시도를 포함해", r.get_data(as_text=True))

    @patch.dict(os.environ, {"DETOUR_DAILY_LIMIT": "2"})
    def test_global_budget_counts_failures(self):
        store = diagnosis.runtime(self.root)[0]
        for _ in range(2):
            did = self.make(self.visitor())
            store.update(did, lambda d: d.update(status="failed", error_kind="service"))
        r = self.create(self.visitor())[0]  # 새 방문자라도 전체 예산은 실패를 포함해 센다
        self.assertEqual(r.status_code, 429)
        self.assertIn("오늘 전체 진단 수", r.get_data(as_text=True))


import threading  # noqa: E402

from src import access  # noqa: E402
from tests.test_job_queue import QueueTestBase  # noqa: E402


class ParallelQueueTest(QueueTestBase):
    """D-058 다른 사용자의 진단은 동시에(기본 3건), 넘치면 대기열(실패 아님) → 자리가 나면 자동 시작.
    같은 사용자는 한 번에 1건. 작업 하나가 실패해도 다른 작업은 그대로. Sandbox 실행은 가짜(_launch 기록만)."""

    def setUp(self):
        super().setUp()
        os.environ.pop("DETOUR_MAX_ACTIVE", None)  # 운영 기본값(3)으로

    def test_three_users_run_together_fourth_waits_then_starts(self):
        self.assertEqual(cloud_runner._max_active(), 3)
        clients = [self.visitor() for _ in range(4)]
        out = [None] * 4

        def go(i):
            out[i] = self.create(clients[i])
        ts = [threading.Thread(target=go, args=(i,)) for i in range(4)]
        [t.start() for t in ts]
        [t.join() for t in ts]
        self.assertEqual([r.status_code for r, _ in out], [303] * 4)  # 동시에 들어와도 모두 접수
        dids = [d for _, d in out]
        store, worker = diagnosis.runtime(self.root)
        worker.dispatch()
        running = [d for d, kind in self.launched]
        self.assertEqual(len(running), 3)
        self.assertEqual(len(set(running)), 3)  # 같은 작업을 두 번 띄우지 않는다
        waiting = next(d for d in dids if d not in running)
        rec = store.load(waiting)
        self.assertEqual((rec["status"], rec["job"]["state"]), ("preparing", "waiting"))  # 대기는 실패가 아니다
        self.assertEqual(worker.position(waiting), 3)
        page = clients[dids.index(waiting)].get(f"/d/{waiting}").get_data(as_text=True)
        self.assertIn("앞에 진행 중인 진단이 3개", page)
        self.assertNotIn("진단을 준비하지 못했습니다", page)
        # 대기·진행 중에는 1회를 맡아 둘 뿐(중복 차감 없음), 화면에 그 사실을 밝힌다. 결과를 못 받으면 돌려준다
        self.assertEqual(QuotaPolicyTest.left_of(clients[dids.index(waiting)]), 2)
        self.assertIn("진행 중 1건 포함", clients[dids.index(waiting)].get("/diagnoses/new").get_data(as_text=True))
        self.finish(running[0])
        worker.dispatch()
        self.assertEqual(self.launched[-1], (waiting, "prepare"))  # 자리가 나면 자동 시작

    def test_same_user_double_submit_creates_one(self):
        a = self.visitor()
        a.get("/")
        token = a.get_cookie(access.GUEST_COOKIE).value
        twins = [self.visitor() for _ in range(4)]
        for c in twins:
            c.set_cookie(access.GUEST_COOKIE, token)  # 같은 브라우저에서 동시에 네 번 누름
        codes = []

        def go(c):
            codes.append(self.create(c)[0].status_code)
        ts = [threading.Thread(target=go, args=(c,)) for c in twins]
        [t.start() for t in ts]
        [t.join() for t in ts]
        self.assertEqual(sorted(codes), [303, 429, 429, 429])
        self.assertEqual(len(diagnosis.DiagnosisStore(self.root).list()), 1)

    def test_one_launch_failure_does_not_affect_others(self):
        clients = [self.visitor() for _ in range(3)]
        hold = patch.object(cloud_runner.CloudWorker, "dispatch", lambda w: None)  # 세 건을 모두 접수한 뒤 한꺼번에 배정
        hold.start()
        dids = [self.create(c)[1] for c in clients]
        hold.stop()

        def launch(w, name, kind, d):
            if d["diagnosis_id"] == dids[1]:
                raise RuntimeError("sandbox create failed")
            self.launched.append((d["diagnosis_id"], kind))
        with patch.object(cloud_runner.CloudWorker, "_launch", launch):
            diagnosis.runtime(self.root)[1].dispatch()
        store = diagnosis.runtime(self.root)[0]
        self.assertEqual((store.load(dids[1])["status"], store.load(dids[1])["error_kind"]), ("failed", "service"))
        self.assertEqual({d for d, _ in self.launched}, {dids[0], dids[2]})  # 다른 사용자의 작업은 그대로 시작
        self.assertEqual(QuotaPolicyTest.left_of(clients[1]), 3)  # 실패한 사용자는 횟수를 돌려받는다
