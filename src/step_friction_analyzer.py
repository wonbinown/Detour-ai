"""Step Friction Analyzer v0.1.

Path Executor가 이미 수집한 Path(path_result.json + steps/*.json + 스크린숏)를
읽어서, "사람이 각 화면에서 목표 행동을 얼마나 쉽게 발견·이해·선택할 수 있는가"를
평가한다.

역할 분리(중요):
- Observer      = 화면의 사실 수집
- Task Discovery = 사용자가 할 가능성이 있는 Task 발견
- Path Executor  = Task를 위해 거쳐야 하는 실제 경로 수집(성공/실패는 "경로를
  찾았는가"일 뿐, UX가 좋다는 뜻이 아니다)
- Step Friction Analyzer(이 모듈) = 그 경로의 각 화면이 사람에게 얼마나
  마찰(friction) 없이 발견 가능한지 평가

src/observer.py, src/task_discovery*.py, src/path_executor*.py는 이 모듈에서
import하지 않는다(모두 파일을 통해서만 연결된다). 기존 path_runs 데이터는
읽기만 하고 수정하지 않는다.

v0.1은 학습된 UX 모델이 아니라 heuristic이다. 모든 점수는 "heuristic_v0.1"로
버전 표기하고, validated_human_metric: false를 명시한다 — 87점 같은 숫자를
과학적으로 검증된 인간 UX 점수처럼 표현하지 않는다.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path
from typing import Callable

from .llm_client import (
    LLMBudgetError,
    LLMClientError,
    LLMDeadlineError,
    call_llm_multimodal_json,
    call_llm_structured_json,
)
from .step_friction_analyzer_prompts import (
    GOAL_TARGET_SYSTEM_PROMPT,
    LABEL_CLARITY_SYSTEM_PROMPT,
    VISUAL_CLARITY_SYSTEM_PROMPT,
    build_goal_target_user_prompt,
    build_label_clarity_user_prompt,
    build_visual_clarity_user_prompt,
)

# ---------------------------------------------------------------------------
# 상수
# ---------------------------------------------------------------------------

SCORING_VERSION = "heuristic_v0.2"

# Path Executor(v0.1.1 시점)가 고정으로 쓰는 viewport 크기를 그대로 가정한다.
# path_result.json/step evidence에는 viewport 크기가 저장되지 않으므로, 실행마다
# 실제로 달랐다면(코드가 바뀌지 않는 한 그럴 일은 없다) 이 값이 안 맞을 수 있다 —
# "현재 한계"에 기록한다.
VIEWPORT_WIDTH = 1280
VIEWPORT_HEIGHT = 800

MAX_DECISION_RETRIES = 2
RETRY_BACKOFF_SECONDS = 2

# finish_success Step 하나에서 식별할 수 있는 goal candidate 최대 개수.
MAX_GOAL_CANDIDATES = 3

GOAL_TARGET_SCHEMA = {
    "type": "object",
    "properties": {
        "goal_candidates": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "element_id": {"type": "string"},
                    "reason": {"type": "string"},
                },
                "required": ["element_id", "reason"],
            },
        },
        "primary_target_element_id": {"type": "string"},
        "primary_target_reason": {"type": "string"},
    },
    "required": ["goal_candidates", "primary_target_element_id", "primary_target_reason"],
}

SCORE_REASON_SCHEMA = {
    "type": "object",
    "properties": {
        "score": {"type": "integer"},
        "reason": {"type": "string"},
    },
    "required": ["score", "reason"],
}


class StepFrictionAnalyzerError(Exception):
    """사용자에게 그대로 보여줄, 예상된 실행 실패."""


# ---------------------------------------------------------------------------
# 입력 로딩 (기존 Path Run 파일은 읽기만 한다)
# ---------------------------------------------------------------------------


def load_path_result(project_root: Path, path_run_id: str) -> dict:
    path = project_root / "data" / "path_runs" / path_run_id / "path_result.json"
    if not path.exists():
        raise StepFrictionAnalyzerError(f"path_result.json을 찾을 수 없습니다: {path}")
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def load_step_evidence(project_root: Path, path_run_id: str, step_no: int) -> dict:
    path = project_root / "data" / "path_runs" / path_run_id / "steps" / f"step_{step_no:03d}.json"
    if not path.exists():
        raise StepFrictionAnalyzerError(f"Step evidence를 찾을 수 없습니다: {path}")
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def load_step_screenshot(project_root: Path, path_run_id: str, step_no: int) -> bytes:
    path = project_root / "data" / "path_runs" / path_run_id / f"step_{step_no:03d}.png"
    if not path.exists():
        raise StepFrictionAnalyzerError(f"Step 스크린숏을 찾을 수 없습니다: {path}")
    return path.read_bytes()


def find_element_by_id(elements: list, element_id: str):
    return next((e for e in elements if e["element_id"] == element_id), None)


# ---------------------------------------------------------------------------
# Target Identification
# ---------------------------------------------------------------------------


def identify_click_target(step: dict, elements: list) -> dict:
    """Path Executor가 실제로 click한 Step은 그 element를 그대로 target으로
    쓴다 — LLM 호출이 필요 없는 결정적(deterministic) 경로다."""
    element_id = step.get("element_id")
    element = find_element_by_id(elements, element_id) if element_id else None
    if element is None:
        raise StepFrictionAnalyzerError(
            f"step {step.get('step_no')}: path_result.json의 element_id={element_id!r}를 "
            f"steps/step_{step.get('step_no'):03d}.json evidence에서 찾을 수 없습니다."
        )
    return {
        "target_element_id": element["element_id"],
        "target_text": element["text"] or element.get("aria_label") or "",
        "target_type": "next_action",
        "reason": "Path Executor가 이 Step에서 실제로 클릭한 요소다.",
    }


def validate_goal_candidates(raw, valid_element_ids: set) -> list:
    """goal_candidates/primary_target 응답의 스키마·근거 위반을 전부 모아서
    반환한다. 위반이 없으면 빈 리스트. LLM 응답을 그대로 믿지 않고 여기서
    검증한다 — 존재하지 않는 element_id, 중복, candidate 목록 밖의
    primary_target을 전부 걸러낸다."""
    if not isinstance(raw, dict):
        return ["응답이 JSON 객체가 아닙니다"]

    errors: list[str] = []

    candidates = raw.get("goal_candidates")
    if not isinstance(candidates, list) or not candidates:
        errors.append("goal_candidates가 비어있거나 배열이 아닙니다")
        candidates = []

    if len(candidates) > MAX_GOAL_CANDIDATES:
        errors.append(f"goal_candidates가 {MAX_GOAL_CANDIDATES}개를 초과합니다: {len(candidates)}개")

    seen_ids: set = set()
    candidate_ids: set = set()
    for i, c in enumerate(candidates):
        if not isinstance(c, dict):
            errors.append(f"[{i}] goal_candidate가 객체가 아닙니다")
            continue

        cid = c.get("element_id")
        if not isinstance(cid, str) or not cid.strip():
            errors.append(f"[{i}] element_id가 비어있습니다")
            continue

        if cid in seen_ids:
            errors.append(f"goal_candidates에 중복된 element_id가 있습니다: {cid!r}")
        seen_ids.add(cid)
        candidate_ids.add(cid)

        if cid not in valid_element_ids:
            errors.append(f"존재하지 않는 element_id입니다: {cid!r}")

        if not isinstance(c.get("reason"), str) or not c["reason"].strip():
            errors.append(f"[{i}] reason이 비어있습니다")

    primary_id = raw.get("primary_target_element_id")
    if not isinstance(primary_id, str) or not primary_id.strip():
        errors.append("primary_target_element_id가 비어있습니다")
    elif primary_id not in candidate_ids:
        errors.append(
            f"primary_target_element_id가 goal_candidates 안에 없습니다: {primary_id!r}"
        )

    if not isinstance(raw.get("primary_target_reason"), str) or not raw["primary_target_reason"].strip():
        errors.append("primary_target_reason이 비어있습니다")

    return errors


def _with_retry(call_fn: Callable[[], dict], validate_fn: Callable[[dict], list]) -> tuple:
    """최대 MAX_DECISION_RETRIES회까지 재시도하며 유효한 JSON 응답을 받아온다.

    LLM 호출 자체의 예외(예: 일시적 API 오류)와 스키마/근거 검증 실패를 모두
    같은 방식으로 제한된 횟수만 재시도한다. 끝내 유효한 응답을 못 받으면
    (None, 마지막 오류 목록)을 반환한다 — path_executor.py의 _decide_step()과
    동일한 원칙(존재하지 않는 근거를 임의로 만들어내지 않는다)을 따른다.
    """
    last_errors = ["알 수 없는 오류"]
    for attempt in range(MAX_DECISION_RETRIES + 1):
        try:
            raw = call_fn()
        except (LLMDeadlineError, LLMBudgetError) as e:  # 겹치는 재시도·성공할 수 없는 재시도를 하지 않는다
            return None, [f"LLM 호출 실패: {e}"]
        except Exception as e:  # noqa: BLE001
            last_errors = [f"LLM 호출 실패: {e}"]
            if attempt < MAX_DECISION_RETRIES:
                time.sleep(RETRY_BACKOFF_SECONDS)
            continue

        errors = validate_fn(raw)
        if not errors:
            return raw, None
        last_errors = errors

    return None, last_errors


def identify_goal_target(
    task: str, elements: list, llm_call: Callable[[str, str, dict], dict]
) -> tuple:
    """finish_success Step 전용. Task를 완료(또는 완료 행동을 직접 시작)시킬 수
    있는 goal candidate를 최대 MAX_GOAL_CANDIDATES개 LLM에게 찾게 하고, 그중
    하나를 primary target으로 고르게 한 뒤 전부 evidence에 존재하는지 검증한다.

    candidate의 text는 LLM이 부른 이름이 아니라 evidence에서 직접 찾은 실제
    표시 텍스트를 쓴다 — LLM이 target_text 자체를 지어낼 여지를 구조적으로
    없앤다.
    """
    valid_ids = {e["element_id"] for e in elements}
    user_prompt = build_goal_target_user_prompt(task, elements)

    raw, errors = _with_retry(
        lambda: llm_call(GOAL_TARGET_SYSTEM_PROMPT, user_prompt, GOAL_TARGET_SCHEMA),
        lambda r: validate_goal_candidates(r, valid_ids),
    )
    if raw is None:
        return None, errors

    def _element_text(element_id: str) -> str:
        el = find_element_by_id(elements, element_id)
        return el["text"] or el.get("aria_label") or ""

    goal_candidates = [
        {
            "element_id": c["element_id"],
            "text": _element_text(c["element_id"]),
            "reason": c["reason"],
        }
        for c in raw["goal_candidates"]
    ]

    primary_id = raw["primary_target_element_id"]

    return {
        "goal_candidates": goal_candidates,
        "target_element_id": primary_id,
        "target_text": _element_text(primary_id),
        "target_type": "goal_completion",
        "reason": raw["primary_target_reason"],
    }, None


# ---------------------------------------------------------------------------
# A. Target Findability (결정적 — DOM/geometry만 사용, LLM 호출 없음)
# ---------------------------------------------------------------------------


def compute_target_findability(
    target_element: dict, elements: list, viewport_width: int, viewport_height: int
) -> dict:
    reasons = []
    score = 0.0

    in_viewport = bool(target_element.get("in_viewport"))
    if in_viewport:
        score += 40
        reasons.append("첫 화면(스크롤 없이 보이는 영역) 안에 있다")
    else:
        reasons.append("첫 화면 밖에 있어 스크롤해야 발견할 수 있다")

    bbox = target_element.get("bounding_box") or {}
    width = bbox.get("width") or 0
    height = bbox.get("height") or 0
    area = width * height
    viewport_area = viewport_width * viewport_height
    area_ratio = (area / viewport_area) if viewport_area else 0
    size_score = min(20.0, area_ratio * 4000)
    score += size_score
    reasons.append(
        "요소 크기가 충분히 커서 눈에 띄기 쉽다"
        if size_score >= 8
        else "요소 크기가 작아 상대적으로 눈에 띄기 어렵다"
    )

    y = bbox.get("y", viewport_height)
    if in_viewport and y <= viewport_height * 0.3:
        position_score = 20
        reasons.append("화면 상단 주요 영역에 위치한다")
    elif in_viewport:
        position_score = 10
    else:
        position_score = 0
    score += position_score

    in_viewport_elements = [e for e in elements if e.get("in_viewport")]
    competing_count = max(0, len(in_viewport_elements) - 1)
    competition_penalty = min(20.0, competing_count * 0.7)
    score -= competition_penalty
    reasons.append(
        f"같은 화면에 동시에 노출된 클릭 가능 요소가 {competing_count}개 있다"
        + ("(경쟁이 많은 편)" if competing_count > 15 else "")
    )

    return {"score": max(0, min(100, round(score))), "reason": " / ".join(reasons)}


# ---------------------------------------------------------------------------
# B. Label Clarity (LLM semantic 판단)
# ---------------------------------------------------------------------------


def validate_score_result(raw) -> list:
    if not isinstance(raw, dict):
        return ["응답이 JSON 객체가 아닙니다"]
    errors: list[str] = []
    score = raw.get("score")
    if isinstance(score, bool) or not isinstance(score, (int, float)):
        errors.append(f"score가 숫자가 아닙니다: {score!r}")
    elif not (0 <= score <= 100):
        errors.append(f"score가 0~100 범위를 벗어났습니다: {score!r}")
    if not isinstance(raw.get("reason"), str) or not raw["reason"].strip():
        errors.append("reason이 비어있습니다")
    return errors


def compute_label_clarity(
    task: str, target_element: dict, llm_call: Callable[[str, str, dict], dict]
) -> tuple:
    user_prompt = build_label_clarity_user_prompt(
        task, target_element.get("text"), target_element.get("aria_label")
    )
    raw, errors = _with_retry(
        lambda: llm_call(LABEL_CLARITY_SYSTEM_PROMPT, user_prompt, SCORE_REASON_SCHEMA),
        validate_score_result,
    )
    if raw is None:
        return None, errors
    return {"score": round(raw["score"]), "reason": raw["reason"]}, None


# ---------------------------------------------------------------------------
# C. Choice Competition (결정적 — DOM 개수/위치만 사용, LLM 호출 없음)
#
# 이름을 "choice_competition"으로 명확히 한다 — 점수가 높을수록 "경쟁이 많다"는
# 뜻이며(나쁜 방향), "clarity"류 이름처럼 높을수록 좋다는 오해를 주지 않는다.
#
# v0.1.1: 지금 화면(viewport)에 실제로 보이는 요소만 "경쟁"으로 본다. footer나
# 본문 하단처럼 스크롤해야 보이는 요소는 지금 이 순간 사람의 선택과 경쟁하지
# 않으므로 계산에서 제외한다 — "같은 role의 페이지 전체 요소 수"처럼 화면에
# 보이지 않는 것까지 세던 v0.1 항목은 제거했다. 이는 in_viewport라는 일반
# 신호만 쓰는 것이라 특정 사이트 전용 규칙이 아니다.
# ---------------------------------------------------------------------------


def compute_choice_competition(target_element: dict, elements: list) -> dict:
    target_bbox = target_element.get("bounding_box") or {}
    target_y = target_bbox.get("y", 0)
    target_height = target_bbox.get("height") or 0
    nearby_band = max(target_height, 60) * 2

    competing_elements = [
        e
        for e in elements
        if e.get("in_viewport") and e["element_id"] != target_element["element_id"]
    ]
    total_in_viewport = len(competing_elements)

    nearby_count = 0
    for e in competing_elements:
        e_y = (e.get("bounding_box") or {}).get("y", 0)
        if abs(e_y - target_y) <= nearby_band:
            nearby_count += 1

    raw_score = total_in_viewport * 1.0 + nearby_count * 2.0
    score = max(0, min(100, round(raw_score)))

    reason = (
        f"지금 보이는 영역에 이 요소 말고도 클릭할 수 있는 요소가 {total_in_viewport}개 있고, "
        f"그중 목표와 비슷한 수직 위치에 있는 요소는 {nearby_count}개다."
    )
    return {"score": score, "reason": reason}


# ---------------------------------------------------------------------------
# D. Visual Clarity (screenshot + Gemini multimodal)
# ---------------------------------------------------------------------------


def compute_visual_clarity(
    task: str,
    target_element: dict,
    screenshot_bytes: bytes,
    multimodal_llm_call: Callable[[str, str, bytes, dict], dict],
) -> tuple:
    label = target_element.get("text") or target_element.get("aria_label") or ""
    user_prompt = build_visual_clarity_user_prompt(task, label)
    raw, errors = _with_retry(
        lambda: multimodal_llm_call(
            VISUAL_CLARITY_SYSTEM_PROMPT, user_prompt, screenshot_bytes, SCORE_REASON_SCHEMA
        ),
        validate_score_result,
    )
    if raw is None:
        return None, errors
    return {"score": round(raw["score"]), "reason": raw["reason"]}, None


# ---------------------------------------------------------------------------
# E. Navigation Effort (Path 전체 관점, 결정적 — path_result.json 재사용, LLM에게
# 다시 추측시키지 않는다)
# ---------------------------------------------------------------------------


def navigation_signal_steps(steps: list) -> dict:
    """행동 신호마다 해당하는 step_no 목록. 결과 화면이 숫자에서 해당 단계로 연결할 때 쓰고,
    compute_navigation_effort의 횟수도 이 목록의 길이다 — 숫자와 링크가 다른 규칙으로 세지 않게(D-020)."""
    def effect(s):
        return (s.get("outcome") or {}).get("action_effect")

    # v0.2: backtracking = "다른 페이지를 거친 뒤 이전에 방문한 URL로 돌아온 경우"만 센다.
    # v0.1은 직전 Step과 같은 URL에 머문 경우(SPA에서 DOM만 바뀐 클릭, 같은 화면에서 finish)까지
    # 되돌아감으로 세어 12점씩 감점했다(감사 2026-10-26에서 확인한 결함). 같은 URL 체류는
    # same_url로 따로 기록하고 감점하지 않는다.
    seen_urls: list[str] = []
    backtracking, same_url = [], []
    prev_url = None
    for s in steps:
        url = s["url"]
        if url == prev_url:
            same_url.append(s.get("step_no"))
        elif url in seen_urls:
            backtracking.append(s.get("step_no"))
        seen_urls.append(url)
        prev_url = url
    return {
        "repeated": [s.get("step_no") for s in steps if s.get("repeated_action_detected")],
        "no_effect": [s.get("step_no") for s in steps if effect(s) == "no_observable_change"],
        # 안전 정책이 막은 클릭은 사이트 UX 마찰이 아니라 DETOUR 정책의 결과다 — 감점하지 않고 따로 센다.
        "blocked_by_policy": [s.get("step_no") for s in steps if effect(s) == "blocked_by_policy"],
        "backtracking": backtracking,
        "same_url": same_url,
    }


def compute_navigation_effort(path_result: dict) -> dict:
    steps = path_result["steps"]
    click_count = sum(1 for s in steps if s.get("action") == "click")
    step_count = len(steps)
    signals = navigation_signal_steps(steps)
    repeated_count = len(signals["repeated"])
    no_effect_count = len(signals["no_effect"])
    failed_decision_count = sum(1 for s in steps if s.get("action") is None)
    blocked_by_policy_count = len(signals["blocked_by_policy"])
    backtracking_count = len(signals["backtracking"])
    same_url_step_count = len(signals["same_url"])

    penalty = (
        max(0, click_count - 1) * 3
        + repeated_count * 8
        + no_effect_count * 8
        + backtracking_count * 12
        + failed_decision_count * 10
    )
    score = max(0, min(100, round(100 - penalty)))

    reason = (
        f"click {click_count}회, 총 {step_count} Step, 반복 행동 {repeated_count}회, "
        f"효과 없는 행동 {no_effect_count}회, 이전에 방문한 URL로 되돌아간 경우 "
        f"{backtracking_count}회, 결정 실패 {failed_decision_count}회."
        + (f" 안전 정책 차단 {blocked_by_policy_count}회(감점하지 않음)." if blocked_by_policy_count else "")
    )
    return {
        "score": score,
        "reason": reason,
        "click_count": click_count,
        "step_count": step_count,
        "repeated_count": repeated_count,
        "no_effect_count": no_effect_count,
        "backtracking_count": backtracking_count,
        "same_url_step_count": same_url_step_count,
        "failed_decision_count": failed_decision_count,
        "blocked_by_policy_count": blocked_by_policy_count,
    }


# ---------------------------------------------------------------------------
# Step 단위 분석 / 종합
# ---------------------------------------------------------------------------


def analyze_step(
    task: str,
    step: dict,
    elements: list,
    screenshot_bytes: bytes,
    llm_call: Callable[[str, str, dict], dict],
    multimodal_llm_call: Callable[[str, str, bytes, dict], dict],
) -> dict:
    action = step.get("action")
    goal_candidates_out = None

    if action == "click":
        # click Step은 v0.1.1에서 변경하지 않는다 — LLM 호출도, goal_candidates도 없다.
        target = identify_click_target(step, elements)
    elif action == "finish_success":
        target, id_errors = identify_goal_target(task, elements, llm_call)
        if target is None:
            return {
                "step_no": step["step_no"],
                "url": step["url"],
                "goal_candidates": None,
                "target": None,
                "metrics": None,
                "skipped_reason": (
                    "goal-completing element를 식별하지 못했습니다: " + "; ".join(id_errors)
                ),
            }
        goal_candidates_out = target["goal_candidates"]
    else:
        return {
            "step_no": step["step_no"],
            "url": step["url"],
            "goal_candidates": None,
            "target": None,
            "metrics": None,
            "skipped_reason": f"action={action!r}인 Step은 목표 행동 분석 대상이 아닙니다.",
        }

    target_element = find_element_by_id(elements, target["target_element_id"])
    if target_element is None:
        return {
            "step_no": step["step_no"],
            "url": step["url"],
            "goal_candidates": goal_candidates_out,
            "target": None,
            "metrics": None,
            "skipped_reason": (
                f"target_element_id={target['target_element_id']!r}를 evidence에서 찾을 수 없습니다."
            ),
        }

    findability = compute_target_findability(target_element, elements, VIEWPORT_WIDTH, VIEWPORT_HEIGHT)
    competition = compute_choice_competition(target_element, elements)

    label_result, label_errors = compute_label_clarity(task, target_element, llm_call)
    if label_result is None:
        label_result = {"score": None, "reason": "Label Clarity 평가 실패: " + "; ".join(label_errors)}

    visual_result, visual_errors = compute_visual_clarity(
        task, target_element, screenshot_bytes, multimodal_llm_call
    )
    if visual_result is None:
        visual_result = {
            "score": None,
            "reason": "Visual Clarity 평가 실패: " + "; ".join(visual_errors),
        }

    return {
        "step_no": step["step_no"],
        "url": step["url"],
        "goal_candidates": goal_candidates_out,
        "target": {
            "element_id": target_element["element_id"],
            "text": target["target_text"],
            "target_type": target["target_type"],
            "selection_reason": target["reason"],
        },
        "metrics": {
            "target_findability": findability,
            "label_clarity": label_result,
            "choice_competition": competition,
            "visual_clarity": visual_result,
        },
    }


def compute_overall(
    step_analyses: list, navigation_effort: dict, *, task_completed: bool, navigation_required: bool = True
) -> dict:
    """overall의 5개 component는 전부 "높을수록 좋다"는 방향으로 통일한다.

    choice_competition(높을수록 나쁨)은 여기서만 choice_clarity = 100 -
    choice_competition으로 뒤집어 사용한다 — choice_competition 자체의 이름/방향은
    Step별 metrics에서 그대로 유지된다(다른 의미로 덮어쓰지 않는다).

    v0.1.1: 5개 component 중 하나라도 계산되지 않았으면(어떤 Step에서도 유효한
    값을 못 얻었으면) analysis_complete=false이고 estimated_ux_ease/friction은
    null이다 — 일부 값만으로 평균 내 마치 전체 점수인 것처럼 보이지 않게 한다.
    개별적으로 계산된 component 값은 그대로 보존한다.
    """
    analyzed = [s for s in step_analyses if s.get("metrics")]

    def _avg(key: str):
        scores = [
            s["metrics"][key]["score"] for s in analyzed if s["metrics"][key]["score"] is not None
        ]
        return round(sum(scores) / len(scores)) if scores else None

    def _avg_choice_clarity():
        scores = [
            s["metrics"]["choice_competition"]["score"]
            for s in analyzed
            if s["metrics"]["choice_competition"]["score"] is not None
        ]
        return round(100 - (sum(scores) / len(scores))) if scores else None

    components = {
        "predicted_findability": _avg("target_findability"),
        "label_clarity": _avg("label_clarity"),
        "choice_clarity": _avg_choice_clarity(),
        "visual_clarity": _avg("visual_clarity"),
        # 이동이 없었던 실행의 Navigation Effort 100은 '쉽다'가 아니라 '측정 대상 없음'이다(독립 검토 2026-10-29).
        "navigation_effort": navigation_effort["score"] if navigation_required else None,
    }

    missing_metrics = [
        k for k, v in components.items() if v is None and (k != "navigation_effort" or navigation_required)
    ]
    analysis_complete = not missing_metrics

    # v0.2: 과업이 완료되지 않은 실행에는 종합 점수를 내지 않는다. Step 지표는 "에이전트가 실제로
    # 클릭한 요소"만 평가하므로, 목표에 못 간 실행에서 오히려 낮은 friction이 나오는 문제가
    # 실제 데이터에서 확인됐다(kmooc 실패 F=20 < 성공 실행 다수). 개별 지표는 그대로 보존한다.
    if not task_completed:
        composite_status = "withheld_task_not_completed"
    elif not navigation_required:
        # 시작 화면에서 이미 목표 상태였다(클릭 0회 성공). 경로가 없으니 경로 마찰도 없다.
        # 실측: stock.naver.com 배당 Task가 클릭 0회 SUCCESS로 Navigation Effort 100점을 받았다(2026-10-29).
        composite_status = "withheld_no_navigation_required"
    elif not analysis_complete:
        composite_status = "withheld_missing_metrics"
    else:
        composite_status = "computed_heuristic_unvalidated"

    if composite_status == "computed_heuristic_unvalidated":
        estimated_ux_ease = round(sum(components.values()) / len(components))
        estimated_ux_friction = 100 - estimated_ux_ease
    else:
        estimated_ux_ease = None
        estimated_ux_friction = None

    return {
        "analysis_complete": analysis_complete,
        **components,
        "estimated_ux_ease": estimated_ux_ease,
        "estimated_ux_friction": estimated_ux_friction,
        "missing_metrics": missing_metrics,
        "composite_status": composite_status,
    }


OUTCOME_SENTENCE = {
    "success": "에이전트가 스스로 완료를 선언했다(자기 판정).",
    "finished_failure": "에이전트가 목표에 도달하지 못하고 실패를 선언했다.",
    "repeated_action_detected": "에이전트가 같은 행동을 반복해 실행이 중단됐다(목표 미도달).",
    "max_steps_exceeded": "최대 Step 수에 도달할 때까지 목표에 도달하지 못했다.",
    "time_budget_exceeded": "실행 시간 예산을 넘어 중단됐다(목표 미도달).",
    "blocked_by_policy": "안전 정책에 의해 실행이 중단됐다(목표 미도달).",
    "error": "실행 중 오류로 중단됐다(목표 미도달).",
}


def build_summary(
    task: str,
    step_analyses: list,
    overall: dict,
    navigation_effort: dict,
    executor_status: str | None = None,
    judge_verdict: str | None = None,
) -> str:
    """사실 순서: (1) 실행 결과 -> (2) 관찰된 행동 -> (3) 휴리스틱 지표.

    v0.2: 실행 결과(status)와 무관하게 "Task 완료 지점에 도달했다"고 쓰던 결함을 고쳤다.
    완료는 독립 판정(judge_verdict)이 SUCCESS일 때만 "확인됐다"고 쓴다.
    """
    parts = []
    if judge_verdict:
        parts.append(f"독립 판정: {judge_verdict}.")
    parts.append(OUTCOME_SENTENCE.get(executor_status or "", f"실행 상태: {executor_status}."))

    if overall.get("composite_status") == "withheld_no_navigation_required":
        state = ("시작 화면에서 이미 목표 상태였다(클릭 0회, 독립 판정 확인)." if judge_verdict == "SUCCESS"
                 else "에이전트가 클릭 없이 시작 화면에서 완료를 선언했다(독립 확인 전).")
        parts.append(
            f"{state} 이동이 없었으므로 경로 마찰은 측정하지 않았다. "
            "탐색 과제로 쓰려면 시작 화면에서 바로 보이지 않는 목표를 골라야 한다."
        )
        return " ".join(parts)

    analyzed = [s for s in step_analyses if s.get("target")]
    if not analyzed:
        parts.append(f"'{task}' Task에 대해 지표를 계산할 수 있는 Step이 없습니다.")
        return " ".join(parts)

    first = analyzed[0]
    parts.append(
        f"첫 행동 대상: '{first['target']['text']}'"
        f"(findability {first['metrics']['target_findability']['score']}점, 휴리스틱)."
    )
    if len(analyzed) > 1 and executor_status == "success":
        last = analyzed[-1]
        claim = "확인됐다" if judge_verdict == "SUCCESS" else "선언했다(독립 확인 전)"
        parts.append(f"에이전트는 '{last['target']['text']}' 화면에서 완료를 {claim}.")

    if overall.get("composite_status") == "withheld_task_not_completed":
        parts.append("과업이 완료되지 않은 실행이라 종합 점수는 산출하지 않았다. 행동 기록과 개별 지표만 참고하라.")
    elif overall["analysis_complete"]:
        parts.append(
            f"Label Clarity {overall['label_clarity']}점, Choice Clarity {overall['choice_clarity']}점, "
            f"Visual Clarity {overall['visual_clarity']}점, Navigation Effort {overall['navigation_effort']}점"
            f"(click {navigation_effort['click_count']}회, 총 {navigation_effort['step_count']} Step)."
        )
        parts.append(
            f"참고용 종합 Estimated UX Friction: {overall['estimated_ux_friction']}점"
            "(검증되지 않은 휴리스틱 평균, 0에 가까울수록 마찰이 적음)."
        )
    else:
        parts.append(
            "일부 component를 계산하지 못해 종합 점수(estimated_ux_friction)는 산출하지 않았다"
            f"(누락: {', '.join(overall['missing_metrics'])}). 개별적으로 계산된 값만 참고하라."
        )
    return " ".join(parts)


# ---------------------------------------------------------------------------
# 오케스트레이션 / 저장
# ---------------------------------------------------------------------------


def _default_llm_call(system_prompt: str, user_prompt: str, schema: dict) -> dict:
    return call_llm_structured_json(system_prompt, user_prompt, schema)


def _default_multimodal_llm_call(
    system_prompt: str, user_prompt: str, image_bytes: bytes, schema: dict
) -> dict:
    return call_llm_multimodal_json(system_prompt, user_prompt, image_bytes, schema)


METRIC_DEFINITIONS = {
    "target_findability": {"kind": "rule_heuristic", "inputs": "viewport 위치·크기·경쟁 요소 수(DOM geometry)",
                           "weights_basis": "임의 가중치(40/20/20, 경쟁 0.7점) — 근거 문헌·사람 데이터 없음"},
    "label_clarity": {"kind": "llm_judgement", "inputs": "Task 문장 + 요소 라벨", "weights_basis": "LLM 0~100 판단"},
    "choice_competition": {"kind": "rule_heuristic", "inputs": "viewport 안 클릭 가능 요소 수·수직 근접 요소 수",
                           "weights_basis": "임의 가중치(1점/2점)"},
    "visual_clarity": {"kind": "llm_judgement", "inputs": "스크린샷 + 라벨", "weights_basis": "멀티모달 LLM 0~100 판단"},
    "navigation_effort": {"kind": "measured_counts_with_heuristic_penalty",
                          "inputs": "path_result의 click·반복·무효과·되돌아감·결정 실패 횟수(직접 측정)",
                          "weights_basis": "임의 감점(3/8/8/12/10)"},
    "composite": {"kind": "unweighted_mean_of_heuristics", "weights_basis": "단순 평균, 사람 데이터로 검증되지 않음"},
}


def analyze_path_run(
    project_root: Path,
    path_run_id: str,
    llm_call: Callable[[str, str, dict], dict] = _default_llm_call,
    multimodal_llm_call: Callable[[str, str, bytes, dict], dict] = _default_multimodal_llm_call,
    judge_verdict: str | None = None,
) -> dict:
    """judge_verdict: 독립 Outcome Judge의 판정(SUCCESS/FAILURE/BLOCKED/INDETERMINATE).
    주어지면 '과업 완료' 여부를 그 판정으로 정하고, 없으면 Executor 자기 판정(success)을 쓰되
    결과에 그 근거(completion_basis)를 남긴다."""
    path_result = load_path_result(project_root, path_run_id)
    task = path_result["task"]

    step_analyses = []
    for step in path_result["steps"]:
        step_no = step["step_no"]
        elements = load_step_evidence(project_root, path_run_id, step_no)["elements"]
        screenshot_bytes = load_step_screenshot(project_root, path_run_id, step_no)
        step_analyses.append(
            analyze_step(task, step, elements, screenshot_bytes, llm_call, multimodal_llm_call)
        )

    navigation_effort = compute_navigation_effort(path_result)
    executor_status = path_result.get("status")
    if judge_verdict is not None:
        task_completed, basis = judge_verdict == "SUCCESS", "independent_judge"
    else:
        task_completed, basis = bool(path_result.get("success")), "executor_self_report"
    navigation_required = not (task_completed and navigation_effort.get("click_count", 0) == 0)
    overall = compute_overall(
        step_analyses, navigation_effort, task_completed=task_completed, navigation_required=navigation_required
    )
    summary = build_summary(task, step_analyses, overall, navigation_effort, executor_status, judge_verdict)

    return {
        "path_run_id": path_run_id,
        "task": task,
        "scoring_version": SCORING_VERSION,
        "validated_human_metric": False,
        "task_outcome": {
            "executor_status": executor_status,
            "executor_declared_success": bool(path_result.get("success")),
            "judge_verdict": judge_verdict,
            "task_completed": task_completed,
            "completion_basis": basis,
            "navigation_required": navigation_required,
        },
        "metric_definitions": METRIC_DEFINITIONS,
        "steps_analyzed": sum(1 for s in step_analyses if s.get("metrics")),
        "overall": overall,
        "navigation_effort_detail": navigation_effort,
        "summary": summary,
        "steps": step_analyses,
    }


def save_friction_result(project_root: Path, path_run_id: str, result: dict) -> Path:
    out_dir = project_root / "data" / "friction_analysis" / path_run_id
    out_dir.mkdir(parents=True, exist_ok=True)
    out_path = out_dir / "friction_result.json"
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(result, f, ensure_ascii=False, indent=2)
    return out_path


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def main(argv=None) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")
        except (AttributeError, ValueError):
            pass

    parser = argparse.ArgumentParser(
        description="기존 Path Run 하나를 읽어 Step별 UX Friction(발견 용이성)을 분석한다."
    )
    parser.add_argument("path_run_id", help="data/path_runs/<path_run_id>/의 path_run_id")
    args = parser.parse_args(argv)

    project_root = Path(__file__).resolve().parents[1]

    try:
        result = analyze_path_run(project_root, args.path_run_id)
    except (StepFrictionAnalyzerError, LLMClientError) as e:
        print(f"[실패] {e}", file=sys.stderr)
        return 1
    except Exception as e:  # noqa: BLE001
        print(f"[실패] 예상하지 못한 오류: {e}", file=sys.stderr)
        return 1

    out_path = save_friction_result(project_root, args.path_run_id, result)

    print("[완료] Step Friction 분석 완료")
    print(f"  path_run_id: {result['path_run_id']}")
    print(f"  task: {result['task']}")
    print(f"  분석된 Step 수: {result['steps_analyzed']} / {len(result['steps'])}")
    print(f"  overall: {result['overall']}")
    print(f"  저장 위치: {out_path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
