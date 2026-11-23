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
SEED = __import__("json").loads(community_hub.POST_SEED_FILE.read_text(encoding="utf-8"))["posts"]
SLUGS = ["error-suggestion", "ai-judgement-review", "explore-empty-next-step", "empty-community-first-screen",
         "execution-vs-task-failure", "review-notice-without-duplicates", "tasks-without-answers",
         "tree-testing-menu-only", "pick-ux-issues-for-release",
         "error-message-wording", "loading-or-stuck", "keyboard-focus-visible", "checkout-error-recovery", "signup-lost-input",
         "ai-users-vs-people", "what-automation-cannot-check", "dropdown-three-options", "can-ai-replace-ux-testing",
         "pretty-vs-findable", "menu-click-nothing-changes"] + [x["slug"] for x in SEED if x["seed_key"].startswith("v3-")]


def titles(page: str) -> list:
    """화면에 보이는 글(맨 위 추천 글 + 목록). 추천 글은 목록에서 다시 나열하지 않는다."""
    return re.findall(r'<h2 class="cm-(?:feat-)?title"[^>]*><a href="/community/p/([^"]+)">', page)


def all_titles(client, query: str = "") -> list:
    """한 쪽에 15개씩 나뉘므로(POST_PAGE) 모든 쪽의 글을 모은다. 맨 위 추천 글은 쪽마다 다시 보여도 한 번만 센다."""
    seen = []
    for n in range(1, len(SEED) // community_hub.POST_PAGE + 3):
        for s in titles(client.get(f"/community?{query}{'&' if query else ''}page={n}").get_data(as_text=True)):
            if s not in seen:
                seen.append(s)
    return seen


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

    def test_seed_publishes_untouched_posts_and_keeps_edited_ones(self):
        """초기 운영팀 글은 공개된다(2026-11-08 운영팀 결정). 예전에 '팀 내부 · 검토 중'으로 들어간 글도, 아무도 고치지 않았으면
        새 내용으로 맞춰 공개한다. 사람이 고친 글은 건드리지 않는다. 다시 돌려도 바뀌는 것이 없다."""
        visitor = self.visitor()
        page = visitor.get("/community").get_data(as_text=True)
        self.assertEqual(sorted(all_titles(visitor)), sorted(SLUGS))
        self.assertIn('data-testid="community-featured"', page)
        self.assertEqual(visitor.get("/community/p/tree-testing-menu-only").status_code, 200)
        with community_hub._db(self.root) as conn:
            rows = conn.execute("SELECT visibility, status, author_team FROM hub_posts").fetchall()
            self.assertTrue(all((r["visibility"], r["status"], r["author_team"]) == ("public", "published", 1) for r in rows))
            # 예전 배포 상태 흉내: 고치지 않은 초안 하나, 사람이 고쳐 초안으로 둔 글 하나
            conn.execute("UPDATE hub_posts SET visibility = 'team', status = 'review', body = '예전 본문', published_at = NULL "
                         "WHERE slug = 'tasks-without-answers'")
            conn.execute("UPDATE hub_posts SET visibility = 'team', status = 'draft', title = '운영 중 고친 제목', updated_at = '2099-01-01' "
                         "WHERE slug = 'error-suggestion'")
            conn.commit()
        self.assertEqual(community_hub.seed_posts(self.root), 1)
        self.assertEqual(community_hub.seed_posts(self.root), 0)
        refreshed = community_hub.get_post(self.root, "tasks-without-answers")
        self.assertTrue(refreshed["is_public"])
        self.assertNotEqual(refreshed["body"], "예전 본문")
        kept = community_hub.get_post(self.root, "error-suggestion")
        self.assertEqual((kept["title"], kept["status"], kept["visibility"]), ("운영 중 고친 제목", "draft", "team"))
        self.assertEqual(visitor.get("/community/p/error-suggestion").status_code, 404)  # 공개 안 된 글은 주소를 알아도 없음
        with community_hub._db(self.root) as conn:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM hub_posts").fetchone()[0], len(SLUGS))
        for slug in SLUGS:  # 공개 글 본문에 '운영 반영 전' 같은 지난 문장이 남지 않았다
            body = community_hub.get_post(self.root, slug)["body"]
            self.assertNotIn("아직 배포하지 않았습니다", body)
            self.assertNotIn("로컬", body)

    def test_team_draft_review_is_not_public_and_internal_note_stays_internal(self):
        team, user, visitor = self.visitor(), self.visitor(), self.visitor()
        self.signup(team, "team@example.com", "운영자")
        self.signup(user, "user@example.com", "사용자")
        as_user = user.get("/community?scope=team").get_data(as_text=True)  # 일반 사용자는 팀 보기 없음: 공개 목록 그대로
        self.assertNotIn('data-testid="community-team"', as_user)
        self.assertNotIn("팀 내부·초안 글", as_user)
        page = visitor.get("/community/p/error-suggestion").get_data(as_text=True)
        self.assertNotIn("팀 내부 메모", page)
        self.assertNotIn("스크린 리더 확인 담당", page)
        self.assertIn("<b>DETOUR AI 운영팀</b>", page)
        self.assertIn('data-testid="post-toc"', page)
        self.assertIn('href="https://www.w3.org/WAI/WCAG22/Understanding/error-suggestion.html"', page)
        for key in ("official", "proposal", "verify"):
            self.assertIn(f'class="cm-block k-{key}"', page)
        self.assertIn('data-testid="internal-note"', team.get("/community/p/error-suggestion").get_data(as_text=True))

        # 운영팀 새 글: 기본은 팀 내부 · 초안, '검토 중'으로 바꿔도 공개되지 않는다
        r = team.post("/community/new", data={"kind": "design", "title": "팀 초안 글", "summary": "s", "body": "본문", "tags": ["status"],
                                              "visibility": "team", "status": "draft", "internal_note": "담당: 운영자"})
        slug = r.headers["Location"].rsplit("/", 1)[1]
        self.assertEqual(visitor.get(f"/community/p/{slug}").status_code, 404)
        self.assertEqual(user.get(f"/community/p/{slug}").status_code, 404)
        self.assertNotIn(slug, titles(user.get("/community?scope=team").get_data(as_text=True)))
        self.assertIn(slug, titles(team.get("/community?scope=team").get_data(as_text=True)))
        self.assertNotIn(slug, titles(visitor.get("/community?q=팀 초안").get_data(as_text=True)))
        team.post(f"/community/p/{slug}/edit", data={"kind": "design", "title": "팀 초안 글", "body": "본문", "visibility": "public", "status": "review"})
        self.assertEqual(visitor.get(f"/community/p/{slug}").status_code, 404)
        team.post(f"/community/p/{slug}/edit", data={"kind": "design", "title": "팀 초안 글", "body": "본문", "visibility": "public",
                                                     "status": "published", "internal_note": "담당: 운영자"})
        page = visitor.get(f"/community/p/{slug}").get_data(as_text=True)
        self.assertIn("팀 초안 글", page)
        self.assertNotIn("담당: 운영자", page)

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
        # 기대값은 초기 글 파일에서 센다(운영팀 글이 늘어도 맞게, 2·3차 글 추가 뒤 고침 D-072)
        questions = [x["slug"] for x in SEED if x["kind"] == "question"]
        self.assertEqual(sorted(all_titles(visitor, "kind=question")), sorted([slug] + questions))
        guides = [x["slug"] for x in SEED if x["kind"] == "guide"]
        self.assertEqual(sorted(all_titles(visitor, "kind=guide")), sorted(guides))
        ai_trust = [x["slug"] for x in SEED if "ai_trust" in x["tags"]]
        self.assertEqual(sorted(all_titles(visitor, "tag=ai_trust")), sorted([slug] + ai_trust))
        amershi = [x["slug"] for x in SEED if "amershi" in (x["title"] + x["summary"] + x["body"]).lower()]
        self.assertIn("ai-judgement-review", amershi)
        self.assertEqual(sorted(all_titles(visitor, "q=Amershi")), sorted(amershi))  # 본문 검색
        trust_q = [x["slug"] for x in SEED if x["kind"] == "question" and "ai_trust" in x["tags"]]
        self.assertEqual(sorted(all_titles(visitor, "q=AI 판정·신뢰&kind=question")), sorted([slug] + trust_q))  # 태그 검색 + 유형
        self.assertIn("검색·필터 초기화", visitor.get("/community?q=없는낱말").get_data(as_text=True))
        used = {(x["kind"], t) for x in SEED for t in x["tags"]} | {("question", "ai_trust")}
        kind, tag = next((k, t) for k in community_hub.POST_KINDS for t in community_hub.POST_TAGS if (k, t) not in used)
        self.assertIn(f"{community_hub.POST_KINDS[kind]} · {community_hub.POST_TAGS[tag]}에 아직 글이 없습니다",
                      visitor.get(f"/community?kind={kind}&tag={tag}").get_data(as_text=True))
        picked = [x["slug"] for x in SEED if x.get("featured")] + ["ai-judgement-review"]
        self.assertIn(titles(visitor.get("/community?sort=picked").get_data(as_text=True))[0], picked)  # 추천 글 먼저

        # 글 댓글: 실제 수, 공감·신고는 글로 돌아옴, 초안에는 댓글 불가
        r = other.post("/community/p/ai-judgement-review/comments", data={"body": "판정 근거 문장이 도움이 됐습니다"})
        cid = r.headers["Location"].split("#")[1]
        self.assertIn("댓글 1", visitor.get("/community?kind=guide").get_data(as_text=True))
        self.assertIn("/community/p/ai-judgement-review#", user.post(f"/comments/{cid}/agree").headers["Location"])
        self.assertIn("/community/p/ai-judgement-review#", user.post(f"/comments/{cid}/flag", data={"reason": "wrong"}).headers["Location"])
        self.assertIn("/community/p/ai-judgement-review", team.get("/admin/flags").get_data(as_text=True))
        self.assertIn("글: AI의 판단을", other.get("/me?tab=community").get_data(as_text=True))
        with community_hub._db(self.root) as conn:  # 공개되지 않은 글에는 댓글 불가
            conn.execute("UPDATE hub_posts SET status = 'draft', updated_at = '2099-01-01' WHERE slug = 'error-suggestion'")
            conn.commit()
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
        self.assertIn("<b>www.dongyang.ac.kr</b><span class=\"cm-src-meta\">과제 “자퇴 방법을 확인한다”</span>", page)
        self.assertIn("연결된 문제:", page)
        self.assertIn(f"/d/{did}#", page)
        self.assertIn("의견은 AI 판정을 바꾸지 않습니다", page)
        owner.post(f"/d/{did}/withdraw")
        page = visitor.get("/community?kind=question").get_data(as_text=True)
        self.assertNotIn("이 판정에 반대합니다", page)
        self.assertNotIn(did, page)

    def test_editor_preview_links_errors_and_team_badge(self):
        """D-053 글쓰기 다듬기: 미리보기(저장 안 함, 이스케이프), 주소 붙여 넣기, 입력란 옆 오류, 운영팀 기본 유형, 댓글 운영팀 표시."""
        team, user, visitor = self.visitor(), self.visitor(), self.visitor()
        self.signup(team, "team@example.com", "운영자")
        self.signup(user, "user@example.com", "사용자")
        self.assertIn("/auth/login", visitor.post("/community/preview", data={"body": "x"}).headers["Location"])  # 로그인한 사람만
        pv = user.post("/community/preview", data={"body": "## 어떤 화면인가요?\n[추정] 버튼이 가려진 듯합니다\n<script>alert(1)</script>",
                                                   "sources": "제목 | 기관 | 2026 | https://example.org | 1 | 2026-11-08"}).get_data(as_text=True)
        self.assertIn('<h2 class="cm-sec" id="pv-s1"', pv)
        self.assertIn('class="cm-block k-inferred"', pv)
        self.assertIn("&lt;script&gt;", pv)
        self.assertNotIn("참고문헌", pv)  # 일반 사용자는 출처를 쓰지 않는다
        self.assertIn("참고문헌", team.post("/community/preview", data={"body": "본문", "sources": "제목 | 기관 | 2026 | https://example.org | 1 | 2026-11-08"}).get_data(as_text=True))
        with community_hub._db(self.root) as conn:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM hub_posts WHERE author_id <> 'team_seed'").fetchone()[0], 0)  # 미리보기는 저장하지 않음

        new_team = team.get("/community/new").get_data(as_text=True)
        self.assertIn('name="kind" value="guide" checked', new_team)  # 운영팀 새 글 기본 유형
        self.assertIn("질문 쓰기", user.get("/community/new").get_data(as_text=True))
        self.assertIn('name="kind" value="question" checked', team.get("/community/new?kind=question").get_data(as_text=True))

        bad = user.post("/community/new", data={"title": "", "body": "본문"})
        self.assertEqual(bad.status_code, 400)
        page = bad.get_data(as_text=True)
        self.assertIn('id="err-title"', page)
        self.assertIn('aria-invalid="true" aria-describedby="err-title"', page)

        r = user.post("/community/new", data={"title": "주소로 연결", "body": "본문",
                                              "related_posts": "https://www.detourai.co.kr/community/p/tree-testing-menu-only",
                                              "related_site": "https://www.gov.kr/portal/main",
                                              "related_diagnoses": "https://www.detourai.co.kr/d/D20261031T065951_8c0060#community"})
        post = community_hub.get_post(self.root, r.headers["Location"].rsplit("/", 1)[1])
        self.assertEqual(post["related"], {"diagnoses": ["D20261031T065951_8c0060"], "posts": ["tree-testing-menu-only"], "site": "gov.kr"})
        self.assertIn("메뉴 구조만 따로 검증하는 트리 테스트", visitor.get(f"/community/p/{post['slug']}").get_data(as_text=True))

        user.post("/community/p/ai-judgement-review/comments", data={"body": "질문입니다"})
        cid = community_hub.threads(self.root, community_hub.post_target(community_hub.get_post(self.root, "ai-judgement-review")["id"]))[0]["id"]
        team.post("/community/p/ai-judgement-review/comments", data={"body": "운영팀 답입니다", "parent_id": cid})
        page = user.get("/community/p/ai-judgement-review").get_data(as_text=True)
        self.assertEqual(page.count('data-testid="team-badge"'), 1)  # 운영팀(관리자) 답글에만
        self.assertIn("댓글 <span class=\"cm-count\">2</span>", page)  # 답글까지 센다
        reply = community_hub.threads(self.root, community_hub.post_target(community_hub.get_post(self.root, "ai-judgement-review")["id"]))[0]["replies"][0]["id"]
        self.assertIn(f'/comments/{reply}/flag', page)  # 답글도 신고할 수 있다
        self.assertIn(f'/comments/{reply}/delete', team.get("/community/p/ai-judgement-review").get_data(as_text=True))  # 자기 답글은 지울 수 있다

    def test_load_failure(self):
        with patch.object(community_hub, "list_posts", side_effect=RuntimeError("db")):
            r = self.visitor().get("/community")
        self.assertEqual(r.status_code, 503)
        self.assertIn('data-testid="community-error"', r.get_data(as_text=True))


if __name__ == "__main__":
    unittest.main()
