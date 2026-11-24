"""AI 진단 신뢰성(D-064) 단위 회귀. 가짜 기록만 쓰고 외부 접속·유료 호출 없음.

근거 사례: 운영 네이버 진단 D20261116T230702_4cf528(2026-11-17).
- T-001 '궁금한 주제를 검색해 관련 결과를 확인한다': 글자 입력이 필요한 과제, 'AI 검색' 뒤 자동화 차단 화면, '제한 해제' 클릭.
- T-002 '관심 있는 뉴스를 찾아 기사 내용을 확인한다': 대상 모호, 관찰 뒤 다시 그려진 기사 링크 클릭 시간 초과.
에이전트 실패를 사이트 UX 문제로 바꾸지 않는지, 모호·입력 과제를 막는지, 사람 테스트가 AI 결과와 따로 기록되는지 확인한다.
"""
import json
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from src import (browser_safety, challenge, community_hub, diagnosis, first_click, outcome_judge, quick_ux, result_view,
                 task_validator)

SEARCH = "궁금한 주제를 검색해 관련 결과를 확인한다."
NEWS = "관심 있는 뉴스를 찾아 기사 내용을 확인한다."
LOCATOR_TIMEOUT = ("step 2에서 element_id='E-0034' 클릭에 실패했습니다: Locator.click: Timeout 10000ms exceeded.\n"
                   "Call log:\n  - waiting for locator(\"[data-pe-step-id=\\\"E-0034\\\"]\").first\n")


def _pr(task, status, steps, **kw):
    return {"task": task, "status": status, "steps": steps, "path_run_id": "PR-T", "success": False,
            "final_state": {"captured": True, "url": "https://site.example/", "title": "Site", "headings": [],
                            "visible_text_excerpt": "Site 검색"}, **kw}


def _click(no, text, effect="navigation", url="https://site.example/", **out):
    return {"step_no": no, "url": url, "action": "click", "element_id": f"E-{no:04d}", "element_text": text,
            "outcome": {"action_effect": effect, **out}}


FAIL = {"step_no": 9, "url": "https://site.example/", "action": "finish_failure", "element_id": None, "element_text": None}


def _judge(verdict="FAILURE"):
    return {"verdict": verdict, "verification_level": "llm_with_code_quote_check", "notes": []}


class TaskRulesTest(unittest.TestCase):
    def test_text_input_and_vague_targets_are_detected(self):
        self.assertTrue(task_validator.needs_text_input(SEARCH))
        self.assertEqual(task_validator.vague_target(SEARCH), "궁금한")
        self.assertFalse(task_validator.needs_text_input(NEWS))
        self.assertEqual(task_validator.vague_target(NEWS), "관심 있는")
        for ok in ("검색창 위치를 찾는다", "인기 검색어 순위를 확인한다", "고객센터 운영시간을 확인한다", "이번 학기 수강신청 일정을 찾는다"):
            self.assertFalse(task_validator.needs_text_input(ok), ok)
            self.assertIsNone(task_validator.vague_target(ok), ok)
        # '원하는'이 다른 낱말 안에 들어 있으면 막연한 말이 아니다(D-079: '지원하는 예방접종 사업'이 거절되던 문제)
        for ok in ("나라가 비용을 지원하는 예방접종 사업을 찾는다", "삭제한 글을 복원하는 방법을 찾는다", "국민청원하는 절차를 찾는다"):
            self.assertIsNone(task_validator.vague_target(ok), ok)
        self.assertEqual(task_validator.vague_target("원하는 상품을 고른다"), "원하는")
        self.assertEqual(task_validator.vague_target("내가 원하는 강의를 찾는다"), "원하는")

    def test_rules_reject_unrunnable_tasks_but_keep_reasons(self):
        for goal, code in ((SEARCH, "needs_text_input"), (NEWS, "vague_target")):
            r = task_validator.check_task_rules({"task": goal, "evidence_ids": ["E-0001"]}, [], {"E-0001"}, [])
            self.assertIn(code, r["issues"], goal)
        # 정량 분석에서 걸러지지 않던 제출형 과제(오류 신고·등록 진행)
        for goal in ("서비스 이용 중 문제를 고객센터에 문의하거나 오류를 신고한다", "작품 갤러리 등록을 진행한다"):
            self.assertTrue(task_validator.requires_restricted_action(goal), goal)
        self.assertFalse(task_validator.requires_restricted_action("고객센터에 문의하는 방법을 확인한다"))

    def test_subjective_success_criteria_get_a_warning(self):
        crit = {"success_criteria": [{"criterion": "해당 주제와 관련된 결과가 표시되어 있다", "observable_signal": "결과"}]}
        out = task_validator.validate_tasks(
            {"run_id": "R", "task_candidates": [{"task_id": "T-001", "task": "고객센터 운영시간을 확인한다", "evidence_ids": ["E-0001"]}]},
            {"elements": [{"element_id": "E-0001", "text": "고객센터"}], "content_blocks": [], "page": {"url": "https://s.example/"}},
            llm_call=lambda *a: crit)
        spec = out["task_specs"][0]
        self.assertIn("subjective_criterion", spec["validation"]["warnings"])
        self.assertEqual(spec["status"], "needs_review")


