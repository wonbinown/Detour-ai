"""U7 수행 멈추기 E2E — 실제 Flask + Chromium + 로컬 fixture + fake LLM(D-040).

진단을 시작하고 수행 중 화면에서 '수행 멈추기'를 누르면 '멈추는 중' 안내가 보이고,
지금 과제가 끝나면 진단이 멈춘 상태가 되어 '남은 과제 이어서 수행'이 보인다.
1440·390에서 가로 넘침·JS 오류가 없어야 한다. 스크린샷은 DETOUR_UI_SHOTS(기본: 임시 폴더).
"""

import functools
import http.server
import os
import re
import shutil
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from playwright.sync_api import sync_playwright
from werkzeug.serving import make_server

from src import outcome_judge, web_app

FIXTURES = Path(__file__).resolve().parent / "fixtures_e2e"


class SlowHandler(http.server.SimpleHTTPRequestHandler):
    def do_GET(self):
        time.sleep(0.4)
        super().do_GET()

    def log_message(self, *args):
        pass


class RunStopE2ETest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.site = http.server.ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(SlowHandler, directory=str(FIXTURES)))
        cls.site_url = f"http://127.0.0.1:{cls.site.server_address[1]}/index.html"
        threading.Thread(target=cls.site.serve_forever, daemon=True).start()
        cls.tmp = Path(tempfile.mkdtemp(prefix="run_stop_e2e_"))
        cls.shots = Path(os.environ.get("DETOUR_UI_SHOTS") or (cls.tmp / "shots"))
        cls.shots.mkdir(parents=True, exist_ok=True)
        real_judge = outcome_judge.judge_and_classify

        def slow_judge(*a, **k):   # 첫 과제가 끝나기 전에 멈추기를 누를 시간을 확보한다
            time.sleep(3)
            return real_judge(*a, **k)

        cls._patches = [patch.dict(os.environ, {"DETOUR_LLM_PROVIDER": "fake"}), patch("src.web_app.PROJECT_ROOT", cls.tmp),
                        patch("src.outcome_judge.judge_and_classify", slow_judge)]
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

    def test_stop_from_running_screen(self):
        errors = []
        with sync_playwright() as pw:
            browser = pw.chromium.launch()
            page = browser.new_page(viewport={"width": 1440, "height": 900})
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.goto(self.app_url + "/")
            page.fill("#url", self.site_url)
            page.click("#new button[type=submit]")
            page.wait_for_url(re.compile(r"/d/D\d{8}T\d{6}_[0-9a-f]{6}$"), timeout=5000, wait_until="commit")
            page.wait_for_selector("#task-review", timeout=90000)
            # 실행 전 확인 대화상자: 열면 초점이 안으로, Esc로 닫으면 실행 버튼으로 초점이 돌아온다(D-033·D-040)
            page.click("#task-review button[type=submit]")
            page.wait_for_selector("#run-confirm[open]")
            self.assertTrue(page.evaluate("document.getElementById('run-confirm').contains(document.activeElement)"))
            self.assertIn("수행 멈추기", page.inner_text("#run-confirm"))
            page.keyboard.press("Escape")
            page.wait_for_selector("#run-confirm:not([open])", state="attached")
            self.assertEqual(page.evaluate("document.activeElement.getAttribute('type') + ':' + document.activeElement.textContent.trim()"), "submit:과제 2개 실행")  # D-074: 버튼 문구 = 선택 수
            page.click("#task-review button[type=submit]")
            page.click("#run-confirm [data-confirm]")
            # 수행 중: 마지막 기록과 멈추기
            page.wait_for_selector("[data-testid=run-monitor] [data-testid=cancel-run]", timeout=20000)
            self.assertIn("마지막 기록", page.inner_text("[data-testid=run-monitor]"))
            page.screenshot(path=str(self.shots / "u7_running_1440.png"))
            page.set_viewport_size({"width": 390, "height": 844})
            self.assertLessEqual(page.evaluate("document.documentElement.scrollWidth - document.documentElement.clientWidth"), 0)
            page.screenshot(path=str(self.shots / "u7_running_390.png"), full_page=True)
            page.set_viewport_size({"width": 1440, "height": 900})
            page.click("[data-testid=cancel-run]")
            page.wait_for_selector("[data-testid=run-stopping], [data-testid=report]", timeout=20000)
            if page.locator("[data-testid=run-stopping]").count():
                page.screenshot(path=str(self.shots / "u7_stopping_1440.png"))
            # 지금 과제가 끝나면 멈춘 상태: 리포트 + '이어서 수행'
            page.wait_for_selector("[data-testid=report]", timeout=120000)
            body = page.inner_text("main")
            self.assertIn("멈춰 달라는 요청으로 멈췄습니다", body)
            self.assertIn("남은 과제 이어서 수행", body)
            self.assertIn("중단됨", page.inner_text("[data-testid=diagnosis-status]"))
            page.screenshot(path=str(self.shots / "u7_stopped_1440.png"))
            self.assertLessEqual(page.evaluate("document.documentElement.scrollWidth - document.documentElement.clientWidth"), 0)
            browser.close()
        self.assertEqual(errors, [])


if __name__ == "__main__":
    unittest.main()
