"""Read-only review reproductions (scratch only). Every test uses a temp PROJECT_ROOT and SQLite; fake LLM; no network."""
import contextlib
import os
import shutil
import struct
import tempfile
import threading
import time
import unittest
import zlib
from pathlib import Path
from unittest.mock import patch

from src import access, challenge, diagnosis, first_click, image_ux, llm_client, platform_db, web_app

ORIGIN = {"Origin": "http://localhost"}


def png(w=320, h=240, extra=b""):
    def chunk(kind, body):
        return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body) & 0xFFFFFFFF)
    raw = b"".join(b"\x00" + bytes(w * 3) for _ in range(h))
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw) + extra) + chunk(b"IEND", b""))


class Base(unittest.TestCase):
    env = {}

    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="rv_"))
        self.addCleanup(shutil.rmtree, self.root, True)
        env = {"DETOUR_LLM_PROVIDER": "fake", **self.env}
        ps = [patch("src.web_app.PROJECT_ROOT", self.root), patch.dict(os.environ, env),
              patch.object(diagnosis.Worker, "submit", lambda *a, **k: None),
              patch("src.web_app._unsafe_url_reason", lambda url: None)]
        for p in ps:
            p.start()
            self.addCleanup(p.stop)
        for k in ("DATABASE_URL", "POSTGRES_URL", "VERCEL", "DETOUR_BLOB_DIR", "BLOB_STORE_ID", "BLOB_READ_WRITE_TOKEN"):
            os.environ.pop(k, None)
        image_ux._ready.clear()
        challenge._ready.clear()


class GuestImageTest(Base):
    """Public guest mode (no DB, guest isolation on) like a cookie-scoped anonymous deployment."""
    env = {"DETOUR_AUTH": "off", "DETOUR_GUEST_ISOLATION": "on"}

    def post_image(self, client, data):
        return client.post("/analyze/image", headers=ORIGIN, content_type="multipart/form-data",
                           data={"consent": "yes", "image": (__import__("io").BytesIO(data), "s.png")})

    def test_daily_limit_bypassed_without_cookie(self):
        ok = 0
        for _ in range(image_ux.DAILY_LIMIT + 5):
            c = web_app.app.test_client(use_cookies=False)  # a script that never stores the guest cookie
            ok += self.post_image(c, png()).status_code == 200
        print("\nCOOKIELESS_OK", ok, "of", image_ux.DAILY_LIMIT + 5)
        self.assertEqual(ok, image_ux.DAILY_LIMIT + 5)  # every request is a new owner -> limit never applies

    def test_daily_limit_holds_with_cookie_sequential(self):
        c = web_app.app.test_client()
        codes = [self.post_image(c, png()).status_code for _ in range(image_ux.DAILY_LIMIT + 1)]
        self.assertEqual(codes[-1], 429)

    def test_daily_limit_race_with_same_cookie(self):
        c0 = web_app.app.test_client()
        c0.get("/")
        tok = c0.get_cookie(access.GUEST_COOKIE).value
        real = llm_client.call_llm_multimodal_json

        def slow(*a, **k):
            time.sleep(0.4)
            return real(*a, **k)
        codes = []
        with patch.object(llm_client, "call_llm_multimodal_json", slow):
            def go():
                c = web_app.app.test_client()
                c.set_cookie(access.GUEST_COOKIE, tok)
                codes.append(self.post_image(c, png()).status_code)
            ts = [threading.Thread(target=go) for _ in range(image_ux.DAILY_LIMIT + 6)]
            [t.start() for t in ts]
            [t.join() for t in ts]
        print("\nRACE_CODES", sorted(codes))
        self.assertGreater(codes.count(200), image_ux.DAILY_LIMIT)  # same cookie, concurrent -> over the limit

    def test_truncated_png_is_500(self):
        data = png()
        sig_ihdr = data[:33]  # signature + IHDR chunk only
        bad = sig_ihdr + b"\x00\x00"  # 2 stray bytes: sniff passes, strip_metadata reads a 4-byte length -> struct.error
        web_app.app.testing = False
        r = self.post_image(web_app.app.test_client(), bad)
        print("\nTRUNCATED_PNG_STATUS", r.status_code)
        self.assertEqual(r.status_code, 500)

    def test_large_image_response_size(self):
        filler = os.urandom(int(3.9 * 1024 * 1024))
        data = png(1400, 1000, extra=b"") [:-12]  # drop IEND to append a big extra chunk
        def chunk(kind, body):
            return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body) & 0xFFFFFFFF)
        data = data + chunk(b"IDAT", filler) + chunk(b"IEND", b"")
        self.assertLess(len(data), image_ux.MAX_BYTES)
        r = self.post_image(web_app.app.test_client(), data)
        print("\nUPLOAD_BYTES", len(data), "RESPONSE_BYTES", len(r.data), "STATUS", r.status_code)
        self.assertGreater(len(r.data), int(4.5 * 1024 * 1024))


