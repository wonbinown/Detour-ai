"""사용자 시나리오 E2E(QA-01): 실제 Flask 서버 + 실제 Chromium + 내장 Postgres + 로컬 fixture 사이트 + fake LLM.
과금 없음(OpenAI·Sandbox·외부 사이트 접속 없음). 단위 테스트가 아니라 사람이 누르는 순서대로 화면을 확인한다.

1. 진단 준비 실패: 사이트가 403/500을 돌려주면 실패 화면에 원인 종류가 보이고, 403은 다시 진단을 권하지 않으며
   500은 다시 진단 버튼이 있다. 원본 오류 문장·내부 정보는 화면에 없다.
2. 60초 챌린지: 소유자가 가입 → (AI 성공 기록) 진단 공개 → 챌린지 만들기 → 방문자가 로그인 없이 목록에서 들어가 동의
   → 미관찰 경로 클릭(안내) → AI 경로대로 클릭 → 결과 비교 → 뒤로 가기 → 내 기록에서 삭제 → 원본 공개 취소 후 닫힘.
   데스크톱과 모바일(390px) 화면 모두.
실행 기록(AWS 성공 기록)이 없으면 2는 건너뛴다. 스크린샷은 DETOUR_UI_SHOTS(기본: 임시 폴더).
"""
import contextlib
import functools
import http.server
import os
import shutil
import tempfile
import threading
import time
import unittest
import uuid
from pathlib import Path
from unittest.mock import patch

import pytest
from playwright.sync_api import sync_playwright
from werkzeug.serving import make_server

from src import browser_safety, challenge, diagnosis, platform_db, web_app
from tests import test_accounts_pg as pgmod

pytest.importorskip("pgserver")
FIXTURES = Path(__file__).resolve().parent / "fixtures_e2e"
DATA = Path(__file__).resolve().parents[1] / "data"
RUN = "20261031T144429529810Z_e9095804"  # aws.amazon.com, 판정 SUCCESS (tests/test_challenge.py와 같은 기록)


class ErrorFixtureHandler(http.server.SimpleHTTPRequestHandler):
    """fixture 사이트 + 오류 응답 경로(/forbidden 403, /boom 500)."""

    def do_GET(self):
        for prefix, code in (("/forbidden", 403), ("/boom", 500)):
            if self.path.startswith(prefix):
                self.send_error(code)
                return
        super().do_GET()

    def log_message(self, *args):
        pass


def setUpModule():
    pgmod.setUpModule()


def tearDownModule():
    pgmod.tearDownModule()


