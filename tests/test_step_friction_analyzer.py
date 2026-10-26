"""step_friction_analyzer.py에 대한 unittest 테스트.

실제 Gemini API는 호출하지 않는다 — llm_call/multimodal_llm_call 모두 fake로
주입한다. Path Executor가 실제로 만드는 것과 같은 형태의 path_result.json /
steps/*.json / 스크린숏을 임시 디렉터리에 직접 구성해서 검증한다.
"""

from __future__ import annotations

import base64
import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]

sys.path.insert(0, str(PROJECT_ROOT))

from src import step_friction_analyzer as sfa  # noqa: E402

# 1x1 투명 PNG. 실제 이미지 내용은 fake multimodal_llm_call이 검사하지 않으므로
# 유효한 PNG 바이트라는 사실만 있으면 된다.
_TINY_PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=="
)

VIEWPORT_W = sfa.VIEWPORT_WIDTH
VIEWPORT_H = sfa.VIEWPORT_HEIGHT


def _el(element_id, text, tag="a", role="link", in_viewport=True, x=10, y=10, w=100, h=30, aria_label=None):
    return {
        "element_id": element_id,
        "tag": tag,
        "role": role,
        "text": text,
        "aria_label": aria_label,
        "href": f"https://example.org/{element_id}",
        "visible": True,
        "in_viewport": in_viewport,
        "bounding_box": {"x": x, "y": y, "width": w, "height": h},
    }


def _write_path_run(tmp_dir: Path, path_run_id: str, task: str, steps: list, elements_by_step: dict):
    run_dir = tmp_dir / "data" / "path_runs" / path_run_id
    steps_dir = run_dir / "steps"
    steps_dir.mkdir(parents=True, exist_ok=True)

    path_result = {
        "path_run_id": path_run_id,
        "source_observation_run_id": "SRC-RUN",
        "task_method": "constrained",
        "task_id": "T-001",
        "task": task,
        "model": "fake-model",
        "start_url": steps[0]["url"] if steps else "https://example.org/",
        "status": "success",
        "success": True,
        "stop_reason": "테스트용",
        "total_steps": len(steps),
        "started_at": "2026-01-01T00:00:00+00:00",
        "finished_at": "2026-01-01T00:00:10+00:00",
        "total_duration_ms": 1000.0,
        "total_llm_ms": 500.0,
        "total_browser_ms": 500.0,
        "steps": steps,
    }
    with open(run_dir / "path_result.json", "w", encoding="utf-8") as f:
        json.dump(path_result, f, ensure_ascii=False)

    for step in steps:
        step_no = step["step_no"]
        evidence = {
            "step_no": step_no,
            "url": step["url"],
            "title": step["title"],
            "elements": elements_by_step[step_no],
            "headings": [],
        }
        with open(steps_dir / f"step_{step_no:03d}.json", "w", encoding="utf-8") as f:
            json.dump(evidence, f, ensure_ascii=False)
        (run_dir / f"step_{step_no:03d}.png").write_bytes(_TINY_PNG)

    return run_dir


def fake_llm_good_score(score=80, reason="근거"):
    def fn(system_prompt, user_prompt, schema):
        return {"score": score, "reason": reason}

    return fn


def fake_llm_goal_candidates(candidate_ids, primary_id, primary_reason="Task와 가장 직접적으로 대응한다"):
    """finish_success Step의 target identification 응답(goal_candidates +
    primary_target)을 흉내낸다."""

    def fn(system_prompt, user_prompt, schema):
        return {
            "goal_candidates": [
                {"element_id": cid, "reason": f"{cid}는 Task 완료 후보다"} for cid in candidate_ids
            ],
            "primary_target_element_id": primary_id,
            "primary_target_reason": primary_reason,
        }

    return fn


def fake_llm_goal_candidates_and_label_score(candidate_ids, primary_id, score=90, reason="명확함"):
    """target identification(goal_candidates)과 label clarity를 모두 llm_call
    하나로 받는 경우를 위한 fake다 — schema에 goal_candidates가 있으면 식별용,
    없으면(score/reason 스키마) label clarity 요청으로 보고 분기한다."""

    def fn(system_prompt, user_prompt, schema):
        if "goal_candidates" in schema.get("properties", {}):
            return {
                "goal_candidates": [
                    {"element_id": cid, "reason": f"{cid}는 Task 완료 후보다"} for cid in candidate_ids
                ],
                "primary_target_element_id": primary_id,
                "primary_target_reason": "Task와 가장 직접적으로 대응한다",
            }
        return {"score": score, "reason": reason}

    return fn


