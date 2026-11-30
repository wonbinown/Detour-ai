"""CHALLENGE-01 MVP(D-055): 실제 AI 성공 기록(AWS)을 복제해 챌린지 생성 → 비로그인 플레이 → 결과 → 공개 취소 → 보존 기간 삭제.
실제 Postgres(pgserver). 진단 엔진은 부르지 않는다(저장된 기록만 읽는다)."""
import os
import shutil
import time
import unittest
from datetime import timedelta
from pathlib import Path
from unittest.mock import patch

import pytest

from src import challenge, community_hub, diagnosis, platform_db
from tests.test_accounts_pg import PgLoginBase, setUpModule, tearDownModule  # noqa: F401 — 같은 내장 Postgres

pytestmark = pytest.mark.unit
SRC = Path(__file__).resolve().parents[1] / "data"
RUN = "20261031T144429529810Z_e9095804"  # aws.amazon.com, 판정 SUCCESS, 화면을 바꾼 클릭 3번


def center(box):
    x, y, w, h = box
    return round(x + w / 2), round(y + h / 2)


@unittest.skipUnless((SRC / "path_runs" / RUN).exists(), "실제 실행 기록이 필요합니다")
class ChallengeFlowTest(PgLoginBase):
    def setUp(self):
        super().setUp()
        self.more = patch.dict(os.environ, {"DETOUR_LLM_PROVIDER": "fake"})
        self.more.start()
        with challenge._db(self.root) as conn:
            for t in ("challenge_events", "challenge_metrics", "challenge_attempts", "mission_snapshots", "challenges"):
                conn.execute(f"DELETE FROM {t}")
            conn.commit()
        with community_hub._db(self.root) as conn:
            conn.execute("DELETE FROM hub_reports")
            conn.commit()
        for sub in ("path_runs", "judgements", "friction_analysis"):
            if (SRC / sub / RUN).exists():
                shutil.copytree(SRC / sub / RUN, self.root / "data" / sub / RUN)

    def tearDown(self):
        self.more.stop()
        super().tearDown()

    def owned(self, owner):
        owner.post("/auth/signup", data={"email": f"own{id(self)}@example.com", "password": "password123", "name": "만든이"})
        store = diagnosis.DiagnosisStore(self.root)
        d = store.create("https://aws.amazon.com/", None)
        with owner.session_transaction() as s:
            ws = s["ws"]
        store.update(d["diagnosis_id"], lambda x: x.update(workspace_id=ws, status="completed", tasks=[
            {"task_id": "T-001", "goal": "ec2를 해보고 싶다", "status": "done", "enabled": True, "path_run_id": RUN}]))
        return d["diagnosis_id"]

    def post_events(self, client, cid, aid, *events):
        return client.post(f"/c/{cid}/a/{aid}/events", json={"events": list(events)})

    def test_create_play_compare_withdraw_and_purge(self):
        owner, guest, other = self.visitor(), self.visitor(), self.visitor()
        did = self.owned(owner)
        page = owner.get(f"/d/{did}/challenge").get_data(as_text=True)
        self.assertIn('data-reason="private"', page)  # 공개 전에는 만들 수 없다(이유 표시)
        owner.post(f"/d/{did}/publish", data={"industry": "devtools", "pii_confirmed": "yes"})
        r = owner.post(f"/d/{did}/challenge", data={"task_id": "T-001", "demo": "yes"})
        cid = r.headers["Location"].rsplit("/", 1)[1]
        ch = challenge.get(self.root, cid)
        self.assertEqual(ch["origin_kind"], "user")  # 관리자가 아니면 데모로 표시할 수 없다
        snap = ch["snapshot"]
        self.assertEqual(len(snap["pages"]), 4)
        self.assertTrue(all("?" not in (p["url"] or "") for p in snap["pages"]))  # 쿼리 제거
        self.assertEqual(ch["agent"]["outcome_basis"], "outcome_judge")
        self.assertEqual(snap["judgement"]["verdict"], "SUCCESS")

        # 비로그인 플레이: 동의 없이는 시작 못 함
        self.assertIn("/c/", guest.post(f"/c/{cid}/start", data={"persona": "first_time"}).headers["Location"])
        r = guest.post(f"/c/{cid}/start", data={"persona": "first_time", "consent": "yes"})
        aid = r.headers["Location"].rsplit("/", 1)[1]
        started = time.monotonic()

        def at(ms):  # 사람처럼: 그 시각이 실제로 지난 뒤에 보낸다. 서버는 실제 경과보다 앞선 클라이언트 시각을 믿지 않는다(시간 검증)
            time.sleep(max(0.0, ms / 1000 - (time.monotonic() - started)))
        self.assertEqual(guest.get(f"/c/{cid}/img/0?a={aid}").status_code, 200)
        self.assertEqual(other.get(f"/c/{cid}/img/0?a={aid}").status_code, 404)  # 남의 시도로는 화면을 못 받는다
        self.assertEqual(guest.get(f"/c/{cid}/img/9?a={aid}").status_code, 404)

        pages = snap["pages"]
        un = next(e for e in pages[0]["elements"] if e["id"] != pages[0]["go"]["id"] and e["box"][2] > 20 and e["box"][3] > 10
                  and not (abs(center(e["box"])[0] - center(pages[0]["go"]["box"])[0]) < 30))
        at(900)
        res = self.post_events(guest, cid, aid, {"seq": 1, "cid": "a1", "t_ms": 900, "kind": "click", "x": center(un["box"])[0], "y": center(un["box"])[1]}).get_json()
        self.assertEqual((res["relation"], res["page"]), ("unobserved", 0))  # 미관찰 경로: 실패 아님, 화면 그대로
        res = self.post_events(guest, cid, aid, {"seq": 1, "cid": "a1", "t_ms": 900, "kind": "click", "x": 1, "y": 1}).get_json()
        self.assertEqual(res["last_seq"], 1)  # 같은 순번을 다시 보내도 한 번만
        res = self.post_events(guest, cid, aid, {"seq": 5, "cid": "a5", "t_ms": 1000, "kind": "click", "x": 1, "y": 1}).get_json()
        self.assertEqual(res["last_seq"], 1)  # 순서가 끊긴 이벤트는 받지 않는다
        t, seq = 1500, 1
        for i, pg in enumerate(pages[:-1]):
            seq += 1
            x, y = center(pg["go"]["box"])
            at(t)
            r = self.post_events(guest, cid, aid, {"seq": seq, "cid": f"c{seq}", "t_ms": t, "kind": "click", "x": x, "y": y})
            if r.status_code == 429:  # 초당 5회 제한(사람 속도로는 걸리지 않음): 1초 쉬고 같은 이벤트를 다시 보낸다
                time.sleep(1.05)
                r = self.post_events(guest, cid, aid, {"seq": seq, "cid": f"c{seq}", "t_ms": t, "kind": "click", "x": x, "y": y})
            res = r.get_json()
            self.assertEqual(res["relation"], "on_ai_path")
            t += 1200
        self.assertTrue(res["ended"])
        self.assertEqual(res["result"], "reached")
        self.assertEqual(self.post_events(guest, cid, aid, {"seq": 9, "cid": "z", "t_ms": t, "kind": "click", "x": 1, "y": 1}).status_code, 409)
        a = challenge.get_attempt(self.root, aid)
        self.assertEqual((a["outcome_basis"], a["status"]), ("capture_destination", "finished"))
        m = a["metrics"]
        self.assertEqual((m["human_click_count"], m["unobserved_clicks"], m["on_ai_path_clicks"]), (4, 1, 3))
        self.assertEqual(m["human_first_click_time"], 900)
        result = guest.get(f"/c/{cid}/a/{aid}").get_data(as_text=True)
        self.assertIn("저장된 목적지 화면에 도달함", result)
        self.assertIn("판정 방식 다름", result)
        self.assertIn("측정 방식 다름", result)
        self.assertEqual(other.get(f"/c/{cid}/a/{aid}").status_code, 404)  # 결과는 본인만

        # 진행 중에 원본 공개 취소 → 챌린지 닫힘, 진행 중 시도 무효, 화면 안 나감
        aid2 = guest.post(f"/c/{cid}/start", data={"persona": "familiar", "consent": "yes"}).headers["Location"].rsplit("/", 1)[1]
        owner.post(f"/d/{did}/withdraw")
        self.assertEqual(self.post_events(guest, cid, aid2, {"seq": 1, "cid": "w", "t_ms": 100, "kind": "click", "x": 1, "y": 1}).status_code, 410)
        self.assertEqual(challenge.get_attempt(self.root, aid2)["status"], "voided")
        self.assertEqual(guest.get(f"/c/{cid}/img/0?a={aid2}").status_code, 404)
        self.assertIn('data-testid="challenge-closed"', guest.get(f"/c/{cid}").get_data(as_text=True))

        # 보존 기간: 끝난 지 30일 지나면 시도·지표·이벤트를 지운다. AI 시도는 남는다
        self.assertEqual(challenge.purge(self.root, challenge._now() + timedelta(days=31)), 2)
        self.assertIsNone(challenge.get_attempt(self.root, aid))
        self.assertEqual(challenge.events_of(self.root, aid), [])
        self.assertIsNotNone(challenge.get(self.root, cid)["agent"])

    def test_delete_my_record_and_limits(self):
        owner, guest = self.visitor(), self.visitor()
        did = self.owned(owner)
        owner.post(f"/d/{did}/publish", data={"industry": "devtools", "pii_confirmed": "yes"})
        cid = owner.post(f"/d/{did}/challenge", data={"task_id": "T-001"}).headers["Location"].rsplit("/", 1)[1]
        aid = guest.post(f"/c/{cid}/start", data={"consent": "yes"}).headers["Location"].rsplit("/", 1)[1]
        self.post_events(guest, cid, aid, {"seq": 1, "cid": "g", "t_ms": 500, "kind": "give_up"})
        self.assertIn(aid, guest.get("/challenges/mine").get_data(as_text=True))
        guest.post(f"/challenges/attempts/{aid}/delete")
        self.assertIsNone(challenge.get_attempt(self.root, aid))
        for _ in range(challenge.MAX_DAILY_ATTEMPTS):  # 지운 기록은 세지 않는다
            guest.post(f"/c/{cid}/start", data={"consent": "yes"})
        guest.post(f"/c/{cid}/start", data={"consent": "yes"})
        self.assertIn("하루에", guest.get(f"/c/{cid}").get_data(as_text=True))  # 하루 시도 제한
        listing = guest.get("/challenges").get_data(as_text=True)
        # 데모는 진짜 기록으로만: 운영팀 데모 시드가 없으면 데모 카드도 없다. AI가 먼저 간 사용자 챌린지는
        # '지금 도전할 수 있는 챌린지'에 대표로 나오고, 하나뿐이어도 '없습니다'로 보이지 않는다(D-086)
        self.assertNotIn("/c/ch_demo_", listing)
        self.assertIn(f"/c/{cid}", listing)
        self.assertNotIn('data-testid="no-demo"', listing)


