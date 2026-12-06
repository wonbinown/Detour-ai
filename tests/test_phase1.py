"""Phase 1 사용성 개선 — 기록 검색·필터, 결과 요약(실행 ≠ 판정 ≠ 도달), 상태 문구, 외부 전송 고지, 단계 탐색기.
docs/product/PHASE1.md의 완료 기준을 자동으로 확인한다. 브라우저 검사는 실제 Chromium으로 한다."""

import os
import shutil
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.parse import parse_qs, urlparse

from src import result_view, web_app
from tests.test_motion import completed_diagnosis


def row(i, site="a.example", goal="요금을 비교한다", result="reached", date="2026-10-0{}"):
    return {"path_run_id": f"R{i:03d}", "site": site, "goal": goal, "result": result,
            "started_at": date.format(i % 9 + 1) + " 10:00"}


class FilterRunsTest(unittest.TestCase):
    def setUp(self):
        self.rows = ([row(i) for i in range(25)] + [row(100, site="b.example", goal="환불 규정을 확인한다", result="error")]
                     + [row(101, site="b.example", result="undetermined", date="2026-11-0{}")])

    def test_no_condition_pages_everything(self):
        v = result_view.filter_runs(self.rows, {})
        self.assertEqual((v["total"], v["matched"], v["pages"], len(v["rows"]), v["active"]), (27, 27, 2, 20, False))
        self.assertEqual(len(result_view.filter_runs(self.rows, {"page": "2"})["rows"]), 7)

    def test_search_site_result_and_dates(self):
        self.assertEqual(result_view.filter_runs(self.rows, {"q": "환불"})["matched"], 1)
        self.assertEqual(result_view.filter_runs(self.rows, {"q": "B.EXAMPLE"})["matched"], 2)  # 대소문자 무시, 사이트도 검색
        self.assertEqual(result_view.filter_runs(self.rows, {"site": "b.example"})["matched"], 2)
        self.assertEqual(result_view.filter_runs(self.rows, {"result": "error"})["rows"][0]["path_run_id"], "R100")
        self.assertEqual(result_view.filter_runs(self.rows, {"from": "2026-11-01"})["matched"], 1)
        self.assertEqual(result_view.filter_runs(self.rows, {"to": "2026-10-01"})["matched"],
                         sum(1 for r in self.rows if r["started_at"][:10] <= "2026-10-01"))

    def test_invalid_values_are_ignored_not_errors(self):
        v = result_view.filter_runs(self.rows, {"result": "<script>", "from": "yesterday", "site": "nope", "page": "x"})
        self.assertEqual((v["matched"], v["params"], v["page"]), (27, {}, 1))
        self.assertEqual(result_view.filter_runs(self.rows, {"page": "99"})["page"], 2)  # 마지막 쪽으로

    def test_sort_old_reverses_and_is_kept_in_params(self):
        v = result_view.filter_runs(self.rows, {"sort": "old", "site": "a.example"})
        self.assertEqual(v["rows"][0]["path_run_id"], "R024")
        self.assertEqual(v["params"], {"site": "a.example", "sort": "old"})


