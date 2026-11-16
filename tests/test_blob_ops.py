"""D-060 Blob 고급 작업(Hobby 월 2,000회) 줄이기: Neon 색인·Neon 대기열·하루 한 번 압축·명시적 중단.
로컬 폴더 Blob(DETOUR_BLOB_DIR)의 목록 조회·쓰기 횟수를 세어 확인한다. 내장 Postgres로 운영(Neon)과 같은 조건."""
import contextlib
import os
from unittest.mock import patch

import pytest

from src import cloud_runner, cloud_store, diagnosis, platform_db
from tests import test_accounts_pg as pgmod
from tests.test_accounts_pg import PgLoginBase

pytest.importorskip("pgserver")
pytestmark = pytest.mark.unit


def setUpModule():
    pgmod.setUpModule()


def tearDownModule():
    pgmod.tearDownModule()


class BlobOpsTest(PgLoginBase):
    def setUp(self):
        super().setUp()
        self.more = patch.dict(os.environ, {"DETOUR_SYNC_INDEX": "on", "DETOUR_QUEUE_KV": "db", "DETOUR_SYNC_TTL": "0"})
        self.more.start()
        with contextlib.closing(cloud_store._db(self.root)) as conn:
            conn.execute("DELETE FROM queue_kv")
            conn.execute("DELETE FROM blob_sync_index")
            conn.commit()
        cloud_store._state.update(applied=set(), listed_at=0.0, synced={}, outage_at=0.0, blob_listed_at=0.0, probe_ok_at=0.0)
        self.ops = {"list": 0, "put": 0}
        real_q, real_p = cloud_store._DirBlob.query_blobs, cloud_store._DirBlob.put_blob

        def q(blob, *a, **k):
            self.ops["list"] += 1
            return real_q(blob, *a, **k)

        def p(blob, *a, **k):
            self.ops["put"] += 1
            return real_p(blob, *a, **k)
        self.cnt = [patch.object(cloud_store._DirBlob, "query_blobs", q), patch.object(cloud_store._DirBlob, "put_blob", p)]
        for x in self.cnt:
            x.start()

    def tearDown(self):
        for x in self.cnt:
            x.stop()
        self.more.stop()
        super().tearDown()

    def advanced(self):
        return self.ops["list"] + self.ops["put"]

    def test_queue_records_live_in_neon_and_stay_atomic(self):
        path = "queue/test/slot-0.json"
        e1 = cloud_store.create_exclusive(path, b'{"a": 1}')
        self.assertIsNotNone(e1)
        self.assertIsNone(cloud_store.create_exclusive(path, b'{"a": 2}'))  # 이미 있으면 실패(원자적)
        self.assertEqual(cloud_store.read_entry(path), (b'{"a": 1}', e1))
        self.assertFalse(cloud_store.delete_if(path, "wrong"))  # 다른 인스턴스가 다시 잡았으면 지우지 않는다
        self.assertTrue(cloud_store.delete_if(path, e1))
        self.assertIsNone(cloud_store.read_entry(path))
        self.assertEqual(self.advanced(), 0)  # Blob 고급 작업 0회

    def test_page_views_and_posts_do_not_list_blob(self):
        a = self.visitor()
        a.get("/")  # 처음: 색인이 비어 Blob 목록으로 한 번 채운다
        seeded = self.ops["list"]
        self.assertLessEqual(seeded, 1)
        for _ in range(5):
            a.get("/diagnoses")
            a.get("/explore")
        a.post("/auth/login", data={"email": "none@example.com", "password": "x"})  # 예전에는 POST마다 목록 조회
        self.assertEqual(self.ops["list"], seeded)  # 페이지 조회·POST는 Neon 색인만 읽는다

    def test_other_instance_receives_records_through_index(self):
        a = self.visitor()
        r, did = self.create(a)
        self.assertEqual(r.status_code, 303)
        lists = self.ops["list"]
        cloud_store._state.update(applied=set(), listed_at=0.0, synced={}, blob_listed_at=1e18)  # 새 인스턴스(Blob 목록 확인 직후로 둠)
        for f in (self.root / "data" / "diagnoses").glob("*"):
            for x in f.glob("*"):
                x.unlink()
            f.rmdir()
        self.assertGreater(cloud_store.pull(self.root, force=True), 0)  # 색인으로 받아 펼친다
        self.assertEqual(self.ops["list"], lists)  # Blob 목록 없이
        self.assertIsNotNone(diagnosis.DiagnosisStore(self.root).load(did))

    def test_one_diagnosis_flow_costs_few_advanced_ops(self):
        """진단 하나: 만들기(POST) → 준비 끝(Sandbox 결과) → 과제 시작(POST) → 수행 끝. Sandbox는 가짜(_launch 기록)."""
        a = self.visitor()
        a.get("/")
        start = self.advanced()
        r, did = self.create(a)
        store, worker = diagnosis.runtime(self.root)
        store.update(did, lambda d: d.update(status="ready", tasks=[
            {"task_id": "T-001", "goal": "g", "status": "pending", "enabled": True, "source": "ai"}]))
        cloud_store.pull(self.root, force=True, blob=True)  # 준비 Sandbox 끝 확인(웹이 Blob 목록 1회)
        a.post(f"/d/{did}/start", data={"enabled": ["T-001"]})
        cloud_store.pull(self.root, force=True, blob=True)  # 수행 Sandbox 끝 확인
        for _ in range(3):
            a.get(f"/d/{did}")
        used = self.advanced() - start
        # 웹 쪽 고급 작업: 기록 올리기(put) 몇 번 + 작업 끝 확인 목록 2번. 대기열(한도표·작업표·자리)은 Neon이라 0.
        # Sandbox 쪽은 결과 올리기 put 2번이 더해진다. 예전(약 22회)보다 크게 줄었는지만 넉넉히 확인한다
        self.assertLessEqual(used, 8, self.ops)

    @patch.dict(os.environ, {"DETOUR_STORAGE_PAUSED": "1"})
    def test_explicit_pause_calls_no_blob_and_refuses_new_diagnosis(self):
        a = self.visitor()
        page = a.get("/diagnoses").get_data(as_text=True)
        self.assertIn('data-testid="storage-outage"', page)  # 기록은 남아 있다는 공지
        self.assertNotIn('data-testid="quota-note"', page)  # 새 진단이 되는 것처럼 보이지 않게
        r, _ = self.create(a)
        self.assertEqual(r.status_code, 503)
        self.assertEqual(cloud_store.pull(self.root, force=True, blob=True), 0)
        self.assertEqual(self.advanced(), 0)  # 멈춘 동안 Blob을 부르지 않는다

    def test_compaction_only_from_daily_cron(self):
        with patch.object(cloud_store, "COMPACT_AFTER", 0), patch.object(cloud_store, "COMPACT_MIN_AGE", -10):
            a = self.visitor()
            a.get("/")
            before = self.ops["list"]
            self.create(a)
            self.assertEqual(self.ops["list"], before)  # 올릴 때 압축 목록 조회 없음
            with patch.dict(os.environ, {"CRON_SECRET": "s"}):
                r = a.get("/internal/challenge-purge", headers={"Authorization": "Bearer s"})
            self.assertEqual(r.status_code, 200)
            self.assertTrue(r.get_json()["compacted"])
            self.assertEqual(self.ops["list"] - before, 1)  # 하루 한 번 목록 1회(합치기 전 받기는 Neon 색인으로)
            with contextlib.closing(platform_db.account_db(self.root)) as conn:
                kinds = {row["kind"] for row in conn.execute("SELECT kind FROM blob_sync_index").fetchall()}
            self.assertIn("b", kinds)  # 색인이 압축본을 안다
