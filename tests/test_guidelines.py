"""D-043: BLOCKED 오표시 수정, 계정 관련 클릭 차단, 발견 → 공식 지침 카드 연결."""
import json
import unittest
import zipfile
from pathlib import Path

import pytest

from src import browser_safety, guidelines, outcome_judge, result_view

ROOT = Path(__file__).resolve().parents[1]
CORPUS_ZIP = ROOT / "data" / "DETOUR_UX_Knowledge_RAG_v01_minimum_corpus.zip"

pytestmark = pytest.mark.unit


def _pr(status="success", final=None, steps=None):
    return {"status": status, "success": status == "success", "steps": steps or [],
            "final_state": {"captured": True, "url": "https://blog.example/560", "title": "정보처리기사 시험 일정",
                            "headings": ["로그인"], "visible_text_excerpt": "본문", "has_password_input": True, **(final or {})},
            "safety": {}}


def _criteria_llm(met):
    return lambda *a: {"criteria": [{"criterion_id": "SC-1", "met": met, "evidence_quote": "본문", "reason": ""}]}


SPEC = {"goal": "시험 일정을 확인한다", "success_criteria": [{"criterion_id": "SC-1", "criterion": "일정표가 보인다"}]}


class BlockedVerdictTest(unittest.TestCase):
    def test_password_widget_on_normal_page_is_not_blocked(self):
        """머리말 로그인 상자(첫 제목 '로그인')가 있는 블로그 글: 정책 차단이 없으면 BLOCKED가 아니다(tistory 실사례)."""
        pr = _pr()
        j = outcome_judge.judge_outcome(SPEC, pr, llm_call=_criteria_llm("no"))
        self.assertEqual(j["verdict"], "FAILURE")
        self.assertIsNone(j["blocked_reason"])
        self.assertEqual(outcome_judge.classify_failure(pr, j)["category"], "reasoning_error")  # 완료 선언했지만 기준 미충족

    def test_login_page_is_blocked_as_login_wall(self):
        pr = _pr(status="finished_failure", final={"url": "https://ex.example/member/loginForm.do", "title": "회원 로그인"})
        j = outcome_judge.judge_outcome(SPEC, pr, llm_call=_criteria_llm("no"))
        self.assertEqual((j["verdict"], j["blocked_reason"]), ("BLOCKED", "login_wall"))
        c = outcome_judge.classify_failure(pr, j)
        self.assertEqual((c["category"], c["confidence"]), ("access_restriction", "medium"))

    def test_policy_click_is_blocked_with_high_confidence(self):
        steps = [{"step_no": 1, "action": "click", "outcome": {"action_effect": "blocked_by_policy"}}]
        pr = _pr(status="finished_failure", final={"has_password_input": False}, steps=steps)
        j = outcome_judge.judge_outcome(SPEC, pr, llm_call=_criteria_llm("unclear"))
        self.assertEqual((j["verdict"], j["blocked_reason"]), ("BLOCKED", "policy_click"))
        self.assertEqual(outcome_judge.classify_failure(pr, j)["confidence"], "high")

    def test_reconcile_old_false_blocked_record(self):
        old = {"judgement": {"verdict": "BLOCKED", "criteria_results": [{"met": "no"}],
                             "notes": ["최종 화면이 로그인 화면이거나 안전 정책 차단으로 실행이 막혔습니다."]},
               "failure_classification": {"category": "access_restriction"}}
        r = outcome_judge.reconcile(old, _pr())
        self.assertEqual(r["judgement"]["verdict"], "FAILURE")
        self.assertEqual(r["failure_classification"]["category"], "reasoning_error")
        self.assertEqual(r["reconciled"]["from"], "BLOCKED")
        self.assertEqual(old["judgement"]["verdict"], "BLOCKED")  # 저장본(입력)은 바꾸지 않는다
        v = result_view.build_verdict(r, _pr())
        self.assertEqual(v["title"], "도달하지 못함")

    def test_real_blocked_record_keeps_reason_title(self):
        steps = [{"step_no": 1, "action": "click", "outcome": {"action_effect": "blocked_by_policy"}}]
        r = outcome_judge.reconcile({"judgement": {"verdict": "BLOCKED", "criteria_results": []}}, _pr(steps=steps))
        self.assertEqual(result_view.build_verdict(r, None)["title"], "안전 정책으로 중단")
        login = _pr(final={"url": "https://ex.example/login", "title": "Sign in"})
        r = outcome_judge.reconcile({"judgement": {"verdict": "BLOCKED", "criteria_results": []}}, login)
        self.assertEqual(result_view.build_verdict(r, None)["title"], "로그인 화면에서 중단")


class AccountGatewayTest(unittest.TestCase):
    def reason(self, text="", href=""):
        return browser_safety.check_action("click", {"text": text, "href": href}).reason

    def test_common_account_actions_are_blocked(self):
        for text in ("비밀번호 찾기", "아이디/비밀번호 찾기", "ID/PW 찾기", "본인인증", "휴대폰 인증", "간편로그인", "공동인증서",
                     "2단계 인증", "Forgot password?", "Reset your password", "Verify your identity", "Single sign-on", "OTP"):
            self.assertEqual(self.reason(text), "risky_label", text)
        for href in ("/member/loginForm.do", "/user/findPw.do", "/find_id", "/auth/kakao", "/sso/start", "/account/recover"):
            self.assertEqual(self.reason("이동", href), "risky_href", href)

    def test_words_containing_account_terms_are_not_blocked(self):
        for text, href in (("Designing courses", "/designing"), ("카탈로그", "/catalogindex"), ("Lesson plans", "/lesson"),
                           ("Blog in English", "/blog"), ("학사일정", "/schedule"), ("My Account", "/mypage")):
            self.assertEqual(self.reason(text, href), "no_risk_signal", text)


