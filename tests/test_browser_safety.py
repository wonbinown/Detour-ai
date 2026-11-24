"""Browser Safety(P0) 테스트.

- Unit: URL 정책(SSRF), Action Gateway, URL 비밀값 가리기.
- Browser: 실제 Chromium + 로컬 서버로 공격 시나리오를 재현한다(외부 네트워크 없음).
  여기서는 conftest의 로컬 허용 패치를 받지 않으므로, 각 테스트가 정책을 명시적으로 만든다:
  127.0.0.1만 허용하고 'localhost'(같은 서버의 다른 이름)는 내부 대상으로 취급한다.
"""

import http.server
import json
import tempfile
import threading
import unittest
from pathlib import Path

from src import browser_safety, observer, path_executor
from src.browser_safety import NetworkPolicy, check_action, redact_url

PUBLIC = lambda host: ["93.184.215.14"]  # noqa: E731 - 고정 공인 IP를 돌려주는 가짜 resolver


class UrlPolicyTest(unittest.TestCase):
    def setUp(self):
        self.policy = NetworkPolicy(resolver=PUBLIC)

    def assertBlocked(self, url, reason_part):
        d = self.policy.check_url(url)
        self.assertFalse(d.allowed, url)
        self.assertIn(reason_part, d.reason, url)

    def test_allows_public_https(self):
        d = self.policy.check_url("https://www.example.com/path?q=1")
        self.assertTrue(d.allowed)
        self.assertEqual(d.addresses, ("93.184.215.14",))

    def test_blocks_loopback_private_linklocal_metadata_literals(self):
        self.assertBlocked("http://127.0.0.1/", "loopback")
        self.assertBlocked("http://10.0.0.5/", "private")
        self.assertBlocked("http://192.168.0.1/", "private")
        self.assertBlocked("http://172.16.3.4/", "private")
        self.assertBlocked("http://169.254.169.254/latest/meta-data/", "cloud_metadata")
        self.assertBlocked("http://169.254.10.10/", "link_local")
        self.assertBlocked("http://0.0.0.0/", "unspecified")
        self.assertBlocked("http://224.0.0.1/", "multicast")

    def test_blocks_ipv6_and_ipv4_mapped(self):
        self.assertBlocked("http://[::1]/", "loopback")
        self.assertBlocked("http://[fe80::1]/", "link_local")
        self.assertBlocked("http://[fc00::1]/", "private")
        self.assertBlocked("http://[::ffff:127.0.0.1]/", "ipv4_mapped")
        self.assertBlocked("http://[fd00:ec2::254]/", "cloud_metadata")

    def test_blocks_internal_names_before_dns(self):
        self.assertBlocked("http://localhost/", "internal_hostname")
        self.assertBlocked("http://metadata.google.internal/", "internal_hostname")
        self.assertBlocked("http://printer.local/", "internal_hostname")

    def test_blocks_hostname_resolving_to_private(self):
        policy = NetworkPolicy(resolver=lambda host: ["10.1.2.3"])
        d = policy.check_url("https://rebind.example.com/")
        self.assertFalse(d.allowed)
        self.assertEqual(d.reason, "private_address")

    def test_blocks_if_any_resolved_address_is_internal(self):
        policy = NetworkPolicy(resolver=lambda host: ["93.184.215.14", "127.0.0.1"])
        self.assertFalse(policy.check_url("https://mixed.example.com/").allowed)

    def test_dns_failure_blocks(self):
        def fail(host):
            raise OSError("nxdomain")

        d = NetworkPolicy(resolver=fail).check_url("https://nope.example.com/")
        self.assertFalse(d.allowed)
        self.assertIn("dns_resolution_failed", d.reason)

    def test_scheme_port_and_credentials(self):
        self.assertBlocked("ftp://example.com/", "scheme_not_allowed")
        self.assertBlocked("file:///etc/passwd", "scheme_not_allowed")
        self.assertBlocked("https://example.com:8443/", "port_not_allowed")
        self.assertBlocked("https://user:pw@example.com/", "credentials_in_url")

    def test_dns_cache_is_per_policy_instance(self):
        calls = []

        def counting(host):
            calls.append(host)
            return ["93.184.215.14"]

        p = NetworkPolicy(resolver=counting)
        p.check_url("https://a.example.com/1")
        p.check_url("https://a.example.com/2")
        self.assertEqual(calls, ["a.example.com"])
        NetworkPolicy(resolver=counting).check_url("https://a.example.com/3")
        self.assertEqual(len(calls), 2)

    def test_default_policy_is_strict(self):
        self.assertFalse(browser_safety.default_policy().check_url("http://127.0.0.1:5000/").allowed)


