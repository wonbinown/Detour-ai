"""D-046 계정 저장소(Postgres) + 로그인 선택 모드. 실제 Postgres(pgserver 내장)로 Vercel+Neon과 같은 조건을 만든다.

- DATABASE_URL이 있으면 로그인 기능이 자동으로 켜지되, 로그인하지 않아도 익명 공간에서 진단할 수 있다.
- 상단 메뉴에 로그인·회원가입이 보이고, 계정 화면만 로그인을 요구한다.
- 가입·로그인하면 이 브라우저의 익명 진단을 내 공간으로 가져온다(쿠키가 소유 증명). 다른 브라우저의 기록은 못 가져온다.
- 계정은 인스턴스가 바뀌어도(SQLite 색인을 지워도) 남는다. 세션 서명 키는 저장소에 한 번 만들어 모든 인스턴스가 같이 쓴다.
"""
import os
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import pytest

from src import access, diagnosis, platform_db, web_app
from tests.test_job_queue import QueueTestBase

pgserver = pytest.importorskip("pgserver")
pytestmark = pytest.mark.unit

_PG = {}


def setUpModule():
    _PG["dir"] = Path(tempfile.mkdtemp(prefix="pg_"))
    _PG["srv"] = pgserver.get_server(str(_PG["dir"]), cleanup_mode="stop")
    _PG["uri"] = _PG["srv"].get_uri()


def tearDownModule():
    _PG["srv"].cleanup()
    shutil.rmtree(_PG["dir"], ignore_errors=True)


class PgLoginBase(QueueTestBase):
    """내장 Postgres를 계정 저장소로(DATABASE_URL). 테스트 없음 — 다른 테스트가 상속한다."""

    def setUp(self):
        super().setUp()
        self.env = patch.dict(os.environ, {"DATABASE_URL": _PG["uri"]})
        self.env.start()
        os.environ.pop("DETOUR_AUTH", None)
        os.environ.pop("DETOUR_SECRET_KEY", None)
        web_app.app.secret_key = None
        web_app.app._detour_db_secret = None

    def tearDown(self):
        self.env.stop()
        super().tearDown()


class OptionalLoginTest(PgLoginBase):
    def test_mode_turns_on_with_database_and_stays_optional(self):
        self.assertTrue(access.enabled())
        self.assertTrue(access.login_optional())
        with patch.dict(os.environ, {"DETOUR_AUTH": "on"}):
            self.assertFalse(access.login_optional())  # 로컬 서비스 실행(D-041)은 예전처럼 로그인 필수
        with patch.dict(os.environ, {"DETOUR_AUTH": "off"}):
            self.assertFalse(access.enabled())

    def test_anonymous_can_diagnose_and_sees_login_buttons(self):
        guest = self.visitor()
        home = guest.get("/").get_data(as_text=True)
        self.assertIn('data-testid="top-login"', home)
        self.assertIn('data-testid="top-signup"', home)
        self.assertNotIn("진단을 시작하려면 로그인이 필요합니다", home)  # 로그인 선택 모드: 그대로 시작할 수 있다(D-052)
        self.assertIn("로그인하지 않아도 진단할 수 있습니다", home)
        for testid in ("home-steps", "home-faq", "home-examples"):
            self.assertIn(f'data-testid="{testid}"', home)
        self.assertNotIn('data-testid="home-cases"', home)  # 공개 진단이 없으면 사례 구간 없음
        r, did = self.create(guest)
        self.assertEqual(r.status_code, 303)
        self.assertNotIn("/auth/login", r.headers["Location"])  # 로그인으로 보내지 않는다
        self.assertEqual(guest.get(f"/d/{did}").status_code, 200)
        self.assertEqual(self.visitor().get(f"/d/{did}").status_code, 404)  # 다른 브라우저는 못 본다
        members = guest.get("/workspace/members")
        self.assertIn(members.status_code, (302, 303, 404))
        if members.status_code in (302, 303):
            self.assertIn("/auth/login", members.headers["Location"])  # 계정 화면만 로그인 요구

    def test_signup_claims_this_browsers_records_only(self):
        mine, other = self.visitor(), self.visitor()
        _, my_did = self.create(mine)
        _, other_did = self.create(other)
        r = mine.post("/auth/signup", data={"email": "claim@example.com", "password": "password123", "name": "가져오기"})
        self.assertEqual(r.status_code, 303)
        store = diagnosis.DiagnosisStore(self.root)
        user_ws = store.load(my_did)["workspace_id"]
        self.assertFalse(user_ws.startswith(access.GUEST_PREFIX))  # 내 계정 공간으로 옮겨졌다
        self.assertTrue(store.load(other_did)["workspace_id"].startswith(access.GUEST_PREFIX))  # 남의 것은 그대로
        page = mine.get("/diagnoses").get_data(as_text=True)
        self.assertIn(my_did, page)
        self.assertNotIn(other_did, page)
        self.assertIn("가져왔습니다", page)  # 한 번 알린다
        mine.post("/auth/logout")
        self.assertEqual(mine.get(f"/d/{my_did}").status_code, 404)  # 로그아웃하면 익명 공간에서는 안 보인다

    def test_account_survives_a_new_instance(self):
        a = self.visitor()
        a.post("/auth/signup", data={"email": "persist@example.com", "password": "password123", "name": "유지"})
        platform_db.db_path(self.root).unlink(missing_ok=True)  # 새 인스턴스: SQLite 색인이 없다
        for f in self.root.glob("data/detour.db*"):
            f.unlink()
        b = self.visitor()
        r = b.post("/auth/login", data={"email": "persist@example.com", "password": "password123"})
        self.assertEqual(r.status_code, 303)
        self.assertEqual(b.get("/").headers.get("Location"), "/diagnoses")  # 로그인한 사람의 홈은 내 진단
        self.assertIn("로그아웃", b.get("/diagnoses").get_data(as_text=True))

    def test_session_secret_is_shared_from_the_store(self):
        s1, s2 = platform_db.app_secret(self.root), platform_db.app_secret(self.tmp / "other")
        self.assertEqual(s1, s2)
        self.assertGreater(len(s1), 40)


if __name__ == "__main__":
    unittest.main()
