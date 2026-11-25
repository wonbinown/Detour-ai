"""D-081: 마우스를 올려야 펼쳐지는 숨은 메뉴의 링크를 클릭 후보로 넘기지 않는다.

2026-11-24 운영팀 데모 4개가 모두 1단계에서 멈췄다. 에이전트가 문서 밖 좌표(y=-29798)에 밀어 둔 메가 메뉴 링크를 골라
클릭이 'element is outside of the viewport'로 10초 시간 초과됐다. 스타일(display·visibility·opacity·크기)로는 '보임'이었다.
실제 Chromium으로 고정 HTML을 열어 실행 단계 관찰(path_executor)과 첫 화면 관찰(observer)을 함께 확인한다(외부 네트워크 없음)."""
import unittest

import pytest

from src import observer, path_executor

pytestmark = pytest.mark.browser

PAGE = """<!doctype html><html><head><meta charset="utf-8"><style>
  body { margin: 0; font: 16px sans-serif; }
  .mega { position: absolute; top: -30000px; left: 40px; }
  .mega-left { position: absolute; top: 40px; left: -9999px; }
  .collapsed { height: 0; overflow: hidden; }
  .slides { width: 200px; overflow: hidden; white-space: nowrap; }
  .slides a { display: inline-block; width: 200px; }
  .scroller { height: 40px; overflow: auto; }
  .scroller .pad { height: 200px; }
  .far { margin-top: 2400px; display: block; }
</style></head><body>
  <nav><a href="/visible">보이는 메뉴</a></nav>
  <div class="mega"><a href="/mega">위로 숨긴 메가 메뉴</a></div>
  <div class="mega-left"><a href="/left">왼쪽으로 숨긴 메뉴</a></div>
  <div class="collapsed"><a href="/collapsed">접힌 드롭다운</a></div>
  <div class="slides"><a href="/s1">첫 슬라이드</a><a href="/s2">잘린 슬라이드</a></div>
  <div class="scroller"><div class="pad"></div><a href="/inner">스크롤 상자 안 링크</a></div>
  <a class="far" href="/far">아래로 스크롤하면 보이는 링크</a>
</body></html>"""

HIDDEN = {"위로 숨긴 메가 메뉴", "왼쪽으로 숨긴 메뉴", "접힌 드롭다운", "잘린 슬라이드"}
REACHABLE = {"보이는 메뉴", "첫 슬라이드", "스크롤 상자 안 링크", "아래로 스크롤하면 보이는 링크"}


class HiddenMenuTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from playwright.sync_api import sync_playwright

        cls._pw = sync_playwright().start()
        cls.browser = cls._pw.chromium.launch()

    @classmethod
    def tearDownClass(cls):
        cls.browser.close()
        cls._pw.stop()

    def page(self):
        page = self.browser.new_page(viewport={"width": 1280, "height": 800})
        page.set_content(PAGE)
        self.addCleanup(page.close)
        return page

    def test_executor_offers_only_reachable_elements(self):
        texts = {e["text"] for e in path_executor.observe_step(self.page())["elements"]}
        self.assertEqual(texts & HIDDEN, set())  # 숨은 메뉴는 후보가 아니다
        self.assertEqual(texts & REACHABLE, REACHABLE)  # 스크롤로 닿는 요소는 그대로(실행 중 스크롤해 누를 수 있다)

    def test_offered_elements_are_actually_clickable(self):
        page = self.page()
        for e in path_executor.observe_step(page)["elements"]:
            path_executor.click_by_element_id(page, e["element_id"], timeout_ms=3000)  # 시간 초과 없이 눌린다
            page.set_content(PAGE)
            path_executor.observe_step(page)

    def test_observer_marks_hidden_menus_not_visible(self):
        raw = {r["text"]: r for r in self.page().evaluate(observer._EXTRACTION_JS)}
        for t in HIDDEN:
            self.assertFalse(raw[t]["visible"], t)
        for t in REACHABLE:
            self.assertTrue(raw[t]["visible"], t)
        self.assertFalse(raw["아래로 스크롤하면 보이는 링크"]["in_viewport"])  # 첫 화면 밖은 기존 규칙(outside_viewport)대로


if __name__ == "__main__":
    unittest.main()
