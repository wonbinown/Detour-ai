"""D-071: 첫 화면 관찰이 연달아 옮겨 가는 페이지를 끝까지 기다리고, 자동화 차단 화면은 '사이트 접근 차단'으로 멈춘다.
실제 Chromium + 로컬 fixture(외부 접속·LLM 없음). 로컬 주소만 허용하는 시험용 안전 정책을 쓴다(네트워크 가드 포함)."""
import http.server
import shutil
import tempfile
import threading
import unittest
from pathlib import Path

import pytest

from src import browser_safety, diagnosis, observer, web_app
from tests.test_path_executor import _FixtureHandler, _free_port


class ObserveStableBrowserTest(unittest.TestCase):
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
        self.tmp = Path(tempfile.mkdtemp(prefix="obs_stable_"))

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_page_that_redirects_twice_is_observed_after_it_settles(self):
        # 2026-11-23 gov.kr: 열린 뒤 plus.gov.kr로 연달아 옮겨 가 1초 뒤에 읽으면 요소 0개였다
        r = observer.run_observer(f"{self.base}/hop1.html", headless=True, project_root=self.tmp, policy=browser_safety.NetworkPolicy.for_local_testing())
        self.assertGreaterEqual(r["element_count"], 3)
        import json
        ev = json.loads((Path(r["run_dir"]) / "evidence.json").read_text(encoding="utf-8"))
        self.assertTrue(ev["page"]["url"].endswith("hop_final.html"))
        self.assertTrue(ev["page"]["render_wait"]["stable"])

    def test_block_page_stops_observation_as_site_blocked(self):
        with self.assertRaises(observer.ObserverError) as cm:
            observer.run_observer(f"{self.base}/gov_block.html", headless=True, project_root=self.tmp, policy=browser_safety.NetworkPolicy.for_local_testing())
        rec = diagnosis.failure_record(cm.exception)
        self.assertEqual(rec["error_kind"], "site_blocked")  # '화면 분석 실패'가 아니라 사이트 접근 차단(결과 없음 → 환불)
        self.assertIn("자동화된 브라우저", diagnosis.friendly_error(cm.exception))


@pytest.mark.unit
class BlockTextTest(unittest.TestCase):
    def test_gov_block_wording_is_detected_only_on_sparse_pages(self):
        text = "서비스 접속이 차단되었습니다.\n현재 접속하신 단말에서는 접속이 불가능합니다."
        self.assertTrue(browser_safety.detect_automation_block("정부24", text, 0))
        self.assertIsNone(browser_safety.detect_automation_block("정부24", text, 60))  # 요소가 많은 보통 화면의 공지 문구는 무시

    def test_home_examples_do_not_include_a_site_that_blocks_automation(self):
        self.assertNotIn("https://www.gov.kr/", [u for _, u in web_app.HOME_EXAMPLES])
