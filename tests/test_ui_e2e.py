"""UI E2E(Playwright): 사람이 화면을 조작하는 흐름을 자동으로 재현한다. 수동 QA를 대신한다.

구성: 로컬 fixture 사이트 + Flask 앱(별도 스레드, 임시 데이터 폴더, DETOUR_LLM_PROVIDER=fake)
      + 테스트용 Chromium이 첫 화면 -> URL 입력 -> Task 선택 -> 결과 화면을 클릭으로 진행.
화면 스크린샷은 DETOUR_UI_SHOTS 디렉터리(기본: 임시 폴더)에 저장된다.
fake LLM 결과이므로 화면의 판정·점수 '내용'은 의미가 없고, 화면 구성·정합성·정보 노출만 검증한다.
"""

import functools
import http.server
import os
import shutil
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from playwright.sync_api import sync_playwright
from werkzeug.serving import make_server

from src import web_app

FIXTURES = Path(__file__).resolve().parent / "fixtures_e2e"


class UiE2ETest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=str(FIXTURES))
        handler.log_message = lambda *a: None
        cls.site = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
        cls.site_url = f"http://127.0.0.1:{cls.site.server_address[1]}/index.html"
        threading.Thread(target=cls.site.serve_forever, daemon=True).start()

        cls.tmp = Path(tempfile.mkdtemp(prefix="ui_e2e_"))
        cls.shots = Path(os.environ.get("DETOUR_UI_SHOTS") or (cls.tmp / "shots"))
        cls.shots.mkdir(parents=True, exist_ok=True)
        cls._patches = [patch.dict(os.environ, {"DETOUR_LLM_PROVIDER": "fake"}), patch("src.web_app.PROJECT_ROOT", cls.tmp)]
        for p in cls._patches:
            p.start()
        cls.app_server = make_server("127.0.0.1", 0, web_app.app, threaded=True)
        cls.app_url = f"http://127.0.0.1:{cls.app_server.server_port}"
        threading.Thread(target=cls.app_server.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.app_server.shutdown()
        cls.site.shutdown()
        for p in cls._patches:
            p.stop()
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def _analyze(self, page):
        # R1부터 첫 화면은 사이트 진단을 시작한다(tests/test_diagnosis_e2e.py). 과제 1개 흐름(/analyze)은 화면 진입점이
        # 없는 내부 경로로 남았으므로(D-021) 같은 폼 제출을 직접 만들어 결과 화면 세부를 계속 검증한다.
        page.goto(self.app_url + "/")
        page.screenshot(path=str(self.shots / "01_index.png"), full_page=True)
        self.assertIn("AI를 이길 수 있을까요", page.inner_text("h1"))  # D-085
        self.assertIn("MOCK 모드", page.inner_text("[data-testid=mock-banner]"))
        page.evaluate("""(u) => { const f = document.createElement('form'); f.method = 'post'; f.action = '/analyze';
            const i = document.createElement('input'); i.name = 'url'; i.value = u; f.appendChild(i);
            document.body.appendChild(f); f.submit(); }""", self.site_url)
        page.wait_for_selector("#run-task-form", timeout=60000)
        page.screenshot(path=str(self.shots / "02_tasks.png"), full_page=True)

    def test_user_flow_failure_and_success_paths(self):
        with sync_playwright() as p:
            browser = p.chromium.launch()
            page = browser.new_page(viewport={"width": 1280, "height": 900}, reduced_motion="reduce")
            errors = []
            page.on("pageerror", lambda e: errors.append(str(e)))

            # --- 실패 경로: 'Pricing' Task 선택 ---
            self._analyze(page)
            options = page.locator(".task-option")
            self.assertEqual(options.count(), 2)
            self.assertEqual(page.locator(".task-option[data-status=needs_review]").count(), 2)
            self.assertIn("검토 필요", page.inner_text("#run-task-form"))
            self.assertNotIn("label_leakage_risk", page.inner_text("#run-task-form"))  # 코드 대신 사용자 문구
            page.check("input[value='T-002']")
            page.click("#run-task-form button[type=submit]")
            page.wait_for_selector("[data-testid=verdict]", timeout=120000)
            page.screenshot(path=str(self.shots / "03_result_failure.png"), full_page=True)

            self.assertEqual(page.locator("[data-testid=mock-banner]").count(), 1, "결과 화면에도 Mock 표시")
            verdict = page.inner_text("[data-testid=verdict]")
            self.assertIn("도달하지 못함", verdict)
            self.assertIn("실패를 선언함", verdict)
            cause = page.inner_text("[data-testid=failure-cause]")
            self.assertIn("원인 미확정", cause)  # D-064: 사이트 근거 없는 실패는 UX 후보로 단정하지 않는다
            self.assertIn("UX 문제 후보", cause)  # 대안 설명으로만 남는다
            self.assertIn("다른 가능한 설명", cause)
            # 내부 코드는 본문이 아니라 접힌 '실행 기록'에만 있다(원 데이터 대조용).
            self.assertNotIn("unknown_ambiguous", cause)
            self.assertIn("unknown_ambiguous", page.content())
            self.assertGreaterEqual(page.locator("[data-testid=findings] .finding").count(), 1)
            # 휴리스틱 영역은 접혀 있고, 실패 실행에는 종합 점수가 없다.
            self.assertFalse(page.locator("[data-testid=heuristics]").evaluate("e => e.open"))
            self.assertEqual(page.locator(".big-score").count(), 0)
            self.assertNotIn("도달했다", page.inner_text("main"))
            # Step 스크린샷이 실제로 로드된다. 단계 탐색기는 고른 단계만 보이므로(나머지 이미지는 고를 때 불러온다) 하나씩 고르며 확인한다.
            widths = []
            for link in page.locator(".step-index a").all():
                link.click()
                # 행동 직전과(있으면) 직후 화면(C1) 모두 실제로 뜨는지
                for img in page.locator(".journey > .leg.is-current img").all():
                    img.evaluate("e => e.decode ? e.decode().catch(() => {}) : null")
                    page.wait_for_function("e => e.complete", arg=img.element_handle(), timeout=10000)
                    widths.append(img.evaluate("e => e.naturalWidth"))
            self.assertTrue(widths and all(w > 0 for w in widths), widths)
            # 성공 기준(Judge 전용)은 Task 선택 화면에 노출되지 않았다(결과 화면의 판정 근거로만 표시).

            # --- 성공 경로: 'Docs' Task 선택 ---
            self._analyze(page)
            page.check("input[value='T-001']")
            page.click("#run-task-form button[type=submit]")
            page.wait_for_selector("[data-testid=verdict]", timeout=120000)
            self.assertIn("목표 도달", page.inner_text("[data-testid=verdict]"))
            self.assertEqual(page.locator("[data-testid=failure-cause]").count(), 0)
            page.click("[data-testid=heuristics] summary")
            page.screenshot(path=str(self.shots / "04_result_success_heuristics_open.png"), full_page=True)
            self.assertIn("검증되지 않은", page.inner_text("[data-testid=heuristics]"))
            # 키보드 초점 표시가 보인다(WCAG 1.4.11: 초점 표시 대비 3:1, 독립 검토 R-26)
            page.keyboard.press("Tab")
            outline = page.evaluate("getComputedStyle(document.activeElement).outlineColor + ' ' + "
                                    "getComputedStyle(document.activeElement).outlineStyle")
            self.assertEqual(outline, "rgb(135, 87, 0) solid")

            # 지난 실행 다시 보기: 기록 목록 -> 상세(새로 실행하지 않음)
            page.click("a[href='/runs']")
            page.wait_for_selector("[data-testid=run-list]")
            self.assertEqual(page.locator(".run-row").count(), 2)
            self.assertIn("MOCK", page.inner_text("[data-testid=run-list]"))
            page.screenshot(path=str(self.shots / "06_runs.png"), full_page=True)
            page.locator(".run-row").first.click()
            page.wait_for_selector("[data-testid=verdict]")
            self.assertIn("목표 도달", page.inner_text("[data-testid=verdict]"))

            # 좁은 화면(375px): 가로 스크롤이 생기지 않는다.
            page.set_viewport_size({"width": 375, "height": 800})
            for path in ("/", "/runs", page.url.replace(self.app_url, "")):
                page.goto(self.app_url + path)
                overflow = page.evaluate("document.documentElement.scrollWidth - document.documentElement.clientWidth")
                self.assertLessEqual(overflow, 0, f"{path} 가로 넘침 {overflow}px")
            page.screenshot(path=str(self.shots / "07_result_375.png"), full_page=True)
            page.set_viewport_size({"width": 1280, "height": 900})

            # 금지 주소는 화면에서 거절된다(브라우저를 띄우지 않음).
            page.goto(self.app_url + "/")
            page.fill("#url", "http://169.254.169.254/latest/meta-data/")
            page.click("button[type=submit]")
            page.wait_for_load_state("load")
            self.assertIn("공개 인터넷 주소만", page.inner_text("main"))
            page.screenshot(path=str(self.shots / "05_unsafe_url_rejected.png"), full_page=True)

            self.assertEqual(errors, [])
            browser.close()


if __name__ == "__main__":
    unittest.main()
