"""D-075 중간 우선 수정(기본 관리 기능)의 회귀 테스트. 실제 Postgres(pgserver 내장), LLM 호출 없음.

진단 지우기 · 챌린지 닫기·내가 만든 목록·목록 쪽 나누기/검색 · 과제 세트 지우기·목록 · 프로젝트 이름 · 공간 이름 ·
커뮤니티 글 지우기·내가 쓴 글 · 의견 고치기 · 숨긴 의견 다시 보이기 · 사이트 제안 철회 · 실험실 이전 공유 링크 끊기."""
import contextlib
import json
import os
import secrets
from unittest.mock import patch

import pytest

from src import catalog, challenge, community_hub, diagnosis, feature_lab, platform_db, task_sets
from tests.test_accounts_pg import PgLoginBase, setUpModule, tearDownModule  # noqa: F401 — 같은 내장 Postgres

pytestmark = pytest.mark.unit


class MediumFixesTest(PgLoginBase):
    def setUp(self):
        super().setUp()
        self.more = patch.dict(os.environ, {"DETOUR_LLM_PROVIDER": "fake"})
        self.more.start()

    def tearDown(self):
        self.more.stop()
        super().tearDown()

    def member(self, email=None, name="사람"):
        c = self.visitor()
        email = email or f"u-{secrets.token_hex(4)}@example.com"
        self.assertEqual(c.post("/auth/signup", data={"email": email, "password": "password123", "name": name}).status_code, 303)
        with contextlib.closing(platform_db.account_db(self.root)) as conn:
            c.uid = conn.execute("SELECT id FROM users WHERE email = ?", (email,)).fetchone()["id"]
        return c

    def done_diag(self, client) -> str:
        _, did = self.create(client)
        self.finish(did)
        return did

    # ── 진단 지우기 ──
    def test_delete_diagnosis_hides_it_everywhere(self):
        u = self.member()
        did = self.done_diag(u)
        ws = self.store().load(did)["workspace_id"]
        self.assertEqual(len(platform_db.list_projects(self.root, ws)), 1)
        self.assertEqual(u.post(f"/d/{did}/delete").status_code, 303)
        self.assertEqual(u.get(f"/d/{did}").status_code, 404)
        self.assertNotIn(did, u.get("/diagnoses").get_data(as_text=True))
        self.assertEqual(platform_db.list_projects(self.root, ws), [])  # 진단을 모두 지운 사이트는 프로젝트 목록에서 빠진다
        self.assertTrue(self.store().load(did)["deleted_at"])  # 사용 한도 계산을 위해 기록 파일은 남는다

    def test_running_diagnosis_cannot_be_deleted(self):
        u = self.member()
        _, did = self.create(u)  # 대기 중
        r = u.post(f"/d/{did}/delete")
        self.assertIn(f"/d/{did}", r.headers["Location"])
        self.assertFalse(self.store().load(did).get("deleted_at"))

    def test_diagnosis_list_search_and_pages(self):
        u = self.member()
        did = self.done_diag(u)
        self.assertIn(did, u.get("/diagnoses?q=example").get_data(as_text=True))
        self.assertNotIn(did, u.get("/diagnoses?q=nothing-like-this").get_data(as_text=True))
        self.assertEqual(u.get("/diagnoses?page=5").status_code, 200)

    # ── 챌린지 ──
    def _challenge(self, created_by, goal="학사 일정 찾기", mode="agent_first"):
        cid = f"ch_{secrets.token_hex(6)}"
        with challenge._db(self.root) as conn:
            conn.execute("INSERT INTO challenges VALUES (?, ?, 'user', ?, 'T1', 'run', 'example.com', ?, 'open', ?, ?, NULL, NULL)",
                         (cid, mode, f"D_{secrets.token_hex(4)}", goal, created_by, platform_db._now()))
            conn.execute("INSERT INTO challenge_attempts (id, challenge_id, actor_kind, origin, participant, started_at, status, outcome_basis, "
                         "capture_mode) VALUES (?, ?, 'human', 'live_play', 'u:someone', ?, 'finished', 'capture_destination', 'capture')",
                         (f"at_{secrets.token_hex(8)}", cid, platform_db._now()))
            conn.commit()
        return cid

    def test_creator_closes_challenge_and_sees_it_in_my_list(self):
        u, other = self.member(), self.member()
        cid = self._challenge("u:" + u.uid, goal=f"닫기 시험 {secrets.token_hex(3)}")
        page = u.get("/challenges/mine").get_data(as_text=True)
        self.assertIn('data-testid="my-created"', page)
        self.assertIn("참여 1번", page)
        self.assertEqual(other.post(f"/c/{cid}/close").status_code, 404)  # 만든 사람이 아니면 없는 것처럼
        self.assertEqual(challenge.get(self.root, cid)["status"], "open")
        self.assertEqual(u.post(f"/c/{cid}/close").status_code, 303)
        ch = challenge.get(self.root, cid)
        self.assertEqual((ch["status"], ch["close_reason"]), ("closed", "owner_closed"))

    def test_challenge_list_search_and_pages(self):
        tag = secrets.token_hex(4)
        cid = self._challenge("u:x", goal=f"검색 대상 {tag}")
        page = self.visitor().get(f"/challenges?q={tag.upper()}").get_data(as_text=True)
        self.assertIn(cid, page)
        self.assertEqual(self.visitor().get("/challenges?page=9").status_code, 200)
        self.assertEqual(len(challenge.list_open(self.root, 1, 0, tag)), 1)
        self.assertEqual(challenge.list_open(self.root, 1, 1, tag), [])

    # ── 과제 세트 ──
    def test_task_set_delete_and_list(self):
        u = self.member()
        did = self.done_diag(u)
        ws = self.store().load(did)["workspace_id"]
        ts = task_sets.create_from_goals(self.root, platform_db.project_id_for("https://example.com", ws), "https://example.com/",
                                         ["학사 일정 찾기"], f"세트 {secrets.token_hex(3)}", {"type": "test"})
        self.assertIn(ts["name"], u.get("/task-sets").get_data(as_text=True))
        self.assertNotIn(ts["name"], self.member().get("/task-sets").get_data(as_text=True))  # 다른 공간에는 안 보인다
        self.assertEqual(u.post(f"/task-sets/{ts['set_id']}/delete").status_code, 303)
        self.assertEqual(u.get(f"/task-sets/{ts['set_id']}").status_code, 404)
        self.assertNotIn(ts["name"], u.get("/task-sets").get_data(as_text=True))

    # ── 프로젝트·공간 이름 ──
    def test_project_rename_survives_new_instance(self):
        u = self.member()
        did = self.done_diag(u)
        ws = self.store().load(did)["workspace_id"]
        pid = platform_db.list_projects(self.root, ws)[0]["id"]
        self.assertEqual(u.post(f"/projects/{pid}/rename", data={"name": "  우리 학교  홈페이지 "}).status_code, 303)
        for f in self.root.glob("data/detour.db*"):
            f.unlink()
        self.assertEqual(platform_db.list_projects(self.root, ws)[0]["name"], "우리 학교 홈페이지")
        self.assertIn("우리 학교 홈페이지", u.get(f"/projects/{pid}").get_data(as_text=True))
        u.post(f"/projects/{pid}/rename", data={"name": ""})  # 비우면 주소 이름으로
        self.assertEqual(platform_db.get_project(self.root, pid, workspace_id=ws)["name"], "example.com")

    def test_workspace_rename_owner_only(self):
        u = self.member()
        self.assertEqual(u.post("/settings/workspace/rename", data={"name": "새 공간 이름"}).status_code, 303)
        self.assertIn("새 공간 이름", u.get("/settings/members").get_data(as_text=True))
        with self.assertRaises(platform_db.AuthError):
            ws = platform_db.workspaces_for(self.root, u.uid)[0]["id"]
            platform_db.rename_workspace(self.root, "user_not_member", ws, "남의 공간")

    # ── 커뮤니티 ──
    def _post(self, client, title):
        r = client.post("/community/new", data={"kind": "question", "title": title, "summary": "요약", "body": "본문입니다", "tags": ["ai_trust"]})
        return r.headers["Location"].rsplit("/", 1)[1]

    def test_author_and_team_can_delete_posts(self):
        admin_email = f"admin-{secrets.token_hex(4)}@example.com"  # 운영팀(플랫폼 관리자)은 이메일 목록으로 정한다
        with patch.dict(os.environ, {"DETOUR_PLATFORM_ADMINS": admin_email}):
            author, stranger, admin = self.member(), self.member(), self.member(admin_email)
            slug = self._post(author, f"지울 질문 {secrets.token_hex(3)}")
            self.assertIn('data-testid="my-posts"', author.get("/me?tab=community").get_data(as_text=True))
            self.assertEqual(stranger.post(f"/community/p/{slug}/delete").status_code, 403)
            self.assertEqual(author.post(f"/community/p/{slug}/delete").status_code, 303)
            for c in (stranger, author):
                self.assertEqual(c.get(f"/community/p/{slug}").status_code, 404)
            self.assertNotIn(slug, stranger.get("/community").get_data(as_text=True))
            self.assertNotIn(slug, author.get("/me?tab=community").get_data(as_text=True))
            slug2 = self._post(author, f"운영팀이 지울 질문 {secrets.token_hex(3)}")
            self.assertEqual(admin.post(f"/community/p/{slug2}/delete").status_code, 303)  # 운영팀은 사용자 글도 관리한다
            self.assertEqual(community_hub.get_post(self.root, slug2)["status"], "deleted")

    def test_comment_edit_and_unhide(self):
        u, other = self.member(), self.member()
        target = f"D_cmt_{secrets.token_hex(4)}"
        cid = f"c_{secrets.token_hex(8)}"
        with community_hub._db(self.root) as conn:
            conn.execute("INSERT INTO hub_comments (id, diagnosis_id, author_id, author_name, body, created_at) VALUES (?, ?, ?, ?, ?, ?)",
                         (cid, target, u.uid, "사람", "처음 의견", platform_db._now()))
            conn.commit()
        with self.assertRaises(PermissionError):
            community_hub.edit_comment(self.root, cid, other.uid, "남의 의견 고치기")
        self.assertEqual(u.post(f"/comments/{cid}/edit", data={"body": "고친 의견"}).status_code, 303)
        [t] = community_hub.threads(self.root, target)
        self.assertEqual(t["body"], "고친 의견")
        self.assertTrue(t["edited_at"])
        with community_hub._db(self.root) as conn:
            conn.execute("UPDATE hub_comments SET hidden_at = ? WHERE id = ?", (platform_db._now(), cid))
            conn.commit()
        self.assertIn(cid, [c["id"] for c in community_hub.hidden_comments(self.root)])
        with self.assertRaises(PermissionError):  # 숨긴 의견은 고칠 수 없다
            community_hub.edit_comment(self.root, cid, u.uid, "숨긴 뒤 고치기")
        community_hub.admin_unhide(self.root, cid)
        self.assertFalse(community_hub.threads(self.root, target)[0]["gone"])

    # ── 사이트 제안 철회 ──
    def test_suggester_withdraws_pending_site(self):
        u, other = self.member(), self.member()
        sid = catalog.suggest_site(self.root, u.uid, f"철회 {secrets.token_hex(3)}", "public", [f"https://w-{secrets.token_hex(3)}.go.kr"])
        self.assertIn(sid, u.get("/sites").get_data(as_text=True))  # 내가 제안한 사이트
        self.assertEqual(other.post(f"/sites/{sid}/withdraw").status_code, 404)
        self.assertEqual(u.post(f"/sites/{sid}/withdraw").status_code, 303)
        self.assertIsNone(catalog.get_site(self.root, sid, {"id": u.uid}))

    # ── 실험실 ──
    def test_lab_regenerate_retires_old_share_links(self):
        did = f"D_lab_{secrets.token_hex(4)}"
        with feature_lab._db(self.root) as conn:
            conn.execute("INSERT INTO lab_sets (id, diagnosis_id, owner, created_at, status, engine, data) VALUES (?, ?, 'u:x', ?, 'ok', 'fake', ?)",
                         (f"lab_{secrets.token_hex(6)}", did, platform_db._now(), json.dumps({})))
            conn.commit()
        sid = feature_lab.latest(self.root, did)["id"]
        token = feature_lab.share(self.root, sid, False)
        self.assertIsNotNone(feature_lab.by_token(self.root, token))
        feature_lab.unshare_diagnosis(self.root, did)
        self.assertIsNone(feature_lab.by_token(self.root, token))
