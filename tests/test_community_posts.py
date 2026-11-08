"""D-051 UX 커뮤니티 글: 유형·주제·공개 범위·편집 상태, 운영팀 권한, 초기 글 6개, 글 댓글, 진단 의견 맥락.
실제 Postgres(pgserver)와 실제 진단 기록을 쓴다. LLM은 가짜."""
import os
import re
import shutil
import uuid
import unittest
from pathlib import Path
from unittest.mock import patch

import pytest

from src import community_hub, diagnosis
from tests.test_accounts_pg import PgLoginBase, setUpModule, tearDownModule  # noqa: F401 — 같은 내장 Postgres

pytestmark = pytest.mark.unit
SRC = Path(__file__).resolve().parents[1] / "data"
RUN = "20261031T070643674800Z_227eaf5d"
SLUGS = ["error-suggestion", "ai-judgement-review", "explore-empty-next-step", "empty-community-first-screen",
         "execution-vs-task-failure", "review-notice-without-duplicates", "tasks-without-answers",
         "tree-testing-menu-only", "pick-ux-issues-for-release"]


def titles(page: str) -> list:
    return re.findall(r'<h2 class="cm-title"><a href="/community/p/([^"]+)">', page)


@unittest.skipUnless((SRC / "path_runs" / RUN).exists(), "실제 실행 기록이 필요합니다")
class CommunityPostsTest(PgLoginBase):
    def setUp(self):
        super().setUp()
        self.tag = uuid.uuid4().hex[:6]
        self.more = patch.dict(os.environ, {"DETOUR_LLM_PROVIDER": "fake", "DETOUR_PLATFORM_ADMINS": f"team+{self.tag}@example.com"})
        self.more.start()
        with community_hub._db(self.root) as conn:
            conn.execute("TRUNCATE hub_reports, hub_comments, hub_agrees, hub_flags, hub_issue_status, hub_sites, hub_posts")
            conn.commit()
        community_hub._seeded.clear()
        community_hub._posts_seeded.clear()
        for sub in ("path_runs", "judgements", "friction_analysis"):
            if (SRC / sub / RUN).exists():
                shutil.copytree(SRC / sub / RUN, self.root / "data" / sub / RUN)

    def tearDown(self):
        self.more.stop()
        super().tearDown()

    def signup(self, client, email, name):
        """같은 내장 Postgres를 테스트끼리 쓰므로 이메일에 테스트마다 다른 짧은 꼬리를 붙인다."""
        email = email.replace("@", f"+{self.tag}@")
        self.assertEqual(client.post("/auth/signup", data={"email": email, "password": "password123", "name": name}).status_code, 303)

    def publish(self, team, slug, **extra):
        page = team.get(f"/community/p/{slug}/edit").get_data(as_text=True)
        body = re.search(r'id="pf-body"[^>]*>(.*?)</textarea>', page, re.S).group(1)
        import html
        post = community_hub.get_post(self.root, slug)
        data = {"kind": post["kind"], "title": post["title"], "summary": post["summary"], "body": html.unescape(body),
                "visibility": "public", "status": "published", "tags": post["tags"],
                "sources": community_hub.sources_text(post["sources"]), "internal_note": post["internal_note"] or "",
                "related_posts": "\n".join(post["related"].get("posts") or []), **extra}
        return team.post(f"/community/p/{slug}/edit", data=data)

    def test_seed_is_team_draft_idempotent_and_not_public(self):
        visitor = self.visitor()
        page = visitor.get("/community").get_data(as_text=True)
        self.assertIn("아직 공개된 글이 없습니다", page)  # 초안으로 빈자리를 채우지 않는다
        self.assertNotIn('data-testid="community-featured"', page)
        self.assertEqual(titles(page), [])
        self.assertEqual(titles(visitor.get("/community?q=오류").get_data(as_text=True)), [])
        for slug in SLUGS:
            self.assertEqual(visitor.get(f"/community/p/{slug}").status_code, 404)  # 주소를 알아도 없음
        with community_hub._db(self.root) as conn:
            rows = conn.execute("SELECT slug, visibility, status, author_team FROM hub_posts ORDER BY slug").fetchall()
            self.assertEqual(sorted(r["slug"] for r in rows), sorted(SLUGS))
            self.assertTrue(all((r["visibility"], r["status"], r["author_team"]) == ("team", "review", 1) for r in rows))
            conn.execute("UPDATE hub_posts SET title = '운영 중 고친 제목' WHERE slug = 'error-suggestion'")
            conn.commit()
        self.assertEqual(community_hub.seed_posts(self.root), 0)
        with community_hub._db(self.root) as conn:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM hub_posts").fetchone()[0], len(SLUGS))
            self.assertEqual(conn.execute("SELECT title FROM hub_posts WHERE slug = 'error-suggestion'").fetchone()[0], "운영 중 고친 제목")

    def test_team_publishes_and_internal_note_stays_internal(self):
        team, user, visitor = self.visitor(), self.visitor(), self.visitor()
        self.signup(team, "team@example.com", "운영자")
        self.signup(user, "user@example.com", "사용자")
        self.assertEqual(user.get("/community/p/error-suggestion").status_code, 404)
        self.assertEqual(user.get("/community?scope=team").status_code, 200)
        self.assertEqual(titles(user.get("/community?scope=team").get_data(as_text=True)), [])  # 일반 사용자는 팀 보기 없음
        self.assertEqual(len(titles(team.get("/community?scope=team").get_data(as_text=True))), len(SLUGS))
        draft = team.get("/community/p/error-suggestion").get_data(as_text=True)
        self.assertIn('data-testid="internal-note"', draft)
        self.assertIn("공개되지 않음", draft)

        # '검토 중'은 공개가 아니다
        self.publish(team, "error-suggestion", visibility="public", status="review")
        self.assertEqual(visitor.get("/community/p/error-suggestion").status_code, 404)
        self.publish(team, "error-suggestion", featured="yes")
        page = visitor.get("/community/p/error-suggestion").get_data(as_text=True)
        self.assertNotIn("팀 내부 메모", page)
        self.assertNotIn("스크린 리더 확인 담당", page)
        self.assertIn("운영팀(DETOUR AI 운영팀)", page)
        self.assertIn('data-testid="post-toc"', page)
        self.assertIn('href="https://www.w3.org/WAI/WCAG22/Understanding/error-suggestion.html"', page)
        self.assertIn('class="cm-block k-official"', page)
        self.assertIn('class="cm-block k-proposal"', page)
        self.assertIn('class="cm-block k-verify"', page)
        listing = visitor.get("/community").get_data(as_text=True)
        self.assertIn('data-testid="community-featured"', listing)
        self.assertEqual(titles(listing), ["error-suggestion"])
        self.assertIn("출처 2개", listing)

    def test_user_question_permissions_filters_comments_and_escaping(self):
        team, user, other, visitor = self.visitor(), self.visitor(), self.visitor(), self.visitor()
        self.signup(team, "team@example.com", "운영자")
        self.signup(user, "user@example.com", "사용자")
        self.signup(other, "other@example.com", "남")
        self.publish(team, "ai-judgement-review", featured="yes")  # 운영팀 추천
        r = user.post("/community/new", data={"kind": "guide", "title": "판정 화면 질문 <b>굵게</b>", "summary": "요약",
                                              "body": "판정이 왜 불확실인가요?\n<script>alert(1)</script>", "tags": ["ai_trust"],
                                              "visibility": "team", "status": "draft", "featured": "yes", "internal_note": "몰래"})
        slug = r.headers["Location"].rsplit("/", 1)[1]
        post = community_hub.get_post(self.root, slug)
        # 일반 사용자: 질문·토론으로, 공개·게시, 추천·내부 메모 없음, 운영팀 표시 아님
        self.assertEqual((post["kind"], post["visibility"], post["status"], post["featured"], post["author_team"], post["author_name"]),
                         ("question", "public", "published", 0, 0, "사용자"))
        self.assertFalse(post["internal_note"])
        page = visitor.get(f"/community/p/{slug}").get_data(as_text=True)
        self.assertNotIn("<script>alert(1)</script>", page)
        self.assertIn("&lt;script&gt;alert(1)&lt;/script&gt;", page)
        self.assertNotIn("<b>굵게</b>", page)
        self.assertEqual(other.get(f"/community/p/{slug}/edit").status_code, 403)  # 남의 글
        self.assertEqual(other.post(f"/community/p/{slug}/edit", data={"title": "x", "body": "y"}).status_code, 403)
        self.assertEqual(user.get("/community/p/ai-judgement-review/edit").status_code, 403)  # 운영팀 글
        self.assertIn("/auth/login", visitor.post("/community/new", data={"title": "a", "body": "b"}).headers["Location"])
        self.assertEqual(user.post(f"/community/p/{slug}/edit", data={"title": "고친 질문", "body": "본문", "tags": ["ai_trust"]}).status_code, 303)
        self.assertEqual(community_hub.get_post(self.root, slug)["title"], "고친 질문")

        # 유형·주제·검색·정렬
        self.assertEqual(titles(visitor.get("/community?kind=question").get_data(as_text=True)), [slug])
        self.assertEqual(titles(visitor.get("/community?kind=guide").get_data(as_text=True)), ["ai-judgement-review"])
        self.assertEqual(sorted(titles(visitor.get("/community?tag=ai_trust").get_data(as_text=True))), sorted([slug, "ai-judgement-review"]))
        self.assertEqual(titles(visitor.get("/community?q=Amershi").get_data(as_text=True)), ["ai-judgement-review"])  # 본문 검색
        self.assertEqual(titles(visitor.get("/community?q=AI 판정·신뢰&kind=question").get_data(as_text=True)), [slug])  # 태그 검색 + 유형
        self.assertIn("검색·필터 초기화", visitor.get("/community?q=없는낱말").get_data(as_text=True))
        self.assertIn("질문·토론에 아직 글이 없습니다", visitor.get("/community?kind=case").get_data(as_text=True).replace("사례 분석", "질문·토론"))
        self.assertEqual(titles(visitor.get("/community?sort=picked").get_data(as_text=True))[0], "ai-judgement-review")  # 추천 글 먼저

        # 글 댓글: 실제 수, 공감·신고는 글로 돌아옴, 초안에는 댓글 불가
        r = other.post("/community/p/ai-judgement-review/comments", data={"body": "판정 근거 문장이 도움이 됐습니다"})
        cid = r.headers["Location"].split("#")[1]
        self.assertIn("댓글 1", visitor.get("/community?kind=guide").get_data(as_text=True))
        self.assertIn("/community/p/ai-judgement-review#", user.post(f"/comments/{cid}/agree").headers["Location"])
        self.assertIn("/community/p/ai-judgement-review#", user.post(f"/comments/{cid}/flag", data={"reason": "wrong"}).headers["Location"])
        self.assertIn("/community/p/ai-judgement-review", team.get("/admin/flags").get_data(as_text=True))
        self.assertIn("글: AI의 판단을", other.get("/me?tab=community").get_data(as_text=True))
        self.assertEqual(other.post("/community/p/error-suggestion/comments", data={"body": "초안"}).status_code, 404)
        self.assertEqual(other.post(f"/comments/{cid}/delete", data={"back": "https://evil.example/"}).headers["Location"],
                         "/community/p/ai-judgement-review#comments")  # 바깥 주소로 보내지 않음

    def test_diagnosis_comments_keep_context_and_vanish_on_withdraw(self):
        owner, viewer, visitor = self.visitor(), self.visitor(), self.visitor()
        self.signup(owner, "owner@example.com", "소유자")
        store = diagnosis.DiagnosisStore(self.root)
        d = store.create("https://www.dongyang.ac.kr/", None)
        with owner.session_transaction() as s:
            ws = s["ws"]
        store.update(d["diagnosis_id"], lambda x: x.update(workspace_id=ws, status="completed", tasks=[
            {"task_id": "T-001", "goal": "자퇴 방법을 확인한다", "status": "done", "enabled": True, "path_run_id": RUN}]))
        did = d["diagnosis_id"]
        owner.post(f"/d/{did}/publish", data={"industry": "education", "pii_confirmed": "yes"})
        anchor = community_hub.get_report(self.root, did)["findings"][0]["anchor"]
        self.signup(viewer, "viewer@example.com", "보는이")
        viewer.post(f"/d/{did}/comments", data={"body": "이 판정에 반대합니다", "anchor": anchor})
        page = visitor.get("/community?kind=question").get_data(as_text=True)
        self.assertIn('data-testid="community-diag-comments"', page)
        self.assertIn("www.dongyang.ac.kr · 과제 “자퇴 방법을 확인한다”", page)
        self.assertIn("연결된 문제:", page)
        self.assertIn(f"/d/{did}#", page)
        self.assertIn("의견은 AI 판정을 바꾸지 않습니다", page)
        owner.post(f"/d/{did}/withdraw")
        page = visitor.get("/community?kind=question").get_data(as_text=True)
        self.assertNotIn("이 판정에 반대합니다", page)
        self.assertNotIn(did, page)

    def test_load_failure(self):
        with patch.object(community_hub, "list_posts", side_effect=RuntimeError("db")):
            r = self.visitor().get("/community")
        self.assertEqual(r.status_code, 503)
        self.assertIn('data-testid="community-error"', r.get_data(as_text=True))


if __name__ == "__main__":
    unittest.main()
