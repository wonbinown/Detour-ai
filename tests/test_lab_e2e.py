"""LAB-01(D-063) 이 사이트에 기능 하나 더하기 E2E: 실제 Flask + Chromium + 내장 Postgres + 로컬 fixture 사이트 + fake LLM.
주소 입력 → 대표 과제 자동 수행 → 제안 두 개(근거 F·R, 가설 구분) → 필터·미션·예약 데모 → 공유(비로그인 체험·투표·다른 안·내 사이트에도)
→ 공유 취소. 불완전한 모델 응답·관찰 기록 없음·375px 화면도. 과금 없음."""
import contextlib
import json
import uuid
from unittest.mock import patch

import pytest

from src import diagnosis, feature_lab, platform_db
from tests import test_user_scenarios_e2e as base
from tests.test_user_scenarios_e2e import setUpModule, tearDownModule  # noqa: F401

pytestmark = pytest.mark.unit


class LabE2E(base.UserScenarioE2E):
    test_preparation_failures_explain_cause = None
    test_challenge_guest_play_desktop_and_mobile = None

    def _owner(self):
        page = self.context()
        email = f"lab{uuid.uuid4().hex[:8]}@example.com"
        page.goto(self.app_url + "/auth/signup")
        page.fill("#a-name", "기획자")
        page.fill("#a-email", email)
        page.fill("#a-pw", "password123")
        page.locator("form.auth-form button[type=submit]").click()
        page.wait_for_load_state()
        return page

    def test_url_to_ideas_demo_share_and_apply(self):
        owner = self._owner()
        owner.goto(self.app_url + "/diagnoses/new")  # D-095: 입력칸·실험실 진입은 새 진단 화면. 로그인한 사람의 진단 화면에서(홈 시작 방법은 비로그인 첫 화면)
        owner.locator("[data-testid=lab-entry] a").click()
        owner.wait_for_url("**/lab")
        owner.fill("#lab-url", self.site_base + "/index.html")
        owner.locator("[data-testid=lab-form] button[type=submit]").click()
        owner.wait_for_url("**/d/*", timeout=15000)
        owner.wait_for_selector("[data-testid=lab-auto]", timeout=90000)  # 과제 후보가 나오면 대표 과제 1개 자동 수행
        owner.wait_for_selector("[data-testid=lab-cta]", timeout=120000)  # 수행이 끝나면 제안으로
        did = owner.url.rstrip("/").split("/d/")[1].split("/")[0].split("#")[0]
        rec = diagnosis.DiagnosisStore(self.root).load(did)
        self.assertTrue(rec.get("lab"))
        self.assertEqual(sum(1 for t in rec["tasks"] if t.get("path_run_id")), 1)  # 대표 과제 하나만 수행
        owner.locator("[data-testid=lab-cta] a").click()
        owner.wait_for_url(f"**/d/{did}/lab")
        self.assertIn("관찰 사실", owner.locator("main").inner_text())
        owner.locator("[data-testid=lab-generate] button").click()
        owner.wait_for_selector("[data-testid=lab-ideas]")
        self.assertEqual(owner.locator(".lab-idea").count(), 2)
        self.assertGreaterEqual(owner.locator(".lab-idea .lab-ref").count(), 2)  # 근거 번호
        self.shot(owner, "lab1_ideas")
        self.assert_clean(owner)

        owner.locator("[data-testid=lab-try-practical]").click()  # 필터형: 조건에 따라 목록이 바뀐다
        owner.wait_for_selector("[data-testid=lab-stage][data-template=filter]")
        total = owner.locator(".lab-item").count()
        owner.locator(".lab-chip").first.click()
        self.assertLess(owner.locator(".lab-item").count(), total)
        self.assertIn("가상 데이터", owner.locator("[data-testid=lab-sim]").inner_text())
        self.shot(owner, "lab2_filter")
        owner.locator("[data-testid=lab-other]").click()  # 미션형: 저장된 첫 화면에서 정답 요소 누르기
        owner.wait_for_selector("[data-testid=lab-stage][data-template=mission]")
        lab = feature_lab.latest(self.root, did)
        mission = next(i for i in lab["data"]["result"]["ideas"] if i["template"] == "mission")
        img = owner.locator("[data-mission-img]")
        img.wait_for()
        owner.wait_for_function("() => document.querySelector('[data-mission-img]').complete")
        b, x, y, w, h = img.bounding_box(), *mission["demo"]["target"]["box"]
        img.click(position={"x": (x + w / 2) * b["width"] / 1280, "y": (y + h / 2) * b["height"] / 800})
        self.assertIn("찾았습니다", owner.locator("[data-mission-result]").inner_text())

        owner.goto(f"{self.app_url}/d/{did}/lab")
        owner.locator("[data-testid=lab-share] input[name=with_shot]").check()
        owner.locator("[data-testid=lab-share-on]").click()
        owner.wait_for_selector("[data-testid=lab-share-url]")
        url = owner.locator("[data-testid=lab-share-url]").inner_text().strip()

        for mobile in (False, True):  # 공유받은 사람: 로그인 없이 데모부터
            g = self.context(mobile=mobile)
            g.goto(url)
            g.wait_for_selector("[data-testid=lab-stage]")
            self.assertNotIn("관찰 사실 ", g.locator("main").inner_text().split("원래 사이트")[0])  # 리포트·관찰 원본 없이 데모부터
            g.locator("[data-testid=lab-vote] [data-choice=playful]").click()
            g.wait_for_function("() => document.querySelector('[data-vote-msg]').textContent.includes('고맙습니다')")
            self.shot(g, "lab3_shared_" + ("mob" if mobile else "desk"))
            self.assert_clean(g)
            g.locator("[data-testid=lab-other]").click()
            g.wait_for_selector("[data-testid=lab-stage]")
            self.assert_clean(g)
        self.assertEqual(feature_lab.votes(self.root, lab["id"])["playful"], 2)
        g.locator("[data-testid=lab-apply]").click()  # 내 사이트에도 적용해보기 → 아이디어 목적을 들고 URL 입력으로
        g.wait_for_url("**/lab?*")
        self.assertIn("가져온 아이디어", g.locator("[data-testid=lab-seed]").inner_text())
        self.assertEqual(g.locator("#lab-url").count(), 1)

        owner.goto(f"{self.app_url}/d/{did}/lab")
        owner.locator("[data-testid=lab-unshare]").click()
        owner.wait_for_load_state()
        self.assertEqual(self.context().goto(url).status, 404)  # 공유 취소 → 열 수 없다

    def test_booking_demo_reaches_confirmation(self):
        owner = self._owner()
        with contextlib.closing(platform_db.account_db(self.root)) as conn:
            uid = conn.execute("SELECT id FROM users ORDER BY created_at DESC LIMIT 1").fetchone()[0]
        ws = platform_db.workspaces_for(self.root, uid)[0]["id"]
        store = diagnosis.DiagnosisStore(self.root)
        d = store.create("https://bakery.example/", ws)
        store.update(d["diagnosis_id"], lambda x: x.update(status="completed", tasks=[]))
        ev = {"site": "bakery.example", "url": "https://bakery.example/", "observed": True, "shot": False,
              "facts": [{"id": "F1", "kind": "link", "text": "오늘의 빵"}], "elements": [], "run": None, "tasks": []}
        raw = {"ideas": [{"slot": "practical", "title": "오늘 픽업할 빵 고르기", "one_liner": "픽업 예약", "user_can": ["빵·시간 선택"],
                          "attach_screen": "첫 화면 ‘오늘의 빵’ 옆", "attach_evidence": ["F1"], "why": [{"text": "오늘의 빵 메뉴가 있다", "evidence": ["F1"]}],
                          "hypotheses": ["대기 줄이 줄 수 있다"], "template": "booking",
                          "demo": {"booking": {"items": [{"name": "소금빵", "desc": "버터", "price_text": "3,000원"},
                                                         {"name": "식빵", "desc": "우유", "price_text": "5,000원"}],
                                               "slots": ["오늘 14:00", "오늘 16:00", "오늘 18:00"], "qty_max": 3, "confirm_note": "가게에서 결제"}}}]}
        result = feature_lab.clean_result(raw, ev)
        self.assertEqual(result["status"], "partial")  # 한 안만 통과(부분 결과)
        sid = "lab_bk" + uuid.uuid4().hex[:6]
        with feature_lab._db(self.root) as conn:
            conn.execute("INSERT INTO lab_sets (id, diagnosis_id, owner, created_at, status, engine, data) VALUES (?, ?, ?, ?, ?, ?, ?)",
                         (sid, d["diagnosis_id"], "u:" + uid, feature_lab._now(), result["status"], "test",
                          json.dumps({"evidence": ev, "result": result, "seed": None, "site": "bakery.example"}, ensure_ascii=False)))
            conn.commit()
        for mobile in (False, True):
            p = owner if not mobile else self.context(mobile=True)
            if mobile:
                p.goto(self.app_url + "/auth/login")
                continue  # 소유자 전용 화면이라 모바일은 같은 세션으로 아래에서 폭만 바꿔 확인
            p.goto(f"{self.app_url}/lab/{sid}/demo/practical")
            p.locator("[data-booking-items] .lab-card").nth(1).click()
            p.locator("[data-slots] .lab-chip").nth(2).click()
            p.locator("[data-qty='1']").click()
            p.locator("[data-next]").click()
            confirm = p.locator("[data-confirm]").inner_text()
            self.assertIn("식빵", confirm)
            self.assertIn("오늘 18:00", confirm)
            self.assertIn("2", confirm)
            p.locator("[data-done]").click()
            self.assertIn("시뮬레이션", p.locator("[data-done-msg]").inner_text())
            self.shot(p, "lab4_booking")
            p.set_viewport_size({"width": 375, "height": 800})
            p.reload()
            self.assert_clean(p)

    def test_incomplete_model_reply_and_missing_observation(self):
        owner = self._owner()
        with contextlib.closing(platform_db.account_db(self.root)) as conn:
            uid = conn.execute("SELECT id FROM users ORDER BY created_at DESC LIMIT 1").fetchone()[0]
        ws = platform_db.workspaces_for(self.root, uid)[0]["id"]
        store = diagnosis.DiagnosisStore(self.root)
        d = store.create("https://blocked.example/", ws)
        store.update(d["diagnosis_id"], lambda x: x.update(status="failed", tasks=[]))
        owner.goto(f"{self.app_url}/d/{d['diagnosis_id']}/lab")
        self.assertTrue(owner.locator("[data-testid=lab-no-evidence]").is_visible())  # 열지 못한 사이트는 그대로 표시
        ev = {"facts": [{"id": "F1", "kind": "link", "text": "강좌"}], "elements": [{"fid": "F1", "text": "강좌", "box": [1, 1, 50, 20]}], "run": None}
        broken = {"ideas": [{"slot": "practical", "template": "filter", "title": "x", "why": [{"text": "근거 없음", "evidence": ["F99"]}],
                             "demo": {"filter": {"facets": [], "items": []}}},
                            {"slot": "playful", "template": "mission", "title": "y", "why": [{"text": "있음", "evidence": ["F1"]}],
                             "demo": {"mission": {"prompt": "찾기", "target_text": "없는 버튼"}}}, "garbage"]}
        self.assertEqual(feature_lab.clean_result(broken, ev), {"status": "failed", "ideas": []})  # 근거 없는 안·정답이 관찰에 없는 미션은 버린다
