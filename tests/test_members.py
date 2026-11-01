"""PLAT-01b 구성원·초대·팀 공간·로그인 잠금 (D-035). 로그인 모드에서만."""

import contextlib
import os
import re
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from src import access, diagnosis, platform_db, web_app

KEY = "test-secret-key-0123456789"
H = {"Origin": "http://localhost"}
PW = "correct-horse-1"


class MembersTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="mem_"))
        self.addCleanup(shutil.rmtree, self.root, True)
        for p in (patch("src.web_app.PROJECT_ROOT", self.root), patch.dict(os.environ, {"DETOUR_AUTH": "on", "DETOUR_SECRET_KEY": KEY}),
                  patch.object(diagnosis.Worker, "submit", lambda *a, **k: None), patch("src.web_app._unsafe_url_reason", lambda u: None)):
            p.start()
            self.addCleanup(p.stop)
        self.addCleanup(setattr, web_app.app, "secret_key", web_app.app.secret_key)
        access.ensure_secret(web_app.app)

    def user(self, email, name):
        c = web_app.app.test_client()
        r = c.post("/auth/signup", data={"email": email, "name": name, "password": PW}, headers=H)
        self.assertEqual(r.status_code, 303)
        return c

    def team(self, c, name="UX 연구팀"):
        self.assertEqual(c.post("/workspaces/new", data={"name": name}, headers=H).status_code, 303)
        with c.session_transaction() as s:
            return s["ws"]

    def invite(self, c, email, role="editor"):
        r = c.post("/settings/members/invite", data={"email": email, "role": role}, headers=H)
        self.assertEqual(r.status_code, 200, r.data[:200])
        m = re.search(r'value="(http[^"]+/invite/([^"]+))"', r.data.decode("utf-8"))
        self.assertTrue(m)
        return m.group(2)

    def test_invite_accept_and_shared_records(self):
        owner, guest = self.user("owner@example.com", "주인"), self.user("guest@example.com", "손님")
        ws = self.team(owner)
        token = self.invite(owner, "guest@example.com", "editor")
        with contextlib.closing(platform_db.connect(self.root)) as conn:
            stored = conn.execute("SELECT token_hash FROM invitations").fetchone()[0]
        self.assertNotEqual(stored, token)  # 토큰 원문은 저장하지 않는다
        did = owner.post("/diagnoses", data={"url": "https://team.example/"}, headers=H).headers["Location"].rsplit("/", 1)[-1]
        self.assertEqual(guest.get(f"/d/{did}").status_code, 404)  # 수락 전
        self.assertEqual(guest.post(f"/invite/{token}", headers=H).status_code, 303)
        with guest.session_transaction() as s:
            self.assertEqual(s["ws"], ws)
        self.assertEqual(guest.get(f"/d/{did}").status_code, 200)  # 같은 공간 기록이 보인다
        self.assertEqual(guest.post(f"/invite/{token}", headers=H).status_code, 400)  # 한 번만
        self.assertEqual(platform_db.role_in(self.root, platform_db.authenticate(self.root, "guest@example.com", PW), ws), "editor")

    def test_invite_requires_matching_email_and_expiry(self):
        owner, other = self.user("owner@example.com", "주인"), self.user("other@example.com", "남")
        self.team(owner)
        token = self.invite(owner, "guest@example.com")
        r = other.post(f"/invite/{token}", headers=H)
        self.assertEqual(r.status_code, 400)
        self.assertIn("초대받은 이메일", r.data.decode("utf-8"))
        with contextlib.closing(platform_db.connect(self.root)) as conn:
            conn.execute("UPDATE invitations SET expires_at = '2000-01-01T00:00:00+00:00'")
            conn.commit()
        self.assertEqual(other.get(f"/invite/{token}").status_code, 404)
        anon = web_app.app.test_client()
        r = anon.get(f"/invite/{token}")
        self.assertEqual(r.status_code, 302)
        self.assertIn("next=/invite/", r.headers["Location"])

    def test_roles_rules(self):
        owner, admin, ed = self.user("o@example.com", "주인"), self.user("a@example.com", "관리"), self.user("e@example.com", "편집")
        ws = self.team(owner)
        for c, email, role in ((admin, "a@example.com", "admin"), (ed, "e@example.com", "editor")):
            c.post(f"/invite/{self.invite(owner, email, role)}", headers=H)
        uid = {e: platform_db.authenticate(self.root, e, PW) for e in ("o@example.com", "a@example.com", "e@example.com")}
        # 편집자는 초대·역할 변경 불가
        self.assertEqual(ed.post("/settings/members/invite", data={"email": "x@example.com", "role": "viewer"}, headers=H).status_code, 403)
        self.assertEqual(ed.post(f"/settings/members/{uid['a@example.com']}/role", data={"role": "viewer"}, headers=H).status_code, 403)
        # 관리자는 소유자를 바꾸거나 만들 수 없다
        self.assertEqual(admin.post(f"/settings/members/{uid['o@example.com']}/role", data={"role": "viewer"}, headers=H).status_code, 403)
        self.assertEqual(admin.post(f"/settings/members/{uid['e@example.com']}/role", data={"role": "owner"}, headers=H).status_code, 403)
        self.assertEqual(admin.post(f"/settings/members/{uid['e@example.com']}/role", data={"role": "viewer"}, headers=H).status_code, 303)
        self.assertEqual(platform_db.role_in(self.root, uid["e@example.com"], ws), "viewer")
        # 마지막 소유자는 낮추거나 나갈 수 없다
        r = owner.post(f"/settings/members/{uid['o@example.com']}/remove", headers=H)
        self.assertEqual(r.status_code, 400)
        self.assertIn("마지막 소유자", r.data.decode("utf-8"))
        # 내보내기 → 그 공간 기록이 안 보인다
        did = owner.post("/diagnoses", data={"url": "https://team.example/"}, headers=H).headers["Location"].rsplit("/", 1)[-1]
        self.assertEqual(owner.post(f"/settings/members/{uid['e@example.com']}/remove", headers=H).status_code, 303)
        with ed.session_transaction() as s:
            s["ws"] = ws
        self.assertEqual(ed.get(f"/d/{did}").status_code, 404)
        self.assertTrue((self.root / "data" / "diagnoses" / did / "diagnosis.json").exists())  # 기록은 남는다

    def test_revoke_invite_and_local_workspace_not_invitable(self):
        owner = self.user("o@example.com", "주인")
        self.team(owner)
        token = self.invite(owner, "g@example.com")
        inv_id = platform_db.pending_invites(self.root, platform_db.invite_for_token(self.root, token)["workspace_id"])[0]["id"]
        self.assertEqual(owner.post(f"/settings/invites/{inv_id}/revoke", headers=H).status_code, 303)
        self.assertIsNone(platform_db.invite_for_token(self.root, token))
        uid = platform_db.authenticate(self.root, "o@example.com", PW)
        with self.assertRaises(PermissionError):
            platform_db.create_invite(self.root, uid, platform_db.LOCAL_WORKSPACE, "z@example.com", "viewer")

    def test_login_lockout(self):
        self.user("a@example.com", "가")
        c = web_app.app.test_client()
        for _ in range(platform_db.LOGIN_MAX_FAILS):
            self.assertEqual(c.post("/auth/login", data={"email": "a@example.com", "password": "nope-nope-1"}, headers=H).status_code, 401)
        r = c.post("/auth/login", data={"email": "a@example.com", "password": PW}, headers=H)  # 맞아도 잠김
        self.assertEqual(r.status_code, 429)
        self.assertIn("분 동안 막았습니다", r.data.decode("utf-8"))
        other = c.post("/auth/login", data={"email": "b@example.com", "password": "nope-nope-1"}, headers=H)
        self.assertEqual(other.status_code, 401)  # 다른 이메일은 영향 없음


if __name__ == "__main__":
    unittest.main()