def fake_llm_unknown_goal_candidate(system_prompt, user_prompt, schema):
    return {
        "goal_candidates": [{"element_id": "E-9999", "reason": "잘못된 근거"}],
        "primary_target_element_id": "E-9999",
        "primary_target_reason": "잘못된 근거",
    }


def fake_multimodal_good(score=70, reason="시각적 근거"):
    def fn(system_prompt, user_prompt, image_bytes, schema):
        return {"score": score, "reason": reason}

    return fn


class StepFrictionAnalyzerTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp_dir = Path(tempfile.mkdtemp(prefix="sfa_test_"))

    def tearDown(self):
        shutil.rmtree(self.tmp_dir, ignore_errors=True)

    # ---- 1. 실제 clicked element를 target으로 연결 ----

    def test_click_step_target_is_the_actually_clicked_element(self):
        elements = [_el("E-0001", "Downloads"), _el("E-0002", "Docs")]
        step = {"step_no": 1, "url": "https://example.org/", "title": "Home", "action": "click", "element_id": "E-0001"}

        target = sfa.identify_click_target(step, elements)

        self.assertEqual(target["target_element_id"], "E-0001")
        self.assertEqual(target["target_text"], "Downloads")
        self.assertEqual(target["target_type"], "next_action")

    def test_analyze_step_click_uses_deterministic_target_no_llm_needed(self):
        elements = [_el("E-0001", "Downloads", x=10, y=10)]
        step = {"step_no": 1, "url": "https://example.org/", "title": "Home", "action": "click", "element_id": "E-0001"}

        def exploding_llm_call(*args, **kwargs):
            raise AssertionError("click Step은 target identification에 LLM을 호출하면 안 된다")

        result = sfa.analyze_step(
            "다운로드한다", step, elements, _TINY_PNG,
            llm_call=exploding_llm_call,
            multimodal_llm_call=fake_multimodal_good(),
        )
        self.assertEqual(result["target"]["element_id"], "E-0001")
        # v0.1.1(Goal Candidate) 변경은 click Step에 영향을 주지 않는다 — goal_candidates가 없다.
        self.assertIsNone(result["goal_candidates"])

    # ---- 2. finish_success Step에서 여러 goal candidate + primary target 식별 ----

    def test_finish_success_step_identifies_goal_completing_target_via_llm(self):
        elements = [
            _el("E-0001", "Download Python install manager"),
            _el("E-0002", "Python 3.14.7"),
            _el("E-0003", "Windows"),
        ]
        step = {"step_no": 2, "url": "https://example.org/downloads/", "title": "Downloads", "action": "finish_success", "element_id": None}

        result = sfa.analyze_step(
            "Python을 다운로드한다", step, elements, _TINY_PNG,
            llm_call=fake_llm_goal_candidates(["E-0001", "E-0002"], primary_id="E-0002"),
            multimodal_llm_call=fake_multimodal_good(),
        )

        self.assertEqual(result["target"]["element_id"], "E-0002")
        self.assertEqual(result["target"]["target_type"], "goal_completion")
        self.assertIn("selection_reason", result["target"])
        self.assertIsNotNone(result["metrics"])

        # goal_candidates가 Step 결과에 그대로 남아있어야 한다(누가/왜 후보였는지 추적 가능).
        self.assertEqual(len(result["goal_candidates"]), 2)
        candidate_ids = {c["element_id"] for c in result["goal_candidates"]}
        self.assertEqual(candidate_ids, {"E-0001", "E-0002"})

    # ---- 3. 존재하지 않는 candidate 거부 ----

    def test_unknown_goal_candidate_is_rejected(self):
        elements = [_el("E-0001", "Download Python install manager")]

        errors = sfa.validate_goal_candidates(
            {
                "goal_candidates": [{"element_id": "E-9999", "reason": "y"}],
                "primary_target_element_id": "E-9999",
                "primary_target_reason": "y",
            },
            valid_element_ids={"E-0001"},
        )
        self.assertTrue(any("존재하지 않는" in e for e in errors))

        target, errors = sfa.identify_goal_target(
            "Python을 다운로드한다", elements, fake_llm_unknown_goal_candidate
        )
        self.assertIsNone(target)
        self.assertTrue(any("존재하지 않는" in e for e in errors))

    # ---- 4. duplicate candidate 거부 ----

    def test_duplicate_goal_candidate_is_rejected(self):
        errors = sfa.validate_goal_candidates(
            {
                "goal_candidates": [
                    {"element_id": "E-0001", "reason": "a"},
                    {"element_id": "E-0001", "reason": "b"},
                ],
                "primary_target_element_id": "E-0001",
                "primary_target_reason": "y",
            },
            valid_element_ids={"E-0001"},
        )
        self.assertTrue(any("중복" in e for e in errors))

    # ---- 5. primary_target이 candidate 목록에 없으면 거부 ----

    def test_primary_target_not_in_candidates_is_rejected(self):
        errors = sfa.validate_goal_candidates(
            {
                "goal_candidates": [{"element_id": "E-0001", "reason": "a"}],
                "primary_target_element_id": "E-0002",
                "primary_target_reason": "y",
            },
            valid_element_ids={"E-0001", "E-0002"},
        )
        self.assertTrue(any("goal_candidates 안에 없습니다" in e for e in errors))

    # ---- 6. candidate 최대 개수 제한 ----

    def test_too_many_goal_candidates_is_rejected(self):
        self.assertEqual(sfa.MAX_GOAL_CANDIDATES, 3)
        candidates = [{"element_id": f"E-{i:04d}", "reason": "r"} for i in range(4)]
        errors = sfa.validate_goal_candidates(
            {
                "goal_candidates": candidates,
                "primary_target_element_id": "E-0000",
                "primary_target_reason": "y",
            },
            valid_element_ids={f"E-{i:04d}" for i in range(4)},
        )
        self.assertTrue(any("초과" in e for e in errors))

    # ---- 7. primary target의 text가 evidence에서 정확히 채워짐 ----

    def test_primary_target_text_comes_from_evidence_not_llm(self):
        elements = [_el("E-0002", "Python 3.14.7"), _el("E-0001", "Download Python install manager")]
        target, errors = sfa.identify_goal_target(
            "Python을 다운로드한다", elements,
            fake_llm_goal_candidates(["E-0001", "E-0002"], primary_id="E-0002"),
        )
        self.assertIsNone(errors)
        # LLM 응답 schema 자체에 target_text 필드가 없다 — evidence에서 직접 찾은
        # 실제 텍스트만 쓴다는 것을 구조적으로 보장한다.
        self.assertEqual(target["target_text"], "Python 3.14.7")
        candidate_texts = {c["element_id"]: c["text"] for c in target["goal_candidates"]}
        self.assertEqual(candidate_texts["E-0001"], "Download Python install manager")
        self.assertEqual(candidate_texts["E-0002"], "Python 3.14.7")

    def test_analyze_step_skips_when_goal_target_identification_fails(self):
        elements = [_el("E-0001", "Download Python install manager")]
        step = {"step_no": 2, "url": "https://example.org/downloads/", "title": "Downloads", "action": "finish_success", "element_id": None}

        result = sfa.analyze_step(
            "Python을 다운로드한다", step, elements, _TINY_PNG,
            llm_call=fake_llm_unknown_goal_candidate,
            multimodal_llm_call=fake_multimodal_good(),
        )
        self.assertIsNone(result["target"])
        self.assertIsNone(result["goal_candidates"])
        self.assertIsNone(result["metrics"])
        self.assertIn("skipped_reason", result)

    # ---- 4. viewport 여부 계산 ----

    def test_target_findability_rewards_in_viewport(self):
        elements = [_el("E-0001", "Downloads", in_viewport=True, y=100)]
        in_vp = sfa.compute_target_findability(elements[0], elements, VIEWPORT_W, VIEWPORT_H)

        out_el = _el("E-0002", "Downloads", in_viewport=False, y=5000)
        out_vp = sfa.compute_target_findability(out_el, [out_el], VIEWPORT_W, VIEWPORT_H)

        self.assertGreater(in_vp["score"], out_vp["score"])

    # ---- 5. viewport 내 competing element 수 계산 ----

    def test_choice_competition_reflects_in_viewport_count(self):
        target = _el("E-0001", "Downloads", in_viewport=True, y=100)
        few_neighbors = [target, _el("E-0002", "About", in_viewport=True, y=900)]
        many_neighbors = [target] + [
            _el(f"E-{i:04d}", f"Item{i}", in_viewport=True, y=100 + i) for i in range(2, 20)
        ]

        few_result = sfa.compute_choice_competition(target, few_neighbors)
        many_result = sfa.compute_choice_competition(target, many_neighbors)

        self.assertLess(few_result["score"], many_result["score"])

    def test_choice_competition_ignores_out_of_viewport_elements(self):
        # v0.1.1 회귀 테스트: 화면 밖(footer 등)의 same-role 요소가 아무리 많아도
        # Choice Competition에는 전혀 반영되면 안 된다(v0.1의 버그였음 — python.org
        # Home에서 페이지 전체의 link 148개가 반영돼 점수가 91까지 치솟았었다).
        target = _el("E-0001", "Downloads", in_viewport=True, y=100)
        off_screen_links = [
            _el(f"E-FOOT{i:04d}", f"Footer Link {i}", in_viewport=False, y=5000 + i)
            for i in range(150)
        ]
        elements = [target] + off_screen_links

        result = sfa.compute_choice_competition(target, elements)

        # target 자신을 제외하면 viewport 안에는 아무도 없으므로 0점이어야 한다.
        self.assertEqual(result["score"], 0)
        self.assertNotIn("role", result["reason"])
        self.assertNotIn("148", result["reason"])

    def test_choice_competition_excludes_target_itself_from_its_own_count(self):
        target = _el("E-0001", "Downloads", in_viewport=True, y=100)
        result = sfa.compute_choice_competition(target, [target])
        self.assertEqual(result["score"], 0)

    # ---- 6. Label Clarity 결과 validation ----

    def test_label_clarity_accepts_valid_score(self):
        target = _el("E-0001", "Downloads")
        result, errors = sfa.compute_label_clarity("다운로드한다", target, fake_llm_good_score(95, "명확함"))
        self.assertIsNone(errors)
        self.assertEqual(result["score"], 95)

    def test_label_clarity_rejects_out_of_range_score(self):
        def bad_llm(system_prompt, user_prompt, schema):
            return {"score": 250, "reason": "범위 밖"}

        result, errors = sfa.compute_label_clarity("다운로드한다", _el("E-0001", "Downloads"), bad_llm)
        self.assertIsNone(result)
        self.assertTrue(any("범위" in e for e in errors))

    # ---- 7. Visual analysis 결과 validation ----

    def test_visual_clarity_accepts_valid_score(self):
        target = _el("E-0001", "Downloads")
        result, errors = sfa.compute_visual_clarity(
            "다운로드한다", target, _TINY_PNG, fake_multimodal_good(88, "잘 보임")
        )
        self.assertIsNone(errors)
        self.assertEqual(result["score"], 88)

    def test_visual_clarity_rejects_missing_reason(self):
        def bad_multimodal(system_prompt, user_prompt, image_bytes, schema):
            return {"score": 50, "reason": ""}

        result, errors = sfa.compute_visual_clarity(
            "다운로드한다", _el("E-0001", "Downloads"), _TINY_PNG, bad_multimodal
        )
        self.assertIsNone(result)
        self.assertTrue(any("reason" in e for e in errors))

    # ---- 8. Navigation Effort deterministic 계산 ----

    def test_navigation_effort_is_deterministic_and_penalizes_known_issues(self):
        clean_path = {
            "steps": [
                {"action": "click", "url": "https://example.org/a", "repeated_action_detected": False, "outcome": {"action_effect": "navigation"}},
                {"action": "finish_success", "url": "https://example.org/b", "repeated_action_detected": False, "outcome": None},
            ]
        }
        clean = sfa.compute_navigation_effort(clean_path)
        # base 100 - (click_count-1)*3 = 100 - 0 = 100 (click 1회는 페널티 없음)
        self.assertEqual(clean["score"], 100)
        self.assertEqual(clean["click_count"], 1)
        self.assertEqual(clean["backtracking_count"], 0)

        messy_path = {
            "steps": [
                {"action": "click", "url": "https://example.org/a", "repeated_action_detected": False, "outcome": {"action_effect": "navigation"}},
                {"action": "click", "url": "https://example.org/b", "repeated_action_detected": False, "outcome": {"action_effect": "no_observable_change"}},
                {"action": "click", "url": "https://example.org/a", "repeated_action_detected": False, "outcome": {"action_effect": "navigation"}},
                {"action": "finish_failure", "url": "https://example.org/a", "repeated_action_detected": True, "outcome": None},
            ]
        }
        messy = sfa.compute_navigation_effort(messy_path)
        # v0.2 정의: a -> b -> a(되돌아감 1회) -> a(같은 URL 체류, 되돌아감 아님).
        # click_count=3 -> (3-1)*3=6, no_effect=1 -> 8, backtracking 1 -> 12, repeated_count=1 -> 8.
        # penalty = 6+8+12+8 = 34 -> score = 66  (v0.1은 같은 URL 체류까지 세어 backtracking=2, score=54)
        self.assertEqual(messy["click_count"], 3)
        self.assertEqual(messy["no_effect_count"], 1)
        self.assertEqual(messy["backtracking_count"], 1)
        self.assertEqual(messy["same_url_step_count"], 1)
        self.assertEqual(messy["repeated_count"], 1)
        self.assertEqual(messy["score"], 66)
        self.assertLess(messy["score"], clean["score"])

    # ---- 9. friction_result.json 저장 ----

    def test_full_analyze_and_save_writes_friction_result(self):
        steps = [
            {"step_no": 1, "url": "https://example.org/", "title": "Home", "action": "click", "element_id": "E-0001", "element_text": "Downloads", "reason": "이동", "screenshot_path": "x", "repeated_action_detected": False, "outcome": {"before_url": "https://example.org/", "after_url": "https://example.org/downloads/", "before_title": "Home", "after_title": "Downloads", "url_changed": True, "title_changed": True, "dom_changed": True, "action_effect": "navigation"}},
            {"step_no": 2, "url": "https://example.org/downloads/", "title": "Downloads", "action": "finish_success", "element_id": None, "element_text": None, "reason": "도달", "screenshot_path": "y", "repeated_action_detected": False, "outcome": None},
        ]
        elements_by_step = {
            1: [_el("E-0001", "Downloads", in_viewport=True, y=100)],
            2: [_el("E-0001", "Download Python install manager", in_viewport=True, y=100)],
        }
        run_dir = _write_path_run(self.tmp_dir, "PATHRUN-9", "Python을 다운로드한다", steps, elements_by_step)

        result = sfa.analyze_path_run(
            self.tmp_dir, "PATHRUN-9",
            llm_call=fake_llm_goal_candidates_and_label_score(["E-0001"], primary_id="E-0001"),
            multimodal_llm_call=fake_multimodal_good(),
        )

        self.assertEqual(result["scoring_version"], "heuristic_v0.2")
        self.assertFalse(result["validated_human_metric"])
        self.assertEqual(result["steps_analyzed"], 2)

        out_path = sfa.save_friction_result(self.tmp_dir, "PATHRUN-9", result)
        expected = self.tmp_dir / "data" / "friction_analysis" / "PATHRUN-9" / "friction_result.json"
        self.assertEqual(out_path, expected)
        self.assertTrue(out_path.exists())

        saved = json.loads(out_path.read_text(encoding="utf-8"))
        self.assertEqual(saved, result)
        self.assertEqual(len(saved["steps"]), 2)
        self.assertIn("overall", saved)
        for key in (
            "analysis_complete", "predicted_findability", "label_clarity", "choice_clarity",
            "visual_clarity", "navigation_effort", "estimated_ux_ease", "estimated_ux_friction",
            "missing_metrics",
        ):
            self.assertIn(key, saved["overall"])

        # 모든 component가 성공했으므로 analysis_complete=true, ease+friction=100이어야 한다.
        self.assertTrue(saved["overall"]["analysis_complete"])
        self.assertEqual(saved["overall"]["missing_metrics"], [])
        self.assertEqual(
            saved["overall"]["estimated_ux_ease"] + saved["overall"]["estimated_ux_friction"], 100
        )

        # 원본 Path Run 파일은 건드리지 않는다.
        original_result = json.loads((run_dir / "path_result.json").read_text(encoding="utf-8"))
        self.assertEqual(original_result["task"], "Python을 다운로드한다")

    # ---- Overall이 Choice Competition(뒤집어서 choice_clarity로)을 반영하는지 ----

    def test_overall_includes_choice_clarity_inverted_from_choice_competition(self):
        step_analysis = {
            "target": {"element_id": "E-0001", "text": "Downloads", "target_type": "next_action"},
            "metrics": {
                "target_findability": {"score": 80, "reason": "r"},
                "label_clarity": {"score": 90, "reason": "r"},
                "choice_competition": {"score": 30, "reason": "r"},
                "visual_clarity": {"score": 70, "reason": "r"},
            },
        }
        overall = sfa.compute_overall([step_analysis], navigation_effort={"score": 100}, task_completed=True)

        self.assertEqual(overall["choice_clarity"], 70)  # 100 - 30
        self.assertTrue(overall["analysis_complete"])
        self.assertEqual(overall["missing_metrics"], [])
        expected_ease = round((80 + 90 + 70 + 70 + 100) / 5)
        self.assertEqual(overall["estimated_ux_ease"], expected_ease)
        self.assertEqual(overall["estimated_ux_friction"], 100 - expected_ease)

    # ---- Partial Analysis: 필수 component 누락 시 분석 미완료로 표시 ----

    def test_partial_analysis_marks_incomplete_and_preserves_individual_values(self):
        step_analysis = {
            "target": {"element_id": "E-0001", "text": "Downloads", "target_type": "next_action"},
            "metrics": {
                "target_findability": {"score": 62, "reason": "r"},
                "label_clarity": {"score": None, "reason": "LLM 실패"},
                "choice_competition": {"score": 40, "reason": "r"},
                "visual_clarity": {"score": None, "reason": "LLM 실패"},
            },
        }
        overall = sfa.compute_overall([step_analysis], navigation_effort={"score": 100}, task_completed=True)

        self.assertFalse(overall["analysis_complete"])
        self.assertIsNone(overall["estimated_ux_ease"])
        self.assertIsNone(overall["estimated_ux_friction"])
        self.assertEqual(sorted(overall["missing_metrics"]), ["label_clarity", "visual_clarity"])
        # 개별적으로 성공한 값은 지워지지 않고 그대로 보존돼야 한다.
        self.assertEqual(overall["predicted_findability"], 62)
        self.assertEqual(overall["choice_clarity"], 60)  # 100 - 40
        self.assertEqual(overall["navigation_effort"], 100)

    def test_full_pipeline_reports_partial_when_llm_unavailable(self):
        # OPENAI_API_KEY가 없는 환경을 그대로 흉내낸다 — llm_call/multimodal_llm_call이
        # 전부 실패해도 전체 분석이 죽지 않고, 결정적으로 계산 가능한 값(step 1의
        # target_findability/choice_competition)은 보존되며, overall은 명확히
        # analysis_complete=false로 표시돼야 한다(성공한 척하지 않음).
        def failing_llm(system_prompt, user_prompt, schema):
            raise RuntimeError("OPENAI_API_KEY 환경변수가 없습니다(테스트 시뮬레이션)")

        def failing_multimodal(system_prompt, user_prompt, image_bytes, schema):
            raise RuntimeError("OPENAI_API_KEY 환경변수가 없습니다(테스트 시뮬레이션)")

        steps = [
            {"step_no": 1, "url": "https://example.org/", "title": "Home", "action": "click", "element_id": "E-0001", "element_text": "Downloads", "reason": "이동", "screenshot_path": "x", "repeated_action_detected": False, "outcome": {"action_effect": "navigation"}},
            {"step_no": 2, "url": "https://example.org/downloads/", "title": "Downloads", "action": "finish_success", "element_id": None, "element_text": None, "reason": "도달", "screenshot_path": "y", "repeated_action_detected": False, "outcome": None},
        ]
        elements_by_step = {
            1: [_el("E-0001", "Downloads", in_viewport=True, y=100)],
            2: [_el("E-0001", "Download install manager", in_viewport=True, y=100)],
        }
        _write_path_run(self.tmp_dir, "PATHRUN-PARTIAL", "Python을 다운로드한다", steps, elements_by_step)

        result = sfa.analyze_path_run(
            self.tmp_dir, "PATHRUN-PARTIAL",
            llm_call=failing_llm,
            multimodal_llm_call=failing_multimodal,
        )

        self.assertFalse(result["overall"]["analysis_complete"])
        self.assertIsNone(result["overall"]["estimated_ux_ease"])
        self.assertIsNone(result["overall"]["estimated_ux_friction"])
        self.assertIn("label_clarity", result["overall"]["missing_metrics"])
        self.assertIn("visual_clarity", result["overall"]["missing_metrics"])
        # step 1의 target_findability/choice_competition은 LLM 없이도 계산되므로 보존돼야 한다.
        self.assertIsNotNone(result["steps"][0]["metrics"]["target_findability"]["score"])
        self.assertIsNotNone(result["steps"][0]["metrics"]["choice_competition"]["score"])
        self.assertIsNotNone(result["overall"]["predicted_findability"])
        self.assertIsNotNone(result["overall"]["choice_clarity"])
        # step 2는 목표 식별 자체가 LLM을 필요로 하므로 완전히 스킵된다.
        self.assertIsNone(result["steps"][1]["metrics"])
        self.assertIn("skipped_reason", result["steps"][1])


if __name__ == "__main__":
    unittest.main()
