"""PLAT-01 계정·작업 공간·역할·로컬 기록 연결 — docs/product/specs/PLAT-01-auth-workspaces.md AC-1~AC-10 (D-034).
로그인 모드는 환경 변수로 켠다. 진단 준비(관찰)는 외부 접속이므로 작업 스레드 제출을 막고 파일만 본다."""

import contextlib
import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from src import access, diagnosis, platform_db, web_app
from tests.test_motion import completed_diagnosis

KEY = "test-secret-key-0123456789"
ORIGIN = {"Origin": "http://localhost"}


def store_visibility(root, did):
    return (diagnosis.DiagnosisStore(root).load(did) or {}).get("visibility")


class AuthTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="auth_"))
        self.addCleanup(shutil.rmtree, self.root, True)
        for p in (patch("src.web_app.PROJECT_ROOT", self.root),
                  patch.dict(os.environ, {"DETOUR_AUTH": "on", "DETOUR_SECRET_KEY": KEY, "DETOUR_LOCAL_OPERATORS": "op@example.com"}),
                  patch.object(diagnosis.Worker, "submit", lambda *a, **k: None),
                  patch("src.web_app._unsafe_url_reason", lambda url: None)):  # 테스트 주소는 DNS 조회를 하지 않는다
            p.start()
            self.addCleanup(p.stop)
        self.addCleanup(setattr, web_app.app, "secret_key", web_app.app.secret_key)
        access.ensure_secret(web_app.app)  # 실제 시작(main·모듈 로드)과 같은 경로로 키를 정한다
        # 로그인 모드 이전에 이 컴퓨터에서 만든 기록(‘이 컴퓨터’ 공간)
        self.local = completed_diagnosis(self.root, {"T-001": ("PL1", "SUCCESS", 1, None)}, site="https://local.example/")

    def client(self):
        return web_app.app.test_client()

    def signup(self, c, email, name="사람", password="correct-horse-1"):
        return c.post("/auth/signup", data={"email": email, "name": name, "password": password}, headers=ORIGIN)

    def new_diag(self, c, url="https://mine.example/"):
        r = c.post("/diagnoses", data={"url": url}, headers=ORIGIN)
        self.assertEqual(r.status_code, 303, r.data[:300])
        return r.headers["Location"].rsplit("/", 1)[-1]

    # AC-1
    def test_auth_off_keeps_local_mode(self):
        with patch.dict(os.environ, {"DETOUR_AUTH": "off"}):
            c = self.client()
            self.assertEqual(c.get("/").status_code, 200)
            self.assertEqual(c.get(f"/d/{self.local['diagnosis_id']}").status_code, 200)
            self.assertEqual(c.get("/auth/login").status_code, 404)
            self.assertIn("이 컴퓨터", c.get("/runs").data.decode("utf-8"))

    # AC-2
    def test_signup_hashes_password_and_login(self):
        c = self.client()
        self.assertEqual(self.signup(c, "A@Example.com").status_code, 303)
        with contextlib.closing(platform_db.connect(self.root)) as conn:
            h = conn.execute("SELECT password_hash FROM auth_identities WHERE subject = 'a@example.com'").fetchone()[0]
            events = [r[0] for r in conn.execute("SELECT action FROM audit_events")]
        self.assertTrue(h.startswith("scrypt:"), h[:20])
        self.assertNotIn("correct-horse-1", h)
        self.assertIn("signup", events)
        c.post("/auth/logout", headers=ORIGIN)
        bad = c.post("/auth/login", data={"email": "a@example.com", "password": "wrong-password"}, headers=ORIGIN)
        nobody = c.post("/auth/login", data={"email": "nobody@example.com", "password": "wrong-password"}, headers=ORIGIN)
        self.assertEqual(bad.status_code, 401)
        msg = "이메일 또는 비밀번호가 맞지 않습니다."
        self.assertIn(msg, bad.data.decode("utf-8"))
        self.assertIn(msg, nobody.data.decode("utf-8"))  # 어느 쪽이 틀렸는지 알리지 않는다
        ok = c.post("/auth/login", data={"email": "a@example.com", "password": "correct-horse-1", "next": "/runs"}, headers=ORIGIN)
        self.assertEqual((ok.status_code, ok.headers["Location"]), (303, "/runs"))
        evil = c.post("/auth/login", data={"email": "a@example.com", "password": "correct-horse-1", "next": "//evil.example/x"}, headers=ORIGIN)
        self.assertEqual(evil.headers["Location"], "/")  # 외부 주소로 보내지 않는다
        self.assertEqual(self.signup(c, "a@example.com").status_code, 400)  # 중복 가입
        self.assertIn("10자 이상", self.signup(self.client(), "b@example.com", password="short").data.decode("utf-8"))

    # AC-3 (D-041: 홈·공개 사이트는 로그인 없이 연다 — tests/test_guest_access.py. D-042: '방법과 한계' 화면 없음)
    def test_gate_redirects_to_login(self):
        c = self.client()
        self.assertEqual(c.get("/").status_code, 200)
        self.assertNotIn("local.example", c.get("/").data.decode("utf-8"))
        for path in ("/runs", "/projects", f"/d/{self.local['diagnosis_id']}"):
            r = c.get(path)
            self.assertEqual(r.status_code, 302, path)
            self.assertIn("/auth/login", r.headers["Location"])
        self.assertEqual(c.get("/auth/login").status_code, 200)
        self.assertEqual(c.get("/auth/signup").status_code, 200)
        about = c.get("/about")  # D-042의 '방법과 한계'는 없앴고, D-072의 서비스 소개는 로그인 없이 연다
        self.assertEqual(about.status_code, 200)
        self.assertNotIn("방법과 한계", about.data.decode("utf-8"))
        self.assertEqual(c.get("/static/ac.css").status_code, 200)
        self.assertEqual(c.post("/analyze", data={}, headers=ORIGIN).status_code, 404)  # 예전 경로는 닫힘

    # AC-4
    def test_other_workspace_is_invisible(self):
        a, b = self.client(), self.client()
        self.signup(a, "a@example.com", "가")
        self.signup(b, "b@example.com", "나")
        did = self.new_diag(a)
        self.assertEqual(a.get(f"/d/{did}").status_code, 200)
        self.assertEqual(b.get(f"/d/{did}").status_code, 404)
        self.assertNotIn(did, b.get("/").data.decode("utf-8"))
        # A 공간의 완료 진단(실행 기록·스크린샷·관찰 화면·프로젝트)
        d = json.loads((self.root / "data" / "diagnoses" / did / "diagnosis.json").read_text(encoding="utf-8"))
        ws_a = d["workspace_id"]
        done = completed_diagnosis(self.root, {"T-001": ("PA1", "FAILURE", 1, None)}, site="https://mine.example/")

        def own(x):
            x["workspace_id"] = ws_a
            x["observation_run_id"] = "OBS_A1"
        diagnosis.DiagnosisStore(self.root).update(done["diagnosis_id"], own)
        (self.root / "data" / "runs" / "OBS_A1").mkdir(parents=True)
        (self.root / "data" / "runs" / "OBS_A1" / "screenshot.png").write_bytes(b"\x89PNG\r\n\x1a\n")
        self.assertEqual(a.get("/runs/PA1").status_code, 200)
        for path in ("/runs/PA1", "/screenshots/PA1/step_001.png", "/observations/OBS_A1/screenshot.png",
                     f"/d/{done['diagnosis_id']}/t/T-001"):
            self.assertEqual(b.get(path).status_code, 404, path)
        self.assertNotIn("PA1", b.get("/runs").data.decode("utf-8"))
        pid = platform_db.project_id_for("https://mine.example", ws_a)
        self.assertEqual(a.get(f"/projects/{pid}").status_code, 200)
        self.assertEqual(b.get(f"/projects/{pid}").status_code, 404)
        self.assertNotIn(pid, b.get("/projects").data.decode("utf-8"))
        # 과제 세트: A가 만든 세트는 B에게 없다
        r = a.post(f"/d/{done['diagnosis_id']}/task-set", headers=ORIGIN)
        self.assertEqual(r.status_code, 303)
        set_path = r.headers["Location"].split("?")[0]
        self.assertEqual(a.get(set_path).status_code, 200)
        self.assertEqual(b.get(set_path).status_code, 404)
        self.assertEqual(b.post(set_path + "/run", headers=ORIGIN).status_code, 404)
        self.assertEqual(b.post("/runs/PA1/reviews", data={"choice": "agree"}, headers=ORIGIN).status_code, 404)

    # AC-5
    def test_first_user_gets_no_local_records(self):
        c = self.client()
        self.signup(c, "first@example.com")
        self.assertEqual(c.get(f"/d/{self.local['diagnosis_id']}").status_code, 404)
        self.assertNotIn("local.example", c.get("/projects").data.decode("utf-8"))
        self.assertNotIn("PL1", c.get("/runs").data.decode("utf-8"))
        self.assertEqual(c.get("/runs/PL1").status_code, 404)

    # AC-6
    def test_local_records_link_by_operator_only(self):
        user, op = self.client(), self.client()
        self.signup(user, "user@example.com")
        self.assertEqual(user.get("/settings/local-records").status_code, 404)
        self.assertEqual(user.post("/settings/local-records", headers=ORIGIN).status_code, 404)
        self.signup(op, "op@example.com", "운영자")
        page = op.get("/settings/local-records").data.decode("utf-8")
        self.assertIn('data-testid="local-preview"', page)
        self.assertEqual(op.get(f"/d/{self.local['diagnosis_id']}").status_code, 404)  # 연결 전
        self.assertEqual(op.post("/settings/local-records", headers=ORIGIN).status_code, 303)
        self.assertEqual(op.get(f"/d/{self.local['diagnosis_id']}").status_code, 200)  # 같은 ID 그대로
        self.assertEqual(op.get("/runs/PL1").status_code, 200)
        self.assertEqual(op.get(f"/projects/{platform_db.project_id_for('https://local.example')}").status_code, 200)
        saved = json.loads((self.root / "data" / "diagnoses" / self.local["diagnosis_id"] / "diagnosis.json").read_text(encoding="utf-8"))
        self.assertNotIn("workspace_id", saved)  # 원본 파일은 바뀌지 않는다
        self.assertEqual(user.get(f"/d/{self.local['diagnosis_id']}").status_code, 404)  # 다른 사람은 여전히 못 본다

    # AC-7
    def test_viewer_cannot_write(self):
        owner, viewer = self.client(), self.client()
        made = platform_db.create_account(self.root, "owner@example.com", "correct-horse-1", "주인")
        v = platform_db.create_account(self.root, "viewer@example.com", "correct-horse-1", "보는 사람")
        with contextlib.closing(platform_db.connect(self.root)) as conn:
            conn.execute("INSERT INTO memberships VALUES (?, ?, 'viewer')", (made["workspace_id"], v["user_id"]))
            conn.commit()
        owner.post("/auth/login", data={"email": "owner@example.com", "password": "correct-horse-1"}, headers=ORIGIN)
        did = self.new_diag(owner)
        viewer.post("/auth/login", data={"email": "viewer@example.com", "password": "correct-horse-1"}, headers=ORIGIN)
        self.assertEqual(viewer.post("/workspaces/switch", data={"workspace_id": made["workspace_id"]}, headers=ORIGIN).status_code, 303)
        self.assertEqual(viewer.get(f"/d/{did}").status_code, 200)  # 읽기는 된다
        for path, data in (("/diagnoses", {"url": "https://x.example/"}), (f"/d/{did}/start", {}), (f"/d/{did}/resume", {}),
                           (f"/d/{did}/task-set", {}),
                           # gstack 감사 H-3: 공개·공개 취소·멈춤·챌린지·문제 상태도 viewer에게 막는다
                           (f"/d/{did}/cancel", {}), (f"/d/{did}/publish", {"pii_confirmed": "yes"}), (f"/d/{did}/withdraw", {}),
                           (f"/d/{did}/challenge", {"task_id": "T-001"}), (f"/d/{did}/issues", {"task_id": "T-001", "status": "fixing"})):
            self.assertEqual(viewer.post(path, data=data, headers=ORIGIN).status_code, 403, path)
        self.assertIsNone(store_visibility(self.root, did))  # 공개되지 않았다
        self.assertNotIn('href="/#new">새 진단', viewer.get("/runs").data.decode("utf-8"))

    # AC-8
    def test_cross_origin_post_rejected(self):
        c = self.client()
        self.signup(c, "a@example.com")
        self.assertEqual(c.post("/diagnoses", data={"url": "https://x.example/"}, headers={"Origin": "https://evil.example"}).status_code, 403)
        self.assertEqual(c.post("/diagnoses", data={"url": "https://x.example/"}).status_code, 403)  # 출처 정보 없음
        self.assertEqual(c.post("/diagnoses", data={"url": "https://x.example/"},
                                headers={"Referer": "http://localhost/projects"}).status_code, 303)

    # AC-9
    def test_switch_requires_membership(self):
        a, b = self.client(), self.client()
        self.signup(a, "a@example.com")
        self.signup(b, "b@example.com")
        ws_b = platform_db.workspaces_for(self.root, platform_db.authenticate(self.root, "b@example.com", "correct-horse-1"))[0]["id"]
        self.assertEqual(a.post("/workspaces/switch", data={"workspace_id": ws_b}, headers=ORIGIN).status_code, 403)
        did = self.new_diag(a)
        d = json.loads((self.root / "data" / "diagnoses" / did / "diagnosis.json").read_text(encoding="utf-8"))
        self.assertNotEqual(d["workspace_id"], ws_b)

    # AC-10
    def test_auth_requires_secret(self):
        with patch.dict(os.environ, {"DETOUR_SECRET_KEY": ""}):
            with self.assertRaises(RuntimeError):
                access.ensure_secret(web_app.app)
        with patch.dict(os.environ, {"DETOUR_AUTH": "off", "DETOUR_SECRET_KEY": ""}):
            access.ensure_secret(web_app.app)  # 꺼져 있으면 키가 필요 없다


if __name__ == "__main__":
    unittest.main()
