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


if __name__ == "__main__":
    unittest.main()
