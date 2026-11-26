"""SEO-01 검색 노출 기본기(D-054): 사이트맵·RSS에 공개 글과 공개 진단 사이트를 알리고, 페이지마다 요약·대표 주소·공유 정보를 낸다.
로컬 SQLite 커뮤니티 저장소를 쓴다(내장 Postgres·실제 실행 기록 불필요). LLM 호출 없음."""
import os
import re
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from xml.etree import ElementTree

import pytest

from src import access, community_hub, web_app

pytestmark = pytest.mark.unit
SITE = "https://www.detourai.co.kr"
NS = {"s": "http://www.sitemaps.org/schemas/sitemap/0.9"}


class SeoTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="seo_"))
        self.addCleanup(shutil.rmtree, self.root, True)
        env = {k: v for k, v in os.environ.items() if k not in ("DATABASE_URL", "POSTGRES_URL")}
        env.update({"DETOUR_AUTH": "on", "DETOUR_SECRET_KEY": "test-secret-key-0123456789", "DETOUR_SITE_URL": SITE,
                    "DETOUR_LLM_PROVIDER": "fake"})
        for p in (patch("src.web_app.PROJECT_ROOT", self.root), patch.dict(os.environ, env, clear=True)):
            p.start()
            self.addCleanup(p.stop)
        self.addCleanup(setattr, web_app.app, "secret_key", web_app.app.secret_key)
        access.ensure_secret(web_app.app)
        self.seeded = [p["slug"] for p in community_hub.public_posts(self.root)]  # 초기 운영팀 글(공개)
        with community_hub._db(self.root) as conn:
            for slug, vis, status in (("secret-draft", "team", "draft"), ("in-review", "public", "review")):
                conn.execute("INSERT INTO hub_posts (id, slug, kind, title, summary, body, tags, visibility, status, author_id, "
                             "author_name, sources, related, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                             (f"p_{slug}", slug, "guide", "비공개 " + slug, "요약", "본문", "", vis, status, "u1", "운영팀", "[]", "{}",
                              "2026-11-09T00:00:00+00:00", "2026-11-09T00:00:00+00:00"))
            for did, host, vis in (("D-public", "open.example", "community"), ("D-private", "hidden.example", "private")):
                conn.execute("INSERT INTO hub_reports (diagnosis_id, owner_ws, host, url, industry, industry_source, status, "
                             "problem_types, findings, visibility, published_at) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                             (did, "ws1", host, f"https://{host}/", "public", "user", "completed", "", "[]", vis,
                              "2026-11-07T09:00:00+00:00"))
            conn.commit()
        self.client = web_app.app.test_client()

    def test_sitemap_lists_public_posts_and_sites_only_and_every_url_opens(self):
        """AC-1·AC-2·AC-3: 공개·게시 글과 공개 진단이 있는 사이트가 들어가고, 초안·검토 중·비공개·로그인 전용 주소는 없다.
        들어간 주소는 로그인하지 않은 방문자에게 모두 200이다."""
        self.assertTrue(self.seeded)
        r = self.client.get("/sitemap.xml")
        self.assertEqual(r.status_code, 200)
        locs = [e.text for e in ElementTree.fromstring(r.data).findall("s:url/s:loc", NS)]
        paths = [loc[len(SITE):] for loc in locs]
        self.assertTrue(all(loc.startswith(SITE + "/") for loc in locs))
        for p in ("/", "/explore", "/community", "/privacy", "/terms", "/contact"):
            self.assertIn(p, paths)
        for slug in self.seeded:
            self.assertIn(f"/community/p/{slug}", paths)
        self.assertIn("/explore/open.example", paths)
        for hidden in ("/community/p/secret-draft", "/community/p/in-review", "/explore/hidden.example", "/sites"):
            self.assertNotIn(hidden, paths)
        visitor = web_app.app.test_client()
        for p in paths:
            self.assertEqual(visitor.get(p).status_code, 200, p)

    def test_rss_has_recent_public_posts(self):
        """AC-4: RSS 항목은 최근 공개 글(제목·주소·요약·게시 시각)이고 비공개 글은 없다."""
        r = self.client.get("/rss.xml")
        self.assertEqual(r.status_code, 200)
        items = ElementTree.fromstring(r.data).findall("channel/item")
        links = [i.findtext("link") for i in items]
        self.assertEqual(len(items), min(len(self.seeded), web_app.RSS_LIMIT))
        self.assertEqual(links[0], f"{SITE}/community/p/{self.seeded[0]}")
        self.assertTrue(all(i.findtext("pubDate") and i.findtext("description") for i in items))
        self.assertFalse([l for l in links if "secret-draft" in l or "in-review" in l])

    def test_feeds_survive_store_failure(self):
        """AC-5: 커뮤니티 저장소를 못 읽어도 사이트맵은 고정 페이지, RSS는 소개 한 건으로 200."""
        with patch.object(community_hub, "public_posts", side_effect=RuntimeError("db down")):
            sm = self.client.get("/sitemap.xml")
            rss = self.client.get("/rss.xml")
        self.assertEqual(sm.status_code, 200)
        self.assertIn(f"<loc>{SITE}/community</loc>", sm.get_data(as_text=True))
        self.assertEqual(rss.status_code, 200)
        self.assertEqual(len(ElementTree.fromstring(rss.data).findall("channel/item")), 1)

    def head(self, path):
        page = self.client.get(path).get_data(as_text=True)
        meta = dict(re.findall(r'<meta (?:name|property)="([^"]+)" content="([^"]*)"', page))
        canonical = re.search(r'<link rel="canonical" href="([^"]+)"', page).group(1)
        return meta, canonical

    def test_pages_have_own_description_canonical_and_og(self):
        """AC-6: 글 페이지는 글 요약이 설명·og:description이 되고 og:type=article, 대표 주소는 검색어 없는 경로.
        목록 페이지들의 설명은 서로 다르고 서비스 기본 설명과도 다르다."""
        post = community_hub.get_post(self.root, self.seeded[0])
        meta, canonical = self.head(f"/community/p/{post['slug']}")
        self.assertEqual(canonical, f"{SITE}/community/p/{post['slug']}")
        self.assertEqual(meta["og:url"], canonical)
        self.assertEqual(meta["og:type"], "article")
        self.assertTrue(meta["og:title"].startswith(post["title"][:20].replace('"', "&#34;")))
        self.assertTrue(meta["description"] and meta["description"] == meta["og:description"])
        self.assertNotEqual(meta["description"], web_app.SITE_DESCRIPTION)

        descriptions = {}
        for path in ("/", "/explore?q=abc&page=2", "/community", "/explore/open.example"):
            meta, canonical = self.head(path)
            self.assertEqual(canonical, SITE + path.split("?")[0])
            self.assertEqual(meta["og:type"], "website")
            descriptions[path] = meta["description"]
        self.assertEqual(descriptions["/"], web_app.SITE_DESCRIPTION)
        self.assertEqual(len(set(descriptions.values())), 4)
        self.assertIn("open.example", descriptions["/explore/open.example"])

