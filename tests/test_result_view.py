"""결과 다시 보기(/runs, /runs/<id>)와 결과 view model.

사용자가 실제로 겪은 문제: 웹 화면에서 지난 실행 결과를 열 방법이 없었다(2026-10-29).
"""

import json
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import pytest

from src import result_view, web_app

pytestmark = pytest.mark.unit

PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 32


def _write_run(root: Path, pid: str, *, model="gpt-test", verdict="SUCCESS", clicks=1, judged=True):
    run_dir = root / "data" / "path_runs" / pid
    run_dir.mkdir(parents=True)
    steps = []
    if clicks:
        steps.append({"step_no": 1, "url": "https://s.example/", "title": "홈", "action": "click", "element_id": "E-1",
                      "element_text": "요금제", "reason": "요금 확인", "outcome": {"action_effect": "navigation"}})
    steps.append({"step_no": len(steps) + 1, "url": "https://s.example/plans", "title": "요금제", "action": "finish_success",
                  "element_id": None, "element_text": None, "reason": "도달", "outcome": None})
    pr = {"path_run_id": pid, "task": "요금제를 비교한다", "model": model, "start_url": "https://s.example/",
          "status": "success", "success": True, "stop_reason": "도달", "total_steps": len(steps),
          "started_at": "2026-10-29T12:00:00+00:00", "total_duration_ms": 9000, "steps": steps,
          "final_state": {"captured": True, "url": "https://s.example/plans", "title": "요금제", "screenshot_path": "x"}}
    (run_dir / "path_result.json").write_text(json.dumps(pr, ensure_ascii=False), encoding="utf-8")
    (run_dir / "final.png").write_bytes(PNG)
    (run_dir / "step_001.png").write_bytes(PNG)
    if judged:
        jd = root / "data" / "judgements" / pid
        jd.mkdir(parents=True)
        (jd / "judgement.json").write_text(json.dumps({
            "judgement": {"verdict": verdict, "verification_level": "llm_with_code_quote_check",
                          "criteria_results": [{"criterion": "요금표가 보인다", "met": "yes", "evidence_quote": "월 9,900원"}],
                          "notes": []},
            "failure_classification": {"category": None},
            "human_review": {"status": "not_reviewed"},
        }, ensure_ascii=False), encoding="utf-8")
        fd = root / "data" / "friction_analysis" / pid
        fd.mkdir(parents=True)
        (fd / "friction_result.json").write_text(json.dumps({
            "scoring_version": "heuristic_v0.2", "summary": "s",
            "task_outcome": {"navigation_required": clicks > 0},
            "overall": {"composite_status": "computed_heuristic_unvalidated" if clicks else "withheld_no_navigation_required",
                        "estimated_ux_ease": 70 if clicks else None, "estimated_ux_friction": 30 if clicks else None,
                        "analysis_complete": True},
            "navigation_effort_detail": {"step_count": len(steps), "click_count": clicks, "no_effect_count": 0,
                                         "backtracking_count": 0, "repeated_count": 0, "blocked_by_policy_count": 0},
            "steps": [],
        }, ensure_ascii=False), encoding="utf-8")


class ResultViewTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        p = patch("src.web_app.PROJECT_ROOT", self.root)
        p.start()
        self.addCleanup(p.stop)
        self.addCleanup(shutil.rmtree, self.root, True)
        self.client = web_app.app.test_client()

    def test_runs_lists_newest_first_and_marks_mock_and_legacy(self):
        _write_run(self.root, "20261001T000000Z_old", judged=False, model="gemini-3.1-flash-lite")
        _write_run(self.root, "20261029T000000Z_new")
        _write_run(self.root, "20261020T000000Z_fake", model="fake-deterministic")
        rows = result_view.list_runs(self.root)
        self.assertEqual([r["path_run_id"] for r in rows],
                         ["20261029T000000Z_new", "20261020T000000Z_fake", "20261001T000000Z_old"])
        self.assertTrue(rows[1]["mock"])
        self.assertEqual(rows[2]["verdict_title"], "독립 판정 없음")
        body = self.client.get("/runs").data.decode("utf-8")
        self.assertIn("요금제를 비교한다", body)
        self.assertIn("MOCK", body)
        self.assertIn("/runs/20261029T000000Z_new", body)

    def test_run_detail_shows_verdict_journey_and_arrival(self):
        _write_run(self.root, "20261029T000000Z_new")
        body = self.client.get("/runs/20261029T000000Z_new").data.decode("utf-8")
        self.assertIn("목표 도달", body)
        self.assertIn("‘요금제’ 클릭", body)
        self.assertIn("월 9,900원", body)
        self.assertIn("/screenshots/20261029T000000Z_new/final.png", body)
        self.assertNotIn("Primary target", body)
        self.assertEqual(self.client.get("/screenshots/20261029T000000Z_new/final.png").status_code, 200)

    def test_zero_click_run_shows_no_navigation_notice(self):
        _write_run(self.root, "20261029T000000Z_zero", clicks=0)
        body = self.client.get("/runs/20261029T000000Z_zero").data.decode("utf-8")
        self.assertIn('data-testid="no-navigation"', body)
        self.assertIn("시작 페이지에서 이미 목표 상태", body)
        self.assertNotIn("big-score", body)

    def test_unknown_or_unsafe_run_id_is_404(self):
        self.assertEqual(self.client.get("/runs/nope").status_code, 404)
        self.assertEqual(self.client.get("/runs/..%2F..%2Fsecret").status_code, 404)
        self.assertIsNone(result_view.load_run(self.root, "../x"))
        self.assertEqual(self.client.get("/screenshots/abc/evidence.json").status_code, 404)


