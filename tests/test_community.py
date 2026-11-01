"""PLAT-05·07·08·09 공동 연구·공동 검수·사이트 공동 결과·과제 가져오기 (D-038)."""

import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from src import access, catalog, community, contributions, diagnosis, platform_db, task_sets, web_app
from tests.test_diagnosis_flow import write_run

KEY = "test-secret-key-0123456789"
H = {"Origin": "http://localhost"}
PW = "correct-horse-1"
ADMIN = {"id": "admin", "email": "admin@example.com"}


class CommunityTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="com_"))
        self.addCleanup(shutil.rmtree, self.root, True)
        for p in (patch("src.web_app.PROJECT_ROOT", self.root),
                  patch.dict(os.environ, {"DETOUR_AUTH": "on", "DETOUR_SECRET_KEY": KEY, "DETOUR_PLATFORM_ADMINS": "admin@example.com"}),
                  patch.object(diagnosis.Worker, "submit", lambda *a, **k: None), patch("src.web_app._unsafe_url_reason", lambda u: None)):
            p.start()
            self.addCleanup(p.stop)
        self.addCleanup(setattr, web_app.app, "secret_key", web_app.app.secret_key)
        access.ensure_secret(web_app.app)
        sid = catalog.suggest_site(self.root, "u0", "대표 홈페이지", "public", ["https://www.hanbit.example"], "한빛시청", "local")
        catalog.review_site(self.root, ADMIN, sid, "approved")
        self.site = sid
        self.n = 0

    # 공간 하나 + 그 공간의 실제 실행 1건 + 사이트 연결
    def space(self, email, goal="민원 처리 절차를 찾는다", outcome="FAILURE", model="gpt-x", viewport="desktop"):
        made = platform_db.create_account(self.root, email, PW, email.split("@")[0])
        self.n += 1
        pid_run = f"RUN{self.n}"
        write_run(self.root, pid_run, verdict=outcome, clicks=1)
        pr_path = self.root / "data" / "path_runs" / pid_run / "path_result.json"
        pr = json.loads(pr_path.read_text(encoding="utf-8"))
        pr.update(start_url="https://www.hanbit.example/", task=goal, model=model, task_method="dom",
                  conditions={"viewport": viewport, "max_steps": 8} if viewport else None)
        pr_path.write_text(json.dumps(pr), encoding="utf-8")
        d = diagnosis.DiagnosisStore(self.root).create("https://www.hanbit.example/", made["workspace_id"])
        diagnosis.DiagnosisStore(self.root).update(d["diagnosis_id"], lambda x: x.update(status="completed", tasks=[
            {"task_id": "T-001", "goal": goal, "original_goal": goal, "status": "done", "enabled": True, "path_run_id": pid_run, "source": "discovery"}]))
        platform_db.list_projects(self.root, made["workspace_id"])
        pid = platform_db.project_id_for("https://www.hanbit.example", made["workspace_id"])
        catalog.link_project(self.root, made["user_id"], pid, self.site)
        return {**made, "run": pid_run, "project": pid}

    def contribute(self, sp, purposes, approve=True, group=None):
        cid = contributions.create(self.root, sp["user_id"], sp["workspace_id"], sp["run"], self.site, purposes, True, group)
        if approve and not group:
            contributions.review(self.root, ADMIN, cid, "approved")
        return cid

    def client(self, email):
        c = web_app.app.test_client()
        self.assertEqual(c.post("/auth/login", data={"email": email, "password": PW}, headers=H).status_code, 303)
        return c

    def test_condition_groups_and_suppression(self):
        spaces = [self.space(f"s{i}@example.com", outcome="SUCCESS" if i % 2 else "FAILURE") for i in range(4)]
        for sp in spaces:
            self.contribute(sp, ["aggregate"])
        unknown = self.space("u@example.com", viewport=None)
        self.contribute(unknown, ["aggregate"])
        res = community.site_results(self.root, self.site)
        known = next(r for r in res if r["condition"])
        self.assertEqual((known["runs"], known["spaces"], known["shown"], known["counts"]), (4, 4, False, None))  # 4곳 < 5곳
        self.assertTrue(any(r["condition"] is None and not r["shown"] for r in res))  # 조건 미확인은 합산 안 함
        fifth = self.space("s5@example.com")
        cid5 = self.contribute(fifth, ["aggregate"])
        known = next(r for r in community.site_results(self.root, self.site) if r["condition"])
        self.assertTrue(known["shown"])
        self.assertEqual(known["counts"]["reached"] + known["counts"]["not_reached"], 5)
        self.assertTrue(contributions.get(self.root, cid5)["usage"])  # 공개 집계에 쓰인 이력
        contributions.withdraw(self.root, fifth["user_id"], cid5)
        known = next(r for r in community.site_results(self.root, self.site) if r["condition"])
        self.assertFalse(known["shown"])  # 철회 즉시 빠져 다시 4곳
        page = self.client("s0@example.com").get(f"/sites/{self.site}?tab=results").data.decode("utf-8")
        self.assertIn('data-testid="results-suppressed"', page)

    def test_public_cases_and_task_import(self):
        a = self.space("a@example.com", goal="민원 처리 절차를 찾는다")
        b = self.space("b@example.com", goal="담당 부서 연락처를 찾는다")
        self.contribute(a, ["public_case", "knowledge"])
        cid_b = self.contribute(b, ["aggregate"])  # 지식 동의 없음 → 과제 탭에 안 나온다
        ca = self.client("a@example.com")
        cases = ca.get(f"/sites/{self.site}?tab=cases").data.decode("utf-8")
        self.assertIn("민원 처리 절차를 찾는다", cases)
        tasks = ca.get(f"/sites/{self.site}?tab=tasks").data.decode("utf-8")
        self.assertIn("민원 처리 절차를 찾는다", tasks)
        self.assertNotIn("담당 부서 연락처", tasks)
        r = ca.post(f"/sites/{self.site}/import", data={"project_id": a["project"], "goal": ["민원 처리 절차를 찾는다"]}, headers=H)
        self.assertEqual(r.status_code, 303)
        ts = task_sets.list_sets(self.root, a["project"])[0]
        self.assertEqual([it["goal"] for it in ts["versions"][0]["items"]], ["민원 처리 절차를 찾는다"])
        self.assertIsNone(ts["versions"][0]["items"][0].get("success_criteria"))  # 기준은 실행 때 새로 만든다
        self.assertEqual(ca.post(f"/sites/{self.site}/import", data={"project_id": b["project"], "goal": ["민원 처리 절차를 찾는다"]},
                                 headers=H).status_code, 400)  # 남의 프로젝트로는 못 가져온다
        self.assertEqual(contributions.get(self.root, cid_b)["usage"], [])

    def test_group_lifecycle_reviews_and_isolation(self):
        coord, mem, rev, outsider = (self.space(e) for e in ("c@example.com", "m@example.com", "r@example.com", "o@example.com"))
        cc = self.client("c@example.com")
        bad = cc.post("/groups/new", data={"name": "공공 민원 탐색", "purpose": "짧음", "site_id": self.site, "starts_on": "2026-01-01",
                                            "ends_on": "2026-12-31", "data_purpose": "review"}, headers=H)
        self.assertEqual(bad.status_code, 400)
        r = cc.post("/groups/new", data={"name": "공공 민원 탐색", "purpose": "민원 안내를 같은 조건으로 찾을 수 있는지 사이트별로 비교한다",
                                          "site_id": self.site, "starts_on": "2026-01-01", "ends_on": "2099-12-31",
                                          "data_purpose": ["review", "aggregate"]}, headers=H)
        self.assertEqual(r.status_code, 303)
        gid = r.headers["Location"].rsplit("/", 1)[-1]
        oc = self.client("o@example.com")
        self.assertEqual(oc.get(f"/groups/{gid}").status_code, 404)  # 참여하지 않으면 안 보인다
        for email, role in (("m@example.com", "member"), ("r@example.com", "reviewer")):
            page = cc.post(f"/groups/{gid}/invite", data={"role": role}, headers=H).data.decode("utf-8")
            token = page.split("/group-invite/")[1].split('"')[0]
            self.assertEqual(self.client(email).post(f"/group-invite/{token}", headers=H).status_code, 303)
            self.assertEqual(self.client(email).post(f"/group-invite/{token}", headers=H).status_code, 400)  # 한 번만
        # 가입만으로 공유 없음 → 참여자가 검수 목적으로 제공 → 조정자가 승인
        mc = self.client("m@example.com")
        self.assertNotIn("RUN", mc.get(f"/groups/{gid}").data.decode("utf-8"))
        cid = self.contribute(mem, ["review"], group=gid)
        self.assertEqual(contributions.get(self.root, cid)["status"], "review_pending")
        self.assertNotIn(cid, [c["id"] for c in contributions.pending_reviews(self.root)])  # 플랫폼 관리자 큐가 아니라
        rc = self.client("r@example.com")
        self.assertEqual(rc.get(f"/groups/{gid}/c/{cid}").status_code, 404)  # 승인 전에는 검수자도 못 본다
        self.assertEqual(rc.post(f"/groups/{gid}/c/{cid}/decide", data={"decision": "approved"}, headers=H).status_code, 404)
        self.assertEqual(cc.post(f"/groups/{gid}/c/{cid}/decide", data={"decision": "approved"}, headers=H).status_code, 303)
        # 공동 검수: 검수자·조정자만, 이견 보존
        self.assertEqual(mc.post(f"/groups/{gid}/c/{cid}/review", data={"choice": "agree"}, headers=H).status_code, 403)
        self.assertEqual(rc.post(f"/groups/{gid}/c/{cid}/review", data={"choice": "agree", "reason": "도착 화면에 안내 없음"}, headers=H).status_code, 303)
        self.assertEqual(cc.post(f"/groups/{gid}/c/{cid}/review", data={"choice": "disagree"}, headers=H).status_code, 303)
        page = rc.get(f"/groups/{gid}/c/{cid}").data.decode("utf-8")
        self.assertIn('data-testid="disagreement"', page)
        self.assertIn("도착 화면에 안내 없음", page)
        # 철회하면 그룹에서도 빠진다
        contributions.withdraw(self.root, mem["user_id"], cid)
        self.assertEqual(rc.get(f"/groups/{gid}/c/{cid}").status_code, 404)
        # 마지막 조정자는 못 나가고, 참여자는 나갈 수 있다
        self.assertEqual(cc.post(f"/groups/{gid}/leave", headers=H).status_code, 400)
        self.assertEqual(mc.post(f"/groups/{gid}/leave", headers=H).status_code, 303)
        self.assertEqual(mc.get(f"/groups/{gid}").status_code, 404)
        self.assertEqual(rc.post(f"/groups/{gid}/close", headers=H).status_code, 403)
        self.assertEqual(cc.post(f"/groups/{gid}/close", headers=H).status_code, 303)
        self.assertEqual(community.get_group(self.root, gid)["status"], "closed")


if __name__ == "__main__":
    unittest.main()
