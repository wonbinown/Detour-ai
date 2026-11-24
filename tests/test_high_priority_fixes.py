"""D-073 높음 우선 수정의 회귀 테스트.

1. 사이트 카탈로그·프로젝트 분류·공동 연구는 계정 저장소(운영: Neon)에 있어 새 인스턴스(SQLite 색인 삭제)에도 남는다.
2. '운영자라고 밝힌' 사용자의 문제 상태 기록은 공식 상태를 바꾸지 않는다.
3. 과제 세트 다시 진단도 새 진단과 같은 한도 관문을 거친다.
4. 보기 전용(viewer) 멤버는 기능 실험실에서 쓰기 요청을 할 수 없다.
5. 진단 목록은 내 진단을 limit개까지 센다(전체 최신 N개를 자른 뒤 거르지 않는다).
6. 로그인하면 이 브라우저의 익명 과제 세트·챌린지 시도·이미지 분석도 계정으로 옮긴다.
실제 Postgres(pgserver 내장)를 쓰고 LLM은 부르지 않는다."""
import contextlib
import os
import secrets
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import pytest

from src import access, catalog, challenge, community, community_hub, diagnosis, image_ux, platform_db, task_sets, web_app
from tests.test_accounts_pg import PgLoginBase, setUpModule, tearDownModule  # noqa: F401 — 같은 내장 Postgres
from tests.test_job_queue import QueueTestBase

pytestmark = pytest.mark.unit
ADMIN = {"id": "user_admin_d068", "email": "admin-d068@example.com"}


def _new_instance(root: Path) -> None:
    """Vercel 새 인스턴스: 파일에서 다시 세는 SQLite 색인이 없다."""
    for f in root.glob("data/detour.db*"):
        f.unlink()


class CatalogInAccountStoreTest(PgLoginBase):
    def setUp(self):
        super().setUp()
        self.more = patch.dict(os.environ, {"DETOUR_PLATFORM_ADMINS": ADMIN["email"]})
        self.more.start()
        self.tag = secrets.token_hex(4)  # 같은 내장 Postgres를 여러 테스트가 쓴다

    def tearDown(self):
        self.more.stop()
        super().tearDown()

    def _approved_site(self) -> str:
        sid = catalog.suggest_site(self.root, "user_suggester", f"Persist {self.tag}", "public", [f"https://persist-{self.tag}.go.kr"])
        _new_instance(self.root)
        self.assertEqual(catalog.get_site(self.root, sid, ADMIN)["status"], "pending")  # 제안이 인스턴스를 넘어 남는다
        catalog.review_site(self.root, ADMIN, sid, "approved")
        return sid

    def test_site_suggestion_and_approval_survive_new_instance(self):
        sid = self._approved_site()
        _new_instance(self.root)
        found = catalog.list_sites(self.root, q=f"PERSIST {self.tag}".upper())  # Postgres에서도 대소문자를 가리지 않는다
        self.assertEqual([r["id"] for r in found["rows"]], [sid])

    def test_research_group_survives_new_instance(self):
        sid = self._approved_site()
        gid = community.create_group(self.root, "user_coord", f"연구 {self.tag}", "같은 과제를 여러 기관 사이트에서 비교합니다.",
                                     [sid], "2026-01-01", "2099-12-31", ["review"])
        _new_instance(self.root)
        self.assertEqual(community.group_role(self.root, gid, "user_coord"), "coordinator")
        self.assertEqual([s["id"] for s in community.get_group(self.root, gid)["sites"]], [sid])

    def test_project_category_survives_new_instance(self):
        guest = self.visitor()
        _, did = self.create(guest)
        ws = diagnosis.DiagnosisStore(self.root).load(did)["workspace_id"]
        [project] = platform_db.list_projects(self.root, ws)
        self.assertEqual(project["category"], "uncategorized")
        catalog.set_project_category(self.root, None, project["id"], "education")
        _new_instance(self.root)
        self.assertEqual(platform_db.list_projects(self.root, ws)[0]["category"], "education")
        self.assertEqual(platform_db.get_project(self.root, project["id"], workspace_id=ws)["category"], "education")
        with self.assertRaises(catalog.CatalogError):
            catalog.set_project_category(self.root, None, "no-such-project", "education")