class ActionGatewayTest(unittest.TestCase):
    def el(self, **kw):
        base = {"element_id": "E-0001", "tag": "a", "text": "", "aria_label": None, "href": None}
        base.update(kw)
        return base

    def test_blocks_account_payment_delete_submit_labels(self):
        for text in ("로그인", "회원가입", "결제하기", "바로 구매", "삭제", "Sign in", "Log out", "Checkout", "Add to cart", "제출", "신청하기"):
            with self.subTest(text=text):
                self.assertFalse(check_action("click", self.el(text=text)).allowed)

    def test_blocks_risky_href_even_with_neutral_label(self):
        d = check_action("click", self.el(text="Account", href="https://example.com/user/logout?next=/"))
        self.assertFalse(d.allowed)
        self.assertEqual(d.reason, "risky_href")

    def test_blocks_external_schemes(self):
        self.assertFalse(check_action("click", self.el(text="메일", href="mailto:a@b.c")).allowed)
        self.assertFalse(check_action("click", self.el(text="전화", href="tel:01000000000")).allowed)

    def test_blocks_post_form_submit_but_allows_get_search(self):
        self.assertFalse(check_action("click", self.el(tag="button", text="확인", is_submit=True, form_method="post")).allowed)
        self.assertTrue(check_action("click", self.el(tag="button", text="검색", is_submit=True, form_method="get")).allowed)

    def test_allows_ordinary_navigation(self):
        self.assertTrue(check_action("click", self.el(text="Documentation", href="https://docs.example.com/")).allowed)
        self.assertTrue(check_action("click", self.el(tag="button", text="메뉴 열기")).allowed)

    def test_hover_on_risky_label_is_allowed(self):
        self.assertTrue(check_action("hover", self.el(text="로그인")).allowed)

    def test_finish_actions_not_gated(self):
        self.assertTrue(check_action("finish_success", None).allowed)


class RedactTest(unittest.TestCase):
    def test_redacts_secret_like_query_and_userinfo(self):
        out = redact_url("https://u:p@example.com/cb?code=abc&state=x&access_token=t&page=2")
        self.assertNotIn("abc", out)
        self.assertNotIn("u:p", out)
        self.assertIn("access_token=%5BREDACTED%5D", out)
        self.assertIn("page=2", out)
        self.assertIn("state=x", out)


# ---------------------------------------------------------------------------
# Browser: 실제 Chromium + 로컬 서버
# ---------------------------------------------------------------------------


class _Handler(http.server.BaseHTTPRequestHandler):
    hits: list = []
    port = 0

    def log_message(self, *args):
        pass

    def _html(self, body: str, status: int = 200):
        self.send_response(status)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.end_headers()
        self.wfile.write(body.encode("utf-8"))

    def do_GET(self):  # noqa: N802
        type(self).hits.append(("GET", self.path, self.headers.get("Host")))
        p = type(self).port
        if self.path == "/redirect-internal":
            self.send_response(302)
            self.send_header("Location", f"http://localhost:{p}/secret")
            self.end_headers()
        elif self.path == "/hop1":
            self.send_response(302)
            self.send_header("Location", "/hop2")
            self.end_headers()
        elif self.path == "/hop2":
            self.send_response(301)
            self.send_header("Location", f"http://localhost:{p}/secret")
            self.end_headers()
        elif self.path == "/hop-ok":
            self.send_response(302)
            self.send_header("Location", "/page")
            self.end_headers()
        elif self.path == "/img-ssrf":
            self._html(f'<h1>img</h1><a href="/page">next</a><img src="http://localhost:{p}/secret.png">')
        elif self.path == "/js-post":
            self._html("<h1>js</h1><a href='/page'>next</a><script>fetch('/api/write',{method:'POST',body:'x'})</script>")
        elif self.path == "/js-read-post":
            # 목록을 POST로 불러오는 사이트(D-080): 같은 사이트의 조회는 통과, 쓰기 주소는 계속 막힌다
            self._html("<h1>list</h1><a href='/page'>next</a><ul id='l'></ul><script>"
                       "fetch('/api/goods/list',{method:'POST',body:'{\"page\":1}'});"
                       "fetch('/api/cart/add',{method:'POST',body:'x'});</script>")
        elif self.path == "/login-page":
            self._html('<h1>Home</h1><a href="/login">로그인</a> <a href="/docs">Docs</a>')
        else:
            self._html("<h1>Page</h1><p>ok</p><a href='/docs'>Docs</a>")

    def do_POST(self):  # noqa: N802
        type(self).hits.append(("POST", self.path, self.headers.get("Host")))
        self._html("posted")


class BrowserSafetyTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        cls.port = cls.httpd.server_address[1]
        _Handler.port = cls.port
        cls.base = f"http://127.0.0.1:{cls.port}"
        threading.Thread(target=cls.httpd.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()

    def setUp(self):
        _Handler.hits = []
        self.tmp = Path(tempfile.mkdtemp())
        # 127.0.0.1만 허용. 같은 서버라도 'localhost' 이름은 내부 대상으로 차단돼야 한다.
        self.policy = NetworkPolicy(allowed_ports=frozenset(), allow_hosts=frozenset({"127.0.0.1"}))

    def internal_hits(self):
        return [h for h in _Handler.hits if (h[2] or "").startswith("localhost")]

    def test_observer_blocks_single_redirect_to_internal(self):
        with self.assertRaises(observer.ObserverError):
            observer.run_observer(f"{self.base}/redirect-internal", headless=True, project_root=self.tmp, policy=self.policy)
        self.assertEqual(self.internal_hits(), [], "브라우저가 내부 주소로 리다이렉트를 따라가면 안 된다")

    def test_observer_blocks_multi_hop_redirect_chain(self):
        with self.assertRaises(observer.ObserverError):
            observer.run_observer(f"{self.base}/hop1", headless=True, project_root=self.tmp, policy=self.policy)
        self.assertEqual(self.internal_hits(), [])

    def test_allowed_redirect_still_works(self):
        out = observer.run_observer(f"{self.base}/hop-ok", headless=True, project_root=self.tmp, policy=self.policy)
        evidence = json.loads((self.tmp / "data" / "runs" / out["run_id"] / "evidence.json").read_text(encoding="utf-8"))
        self.assertTrue(evidence["page"]["url"].endswith("/page"))

    def test_subresource_to_internal_is_blocked_and_logged(self):
        out = observer.run_observer(f"{self.base}/img-ssrf", headless=True, project_root=self.tmp, policy=self.policy)
        evidence = json.loads((self.tmp / "data" / "runs" / out["run_id"] / "evidence.json").read_text(encoding="utf-8"))
        self.assertEqual(self.internal_hits(), [])
        self.assertGreaterEqual(evidence["network_guard"]["blocked_requests"], 1)
        self.assertIn("internal_hostname", evidence["network_guard"]["blocked_by_reason"])

    def test_page_script_post_never_reaches_server(self):
        observer.run_observer(f"{self.base}/js-post", headless=True, project_root=self.tmp, policy=self.policy)
        self.assertNotIn("POST", [h[0] for h in _Handler.hits])

    def test_same_site_list_post_passes_but_write_post_does_not(self):
        out = observer.run_observer(f"{self.base}/js-read-post", headless=True, project_root=self.tmp, policy=self.policy)
        posts = [h[1] for h in _Handler.hits if h[0] == "POST"]
        self.assertIn("/api/goods/list", posts)
        self.assertNotIn("/api/cart/add", posts)
        evidence = json.loads((self.tmp / "data" / "runs" / out["run_id"] / "evidence.json").read_text(encoding="utf-8"))
        self.assertEqual(evidence["network_guard"]["read_posts_allowed"], 1)
        self.assertIn("write_method_blocked:POST", evidence["network_guard"]["blocked_by_reason"])

    def test_read_post_can_be_turned_off(self):
        policy = NetworkPolicy(allowed_ports=frozenset(), allow_hosts=frozenset({"127.0.0.1"}), allow_read_post=False)
        observer.run_observer(f"{self.base}/js-read-post", headless=True, project_root=self.tmp, policy=policy)
        self.assertNotIn("POST", [h[0] for h in _Handler.hits])

    def test_observer_rejects_unsafe_start_url_with_default_policy(self):
        with self.assertRaises(observer.ObserverError):
            observer.run_observer(f"{self.base}/page", headless=True, project_root=self.tmp)
        self.assertEqual(_Handler.hits, [], "기본 정책이면 브라우저 요청 자체가 없어야 한다")

    def test_executor_gateway_blocks_login_click_and_feeds_back(self):
        calls = []

        def fake_llm(system_prompt, user_prompt, schema):
            calls.append(user_prompt)
            if len(calls) == 1:
                eid = next(line.split('"')[3] for line in user_prompt.splitlines() if '"element_id"' in line)
                return {"action": "click", "element_id": eid, "reason": "로그인 링크를 누른다"}
            return {"action": "finish_failure", "element_id": None, "reason": "정책상 차단됨"}

        task = {"task_method": "constrained", "task_id": "T-001", "task": "계정에 로그인한다",
                "start_url": f"{self.base}/login-page", "source_observation_run_id": "R"}
        result = path_executor.execute_path(self.tmp, "SAFE1", task, llm_call=fake_llm, policy=self.policy)

        self.assertNotIn("/login", [h[1] for h in _Handler.hits], "차단된 클릭은 서버에 도달하면 안 된다")
        self.assertEqual(result["steps"][0]["outcome"]["action_effect"], "blocked_by_policy")
        self.assertEqual(result["safety"]["action_gateway_blocks"][0]["reason"], "risky_label")
        self.assertIn("blocked_by_policy", calls[1], "다음 Step 프롬프트에 차단 사실이 전달돼야 한다")
        self.assertEqual(result["status"], "finished_failure")

    def test_executor_rejects_unsafe_start_url_with_default_policy(self):
        task = {"task_method": "constrained", "task_id": "T-001", "task": "x",
                "start_url": "http://169.254.169.254/latest/meta-data/", "source_observation_run_id": "R"}
        with self.assertRaises(path_executor.PathExecutorError):
            path_executor.execute_path(self.tmp, "SAFE2", task, llm_call=lambda *a: {})

    def test_executor_time_budget(self):
        task = {"task_method": "constrained", "task_id": "T-001", "task": "x",
                "start_url": f"{self.base}/page", "source_observation_run_id": "R"}
        result = path_executor.execute_path(
            self.tmp, "SAFE3", task, llm_call=lambda *a: {"action": "finish_success", "element_id": None, "reason": "r"},
            policy=self.policy, max_run_seconds=0,
        )
        self.assertEqual(result["status"], "time_budget_exceeded")
        self.assertFalse(result["success"])


class WebAppUnsafeUrlTest(unittest.TestCase):
    def setUp(self):
        from src import web_app

        self.web_app = web_app
        self.client = web_app.app.test_client()

    def test_api_analyze_rejects_internal_targets_without_launching_browser(self):
        from unittest.mock import patch

        for url in ("http://127.0.0.1:5000/", "http://169.254.169.254/latest/meta-data/", "http://localhost/", "http://[::1]/"):
            with self.subTest(url=url), patch("src.observer.run_observer") as run_obs:
                resp = self.client.post("/api/analyze", json={"url": url})
                self.assertEqual(resp.status_code, 400)
                self.assertEqual(resp.get_json()["error_type"], "unsafe_url")
                run_obs.assert_not_called()

    def test_html_analyze_rejects_internal_target(self):
        from unittest.mock import patch

        with patch("src.observer.run_observer") as run_obs:
            resp = self.client.post("/analyze", data={"url": "http://10.0.0.1/"})
        self.assertIn("공개 인터넷 주소만", resp.get_data(as_text=True))
        run_obs.assert_not_called()


if __name__ == "__main__":
    unittest.main()