class FindingsTest(unittest.TestCase):
    """발견한 점은 판정·측정값을 규칙으로 문장화할 뿐이다. basis로 측정/추정/평가 방법을 구분한다."""

    def _verdict(self, code="SUCCESS", nav=True):
        return {"code": code, "navigation_required": nav, "zero_click_confirmed": (not nav) and code == "SUCCESS"}

    def test_zero_click_gives_only_method_note(self):
        f = result_view.build_findings({"steps": []}, self._verdict(nav=False), None, {"steps": []})
        self.assertEqual([x["basis"] for x in f], ["method"])
        self.assertIn("시작 페이지에 이미", f[0]["title"])

    def test_dead_click_and_backtracking_are_measured_from_steps(self):
        click = lambda no, url, text, effect: {"step_no": no, "url": url, "action": "click",  # noqa: E731
                                               "element_text": text, "outcome": {"action_effect": effect}}
        pr = {"steps": [click(1, "https://a/", "더보기", "no_observable_change"),
                        click(2, "https://a/", "메뉴", "navigation"),
                        click(3, "https://a/b", "홈", "navigation"),
                        {"step_no": 4, "url": "https://a/", "action": "finish_failure"}]}
        # 저장된 집계(v0.1 결함 값)는 무시하고 실행 기록에서 다시 센다
        fr = {"navigation_effort_detail": {"backtracking_count": 9}, "steps": []}
        f = result_view.build_findings(pr, self._verdict("FAILURE"), None, fr)
        self.assertEqual([x["basis"] for x in f], ["measured", "measured"])
        self.assertIn("‘더보기’", f[0]["evidence"])
        self.assertIn("1회", f[1]["evidence"])

    def test_legacy_same_url_stay_is_not_backtracking(self):
        """실측(K-MOOC, heuristic_v0.1 저장본): 같은 로그인 페이지에 머문 것을 되돌아감 1회로 저장했다."""
        pr = {"steps": [{"step_no": 1, "url": "https://k/login", "action": "click", "element_text": "구글",
                         "outcome": {"action_effect": "popup_blocked"}},
                        {"step_no": 2, "url": "https://k/login", "action": "finish_failure"}]}
        view = result_view.build_result_view(
            {"path_result": {**pr, "path_run_id": "X"}, "judgement": None,
             "friction": {"navigation_effort_detail": {"backtracking_count": 1}, "steps": []}}, lambda f: f)
        self.assertEqual(view["behavior"]["backtracking"], 0)
        self.assertFalse(any("되돌아" in x["title"] for x in view["findings"]))

    def test_low_label_clarity_on_clicked_target_is_estimated_not_goal_completion(self):
        metrics = {"label_clarity": {"score": 30, "reason": "모호", "basis": "purpose_destination"}, "choice_competition": {"score": 10},
                   "target_findability": {"score": 50}, "visual_clarity": {"score": 80}}
        fr = {"navigation_effort_detail": {"click_count": 1}, "steps": [
            {"metrics": metrics, "target": {"text": "서비스", "target_type": "navigation"}},
            {"metrics": metrics, "target": {"text": "완료 화면", "target_type": "goal_completion"}},
        ]}
        f = result_view.build_findings({"steps": []}, self._verdict(), None, fr)
        self.assertEqual(len(f), 1)
        self.assertEqual(f[0]["basis"], "estimated")
        self.assertIn("‘서비스’", f[0]["title"])

    def test_clean_success_says_no_obstacle_but_does_not_overclaim(self):
        pr = {"steps": [{"step_no": 1, "url": "https://a/", "action": "click", "element_text": "x",
                         "outcome": {"action_effect": "navigation"}},
                        {"step_no": 2, "url": "https://a/x", "action": "finish_success"}]}
        f = result_view.build_findings(pr, self._verdict(), None, {"steps": []})
        self.assertIn("걸림돌이 없었습니다", f[0]["title"])
        self.assertIn("단정할 수는 없습니다", f[0]["why"])

    def test_environment_failure_is_not_reported_as_ux(self):
        cause = {"code": "environment_failure", "title": "환경 문제", "confidence": "높음",
                 "rationale": "LLM API 호출 실패", "is_ux_candidate": False}
        f = result_view.build_findings({"steps": []}, self._verdict("FAILURE"), cause, {"steps": []})
        self.assertIn("실행 환경 문제", f[0]["title"])
        self.assertFalse(any("길을 찾지 못했" in x["title"] for x in f))

    def test_findings_text_has_no_broken_particles(self):
        """실측 결함('수익률순'다) 재발 방지: 따옴표 바로 뒤에 서술격 '다'가 붙지 않는다."""
        import re
        pr = {"steps": [{"step_no": 1, "url": "https://a/", "action": "click", "element_text": "요금",
                         "outcome": {"action_effect": "no_observable_change"}},
                        {"step_no": 2, "url": "https://a/", "action": "click", "element_text": "요금",
                         "repeated_action_detected": True, "outcome": {"action_effect": "navigation"}},
                        {"step_no": 3, "url": "https://a/p", "action": "click", "element_text": "홈",
                         "outcome": {"action_effect": "navigation"}},
                        {"step_no": 4, "url": "https://a/", "action": "finish_failure"}]}
        f = result_view.build_findings(pr, self._verdict("FAILURE"),
                                       {"code": "potential_ux_friction", "title": "UX 문제 후보", "confidence": "낮음",
                                        "rationale": "r", "is_ux_candidate": True},
                                       {"steps": []})
        self.assertEqual(len(f), 4)
        text = " ".join(" ".join((x["title"], x["evidence"], x["why"], x["suggestion"])) for x in f)
        self.assertIsNone(re.search(r"[’'\"]다[.(]", text))