class FailureClassificationTest(unittest.TestCase):
    def classify(self, pr, verdict="FAILURE"):
        return outcome_judge.classify_failure(pr, _judge(verdict))

    def test_naver_search_task_is_a_task_definition_problem_not_ux(self):
        pr = _pr(SEARCH, "finished_failure", [_click(1, None, "dom_changed"), _click(2, "AI 검색"), _click(3, "제한 해제"), FAIL])
        fc = self.classify(pr, "INDETERMINATE")
        self.assertEqual(fc["category"], "task_specification_error")
        self.assertIn("클릭만", fc["rationale"])
        self.assertTrue(any("automation_blocked" in a for a in fc["alternative_explanations"]))

    def test_security_control_or_block_page_means_automation_blocked(self):
        pr = _pr("고객센터 운영시간을 확인한다", "finished_failure", [_click(1, "제한 해제"), FAIL])
        self.assertEqual(self.classify(pr)["category"], "automation_blocked")
        pr = _pr("고객센터 운영시간을 확인한다", "blocked_by_site", [], site_block={"matched": "검색 서비스 이용이 제한"})
        fc = self.classify(pr)
        self.assertEqual((fc["category"], fc["confidence"]), ("automation_blocked", "high"))

    def test_rerendered_element_click_failure_is_automation_not_ux(self):
        pr = _pr("오늘의 경제 뉴스 첫 기사를 연다", "error", [_click(1, None, "dom_changed"), _click(2, "트럼프 기사", "error")],
                 stop_reason=LOCATOR_TIMEOUT)
        fc = self.classify(pr)
        self.assertEqual(fc["category"], "action_execution_error")
        self.assertEqual(fc["signals"]["click_error_kinds"], ["element_not_found"])
        self.assertFalse(any("ux" in a.lower() for a in fc["alternative_explanations"]))

    def test_covered_click_keeps_a_site_candidate_alternative(self):
        pr = _pr("요금제를 비교한다", "error", [_click(1, "요금", "error", click_error_kind="covered")])
        fc = self.classify(pr)
        self.assertTrue(any("potential_ux_friction" in a for a in fc["alternative_explanations"]))

    def test_plain_navigation_failure_is_not_turned_into_a_ux_problem(self):
        pr = _pr("요금제를 비교한다", "finished_failure", [_click(1, "회사 소개"), FAIL])
        fc = self.classify(pr)
        self.assertEqual(fc["category"], "unknown_ambiguous")
        self.assertIn("근거", fc["rationale"])
        pr = _pr("요금제를 비교한다", "finished_failure", [_click(1, "요금", "no_observable_change"), FAIL])
        self.assertEqual(self.classify(pr)["category"], "potential_ux_friction")  # 사이트 쪽 관찰 근거가 있을 때만

    def test_sparse_first_observation_is_an_observation_failure(self):
        pr = _pr("요금제를 비교한다", "finished_failure", [_click(1, None, "dom_changed"), _click(2, "요금", "navigation"), FAIL],
                 conditions={"observed_element_counts": [3, 160, 40]})
        self.assertEqual(self.classify(pr)["category"], "observation_failure")

    def test_quote_with_prompt_label_is_verified(self):
        fs = {"title": "NAVER", "url": "https://www.naver.com/", "headings": [], "visible_text_excerpt": "NAVER 검색 AI 검색"}
        self.assertTrue(outcome_judge._quote_found("제목: NAVER … 검색", fs))
        self.assertFalse(outcome_judge._quote_found("제목: 검색 결과 없음", fs))


