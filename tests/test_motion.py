"""모션(D-026, docs/product/MOTION_SITE_PROMPT.md §9) — 히어로 데이터 선택(단위)과 실제 Chromium에서의 움직임 확인.

브라우저 검사는 '움직임이 끝나면 서버가 그린 최종 상태와 같다'와 '움직임 줄이기면 아무것도 움직이지 않는다'를 본다.
움직이는 동안의 모양(곡선·시간)은 스크린샷 자체 비평으로 본다(docs/test_artifacts/motion).
"""

import json
import os
import shutil
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from src import diagnosis, diagnosis_view, web_app
from tests.test_diagnosis_flow import write_run

URLS = {"task": lambda did, tid: f"/d/{did}/t/{tid}", "diagnosis": lambda did: f"/d/{did}",
        "observation": lambda r: "", "screenshot": lambda *a: ""}


def completed_diagnosis(root: Path, runs: dict, site="https://s.example/") -> dict:
    """runs: {task_id: (path_run_id, verdict, clicks, model)} — 실제 실행 파일까지 쓴 완료 진단."""
    store = diagnosis.DiagnosisStore(root)
    d = store.create(site)
    tasks = []
    for tid, (pid, verdict, clicks, model) in runs.items():
        write_run(root, pid, verdict=verdict, clicks=clicks)
        if model:
            p = root / "data" / "path_runs" / pid / "path_result.json"
            data = json.loads(p.read_text(encoding="utf-8"))
            data["model"] = model
            p.write_text(json.dumps(data), encoding="utf-8")
        tasks.append({"task_id": tid, "goal": f"{tid} 과제를 한다.", "original_goal": f"{tid} 과제를 한다.",
                      "status": "done", "enabled": True, "path_run_id": pid, "source": "discovery"})

    def finish(x):
        x["status"] = "completed"
        x["tasks"] = tasks

    store.update(d["diagnosis_id"], finish)
    return store.load(d["diagnosis_id"])


class HeroReplayTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="hero_"))
        self.addCleanup(shutil.rmtree, self.root, True)

    def test_no_record_gives_labelled_illustration(self):
        hero = diagnosis_view.hero_replay(self.root, [], URLS)
        self.assertFalse(hero["real"])
        self.assertEqual([s["title"] for s in hero["stops"]], ["첫 화면", "메뉴 페이지", "목표 화면"])

    def test_prefers_reached_task_from_real_record(self):
        d = completed_diagnosis(self.root, {"T-001": ("PA", "FAILURE", 1, None), "T-002": ("PB", "SUCCESS", 2, None)})
        hero = diagnosis_view.hero_replay(self.root, [d], URLS)
        self.assertTrue(hero["real"])
        self.assertEqual(hero["kind"], "reached")
        self.assertEqual(hero["url"], f"/d/{d['diagnosis_id']}/t/T-002")
        self.assertEqual(hero["clicks"], 2)
        self.assertEqual([s["title"] for s in hero["stops"]], ["p0", "p1", "end"])  # 기록에 있는 역만

    def test_mock_records_are_never_shown_as_real(self):
        d = completed_diagnosis(self.root, {"T-001": ("PA", "SUCCESS", 2, "fake-deterministic")})
        self.assertFalse(diagnosis_view.hero_replay(self.root, [d], URLS)["real"])

    def test_not_reached_is_used_when_nothing_reached(self):
        d = completed_diagnosis(self.root, {"T-001": ("PA", "FAILURE", 2, None)})
        hero = diagnosis_view.hero_replay(self.root, [d], URLS)
        self.assertEqual((hero["real"], hero["kind"]), (True, "not_reached"))


