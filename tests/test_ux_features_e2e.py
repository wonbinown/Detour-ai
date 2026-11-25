"""D-059 사용성 분석 확장 E2E: 실제 Flask 서버 + 실제 Chromium + 내장 Postgres + fake LLM. 과금·외부 접속 없음.

실제 기록(AWS 진단: 첫 화면 관찰 + 'ec2를 해보고 싶다' 1회 실행)을 복사해 쓴다.
1. 빠른 UX 점검: 진단 화면에 근거 위치·개선 코드가 보이고, 항목을 고르면 그 근거 칸만 보인다. 모바일 넘침 없음.
2. 공유형 UX 대시보드: 공개 진단만 다른 사람이 연다. 공개 취소 → 없는 주소. 참여자 집계는 동의한 5명 이상일 때만.
3. 첫 클릭 테스트: 소유자가 정답 요소를 골라 만들기 → 방문자(데스크톱 정답·모바일 오답) → 결과(정답 위치는 끝난 뒤에만).
   플레이 화면에는 정답 정보가 없다. 내 플레이 기록에서 결과로 이어진다.
4. 화면 이미지 분석: PNG 업로드(메타데이터 제거·미리보기·결과·삭제), SVG·4MB 초과 거절, 이미지 미저장.
5. 과제 상세: 단계마다 실제 기록된 소요 시간과 누른 위치 표시.
"""
import contextlib
import shutil
import struct
import time
import uuid
import zlib
from pathlib import Path

import pytest

from src import challenge, diagnosis, first_click, image_ux, platform_db
from tests import test_user_scenarios_e2e as base
from tests.test_user_scenarios_e2e import DATA, RUN, setUpModule, tearDownModule  # noqa: F401

pytestmark = pytest.mark.skipif(not (DATA / "runs" / "20261031T065712691932Z_7e2865f9").exists(), reason="실제 관찰 기록이 필요합니다")
OBS = "20261031T065712691932Z_7e2865f9"  # aws.amazon.com 첫 화면


def png(w=320, h=240, text=b"Author\x00secret person"):
    def chunk(kind, body):
        return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body) & 0xFFFFFFFF)
    raw = b"".join(b"\x00" + b"".join(bytes([(x * 7) % 256, (y * 5) % 256, 90]) for x in range(w)) for y in range(h))
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0)) + chunk(b"tEXt", text)
            + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b""))


