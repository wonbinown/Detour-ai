"""PLAT-06·10 데이터 제공·목적별 동의·검토·철회·사용 이력 (D-037)."""

import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from src import access, catalog, contributions, diagnosis, platform_db, web_app
from tests.test_motion import completed_diagnosis

KEY = "test-secret-key-0123456789"
H = {"Origin": "http://localhost"}
PW = "correct-horse-1"


class ContributionTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="ctb_"))
        self.addCleanup(shutil.rmtree, self.root, True)
        for p in (patch("src.web_app.PROJECT_ROOT", self.root),
                  patch.dict(os.environ, {"DETOUR_AUTH": "on", "DETOUR_SECRET_KEY": KEY, "DETOUR_PLATFORM_ADMINS": "admin@example.com"}),
                  patch.object(diagnosis.Worker, "submit", lambda *a, **k: None), patch("src.web_app._unsafe_url_reason", lambda u: None)):
            p.start()
            self.addCleanup(p.stop)
        self.addCleanup(setattr, web_app.app, "secret_key", web_app.app.secret_key)
        access.ensure_secret(web_app.app)
        self.owner = self.user("owner@example.com", "주인")
        self.admin = self.user("admin@example.com", "관리자")
        self.ws = self.session_ws(self.owner)
        # 주인 공간의 완료 진단(실제 실행 기록 PR1) + 승인된 사이트에 연결
        d = completed_diagnosis(self.root, {"T-001": ("PR1", "FAILURE", 2, "gpt-test")}, site="https://www.hanbit.example/?utm=secret")
        diagnosis.DiagnosisStore(self.root).update(d["diagnosis_id"], lambda x: x.update(workspace_id=self.ws))
        pr_path = self.root / "data" / "path_runs" / "PR1" / "path_result.json"  # 실행 주소를 사이트에 맞춘다(쿼리 포함)
        pr = json.loads(pr_path.read_text(encoding="utf-8"))
        pr["start_url"] = "https://www.hanbit.example/?utm=secret"
        for st in pr.get("steps") or []:
            st["url"] = "https://www.hanbit.example/page?token=abc#frag"
        pr_path.write_text(json.dumps(pr), encoding="utf-8")
        r = self.owner.post("/sites/suggest", data={"name": "대표 홈페이지", "category": "public", "origins": "https://www.hanbit.example"}, headers=H)
        self.site = r.headers["Location"].rsplit("/", 1)[-1]
        self.admin.post(f"/admin/sites/{self.site}/review", data={"decision": "approved"}, headers=H)
        self.owner.get("/projects")
        self.pid = platform_db.project_id_for("https://www.hanbit.example", self.ws)
        self.assertEqual(self.owner.post(f"/projects/{self.pid}/site-link", data={"site_id": self.site}, headers=H).status_code, 303)

    def user(self, email, name):
        c = web_app.app.test_client()
        self.assertEqual(c.post("/auth/signup", data={"email": email, "name": name, "password": PW}, headers=H).status_code, 303)
        return c

    def session_ws(self, c):
        with c.session_transaction() as s:
            return s["ws"]

    def submit(self, c, purposes=("aggregate", "review"), steps=True):
        data = {"run": "PR1", "purpose": list(purposes)}
        if steps:
            data["include_steps"] = "1"
        r = c.post("/contributions/new", data=data, headers=H)
        self.assertEqual(r.status_code, 303, r.data[:300])
        return r.headers["Location"].rsplit("/", 1)[-1]

    def test_derived_copy_and_full_lifecycle(self):
        page = self.owner.get("/runs/PR1").data.decode("utf-8")
        self.assertIn('data-testid="contribute-panel"', page)
        form = self.owner.get("/contributions/new?run=PR1").data.decode("utf-8")
        self.assertIn('data-testid="receiver-preview"', form)
        self.assertNotIn("utm=secret", form)  # 쿼리는 사본에 없다
        self.assertNotIn("token=abc", form)
        # 목적 없이 보내면 거절(기본 꺼짐)
        self.assertEqual(self.owner.post("/contributions/new", data={"run": "PR1", "include_steps": "1"}, headers=H).status_code, 400)
        cid = self.submit(self.owner)
        c = contributions.get(self.root, cid)
        self.assertEqual(c["status"], "review_pending")  # owner가 보냈으므로 소유자 승인 생략
        self.assertNotIn("screenshot", json.dumps(c["payload"]))
        self.assertEqual(c["payload"]["start_page"], "https://www.hanbit.example/")
        self.assertEqual(sorted(g["purpose"] for g in c["consents"]), ["aggregate", "review"])
        self.assertEqual(self.submit(self.owner), cid)  # 같은 실행·같은 대상 중복 제출은 같은 제공
        self.assertEqual(contributions.usable(self.root, "aggregate", site_id=self.site), [])  # 승인 전 반영 없음
        self.assertEqual(self.owner.post(f"/admin/contributions/{cid}/review", data={"decision": "approved"}, headers=H).status_code, 404)
        self.assertEqual(self.admin.post(f"/admin/contributions/{cid}/review", data={"decision": "approved"}, headers=H).status_code, 303)
        self.assertEqual([x["id"] for x in contributions.usable(self.root, "aggregate", site_id=self.site)], [cid])
        self.assertEqual(contributions.usable(self.root, "public_case", site_id=self.site), [])  # 동의하지 않은 목적
        contributions.record_use(self.root, cid, "site:" + self.site, "aggregate")
        detail = self.owner.get(f"/contributions/{cid}?confirm=withdraw").data.decode("utf-8")
        self.assertIn('data-testid="withdraw-confirm"', detail)
        self.assertIn("1곳에서 쓰였고", detail)
        self.assertEqual(self.owner.post(f"/contributions/{cid}/withdraw", headers=H).status_code, 303)
        self.assertEqual(contributions.usable(self.root, "aggregate", site_id=self.site), [])  # 철회 즉시 빠짐
        self.assertEqual(contributions.get(self.root, cid)["status"], "withdrawn")
        self.assertTrue((self.root / "data" / "path_runs" / "PR1" / "path_result.json").exists())  # 원본은 그대로

    def test_editor_needs_owner_approval_and_isolation(self):
        ed = self.user("ed@example.com", "편집")
        token = self.owner.post("/settings/members/invite", data={"email": "ed@example.com", "role": "editor"}, headers=H)
        link = token.data.decode("utf-8").split("/invite/")[1].split('"')[0]
        ed.post(f"/invite/{link}", headers=H)
        cid = self.submit(ed, purposes=("knowledge",))
        self.assertEqual(contributions.get(self.root, cid)["status"], "owner_pending")
        self.assertEqual(ed.post(f"/contributions/{cid}/approve", headers=H).status_code, 403)  # 편집자는 승인 못 함
        self.assertEqual(self.owner.post(f"/contributions/{cid}/approve", headers=H).status_code, 303)
        self.assertEqual(contributions.get(self.root, cid)["status"], "review_pending")
        stranger = self.user("x@example.com", "남")
        self.assertEqual(stranger.get(f"/contributions/{cid}").status_code, 404)
        self.assertEqual(stranger.get("/contributions/new?run=PR1").status_code, 404)
        self.assertNotIn(cid, stranger.get("/contributions").data.decode("utf-8"))
        self.assertEqual(self.admin.get(f"/contributions/{cid}").status_code, 200)  # 플랫폼 관리자는 검토용으로 본다

    def test_mock_and_unlinked_runs_cannot_be_contributed(self):
        self.owner.post(f"/projects/{self.pid}/site-link", data={"action": "unlink"}, headers=H)
        r = self.owner.post("/contributions/new", data={"run": "PR1", "purpose": ["aggregate"], "include_steps": "1"}, headers=H)
        self.assertEqual(r.status_code, 400)
        self.assertIn("사이트에 먼저 연결", r.data.decode("utf-8"))
        with self.assertRaises(contributions.ContributionError):
            mock_run = self.root / "data" / "path_runs" / "PR1" / "path_result.json"
            data = json.loads(mock_run.read_text(encoding="utf-8"))
            data["model"] = "fake-deterministic"
            mock_run.write_text(json.dumps(data), encoding="utf-8")
            contributions.derive(self.root, "PR1")

    def test_viewer_cannot_contribute(self):
        v = self.user("v@example.com", "보기")
        tok = self.owner.post("/settings/members/invite", data={"email": "v@example.com", "role": "viewer"}, headers=H)
        v.post("/invite/" + tok.data.decode("utf-8").split("/invite/")[1].split('"')[0], headers=H)
        r = v.post("/contributions/new", data={"run": "PR1", "purpose": ["aggregate"], "include_steps": "1"}, headers=H)
        self.assertEqual(r.status_code, 403)


if __name__ == "__main__":
    unittest.main()