SETTLED_JS = """(scope) => {
  const bad = [];
  document.querySelectorAll(scope).forEach(e => {
    const cs = getComputedStyle(e);
    if (parseFloat(cs.opacity) < 0.99) bad.push(e.className + ' opacity ' + cs.opacity);
    if (cs.translate !== 'none') bad.push(e.className + ' translate ' + cs.translate);
    if (cs.scale !== 'none' && !e.closest('.progress-bar')) bad.push(e.className + ' scale ' + cs.scale);
  });
  // 메인의 바뀌는 제목(D-085)은 멈춤 단추로 멈추는 계속되는 움직임이라 '그리고 멈추는' 움직임 검사에서 뺀다(대결 무대와 같은 예외)
  const running = document.getAnimations().filter(a => a.playState === 'running'
    && a.effect.getComputedTiming().iterations !== Infinity
    && !(a.effect.target && a.effect.target.closest && a.effect.target.closest('[data-rotator]'))).length;
  return {bad, running};
}"""
VISIBLE = ".route-dot, .route-line, .route-name, .route-hop, [data-enter], .reveal, .replay-result"


class MotionBrowserTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from werkzeug.serving import make_server

        cls.root = Path(tempfile.mkdtemp(prefix="motion_"))
        cls.diag = completed_diagnosis(cls.root, {"T-001": ("PA", "FAILURE", 1, None), "T-002": ("PB", "SUCCESS", 3, None)})
        cls._patches = [patch.dict(os.environ, {"DETOUR_LLM_PROVIDER": "openai"}), patch("src.web_app.PROJECT_ROOT", cls.root)]
        for p in cls._patches:
            p.start()
        cls.server = make_server("127.0.0.1", 0, web_app.app, threaded=True)
        cls.base = f"http://127.0.0.1:{cls.server.server_port}"
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()
        from playwright.sync_api import sync_playwright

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

    def page(self, motion="no-preference", width=1280):
        ctx = self.browser.new_context(viewport={"width": width, "height": 900}, reduced_motion=motion)
        self.addCleanup(ctx.close)
        page = ctx.new_page()
        self.errors = []
        page.on("pageerror", lambda e: self.errors.append(str(e)))
        return page

    def report_url(self):
        return f"{self.base}/d/{self.diag['diagnosis_id']}"

    def test_home_replay_is_real_short_and_ends_in_final_state(self):
        for width in (1280, 375):
            page = self.page(width=width)
            page.goto(self.base + "/")
            fig = page.locator("[data-replay]")
            fig.scroll_into_view_if_needed()  # D-084: 실행 기록 창은 메인의 AI 진단 구간(첫 화면 아래)에 있다
            page.wait_for_function("() => document.querySelector('[data-replay]').dataset.replayMs")
            self.assertEqual(fig.get_attribute("data-real"), "1")
            total = int(fig.get_attribute("data-replay-ms"))
            self.assertLessEqual(total, 4600)  # 5초 안에 스스로 멈춘다(WCAG 2.2.2)
            names = page.eval_on_selector_all("[data-replay] .route-name", "els => els.map(e => e.innerText)")
            self.assertEqual(names, ["p0", "p1", "p2", "end"])
            page.wait_for_timeout(total + 900)
            state = page.evaluate(SETTLED_JS, "[data-replay] " + VISIBLE.replace(", ", ", [data-replay] "))
            self.assertEqual(state, {"bad": [], "running": 0}, width)
            self.assertEqual(page.eval_on_selector(".route-agent", "e => getComputedStyle(e).opacity"), "0")
            again = page.locator("[data-replay-again]")
            self.assertTrue(again.is_visible())
            again.click()
            self.assertGreater(page.evaluate("() => document.getAnimations().length"), 0)
            self.assertEqual(self.errors, [])

    def test_report_and_task_routes_draw_then_settle(self):
        page = self.page()
        for url in (self.report_url(), self.report_url() + "/t/T-002"):
            page.goto(url)
            targets = page.evaluate("() => document.getAnimations().map(a => a.effect.target.className)")
            if url.endswith("/t/T-002"):  # 과제 화면: 노선이 첫 화면 안에 있어 그려진다
                self.assertTrue(any("route-dot" in t for t in targets), url)
                self.assertTrue(any("route-line" in t for t in targets), url)
            else:  # 리포트(D-032 4층): 노선이 ‘먼저 볼 문제’ 아래, 첫 화면 밖이라 그리지 않고 그려진 채로 둔다(D-026 규칙)
                self.assertGreater(page.locator(".result-rows .route").count(), 0, url)
            page.wait_for_timeout(2600)
            self.assertEqual(page.evaluate(SETTLED_JS, VISIBLE), {"bad": [], "running": 0}, url)
        self.assertEqual(self.errors, [])

    def test_offscreen_content_is_never_hidden(self):
        # 전체 화면 캡처·인쇄에서 내용이 빠지지 않게: 화면 밖 요소는 처음부터 최종 상태다
        page = self.page(width=375)
        page.goto(self.report_url() + "/t/T-002")
        page.wait_for_timeout(700)  # 화면 바로 아래(12% 여유) 요소의 짧은 등장(420ms)이 끝난 뒤
        hidden = page.evaluate("""() => [...document.querySelectorAll('main *')].filter(e => {
            const r = e.getBoundingClientRect();
            return r.top > innerHeight && !e.matches(':disabled') && parseFloat(getComputedStyle(e).opacity) < 1;  // 비활성 버튼의 반투명은 숨김이 아니다
        }).map(e => e.className)""")
        self.assertEqual(hidden, [])

    def test_reduced_motion_moves_nothing(self):
        page = self.page(motion="reduce")
        for url in (self.base + "/", self.report_url(), self.report_url() + "/t/T-002"):
            page.goto(url)
            page.wait_for_timeout(300)
            self.assertEqual(page.evaluate("() => document.getAnimations().length"), 0, url)
        page.goto(self.base + "/")
        self.assertFalse(page.locator("[data-replay-again]").is_visible())

    def test_route_moves_from_report_row_to_task_page(self):
        page = self.page()
        page.goto(self.report_url())
        names = page.eval_on_selector_all(".result-rows .route", "els => els.map(e => [e.dataset.vt, e.style.viewTransitionName])")
        self.assertEqual(sorted(names), [["route-T-001", ""], ["route-T-002", ""]])  # 평소에는 이름 없음
        page.wait_for_timeout(2600)
        page.click("a.result-goal-link[href$='/t/T-002']")
        page.wait_for_url("**/t/T-002")
        # 전환으로 들어왔으면 이름이 붙고(전환이 끝나면 지운다), 옮겨 온 노선은 다시 그리지 않는다
        moved = page.evaluate("""() => ({name: document.querySelector('.route').style.viewTransitionName,
            drawing: document.getAnimations().filter(a => a.effect.target.closest && a.effect.target.closest('.route')).length})""")
        self.assertIn(moved["name"], ("route-T-002", ""))
        self.assertEqual(moved["drawing"], 0)
        self.assertEqual(self.errors, [])

    def test_no_first_view_motion_when_page_already_painted(self):
        # 기기가 바빠 첫 그리기(pagereveal)가 motion.js보다 먼저 오면 이미 다 보인 화면이다 — 숨겼다 다시 그리지 않는다
        import urllib.request

        page = self.page()
        for url in (self.report_url(), self.base + "/"):
            html = urllib.request.urlopen(url).read().decode("utf-8")
            # 이미 첫 그리기가 끝난 상황: 페인트 기록이 있는 것처럼 만든다
            html = html.replace("</head>", "<script>const g = performance.getEntriesByType.bind(performance);"
                                "performance.getEntriesByType = t => t === 'paint' ? [{name: 'first-paint'}] : g(t);</script></head>", 1)
            page.route(url, (lambda body: (lambda route, req=None: route.fulfill(
                status=200, content_type="text/html; charset=utf-8", body=body)))(html))
            page.goto(url)
            moving = page.evaluate("""() => document.getAnimations().filter(a => {
                const t = a.effect.target; if (t.closest && t.closest('[data-arena]')) return false;
                const r = t.getBoundingClientRect(); return r.top < innerHeight && r.bottom > 0; }).length""")
            # 예외(D-084): 메인 히어로의 대결 장면은 사용자가 요청한 장식 애니메이션이며 멈춤 버튼·화면 밖 정지·동작 줄이기를 갖췄다(WCAG 2.2.2)
            self.assertEqual(moving, 0, url)  # 화면 안은 움직이지 않는다(화면 아래 .reveal은 들어올 때 움직여도 된다)
            page.unroute(url)
        page.locator("[data-replay]").scroll_into_view_if_needed()  # D-084: 실행 기록 창은 첫 화면 아래
        page.wait_for_function("() => document.querySelector('[data-replay]').dataset.replayMs")
        page.wait_for_selector("[data-replay-again]:not([hidden])", timeout=10000)
        self.assertTrue(page.locator("[data-replay-again]").is_visible())  # 재생은 버튼으로만
        self.assertEqual(self.errors, [])

    def test_post_navigation_leaves_no_transition_error(self):
        # POST 제출 뒤 303 이동은 화면 전환이 취소된다. 그 거부가 오류로 찍히지 않아야 한다(2026-10-31 실측 회귀)
        page = self.page()
        page.goto(self.report_url() + "/t/T-002")
        page.check("[data-testid=review-form] input[name=choice][value=agree]")
        page.click("[data-testid=review-form] button[type=submit]")
        page.wait_for_url("**saved=review**")  # F2: 공용 검수 경로(/runs/<id>/reviews)
        page.wait_for_timeout(600)
        self.assertEqual(self.errors, [])

    def test_live_update_moves_only_what_changed(self):
        page = self.page()
        page.goto(self.base + "/projects")  # 빈 화면 대용(D-042: /about 없음)
        result = page.evaluate("""() => {
          const stop = (t, last) => `<li class="route-stop${last ? ' route-end' : ''}">${last ? '' : '<span class="route-line"></span>'}<span class="route-dot"></span><span class="route-name">${t}</span></li>`;
          const html = (n, status, p) => `<div class="progress-bar"><span data-p="${p}" style="--p: ${p}"></span></div>
            <ul><li data-task="T-001" data-status="${status}"><p class="run-task-status">s</p><ol class="route route-live is-live">
            ${Array.from({length: n}, (_, i) => stop('p' + i, i === n - 1)).join('')}</ol></li></ul>`;
          const box = document.createElement('div');
          document.querySelector('main').appendChild(box);
          box.innerHTML = html(2, 'running', 0.5);
          document.getAnimations().forEach(a => { if (a.effect.getComputedTiming().iterations !== Infinity) a.finish(); });
          const before = DetourMotion.snapshot(box);
          box.innerHTML = html(3, 'done', 1);
          DetourMotion.settle(box, before);
          const anims = document.getAnimations().map(a => {
            const t = a.effect.target, kf = a.effect.getKeyframes();
            return {cls: t.className, name: (t.querySelector && t.querySelector('.route-name') || {}).innerText || '',
                    from: kf[0].scale || kf[0].translate || kf[0].opacity, to: kf[kf.length - 1].scale || ''};
          });
          return {anims, before};
        }""")
        before, anims = result["before"], result["anims"]
        self.assertEqual(before, {"stops": {"T-001": 2}, "status": {"T-001": "running"}, "progress": 0.5, "stages": []})
        stops = [a for a in anims if a["cls"].startswith("route-stop")]
        self.assertEqual([a["name"] for a in stops], ["p2"])  # 새로 생긴 역만
        self.assertEqual(sum(1 for a in anims if a["cls"] == "route-line"), 1)  # 그 역으로 들어오는 구간 선
        self.assertTrue(any(a["cls"] == "run-task-status" for a in anims))  # 상태가 바뀐 줄
        bar = [a for a in anims if a["cls"] == "" and a["from"] == "0.5 1"]
        self.assertEqual(len(bar), 1)  # 진행 막대: 저장된 이전 값에서 새 값으로만
        self.assertIn(bar[0]["to"], ("1", "1 1"))  # 브라우저가 "1 1"을 "1"로 줄여 돌려준다
        self.assertEqual(self.errors, [])


if __name__ == "__main__":
    unittest.main()
