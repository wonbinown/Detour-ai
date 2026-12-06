"""D-110: 잡코리아 진단에서 실패처럼 보이던 원인(느슨한 판정, 오류로 끝난 충족, 페이지 이동 표시, 가로챈 클릭, 같은 팝업 반복) 회귀 테스트."""
from src import diagnosis, outcome_judge, result_view

FS = {"captured": True, "url": "https://www.jobkorea.co.kr/", "title": "잡코리아",
      "headings": ["인기 공고"], "visible_text_excerpt": "잡코리아 회원가입 이벤트 지역 전체 직무 전체 " + "가" * 300 + " 인기 공고 서울 강남구 백엔드 개발자 경력 3년 이상"}


def test_far_apart_and_default_value_quotes_are_not_evidence():
    assert outcome_judge.quote_check("잡코리아 회원가입 이벤트 … 서울 강남구 백엔드 개발자", FS) == (False, "far_apart")
    assert outcome_judge.quote_check("지역 전체 … 서울 강남구 백엔드 개발자", FS) == (False, "default_value")
    assert outcome_judge.quote_check("지역 전체", FS) == (False, "default_value")
    assert outcome_judge.quote_check("서울 강남구 백엔드 개발자 … 경력 3년 이상", FS) == (True, None)


def _pr(steps, final_url="https://www.jobkorea.co.kr/", status="success"):
    return {"start_url": "https://www.jobkorea.co.kr/", "status": status, "steps": steps,
            "final_state": {**FS, "url": final_url}}


def test_condition_criterion_without_any_change_is_not_met():
    spec = {"goal": "서울 지역 개발 공고를 찾는다", "success_criteria": [
        {"criterion_id": "SC-1", "criterion": "지역 조건이 서울로 선택된 공고 목록이 보인다", "observable_signal": "서울"}]}
    llm = lambda s, u, schema: {"criteria": [{"criterion_id": "SC-1", "met": "yes", "evidence_quote": "서울 강남구 백엔드 개발자", "reason": "r"}]}
    stuck = _pr([{"step_no": 1, "action": "click", "outcome": {"action_effect": "error"}}], status="error")
    j = outcome_judge.judge_outcome(spec, stuck, llm_call=llm)
    assert j["verdict"] == "FAILURE" and j["criteria_results"][0]["quote_problem"] == "no_condition_change"
    moved = _pr([{"step_no": 1, "action": "click", "outcome": {"action_effect": "navigation", "url_changed": True}}],
                final_url="https://www.jobkorea.co.kr/recruit/joblist?local=I000")
    assert outcome_judge.judge_outcome(spec, moved, llm_call=llm)["verdict"] == "SUCCESS"


def test_success_after_executor_error_needs_recheck_and_same_page_is_start_page():
    j = {"judgement": {"verdict": "SUCCESS", "criteria_results": []}}
    v = result_view.build_verdict(j, _pr([{"step_no": 1, "url": "https://www.jobkorea.co.kr/", "action": "click", "outcome": {"action_effect": "dom_changed"}}], status="error"))
    assert v["needs_recheck"] and v["title"] == "재확인 필요" and v["moved"] is False
    assert diagnosis.outcome_bucket("reached", "SUCCESS", moved=False) == "met_on_start"
    assert diagnosis.outcome_bucket("reached", "SUCCESS", moved=True) == "met_after_move"
    sm = diagnosis.report_summary({"met_after_move": 1, "recheck": 1})
    assert (sm["total"], sm["met"]) == (2, 1) and any(c["key"] == "recheck" and c["tone"] == "hold" for c in sm["chips"])


def test_same_popup_finding_is_merged_across_tasks():
    f = {"code": "popup_overlay", "title": "팝업이 화면을 가렸습니다", "evidence": "1개 단계에서 ‘쿠폰’ 팝업이 열려 있었습니다.", "basis": "measured"}
    out = diagnosis.merge_same_findings([{**f, "task_id": "T-001", "goal": "공고 찾기"}, {**f, "task_id": "T-002", "goal": "기업 찾기"},
                                         {"code": "no_change", "title": "x", "evidence": "e", "basis": "measured", "task_id": "T-001", "goal": "공고 찾기"}])
    assert len(out) == 2 and out[0]["evidence"].startswith("과제 2개에서") and out[0]["goal"] == "공고 찾기, 기업 찾기"


def test_same_dropdown_interception_is_an_automation_note_not_a_site_issue():
    steps = [{"step_no": 1, "url": "https://www.jobkorea.co.kr/", "action": "click", "element_text": "지역 선택",
              "outcome": {"action_effect": "error", "click_error_kind": "covered",
                          "intercept": {"interceptor": "span.cover", "same_dropdown": True}}},
             {"step_no": 2, "url": "https://www.jobkorea.co.kr/", "action": "finish_failure", "outcome": None}]
    v = {"code": "FAILURE", "navigation_required": True, "zero_click_confirmed": False}
    f = next(x for x in result_view.build_findings({"steps": steps}, v, None, None) if "가로챘" in x["title"])
    assert f["code"] == "click_covered_auto" and f["origin"] == "agent"