class ElementNameTest(unittest.TestCase):
    def test_empty_and_long_names(self):
        """실측: 빈 라벨과 카드 본문 전체(수백 자)가 발견 항목 제목에 그대로 들어갔다."""
        self.assertEqual(result_view.element_name(""), "이름 없는 요소")
        self.assertEqual(result_view.element_name(None, "E-0007"), "E-0007")
        long = "2026년 정보처리기사 시험 일정 정보 " * 20
        self.assertLessEqual(len(result_view.element_name(long)), result_view.NAME_MAX_CHARS + 1)
        self.assertTrue(result_view.element_name(long).endswith("…"))


def _png_header(w: int, h: int) -> bytes:
    return b"\x89PNG\r\n\x1a\n" + (13).to_bytes(4, "big") + b"IHDR" + w.to_bytes(4, "big") + h.to_bytes(4, "big") + b"0" * 16


class SignalStepsTest(unittest.TestCase):
    """행동 기록 숫자와 '해당 단계' 링크는 같은 규칙에서 나온다(D-020)."""

    def test_signal_step_lists_match_counts(self):
        from src.step_friction_analyzer import compute_navigation_effort, navigation_signal_steps
        click = lambda no, url, effect, rep=False: {"step_no": no, "url": url, "action": "click",  # noqa: E731
                                                    "repeated_action_detected": rep, "outcome": {"action_effect": effect}}
        steps = [click(1, "https://a/", "no_observable_change"), click(2, "https://a/", "navigation"),
                 click(3, "https://a/b", "navigation"), click(4, "https://a/", "blocked_by_policy"),
                 click(5, "https://a/", "no_observable_change", rep=True)]
        sig = navigation_signal_steps(steps)
        self.assertEqual(sig["no_effect"], [1, 5])
        self.assertEqual(sig["backtracking"], [4])
        self.assertEqual(sig["repeated"], [5])
        self.assertEqual(sig["blocked_by_policy"], [4])
        ne = compute_navigation_effort({"steps": steps})
        self.assertEqual((ne["no_effect_count"], ne["backtracking_count"], ne["repeated_count"],
                          ne["blocked_by_policy_count"], ne["same_url_step_count"]), (2, 1, 1, 1, 2))