class AutomationBlockTest(unittest.TestCase):
    def test_block_page_detection_needs_strong_text_and_a_simple_page(self):
        text = "검색 서비스 이용이 제한되었습니다. 보안 절차를 통과하면 검색 서비스를 정상적으로 이용하실 수 있습니다."
        self.assertIsNotNone(browser_safety.detect_automation_block("네이버 검색", text, 2))
        self.assertIsNone(browser_safety.detect_automation_block("네이버 검색", text, 120))  # 큰 페이지 본문 속 문구는 아님
        self.assertIsNone(browser_safety.detect_automation_block("문의하기", "이 사이트는 reCAPTCHA로 보호됩니다", 5))
        self.assertIsNotNone(browser_safety.detect_automation_block("Access Denied", "", 1))


class ReportOriginTest(unittest.TestCase):
    def view(self, pr, verdict="FAILURE", category=None):
        j = {"judgement": {"verdict": verdict, "criteria_results": [], "verification_level": "llm_with_code_quote_check"}}
        j["failure_classification"] = outcome_judge.classify_failure(pr, j["judgement"])
        return result_view.build_result_view({"path_result": pr, "judgement": j, "friction": None}, lambda f: f)

    def test_agent_failures_are_not_site_findings_and_get_no_guidelines(self):
        steps = [_click(1, "회사 소개"), _click(2, "홈", url="https://site.example/about"),
                 _click(3, "트럼프 기사", "error", url="https://site.example/")]
        pr = _pr("오늘의 경제 뉴스 첫 기사를 연다", "error", steps, stop_reason=LOCATOR_TIMEOUT)
        findings = self.view(pr)["findings"]
        by_code = {f["code"]: f for f in findings}
        self.assertEqual(by_code["click_failed"]["origin"], "agent")
        self.assertNotIn("팝업", by_code["click_failed"]["suggestion"])  # 근거 없는 '가림' 확인 권고를 하지 않는다
        self.assertIsNone(by_code["click_failed"]["guidelines"])
        for f in findings:
            if f["origin"] != "site":
                self.assertIsNone(f["guidelines"], f["code"])

    def test_report_top_issues_only_show_site_candidates(self):
        agent = {"title": "자동화 클릭이 실행되지 않았습니다", "basis": "measured", "origin": "agent", "origin_text": "에이전트·자동화 기록",
                 "code": "click_failed", "evidence": ""}
        site = {"title": "눌러도 변화가 관측되지 않은 요소가 있었습니다", "basis": "measured", "origin": "site", "code": "no_change",
                "origin_text": "사이트 확인 후보", "evidence": ""}
        diag = {"diagnosis_id": "D1", "status": "completed", "url": "https://s.example/",
                "tasks": [{"task_id": "T-001", "goal": "g", "status": "done", "path_run_id": "P1", "enabled": True}]}
        out = {"kind": "not_reached", "verdict": {}, "findings": [agent, site], "behavior": {}, "journey": [], "arrival": None,
               "review": None}
        with mock.patch.object(diagnosis, "task_outcome", return_value=out):
            rep = diagnosis.build_report(Path("."), diag)
        self.assertEqual([f["code"] for f in rep["top_issues"]], ["no_change"])
        self.assertEqual([f["code"] for f in rep["run_notes"]], ["click_failed"])
        report = {"rows": [{"task": diag["tasks"][0], "outcome": {"findings": [{**agent, "no": 1}, {**site, "no": 2}]}}]}
        self.assertEqual([f["code"] for f in community_hub.published_findings(report)], ["no_change"])


