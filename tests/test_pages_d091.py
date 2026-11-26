"""D-091: 글만 있던 화면에 색과 구조. 결과 구성 막대(과제 기록), 글 썸네일(커뮤니티·소개), 설명형 빈 화면."""
import re
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import pytest

from src import community_hub, web_app
from test_runs_page import write

pytestmark = pytest.mark.unit


class PagesTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="d091_"))
        self.addCleanup(shutil.rmtree, self.root, True)
        p = patch("src.web_app.PROJECT_ROOT", self.root)
        p.start()
        self.addCleanup(p.stop)
        self.c = web_app.app.test_client()

    def test_runs_mix_counts_every_record_and_links_to_filter(self):
        write(self.root, "20261101T000000Z_a", criteria=[("요금표가 보인다", "yes")])
        write(self.root, "20261102T000000Z_b", criteria=[("요금표가 보인다", "yes")])
        write(self.root, "20261103T000000Z_c", verdict="FAILURE", status="finished_failure", criteria=[("x", "no")])
        page = self.c.get("/runs").get_data(as_text=True)
        self.assertIn('data-testid="run-mix"', page)
        self.assertIn("전체 3건의 판정", page)
        self.assertRegex(page, r"도달함 <b>2</b><span class=\"pg-pct\">67%</span>")
        self.assertRegex(page, r"도달하지 못함 <b>1</b><span class=\"pg-pct\">33%</span>")
        self.assertIn("verdict=reached", page)
        self.assertEqual(len(re.findall(r'class="rl-item pg-stripe k-reached"', page)), 2)
        # 필터를 걸어도 막대는 전체 기준(같은 숫자)
        self.assertIn("전체 3건의 판정", self.c.get("/runs?verdict=not_reached").get_data(as_text=True))

    def test_no_mix_without_records(self):
        self.assertNotIn('data-testid="run-mix"', self.c.get("/runs").get_data(as_text=True))

    def test_post_cover_is_first_own_image_only(self):
        body = "[관찰] 글\n![바깥](https://evil.example/a.png)\n\n![첫 화면](/static/posts/case-a/01.jpg)\n![둘째](/static/posts/case-a/02.jpg)"
        self.assertEqual(community_hub.post_cover(body), {"alt": "첫 화면", "src": "/static/posts/case-a/01.jpg"})
        self.assertIsNone(community_hub.post_cover("그림 없는 글\n![바깥](https://evil.example/a.png)"))

    def test_empty_state_explains_and_marks_sample_as_example(self):
        page = self.c.get("/task-sets").get_data(as_text=True)
        self.assertIn('data-testid="task-set-empty"', page)
        self.assertIn("채워지면 이렇게 보여요(예시)", page)
        self.assertIn('class="pg-empty-sample" aria-hidden="true"', page)  # 예시는 읽기 도구에 실제 기록처럼 읽히지 않는다
        self.assertNotIn("kyobobook", page)  # 예시에 실제 사이트 이름을 쓰지 않는다

    def test_about_shows_three_step_flow_with_same_text(self):
        page = self.c.get("/about").get_data(as_text=True)
        self.assertIn('data-testid="about-flow"', page)
        self.assertIn("첫 화면에 있는 링크와 버튼, 입력칸, 본문 글자를 기록합니다.", page)
        self.assertIn("pages.css", page)


if __name__ == "__main__":
    unittest.main()
