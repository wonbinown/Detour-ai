"""결과 화면용 view model. 저장된 실행 파일(path_result / judgement / friction_result)을 읽어
사용자에게 보여 줄 형태로만 바꾼다 — 판정·점수를 새로 계산하지 않는다.

/run-task 직후 화면과 /runs/<path_run_id>(지난 실행 다시 보기)가 같은 함수를 쓴다.
화면 본문은 사용자 문구만 쓰고, 내부 코드(SUCCESS, finished_failure, potential_ux_friction 등)는
접힌 '실행 기록'에만 남긴다 — 연구자가 원 데이터와 대조할 수 있어야 하기 때문이다(D-015, 독립 검토 2026-10-29).
측정값은 실행 기록에서 다시 세고(D-014), 종합 점수는 독립 판정 SUCCESS + 이동이 있었던 실행에만 보인다.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from urllib.parse import urlparse

from .step_friction_analyzer import compute_navigation_effort

FAKE_MODELS = {"fake-deterministic"}
_SAFE_ID_RE = re.compile(r"^[A-Za-z0-9_]+$")

VERDICT_TEXT = {
    "SUCCESS": ("목표 도달", "독립 판정자가 도착 화면의 글자 기록에서 성공 기준을 확인했습니다."),
    "FAILURE": ("도달하지 못함", "도착 화면에서 성공 기준을 확인하지 못했습니다."),
    "BLOCKED": ("안전 정책으로 중단", "로그인·결제·제출처럼 이 서비스가 하지 않는 행동이 필요해 멈췄습니다."),
    "INDETERMINATE": ("판정 불가", "화면 근거만으로는 성공 여부를 정할 수 없었습니다."),
}
NO_VERDICT = ("독립 판정 없음", "이 실행에는 독립 판정 기록이 없습니다. 이전 버전 실행이거나 판정 단계가 실패했습니다.")

EXECUTOR_STATUS_TEXT = {
    "success": "완료를 선언함",
    "finished_failure": "실패를 선언함",
    "repeated_action_detected": "같은 행동을 반복해 중단",
    "max_steps_exceeded": "최대 단계 수 초과",
    "time_budget_exceeded": "실행 시간 초과",
    "blocked_by_policy": "안전 정책으로 중단",
    "error": "오류로 중단",
}

CATEGORY_TEXT = {
    "observation_failure": "화면 관찰 실패",
    "perception_error": "화면 내용을 잘못 읽음",
    "reasoning_error": "에이전트의 판단 오류",
    "action_execution_error": "클릭 실행 실패",
    "environment_failure": "환경 문제(네트워크·사이트·API)",
    "access_restriction": "접근 제한(로그인·결제 등)",
    "task_specification_error": "과제 정의 문제",
    "potential_ux_friction": "UX 문제 후보",
    "unknown_ambiguous": "원인 불명",
}
_CATEGORY_RE = re.compile(r"\b(" + "|".join(CATEGORY_TEXT) + r")\b")

CRITERION_TEXT = {"yes": "충족", "no": "미충족", "unclear": "불확실"}

EFFECT_TEXT = {
    "navigation": "페이지 이동",
    "dom_changed": "화면 변화",
    "no_observable_change": "변화 없음",
    "popup_blocked": "새 창(따라가지 않음)",
    "blocked_by_policy": "안전 정책이 차단",
    "error": "클릭 실패",
}

# 과제 선택 화면의 검증 사유(task_validator 코드 → 사용자 문구)
VALIDATION_TEXT = {
    "evidence_missing_or_unknown": "화면에서 근거를 찾지 못함",
    "ui_command_not_user_goal": "사용자 목표가 아니라 클릭 지시문임",
    "too_vague": "목표가 너무 모호함",
    "requires_restricted_action": "로그인·결제·제출이 필요함",
    "duplicate": "다른 후보와 중복",
    "no_verifiable_success_criteria": "성공 여부를 확인할 기준을 만들 수 없음",
    "label_leakage_risk": "과제 문장에 메뉴 이름이 그대로 들어 있어 길찾기보다 글자 맞추기가 될 수 있음",
    "low_discovery_confidence": "과제 추정의 확신이 낮음",
    "validator_not_run": "검증 단계가 실행되지 않음",
}

CONFIDENCE_TEXT = {"high": "높음", "medium": "중간", "low": "낮음"}


def _load_json(path: Path) -> dict | None:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None


def site_label(url: str | None) -> str:
    return urlparse(url or "").netloc or (url or "")


def is_mock(path_result: dict) -> bool:
    return (path_result.get("model") or "") in FAKE_MODELS


def load_run(project_root: Path, path_run_id: str) -> dict | None:
    """저장된 실행 하나. path_result가 없으면 None. judgement/friction은 없을 수 있다(이전 버전 실행)."""
    if not _SAFE_ID_RE.fullmatch(path_run_id or ""):
        return None
    data = project_root / "data"
    path_result = _load_json(data / "path_runs" / path_run_id / "path_result.json")
    if path_result is None:
        return None
    return {
        "path_result": path_result,
        "judgement": _load_json(data / "judgements" / path_run_id / "judgement.json"),
        "friction": _load_json(data / "friction_analysis" / path_run_id / "friction_result.json"),
    }


NAME_MAX_CHARS = 24


def element_name(text: str | None, fallback: str = "이름 없는 요소") -> str:
    """사용자 문장에 넣을 요소 이름. 비어 있으면 대체어, 길면 자른다.
    실측: 빈 라벨('‘’ 주변에…')과 카드 전체 본문이 들어간 수백 자 라벨이 제목에 그대로 노출됐다."""
    name = " ".join((text or "").split())
    if not name:
        return fallback
    return name if len(name) <= NAME_MAX_CHARS else name[:NAME_MAX_CHARS].rstrip() + "…"


def element_ref(text: str | None) -> str:
    """문장 속 요소 지칭. 이름이 있으면 ‘이름’, 없으면 따옴표 없이 '이름 없는 요소'(요소 ID는 쓰지 않는다)."""
    name = element_name(text, "")
    return f"‘{name}’" if name else "이름 없는 요소"


def translate_codes(text: str | None) -> str:
    """분류 코드(reasoning_error 등)를 사용자 문구로 바꾼다."""
    return _CATEGORY_RE.sub(lambda m: CATEGORY_TEXT[m.group(1)], text or "")


def measured_effort(path_result: dict | None) -> dict:
    """행동 기록은 저장된 집계가 아니라 실행 기록(path_result)에서 현재 규칙으로 다시 센다.
    heuristic_v0.1 저장본에는 같은 URL 체류를 되돌아감으로 센 결함 값이 남아 있다(D-009, D-014)."""
    return compute_navigation_effort({"steps": (path_result or {}).get("steps") or []})


def build_verdict(judgement: dict | None, path_result: dict | None) -> dict:
    """판정 + '이동 불필요' 여부. 이동 불필요는 저장 플래그가 아니라 측정값으로 매번 같은 규칙으로 정한다
    (D-013): 에이전트가 클릭 0회로 완료를 선언했고, 독립 판정이 그것을 부정하지 않았다.
    독립 판정이 SUCCESS일 때만 '확인됨', 판정이 없으면 '확인 전'으로 구분한다."""
    j = (judgement or {}).get("judgement") or {}
    code = j.get("verdict") or "NONE"
    title, explain = VERDICT_TEXT.get(code, NO_VERDICT)
    pr = path_result or {}
    zero_click = (bool(pr.get("success")) and measured_effort(pr)["click_count"] == 0
                  and code in ("SUCCESS", "NONE"))
    criteria = [
        {
            "text": c.get("criterion"),
            "met": c.get("met"),
            "met_text": CRITERION_TEXT.get(c.get("met"), c.get("met")),
            "quote": c.get("evidence_quote"),
            "downgraded": c.get("downgraded_unverified_quote"),
        }
        for c in j.get("criteria_results") or []
    ]
    return {
        "code": code,
        "title": title,
        "explain": explain,
        "criteria": criteria,
        "notes": j.get("notes") or [],
        "method": j.get("verification_level"),
        "navigation_required": not zero_click,
        "zero_click_confirmed": zero_click and code == "SUCCESS",
    }


def build_cause(judgement: dict | None) -> dict | None:
    fc = (judgement or {}).get("failure_classification") or {}
    if not fc.get("category"):
        return None
    return {
        "code": fc["category"],
        "title": CATEGORY_TEXT.get(fc["category"], fc["category"]),
        "confidence": CONFIDENCE_TEXT.get(fc.get("confidence"), fc.get("confidence")),
        "rationale": translate_codes(fc.get("rationale")),
        "alternatives": [translate_codes(a) for a in fc.get("alternative_explanations") or []],
        "is_ux_candidate": fc["category"] == "potential_ux_friction",
    }


def build_journey(path_result: dict, screenshot_url) -> tuple:
    """(에이전트가 실제로 한 행동 목록, 도착 화면). screenshot_url(filename) -> URL.
    클릭·완료 판단이 아닌 단계(결정 실패 등)의 reason에는 API 오류 원문이 들어 있어 화면에 내지 않는다."""
    steps = []
    for s in path_result.get("steps") or []:
        action = s.get("action")
        outcome = s.get("outcome") or {}
        show_reason = action in ("click", "finish_success", "finish_failure")
        if action == "click":
            label = f"{element_ref(s.get('element_text'))} 클릭"
        elif action == "finish_success":
            label = "여기서 목표를 이룰 수 있다고 판단"
        elif action == "finish_failure":
            label = "더 갈 곳이 없다고 판단"
        else:
            label = "다음 행동을 정하지 못함"
        effect = outcome.get("action_effect")
        steps.append({
            "no": s.get("step_no"),
            "title": s.get("title") or site_label(s.get("url")),
            "url": s.get("url"),
            "action": action or "none",
            "label": label,
            "effect": effect,
            "effect_text": EFFECT_TEXT.get(effect, "") if effect else "",
            "policy_reason": s.get("policy_reason"),
            "reason": s.get("reason") if show_reason else None,
            "screenshot": screenshot_url(f"step_{s.get('step_no', 0):03d}.png"),
        })
    final = path_result.get("final_state") or {}
    arrival = None
    if final.get("captured"):
        arrival = {
            "title": final.get("title") or site_label(final.get("url")),
            "url": final.get("url"),
            "screenshot": screenshot_url("final.png") if final.get("screenshot_path") else None,
        }
    return steps, arrival


METRIC_TEXT = [
    ("target_findability", "찾기 쉬움"),
    ("label_clarity", "이름의 명확성"),
    ("choice_clarity", "주변 선택지와의 구분"),
    ("visual_clarity", "시각적 구분"),
]


def build_heuristics(friction: dict | None, verdict: dict, effort: dict) -> dict | None:
    """접어 두는 참고 지표. 점수는 한 곳에만 둔다(단계별 지표 + 이동 부담 + 조건부 종합 마찰).
    종합 마찰은 '독립 판정 SUCCESS + 이동이 있었던 실행'에만 보인다 — 저장본의 composite_status가
    없거나(v0.1) 수정 전 값이어도 같은 규칙을 적용한다(독립 검토 2026-10-29)."""
    if not friction:
        return None
    overall = friction.get("overall") or {}
    if not verdict["navigation_required"]:
        return {"version": friction.get("scoring_version"), "withheld": "이동이 없었던 실행이라 마찰 지표를 내지 않았습니다.",
                "friction": None, "navigation_effort": None, "per_step": []}
    if verdict["code"] == "NONE":
        withheld = "독립 판정이 없는 실행이라 종합 점수를 내지 않았습니다."
    elif verdict["code"] != "SUCCESS":
        withheld = "목표에 도달하지 못한 실행이라 종합 점수를 내지 않았습니다."
    elif overall.get("composite_status") not in (None, "computed_heuristic_unvalidated") \
            or overall.get("estimated_ux_friction") is None:
        withheld = "일부 지표를 계산하지 못해 종합 점수를 내지 않았습니다."
    else:
        withheld = None
    per_step = []
    for s in friction.get("steps") or []:
        m = s.get("metrics")
        if not m or not s.get("target"):
            continue
        competition = m["choice_competition"].get("score")
        values = {
            "target_findability": (m["target_findability"].get("score"), m["target_findability"].get("reason")),
            "label_clarity": (m["label_clarity"].get("score"), m["label_clarity"].get("reason")),
            "choice_clarity": (None if competition is None else 100 - competition, m["choice_competition"].get("reason")),
            "visual_clarity": (m["visual_clarity"].get("score"), m["visual_clarity"].get("reason")),
        }
        per_step.append({
            "no": s.get("step_no"),
            "target": element_ref(s["target"].get("text")),
            "candidates": [element_ref(c.get("text")) for c in s.get("goal_candidates") or [] if c.get("text")],
            "selection_reason": s["target"].get("selection_reason"),
            "rows": [(name, values[key][0], values[key][1]) for key, name in METRIC_TEXT],
        })
    return {
        "version": friction.get("scoring_version"),
        "withheld": withheld,
        "friction": None if withheld else overall.get("estimated_ux_friction"),
        "navigation_effort": effort["score"],
        "per_step": per_step,
    }


LOW_LABEL_CLARITY = 50
LOW_CHOICE_CLARITY = 40


def _finding(title, evidence, why, suggestion, basis):
    """basis: 'measured'(직접 센 값), 'estimated'(휴리스틱·LLM 추정), 'method'(평가 방법에 관한 안내)."""
    return {"title": title, "evidence": evidence, "why": why, "suggestion": suggestion, "basis": basis,
            "basis_text": {"measured": "측정", "estimated": "추정", "method": "평가 방법"}[basis]}


def build_findings(path_result: dict, verdict: dict, cause: dict | None, friction: dict | None) -> list:
    """결과 화면의 '발견한 점과 개선 방향'. 판정·측정값·분류를 규칙으로 문장화할 뿐 새 점수를 만들지 않는다.
    UX 문제라고 단정하지 않는다: 측정된 사실과 추정을 basis로 구분해 표시한다. 항상 1개 이상을 낸다."""
    findings = []
    steps = path_result.get("steps") or []
    ne = measured_effort(path_result)

    if not verdict["navigation_required"]:
        if verdict["zero_click_confirmed"]:
            title = "목표가 시작 화면에 이미 있습니다"
            evidence = "에이전트가 한 번도 클릭하지 않고 완료를 선언했고, 독립 판정도 시작 화면에서 성공 기준을 확인했습니다."
        else:
            title = "에이전트가 시작 화면에서 바로 완료를 선언했습니다"
            evidence = "에이전트가 한 번도 클릭하지 않고 완료를 선언했습니다. 독립 판정 기록이 없어 확인되지 않았습니다."
        findings.append(_finding(
            title, evidence,
            "시작 화면에서 바로 목표를 이룰 수 있다는 뜻일 수 있지만, 길찾기를 시험한 결과는 아닙니다.",
            "사이트의 첫 화면 주소로 다시 분석하면, 사용자가 이 화면까지 찾아오는 길을 평가할 수 있습니다.",
            "method"))
        return findings

    if verdict["code"] == "NONE":
        findings.append(_finding(
            "독립 판정이 없는 실행입니다",
            "성공 기준과 독립 판정 기록이 없습니다(이전 버전 실행이거나 판정 단계 실패).",
            "에이전트의 자기 판정만 있어 목표에 도달했는지 확정할 수 없습니다.",
            "같은 과제를 현재 버전으로 다시 실행하세요.",
            "method"))

    dead = [s for s in steps if (s.get("outcome") or {}).get("action_effect") == "no_observable_change"]
    if dead:
        names = ", ".join(element_ref(s.get("element_text")) for s in dead[:3])
        findings.append(_finding(
            "눌러도 반응이 없는 요소가 있었습니다",
            f"{names} 클릭 후 주소·제목·화면 내용에 변화가 없었습니다({len(dead)}회).",
            "클릭할 수 있어 보이는데 반응이 없으면 사용자는 같은 곳을 다시 누르거나 다른 길을 찾느라 시간을 씁니다.",
            "이 요소가 실제로 무엇을 하는지 확인하고, 동작한다면 결과가 화면에 보이게, 아니라면 클릭할 수 있어 보이지 않게 바꾸세요.",
            "measured"))
    if ne["backtracking_count"]:
        findings.append(_finding(
            "에이전트가 이전 페이지로 되돌아갔습니다",
            f"다른 페이지를 거쳐 이미 지나온 주소로 돌아온 횟수 {ne['backtracking_count']}회.",
            "첫 선택이 목적지로 이어지지 않았다는 신호입니다. 메뉴 이름이 내용과 어긋날 때 흔히 생깁니다.",
            "되돌아오기 직전에 고른 메뉴의 이름이 그 페이지 내용을 정확히 설명하는지 확인하세요.",
            "measured"))
    if ne["repeated_count"]:
        findings.append(_finding(
            "같은 행동을 반복했습니다",
            f"같은 요소를 연속으로 고른 횟수 {ne['repeated_count']}회.",
            "다음에 무엇을 해야 할지 화면이 알려 주지 못했을 수 있습니다(에이전트의 판단 오류일 수도 있습니다).",
            "반복된 요소를 누른 뒤의 화면에 다음 단계가 분명히 보이는지 확인하세요.",
            "measured"))
    if ne["blocked_by_policy_count"]:
        findings.append(_finding(
            "로그인·결제 같은 제한 행동이 필요했습니다",
            f"안전 정책이 클릭을 막은 횟수 {ne['blocked_by_policy_count']}회.",
            "이 서비스는 로그인·결제·제출을 하지 않으므로 그 너머는 평가하지 못했습니다.",
            "이 과제가 로그인 없이 가능해야 하는지 판단하세요. 로그인이 꼭 필요하다면 과제 범위를 그 앞까지로 줄여 다시 분석하세요.",
            "method"))

    if cause and cause["code"] in ("environment_failure", "action_execution_error"):
        findings.append(_finding(
            "사이트 문제가 아니라 실행 환경 문제일 수 있습니다",
            f"실패 원인 분류가 ‘{cause['title']}’입니다(확신도 {cause['confidence']}).",
            "이 경우 결과를 사이트의 사용성으로 해석하면 안 됩니다.",
            "같은 과제를 한 번 더 실행해 결과가 반복되는지 확인하세요.",
            "method"))
    elif verdict["code"] == "FAILURE" and cause and cause["is_ux_candidate"]:
        findings.append(_finding(
            "목적지로 가는 길을 찾지 못했습니다",
            "실행 오류나 정책 차단 없이, 에이전트가 성공 기준에 맞는 화면에 도달하지 못했습니다.",
            "사람도 같은 곳에서 막힐 수 있다는 후보입니다. 에이전트 판단 오류일 가능성도 함께 남아 있습니다.",
            "첫 화면에서 목적지로 이어지는 링크가 보이는지, 그 이름이 사용자가 쓰는 말인지 사람이 직접 확인하세요.",
            "estimated"))

    clicked_targets = [st for st in (friction or {}).get("steps") or []
                       if st.get("metrics") and (st.get("target") or {}).get("target_type") != "goal_completion"]
    for st in clicked_targets:
        m, ref = st["metrics"], element_ref(st["target"].get("text"))
        label = m["label_clarity"].get("score")
        if label is not None and label < LOW_LABEL_CLARITY:
            findings.append(_finding(
                f"{ref} — 이름이 목적을 잘 설명하지 못할 수 있습니다",
                f"이름의 명확성 추정 {label}점(LLM 판단). {m['label_clarity'].get('reason') or ''}".strip(),
                "이름만 보고 어디로 가는지 알기 어려우면 사용자는 망설이거나 다른 메뉴를 먼저 열어 봅니다.",
                "사용자가 과제를 말할 때 쓰는 단어로 이름을 바꾸거나 짧은 설명을 붙여 보세요.",
                "estimated"))
        competition = m["choice_competition"].get("score")
        if competition is not None and 100 - competition < LOW_CHOICE_CLARITY:
            findings.append(_finding(
                f"{ref} 주변에 선택지가 많습니다",
                m["choice_competition"].get("reason") or f"주변 선택지와의 구분 {100 - competition}점",
                "비슷한 위치에 고를 것이 많으면 원하는 항목을 찾는 데 시간이 더 걸립니다.",
                "이 과제에 중요한 항목을 묶거나 강조해 주변 선택지와 구분해 보세요.",
                "estimated"))

    if not findings:
        if verdict["code"] == "SUCCESS":
            findings.append(_finding(
                "이번 실행에서는 눈에 띄는 걸림돌이 없었습니다",
                f"클릭 {ne['click_count']}회, 반응 없는 클릭·되돌아감·반복 0회로 목표에 도달했습니다.",
                "한 번의 에이전트 실행 결과이므로 사람에게도 쉽다고 단정할 수는 없습니다.",
                "중요한 과제라면 실제 사용자 몇 명으로 같은 과제를 확인해 보세요.",
                "measured"))
        else:
            findings.append(_finding(
                "실패 원인을 특정할 신호가 없습니다",
                f"클릭 {ne['click_count']}회. 반응 없는 클릭·되돌아감·반복·정책 차단이 기록되지 않았습니다.",
                "사이트의 문제인지 에이전트의 판단 문제인지 이 기록만으로는 구분할 수 없습니다.",
                "에이전트가 지나간 화면을 보고, 목적지로 가는 링크가 첫 화면에서 보였는지 사람이 확인하세요.",
                "method"))
    return findings


def build_result_view(run: dict, screenshot_url) -> dict:
    pr, judgement, friction = run["path_result"], run.get("judgement"), run.get("friction")
    journey, arrival = build_journey(pr, screenshot_url)
    ne = measured_effort(pr)
    verdict, cause = build_verdict(judgement, pr), build_cause(judgement)
    stop_reason = pr.get("stop_reason")
    if pr.get("status") == "error":
        stop_reason = "실행 중 오류로 중단됐습니다. 자세한 내용은 실행 기록 파일(path_result.json)에 있습니다."
    return {
        "path_run_id": pr.get("path_run_id"),
        "site": site_label(pr.get("start_url")),
        "start_url": pr.get("start_url"),
        "goal": pr.get("task"),
        "model": pr.get("model"),
        "mock": is_mock(pr),
        "started_at": (pr.get("started_at") or "")[:16].replace("T", " "),
        "duration_s": round((pr.get("total_duration_ms") or 0) / 1000),
        "verdict": verdict,
        "cause": cause,
        "findings": build_findings(pr, verdict, cause, friction),
        "executor": {
            "status": pr.get("status"),
            "status_text": EXECUTOR_STATUS_TEXT.get(pr.get("status"), pr.get("status")),
            "stop_reason": stop_reason,
        },
        "journey": journey,
        "arrival": arrival,
        "behavior": {
            "steps": ne["step_count"],
            "clicks": ne["click_count"],
            "no_effect": ne["no_effect_count"],
            "backtracking": ne["backtracking_count"],
            "repeated": ne["repeated_count"],
            "blocked": ne["blocked_by_policy_count"],
        },
        "heuristics": build_heuristics(friction, verdict, ne),
        "human_review": ((judgement or {}).get("human_review") or {}).get("status"),
    }


def list_runs(project_root: Path, limit: int = 100) -> list:
    """저장된 실행 목록(최신 순). 실행 ID가 시각으로 시작하므로 이름 역순이 곧 최신 순이다."""
    root = project_root / "data" / "path_runs"
    if not root.exists():
        return []
    rows = []
    for d in sorted((p for p in root.iterdir() if p.is_dir()), key=lambda p: p.name, reverse=True)[:limit]:
        run = load_run(project_root, d.name)
        if not run:
            continue
        pr = run["path_result"]
        verdict = build_verdict(run.get("judgement"), pr)
        rows.append({
            "path_run_id": d.name,
            "site": site_label(pr.get("start_url")),
            "goal": pr.get("task"),
            "verdict_code": verdict["code"],
            "verdict_title": verdict["title"],
            "navigation_required": verdict["navigation_required"],
            "steps": pr.get("total_steps"),
            "model": pr.get("model"),
            "mock": is_mock(pr),
            "started_at": (pr.get("started_at") or "")[:16].replace("T", " "),
        })
    return rows
