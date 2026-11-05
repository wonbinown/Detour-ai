"""D-047 UX 커뮤니티: 공개(동의·개인정보 확인) → 사이트 탐색 → 문제별 토론·공감·신고·관리자 처리 → 문제 상태 → 공개 취소.
실제 Postgres(pgserver)와 실제 진단 기록(동양미래대 실행)을 복제해 쓴다. LLM은 가짜(OpenAI 호출 없음)."""
import os
import re
import shutil
import unittest
from pathlib import Path
from unittest.mock import patch

import pytest

from src import access, community_hub, diagnosis, platform_db, web_app
from tests.test_accounts_pg import PgLoginBase, setUpModule, tearDownModule  # noqa: F401 — 같은 내장 Postgres

pytestmark = pytest.mark.unit
SRC = Path(__file__).resolve().parents[1] / "data"
RUN = "20261031T070643674800Z_227eaf5d"


@unittest.skipUnless((SRC / "path_runs" / RUN).exists(), "실제 실행 기록이 필요합니다")
class CommunityFlowTest(PgLoginBase):
    def setUp(self):
        super().setUp()
        self.more = patch.dict(os.environ, {"DETOUR_LLM_PROVIDER": "fake", "DETOUR_PLATFORM_ADMINS": "admin@example.com"})
        self.more.start()
        with community_hub._db(self.root) as conn:  # 같은 내장 Postgres를 쓰므로 테스트마다 커뮤니티 표를 비운다
            conn.execute("TRUNCATE hub_reports, hub_comments, hub_agrees, hub_flags, hub_issue_status, hub_sites")
            conn.commit()
        for sub in ("path_runs", "judgements", "friction_analysis"):
            if (SRC / sub / RUN).exists():
                shutil.copytree(SRC / sub / RUN, self.root / "data" / sub / RUN)

    def tearDown(self):
        self.more.stop()
        super().tearDown()

    def signup(self, client, email, name):
        r = client.post("/auth/signup", data={"email": email, "password": "password123", "name": name})
        self.assertEqual(r.status_code, 303)

    def owned_diagnosis(self, client) -> str:
        """로그인한 소유자의 끝난 진단(실제 실행 기록 하나)."""
        store = diagnosis.DiagnosisStore(self.root)
        d = store.create("https://www.dongyang.ac.kr/", None)
        with client.session_transaction() as s:
            ws = s["ws"]
        store.update(d["diagnosis_id"], lambda x: x.update(
            workspace_id=ws, status="completed", tasks=[{"task_id": "T-001", "goal": "자퇴 방법을 확인한다", "status": "done",
                                                         "enabled": True, "path_run_id": RUN}]))
        return d["diagnosis_id"]

    def test_publish_discuss_moderate_withdraw(self):
        owner, viewer, admin = self.visitor(), self.visitor(), self.visitor()
        self.signup(owner, "owner@example.com", "소유자")
        did = self.owned_diagnosis(owner)

        page = owner.get(f"/d/{did}").get_data(as_text=True)
        self.assertIn('data-testid="publish-form"', page)
        self.assertIn('value="education" selected', page)  # AI(가짜) 제안 분류가 미리 골라져 있다
        self.assertEqual(viewer.get(f"/d/{did}").status_code, 404)  # 비공개: 남은 못 본다
        self.assertNotIn("dongyang", viewer.get("/explore").get_data(as_text=True))  # 목록·검색에도 없다

        owner.post(f"/d/{did}/publish", data={"industry": "education"})  # 개인정보 확인 없이는 공개 안 됨
        self.assertFalse(community_hub.is_public(self.root, did))
        owner.post(f"/d/{did}/publish", data={"industry": "education", "pii_confirmed": "yes"})
        report = community_hub.get_report(self.root, did)
        self.assertEqual((report["visibility"], report["industry_source"], report["status"]), ("community", "ai", "needs_review"))
        self.assertTrue(report["findings"])
        self.assertTrue(set(report["types"]) <= set(community_hub.PROBLEM_TYPES))

        # 누구나 읽는다: 리포트·과제 결과·단계 화면
        self.assertEqual(viewer.get(f"/d/{did}").status_code, 200)
        self.assertEqual(viewer.get(f"/d/{did}/t/T-001").status_code, 200)
        self.assertEqual(viewer.get(f"/screenshots/{RUN}/step_001.png").status_code, 200)
        self.assertIn("www.dongyang.ac.kr", viewer.get("/explore?industry=education").get_data(as_text=True))
        self.assertNotIn("www.dongyang.ac.kr", viewer.get("/explore?industry=finance").get_data(as_text=True))
        self.assertEqual(viewer.get("/explore/www.dongyang.ac.kr").status_code, 200)
        self.assertIn("finding-discuss", viewer.get(f"/d/{did}/t/T-001").get_data(as_text=True))

        # 의견은 로그인한 사람만, '사용자 의견'으로
        anchor = report["findings"][0]["anchor"]
        r = viewer.post(f"/d/{did}/comments", data={"body": "익명 의견", "anchor": anchor})
        self.assertIn("/auth/login", r.headers["Location"])
        self.signup(viewer, "viewer@example.com", "보는이")
        viewer.post(f"/d/{did}/comments", data={"body": "이 메뉴 이름은 저도 헷갈렸습니다", "anchor": anchor, "as_operator": "yes"})
        page = viewer.get(f"/d/{did}").get_data(as_text=True)
        self.assertIn("이 메뉴 이름은 저도 헷갈렸습니다", page)
        self.assertIn("운영자라고 밝힘 · 확인 안 됨", page)
        self.assertIn("AI 에이전트", page)  # AI 진단과 사람 의견을 나눠 알린다
        cid = community_hub.threads(self.root, did)[0]["id"]
        owner.post(f"/d/{did}/comments", data={"body": "확인해 보겠습니다", "parent_id": cid})
        self.assertEqual(len(community_hub.threads(self.root, did)[0]["replies"]), 1)

        owner.post(f"/comments/{cid}/agree")
        self.assertEqual(community_hub.threads(self.root, did)[0]["agrees"], 1)
        owner.post(f"/comments/{cid}/agree")  # 다시 누르면 취소
        self.assertEqual(community_hub.threads(self.root, did)[0]["agrees"], 0)

        # 신고 → 관리자 숨김
        owner.post(f"/comments/{cid}/flag", data={"reason": "wrong"})
        self.assertEqual(admin.get("/admin/flags").status_code, 302)  # 로그인 전
        self.signup(admin, "admin@example.com", "관리자")
        self.assertIn("이 메뉴 이름은", admin.get("/admin/flags").get_data(as_text=True))
        self.assertEqual(viewer.get("/admin/flags").status_code, 404)  # 관리자만
        admin.post(f"/admin/flags/{cid}", data={"action": "hide"})
        self.assertIn("관리자가 숨긴 의견입니다", viewer.get(f"/d/{did}").get_data(as_text=True))

        # 문제 상태: 소유자, 또는 운영자라고 밝힌 사람만
        self.assertEqual(viewer.post(f"/d/{did}/issues", data={"anchor": anchor, "status": "fixed"}).status_code, 403)
        viewer.post(f"/d/{did}/issues", data={"anchor": anchor, "status": "reviewing", "as_operator": "yes"})
        owner.post(f"/d/{did}/issues", data={"anchor": anchor, "status": "fixed", "note": "메뉴 이름 수정"})
        st = community_hub.issue_statuses(self.root, did)[anchor]
        self.assertEqual([h["status"] for h in st["history"]], ["reviewing", "fixed"])
        self.assertTrue(st["history"][0]["as_operator"])
        self.assertNotIn(anchor, [f["anchor"] for f in community_hub.unresolved(self.root) if f["diagnosis_id"] == did])

        self.assertEqual(viewer.get("/community?tab=latest").status_code, 200)
        self.assertIn("관리자가 숨김", viewer.get("/me?tab=community").get_data(as_text=True))
        viewer.post("/me", data={"name": "새 이름"})
        self.assertIn('value="새 이름"', viewer.get("/me?tab=settings").get_data(as_text=True))

        # 공개 취소: 다시 소유자만
        owner.post(f"/d/{did}/withdraw")
        self.assertEqual(viewer.get(f"/d/{did}").status_code, 404)
        self.assertEqual(viewer.get(f"/screenshots/{RUN}/step_001.png").status_code, 404)
        self.assertNotIn("www.dongyang.ac.kr", viewer.get("/explore").get_data(as_text=True))
        self.assertEqual(owner.get(f"/d/{did}").status_code, 200)

    def test_my_page_counts_and_tabs(self):
        owner = self.visitor()
        self.signup(owner, "me@example.com", "나")
        did = self.owned_diagnosis(owner)
        owner.post(f"/d/{did}/publish", data={"industry": "education", "pii_confirmed": "yes"})
        owner.post(f"/d/{did}/comments", data={"body": "내 의견", "anchor": community_hub.get_report(self.root, did)["findings"][0]["anchor"]})
        page = owner.get("/me").get_data(as_text=True)
        stats = page[page.index('data-testid="profile-stats"'):page.index("</dl>")]
        self.assertEqual([int(n) for n in re.findall(r'">(\d+)</a>', stats)], [1, 1, 1])  # 진단·사이트·의견
        self.assertIn("공개한 진단 1", stats)
        self.assertIn(f"/d/{did}", page)  # 최근 진단 → 상세
        self.assertIn("www.dongyang.ac.kr", page)  # 최근 프로젝트
        community = owner.get("/me?tab=community").get_data(as_text=True)
        self.assertIn("커뮤니티 공개", community)
        self.assertIn("내 의견", community)
        self.assertIn('data-testid="password-form"', owner.get("/me?tab=settings").get_data(as_text=True))
        self.assertEqual(owner.get("/projects").status_code, 200)  # Postgres 계정 공간도 프로젝트 색인에 들어간다
        self.assertIn("/auth/login", self.visitor().get("/me").headers["Location"])

    def test_change_password(self):
        c = self.visitor()
        self.signup(c, "pw@example.com", "비번")
        c.post("/me/password", data={"current": "wrong-password", "new": "newpassword123"})
        self.assertIn("지금 비밀번호가 맞지 않습니다", c.get("/me?tab=settings").get_data(as_text=True))
        c.post("/me/password", data={"current": "password123", "new": "short"})
        c.post("/me/password", data={"current": "password123", "new": "newpassword123"})
        self.assertIsNone(platform_db.authenticate(self.root, "pw@example.com", "password123"))
        self.assertTrue(platform_db.authenticate(self.root, "pw@example.com", "newpassword123"))

    def test_only_owner_can_publish(self):
        owner, other = self.visitor(), self.visitor()
        self.signup(owner, "o2@example.com", "소유")
        did = self.owned_diagnosis(owner)
        self.signup(other, "x2@example.com", "남")
        self.assertEqual(other.post(f"/d/{did}/publish", data={"industry": "other", "pii_confirmed": "yes"}).status_code, 404)
        self.assertFalse(community_hub.is_public(self.root, did))
        guest = self.visitor()
        self.assertIn("/auth/login", guest.post(f"/d/{did}/publish", data={"pii_confirmed": "yes"}).headers["Location"])

    def test_classification_rules(self):
        self.assertEqual(community_hub.rule_industry("www.mois.go.kr"), "public")
        self.assertEqual(community_hub.rule_industry("www.dongyang.ac.kr"), "education")
        self.assertEqual(community_hub.suggest_industry("x.com", llm_call=lambda *a: {"industry": "nope"}), ("other", "rule"))
        self.assertEqual(community_hub.suggest_industry("x.com", llm_call=lambda *a: {"industry": "devtools", "reason": "r"}), ("devtools", "ai"))
        rep = {"counts": {"error": 1}, "total": 2}
        self.assertEqual(community_hub.analysis_status({"status": "completed"}, rep), "partial")
        self.assertEqual(community_hub.analysis_status({"status": "failed"}, {"total": 0}), "failed")


if __name__ == "__main__":
    unittest.main()
