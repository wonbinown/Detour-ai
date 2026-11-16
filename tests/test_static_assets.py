"""정적 자산 크기·캐시(gstack 감사 2026-11-16, docs/audits/gstack/04-lighthouse-report.md).

예전에는 모든 페이지가 2 MB 전체 글꼴과 2048px 파비콘(332 KB)을 `Cache-Control: no-cache`로 받았다.
- 글꼴은 Pretendard 동적 하위 집합(필요한 글자 조각만)으로 바꾼다.
- 템플릿이 만든 정적 주소에는 내용 해시(?v=)를 붙여 1년 캐시(+Vercel CDN), 나머지는 하루.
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
    def test_full_font_is_gone_and_subset_css_points_to_real_files(self):
        self.assertFalse((STATIC / "fonts" / "PretendardVariable.woff2").exists())
        self.assertNotIn("PretendardVariable.woff2", (STATIC / "ac.css").read_text(encoding="utf-8"))
        css = (STATIC / "fonts" / "pretendard" / "pretendard.css").read_text(encoding="utf-8")
        files = re.findall(r'url\("([^"]+\.woff2)"\)', css)
        self.assertEqual(len(files), 92)
        self.assertEqual(len(re.findall(r"unicode-range:", css)), 92)
        self.assertNotIn("Pretendard Variable", css)        # 서비스 글꼴 이름(--body)은 "Pretendard"
        for name in files:
            p = STATIC / "fonts" / "pretendard" / name
            self.assertTrue(p.exists(), name)
            self.assertLess(p.stat().st_size, 120_000, name)  # 조각 하나가 예전 전체(2 MB)를 대신하지 않는다

    def test_favicon_is_small(self):
        data = (STATIC / "favicon.png").read_bytes()
        self.assertLess(len(data), 20_000)
        w, h = int.from_bytes(data[16:20], "big"), int.from_bytes(data[20:24], "big")
        self.assertEqual((w, h), (96, 96))


class StaticCacheTest(unittest.TestCase):
    def setUp(self):
        self.c = web_app.app.test_client()

    def test_page_links_versioned_assets_and_subset_font(self):
        page = self.c.get("/privacy").data.decode("utf-8")
        self.assertRegex(page, r'/static/ac\.css\?v=[0-9a-f]{12}"')
        self.assertRegex(page, r'/static/fonts/pretendard/pretendard\.css\?v=[0-9a-f]{12}"')
        self.assertRegex(page, r'/static/favicon\.png\?v=[0-9a-f]{12}"')

    def test_versioned_asset_cached_for_a_year(self):
        v = server_config.static_version(web_app.app.static_folder, "ac.css")
        r = self.c.get(f"/static/ac.css?v={v}")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.headers["Cache-Control"], server_config.STATIC_CACHE_VERSIONED)
        r.close()

    def test_plain_asset_cached_for_a_day(self):
        r = self.c.get("/static/fonts/pretendard/PretendardVariable.subset.0.woff2")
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
