"""D-080 실행기 수정: 목록 조회용 POST 통과, 긴 링크 카드 글 오탐, 덮인 메뉴 클릭, 감시 타이머.
실제 Chromium + 로컬 fixture(외부 접속·LLM 없음)."""
import http.server
import json
import shutil
import tempfile
import threading
import time
import unittest
from pathlib import Path

import pytest

from src import browser_safety, observer, path_executor
from src.browser_safety import NetworkPolicy, check_action, read_post_decision, site_of
from tests.test_path_executor import _FixtureHandler, _free_port


def _llm_click_text(text: str, then: str = "finish_success"):
    state = {"n": 0}

    def fn(system_prompt, user_prompt, schema):
        state["n"] += 1
        if state["n"] == 1:
            block = user_prompt.split("clickable_elements(JSON):")[1].split("<<<PAGE_DATA", 1)[1].split("PAGE_DATA>>>")[0]
            eid = next(e["element_id"] for e in json.loads(block) if e.get("text") == text)
            return {"action": "click", "element_id": eid, "reason": "시험"}
        return {"action": then, "element_id": None, "reason": "시험 끝"}

    return fn


@pytest.mark.unit
class ReadPostRuleTest(unittest.TestCase):
    PAGE = "https://www.29cm.co.kr/best"

    def test_same_site_list_fetch_is_allowed(self):
        self.assertIsNone(read_post_decision("POST", "fetch", False, "https://api.29cm.co.kr/v4/products/list", self.PAGE, '{"page":1}'))
        self.assertIsNone(read_post_decision("POST", "xhr", False, "https://www.kmooc.kr/search/course", "https://www.kmooc.kr/", "a=1"))

    def test_write_like_or_other_site_or_navigation_is_blocked(self):
        cases = [
            ("POST", "fetch", False, "https://api.29cm.co.kr/cart/add", self.PAGE, None, "write_like_url"),
            ("POST", "fetch", False, "https://www.29cm.co.kr/api/order", self.PAGE, None, "write_like_url"),
            ("POST", "fetch", False, "https://www.29cm.co.kr/api/login", self.PAGE, None, "write_like_url"),
            ("POST", "fetch", False, "https://tracker.example.com/collect", self.PAGE, None, "other_site"),
            ("POST", "document", True, "https://www.29cm.co.kr/search", self.PAGE, None, "not_data_request"),
            ("POST", "fetch", False, "https://www.29cm.co.kr/graphql", self.PAGE, '{"query":"mutation { like(id:1) }"}', "graphql_mutation"),
            ("PUT", "fetch", False, "https://www.29cm.co.kr/api/products", self.PAGE, None, "not_post"),
            ("POST", "fetch", False, "https://www.29cm.co.kr/api/products", None, None, "other_site"),
        ]
        for method, rtype, nav, url, page, body, why in cases:
            with self.subTest(url=url, why=why):
                self.assertEqual(read_post_decision(method, rtype, nav, url, page, body), why)

    def test_graphql_query_is_allowed(self):
        self.assertIsNone(read_post_decision("POST", "fetch", False, "https://www.29cm.co.kr/graphql", self.PAGE, '{"query":"query { products { id } }"}'))

    def test_site_of(self):
        self.assertEqual(site_of("api.29cm.co.kr"), "29cm.co.kr")
        self.assertEqual(site_of("docs.github.com"), "github.com")
        self.assertEqual(site_of("www.kmooc.kr"), "kmooc.kr")
        self.assertEqual(site_of("127.0.0.1"), "127.0.0.1")
        self.assertNotEqual(site_of("evil.co.kr"), site_of("29cm.co.kr"))


