"""비로그인 방문자 분리(공개 배포): 브라우저 A의 진단은 브라우저 B에게 보이지 않는다.

진단 목록·리포트·상태 API·과제 화면·스크린샷·관찰 화면·프로젝트·쓰기 요청을 서버에서 막는지,
소유자가 없는 예전 기록이 숨는지, 공유 링크로만 읽기 전용으로 열리는지 본다.
작업(관찰·수행)은 돌리지 않는다: 기록 파일을 직접 만들어 접근만 검사한다.
"""

import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from src import access, diagnosis, web_app

PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 32


class _NoWorker:
    def __init__(self, root):
        self.engine = diagnosis.Engine(root)

    def submit(self, kind, diagnosis_id):
        pass

    def position(self, diagnosis_id):
        return 0

    def cancel_requested(self, diagnosis_id):
        return False

    def request_cancel(self, diagnosis_id):
        pass


class GuestIsolationTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="guest_iso_"))
        store = diagnosis.DiagnosisStore(self.root)
        self.patches = [
            patch.dict(os.environ, {"DETOUR_GUEST_ISOLATION": "on"}),
            patch("src.web_app.PROJECT_ROOT", self.root),
            patch("src.web_app._unsafe_url_reason", lambda url: None),
            patch("src.web_app._diag_runtime", lambda: (store, _NoWorker(self.root))),
        ]
        for p in self.patches:
            p.start()
        os.environ.pop("DETOUR_AUTH", None)
        self.store = store
        self.a = web_app.app.test_client()   # 브라우저 A
        self.b = web_app.app.test_client()   # 다른 컴퓨터의 브라우저 B

    def tearDown(self):
        for p in self.patches:
            p.stop()
        shutil.rmtree(self.root, ignore_errors=True)

    def post(self, client, path, **data):
        return client.post(path, data=data, headers={"Origin": "http://localhost"})

    def create_finished(self, client, url="https://example.com/") -> dict:
        """client가 진단을 만들고(실제 요청), 끝난 진단처럼 기록을 채운다(과제 1개, 실행 화면·관찰 화면 파일)."""
        r = self.post(client, "/diagnoses", url=url)
        self.assertEqual(r.status_code, 303, r.get_data(as_text=True)[:300])
        did = r.headers["Location"].rsplit("/", 1)[-1]
        obs, run = f"OBS{did[-6:]}", f"20261104T000000000000Z_{did[-6:]}aa"
        (self.root / "data" / "runs" / obs).mkdir(parents=True)
        (self.root / "data" / "runs" / obs / "screenshot.png").write_bytes(PNG)
        (self.root / "data" / "path_runs" / run).mkdir(parents=True)
        (self.root / "data" / "path_runs" / run / "final.png").write_bytes(PNG)

        def finish(d):
            d.update(status="completed", observation_run_id=obs, finished_at=diagnosis._now(),
                     tasks=[{"task_id": "T-001", "goal": "요금제를 찾는다", "original_goal": "요금제를 찾는다", "source": "discovery",
                             "enabled": True, "status": "done", "path_run_id": run}])
        self.store.update(did, finish)
        return {"id": did, "obs": obs, "run": run}

    def assert_hidden(self, client, rec):
        for path in (f"/d/{rec['id']}", f"/api/diagnoses/{rec['id']}", f"/d/{rec['id']}/t/T-001",
                     f"/screenshots/{rec['run']}/final.png", f"/observations/{rec['obs']}/screenshot.png"):
            self.assertEqual(client.get(path).status_code, 404, path)
        for action in ("start", "cancel", "resume", "share", "unshare", "task-set"):
            self.assertEqual(self.post(client, f"/d/{rec['id']}/{action}").status_code, 404, action)

    def test_a_and_b_see_only_their_own(self):
        rec_a = self.create_finished(self.a, "https://alpha.example/")
        rec_b = self.create_finished(self.b, "https://beta.example/")
        # 쿠키: 브라우저마다 다른 익명 공간, 자바스크립트에서 읽을 수 없다
        set_cookie = self.post(web_app.app.test_client(), "/diagnoses", url="https://x.example/").headers.get("Set-Cookie", "")
        self.assertIn(access.GUEST_COOKIE, set_cookie)
        self.assertIn("HttpOnly", set_cookie)
        ws = {d["diagnosis_id"]: d.get("workspace_id") for d in self.store.list()}
        self.assertTrue(ws[rec_a["id"]].startswith("ws_guest_"))
        self.assertNotEqual(ws[rec_a["id"]], ws[rec_b["id"]])

        # 목록: 홈·진단·프로젝트
        for client, mine, other in ((self.a, rec_a, rec_b), (self.b, rec_b, rec_a)):
            for page in ("/", "/diagnoses", "/projects"):
                html = client.get(page).get_data(as_text=True)
                host_mine = "alpha.example" if mine is rec_a else "beta.example"
                host_other = "beta.example" if mine is rec_a else "alpha.example"
                if page != "/projects":
                    self.assertIn(mine["id"], html, page)
                self.assertIn(host_mine, html, page)
                self.assertNotIn(other["id"], html, page)
                self.assertNotIn(host_other, html, page)
            # 자기 기록은 열린다
            self.assertEqual(client.get(f"/d/{mine['id']}").status_code, 200)
            self.assertEqual(client.get(f"/screenshots/{mine['run']}/final.png").status_code, 200)
            self.assertEqual(client.get(f"/observations/{mine['obs']}/screenshot.png").status_code, 200)
            # 남의 기록은 존재 자체를 숨긴다(목록·리포트·API·과제·스크린샷·쓰기 요청)
            self.assert_hidden(client, other)

        # 쿠키 없는 새 브라우저 C도 어느 쪽도 못 본다
        c = web_app.app.test_client()
        self.assert_hidden(c, rec_a)
        self.assert_hidden(c, rec_b)

    def test_records_without_owner_stay_private(self):
        """분리 전에 만든 기록(공간 없음)은 어떤 방문자에게도 보이지 않는다. 파일은 그대로 남는다."""
        legacy = self.create_finished(self.a, "https://legacy.example/")
        self.store.update(legacy["id"], lambda d: d.pop("workspace_id", None))
        for client in (self.a, self.b, web_app.app.test_client()):
            self.assertNotIn("legacy.example", client.get("/").get_data(as_text=True))
            self.assert_hidden(client, legacy)
        self.assertTrue((self.root / "data" / "diagnoses" / legacy["id"] / "diagnosis.json").exists())
        # 로컬 도구(분리 꺼짐)에서는 예전처럼 보인다
        with patch.dict(os.environ, {"DETOUR_GUEST_ISOLATION": "off"}):
            self.assertEqual(web_app.app.test_client().get(f"/d/{legacy['id']}").status_code, 200)

    def test_share_link_gives_read_only_access_until_revoked(self):
        rec = self.create_finished(self.a)
        self.assertIn('data-testid="share"', self.a.get(f"/d/{rec['id']}").get_data(as_text=True))  # 기본 비공개
        self.assert_hidden(self.b, rec)
        self.assertEqual(self.post(self.a, f"/d/{rec['id']}/share").status_code, 303)
        token = self.store.load(rec["id"])["share"]["token"]
        self.assertIn(f"/s/{token}", self.a.get(f"/d/{rec['id']}").get_data(as_text=True))

        self.assertEqual(self.b.get("/s/" + "x" * 40).status_code, 404)  # 틀린 토큰
        r = self.b.get(f"/s/{token}")
        self.assertEqual(r.status_code, 303)
        page = self.b.get(f"/d/{rec['id']}")
        self.assertEqual(page.status_code, 200)
        html = page.get_data(as_text=True)
        self.assertIn('data-testid="shared-view"', html)
        self.assertNotIn("<form", html.split('data-testid="diagnosis-body"')[1].split("</main>")[0])  # 읽기 전용: 폼 없음
        self.assertEqual(self.b.get(f"/screenshots/{rec['run']}/final.png").status_code, 200)
        self.assertEqual(self.b.get(f"/observations/{rec['obs']}/screenshot.png").status_code, 200)
        for action in ("resume", "cancel", "unshare", "share", "task-set"):  # 공유받은 사람은 바꿀 수 없다
            self.assertEqual(self.post(self.b, f"/d/{rec['id']}/{action}").status_code, 404, action)
        self.assertNotIn(rec["id"], self.b.get("/").get_data(as_text=True))  # 공유받아도 B의 목록에는 들어가지 않는다

        self.assertEqual(self.post(self.a, f"/d/{rec['id']}/unshare").status_code, 303)
        self.assertEqual(self.b.get(f"/d/{rec['id']}").status_code, 404)
        self.assertEqual(self.b.get(f"/s/{token}").status_code, 404)

    def test_writes_need_same_origin(self):
        r = self.a.post("/diagnoses", data={"url": "https://example.com/"})  # Origin·Referer 없음
        self.assertEqual(r.status_code, 403)
        self.assertEqual(self.store.list(), [])


if __name__ == "__main__":
    unittest.main()