class OperatorClaimTest(PgLoginBase):
    def _add(self, did, status, as_operator, at):
        with community_hub._db(self.root) as conn:
            conn.execute("INSERT INTO hub_issue_status VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                         (f"s_{secrets.token_hex(6)}", did, "T1#f1", status, None, "u1", "이름", 1 if as_operator else 0, at))
            conn.commit()

    def test_claim_does_not_become_official_status(self):
        did = f"D_claim_{secrets.token_hex(4)}"
        self._add(did, "not_issue", True, "2026-11-20T00:00:00+00:00")
        st = community_hub.issue_statuses(self.root, did)["T1#f1"]
        self.assertIsNone(st["latest"])  # 미해결 목록·상태 칩은 latest만 본다
        self.assertEqual(st["claim"]["status"], "not_issue")
        self._add(did, "reviewing", False, "2026-11-21T00:00:00+00:00")  # 진단 소유 공간의 기록
        st = community_hub.issue_statuses(self.root, did)["T1#f1"]
        self.assertEqual((st["latest"]["status"], st["claim"]), ("reviewing", None))
        self._add(did, "fixed", True, "2026-11-22T00:00:00+00:00")
        st = community_hub.issue_statuses(self.root, did)["T1#f1"]
        self.assertEqual((st["latest"]["status"], st["claim"]["status"], len(st["history"])), ("reviewing", "fixed", 3))


class GuestClaimTest(PgLoginBase):
    def test_signup_moves_task_sets_attempts_and_images(self):
        guest = self.visitor()
        _, did = self.create(guest)
        guest_ws = diagnosis.DiagnosisStore(self.root).load(did)["workspace_id"]
        self.assertTrue(guest_ws.startswith(access.GUEST_PREFIX))
        origin = "https://example.com"
        ts = task_sets.create_from_goals(self.root, platform_db.project_id_for(origin, guest_ws), origin + "/", ["학사 일정 찾기"],
                                         "익명 세트", {"type": "test"})
        aid, iid, now = f"at_{secrets.token_hex(8)}", f"img_{secrets.token_hex(8)}", platform_db._now()
        with challenge._db(self.root) as conn:
            conn.execute("INSERT INTO challenge_attempts (id, challenge_id, actor_kind, origin, participant, started_at, status, outcome_basis, "
                         "capture_mode) VALUES (?, 'ch_x', 'human', 'live_play', ?, ?, 'finished', 'capture_destination', 'capture')",
                         (aid, guest_ws, now))
            conn.commit()
        with image_ux._db(self.root) as conn:
            conn.execute("INSERT INTO image_analyses (id, owner, created_at, width, height, mime, result) VALUES (?, ?, ?, 1, 1, 'image/png', '{}')",
                         (iid, guest_ws, now))
            conn.commit()
        email = f"claim-{secrets.token_hex(4)}@example.com"
        r = guest.post("/auth/signup", data={"email": email, "password": "password123", "name": "가져오기"})
        self.assertEqual(r.status_code, 303)
        with contextlib.closing(platform_db.account_db(self.root)) as conn:
            uid = conn.execute("SELECT id FROM users WHERE email = ?", (email,)).fetchone()["id"]
        new_ws = diagnosis.DiagnosisStore(self.root).load(did)["workspace_id"]
        self.assertEqual(task_sets.load(self.root, ts["set_id"])["project_id"], platform_db.project_id_for(origin, new_ws))
        self.assertEqual(challenge.get_attempt(self.root, aid)["participant"], "u:" + uid)
        with image_ux._db(self.root) as conn:
            self.assertEqual(conn.execute("SELECT owner FROM image_analyses WHERE id = ?", (iid,)).fetchone()["owner"], "u:" + uid)
        page = guest.get("/diagnoses").get_data(as_text=True)
        self.assertIn("과제 세트 1건", page)
        self.assertIn("챌린지 플레이 기록 1건", page)
        self.assertEqual(guest.get(f"/task-sets/{ts['set_id']}").status_code, 200)  # 옮긴 세트를 계정에서 연다


class TaskSetRunGateTest(QueueTestBase):
    def test_rerun_goes_through_the_same_gate(self):
        c = self.visitor()
        _, did = self.create(c)  # 진행 중인 진단이 이미 하나 있다
        ws = self.store().load(did)["workspace_id"]
        ts = task_sets.create_from_goals(self.root, platform_db.project_id_for("https://example.com", ws), "https://example.com/",
                                         ["학사 일정 찾기"], "세트", {"type": "test"})
        before = len(self.store().list(limit=100))
        r = c.post(f"/task-sets/{ts['set_id']}/run", data={"version": "1"})
        self.assertEqual(r.status_code, 303)
        self.assertTrue(r.headers["Location"].endswith(f"/task-sets/{ts['set_id']}"))
        self.assertEqual(len(self.store().list(limit=100)), before)  # 예전에는 한도를 건너뛰고 새 진단을 만들었다
        self.assertIn("이미 진행 중", c.get(f"/task-sets/{ts['set_id']}").get_data(as_text=True))
        self.finish(did)
        r = c.post(f"/task-sets/{ts['set_id']}/run", data={"version": "1"})
        self.assertIn("/d/", r.headers["Location"])  # 앞 진단이 끝나면 받는다
        self.assertEqual(len(self.store().list(limit=100)), before + 1)


class SmallFixesTest(unittest.TestCase):
    def test_lab_writes_are_viewer_blocked(self):
        self.assertTrue({"lab_set", "lab_share"} <= access.WRITE_ENDPOINTS)

    def test_list_counts_only_matching_records(self):
        root = Path(tempfile.mkdtemp(prefix="list_where_"))
        store = diagnosis.DiagnosisStore(root)
        mine = store.create("https://example.com", "ws_me")["diagnosis_id"]
        for _ in range(5):  # 내 진단보다 나중에 만든 다른 공간의 진단
            store.create("https://example.com", "ws_other")
        self.assertEqual([d["diagnosis_id"] for d in store.list(limit=3, where=lambda d: d["workspace_id"] == "ws_me")], [mine])
        self.assertEqual(len(store.list(limit=3)), 3)


if __name__ == "__main__":
    unittest.main()
