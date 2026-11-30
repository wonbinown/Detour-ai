"""D-096: 검색으로 들어오는 화면(커뮤니티 글·목록, 사이트 탐색 상세)에 '내 사이트도 진단받기' 진입 상자.
상자는 바로 진단을 시작하지 않고 주소를 들고 새 진단 화면으로 간다(그 화면의 외부 전송 고지를 보고 시작)."""
import re
import unittest

import pytest

from src import web_app

pytestmark = pytest.mark.unit


class DiagCtaTest(unittest.TestCase):
    def setUp(self):
        self.c = web_app.app.test_client()

    def cta(self, path):
        r = self.c.get(path)
        self.assertEqual(r.status_code, 200, path)
        html = r.get_data(as_text=True)
        return html, re.findall(r'data-testid="diag-cta" data-kind="(\w+)"', html)

    def test_community_list_and_post_have_cta(self):
        html, kinds = self.cta("/community")
        self.assertEqual(kinds, ["community"])
        slug = re.search(r'href="/community/p/([\w-]+)"', html).group(1)
        post, kinds = self.cta(f"/community/p/{slug}")
        self.assertEqual(kinds, ["post"])
        self.assertIn('action="/diagnoses/new"', post)
        self.assertRegex(post, r'<form class="dcta-form" method="get"')  # 여기서 바로 진단하지 않는다
        self.assertNotIn("dcta", self.c.get("/community?q=WCAG").get_data(as_text=True))  # 검색 결과에는 끼우지 않는다

    def test_site_page_names_the_site(self):
        html, _ = self.cta("/explore")
        host = re.search(r'href="/explore/([\w.-]+\.[a-z]{2,})"', html)
        if not host:
            self.skipTest("공개된 사이트 기록이 없습니다")
        page, kinds = self.cta(f"/explore/{host.group(1)}")
        self.assertEqual(kinds, ["site"])
        self.assertIn("말고, 내 사이트에서는?", page)

    def test_new_diagnosis_prefills_and_shows_notice(self):
        html = self.c.get("/diagnoses/new?url=my-portfolio.vercel.app").get_data(as_text=True)
        self.assertIn('value="my-portfolio.vercel.app"', html)
        self.assertIn('data-testid="external-processing"', html)