class SummaryTest(unittest.TestCase):
    def view(self, code="SUCCESS", status="success", cause=None, no_effect=(), nav=True):
        v = {"verdict": {"code": code, "navigation_required": nav},
             "executor": {"status": status, "status_text": result_view.EXECUTOR_STATUS_TEXT.get(status, status)},
             "cause": cause,
             "behavior": {"steps_of": {"no_effect": list(no_effect), "backtracking": [], "repeated": [], "blocked": []}}}
        return {r["key"]: r for r in result_view.build_summary(v)["rows"]}

    def test_agent_self_report_is_not_goal_reached(self):
        rows = self.view(code="INDETERMINATE", status="success")
        self.assertIn("끝까지 수행함", rows["run"]["value"])
        self.assertIn("판정 불가", rows["judged"]["value"])
        self.assertEqual(rows["reached"]["value"], "알 수 없음")
        self.assertEqual(rows["next"]["href"], "#review")

    def test_cause_kinds_separate_site_from_agent_and_observation(self):
        agent = self.view(code="FAILURE", cause={"code": "reasoning_error", "title": "에이전트의 판단 오류", "confidence": "중간"})
        self.assertIn("에이전트·자동화 한계", agent["cause"]["value"])
        self.assertIn("사이트 문제가 아닐 수 있습니다", agent["next"]["value"])
        site = self.view(code="FAILURE", cause={"code": "potential_ux_friction", "title": "UX 문제 후보", "confidence": "낮음"},
                         no_effect=[3])
        self.assertIn("사이트의 사용성 문제 후보", site["cause"]["value"])
        self.assertEqual(site["observed"]["href"], "#step-3")
        self.assertEqual(site["next"]["href"], "#step-3")

    def test_error_and_blocked(self):
        self.assertIn("도중에 멈춤", self.view(code="NONE", status="error")["run"]["value"])
        self.assertIn("다시 수행", self.view(code="NONE", status="error")["next"]["value"])
        self.assertIn("시험하지 못함", self.view(code="BLOCKED")["reached"]["value"])
        self.assertIn("시작 페이지에서 확인됨", self.view(nav=False)["reached"]["value"])


class PagesTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="p1_"))
        self.addCleanup(shutil.rmtree, self.root, True)
        p = patch("src.web_app.PROJECT_ROOT", self.root)
        p.start()
        self.addCleanup(p.stop)
        self.client = web_app.app.test_client()

    def test_report_summary_rerenders_stored_record(self):
        """D-104 기존 기록 다시 열기: 저장된 실행·판정 파일(이동 후 성공 1, 클릭 0회 성공 1, 실패 1)을 새 화면으로 그린다.
        상단 문구·숫자·막대 설명·칩이 같은 집계이고, 과제별 세부 내역(과제 페이지)은 그대로 열린다."""
        import re

        d = completed_diagnosis(self.root, {"T-001": ("PA", "FAILURE", 2, None), "T-002": ("PB", "SUCCESS", 1, None),
                                            "T-003": ("PC", "SUCCESS", 0, None)})
        body = self.client.get(f"/d/{d['diagnosis_id']}").data.decode("utf-8")
        headline = re.search(r'class="report-headline"[^>]*>(.*?)</p>', body, re.S).group(1)
        self.assertEqual(re.sub(r"<[^>]+>", "", headline), "과제 3개 중 2개가 성공 기준을 충족했습니다")
        self.assertRegex(body, r'data-testid="summary-ratio"><b>2<small>/3</small></b>')
        self.assertIn('aria-label="과제 3개 중 성공 기준 충족 2개. 다른 페이지에서 충족 1개, 시작 페이지에서 충족 1개, 미충족 1개"', body)
        chips = re.findall(r'data-bucket="(\w+)">([^<]+)</li>', body)
        self.assertEqual(chips, [("met_after_move", "다른 페이지에서 충족 1개"), ("met_on_start", "시작 페이지에서 충족 1개"),
                                 ("not_reached", "미충족 1개")])
        self.assertNotIn("1개 도달", body)  # 예전 문구(클릭한 과제만 센 숫자)가 남지 않는다
        # D-105: 저장·공유 행동은 '리포트 저장 및 공유' 묶음 안에, 과제 줄은 [상태] 제목 → 요약(클릭·단계·도착한 곳)
        self.assertIn('id="rp-actions-title">리포트 저장 및 공유</h2>', body)
        actions = body[body.index('class="ac-acts rp-actions"'):body.index("</section>", body.index('class="ac-acts rp-actions"'))]
        self.assertIn('data-testid="save-task-set"', actions)
        self.assertIn("도착한 페이지: <b>end</b>", body)
        self.assertIn("멈춘 페이지: <b>end</b>", body)
        self.assertIn("확인한 페이지: <b>end</b>", body)

        for tid, flag in (("T-001", None), ("T-002", None), ("T-003", 'data-testid="no-navigation"')):
            page = self.client.get(f"/d/{d['diagnosis_id']}/t/{tid}")
            self.assertEqual(page.status_code, 200)
            if flag:
                self.assertIn(flag, page.data.decode("utf-8"))
                self.assertIn("시작 페이지에서 이미 목표 상태", page.data.decode("utf-8"))

    def test_long_evidence_list_folds_after_four(self):
        """D-105: 상세 카드의 근거 요소는 4개까지 보이고 나머지는 '더 보기'로 접는다(번호는 이어진다)."""
        macros = web_app.app.jinja_env.get_template("_ui_audit_macros.html").module
        item = {"basis": "measure", "fact": "명도 대비 부족", "why": "w", "fix": "f", "exceptions": "e", "nature_text": "규범",
                "criteria": ["1.4.3"], "level": "AA", "nature": "norm", "method": "m", "rules": [], "cards": [],
                "evidence": [{"text": f"요소{i}", "detail": "4.3:1", "mark": {"left": 1}} for i in range(1, 8)]}
        with web_app.app.test_request_context():
            html = str(macros.ua_detail(item))
        self.assertIn("근거 요소 3개 더 보기", html)
        shown, folded = html.split('class="ua-ev-more"')
        self.assertEqual(shown.count("ua-el"), 4)
        self.assertIn('<span class="ua-no">5</span>', folded)

    def test_runs_page_filters_and_pager_keep_conditions(self):
        from tests.test_diagnosis_flow import write_run
        for i in range(23):
            write_run(self.root, f"2026101{i % 10}T00000{i:02d}Z_r{i}", verdict="SUCCESS" if i % 2 else "FAILURE")
        body = self.client.get("/runs?result=reached").data.decode("utf-8")  # 예전 주소도 같은 뜻으로
        self.assertIn("조건에 맞는 기록 <b>11</b>건 · 전체 23건", body)
        body = self.client.get("/runs?verdict=reached").data.decode("utf-8")
        self.assertIn("조건에 맞는 기록 <b>11</b>건 · 전체 23건", body)
        self.assertIn('value="reached" selected', body)
        body = self.client.get("/runs?sort=old").data.decode("utf-8")
        self.assertIn("1/2쪽", body)
        nxt = [l for l in body.split('"') if l.startswith("/runs?") and "page=2" in l][0].replace("&amp;", "&")
        self.assertEqual(parse_qs(urlparse(nxt).query), {"page": ["2"], "sort": ["old"]})
        empty = self.client.get("/runs?q=없는과제").data.decode("utf-8")
        self.assertIn('data-testid="run-empty-filtered"', empty)

    def test_runs_page_without_records(self):
        self.assertIn('data-testid="run-empty"', self.client.get("/runs").data.decode("utf-8"))

    def test_report_contract_and_status_wording(self):
        d = completed_diagnosis(self.root, {"T-001": ("PA", "FAILURE", 1, None), "T-002": ("PB", "SUCCESS", 2, None)})
        body = self.client.get(f"/d/{d['diagnosis_id']}").data.decode("utf-8")
        self.assertIn('data-testid="report-contract"', body)
        self.assertIn("수행 끝남", body)
        self.assertNotIn(">완료<", body)

    def test_interrupted_report_points_to_the_resume_button_above(self):
        from src import diagnosis
        d = completed_diagnosis(self.root, {"T-001": ("PA", "SUCCESS", 1, None)})

        def stop(x):
            x["status"] = "interrupted"
            x["interrupt_reason"] = "restart"
            x["tasks"].append({"task_id": "T-002", "goal": "g", "status": "interrupted", "enabled": True})

        diagnosis.DiagnosisStore(self.root).update(d["diagnosis_id"], stop)
        body = self.client.get(f"/d/{d['diagnosis_id']}").data.decode("utf-8")
        self.assertIn('위의 "남은 과제 이어서 수행"으로 이어서 진행하기', body)
        self.assertNotIn('아래 "다시 수행"', body)

    def test_task_page_summary_and_explorer_markup(self):
        d = completed_diagnosis(self.root, {"T-001": ("PA", "FAILURE", 2, None)})
        body = self.client.get(f"/d/{d['diagnosis_id']}/t/T-001").data.decode("utf-8")
        self.assertIn('data-testid="result-summary"', body)
        for label in ("수행", "성공 여부 판단", "결과", "관찰된 문제", "다음에 할 일"):
            self.assertIn(f"<dt>{label}</dt>", body)
        self.assertIn('data-step="step-1"', body)
        self.assertIn("explorer.js", body)
        legacy = self.client.get("/runs/PA").data.decode("utf-8")  # 진단 밖 과제 화면: 검수 칸이 없으므로 #review로 보내지 않는다
        self.assertNotIn('href="#review"', legacy)

    def test_start_discloses_external_processing(self):  # D-042: '방법과 한계' 대신 시작하는 자리에
        body = self.client.get("/").data.decode("utf-8")
        self.assertIn('data-testid="external-processing"', body)
        self.assertIn("OpenAI API", body)
        self.assertNotIn("폴더에만 저장", body)


class ExplorerBrowserTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from playwright.sync_api import sync_playwright
        from werkzeug.serving import make_server

        cls.root = Path(tempfile.mkdtemp(prefix="p1b_"))
        cls.diag = completed_diagnosis(cls.root, {"T-001": ("PA", "SUCCESS", 3, None)})
        cls._patches = [patch.dict(os.environ, {"DETOUR_LLM_PROVIDER": "openai"}), patch("src.web_app.PROJECT_ROOT", cls.root)]
        for p in cls._patches:
            p.start()
        cls.server = make_server("127.0.0.1", 0, web_app.app, threaded=True)
        cls.url = f"http://127.0.0.1:{cls.server.server_port}/d/{cls.diag['diagnosis_id']}/t/T-001"
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()
        cls.pw = sync_playwright().start()
        cls.browser = cls.pw.chromium.launch()

    @classmethod
    def tearDownClass(cls):
        cls.browser.close()
        cls.pw.stop()
        cls.server.shutdown()
        for p in cls._patches:
            p.stop()
        shutil.rmtree(cls.root, ignore_errors=True)

    def page(self, width=1440):
        ctx = self.browser.new_context(viewport={"width": width, "height": 900}, reduced_motion="reduce")
        self.addCleanup(ctx.close)
        page = ctx.new_page()
        self.errors = []
        page.on("pageerror", lambda e: self.errors.append(str(e)))
        return page

    def visible_legs(self, page):
        return page.eval_on_selector_all(".journey > .leg", "els => els.filter(e => e.offsetParent).map(e => e.id)")

    def test_one_step_at_a_time_with_index_keyboard_buttons_route_and_hash(self):
        for width in (1440, 390):
            page = self.page(width)
            page.goto(self.url)
            self.assertEqual(self.visible_legs(page), ["step-1"])
            page.click(".step-index a[data-step='step-2']")
            self.assertEqual(self.visible_legs(page), ["step-2"])
            self.assertTrue(page.url.endswith("#step-2"))  # 새로 고침·공유해도 같은 단계
            page.keyboard.press("ArrowRight" if width == 390 else "ArrowDown")
            self.assertEqual(self.visible_legs(page), ["step-3"])
            page.click("[data-prev]")
            self.assertEqual(self.visible_legs(page), ["step-2"])
            self.assertEqual(page.get_attribute(".step-index a[aria-current=step]", "data-step"), "step-2")
            if width == 1440:
                page.click(".route > .route-stop >> nth=0")  # 노선의 역으로도 고른다
                self.assertEqual(self.visible_legs(page), ["step-1"])
            page.goto(self.url + "#step-3")
            self.assertEqual(self.visible_legs(page), ["step-3"])
            self.assertEqual(page.evaluate("document.documentElement.scrollWidth - document.documentElement.clientWidth"), 0)
        self.assertEqual(self.errors, [])

    def test_without_javascript_all_steps_stay_visible(self):
        ctx = self.browser.new_context(viewport={"width": 1440, "height": 900}, java_script_enabled=False)
        self.addCleanup(ctx.close)
        page = ctx.new_page()
        page.goto(self.url)
        self.assertEqual(len(self.visible_legs(page)), page.locator(".journey > .leg").count())
        self.assertFalse(page.locator(".step-index").is_visible())


if __name__ == "__main__":
    unittest.main()