class UxFeaturesE2E(base.UserScenarioE2E):  # 모듈로 가져와 상속(기존 시나리오가 여기서 한 번 더 돌지 않게)
    test_preparation_failures_explain_cause = None  # 상속한 시나리오는 test_user_scenarios_e2e.py에서 돈다
    test_challenge_guest_play_desktop_and_mobile = None

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        shutil.copytree(DATA / "runs" / OBS, cls.root / "data" / "runs" / OBS)

    def _owner_public_aws(self):
        owner = self.context()
        email = f"ux{uuid.uuid4().hex[:8]}@example.com"
        owner.goto(self.app_url + "/auth/signup")
        owner.fill("#a-name", "사이트 담당자")
        owner.fill("#a-email", email)
        owner.fill("#a-pw", "password123")
        owner.locator("form.auth-form button[type=submit]").click()
        owner.wait_for_load_state()
        with contextlib.closing(platform_db.account_db(self.root)) as conn:
            uid = conn.execute("SELECT user_id FROM auth_identities WHERE subject = ?", (email,)).fetchone()[0]
        ws = platform_db.workspaces_for(self.root, uid)[0]["id"]
        store = diagnosis.DiagnosisStore(self.root)
        d = store.create("https://aws.amazon.com/ko/free/", ws)
        store.update(d["diagnosis_id"], lambda x: x.update(status="completed", observation_run_id=OBS, start_title="AWS 프리 티어", tasks=[
            {"task_id": "T-001", "goal": "무료 이용 조건과 요금이 발생하는 기준을 확인한다.", "status": "off", "enabled": False, "source": "discovery"},
            {"task_id": "U-001", "goal": "ec2를 해보고 싶다", "original_goal": "ec2를 해보고 싶다", "status": "done", "enabled": True,
             "source": "user", "path_run_id": RUN}]))
        did = d["diagnosis_id"]
        owner.goto(f"{self.app_url}/d/{did}")
        owner.check("[data-testid=pii-confirm]")
        owner.locator("[data-testid=publish-form] button[type=submit]").click()
        owner.wait_for_load_state()
        return owner, did

    def test_quick_ux_dashboard_and_task_evidence(self):
        owner, did = self._owner_public_aws()
        qx = owner.locator("[data-testid=quick-ux]")
        self.assertTrue(qx.is_visible())
        picks = qx.locator("[data-qx-pick]")
        self.assertGreaterEqual(picks.count(), 1)
        self.assertIn("관찰 기록", qx.inner_text())
        shown = [i for i in range(picks.count()) if picks.nth(i).get_attribute("data-noshow") is None]
        if shown:
            i = shown[-1]
            picks.nth(i).click()
            self.assertTrue(qx.locator(f"[data-qx-box='{i}']").first.is_visible())  # 고른 항목의 근거 위치만
            self.assertEqual(qx.locator("[data-qx-box]:visible").count(), qx.locator(f"[data-qx-box='{i}']").count())
        self.shot(owner, "u1_quick_ux")
        self.assert_clean(owner)

        owner.goto(f"{self.app_url}/d/{did}/t/U-001")  # 과제 상세: 단계 화면·누른 위치·소요 시간(실제 기록)
        body = owner.locator("main").inner_text()
        self.assertRegex(body, r"\d+\.\d초")
        self.assertGreaterEqual(owner.locator(".target-box").count(), 1)

        guest = self.context()
        r = guest.goto(f"{self.app_url}/d/{did}/dashboard")
        self.assertEqual(r.status, 200)
        self.assertIn("UX 대시보드", guest.locator("h1").inner_text())
        self.assertTrue(guest.locator("[data-testid=quick-ux]").is_visible())
        self.assertIn("아직 이 진단으로 만든 참여형 테스트가 없습니다", guest.locator("[data-testid=db-people]").inner_text())
        self.assertEqual(guest.locator("[data-share]").count(), 1)
        self.shot(guest, "u2_dashboard")
        self.assert_clean(guest)
        mob = self.context(mobile=True)
        mob.goto(f"{self.app_url}/d/{did}/dashboard")
        self.shot(mob, "u2_dashboard_mob")
        self.assert_clean(mob)

        owner.goto(f"{self.app_url}/d/{did}")
        owner.locator("[data-testid=withdraw]").click()
        owner.wait_for_load_state()
        self.assertEqual(guest.goto(f"{self.app_url}/d/{did}/dashboard").status, 404)  # 공개 취소 → 다른 사람에게 없는 주소
        self.assertEqual(owner.goto(f"{self.app_url}/d/{did}/dashboard").status, 200)  # 소유자는 비공개로 봄

    def _fc_play(self, page, cid, label, hit):
        page.goto(self.app_url + "/challenges")
        page.locator(f"[data-testid=first-click-list] a[href$='/fc/{cid}']").click()
        page.wait_for_url(f"**/fc/{cid}")
        page.locator("input[name=consent]").check()
        page.locator("input[name=share_stats]").check()
        page.locator("[data-testid=consent-form] button[type=submit]").click()
        page.wait_for_url("**/play/*")
        html = page.content()
        snap = challenge.get(self.root, cid)["snapshot"]
        for t in snap["targets"]:
            self.assertNotIn(str(t["box"][0]), html)  # 정답 위치는 플레이 화면에 없다
        page.wait_for_selector("[data-stage]:not([hidden])", timeout=15000)
        time.sleep(0.6)
        self.shot(page, f"{label}_play")
        img = page.locator("[data-stage]")
        box = img.bounding_box()
        if hit:
            x, y, w, h = snap["targets"][0]["box"]
            nx, ny = x + w / 2, y + h / 2
        else:
            nx, ny = 640, 790  # 첫 화면 아래쪽 빈 곳
        img.click(position={"x": nx * box["width"] / 1280, "y": ny * box["height"] / 800})
        page.wait_for_url("**/a/*", timeout=10000)
        page.wait_for_load_state("networkidle")
        time.sleep(1)  # 페이지 전환 효과가 끝난 뒤 찍는다
        self.shot(page, f"{label}_result")
        verdict = page.locator("[data-testid=fc-verdict]").inner_text()
        self.assertIn("정답 위치" if hit else "다른 곳", verdict)
        self.assertTrue(page.locator("[data-testid=fc-answer] .fc-target").first.is_visible())  # 끝난 뒤에만 정답 표시
        ib = page.locator("[data-testid=fc-answer] img").bounding_box()  # '나' 표시가 이미지 위 누른 곳에 정확히(설명글 높이에 밀리지 않게)
        mb = page.locator("[data-testid=fc-answer] .fc-me").bounding_box()
        self.assertLess(abs(mb["x"] + mb["width"] / 2 - (ib["x"] + nx / 1280 * ib["width"])), 3)
        self.assertLess(abs(mb["y"] + mb["height"] / 2 - (ib["y"] + ny / 800 * ib["height"])), 3)
        self.assert_clean(page)

    def test_first_click_create_play_and_stats(self):
        owner, did = self._owner_public_aws()
        owner.locator("[data-testid=first-click-link] a").click()
        owner.wait_for_url(f"**/d/{did}/first-click")
        owner.locator("label.cm-radio:has(input[value=U-001])").click()
        if owner.locator("input[name=target]:checked").count() == 0:
            owner.locator("input[name=target]").first.check()
        self.shot(owner, "u3_fc_new")
        owner.locator("[data-testid=fc-new-form] button[type=submit]").click()
        owner.wait_for_url("**/fc/*")
        cid = owner.url.rstrip("/").rsplit("/", 1)[1]
        self.assertEqual(challenge.get(self.root, cid)["mode"], first_click.MODE)
        self.assertEqual(owner.goto(f"{self.app_url}/c/{cid}").url.rstrip("/").rsplit("/", 2)[-2], "fc")  # 60초 챌린지 주소로 와도 첫 클릭으로

        self._fc_play(self.context(), cid, "u3_desk", hit=True)
        mob = self.context(mobile=True)
        self._fc_play(mob, cid, "u3_mob", hit=False)
        mob.goto(self.app_url + "/challenges/mine")
        mob.locator("main li a").first.click()
        mob.wait_for_load_state()
        self.assertIn("/fc/", mob.url)  # 내 기록 → 첫 클릭 결과

        guest = self.context()
        guest.goto(f"{self.app_url}/d/{did}/dashboard")
        self.assertIn("참여자 2명", guest.locator("[data-testid=db-not-enough]").inner_text())  # 5명 미만: 집계 비공개
        ch = challenge.get(self.root, cid)
        x, y, w, h = ch["snapshot"]["targets"][0]["box"]
        for i in range(3):  # 동의한 참여자 3명 더(서버 함수로)
            aid = first_click.start(self.root, ch, f"ws_stat_{i}", "first_time", True, {"share_stats": True})
            a = challenge.get_attempt(self.root, aid)
            first_click.record_click(self.root, ch, a, x + w / 2, y + h / 2, 1500 + i * 100)
        guest.goto(f"{self.app_url}/d/{did}/dashboard")
        people = guest.locator("[data-testid=db-people]").inner_text()
        self.assertIn("5명", people)
        self.assertIn("정답 위치 첫 클릭", people)
        self.assertEqual(guest.locator(".db-dot").count(), 5)
        self.shot(guest, "u3_dashboard_stats")
        self.assert_clean(guest)

    def test_image_analysis_upload_and_rejections(self):
        data = png()
        self.assertNotIn(b"tEXt", image_ux.strip_metadata(data, "image/png"))  # 메타데이터 제거
        page = self.context()
        page.goto(self.app_url + "/analyze/image")
        page.set_input_files("[data-file]", files=[{"name": "screen.png", "mimeType": "image/png", "buffer": data}])
        self.assertTrue(page.locator("[data-preview]").is_visible())  # 미리 보기
        page.fill("#ia-label", "테스트 화면")
        page.locator("input[name=consent]").check()
        self.shot(page, "u4_image_form")
        page.locator("[data-testid=image-form] button[type=submit]").click()
        page.wait_for_selector("[data-testid=image-summary]")
        self.assertIn("[FAKE]", page.locator("[data-testid=image-summary]").inner_text())
        self.assertTrue(page.locator(".qx-shot img").get_attribute("src").startswith("data:image/png;base64,"))
        self.assertIn("저장하지 않아", page.locator("main").inner_text())
        self.shot(page, "u4_image_result")
        self.assert_clean(page)
        page.goto(self.app_url + "/analyze/image")
        page.locator("main .ch-list a").first.click()
        page.wait_for_load_state()
        self.assertEqual(page.locator(".qx-shot").count(), 0)  # 나중에 열면 이미지 없음(저장 안 함)
        self.assertIn("[FAKE]", page.locator("main").inner_text())
        page.locator("button:has-text('결과 지우기')").click()
        page.wait_for_load_state()
        self.assertEqual(page.locator("main .ch-list a").count(), 0)

        svg = b'<svg xmlns="http://www.w3.org/2000/svg" width="400" height="400"><script>alert(1)</script></svg>'
        r = page.request.post(self.app_url + "/analyze/image", headers={"Origin": self.app_url},
                              multipart={"image": {"name": "x.svg", "mimeType": "image/svg+xml", "buffer": svg}, "consent": "yes"})
        self.assertEqual(r.status, 415)
        self.assertIn("PNG·JPEG·WebP", r.text())
        # 1MB가 넘는 정상 화면 이미지도 받는다(앱 전체 요청 상한 1MB에 걸려 거절되던 문제 회귀 방지)
        mid = png(1400, 1000, text=b"Comment\x00" + bytes(range(256)) * 4500)
        self.assertGreater(len(mid), 1024 * 1024)
        r = page.request.post(self.app_url + "/analyze/image", headers={"Origin": self.app_url},
                              multipart={"image": {"name": "mid.png", "mimeType": "image/png", "buffer": mid}, "consent": "yes"})
        self.assertEqual(r.status, 200)
        self.assertIn("[FAKE]", r.text())
        big = png() + b"\x00" * (image_ux.MAX_BYTES + 10)
        r = page.request.post(self.app_url + "/analyze/image", headers={"Origin": self.app_url},
                              multipart={"image": {"name": "big.png", "mimeType": "image/png", "buffer": big}, "consent": "yes"})
        self.assertEqual(r.status, 413)
        self.assertIn("4MB 이하", r.text())  # 크기를 넘으면 분석 화면에서 안내
        r = page.request.post(self.app_url + "/analyze/image", headers={"Origin": self.app_url},
                              multipart={"image": {"name": "s.png", "mimeType": "image/png", "buffer": data}})
        self.assertEqual(r.status, 400)  # 동의 없이 보내면 서버도 거절
        mob = self.context(mobile=True)
        mob.goto(self.app_url + "/analyze/image")
        self.shot(mob, "u4_image_form_mob")
        self.assert_clean(mob)

    def test_home_offers_three_ways(self):
        page = self.context()
        page.goto(self.app_url + "/")
        ways = page.locator("[data-testid=home-ways] a")
        # D-085: 주소 입력칸이 바로 위에 있고 챌린지 진입은 챌린지 구간에 있어, 진단 구간에는 추가 방법(이미지·기능 더하기)만 남는다
        self.assertEqual([ways.nth(i).get_attribute("data-way") for i in range(ways.count())], ["image", "lab"])
        self.assertEqual(page.locator("[data-testid=hero-make-hf]").count(), 1)  # D-083 내 화면으로 챌린지 만들기는 챌린지 구간에
        ways.nth(0).click()
        page.wait_for_url("**/analyze/image")
        self.assert_clean(page)
        mob = self.context(mobile=True)  # 휴대폰 폭에서도 첫 화면이 넘치지 않는다(시작 방법 목록이 부모를 밀던 문제 회귀 방지)
        mob.goto(self.app_url + "/")
        self.assertEqual(mob.locator("[data-testid=home-ways] a").count(), 2)
        self.assert_clean(mob)

    def test_url_flow_finds_quick_check_then_precise_run(self):
        """주소로 진단 → 과제 검토 화면 위쪽에서 자동 점검을 발견 → 결과로 이동 → AI 정밀 진단 시작 버튼이 그대로 있다. 375px 넘침 없음."""
        for mobile in (False, True):
            page = self.context(mobile=mobile)
            self._diagnose(page, self.site_base + "/index.html")
            jump = page.locator("[data-testid=quick-check-jump]")
            self.assertTrue(jump.is_visible())
            self.assertIn("첫 화면 점검", jump.inner_text())  # D-074: 과제 검토의 두 번째 보기(탭)
            jump.locator("a").click()
            page.wait_for_timeout(300)
            self.assertTrue(page.locator("#quick-check").is_visible())
            self.assertIn("추가 비용 없음", page.locator("#quick-check").inner_text())
            self.assertEqual(page.locator("form#task-review button[type=submit]").count() >= 1, True)  # 정밀 진단으로 이어 가기
            self.shot(page, "u5_review_" + ("mob" if mobile else "desk"))
            self.assert_clean(page)

    def test_image_limits_cannot_be_bypassed_and_responses_stay_small(self):
        """리뷰 H-2: 쿠키 없이 보내 매번 새 방문자가 되거나, 동시에 보내 하루 한도를 넘지 못한다. M-1: 큰 이미지 결과 응답은 4.5MB 아래."""
        import threading
        import urllib.error
        import urllib.request
        data = png()
        boundary = "----detourtest"
        body = (f"--{boundary}\r\nContent-Disposition: form-data; name=\"consent\"\r\n\r\nyes\r\n"
                f"--{boundary}\r\nContent-Disposition: form-data; name=\"image\"; filename=\"s.png\"\r\nContent-Type: image/png\r\n\r\n").encode() \
            + data + f"\r\n--{boundary}--\r\n".encode()
        def post(cookie=None):
            h = {"Content-Type": f"multipart/form-data; boundary={boundary}", "Origin": self.app_url}
            if cookie:
                h["Cookie"] = cookie
            try:
                with urllib.request.urlopen(urllib.request.Request(self.app_url + "/analyze/image", data=body, method="POST", headers=h)) as r:
                    return r.status
            except urllib.error.HTTPError as e:
                return e.code
        self.assertEqual(post(), 403)  # 쿠키 없는 요청은 분석하지 않는다

        page = self.context()
        page.goto(self.app_url + "/analyze/image")  # 쿠키를 받는다
        cookie = "; ".join(f"{c['name']}={c['value']}" for c in page.context.cookies())
        codes = []
        ts = [threading.Thread(target=lambda: codes.append(post(cookie))) for _ in range(image_ux.DAILY_LIMIT + 5)]
        [t.start() for t in ts]
        [t.join() for t in ts]
        self.assertEqual(codes.count(200), image_ux.DAILY_LIMIT)  # 동시에 보내도 하루 한도만큼만
        self.assertEqual(codes.count(429), 5)

        import os as _os
        w, h = 1100, 800  # 무작위 화소: 압축되지 않아 메타데이터를 지워도 큰 화면 이미지
        raw = b"".join(b"\x00" + _os.urandom(w * 3) for _ in range(h))

        def chunk(kind, data):
            return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)
        big = (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0))
               + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b""))
        self.assertGreater(len(image_ux.strip_metadata(big, "image/png")), image_ux.PREVIEW_MAX)
        self.assertLess(len(big), image_ux.MAX_BYTES)
        other = self.context()
        other.goto(self.app_url + "/analyze/image")
        r = other.request.post(self.app_url + "/analyze/image", headers={"Origin": self.app_url},
                               multipart={"image": {"name": "big.png", "mimeType": "image/png", "buffer": big}, "consent": "yes"})
        self.assertEqual(r.status, 200)
        self.assertLess(len(r.body()), 4_500_000)  # Vercel 응답 한도 안
        self.assertNotIn("data:image/png;base64,", r.text())  # 큰 이미지는 미리보기 생략
