"""D-087 3차 AI 탐색 리플레이: 운영팀 데모의 실제 단계 화면·클릭 좌표만 쓰고, 이미지 주소는 데모에 있는 파일만 내준다."""
import json
import os
import re
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import pytest

from src import challenge, web_app

pytestmark = pytest.mark.unit


class ReplayTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="rp_"))
        self.addCleanup(shutil.rmtree, self.root, True)
        env = {k: v for k, v in os.environ.items() if k not in ("DATABASE_URL", "POSTGRES_URL")}
        env.update({"DETOUR_AUTH": "off", "DETOUR_LLM_PROVIDER": "fake"})
        for p in (patch("src.web_app.PROJECT_ROOT", self.root), patch.dict(os.environ, env, clear=True)):
            p.start()
            self.addCleanup(p.stop)
        self.c = web_app.app.test_client()
        self.demo = next(d for d in challenge.demo_seeds() if d["slug"].startswith("nhis-"))

    def test_replay_data_comes_from_demo_records(self):
        page = self.c.get("/explore").get_data(as_text=True)
        self.assertIn('data-testid="explore-replay"', page)
        data = json.loads(re.search(r'<script type="application/json" data-rp-data>(.*?)</script>', page, re.S).group(1))
        self.assertTrue(data)
        r = next(x for x in data if x["slug"] == self.demo["slug"])
        pages = self.demo["snapshot"]["pages"]
        self.assertEqual(len(r["pages"]), len(pages))
        self.assertEqual(r["pages"][0]["box"], pages[0]["go"]["box"])  # AI가 실제로 누른 자리 그대로
        self.assertEqual(r["pages"][0]["text"], pages[0]["go"]["text"])
        self.assertIsNone(r["pages"][-1]["box"])  # 마지막은 도착 화면
        self.assertEqual(r["cid"], "ch_demo_" + self.demo["slug"])
        site = self.c.get("/explore/nhis.or.kr").get_data(as_text=True)
        self.assertIn('data-testid="explore-replay"', site)  # 이 사이트의 데모가 있으면 상세에도

    def test_image_route_serves_only_demo_files(self):
        slug, shot = self.demo["slug"], self.demo["snapshot"]["pages"][0]["shot"]
        r = self.c.get(f"/replay/{slug}/{shot}")
        self.assertEqual(r.status_code, 200)
        self.assertIn("public", r.headers["Cache-Control"])
        self.assertEqual(self.c.get(f"/replay/{slug}/demo.json").status_code, 404)
        self.assertEqual(self.c.get(f"/replay/{slug}/..%2Fdemo.json").status_code, 404)
        self.assertEqual(self.c.get("/replay/nope/step_001.png").status_code, 404)


if __name__ == "__main__":
    unittest.main()
