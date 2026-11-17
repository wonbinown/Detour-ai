"""AI 진단 신뢰성(D-064) 브라우저 회귀: 실제 Chromium + 로컬 fixture + 주입한 가짜 LLM. 외부 접속·유료 호출 없음.

- 첫 관찰이 다 그려지기 전 화면이 되지 않는다(실사용 네이버 2026-11-17: 첫 단계 화면이 검색창만 보였다).
- 사이트의 자동화 차단 화면에서는 보안 절차를 누르지 않고 멈춘다(실사용 네이버: '제한 해제'를 눌렀다).
- 관찰 뒤 다시 그려진 요소는 같은 이름으로 한 번 다시 찾고, 못 찾으면 '요소 사라짐'으로 남긴다(실사용 네이버 뉴스 클릭 시간 초과).
"""
import http.server
import shutil
import tempfile
import threading
import unittest
from pathlib import Path

from playwright.sync_api import sync_playwright

from src import path_executor
from tests.test_path_executor import _FixtureHandler, _free_port, fake_llm_always_click


class DiagTrustBrowserTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.port = _free_port()
        cls.httpd = http.server.HTTPServer(("127.0.0.1", cls.port), _FixtureHandler)
        threading.Thread(target=cls.httpd.serve_forever, daemon=True).start()
        cls.base = f"http://127.0.0.1:{cls.port}"

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        cls.httpd.server_close()

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="diag_trust_"))

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _task(self, page, task="자료 목록에서 원하는 문서를 찾는다"):
        return {"task_method": "constrained", "task_id": "T-001", "task": task, "start_url": f"{self.base}/{page}",
                "source_observation_run_id": "RUN-T"}

    def test_first_observation_waits_until_late_content_is_rendered(self):
        prompts = []

        def spy(system_prompt, user_prompt, schema):
            prompts.append(user_prompt)
            return {"action": "finish_failure", "element_id": None, "reason": "테스트"}

        r = path_executor.execute_path(self.tmp, "PR-LATE", self._task("late_render.html"), llm_call=spy, headless=True)
        self.assertIn("Late Link 30", prompts[0])  # 1.5초 뒤에 그려진 요소까지 보고 첫 결정을 했다
        self.assertTrue(r["conditions"]["start_render"]["stable"])
        self.assertGreaterEqual(r["conditions"]["observed_element_counts"][0], 30)

    def test_automation_block_page_stops_without_clicking_the_security_control(self):
        calls = []

        def llm(system_prompt, user_prompt, schema):
            calls.append(1)
            return fake_llm_always_click("E-0001")(system_prompt, user_prompt, schema)

        r = path_executor.execute_path(self.tmp, "PR-BLOCK", self._task("block_page.html"), llm_call=llm, headless=True)
        self.assertEqual(r["status"], "blocked_by_site")
        self.assertEqual(r["steps"], [])  # '제한 해제'를 누르지 않았다
        self.assertEqual(calls, [])       # 차단 화면에서는 AI도 부르지 않는다
        self.assertIn("검색 서비스 이용이 제한", r["site_block"]["matched"])
        self.assertIn("보안 절차", r["stop_reason"])

    def test_rerendered_element_is_found_again_by_name_or_reported_as_gone(self):
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            try:
                page = browser.new_page()
                page.goto(f"{self.base}/rerender.html")
                obs = path_executor.observe_step(page)
                chosen = next(e for e in obs["elements"] if e["text"] == "Article A")
                # 관찰 뒤 목록이 다시 그려진다(같은 글자의 새 노드: 표시 속성이 없다)
                page.evaluate("""() => { const ul = document.getElementById('news');
                  ul.innerHTML = '<li><a href="download_target.html">Article A</a></li><li><a href="cycle_a.html">Article B</a></li>'; }""")
                rec = path_executor.click_with_recovery(page, chosen["element_id"], chosen)
                self.assertEqual(rec["kind"], "reresolved_by_name")
                page.wait_for_url("**/download_target.html")

                page.goto(f"{self.base}/rerender.html")
                obs = path_executor.observe_step(page)
                chosen = next(e for e in obs["elements"] if e["text"] == "Article A")
                page.evaluate("""() => { document.getElementById('news').innerHTML = '<li><a href="cycle_a.html">Article C</a></li>'; }""")
                with self.assertRaises(path_executor.ElementGoneError) as ctx:
                    path_executor.click_with_recovery(page, chosen["element_id"], chosen)
                self.assertEqual(path_executor.click_error_kind(ctx.exception), "element_not_found")
            finally:
                browser.close()


if __name__ == "__main__":
    unittest.main()
