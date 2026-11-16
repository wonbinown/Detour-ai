"""운영 준비(D-039): 보안 헤더·세션 만료·시작 전 점검·상태 확인·DB 백업/복원·프록시 뒤 출처 검사."""

import contextlib
import os
import shutil
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from src import access, platform_db, server_config, web_app
from tools import db_backup

KEY = "k" * 40


class DeployTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="dep_"))
        self.addCleanup(shutil.rmtree, self.root, True)
        p = patch("src.web_app.PROJECT_ROOT", self.root)
        p.start()
        self.addCleanup(p.stop)

    def test_security_headers_and_healthz(self):
        r = web_app.app.test_client().get("/healthz")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.get_json()["schema"], len(platform_db.MIGRATIONS))
        for h in ("Content-Security-Policy", "X-Content-Type-Options", "X-Frame-Options", "Referrer-Policy"):
            self.assertIn(h, r.headers)
        self.assertIn("frame-ancestors 'none'", r.headers["Content-Security-Policy"])
        self.assertEqual(web_app.app.test_client().get("/").headers["X-Frame-Options"], "DENY")

    def test_healthz_public_in_login_mode_and_session_lifetime(self):
        with patch.dict(os.environ, {"DETOUR_AUTH": "on", "DETOUR_SECRET_KEY": KEY}):
            self.addCleanup(setattr, web_app.app, "secret_key", web_app.app.secret_key)
            access.ensure_secret(web_app.app)
            c = web_app.app.test_client()
            self.assertEqual(c.get("/healthz").status_code, 200)  # 로그인 없이
            self.assertNotIn("users", c.get("/healthz").get_data(as_text=True))
            r = c.post("/auth/signup", data={"email": "a@example.com", "name": "가", "password": "correct-horse-1"},
                       headers={"Origin": "http://localhost"})
            cookie = r.headers.get("Set-Cookie", "")
            self.assertIn("Expires=", cookie)  # 영구 세션(12시간)
            self.assertIn("HttpOnly", cookie)
            self.assertIn("SameSite=Lax", cookie)

    def test_production_checks(self):
        env = {"DETOUR_ENV": "production", "DETOUR_AUTH": "off", "DETOUR_SECRET_KEY": "short", "DETOUR_PLATFORM_ADMINS": "",
               "DETOUR_COOKIE_SECURE": "0", "DETOUR_LLM_PROVIDER": "fake"}
        with patch.dict(os.environ, env):
            problems = server_config.check(self.root)
        joined = " ".join(problems)
        for word in ("DETOUR_AUTH=on", "32자", "DETOUR_PLATFORM_ADMINS", "COOKIE_SECURE=0", "fake"):
            self.assertIn(word, joined)
        good = {"DETOUR_ENV": "production", "DETOUR_AUTH": "on", "DETOUR_SECRET_KEY": KEY, "DETOUR_PLATFORM_ADMINS": "a@example.com",
                "DETOUR_COOKIE_SECURE": "1", "DETOUR_LLM_PROVIDER": "openai"}
        with patch.dict(os.environ, good):
            self.assertEqual(server_config.check(self.root), [])
            self.assertTrue(server_config.cookie_secure())
        with patch.dict(os.environ, {"DETOUR_ENV": "development"}, clear=False):
            os.environ.pop("DETOUR_COOKIE_SECURE", None)
            self.assertFalse(server_config.cookie_secure())

    def test_backup_verify_restore_roundtrip(self):
        platform_db.create_account(self.root, "a@example.com", "correct-horse-1", "가")
        out = db_backup.backup(self.root, self.root / "bk")
        self.assertEqual(db_backup.verify(out)["users"], 2)  # 로컬 사용자 + 가입자
        platform_db.create_account(self.root, "b@example.com", "correct-horse-1", "나")
        with self.assertRaises(SystemExit):
            db_backup.restore(out, self.root)  # --yes 없이는 거절
        db_backup.restore(out, self.root, yes=True)
        with contextlib.closing(sqlite3.connect(db_backup.db_file(self.root))) as c:
            self.assertEqual(c.execute("SELECT COUNT(*) FROM users").fetchone()[0], 2)
        self.assertTrue(db_backup.db_file(self.root).with_suffix(".db.before-restore").exists())
        bad = self.root / "bad.db"
        bad.write_bytes(b"not a database")
        with self.assertRaises((SystemExit, sqlite3.DatabaseError)):
            db_backup.verify(bad)

    def test_same_origin_behind_proxy(self):
        from flask import Flask
        from werkzeug.middleware.proxy_fix import ProxyFix
        app = Flask("t")
        app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1)

        @app.route("/x", methods=["POST"])
        def x():
            return "ok" if access.same_origin() else ("no", 403)
        c = app.test_client()
        fwd = {"X-Forwarded-Proto": "https", "X-Forwarded-Host": "detour.example"}
        self.assertEqual(c.post("/x", headers={**fwd, "Origin": "https://detour.example"}).status_code, 200)
        self.assertEqual(c.post("/x", headers={**fwd, "Origin": "http://localhost"}).status_code, 403)


if __name__ == "__main__":
    unittest.main()


class PolicyPagesTest(unittest.TestCase):
    """푸터의 운영 정보·정책 링크, 개인정보 처리방침·이용약관(로그인 없이 열림, 사이트맵 포함)."""

    def test_footer_and_policy_pages(self):
        from src import web_app

        c = web_app.app.test_client()
        home = c.get("/").get_data(as_text=True)
        for text in ("개인정보 처리방침", "이용약관", "DETOUR AI 팀", "12wonbin1@gmail.com", 'href="/privacy"', 'href="/terms"'):
            self.assertIn(text, home)
        privacy = c.get("/privacy")
        self.assertEqual(privacy.status_code, 200)
        body = privacy.get_data(as_text=True)
        # 3항은 2026-11-15 개정으로 '기본 비공개, 소유자가 공개할 때만 다른 이용자에게 보임'이 됐다
        for text in ("국외 이전", "OpenAI", "Vercel", "기본적으로 비공개", "다른 이용자에게 공개됩니다", "개인정보 보호책임자"):
            self.assertIn(text, body)
        self.assertEqual(c.get("/terms").status_code, 200)
        # 문의는 메일 앱이 없어도 되게 페이지로(주소 표시·복사·웹메일)
        self.assertIn('href="/contact"', home)
        contact = c.get("/contact").get_data(as_text=True)
        self.assertIn("12wonbin1@gmail.com", contact)
        self.assertIn("mail.google.com/mail/?view=cm", contact)
        sitemap = c.get("/sitemap.xml").get_data(as_text=True)
        self.assertIn("/privacy</loc>", sitemap)
        self.assertIn("/terms</loc>", sitemap)