class AdsensePagePolicyTest(SeoTest):
    """D-072: 광고는 읽을 내용이 있는 화면에만, 검색에는 공개 안내·글·사이트 기록만. 탭 제목은 그런 화면만 페이지 제목."""

    def page(self, path, client=None):
        r = (client or self.client).get(path)
        html = r.get_data(as_text=True)
        title = re.search(r"<title>(.*?)</title>", html, re.S).group(1).strip()
        return r.status_code, "adsbygoogle" in html, 'name="robots" content="noindex' in html, title, html

    def test_ads_only_on_content_pages(self):
        post = self.seeded[0]
        for path in ("/", "/community", f"/community/p/{post}", "/about"):
            code, ads, noindex, _t, _h = self.page(path)
            self.assertEqual(code, 200, path)
            self.assertTrue(ads, path)
            self.assertFalse(noindex, path)
        for path in ("/auth/login", "/auth/signup", "/projects", "/runs", "/challenges/mine", "/no-such-page"):
            code, ads, noindex, _t, _h = self.page(path)
            self.assertFalse(ads, path)
            self.assertTrue(noindex or code in (301, 302, 303), path)  # 로그인 필수 화면은 로그인으로 넘긴다
        for path in ("/privacy", "/terms", "/contact", "/challenges"):  # 검색에는 두되 광고는 없음
            code, ads, noindex, _t, _h = self.page(path)
            self.assertEqual(code, 200, path)
            self.assertFalse(ads, path)
            self.assertFalse(noindex, path)

    def test_registered_site_without_records_is_thin_until_a_post_covers_it(self):
        # 운영팀 관찰 글(3차)이 없는 등록 사이트로 확인한다. 운영팀 정밀 진단(D-077)도 없는 상태로 본다
        from unittest.mock import patch as _patch
        from src import ops_diagnoses
        empty = self.root / "no_ops"
        empty.mkdir()
        self._ops = _patch.object(ops_diagnoses, "DIR", empty)
        self._ops.start()
        self.addCleanup(self._ops.stop)
        community_hub.seed_sites(self.root)
        code, ads, noindex, _t, html = self.page("/explore/vercel.com")
        self.assertEqual(code, 200)
        self.assertFalse(ads)
        self.assertTrue(noindex)
        self.assertNotIn('data-testid="site-posts"', html)
        self.assertNotIn(f"{SITE}/explore/vercel.com<", self.client.get("/sitemap.xml").get_data(as_text=True))
        with community_hub._db(self.root) as conn:
            conn.execute("INSERT INTO hub_posts (id, slug, kind, title, summary, body, tags, visibility, status, author_id, "
                         "author_name, sources, related, created_at, updated_at, published_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                         ("p_vc", "vercel-walk", "case", "Vercel 무료 요금제 한도 찾기", "요약", "본문", "", "public", "published", "team_seed",
                          "운영팀", "[]", '{"site": "www.vercel.com"}', "2026-11-23T00:00:00+00:00", "2026-11-23T00:00:00+00:00",
                          "2026-11-23T00:00:00+00:00"))
            conn.commit()
        code, ads, noindex, _t, html = self.page("/explore/vercel.com")
        self.assertTrue(ads)
        self.assertFalse(noindex)
        self.assertIn("/community/p/vercel-walk", html)
        self.assertIn(f"{SITE}/explore/vercel.com<", self.client.get("/sitemap.xml").get_data(as_text=True))

    def test_site_with_operator_diagnosis_has_content_ads_and_sitemap(self):
        """D-077: 사람이 도착 화면을 확인한 운영팀 정밀 진단이 있는 사이트 기록은 읽을 내용이 있는 화면이다."""
        from src import ops_diagnoses
        community_hub.seed_sites(self.root)
        rec = ops_diagnoses.load_all().get("vercel.com")
        self.assertTrue(rec and rec["tasks"], "저장소에 vercel.com 운영팀 정밀 진단이 있어야 한다")
        code, ads, noindex, _t, html = self.page("/explore/vercel.com")
        self.assertEqual(code, 200)
        self.assertIn('data-testid="site-ops"', html)
        self.assertTrue(ads)
        self.assertFalse(noindex)
        self.assertIn(f"{SITE}/explore/vercel.com<", self.client.get("/sitemap.xml").get_data(as_text=True))
        img = rec["tasks"][0]["final_img"]
        self.assertEqual(self.client.get(f"/explore-ops/img/{img}").status_code, 200)
        self.assertEqual(self.client.get("/explore-ops/img/..%2Fvercel.com.json").status_code, 404)
        skipped = self.page("/explore/gov.kr")[4]
        self.assertIn('data-testid="site-access"', skipped)
        self.assertIn("자동 탐색이 막힌 사이트", skipped)  # 차단은 사람용 문장, 원문은 기록 자세히에(D-087)

    def test_tab_title_is_page_title_only_on_indexed_pages(self):
        post = community_hub.get_post(self.root, self.seeded[0])
        self.assertTrue(self.page(f"/community/p/{post['slug']}")[3].startswith(post["title"][:10].replace("'", "&#39;")))
        self.assertEqual(self.page("/about")[3], "소개 — DETOUR AI")
        self.assertTrue(self.page("/")[3].startswith("DETOUR AI — 사람 vs AI"))  # 메인은 검색어가 들어간 제목(D-094)
        self.assertEqual(self.page("/auth/login")[3], "DETOUR AI")

    def test_about_page_is_public_and_in_sitemap(self):
        code, _a, _n, _t, html = self.page("/about", web_app.app.test_client())
        self.assertEqual(code, 200)
        self.assertIn('data-testid="about"', html)
        self.assertIn(f"<loc>{SITE}/about</loc>", self.client.get("/sitemap.xml").get_data(as_text=True))

    def test_sidebar_puts_new_diagnosis_on_top_and_account_at_bottom(self):
        with patch.object(access, "login_optional", return_value=True):  # 운영은 로그인 선택 모드(D-046)
            html = self.page("/community")[4]
        aside = html[html.index('<aside class="sidebar"'):html.index("</aside>")]
        self.assertNotIn("처음 화면", aside)
        self.assertNotIn("로그인하지 않음", aside)
        self.assertLess(aside.index("side-new"), aside.index('aria-label="둘러보기"'))
        self.assertLess(aside.index('aria-label="둘러보기"'), aside.index('data-testid="workspace"'))
        self.assertLess(aside.index("UX 커뮤니티"), aside.index("사이트 탐색"))
        self.assertIn('href="/auth/login"', aside[aside.index('data-testid="workspace"'):])
        self.assertIn('href="/about"', aside)

    def test_guest_menu_has_no_empty_projects_or_task_records(self):
        # D-082: 광고 심사·비로그인 방문자에게 빈 '프로젝트·과제 기록' 메뉴를 보이지 않는다. '진단'은 남긴다
        with patch.object(access, "login_optional", return_value=True), patch.object(access, "enabled", return_value=True):
            for path in ("/community", "/explore", "/about"):
                html = self.page(path, web_app.app.test_client())[4]
                with self.subTest(path=path):
                    self.assertNotIn('href="/projects"', html)
                    self.assertNotIn('href="/runs"', html)
            aside = html[html.index('<aside class="sidebar"'):html.index("</aside>")] if '<aside class="sidebar"' in html else ""
            if aside:
                self.assertIn('href="/diagnoses"', aside)


if __name__ == "__main__":
    unittest.main()