@unittest.skipUnless((SRC / "path_runs" / RUN).exists(), "실제 실행 기록이 필요합니다")
class ChallengeOpsTest(ChallengeFlowTest):
    """운영 안정화(D-055 후속): 챌린지 요청은 Blob 목록을 조회하지 않는다, Cron 삭제는 비밀값으로만, 만료 기록은 숨긴다."""
    test_create_play_compare_withdraw_and_purge = None
    test_delete_my_record_and_limits = None

    def make(self):
        owner, guest = self.visitor(), self.visitor()
        did = self.owned(owner)
        owner.post(f"/d/{did}/publish", data={"industry": "devtools", "pii_confirmed": "yes"})
        cid = owner.post(f"/d/{did}/challenge", data={"task_id": "T-001"}).headers["Location"].rsplit("/", 1)[1]
        return guest, cid

    def test_challenge_requests_do_not_list_blob(self):
        guest, cid = self.make()
        from src import cloud_store
        calls = []
        real = cloud_store._listing
        blob_dir = self.root / "blobstore"
        blob_dir.mkdir()
        with patch.dict(os.environ, {"DETOUR_BLOB_DIR": str(blob_dir)}), \
                patch.object(cloud_store, "_listing", side_effect=lambda: calls.append(1) or real()):
            cloud_store._state["listed_at"] = 0.0
            self.assertEqual(guest.get("/challenges").status_code, 200)
            self.assertEqual(guest.get(f"/c/{cid}").status_code, 200)
            aid = guest.post(f"/c/{cid}/start", data={"consent": "yes"}).headers["Location"].rsplit("/", 1)[1]
            self.assertEqual(guest.get(f"/c/{cid}/play/{aid}").status_code, 200)
            self.assertEqual(guest.get(f"/c/{cid}/img/0?a={aid}").status_code, 200)
            self.post_events(guest, cid, aid, {"seq": 1, "cid": "g", "t_ms": 300, "kind": "give_up"})
            self.assertEqual(guest.get(f"/c/{cid}/a/{aid}").status_code, 200)
            self.assertEqual(guest.get("/challenges/mine").status_code, 200)
            self.assertEqual(calls, [])  # 파일이 있으면 Blob 목록 조회 0회
            aid2 = guest.post(f"/c/{cid}/start", data={"consent": "yes"}).headers["Location"].rsplit("/", 1)[1]
            shot = challenge.get(self.root, cid)["snapshot"]["pages"][1]["shot"]
            (self.root / "data" / "path_runs" / RUN / shot).unlink()  # 이 인스턴스에 아직 없는 파일
            self.assertEqual(guest.get(f"/c/{cid}/img/1?a={aid2}").status_code, 404)
            self.assertEqual(len(calls), 1)  # 그때만 한 번 받으러 간다
        self.assertTrue(challenge.ensure_source_public(self.root, challenge.get(self.root, cid)))  # 진단 파일 없이 Neon 색인으로 판단

    def test_cron_purge_and_expired_records_hidden(self):
        guest, cid = self.make()
        aid = guest.post(f"/c/{cid}/start", data={"consent": "yes"}).headers["Location"].rsplit("/", 1)[1]
        self.post_events(guest, cid, aid, {"seq": 1, "cid": "g", "t_ms": 300, "kind": "give_up"})
        with challenge._db(self.root) as conn:  # 임시 테스트 데이터만: 끝난 시각을 31일 전으로
            conn.execute("UPDATE challenge_attempts SET ended_at = ? WHERE id = ?",
                         (challenge._iso(challenge._now() - timedelta(days=31)), aid))
            conn.commit()
        challenge._purged_at.clear()
        challenge._purged_at[platform_db.database_url() or str(platform_db.db_path(self.root))] = challenge._now()  # 자동 삭제가 아직 안 돈 상태(purge_if_due와 같은 열쇠 — _ready에는 다른 테스트 모듈의 DB도 들어 있을 수 있다)
        self.assertEqual(guest.get(f"/c/{cid}/a/{aid}").status_code, 404)  # 그래도 만료 기록은 안 보인다
        self.assertNotIn(aid, guest.get("/challenges/mine").get_data(as_text=True))
        self.assertEqual(guest.get("/internal/challenge-purge").status_code, 404)  # 비밀값 없으면 없는 주소
        with patch.dict(os.environ, {"CRON_SECRET": "s3cret"}):
            self.assertEqual(guest.get("/internal/challenge-purge", headers={"Authorization": "Bearer wrong"}).status_code, 404)
            r = guest.get("/internal/challenge-purge", headers={"Authorization": "Bearer s3cret"})
        self.assertEqual((r.status_code, r.get_json()["deleted"]), (200, 1))
        self.assertIsNone(challenge.get_attempt(self.root, aid))


if __name__ == "__main__":
    unittest.main()
