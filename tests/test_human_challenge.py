"""CHALLENGE-03(D-083) 사람이 먼저 만드는 챌린지: 내가 찍은 화면 + 누른 곳 표시 → 바로 공개(D-093) → 플레이.
로컬 SQLite 계정 저장소와 시험용 객체 폴더(DETOUR_OBJECT_DIR)를 쓴다. LLM·외부 접속 없음."""
import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import pytest

from src import access, challenge, human_challenge, web_app

pytestmark = pytest.mark.unit
KEY = "test-secret-key-0123456789"
ORIGIN = {"Origin": "http://localhost"}
SHOTS = Path(__file__).resolve().parents[1] / "static" / "posts" / "kyobobook-shipping-return"
URL = "https://www.kyobobook.co.kr/"
GOAL = "교보문고에서 책을 반품할 때 택배비가 얼마인지 안내하는 화면을 찾는다"


class HumanChallengeTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="hf_"))
        self.addCleanup(shutil.rmtree, self.root, True)
        env = {k: v for k, v in os.environ.items() if k not in ("DATABASE_URL", "POSTGRES_URL")}
        env.update({"DETOUR_AUTH": "on", "DETOUR_SECRET_KEY": KEY, "DETOUR_LLM_PROVIDER": "fake",
                    "DETOUR_OBJECT_DIR": str(self.root / "objects"), "DETOUR_PLATFORM_ADMINS": "admin@example.com"})
        for p in (patch("src.web_app.PROJECT_ROOT", self.root), patch.dict(os.environ, env, clear=True),
                  patch("src.browser_safety.NetworkPolicy.check_url",
                        lambda self, url: type("D", (), {"allowed": True, "reason": ""})())):
            p.start()
            self.addCleanup(p.stop)
        self.addCleanup(setattr, web_app.app, "secret_key", web_app.app.secret_key)
        access.ensure_secret(web_app.app)
        self.images = [(SHOTS / f"0{i}.jpg").read_bytes() for i in (1, 2, 3)]

    def user(self, email):
        c = web_app.app.test_client()
        self.assertEqual(c.post("/auth/signup", data={"email": email, "name": email.split("@")[0], "password": "correct-horse-1"},
                                headers=ORIGIN).status_code, 303)
        return c

    def meta(self, **over):
        boxes = [{"box": [10, 10, 200, 60], "note": "고객센터"}, {"box": [40, 100, 300, 50], "note": "자주 묻는 질문"},
                 {"box": [20, 200, 400, 80], "note": "택배반송료 2,500원"}]
        return {"url": URL, "goal": GOAL, "title": "교보문고 반품 택배비", "pii_confirmed": True, "pages": boxes, **over}

    def submit(self, c, meta=None, images=None, cid=None, cover=None, raw_meta=None):
        data = {"meta": raw_meta if raw_meta is not None else json.dumps(meta or self.meta()),
                "images": [(__import__("io").BytesIO(b), f"{i}.jpg") for i, b in enumerate(images or self.images)]}
        if cid:
            data["cid"] = cid
        if cover:
            data["cover"] = (__import__("io").BytesIO(cover), "cover.jpg")
        return c.post("/challenges/new/screens", data=data, headers=ORIGIN, content_type="multipart/form-data")

    def test_full_flow_submit_review_play_and_delete(self):
        guest = web_app.app.test_client()
        self.assertIn(self.submit(guest).status_code, (302, 401))  # 로그인해야 만든다(로그인 필수 모드는 관문이 302, 선택 모드는 401)
        maker = self.user("maker@example.com")
        self.assertIn('id="hf-files"', maker.get("/challenges/new/screens").get_data(as_text=True))
        r = self.submit(maker)
        self.assertEqual(r.status_code, 200, r.data)
        with challenge._db(self.root) as conn:
            cid = conn.execute("SELECT id FROM challenges WHERE mode = 'human_first'").fetchone()["id"]
        ch = challenge.get(self.root, cid)
        # 제출하면 바로 공개(D-093): 운영팀 승인 없이 목록·플레이에 나온다
        self.assertEqual((ch["status"], len(ch["snapshot"]["pages"]), ch["snapshot"]["time_limit_s"]), ("open", 3, 60))
        self.assertEqual(r.get_json()["next"], f"/c/{cid}")
        self.assertIsNone(ch["snapshot"]["pages"][-1]["go"])
        self.assertTrue((self.root / "objects").exists())
        other = self.user("other@example.com")
        self.assertEqual(other.get(f"/c/{cid}/raw/0").status_code, 404)  # 원본(raw) 화면은 만든 사람·운영팀만
        # D-093 전에 '승인 대기'로 남은 챌린지는 만든 사람이 내 기록을 열면 공개된다
        with challenge._db(self.root) as conn:
            conn.execute("UPDATE challenges SET status = 'pending' WHERE id = ?", (cid,))
            conn.commit()
        self.assertEqual(guest.get(f"/c/{cid}").status_code, 404)
        other.get("/challenges/mine")
        self.assertEqual(challenge.get(self.root, cid)["status"], "pending")  # 남의 것은 안 바뀐다
        maker.get("/challenges/mine")
        self.assertEqual(challenge.get(self.root, cid)["status"], "open")
        listing = guest.get("/challenges").get_data(as_text=True)
        self.assertIn(cid, listing)
        self.assertIn("사람이 만든 길", listing)
        intro = guest.get(f"/c/{cid}").get_data(as_text=True)
        self.assertIn("만든 사람은 화면을", intro)
        self.assertIn('data-testid="hf-report"', intro)  # 신고는 맨 아래(D-097)
        for tid in ("vs-board", "level-help", "share", "crowd-unlock", "start-thumb", "similar"):
            self.assertIn(f'data-testid="{tid}"', intro)
        self.assertLess(intro.index("AI도 이 과제를"), intro.index('data-testid="hf-report"'))
        self.assertIn("AI도 이 과제를 해 볼까요?", intro)
        # 플레이: 헛클릭 → 표시한 네모 → 다음 → 도착
        player = self.user("player@example.com")
        r = player.post(f"/c/{cid}/start", data={"persona": "first_time", "consent": "yes"}, headers=ORIGIN)
        aid = r.headers["Location"].rsplit("/", 1)[-1]
        self.assertEqual(player.get(f"/c/{cid}/img/0?a={aid}").status_code, 200)
        evs = [{"seq": 1, "cid": "e1", "t_ms": 800, "kind": "click", "x": 900, "y": 700},
               {"seq": 2, "cid": "e2", "t_ms": 1500, "kind": "click", "x": 50, "y": 30},
               {"seq": 3, "cid": "e3", "t_ms": 2500, "kind": "click", "x": 100, "y": 120}]
        st = player.post(f"/c/{cid}/a/{aid}/events", json={"events": evs}, headers=ORIGIN).get_json()
        self.assertEqual((st["ended"], st["result"]), (True, "reached"))
        res = player.get(f"/c/{cid}/a/{aid}").get_data(as_text=True)
        self.assertIn("만든 사람의 길", res)
        self.assertNotIn("AI 경로", res)
        # 신고(한 번만) → 운영팀 목록 → 만든 사람이 지우면 이미지·신고도 지움
        player.post(f"/c/{cid}/report", data={"reason": "wrong"}, headers=ORIGIN)
        player.post(f"/c/{cid}/report", data={"reason": "wrong"}, headers=ORIGIN)
        self.assertEqual(human_challenge.admin_lists(self.root)["reported"][0]["reports"], 1)
        self.assertEqual(maker.post(f"/c/{cid}/delete", headers=ORIGIN).status_code, 303)
        self.assertEqual(challenge.get(self.root, cid)["status"], "deleted")
        self.assertFalse([p for p in (self.root / "objects").rglob("*.jpg")])
        self.assertFalse(human_challenge.admin_lists(self.root)["reported"])
        self.assertEqual(guest.get(f"/c/{cid}").status_code, 404)

    def test_validation_messages(self):
        maker = self.user("v@example.com")
        cases = [(self.meta(pii_confirmed=False), self.images, "개인정보"),
                 (self.meta(goal="원하는 책을 찾는다 아무거나"), self.images, "구체적으로"),
                 (self.meta(goal="검색창에 책 이름을 입력해 찾는다"), self.images, "검색어"),
                 (self.meta(pages=self.meta()["pages"][:2]), self.images, "맞지 않습니다"),
                 (self.meta(pages=[{"box": [0, 0, 3, 3]}] * 3), self.images, "너무 작습니다"),
                 (self.meta(pages=self.meta()["pages"][:1]), self.images[:1], "2~8장"),
                 (self.meta(), [b"not an image"] * 3, "1번째 화면")]
        for meta, imgs, want in cases:
            r = self.submit(maker, meta, imgs)
            self.assertNotEqual(r.status_code, 200, want)
            self.assertIn(want, r.get_json()["error"], want)

    def test_owner_close_removes_images_and_admin_hide(self):
        maker = self.user("c@example.com")
        admin = self.user("admin@example.com")
        ids = []
        for _ in range(2):
            self.assertEqual(self.submit(maker, cover=self.images[0]).status_code, 200)
        with challenge._db(self.root) as conn:
            ids = [r["id"] for r in conn.execute("SELECT id FROM challenges WHERE mode = 'human_first' ORDER BY created_at").fetchall()]
        maker.post(f"/c/{ids[0]}/close", headers=ORIGIN)
        admin.post(f"/admin/challenges/{ids[1]}", data={"action": "hide"}, headers=ORIGIN)
        self.assertEqual([challenge.get(self.root, i)["status"] for i in ids], ["closed", "closed"])
        self.assertFalse([p for p in (self.root / "objects").rglob("*.jpg")])

    def test_daily_limit(self):
        maker = self.user("p@example.com")
        for _ in range(human_challenge.DAILY_SUBMITS):
            self.assertEqual(self.submit(maker).status_code, 200)
        r = self.submit(maker)
        self.assertEqual(r.status_code, 429)
        self.assertIn("하루에", r.get_json()["error"])

    def test_cover_is_card_thumbnail(self):
        maker = self.user("t@example.com")
        guest = web_app.app.test_client()
        self.assertEqual(self.submit(maker, cover=self.images[2]).status_code, 200)
        with challenge._db(self.root) as conn:
            cid = conn.execute("SELECT id FROM challenges WHERE mode = 'human_first'").fetchone()["id"]
        snap = challenge.get(self.root, cid)["snapshot"]
        self.assertEqual(snap["cover"], "cover.jpg")
        with web_app.app.test_request_context():
            url = web_app.url_for("challenge_start_image", cid=cid)
        got = maker.get(url)
        self.assertEqual(got.status_code, 200)
        self.assertEqual(got.data, human_challenge.load_cover(self.root, challenge.get(self.root, cid))[0])  # 목록 카드는 썸네일을 쓴다
        self.assertEqual(maker.get(f"/c/{cid}/raw/cover").status_code, 200)
        self.assertIn(guest.get(f"/c/{cid}/raw/cover").status_code, (302, 404))  # 남은 못 본다
        self.assertEqual(self.user("x@example.com").get(f"/c/{cid}/raw/cover").status_code, 404)
        r = self.submit(maker, cover=b"not an image")
        self.assertIn("썸네일", r.get_json()["error"])

    def test_upload_over_1mb_is_accepted_and_bad_input_is_rejected(self):
        """앱 기본 요청 상한(1MB)이 화면 여러 장 제출을 막던 문제(D-093). 큰 제출은 받고, 형식이 틀린 값은 400으로."""
        maker = self.user("b@example.com")
        big = self.images[0] + b"\0" * 500_000  # JPEG 끝 뒤 덧붙은 바이트(형식은 그대로)
        r = self.submit(maker, images=[big, big, big])
        self.assertNotEqual(r.status_code, 413, r.data[:200])
        self.assertEqual(self.submit(maker, raw_meta="[1, 2]").status_code, 400)
        self.assertEqual(self.submit(maker, raw_meta=json.dumps({**self.meta(), "goal": ["x"]})).status_code, 400)
        self.assertEqual(self.submit(maker, cid="ch_x'; DROP TABLE challenges;--").status_code, 400)
        self.assertEqual(self.submit(maker, raw_meta="x" * (human_challenge.MAX_META + 1)).status_code, 400)
        r = self.submit(maker, meta=self.meta(title="<script>alert(1)</script>\u0000제목"))
        self.assertEqual(r.status_code, 200, r.data[:300])
        cid = r.get_json()["next"].rsplit("/", 1)[-1]
        self.assertNotIn("\u0000", challenge.get(self.root, cid)["snapshot"]["title"])
        page = web_app.app.test_client().get("/challenges").get_data(as_text=True)
        self.assertNotIn("<script>alert(1)</script>", page)

    def test_post_bounced_to_login_comes_back_to_same_page(self):
        guest = web_app.app.test_client()
        r = guest.post(f"/c/nope/delete", headers={**ORIGIN, "Referer": "http://localhost/challenges/new/screens"})
        self.assertIn("next=/challenges/new/screens", __import__("urllib.parse").parse.unquote(r.headers.get("Location", "")))
        r = guest.post(f"/c/nope/delete", headers={**ORIGIN, "Referer": "https://evil.example/x"})
        self.assertNotIn("evil", r.headers.get("Location", ""))


if __name__ == "__main__":
    unittest.main()