class UserScenarioE2E(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        handler = functools.partial(ErrorFixtureHandler, directory=str(FIXTURES))
        cls.site = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
        cls.site_base = f"http://127.0.0.1:{cls.site.server_address[1]}"
        threading.Thread(target=cls.site.serve_forever, daemon=True).start()
        cls.root = Path(tempfile.mkdtemp(prefix="scenario_e2e_"))
        cls.shots = Path(os.environ.get("DETOUR_UI_SHOTS") or (cls.root / "shots"))
        cls.shots.mkdir(parents=True, exist_ok=True)
        for sub in ("path_runs", "judgements", "friction_analysis"):
            if (DATA / sub / RUN).exists():
                shutil.copytree(DATA / sub / RUN, cls.root / "data" / sub / RUN)
        cls._patches = [patch.dict(os.environ, {"DETOUR_LLM_PROVIDER": "fake", "DATABASE_URL": pgmod._PG["uri"]}),
                        patch("src.web_app.PROJECT_ROOT", cls.root),
                        # 운영 정책은 loopback을 막는다(로그인 모드 포함). 로컬 fixture 사이트만 명시적으로 허용한다
                        patch("src.browser_safety.default_policy", browser_safety.NetworkPolicy.for_local_testing)]
        for p in cls._patches:
            p.start()
        for k in ("DETOUR_AUTH", "DETOUR_SECRET_KEY", "VERCEL", "VERCEL_ENV", "DETOUR_BLOB_DIR"):
            os.environ.pop(k, None)
        web_app.app.secret_key = None
        web_app.app._detour_db_secret = None
        cls.server = make_server("127.0.0.1", 0, web_app.app, threaded=True)
        cls.app_url = f"http://127.0.0.1:{cls.server.server_port}"
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()
        cls.pw = sync_playwright().start()
        cls.browser = cls.pw.chromium.launch()

    @classmethod
    def tearDownClass(cls):
        cls.browser.close()
        cls.pw.stop()
        cls.server.shutdown()
        cls.site.shutdown()
        for p in cls._patches:
            p.stop()
        shutil.rmtree(cls.root, ignore_errors=True)

    def context(self, mobile=False):
        ctx = self.browser.new_context(**({"viewport": {"width": 390, "height": 844}, "is_mobile": True, "has_touch": True}
                                          if mobile else {"viewport": {"width": 1280, "height": 900}}))
        self.addCleanup(ctx.close)
        page = ctx.new_page()
        page.js_errors = []
        page.on("pageerror", lambda e: page.js_errors.append(str(e)))
        page.on("dialog", lambda d: d.accept())
        return page

    def shot(self, page, name):
        page.screenshot(path=str(self.shots / f"{name}.png"), full_page=True)

    def assert_clean(self, page):
        self.assertEqual(page.js_errors, [], page.url)
        self.assertLessEqual(page.evaluate("document.documentElement.scrollWidth - document.documentElement.clientWidth"), 0,
                             f"가로 넘침: {page.url}")

    # ── 1. 진단 준비 실패 ──
    def _diagnose(self, page, url):
        page.goto(self.app_url + "/")
        page.fill("input[name=url]", url)
        page.locator("form:has(input[name=url]) button[type=submit]").first.click()
        page.wait_for_url("**/d/*", timeout=15000)
        page.wait_for_selector("section.error-panel, [data-testid=review-form], form[action$='/start']", timeout=90000)

    def test_preparation_failures_explain_cause(self):
        page = self.context()
        self._diagnose(page, self.site_base + "/forbidden")
        self.shot(page, "s1_403")
        panel = page.locator("section.error-panel").inner_text()
        self.assertIn("사이트 접근 차단", panel)
        self.assertIn("HTTP 403", panel)
        self.assertIn("사용성 문제로 판정하지 않았습니다", panel)
        self.assertNotIn("오류 상태를 반환했습니다", panel)  # 엔진 원문은 안 보인다
        self.assertEqual(page.locator("text=같은 주소로 다시 진단").count(), 0)  # 403은 다시 해도 같다
        page.locator("section.error-panel a:has-text('다른 주소 입력')").click()
        page.wait_for_url("**/diagnoses/new*")  # D-095: 다른 주소 입력은 새 진단 화면
        self.assertTrue(page.locator("input[name=url]").first.is_visible())  # 다음 행동: 다른 주소 입력
        self.assert_clean(page)

        self._diagnose(page, self.site_base + "/boom")
        self.shot(page, "s1_500")
        panel = page.locator("section.error-panel").inner_text()
        self.assertIn("사이트 오류 응답", panel)
        self.assertIn("HTTP 500", panel)
        self.assertEqual(page.locator("button:has-text('같은 주소로 다시 진단')").count(), 1)  # 일시적일 수 있어 다시 시도 가능
        self.assert_clean(page)

    # ── 2. 60초 챌린지 ──
    def _owner_with_public_diagnosis(self):
        owner = self.context()
        email = f"own{uuid.uuid4().hex[:8]}@example.com"
        owner.goto(self.app_url + "/auth/signup")
        owner.fill("#a-name", "만든이")
        owner.fill("#a-email", email)
        owner.fill("#a-pw", "password123")
        owner.locator("form.auth-form button[type=submit]").click()
        owner.wait_for_load_state()
        with contextlib.closing(platform_db.account_db(self.root)) as conn:
            uid = conn.execute("SELECT user_id FROM auth_identities WHERE subject = ?", (email,)).fetchone()[0]
        ws = platform_db.workspaces_for(self.root, uid)[0]["id"]
        store = diagnosis.DiagnosisStore(self.root)
        d = store.create("https://aws.amazon.com/", ws)  # AI 성공 기록(실제 실행)을 가진 완료 진단
        store.update(d["diagnosis_id"], lambda x: x.update(status="completed", tasks=[
            {"task_id": "T-001", "goal": "ec2를 해보고 싶다", "status": "done", "enabled": True, "path_run_id": RUN}]))
        did = d["diagnosis_id"]
        owner.goto(f"{self.app_url}/d/{did}/challenge")
        self.assertIn("private", owner.locator("[data-reason]").first.get_attribute("data-reason"))  # 공개 전엔 못 만듦(이유 표시)
        owner.goto(f"{self.app_url}/d/{did}")
        owner.check("[data-testid=pii-confirm]")
        owner.locator("[data-testid=publish-form] button[type=submit]").click()
        owner.wait_for_load_state()
        owner.locator("a:has-text('사람 vs AI 챌린지 만들기')").first.click()
        owner.wait_for_url(f"**/d/{did}/challenge")
        owner.locator("button:has-text('챌린지 만들기')").first.click()
        owner.wait_for_url("**/c/*")
        self.shot(owner, "s2_owner_created")
        return owner, did, owner.url.rstrip("/").rsplit("/", 1)[1]

    def _click_natural(self, page, x, y):
        """저장 화면(1280x800 원본) 좌표를 지금 보이는 이미지 크기로 바꿔 누른다(모바일 축소 포함)."""
        img = page.locator("[data-stage]")
        box = img.bounding_box()
        nat = page.evaluate("() => { const i = document.querySelector('[data-stage]'); return [i.naturalWidth, i.naturalHeight]; }")
        img.click(position={"x": x * box["width"] / nat[0], "y": y * box["height"] / nat[1]})

    def _play(self, guest, cid, label):
        guest.goto(self.app_url + "/challenges")
        guest.locator(f"a[href$='/c/{cid}']").first.click()
        guest.wait_for_url(f"**/c/{cid}")
        self.shot(guest, f"{label}_intro")
        # 작은 화면 안내: 모바일에서만 보인다(저장 화면이 1280px라 28% 크기로 줄어든다)
        self.assertEqual(guest.locator("[data-testid=small-screen-note]").is_visible(), label.endswith("mob"))
        guest.locator("[data-testid=consent-form] button[type=submit]").click()  # 동의 없이 시작 → 브라우저가 막는다
        self.assertIn(f"/c/{cid}", guest.url)
        self.assertNotIn("/play/", guest.url)
        guest.locator("input[name=consent]").check()
        guest.locator("[data-testid=consent-form] button[type=submit]").click()
        guest.wait_for_url("**/play/*")
        guest.wait_for_selector("[data-stage]:not([hidden])", timeout=15000)
        left = int(guest.locator("[data-left]").inner_text())
        time.sleep(1.2)
        self.assertLess(int(guest.locator("[data-left]").inner_text()), left + 1)  # 타이머가 흐른다
        self.shot(guest, f"{label}_play")
        pages = challenge.get(self.root, cid)["snapshot"]["pages"]
        go0 = pages[0]["go"]["box"]
        un = next(e["box"] for e in pages[0]["elements"] if e["id"] != pages[0]["go"]["id"] and e["box"][2] > 20
                  and e["box"][3] > 10 and abs((e["box"][0] + e["box"][2] / 2) - (go0[0] + go0[2] / 2)) > 30
                  and e["box"][1] + e["box"][3] < 800)
        self._click_natural(guest, un[0] + un[2] / 2, un[1] + un[3] / 2)
        # D-067: 경로 밖 선택은 '기록됐어요'로 안내한다(오답 처리 없음). 입력칸·검색이면 그 제한을 함께 알린다
        guest.wait_for_function("() => document.querySelector('[data-msg]').innerText.includes('기록됐어요')", timeout=5000)
        for pg in pages[:-1]:
            time.sleep(0.5)  # 사람 속도(초당 5회 제한 아래)
            x, y, w, h = pg["go"]["box"]
            self._click_natural(guest, x + w / 2, y + h / 2)
        guest.wait_for_url("**/a/*", timeout=10000)
        self.shot(guest, f"{label}_result")
        body = guest.locator("main").inner_text()
        self.assertIn("저장된 목적지 화면에 도달함", body)
        self.assertIn("판정 방식 다름", body)
        self.assert_clean(guest)
        result_url = guest.url
        guest.go_back()  # 끝난 플레이 화면으로 돌아가도 다시 플레이되거나 깨지지 않는다
        guest.wait_for_load_state()
        time.sleep(1.5)
        self.shot(guest, f"{label}_back")
        self.assertEqual(guest.js_errors, [])
        return result_url

    @unittest.skipUnless((DATA / "path_runs" / RUN).exists(), "실제 실행 기록이 필요합니다")
    def test_challenge_guest_play_desktop_and_mobile(self):
        owner, did, cid = self._owner_with_public_diagnosis()
        guest = self.context()
        self._play(guest, cid, "s2_desk")
        mobile = self.context(mobile=True)
        self._play(mobile, cid, "s2_mob")

        guest.goto(self.app_url + "/challenges/mine")
        self.assertEqual(guest.locator("main li").count(), 1)
        guest.locator("main li button:has-text('지우기')").click()
        guest.wait_for_load_state()
        self.assertEqual(guest.locator("main li").count(), 0)  # 바로 삭제

        owner.goto(f"{self.app_url}/d/{did}")
        owner.locator("[data-testid=withdraw]").click()
        owner.wait_for_load_state()
        guest.goto(f"{self.app_url}/c/{cid}")
        self.assertEqual(guest.locator("[data-testid=challenge-closed]").count(), 1)  # 공개 취소 → 챌린지 닫힘
        guest.goto(self.app_url + "/challenges")
        self.assertEqual(guest.locator(f"a[href$='/c/{cid}']").count(), 0)  # 목록에서도 빠짐
        self.assert_clean(guest)
