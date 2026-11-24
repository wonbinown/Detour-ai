"""PLAT-03·04 분류·기관·사이트 카탈로그·프로젝트↔사이트 연결 (D-036)."""

import contextlib
import os
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from src import access, catalog, diagnosis, platform_db, web_app
from tests.test_motion import completed_diagnosis

KEY = "test-secret-key-0123456789"
H = {"Origin": "http://localhost"}
PW = "correct-horse-1"


class CatalogTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="cat_"))
        self.addCleanup(shutil.rmtree, self.root, True)
        for p in (patch("src.web_app.PROJECT_ROOT", self.root),
                  patch.dict(os.environ, {"DETOUR_AUTH": "on", "DETOUR_SECRET_KEY": KEY, "DETOUR_PLATFORM_ADMINS": "admin@example.com"}),
                  patch.object(diagnosis.Worker, "submit", lambda *a, **k: None), patch("src.web_app._unsafe_url_reason", lambda u: None)):
            p.start()
            self.addCleanup(p.stop)
        self.addCleanup(setattr, web_app.app, "secret_key", web_app.app.secret_key)
        access.ensure_secret(web_app.app)

    def user(self, email, name="사람"):
        c = web_app.app.test_client()
        self.assertEqual(c.post("/auth/signup", data={"email": email, "name": name, "password": PW}, headers=H).status_code, 303)
        return c

    def project_of(self, c, url="https://www.hanbit.example/"):
        did = c.post("/diagnoses", data={"url": url}, headers=H).headers["Location"].rsplit("/", 1)[-1]
        d = diagnosis.DiagnosisStore(self.root).load(did)
        return platform_db.project_id_for(platform_db.origin_of(url), d["workspace_id"])

    def suggest(self, c, origins="https://www.hanbit.example", name="대표 홈페이지"):
        r = c.post("/sites/suggest", data={"name": name, "category": "public", "origins": origins,
                                          "institution_name": "한빛시청", "institution_kind": "local"}, headers=H)
        self.assertEqual(r.status_code, 303, r.data[:300])
        return r.headers["Location"].rsplit("/", 1)[-1]

    def test_category_in_local_mode_and_filter(self):
        with patch.dict(os.environ, {"DETOUR_AUTH": "off"}):
            completed_diagnosis(self.root, {"T-001": ("P1", "SUCCESS", 1, None)}, site="https://a.example/")
            completed_diagnosis(self.root, {"T-001": ("P2", "SUCCESS", 1, None)}, site="https://b.example/")
            c = web_app.app.test_client()
            c.get("/projects")
            pa = platform_db.project_id_for("https://a.example")
            self.assertEqual(c.post(f"/projects/{pa}/category", data={"category": "education"}).status_code, 303)
            self.assertEqual(c.post(f"/projects/{pa}/category", data={"category": "bogus"}).status_code, 400)
            page = c.get("/projects?category=education").data.decode("utf-8")
            self.assertIn("a.example", page)
            self.assertNotIn("b.example", page)
            self.assertIn("교육 1", c.get("/projects").data.decode("utf-8"))
            self.assertEqual(c.get("/sites").status_code, 404)  # 카탈로그는 로그인 모드에서만

    def test_suggest_review_and_link(self):
        u, admin = self.user("u@example.com"), self.user("admin@example.com", "관리자")
        pid = self.project_of(u)
        page = u.get(f"/projects/{pid}").data.decode("utf-8")
        self.assertIn('data-testid="site-none"', page)  # 승인된 사이트 없음 → 연결 없이 계속
        sid = self.suggest(u, "https://www.hanbit.example https://hanbit.example")
        self.assertEqual(u.get(f"/sites/{sid}").status_code, 200)  # 제안한 사람은 승인 전에도 본다
        other = self.user("o@example.com")
        self.assertEqual(other.get(f"/sites/{sid}").status_code, 404)  # 다른 사람은 승인 전 못 본다
        self.assertNotIn("대표 홈페이지", other.get("/sites").data.decode("utf-8"))  # 승인 전에는 목록에 없다
        mine = u.get("/sites").data.decode("utf-8")  # 제안한 사람에게는 '내가 제안한 사이트'(확인 대기)로만 보인다(D-075)
        self.assertIn('data-testid="my-suggestions"', mine)
        self.assertNotIn("대표 홈페이지", mine.split('data-testid="my-suggestions"')[0])
        self.assertEqual(u.get("/admin/sites").status_code, 404)  # 관리자만
        self.assertEqual(admin.post(f"/admin/sites/{sid}/review", data={"decision": "approved"}, headers=H).status_code, 303)
        listing = other.get("/sites?q=한빛").data.decode("utf-8")
        self.assertIn("대표 홈페이지", listing)
        self.assertIn("한빛시청", other.get(f"/sites/{sid}").data.decode("utf-8"))
        # 정확히 같은 origin만 후보, 연결·해제·이력
        page = u.get(f"/projects/{pid}").data.decode("utf-8")
        self.assertIn('data-testid="site-candidates"', page)
        self.assertEqual(u.post(f"/projects/{pid}/site-link", data={"site_id": sid}, headers=H).status_code, 303)
        self.assertIn('data-testid="site-linked"', u.get(f"/projects/{pid}").data.decode("utf-8"))
        self.assertNotIn(pid, other.get(f"/sites/{sid}").data.decode("utf-8"))  # 누가 연결했는지 안 보인다
        self.assertEqual(u.post(f"/projects/{pid}/site-link", data={"action": "unlink"}, headers=H).status_code, 303)
        self.assertEqual([h["action"] for h in catalog.link_history(self.root, pid)], ["unlink", "link"])
        # www 없는 주소의 프로젝트는 www 사이트에 자동으로 붙지 않는다(이 사이트는 둘 다 등록했으므로 후보)
        bare = self.project_of(u, "http://hanbit.example/")  # http는 다른 origin
        self.assertEqual(u.post(f"/projects/{bare}/site-link", data={"site_id": sid}, headers=H).status_code, 400)

    def test_overlap_blocks_approval_and_other_workspace_project(self):
        u, admin = self.user("u@example.com"), self.user("admin@example.com", "관리자")
        s1 = self.suggest(u)
        s2 = self.suggest(u, name="중복 제안")
        admin.post(f"/admin/sites/{s1}/review", data={"decision": "approved"}, headers=H)
        r = admin.post(f"/admin/sites/{s2}/review", data={"decision": "approved"}, headers=H)
        self.assertEqual(r.status_code, 400)
        self.assertIn("이미 승인된 사이트", r.data.decode("utf-8"))
        self.assertEqual(admin.post(f"/admin/sites/{s2}/review", data={"decision": "rejected", "note": "중복"}, headers=H).status_code, 303)
        pid = self.project_of(u)
        other = self.user("o@example.com")
        self.assertEqual(other.post(f"/projects/{pid}/site-link", data={"site_id": s1}, headers=H).status_code, 404)
        self.assertEqual(other.post(f"/projects/{pid}/category", data={"category": "public"}, headers=H).status_code, 404)

    def test_suggest_validation(self):
        u = self.user("u@example.com")
        for data, msg in (({"name": "", "category": "public", "origins": "https://x.example"}, "이름"),
                          ({"name": "x", "category": "uncategorized", "origins": "https://x.example"}, "분류"),
                          ({"name": "x", "category": "public", "origins": "ftp://x.example"}, "주소")):
            r = u.post("/sites/suggest", data=data, headers=H)
            self.assertEqual(r.status_code, 400)
            self.assertIn(msg, r.data.decode("utf-8"))


if __name__ == "__main__":
    unittest.main()