class Bm25ParityTest(unittest.TestCase):
    def test_scores_match_rank_bm25(self):
        rank_bm25 = pytest.importorskip("rank_bm25")
        _, _, rows, ours = guidelines._load()
        ref = rank_bm25.BM25Okapi([r[2] for r in rows])
        for q in guidelines.FINDING_QUERY.values():
            toks = guidelines.tokenize(q)
            for a, b in zip(ours.get_scores(toks), ref.get_scores(toks)):
                self.assertAlmostEqual(a, b, places=9)


class CardFileTest(unittest.TestCase):
    def test_cards_are_complete_and_quote_corpus_verbatim(self):
        data = json.loads(guidelines.CARDS_PATH.read_text(encoding="utf-8"))
        self.assertTrue(8 <= len(data["cards"]) <= 12)
        parents = {}
        if CORPUS_ZIP.exists():
            with zipfile.ZipFile(CORPUS_ZIP) as zf:
                raw = zf.read("DETOUR_UX_Knowledge_RAG_v01_minimum_corpus/knowledge_parents.jsonl").decode("utf-8")
                parents = {p["parent_id"]: p for p in map(json.loads, filter(None, raw.splitlines()))}
        for c in data["cards"]:
            s, d = c["source"], c["detour"]
            for key in ("url", "version", "organization", "authority", "attribution"):
                self.assertTrue(s.get(key), (c["card_id"], key))
            for key in ("applies_to", "applies_when_ko", "required_evidence", "exceptions_ko", "recommendation_ko"):
                self.assertTrue(d.get(key), (c["card_id"], key))
            self.assertTrue(set(d["required_evidence"]) <= set(guidelines.EVIDENCE_TEXT), c["card_id"])
            self.assertTrue(set(d["applies_to"]) <= set(guidelines.FINDING_QUERY), c["card_id"])
            if parents:
                for e in c["excerpts"]:
                    self.assertIn(e, parents[s["parent_id"]]["raw_text"], c["card_id"])


RUN = {"path_result": {"steps": [{"step_no": 1, "action": "click", "screenshot_path": "s.png",
                                  "outcome": {"url_changed": False, "after_url": "https://ex.example/a"}}]},
       "criteria_checked": True}


def _f(code, role=None, basis="estimated", text="자료실"):
    return {"code": code, "basis": basis, "steps": [1], "element": {"text": text, "role": role}}


class MatchTest(unittest.TestCase):
    def ids(self, f):
        return [c["card_id"] for c in guidelines.match(f, RUN)["cards"]]

    def test_label_cards_follow_element_kind(self):
        link, button, unknown = (self.ids(_f("label_unclear", r)) for r in ("link", "button", None))
        self.assertIn("WCAG22-2.4.4-LINK-PURPOSE", link)
        self.assertNotIn("KRDS-BUTTON-LABEL-VERB", link)
        self.assertIn("KRDS-BUTTON-LABEL-VERB", button)
        self.assertNotIn("WCAG22-2.4.4-LINK-PURPOSE", button)
        self.assertNotIn("WCAG22-2.4.4-LINK-PURPOSE", unknown)
        self.assertNotIn("KRDS-BUTTON-LABEL-VERB", unknown)

    def test_no_forced_link_when_knowledge_has_no_card(self):
        for code in ("click_failed", "new_window"):
            g = guidelines.match(_f(code, "link", "measured"), RUN)
            self.assertEqual(g["cards"], [])
            self.assertIn("없습니다", g["none_reason"])

    def test_method_findings_get_no_guideline_section(self):
        for code in ("policy_block", "login_wall", "env_issue", "zero_click", "clean_success", "indeterminate"):
            self.assertIsNone(guidelines.match(_f(code), RUN))

    def test_never_claims_violation(self):
        for code in guidelines.FINDING_QUERY:
            for c in guidelines.match(_f(code, "link"), RUN)["cards"]:
                self.assertIn(c["status"], ("supported", "needs_evidence"))
                if c["normative"]:
                    self.assertIn("판정하지 않았", c["caution"])
                    self.assertEqual(c["status"], "needs_evidence")  # 문맥·사람 확인 없이 WCAG 근거 확인으로 올리지 않는다

    def test_estimated_finding_lists_its_gap_and_measured_can_be_supported(self):
        est = guidelines.match(_f("label_unclear", "link"), RUN)["cards"][0]
        self.assertIn("추정", " ".join(est["gaps"]))
        measured = guidelines.match(_f("no_change", "link", "measured"), RUN)["cards"][0]
        self.assertEqual((measured["card_id"], measured["status"]), ("COGA-4.2.5-CLEAR-CONTROLS", "supported"))
        self.assertEqual(measured["evidence_missing"], [])


if __name__ == "__main__":
    unittest.main()