@pytest.mark.unit
class LongLabelTest(unittest.TestCase):
    def el(self, text, href):
        return {"tag": "a", "text": text, "aria_label": None, "href": href}

    def test_doc_card_with_login_word_in_description_is_allowed(self):
        # 실사용 2026-11-23 Supabase: 이 카드가 'logins' 때문에 막혔다
        text = ("Auth Add and manage email and password, passwordless, OAuth, and mobile logins to your project "
                "through a suite of identity providers and APIs.")
        self.assertTrue(check_action("click", self.el(text, "https://supabase.com/docs/guides/auth")).allowed)

    def test_real_account_actions_stay_blocked(self):
        long_desc = " Use your account to sync bookmarks, history and settings across all of your devices easily."
        for text, href in [("Sign in" + long_desc, "https://example.com/start"),
                           ("로그인", "https://example.com/start"),
                           ("Welcome back" + long_desc, "https://example.com/login"),
                           ("Log in", None)]:
            with self.subTest(text=text[:20]):
                self.assertFalse(check_action("click", self.el(text, href)).allowed)

    def test_short_label_is_checked_in_full(self):
        self.assertFalse(check_action("click", self.el("Docs and mobile logins", "https://example.com/docs")).allowed)


@pytest.mark.unit
class WatchdogUnitTest(unittest.TestCase):
    def test_step_limit_fires_once_and_records(self):
        killed = []
        w = path_executor.RunWatchdog(run_limit_s=60, step_limit_s=0.3, kill=lambda: killed.append(1), poll_s=0.05).start()
        w.step(2)
        time.sleep(0.8)
        w.stop()
        self.assertEqual(killed, [1])
        self.assertEqual((w.fired["kind"], w.fired["step_no"]), ("step", 2))

    def test_no_fire_when_steps_advance(self):
        killed = []
        w = path_executor.RunWatchdog(run_limit_s=60, step_limit_s=0.5, kill=lambda: killed.append(1), poll_s=0.05).start()
        for n in range(1, 6):
            w.step(n)
            time.sleep(0.15)
        w.stop()
        self.assertEqual(killed, [])
        self.assertIsNone(w.fired)


class ExecutorFixBrowserTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.port = _free_port()
        cls.httpd = http.server.ThreadingHTTPServer(("127.0.0.1", cls.port), _FixtureHandler)
        threading.Thread(target=cls.httpd.serve_forever, daemon=True).start()
        cls.base = f"http://127.0.0.1:{cls.port}"

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        cls.httpd.server_close()

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="exec_fix_"))

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def task(self, page):
        return {"task_method": "constrained", "task_id": "T-001", "task": "시험 과제",
                "start_url": f"{self.base}/{page}", "source_observation_run_id": "R"}

    def test_covered_menu_item_is_clicked_directly_and_recorded(self):
        r = path_executor.execute_path(self.tmp, "PR-COVER", self.task("covered_menu.html"), llm_call=_llm_click_text("Group account"),
                                       headless=True, policy=NetworkPolicy.for_local_testing())
        self.assertEqual(r["status"], "success")
        step = r["steps"][0]
        rec = step["outcome"]["click_recovery"]  # D-110: 가로챈 요소도 함께 기록한다. 링크는 직접 실행
        self.assertEqual(rec["kind"], "direct_click_when_covered")
        self.assertIn("interceptor", rec)
        self.assertIn("download_target.html", r["steps"][1]["url"])

    def test_hung_page_is_cut_by_watchdog_with_record(self):
        t0 = time.monotonic()
        r = path_executor.execute_path(self.tmp, "PR-HANG", self.task("hang_page.html"), llm_call=_llm_click_text("Open details", "finish_failure"),
                                       headless=True, policy=NetworkPolicy.for_local_testing(), step_hard_seconds=8)
        took = time.monotonic() - t0
        self.assertLess(took, 60, "감시 타이머가 멈춘 실행을 끊어야 한다")
        self.assertEqual(r["status"], "time_budget_exceeded")
        self.assertEqual(r["hard_timeout"]["kind"], "step")
        self.assertIn("감시 타이머", r["stop_reason"])
        self.assertTrue((self.tmp / "data" / "path_runs" / "PR-HANG" / "path_result.json").exists())
        self.assertTrue((self.tmp / "data" / "path_runs" / "PR-HANG" / "step_001.png").exists())

    def test_normal_run_has_no_hard_timeout(self):
        r = path_executor.execute_path(self.tmp, "PR-OK", self.task("start.html"), llm_call=_llm_click_text("Go to Downloads"),
                                       headless=True, policy=NetworkPolicy.for_local_testing())
        self.assertEqual(r["status"], "success")
        self.assertIsNone(r["hard_timeout"])