class QuickUxTest(unittest.TestCase):
    def evidence(self):
        def el(i, text, href, x, y, w=80, h=30, **kw):
            return {"element_id": f"E-{i:04d}", "tag": "a", "role": "link", "text": text, "aria_label": None, "href": href,
                    "visible": True, "in_viewport": True, "is_interactive": True,
                    "bounding_box": {"x": x, "y": y, "width": w, "height": h}, **kw}
        return {"page": {"url": "https://www.naver.com/", "title": "NAVER", "viewport": {"width": 1280, "height": 800}},
                "elements": [el(1, "", "https://www.naver.com/", 317, 93, 68, 58), el(2, "NAVER", "https://www.naver.com/", 317, 93),
                             el(3, "더보기", "https://news.example/more", 10, 300, section_heading="뉴스스탠드"),
                             el(4, "메일", "https://mail.naver.com/?a=1", 400, 200), el(5, "메일", "https://mail.naver.com/?b=2", 500, 200)],
                "content_blocks": [{"tag": "li", "text": "기사"}]}

    def test_no_unverifiable_h1_finding_and_no_unrelated_example_code(self):
        r = quick_ux.check(self.evidence())
        keys = [f["key"] for f in r["findings"]]
        self.assertNotIn("h1", keys)  # 숨긴 h1은 관찰 기록에 없다 → '확인하지 못함'
        self.assertTrue(any("h1" in x for x in r["not_checked"]))
        self.assertNotIn("dup", keys)  # 쿼리만 다른 주소는 같은 목적지
        blob = json.dumps(r["findings"], ensure_ascii=False)
        for fixed in ("공지사항", "예시대학교", "학부", "대학원", "검색 열기"):
            self.assertNotIn(fixed, blob)
        nameless = next(f for f in r["findings"] if f["key"] == "nameless")
        self.assertEqual(nameless["verify"], "사람 확인 필요")
        self.assertIn("https://www.naver.com/", nameless["code"])  # 이 페이지의 실제 요소로만 예시
        generic = next(f for f in r["findings"] if f["key"] == "generic")
        self.assertIn("뉴스스탠드 더보기", generic["code"])
        for f in r["findings"]:
            for k in ("fact", "impact", "basis", "exceptions", "fix", "verify"):
                self.assertTrue(f[k], (f["key"], k))


class TaskReviewCheckViewTest(unittest.TestCase):
    """D-074 과제 검토 '첫 화면 점검' 표시값: 같은 글자·다른 주소만 있으면 사람이 확인할 항목은 0개, 예전 결과도 그린다."""

    def evidence(self):
        def el(i, text, href, x, y, w=120, h=30):
            return {"element_id": f"E-{i:04d}", "tag": "a", "role": "link", "text": text, "href": href, "visible": True,
                    "in_viewport": True, "is_interactive": True, "bounding_box": {"x": x, "y": y, "width": w, "height": h}}
        below = {**el(2, "주문 조회", "https://shop.example/track", 10, 900), "in_viewport": False}  # 스크롤해야 보이는 요소
        return {"page": {"url": "https://shop.example/", "title": "예시 상점 - 주문", "viewport": {"width": 1280, "height": 800}},
                "elements": [el(1, "주문 조회", "https://shop.example/orders", 10, 10), below],
                "content_blocks": [{"tag": "h1", "text": "예시 상점"}]}

    def test_dup_only_is_extra_not_counted(self):
        q = quick_ux.check(self.evidence())
        self.assertEqual([f["key"] for f in q["findings"]], ["dup"])  # 판정(점검 결과)은 그대로
        v = quick_ux.review_view(q)
        self.assertEqual(v["found"], [])
        self.assertEqual(v["dup"]["key"], "dup")
        self.assertEqual(v["interactive"], 2)
        self.assertEqual([e["no"] for e in v["dup"]["evidence"]], [1, None])  # 첫 화면 밖 요소는 번호 없음

    def test_old_result_without_new_fields(self):
        q = quick_ux.check(self.evidence())
        q.pop("counts")
        for f in q["findings"]:
            f.pop("verify")
        v = quick_ux.review_view(q)
        self.assertIsNone(v["interactive"])
        self.assertEqual(v["dup"]["verify"], "사람 확인 필요")  # 예전 키(certainty)로 대신 읽는다
        self.assertIsNone(quick_ux.review_view(None))