class ClickTargetTest(unittest.TestCase):
    """클릭 요소 영역은 같은 관찰 시점의 요소 좌표가 있을 때만 그린다. 위치를 추정하지 않는다(D-020)."""

    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.root, True)

    def _observation(self, pid, no, elements):
        d = self.root / "data" / "path_runs" / pid / "steps"
        d.mkdir(parents=True, exist_ok=True)
        (d / f"step_{no:03d}.json").write_text(json.dumps({"step_no": no, "elements": elements}), encoding="utf-8")

    def test_box_percentages_offscreen_and_missing(self):
        pid = "20261029T000000Z_box"
        _write_run(self.root, pid)
        run_dir = self.root / "data" / "path_runs" / pid
        (run_dir / "step_001.png").write_bytes(_png_header(1280, 800))
        self._observation(pid, 1, [{"element_id": "E-1", "in_viewport": True,
                                    "bounding_box": {"x": 640, "y": 80, "width": 128, "height": 40}}])
        pr = json.loads((run_dir / "path_result.json").read_text(encoding="utf-8"))
        t = result_view.load_click_targets(self.root, pr)[1]
        self.assertEqual((t["left"], t["top"], t["width"], t["height"]), (50.0, 10.0, 10.0, 5.0))
        self.assertEqual(t["ratio"], "1280 / 800")

        self._observation(pid, 1, [{"element_id": "E-1", "in_viewport": False,
                                    "bounding_box": {"x": 10, "y": 2400, "width": 50, "height": 20}}])
        self.assertTrue(result_view.load_click_targets(self.root, pr)[1]["offscreen"])

        good = [{"element_id": "E-1", "in_viewport": True, "bounding_box": {"x": 640, "y": 80, "width": 128, "height": 40}}]
        self._observation(pid, 1, good)
        self.assertIn(1, result_view.load_click_targets(self.root, pr))
        # 아래 각 경우는 나머지 조건이 모두 그릴 수 있는 상태에서 한 가지만 바꾼다
        self.assertEqual(result_view.load_click_targets(self.root, {**pr, "path_run_id": "../x"}), {})
        for effect in (None, "blocked_by_policy"):  # 클릭이 실행되지 않은 단계(반복으로 멈춤, 정책 차단)
            step = {**pr["steps"][0], "outcome": {"action_effect": effect} if effect else None}
            self.assertEqual(result_view.load_click_targets(self.root, {**pr, "steps": [step]}), {})
        self._observation(pid, 1, [{"element_id": "E-1", "in_viewport": True, "bounding_box": {"width": 5}}])
        self.assertEqual(result_view.load_click_targets(self.root, pr), {})  # 형식이 다른 좌표: 500 대신 생략
        self._observation(pid, 1, [{"element_id": "E-9", "in_viewport": True,
                                    "bounding_box": {"x": 1, "y": 1, "width": 5, "height": 5}}])
        self.assertEqual(result_view.load_click_targets(self.root, pr), {})
        self._observation(pid, 1, good)
        for png in (PNG, _png_header(2560, 1600)):  # 크기를 모르거나 viewport와 다르면(배율) 그리지 않는다
            (run_dir / "step_001.png").write_bytes(png)
            self.assertEqual(result_view.load_click_targets(self.root, pr), {})

    def test_result_page_links_counts_to_steps_and_draws_box(self):
        pid = "20261029T000000Z_page"
        _write_run(self.root, pid)
        run_dir = self.root / "data" / "path_runs" / pid
        pr = json.loads((run_dir / "path_result.json").read_text(encoding="utf-8"))
        pr["steps"][0]["outcome"] = {"action_effect": "no_observable_change"}
        (run_dir / "path_result.json").write_text(json.dumps(pr, ensure_ascii=False), encoding="utf-8")
        (run_dir / "step_001.png").write_bytes(_png_header(1280, 800))
        self._observation(pid, 1, [{"element_id": "E-1", "in_viewport": True,
                                    "bounding_box": {"x": 640, "y": 80, "width": 128, "height": 40}}])
        with patch("src.web_app.PROJECT_ROOT", self.root):
            body = web_app.app.test_client().get(f"/runs/{pid}").data.decode("utf-8")
        self.assertIn('id="step-1"', body)
        self.assertIn('<a href="#step-1">1</a>', body)
        self.assertIn('class="target-box"', body)
        self.assertIn("변화 미관측", body)
        self.assertNotIn("반응 없는 클릭", body)
