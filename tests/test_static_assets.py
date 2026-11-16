"""정적 자산 크기·캐시(gstack 감사 2026-11-16, docs/audits/gstack/04·06, D-062).

예전에는 모든 페이지가 2 MB 전체 글꼴과 2048px 파비콘(332 KB)을 `Cache-Control: no-cache`로 받았다.
- 템플릿이 만든 정적 주소에는 내용 해시(?v=)를 붙여 1년 캐시(+Vercel CDN), 나머지는 하루.
- 글꼴은 전체 파일 하나 + swap(디자인 그대로). URL의 ?v=로 1년 캐시 → 재방문 때 다시 받지 않는다.
  동적 하위 집합(조각 92개)은 느린 회선에서 화면이 더 흔들려(CLS 0.32→0.49, TBT 362→943ms) 되돌렸다.
- 쿠키를 심는 응답은 CDN에 올리지 않는다(다른 방문자에게 같은 익명 쿠키가 가면 안 된다).
"""

import re
import shutil
import tempfile
import unittest
from pathlib import Path

from flask import Flask

from src import server_config, web_app

STATIC = Path(web_app.app.static_folder)


class StaticFilesTest(unittest.TestCase):
    def test_one_versioned_font_file_with_swap(self):
        css = (STATIC / "ac.css").read_text(encoding="utf-8")
        faces = re.findall(r"@font-face\s*\{[^}]*Pretendard[^}]*\}", css)
        self.assertEqual(len(faces), 1)
        self.assertIn('url("fonts/PretendardVariable.woff2?v=', faces[0])  # ?v= → 1년 캐시
        self.assertIn("font-display: swap", faces[0])                     # 디자인(첫 화면 글꼴) 그대로
        self.assertTrue((STATIC / "fonts" / "PretendardVariable.woff2").exists())
        self.assertFalse((STATIC / "fonts" / "pretendard").exists())       # 되돌린 동적 하위 집합

    def test_favicon_is_small(self):
        data = (STATIC / "favicon.png").read_bytes()
        self.assertLess(len(data), 20_000)
        w, h = int.from_bytes(data[16:20], "big"), int.from_bytes(data[20:24], "big")
        self.assertEqual((w, h), (96, 96))


class StaticCacheTest(unittest.TestCase):
    def setUp(self):
        self.c = web_app.app.test_client()

    def test_page_links_versioned_assets(self):
        page = self.c.get("/privacy").data.decode("utf-8")
        self.assertRegex(page, r'/static/ac\.css\?v=[0-9a-f]{12}"')
        self.assertRegex(page, r'/static/favicon\.png\?v=[0-9a-f]{12}"')
        self.assertNotIn("pretendard.css", page)

    def test_versioned_asset_cached_for_a_year(self):
        v = server_config.static_version(web_app.app.static_folder, "ac.css")
        r = self.c.get(f"/static/ac.css?v={v}")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.headers["Cache-Control"], server_config.STATIC_CACHE_VERSIONED)
        r.close()

    def test_font_from_css_cached_for_a_year_and_plain_asset_for_a_day(self):
        r = self.c.get("/static/fonts/PretendardVariable.woff2?v=1.3.9")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.headers["Cache-Control"], server_config.STATIC_CACHE_VERSIONED)
        r.close()
        r = self.c.get("/static/fonts/BarlowCondensed-Bold.ttf")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.headers["Cache-Control"], server_config.STATIC_CACHE_PLAIN)
        r.close()

    def test_html_pages_stay_uncached(self):
        self.assertNotIn("max-age=31536000", self.c.get("/privacy").headers.get("Cache-Control", ""))

    def test_version_changes_with_content(self):
        tmp = Path(tempfile.mkdtemp(prefix="static_v_"))
        self.addCleanup(shutil.rmtree, tmp, True)
        f = tmp / "a.css"
        f.write_text("a{}", encoding="utf-8")
        v1 = server_config.static_version(str(tmp), "a.css")
        f.write_text("a{color:red}", encoding="utf-8")
        v2 = server_config.static_version(str(tmp), "a.css")
        self.assertNotEqual(v1, v2)
        self.assertIsNone(server_config.static_version(str(tmp), "../outside.css"))
        self.assertIsNone(server_config.static_version(str(tmp), "missing.css"))


class StaticCookieNotSharedTest(unittest.TestCase):
    def test_response_setting_cookie_is_not_cdn_cached(self):
        tmp = Path(tempfile.mkdtemp(prefix="static_ck_"))
        self.addCleanup(shutil.rmtree, tmp, True)
        (tmp / "static").mkdir()
        (tmp / "static" / "x.css").write_text("x{}", encoding="utf-8")
        app = Flask("t", root_path=str(tmp))
        server_config.apply(app)

        @app.after_request  # 나중에 등록한 것이 먼저 돈다: 보안 헤더보다 먼저 쿠키를 심는 web_app._guest_cookie와 같은 순서
        def _cookie(resp):
            resp.set_cookie("detour_guest", "token")
            return resp

        r = app.test_client().get("/static/x.css?v=abc")
        self.assertEqual(r.headers["Cache-Control"], server_config.STATIC_CACHE_NO_CDN)
        self.assertNotIn("s-maxage", r.headers["Cache-Control"])
        r.close()


if __name__ == "__main__":
    unittest.main()