class QuotaRefundTest(unittest.TestCase):
    def test_site_blocked_tasks_are_refunded_like_access_blocked_preparation(self):
        from src import cloud_runner

        blocked = {"status": "done", "executor_status": "blocked_by_site"}
        self.assertTrue(cloud_runner.no_result({"status": "completed", "tasks": [blocked, blocked]}))
        self.assertFalse(cloud_runner.no_result({"status": "completed",
                                                 "tasks": [blocked, {"status": "done", "executor_status": "finished_failure"}]}))
        self.assertTrue(cloud_runner.no_result({"status": "failed", "tasks": []}))


class HumanTestForFailedTasksTest(unittest.TestCase):
    """AI가 실패했거나 수행할 수 없던 과제도 사람 테스트(첫 클릭)로 만들 수 있고, 사람 결과는 AI 결과와 따로 남는다."""

    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="fc_trust_"))
        obs = self.root / "data" / "runs" / "OBS1"
        obs.mkdir(parents=True)
        (obs / "screenshot.png").write_bytes(b"\x89PNG\r\n\x1a\n")
        els = [{"element_id": "E-0001", "tag": "a", "role": "link", "text": "고객센터", "href": "https://s.example/help",
                "visible": True, "in_viewport": True, "is_interactive": True, "bounding_box": {"x": 10, "y": 10, "width": 100, "height": 30}},
               {"element_id": "E-0002", "tag": "input", "role": "combobox", "text": "", "placeholder": "검색어", "href": None,
                "visible": True, "in_viewport": True, "is_interactive": True, "bounding_box": {"x": 200, "y": 10, "width": 400, "height": 40}}]
        (obs / "evidence.json").write_text(json.dumps({"page": {"url": "https://s.example/", "viewport": {"width": 1280, "height": 800}},
                                                       "elements": els, "content_blocks": []}), encoding="utf-8")
        pr = self.root / "data" / "path_runs" / "PR1"
        (pr / "steps").mkdir(parents=True)
        (pr / "steps" / "step_001.json").write_text(json.dumps({"elements": els}), encoding="utf-8")
        (pr / "path_result.json").write_text(json.dumps(_pr("고객센터 운영시간을 확인한다", "finished_failure",
                                                             [_click(1, "고객센터"), FAIL], path_run_id="PR1")), encoding="utf-8")
        jd = self.root / "data" / "judgements" / "PR1"
        jd.mkdir(parents=True)
        (jd / "judgement.json").write_text(json.dumps({"judgement": _judge("FAILURE")}), encoding="utf-8")
        self.diag = {"diagnosis_id": "D20261117T000000_abcdef", "observation_run_id": "OBS1", "url": "https://s.example/",
                     "status": "completed", "visibility": "community",
                     "tasks": [{"task_id": "T-001", "goal": SEARCH, "status": "rejected", "enabled": False,
                                "validation": {"status": "rejected", "issues": ["needs_text_input", "vague_target"]}},
                               {"task_id": "T-002", "goal": "고객센터 운영시간을 확인한다", "status": "done", "path_run_id": "PR1",
                                "enabled": True, "validation": {"status": "accepted", "issues": []}},
                               {"task_id": "T-003", "goal": "회원가입을 한다", "status": "rejected",
                                "validation": {"status": "rejected", "issues": ["requires_restricted_action"]}}]}
        self.pub = mock.patch.object(community_hub, "is_public", return_value=True)
        self.pub.start()

    def tearDown(self):
        self.pub.stop()
        shutil.rmtree(self.root, ignore_errors=True)

    def test_failed_and_unrunnable_tasks_are_offered_without_ai_answer(self):
        rows = {r["task"]["task_id"]: r for r in first_click.setup(self.root, self.diag)["rows"]}
        self.assertEqual(set(rows), {"T-001", "T-002"})  # 로그인·제출 과제는 사람 테스트로도 내지 않는다
        self.assertTrue(rows["T-001"]["ok"] and rows["T-001"]["needs_edit"])
        self.assertEqual(rows["T-002"]["ai_outcome"]["kind"], "not_reached")
        self.assertEqual(rows["T-002"]["suggest"], [])  # AI가 도달하지 못한 경로의 첫 클릭을 정답으로 권하지 않는다
        self.assertEqual(challenge.eligibility(self.root, self.diag, self.diag["tasks"][0])["reason"], "agent_unrunnable")
        self.assertEqual(challenge.eligibility(self.root, self.diag, self.diag["tasks"][1])["reason"], "ai_failed")

    def test_owner_must_make_vague_goal_concrete_and_task_success_stays_unmeasured(self):
        with self.assertRaises(challenge.ChallengeError):
            first_click.create(self.root, self.diag, "T-001", ["E-0002"], "owner")  # '궁금한' 그대로는 안 된다
        cid = first_click.create(self.root, self.diag, "T-001", ["E-0002"], "owner",
                                 goal="오늘 날씨를 검색창으로 찾아본다", criteria="날씨 검색 결과 화면이 열린다\n\n")
        ch = challenge.get(self.root, cid)
        snap = ch["snapshot"]
        self.assertEqual(ch["goal"], "오늘 날씨를 검색창으로 찾아본다")
        self.assertEqual((snap["goal_source"], snap["original_goal"]), ("owner_edited", SEARCH))
        self.assertEqual(snap["owner_criteria"], ["날씨 검색 결과 화면이 열린다"])
        self.assertEqual((snap["human_task_success"], snap["destination"]["status"]), ("not_measured", "unverified"))
        self.assertEqual(self.diag["tasks"][0]["goal"], SEARCH)  # 진단 원본은 바꾸지 않는다
        self.assertEqual(first_click.create(self.root, self.diag, "T-001", ["E-0002"], "owner",
                                            goal="오늘 날씨를 검색창으로 찾아본다"), cid)  # 같은 과제에 테스트가 둘 생기지 않는다

    def test_human_first_click_is_recorded_separately_and_too_fast_time_fails(self):
        cid = first_click.create(self.root, self.diag, "T-002", ["E-0001"], "owner")
        ch = challenge.get(self.root, cid)
        aid = first_click.start(self.root, ch, "p1", "first_time", True, {"share_stats": False})
        with challenge._db(self.root) as conn:
            a = dict(conn.execute("SELECT * FROM challenge_attempts WHERE id = ?", (aid,)).fetchone())
        self.assertEqual(a["outcome_basis"], "owner_target")
        r = first_click.record_click(self.root, ch, a, 60, 25, 1)  # 1ms: 사람의 반응으로 볼 수 없음(리뷰 L-2)
        self.assertEqual((r["result"], r["time_check"]), ("hit", "failed"))  # 정답 여부는 그대로, 시간만 검증 실패
        self.assertIsNone(r["first_click_ms"])
        self.assertEqual(ch["snapshot"]["ai_outcome"]["kind"], "not_reached")  # AI 결과는 사람 결과와 따로


if __name__ == "__main__":
    unittest.main()
