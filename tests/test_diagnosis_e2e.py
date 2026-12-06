"""사이트 진단(R1) E2E — 실제 Flask 서버 + 실제 Chromium + 로컬 fixture 사이트 + fake LLM.

사람이 하는 흐름을 그대로 클릭으로 재현한다: 홈 → 주소 입력 → (준비) → 과제 검토(문장 수정·추가)
→ 진단 시작 → 진행 화면(새로고침 포함) → 리포트 → 먼저 볼 문제 → 과제 상세 → 판정 검수 → 홈 목록.
fake LLM이라 판정 '내용'은 의미가 없고, 흐름·데이터 연결·상태 표시·화면 품질(넘침·JS 오류)을 검증한다.
스크린샷은 DETOUR_UI_SHOTS(기본: 임시 폴더)에 저장한다.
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


class SlowFixtureHandler(http.server.SimpleHTTPRequestHandler):
    """수행 중 상태를 매번 관찰할 수 있게 fixture 응답을 늦춘다(AC-2·AC-3을 조건부가 아니라 항상 검증)."""

    def do_GET(self):
        time.sleep(0.4)
        super().do_GET()

    def log_message(self, *args):
        pass


STATUS_JS = "els => els.map(e => e.innerText.split('.')[0])"


def no_overflow(page):
    return page.evaluate("document.documentElement.scrollWidth - document.documentElement.clientWidth") <= 0


class DiagnosisE2ETest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        handler = functools.partial(SlowFixtureHandler, directory=str(FIXTURES))
        cls.site = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
        cls.site_url = f"http://127.0.0.1:{cls.site.server_address[1]}/index.html"
        threading.Thread(target=cls.site.serve_forever, daemon=True).start()
        cls.tmp = Path(tempfile.mkdtemp(prefix="diag_e2e_"))
        cls.shots = Path(os.environ.get("DETOUR_UI_SHOTS") or (cls.tmp / "shots"))
        cls.shots.mkdir(parents=True, exist_ok=True)
        # 가짜 LLM은 첫 단계 저장 뒤 0.3초 안에 과제를 끝내, 2초 간격 폴링이 '경로가 쌓인 수행 중' 상태를 거의 못 봤다
        # (2026-11-01 실측: 예전 통과는 운이었다). 판정 단계를 늦춰 그 상태를 결정적으로 관찰한다. 앱 코드는 그대로다.
        real_judge = outcome_judge.judge_and_classify

        def slow_judge(*a, **k):
            time.sleep(2.5)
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

    def shot(self, page, name):
        page.screenshot(path=str(self.shots / f"{name}.png"), full_page=True)

    def test_full_diagnosis_flow(self):
        with sync_playwright() as p:
            browser = p.chromium.launch()
            page = browser.new_page(viewport={"width": 1280, "height": 900}, reduced_motion="reduce")
            errors = []
            page.on("pageerror", lambda e: errors.append(str(e)))

            # 1. 홈: 진단 기록이 없을 때
            page.goto(self.app_url + "/")
            self.assertIn("AI를 이길 수 있을까요", page.inner_text("h1"))  # D-085
            self.assertEqual(page.locator("[data-testid=home-empty]").count(), 1)
            self.shot(page, "10_home_empty")

            # 금지 주소는 같은 화면에서 거절하고 입력값을 남긴다
            page.fill("#url", "http://169.254.169.254/latest/meta-data/")
            page.click("#new button[type=submit]")
            page.wait_for_selector(".field-error")
            self.assertIn("공개 인터넷 주소만", page.inner_text(".field-error"))
            self.assertEqual(page.input_value("#url"), "http://169.254.169.254/latest/meta-data/")

            # 2. 진단 시작 → 즉시 진단 화면(AC-1), 준비가 끝나면 과제 검토가 자동으로 나타난다
            page.fill("#url", self.site_url)
            page.click("#new button[type=submit]")
            # AC-1은 서버 응답 시간이다: 이동이 시작(commit)되는지만 본다. 전체 로드는 한글 글꼴(약 5.6MB) 때문에
            # 테스트를 병렬로 돌릴 때 5초를 넘을 수 있었다(간헐 실패의 원인, 글꼴 서브셋은 B-14).
            page.wait_for_url(re.compile(r"/d/D\d{8}T\d{6}_[0-9a-f]{6}$"), timeout=5000, wait_until="commit")
            diag_url = page.url
            page.wait_for_selector("#task-review", timeout=90000)
            self.assertIn("과제 실행 전", page.inner_text("[data-testid=diagnosis-status]"))  # D-074
            self.assertGreaterEqual(page.locator(".start-shot img").count(), 1)  # 관찰한 첫 화면(실제 파일)
            goals = page.locator(".task-goal[name^=goal_]")
            self.assertEqual(goals.count(), 2)
            self.shot(page, "11_review")

            # 과제 문장 수정 + 직접 추가(AC-6). 켠 과제 수가 버튼 옆에 바로 반영된다
            pricing = page.locator(".task-goal[name^=goal_]").nth(1)
            pricing.fill("'Pricing' 요금제를 서로 비교한다")
            page.click("[data-add-task]")  # D-074: '직접 과제 추가'를 눌러야 입력칸이 열린다
            page.fill("#new_goal_1", "'Docs' 페이지에서 설치 안내를 찾는다")
            self.assertEqual(page.inner_text("[data-count]"), "3")
            self.assertEqual(page.inner_text("#task-review button[type=submit]").strip(), "과제 3개 실행")  # 버튼 문구가 선택 수를 따른다
            page.click("#task-review button[type=submit]")
            page.click("#run-confirm [data-confirm]")  # D-033 실행 전 확인

            # 3. 진행 화면: 수행 중인 과제와 실제 단계 기록이 보이고, 새로고침해도 이어진다(AC-2, AC-3)
            page.wait_for_selector(".run-tasks", timeout=10000)
            # AC-3: 수행 중 과제의 노선(지나간 역)과 실제로 저장된 단계 화면이 보인다
            page.wait_for_selector(".run-task.tone-active .route .route-stop", timeout=90000)
            page.wait_for_function("() => { const i = document.querySelector('.run-task.tone-active .run-shot');"
                                   " return i && i.complete && i.naturalWidth > 0; }", timeout=30000)
            self.shot(page, "12_progress")
            # AC-2: 새로고침해도 같은 진단의 진행 상태가 이어서 보인다
            done_before = page.inner_text("[data-testid=diagnosis-status]")
            goals_before = page.eval_on_selector_all(".run-task-goal", "els => els.map(e => e.innerText)")
            status_before = page.eval_on_selector_all(".run-task-status", STATUS_JS)
            url_before = page.url
            page.reload()
            self.assertIn("수행 중", done_before)
            # 기기가 바쁘면 새로 고치는 사이에 진단이 끝날 수 있다(전체 실행에서 실측): 그때는 같은 진단의 리포트여야 한다
            page.wait_for_selector(".run-tasks, [data-testid=report]", timeout=20000)
            self.assertEqual(page.url, url_before)
            if page.locator(".run-tasks").count():
                self.assertIn("수행 중", page.inner_text("[data-testid=diagnosis-status]"))
                # 같은 과제 목록이 같은 순서로 다시 보이고, 끝난 과제는 끝난 상태 그대로다(되돌아가지 않음)
                self.assertEqual(page.eval_on_selector_all(".run-task-goal", "els => els.map(e => e.innerText)"), goals_before)
                status_after = page.eval_on_selector_all(".run-task-status", STATUS_JS)
                order = {"대기": 0, "수행 중": 1}
                for b, a in zip(status_before, status_after):
                    self.assertGreaterEqual(order.get(a, 2), order.get(b, 2), (status_before, status_after))
                self.assertGreaterEqual(page.locator(".run-tasks .run-task").count(), 3)
            else:
                goals_report = page.eval_on_selector_all(".result-goal", "els => els.map(e => e.innerText.replace('직접 작성', '').trim())")
                self.assertEqual(goals_report, goals_before)

            # 4. 리포트(AC-4, AC-5)
            page.wait_for_selector("[data-testid=report]", timeout=240000)
            self.assertIn("수행 끝남", page.inner_text("[data-testid=diagnosis-status]"))
            self.assertIn("과제 3개 중", page.inner_text(".report-headline"))
            rows = page.locator("[data-testid=task-results] .result-row")
            self.assertEqual(rows.count(), 3)
            self.assertGreaterEqual(page.locator("[data-testid=task-results] .tag", has_text="직접 작성").count(), 2)
            self.assertIn("사람이 확인한 과제는 3개 중 0개", page.inner_text("[data-testid=report]"))
            self.shot(page, "13_report")

            # 5. 먼저 볼 문제 → 해당 과제 상세의 발견 항목으로 이동
            issues = page.locator("[data-testid=top-issues] .issue a")
            if issues.count():
                issues.first.click()
                page.wait_for_url(re.compile(r"/t/[TU]-\d{3}#findings$"))
            else:
                rows.first.locator("a").click()
            page.wait_for_selector("[data-testid=verdict]")
            self.assertIn("진단 리포트", page.inner_text(".crumbs"))

            # 6. 판정 검수(AC-9): 저장 → 같은 화면에 반영 → 리포트 숫자에 반영
            page.check("input[name=choice][value=disagree]")
            page.fill("#review-reason", "도착 화면에 요금표가 없다")
            page.click(".review-form button[type=submit]")
            page.wait_for_selector(".review-panel .saved")
            self.assertIn("판정이 틀림", page.inner_text("[data-testid=review-panel]"))
            self.shot(page, "14_task_review")
            page.click(".pager a.btn.solid")
            page.wait_for_selector("[data-testid=report]")
            self.assertIn("사람이 확인한 과제는 3개 중 1개", page.inner_text("[data-testid=report]"))

            # 7. 홈 목록에 결과 요약과 검수 집계가 보인다
            page.click(".sidebar .appnav a[href='/diagnoses']")  # D-042: 사이드바 '진단'은 작업 공간 안의 진단 화면
            card = page.locator("[data-testid=diagnosis-list] .diag-card").first
            self.assertIn("과제 3개 중", card.inner_text())
            self.assertIn("판정 검수 1건", page.inner_text("[data-testid=review-quality]"))
            self.shot(page, "15_home_list")

            # 8. 좁은 화면(375px): 가로 넘침 없음
            page.set_viewport_size({"width": 375, "height": 800})
            for url in (self.app_url + "/", diag_url, self.app_url + "/diagnoses", self.app_url + "/runs"):
                page.goto(url)
                self.assertTrue(no_overflow(page), url)
            page.goto(diag_url)
            self.shot(page, "16_report_375")

            # 9. 없는 진단·과제는 404
            self.assertEqual(page.goto(self.app_url + "/d/D20990101T000000_abcdef").status, 404)
            self.assertEqual(page.goto(diag_url + "/t/T-999").status, 404)

            self.assertEqual(errors, [])
            browser.close()