class FirstClickTimeTest(Base):
    env = {"DETOUR_AUTH": "off"}

    def test_client_time_has_no_lower_bound(self):
        ch = {"id": "fc_test", "status": "open"}
        aid = challenge.start_attempt(self.root, ch, "ws_guest_x", "first_time", True, {"share_stats": True})
        a = challenge.get_attempt(self.root, aid)
        snap = {"viewport": {"width": 1280, "height": 800}, "targets": [{"box": [10, 10, 100, 40]}],
                "elements": [{"id": "e1", "box": [10, 10, 100, 40], "text": "x", "role": "link", "href": ""}]}
        out = first_click.record_click(self.root, {**ch, "snapshot": snap}, a, 50, 30, 1)
        print("\nFC_CHEAT", out["first_click_ms"], out["time_check"])
        self.assertEqual((out["first_click_ms"], out["time_check"]), (1, "ok"))


KEY = "test-secret-key-0123456789"


class ViewerPublishTest(Base):
    env = {"DETOUR_AUTH": "on", "DETOUR_SECRET_KEY": KEY}

    def test_viewer_can_publish_and_create_first_click(self):
        access.ensure_secret(web_app.app)
        made = platform_db.create_account(self.root, "owner@example.com", "correct-horse-1", "주인")
        v = platform_db.create_account(self.root, "viewer@example.com", "correct-horse-1", "보는 사람")
        with contextlib.closing(platform_db.connect(self.root)) as conn:
            conn.execute("INSERT INTO memberships VALUES (?, ?, 'viewer')", (made["workspace_id"], v["user_id"]))
            conn.commit()
        owner, viewer = web_app.app.test_client(), web_app.app.test_client()
        owner.post("/auth/login", data={"email": "owner@example.com", "password": "correct-horse-1"}, headers=ORIGIN)
        r = owner.post("/diagnoses", data={"url": "https://mine.example/"}, headers=ORIGIN)
        did = r.headers["Location"].rsplit("/", 1)[-1]
        diagnosis.DiagnosisStore(self.root).update(did, lambda d: d.update(status="completed"))
        viewer.post("/auth/login", data={"email": "viewer@example.com", "password": "correct-horse-1"}, headers=ORIGIN)
        viewer.post("/workspaces/switch", data={"workspace_id": made["workspace_id"]}, headers=ORIGIN)
        self.assertEqual(viewer.post(f"/d/{did}/start", data={}, headers=ORIGIN).status_code, 403)  # role gate works here
        r = viewer.post(f"/d/{did}/publish", data={"industry": "other", "pii_confirmed": "yes"}, headers=ORIGIN)
        from src import community_hub
        print("\nVIEWER_PUBLISH_STATUS", r.status_code, "PUBLIC", community_hub.is_public(self.root, did))
        self.assertTrue(community_hub.is_public(self.root, did))  # viewer made a private workspace diagnosis public
        anon = web_app.app.test_client()
        print("ANON_VIEW_AFTER", anon.get(f"/d/{did}").status_code)


if __name__ == "__main__":
    unittest.main()


class _FakeResp:
    output_text = '{"screen_summary": "s", "strengths": [], "screen_findings": [], "cannot_judge": []}'
    usage = None


class _FakeOpenAI:  # no network: stands in for openai.OpenAI
    def __init__(self, *a, **k):
        self.responses = self

    def create(self, **kwargs):
        _FakeOpenAI.calls.append(kwargs.get("store"))
        return _FakeResp()


_FakeOpenAI.calls = []


class ProcessCapTest(Base):
    env = {"DETOUR_AUTH": "off", "DETOUR_GUEST_ISOLATION": "on", "DETOUR_LLM_PROVIDER": "openai",
           "OPENAI_API_KEY": "sk-test-not-real", "OPENAI_MODEL": "test-model", "DETOUR_MAX_LLM_CALLS": "3"}

    def test_process_lifetime_cap_blocks_image_analysis(self):
        os.environ["DETOUR_LLM_USAGE_LOG"] = str(self.root / "usage.jsonl")
        import openai
        with patch.object(openai, "OpenAI", _FakeOpenAI), patch.object(llm_client, "_call_count", 0):
            codes = []
            for _ in range(5):
                c = web_app.app.test_client(use_cookies=False)
                codes.append(GuestImageTest.post_image(self, c, png()).status_code)
        print("\nPROCESS_CAP_CODES", codes, "STORE_ARGS", _FakeOpenAI.calls)
        self.assertEqual(codes, [200, 200, 200, 502, 502])
