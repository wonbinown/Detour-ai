"""로그인하지 않은 방문자의 화면(D-041).

로그인 모드에서 비회원은 소개 홈과 승인된 사이트 목록·사이트 개요·공개 사례만 본다.
로그인한 사람의 처음 화면은 작업 공간 안의 '진단'(D-042).
진단·프로젝트·과제 기록(내 정보)과 공동 연구·데이터 제공(게시판), 사이트 공동 결과·과제는 로그인 뒤에만.
비회원에게는 ‘이 컴퓨터’ 기록을 포함해 누구의 기록도 보이지 않는다. 로그인하면 내 공간 기록만 보인다.
"""

import os
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.parse import parse_qs, unquote, urlparse

from src import access, diagnosis, web_app
from tests.test_motion import completed_diagnosis

KEY = "test-secret-key-0123456789"
H = {"Origin": "http://localhost"}
PW = "correct-horse-1"


class GuestAccessTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="guest_"))
        self.addCleanup(shutil.rmtree, self.root, True)
        for p in (patch("src.web_app.PROJECT_ROOT", self.root),
                  patch.dict(os.environ, {"DETOUR_AUTH": "on", "DETOUR_SECRET_KEY": KEY, "DETOUR_PLATFORM_ADMINS": "admin@example.com"}),
                  patch.object(diagnosis.Worker, "submit", lambda *a, **k: None),
                  patch("src.web_app._unsafe_url_reason", lambda u: None)):
            p.start()
            self.addCleanup(p.stop)
        self.addCleanup(setattr, web_app.app, "secret_key", web_app.app.secret_key)
        access.ensure_secret(web_app.app)
        # 로그인 모드 이전에 이 컴퓨터에서 만든 기록(‘이 컴퓨터’ 공간)
        self.local = completed_diagnosis(self.root, {"T-001": ("PL1", "SUCCESS", 1, None)}, site="https://local.example/")

    def user(self, email):
        c = web_app.app.test_client()
        self.assertEqual(c.post("/auth/signup", data={"email": email, "name": "사람", "password": PW}, headers=H).status_code, 303)
        return c

    def test_guest_sees_intro_but_no_records(self):
        g = web_app.app.test_client()
        page = g.get("/").data.decode("utf-8")
        self.assertIn('data-testid="home-guest"', page)
        self.assertIn('data-testid="top-login"', page)
        self.assertIn("/auth/signup", page)
        self.assertIn('data-testid="new-diagnosis"', page)       # 주소 입력은 보인다
        self.assertIn("로그인이 필요합니다", page)
        self.assertNotIn("local.example", page)                    # ‘이 컴퓨터’ 기록이 새지 않는다
        self.assertNotIn('data-testid="diagnosis-list"', page)
        self.assertIn("OpenAI API", page)                          # 외부 전송 고지는 시작하는 자리에(D-042)

    def test_personal_and_board_pages_need_login(self):
        g = web_app.app.test_client()
        for path in ("/runs", "/projects", f"/d/{self.local['diagnosis_id']}", "/groups", "/contributions", "/settings/members", "/diagnoses"):
            r = g.get(path)
            self.assertEqual(r.status_code, 302, path)
            self.assertIn("/auth/login", r.headers["Location"], path)

    def test_start_from_home_continues_after_login(self):
        g = web_app.app.test_client()
        r = g.post("/diagnoses", data={"url": "https://mine.example/"}, headers=H)
        self.assertEqual(r.status_code, 302)
        loc = urlparse(r.headers["Location"])
        self.assertEqual(loc.path, "/auth/login")
        nxt = unquote(parse_qs(loc.query)["next"][0])
        self.assertEqual(nxt, "/?url=https://mine.example/")
        # 가입하면 넣었던 주소가 채워진 홈으로 돌아온다(진단은 아직 만들지 않음)
        s = g.post("/auth/signup", data={"email": "me@example.com", "name": "나", "password": PW, "next": nxt}, headers=H)
        self.assertEqual(s.status_code, 303)
        self.assertEqual(unquote(s.headers["Location"]), nxt)
        r = g.get(nxt)                                              # 로그인한 사람의 홈 → 작업 공간 '진단'(D-042)
        self.assertEqual(r.status_code, 302)
        self.assertEqual(unquote(r.headers["Location"]), "/diagnoses/new?url=https://mine.example/")
        home = g.get(r.headers["Location"]).data.decode("utf-8")
        self.assertIn('value="https://mine.example/"', home)
        self.assertIn('name="src" value="app"', home)              # 작업 공간 안의 입력
        self.assertEqual(diagnosis.DiagnosisStore(self.root).list(limit=10)[0]["diagnosis_id"], self.local["diagnosis_id"])

    def test_logged_in_sees_only_own_records(self):
        me = self.user("me@example.com")
        did = me.post("/diagnoses", data={"url": "https://mine.example/"}, headers=H).headers["Location"].rsplit("/", 1)[-1]
        page = me.get("/diagnoses").data.decode("utf-8")
        self.assertIn("mine.example", page)
        self.assertNotIn("local.example", page)
        other = self.user("other@example.com")
        self.assertNotIn("mine.example", other.get("/diagnoses").data.decode("utf-8"))
        self.assertEqual(self.client_get_status(me, "/diagnoses"), 200)
        self.assertEqual(other.get(f"/d/{did}").status_code, 404)

    @staticmethod
    def client_get_status(c, path):
        return c.get(path).status_code

    def test_in_app_diagnoses_page_keeps_workspace(self):
        me = self.user("me@example.com")
        page = me.get("/diagnoses/new").data.decode("utf-8")
        self.assertIn('class="sidebar"', page)                     # 작업 공간 틀 그대로
        self.assertIn('data-testid="new-diagnosis"', page)
        self.assertIn('href="/diagnoses/new" aria-current="page"', page)               # 사이드바 '새 진단'은 따로 된 새 진단 화면(D-095)
        self.assertNotIn("방법과 한계", page)
        bad = me.post("/diagnoses", data={"url": "not a url", "src": "app"}, headers=H)
        self.assertEqual(bad.status_code, 400)
        self.assertIn('class="sidebar"', bad.data.decode("utf-8"))  # 오류도 작업 공간 안에서
        self.assertEqual(web_app.app.test_client().get("/diagnoses").status_code, 302)  # 비회원은 로그인으로

    def test_guest_sees_site_overview_and_cases_only(self):
        u = self.user("u@example.com")
        admin = self.user("admin@example.com")
        r = u.post("/sites/suggest", data={"name": "대표 홈페이지", "category": "public", "origins": "https://www.hanbit.example",
                                           "institution_name": "한빛시청", "institution_kind": "local"}, headers=H)
        sid = r.headers["Location"].rsplit("/", 1)[-1]
        g = web_app.app.test_client()
        self.assertNotIn("대표 홈페이지", g.get("/sites").data.decode("utf-8"))   # 승인 전에는 보이지 않는다
        self.assertEqual(g.get(f"/sites/{sid}").status_code, 404)
        self.assertEqual(admin.post(f"/admin/sites/{sid}/review", data={"decision": "approved"}, headers=H).status_code, 303)
        self.assertIn("대표 홈페이지", g.get("/sites").data.decode("utf-8"))
        self.assertIn("한빛시청", g.get(f"/sites/{sid}").data.decode("utf-8"))
        self.assertIn('data-testid="site-cases"', g.get(f"/sites/{sid}?tab=cases").data.decode("utf-8"))
        for tab in ("results", "tasks"):
            page = g.get(f"/sites/{sid}?tab={tab}").data.decode("utf-8")
            self.assertIn('data-testid="site-login-needed"', page, tab)
            self.assertNotIn(f'data-testid="site-{tab}"', page, tab)
        self.assertIn('data-testid="site-results"', u.get(f"/sites/{sid}?tab=results").data.decode("utf-8"))  # 로그인하면 보인다
        # 사이트 제안·데이터 제공 같은 쓰기는 로그인 뒤에만
        self.assertIn("/auth/login", g.get("/sites/suggest").headers["Location"])

    def test_local_mode_unchanged(self):
        with patch.dict(os.environ, {"DETOUR_AUTH": "off"}):
            c = web_app.app.test_client()
            page = c.get("/").data.decode("utf-8")
            self.assertIn("local.example", page)
            self.assertNotIn('data-testid="home-guest"', page)
            self.assertNotIn('data-testid="top-login"', page)


if __name__ == "__main__":
    unittest.main()
