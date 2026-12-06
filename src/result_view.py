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

from . import guidelines, outcome_judge
from .path_executor import VIEWPORT_HEIGHT, VIEWPORT_WIDTH
from .step_friction_analyzer import LABEL_BASIS, compute_navigation_effort, navigation_signal_steps

FAKE_MODELS = {"fake-deterministic"}
_SAFE_ID_RE = re.compile(r"^[A-Za-z0-9_]+$")

VERDICT_TEXT = {
    "SUCCESS": ("목표 도달", "성공 기준을 따로 받은 AI가 도착한 페이지의 글자에서 기준을 확인했습니다."),
    "FAILURE": ("도달하지 못함", "도착한 페이지의 글자에서 성공 기준을 찾지 못했습니다. 아래 ‘지나간 길’에서 AI가 어디까지 갔는지 볼 수 있습니다."),
    "BLOCKED": ("안전 정책으로 중단", "로그인·결제·제출처럼 이 서비스가 하지 않는 행동이 필요해 멈췄습니다."),
    "INDETERMINATE": ("판정 불가", "페이지 글자만으로는 성공했는지 판단할 근거가 부족했습니다. 사이트가 잘못됐다는 뜻은 아닙니다."),
}
# BLOCKED는 멈춘 이유를 나눠 쓴다(D-043): 정책이 클릭을 막음 / 도착 화면이 로그인 화면.
BLOCKED_TEXT = {
    "policy_click": VERDICT_TEXT["BLOCKED"],
    "login_wall": ("로그인 화면에서 중단", "도착 화면이 로그인 화면이었습니다. 이 서비스는 로그인하지 않아 그 너머는 시험하지 못했습니다."),
}
RECHECK_TEXT = ("재확인 필요", "도착 화면은 성공 기준을 충족한 것으로 판정됐지만, 수행이 오류로 중단돼 끝까지 확인한 결과가 아닙니다. "
                "도착 화면을 직접 확인해 주세요.")
NO_VERDICT = ("독립 판정 없음", "이 실행에는 독립 판정 기록이 없습니다. 이전 버전 실행이거나 판정 단계가 실패했습니다.")

EXECUTOR_STATUS_TEXT = {
    "success": "완료를 선언함",
    "finished_failure": "실패를 선언함",
    "repeated_action_detected": "같은 행동을 반복해 중단",
    "max_steps_exceeded": "최대 단계 수 초과",
    "time_budget_exceeded": "실행 시간 초과",
    "blocked_by_policy": "안전 정책으로 중단",
    "blocked_by_site": "사이트의 자동화 차단 화면에서 중단",
    "error": "오류로 중단",
}

CATEGORY_TEXT = {
    "observation_failure": "화면 관찰 실패",
    "perception_error": "화면 내용을 잘못 읽음",
    "reasoning_error": "에이전트의 판단 오류",
    "action_execution_error": "자동화 클릭 실행 실패",
    "environment_failure": "환경 문제(네트워크·사이트)",
    "service_error": "DETOUR 서비스 오류(LLM 호출·판정 실패)",
    "access_restriction": "접근 제한(로그인·결제 등)",
    "task_specification_error": "과제 정의 문제",
    "potential_ux_friction": "UX 문제 후보",
    "unknown_ambiguous": "원인 미확정",
    "automation_blocked": "사이트가 자동화 접속을 막음",
}
_CATEGORY_RE_GLOSS = re.compile(r"\b(" + "|".join(CATEGORY_TEXT) + r")\b(\([^)]*\))?")

CRITERION_TEXT = {"yes": "충족", "no": "미충족", "unclear": "불확실"}

EFFECT_TEXT = {
    "navigation": "페이지 이동",
    "dom_changed": "화면 변화",
    "no_observable_change": "변화 미관측",
    "popup_blocked": "새 창(따라가지 않음)",
    "blocked_by_policy": "안전 정책이 차단",
    "error": "클릭 실행 실패(자동화)",
    "scrolled": "화면을 움직임",
    "scroll_end": "더 움직이지 않음",
    "went_back": "이전 페이지로",
    "no_history": "돌아갈 기록 없음",
    "finish_held": "근거가 부족해 완료 보류",
    "popup_closed": "팝업 닫음",  # D-106
    "popup_still_open": "팝업이 닫히지 않음",
    "no_popup": "닫을 팝업 없음",
}
NAV_LABEL = {"scroll_down": "아래로 스크롤", "scroll_up": "위로 스크롤", "go_back": "이전 페이지로 돌아감",  # D-102
             "finish_held": "완료라고 판단했지만 근거가 부족해 계속 확인",  # D-104
             "close_popup": "화면을 덮은 팝업 닫기"}  # D-106

# 과제 선택 화면의 검증 사유(task_validator 코드 → 사용자 문구)
VALIDATION_TEXT = {
    # 사용자에게 보이는 말(D-090): 내부 용어 대신 '무엇이 안 되는지'를 쓴다. 고치는 방법은 diagnosis_view.REASON_HELP
    "evidence_missing_or_unknown": "첫 화면에서 이 과제의 단서를 찾지 못했어요",
    "ui_command_not_user_goal": "‘○○ 클릭’처럼 조작 지시라서, 사람이 하려는 일로 바꿔야 해요",
    "too_vague": "문장이 너무 짧아 무엇을 하려는지 알 수 없어요",
    "requires_restricted_action": "로그인·결제·제출이 필요해서 AI가 하지 않아요",
    "needs_text_input": "검색어를 입력해야 해서 AI가 할 수 없어요(AI는 클릭만 해요) — 사람 챌린지로는 쓸 수 있어요",
    "vague_target": "‘관심 있는’처럼 무엇을 찾는지 정해지지 않았어요",
    "subjective_criterion": "‘관련된’처럼 맞다·틀리다를 정할 수 없는 말이 성공 기준에 있어요",
    "duplicate": "다른 과제와 거의 같아요",
    "no_verifiable_success_criteria": "끝났는지 확인할 수 있는 화면을 정할 수 없어요",
    "label_leakage_risk": "과제 문장에 메뉴 이름이 그대로 있어, 길찾기보다 글자 맞추기가 될 수 있어요",
    "low_discovery_confidence": "이 사이트에 정말 있는 일인지 AI도 확신이 낮아요",
    "meta_goal_not_user_action": "사이트를 평가·분석하는 문장이라, 사용자가 하려는 일로 바꿔야 해요",
    "restates_page_copy": "화면의 문구를 그대로 옮긴 문장이라, 길을 찾는 과제가 되지 않아요",
    "validator_not_run": "과제 확인 단계를 건너뛰었어요",
}

CONFIDENCE_TEXT = {"high": "높음", "medium": "중간", "low": "낮음"}


def _load_json(path: Path) -> dict | None:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None


def _clean_title(t) -> str:
    from . import text_tidy

    return text_tidy.title(t)


def site_label(url: str | None) -> str:
    return urlparse(url or "").netloc or (url or "")


def kst_text(iso: str | None) -> str:
    """저장 시각(UTC ISO) → '12월 6일 11:45'(한국 시간, D-109). 읽지 못하면 빈 문자열."""
    from datetime import datetime, timedelta, timezone

    try:
        t = datetime.fromisoformat(str(iso).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return ""
    if t.tzinfo is None:
        t = t.replace(tzinfo=timezone.utc)
    k = t.astimezone(timezone(timedelta(hours=9)))
    return f"{k.month}월 {k.day}일 {k.hour:02d}:{k.minute:02d}"


def is_mock(path_result: dict) -> bool:
    return (path_result.get("model") or "") in FAKE_MODELS


def load_run(project_root: Path, path_run_id: str) -> dict | None:
    """저장된 실행 하나. path_result가 없으면 None. judgement/friction은 없을 수 있다(이전 버전 실행)."""
    if not _SAFE_ID_RE.fullmatch(path_run_id or ""):
        return None
    from . import cloud_store

    cloud_store.ensure_run(project_root, path_run_id)  # neon 모드: 이 실행의 큰 기록·스크린샷을 받아 둔다(INFRA-01)
    data = project_root / "data"
    path_result = _load_json(data / "path_runs" / path_run_id / "path_result.json")
    if path_result is None:
        return None
    return {
        "path_result": path_result,
        "judgement": outcome_judge.reconcile(_load_json(data / "judgements" / path_run_id / "judgement.json"), path_result),
        "friction": _load_json(data / "friction_analysis" / path_run_id / "friction_result.json"),
        "clicked_elements": load_clicked_elements(project_root, path_result),
    }


def _png_size(path: Path) -> tuple[int, int] | None:
    try:
        with path.open("rb") as f:
            head = f.read(24)
    except OSError:
        return None
    if len(head) < 24 or head[:8] != b"\x89PNG\r\n\x1a\n" or head[12:16] != b"IHDR":
        return None
    w, h = int.from_bytes(head[16:20], "big"), int.from_bytes(head[20:24], "big")
    return (w, h) if w and h else None


def _num(v) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def load_click_targets(project_root: Path, path_result: dict) -> dict:
    """step_no -> 클릭하려고 고른 요소의 영역(단계 스크린숏 대비 %). path_executor는 요소 좌표(viewport CSS px)를 읽은
    직후 스크롤 없이 화면을 저장한다(밀리초 차이라 그 사이 레이아웃이 움직였을 가능성은 남는다).
    좌표는 요소 영역이지 실제 클릭 점이 아니다. 클릭이 실행되지 않은 단계(반복으로 멈춤, 안전 정책 차단),
    관찰 파일·요소가 없거나 형식이 다르거나 스크린숏 크기가 viewport와 다른 단계는 빠진다 — 위치를 추정해 그리지 않는다(D-020)."""
    pid = path_result.get("path_run_id") or ""
    if not _SAFE_ID_RE.fullmatch(pid):
        return {}
    run_dir = project_root / "data" / "path_runs" / pid
    targets = {}
    for s in path_result.get("steps") or []:
        no, eid = s.get("step_no"), s.get("element_id")
        effect = (s.get("outcome") or {}).get("action_effect")
        if (s.get("action") != "click" or not isinstance(no, int) or not eid
                or effect in (None, "blocked_by_policy")):
            continue
        obs = _load_json(run_dir / "steps" / f"step_{no:03d}.json")
        elements = obs.get("elements") if isinstance(obs, dict) else None
        el = next((e for e in elements if isinstance(e, dict) and e.get("element_id") == eid), None)             if isinstance(elements, list) else None
        box = (el or {}).get("bounding_box")
        if (not isinstance(box, dict) or not all(_num(box.get(k)) for k in ("x", "y", "width", "height"))
                or box["width"] <= 0 or box["height"] <= 0):
            continue
        # 좌표는 CSS px, 스크린숏은 기기 px다. 둘이 같을 때(device scale 1)만 그린다.
        w, h = VIEWPORT_WIDTH, VIEWPORT_HEIGHT
        if _png_size(run_dir / f"step_{no:03d}.png") != (w, h):
            continue
        if not el.get("in_viewport"):
            targets[no] = {"offscreen": True, "ratio": f"{w} / {h}"}
            continue

        def pct(v, total):
            return round(min(max(v / total * 100, 0), 100), 2)

        left, top = pct(box["x"], w), pct(box["y"], h)
        targets[no] = {
            "offscreen": False,
            "ratio": f"{w} / {h}",
            "left": left, "top": top,
            "width": round(min(pct(box["x"] + box["width"], w) - left, 100), 2),
            "height": round(min(pct(box["y"] + box["height"], h) - top, 100), 2),
        }
    return targets


NAME_MAX_CHARS = 24


def element_name(text: str | None, fallback: str = "이름 없는 요소") -> str:
    """사용자 문장에 넣을 요소 이름. 비어 있으면 대체어, 길면 자른다.
    실측: 빈 라벨('‘’ 주변에…')과 카드 전체 본문이 들어간 수백 자 라벨이 제목에 그대로 노출됐다."""
    from . import text_tidy

    name = text_tidy.label(text)  # D-109: 붙은 한글·영문 띄우기, 코드 조각 지우기
    if not name:
        return fallback
    return name if len(name) <= NAME_MAX_CHARS else name[:NAME_MAX_CHARS].rstrip() + "…"


def element_ref(text: str | None) -> str:
    """문장 속 요소 지칭. 이름이 있으면 ‘이름’, 없으면 따옴표 없이 '이름 없는 요소'(요소 ID는 쓰지 않는다)."""
    name = element_name(text, "")
    return f"‘{name}’" if name else "이름 없는 요소"


def translate_codes(text: str | None) -> str:
    """분류 코드(reasoning_error 등)를 사용자 문구로 바꾼다. 'perception_error(화면 내용을 잘못 읽음)'처럼
    괄호 설명이 번역어와 같으면 한 번만 쓴다(2차 독립 검증: '화면 내용을 잘못 읽음(화면 내용을 잘못 읽음)')."""
    def one(m):
        name, gloss = CATEGORY_TEXT[m.group(1)], m.group(2)
        return name if gloss is None or gloss[1:-1] == name else name + gloss
    return _CATEGORY_RE_GLOSS.sub(one, text or "")


# 저장된(이전 버전·LLM 생성) 설명문의 내부 영어 용어를 화면에서만 바꾼다. 원본 파일은 그대로 둔다.
_GLOSSARY = {"viewport": "보이는 영역", "target": "대상 요소", "label": "이름"}
_GLOSSARY_RE = re.compile(r"(?<![A-Za-z])(viewport|target|label)(?![A-Za-z])", re.IGNORECASE)


def plain_terms(text: str | None) -> str:
    """'Label에', 'viewport 안' 같은 내부 영어 용어만 바꾼다. 'labeled', 'targets'처럼 영어 단어의 일부는
    건드리지 않는다(3차 독립 검증: 대문자 'Label' 노출, '이름ed' 같은 깨짐 위험)."""
    out = (text or "").replace("보이는 viewport", "보이는 영역")
    return _GLOSSARY_RE.sub(lambda m: _GLOSSARY[m.group(1).lower()], out)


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
    if code == "BLOCKED":
        title, explain = BLOCKED_TEXT.get(j.get("blocked_reason"), (title, explain))
    pr = path_result or {}
    clicks = measured_effort(pr)["click_count"] if pr.get("steps") is not None else None
    zero_click = clicks == 0 and (code == "SUCCESS" or (code == "NONE" and bool(pr.get("success"))))
    criteria = [
        {
            "text": c.get("criterion"),
            "met": c.get("met"),
            "met_text": CRITERION_TEXT.get(c.get("met"), c.get("met")),
            "quote": c.get("evidence_quote"),
            "downgraded": c.get("downgraded_unverified_quote"),
            "problem_text": outcome_judge.QUOTE_PROBLEM_TEXT.get(c.get("quote_problem") or ("not_found" if c.get("downgraded_unverified_quote") else ""), ""),
        }
        for c in j.get("criteria_results") or []
    ]
    # D-110: 판정은 충족이어도 수행이 오류로 중단됐으면 끝까지 확인한 결과가 아니다 → '재확인 필요'
    needs_recheck = code == "SUCCESS" and pr.get("status") == "error"
    if needs_recheck:
        title, explain = RECHECK_TEXT
    # D-110: 실제로 다른 주소·페이지로 옮겨 갔는가(같은 페이지에서 필터만 바꾼 경우는 '시작 페이지')
    start_key = outcome_judge._url_key(pr.get("start_url"))
    moved = any((s.get("outcome") or {}).get("url_changed") or (s.get("outcome") or {}).get("action_effect") == "navigation"
                or (s.get("url") and outcome_judge._url_key(s.get("url")) != start_key) for s in pr.get("steps") or []) or \
        bool((pr.get("final_state") or {}).get("url")) and outcome_judge._url_key((pr.get("final_state") or {}).get("url")) != start_key
    return {
        "code": code,
        "title": title,
        "explain": explain,
        "criteria": criteria,
        "notes": j.get("notes") or [],
        "method": j.get("verification_level"),
        "navigation_required": not zero_click,
        "zero_click_confirmed": zero_click and code == "SUCCESS",
        "needs_recheck": needs_recheck,
        "moved": moved,
    }


def build_cause(judgement: dict | None) -> dict | None:
    fc = (judgement or {}).get("failure_classification") or {}
    if not fc.get("category"):
        return None
    return {
        "code": fc["category"],
        "title": CATEGORY_TEXT.get(fc["category"], fc["category"]),
        "confidence": CONFIDENCE_TEXT.get(fc.get("confidence"), fc.get("confidence")),
        "rationale": plain_terms(translate_codes(fc.get("rationale"))),
        "alternatives": [plain_terms(translate_codes(a)) for a in fc.get("alternative_explanations") or []],
        "is_ux_candidate": fc["category"] == "potential_ux_friction",
    }


SIGNAL_TEXT = {
    "backtracking": "이전 주소 재방문",
    "repeated": "같은 선택 반복",
}


def build_journey(path_result: dict, screenshot_url, targets: dict | None = None) -> tuple:
    """(에이전트가 실제로 한 행동 목록, 도착 화면). screenshot_url(filename) -> URL.
    클릭·완료 판단이 아닌 단계(결정 실패 등)의 reason에는 API 오류 원문이 들어 있어 화면에 내지 않는다."""
    targets = targets or {}
    signals = navigation_signal_steps(path_result.get("steps") or [])
    steps = []
    for s in path_result.get("steps") or []:
        action = s.get("action")
        outcome = s.get("outcome") or {}
        show_reason = action in ("click", "finish_success", "finish_failure") or action in NAV_LABEL
        if action == "click":
            label = f"{element_ref(s.get('element_text'))} 클릭"
        elif action == "finish_success":
            label = "여기서 목표를 이룰 수 있다고 판단"
        elif action == "finish_failure":
            label = "더 갈 곳이 없다고 판단"
        elif action in NAV_LABEL:
            label = NAV_LABEL[action]
        else:
            label = "다음 행동을 정하지 못함"
        effect = outcome.get("action_effect")
        steps.append({
            "no": s.get("step_no"),
            "title": _clean_title(s.get("title")) or site_label(s.get("url")),
            "url": s.get("url"),
            "action": action or "none",
            "label": label,
            "effect": effect,
            "effect_text": EFFECT_TEXT.get(effect, "") if effect else "",
            "policy_reason": s.get("policy_reason"),
            "reason": s.get("reason") if show_reason else None,
            "screenshot": screenshot_url(f"step_{s.get('step_no', 0):03d}.png"),
            "signals": [text for key, text in SIGNAL_TEXT.items() if s.get("step_no") in signals[key]],
            "target": targets.get(s.get("step_no")),
            # 이 단계에 걸린 시간(관찰·AI 판단·클릭·대기 포함, 실행 기록 그대로, D-059). 없으면 표시하지 않는다
            "seconds": round(s["timing"]["total_ms"] / 1000, 1) if isinstance((s.get("timing") or {}).get("total_ms"), (int, float)) else None,
        })
    # 직후 화면(C1, D-030): 실제로 저장된 파일만 쓴다. 없으면 이유를 보여 주고 다른 이미지로 대신하지 않는다
    legacy = (path_result.get("evidence_version") or 1) < 2
    for st, s in zip(steps, path_result.get("steps") or []):
        if s.get("after_screenshot_path"):
            st["after_screenshot"] = screenshot_url(f"step_{s.get('step_no', 0):03d}_after.png")
            st["after_missing"] = None
        else:
            st["after_screenshot"] = None
            st["after_missing"] = ("이 기록은 직후 화면을 저장하기 전 버전에서 실행됐습니다" if legacy
                                   else s.get("after_missing_reason") or "직후 화면 기록 없음")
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
        withheld = {
            "FAILURE": "목표에 도달하지 못한 실행이라 종합 점수를 내지 않았습니다.",
            "BLOCKED": "로그인·결제 같은 제한 때문에 멈춘 실행이라 종합 점수를 내지 않았습니다.",
        }.get(verdict["code"], "도달 여부를 판정할 수 없는 실행이라 종합 점수를 내지 않았습니다.")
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
            "target_findability": (m["target_findability"].get("score"), plain_terms(m["target_findability"].get("reason"))),
            "label_clarity": (m["label_clarity"].get("score"),
                              ("" if m["label_clarity"].get("basis") == LABEL_BASIS else
                               "이전 방식(과제 문장과의 관련성)으로 매긴 값이라 문제 판단에 쓰지 않습니다. ")
                              + plain_terms(m["label_clarity"].get("reason"))),
            "choice_clarity": (None if competition is None else 100 - competition,
                               plain_terms(m["choice_competition"].get("reason"))),
            "visual_clarity": (m["visual_clarity"].get("score"), plain_terms(m["visual_clarity"].get("reason"))),
        }
        per_step.append({
            "no": s.get("step_no"),
            "target": element_ref(s["target"].get("text")),
            "candidates": [element_ref(c.get("text")) for c in s.get("goal_candidates") or [] if c.get("text")],
            "selection_reason": plain_terms(s["target"].get("selection_reason")),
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


# 발견의 출처(D-064): '사이트에서 확인할 후보'와 '에이전트·자동화 기록', '과제 정의', '평가 방법'을 섞지 않는다.
# 에이전트의 탐색 행동(되돌아옴·반복)과 자동화 클릭 실패는 사이트 문제의 근거가 아니다(CLAUDE.md 원칙 4).
FINDING_ORIGIN = {
    "no_change": "site", "nav_failure": "site", "label_unclear": "site", "choice_crowded": "site", "clean_success": "site",
    "click_covered": "site", "popup_overlay": "site",
    "click_failed": "agent", "click_covered_auto": "agent", "backtrack": "agent", "repeat": "agent", "env_issue": "agent", "site_blocked": "agent",
    "task_unrunnable": "task",
    "policy_block": "method", "login_wall": "method", "new_window": "method", "zero_click": "method",
    "no_verdict": "method", "indeterminate": "method", "no_more_signals": "method",
}
ORIGIN_TEXT = {"site": "사이트 확인 후보", "agent": "에이전트·자동화 기록", "task": "과제 정의 문제", "method": "평가 방법"}
ORIGIN_ORDER = {"site": 0, "task": 1, "agent": 2, "method": 3}


def _finding(title, evidence, why, suggestion, basis, code, steps=None, element=None):
    """basis: 'measured'(직접 센 값), 'estimated'(휴리스틱·LLM 추정), 'method'(평가 방법에 관한 안내).
    code: 발견 종류(지침 연결 키, src/guidelines.py). steps: 근거가 있는 단계 번호. element: 클릭한 요소(text·role).
    origin: 사이트 후보(site)만 사이트 리포트의 '먼저 볼 문제'·공식 지침·커뮤니티 문제 유형에 쓴다(D-064)."""
    origin = FINDING_ORIGIN.get(code, "method")
    return {"title": title, "evidence": evidence, "why": why, "suggestion": suggestion, "basis": basis,
            "basis_text": {"measured": "측정", "estimated": "추정", "method": "평가 방법"}[basis],
            "code": code, "steps": sorted(set(steps or [])), "element": element,
            "origin": origin, "origin_text": ORIGIN_TEXT[origin]}


def load_clicked_elements(project_root: Path, path_result: dict) -> dict:
    """step_no -> 클릭한 요소의 이름·종류(그 단계 관찰 파일에서). 관찰 파일이 없으면 빠진다(종류를 추정하지 않는다)."""
    pid = path_result.get("path_run_id") or ""
    if not _SAFE_ID_RE.fullmatch(pid):
        return {}
    out = {}
    for s in path_result.get("steps") or []:
        no, eid = s.get("step_no"), s.get("element_id")
        if s.get("action") != "click" or not isinstance(no, int) or not eid:
            continue
        obs = _load_json(project_root / "data" / "path_runs" / pid / "steps" / f"step_{no:03d}.json")
        elements = obs.get("elements") if isinstance(obs, dict) else None
        el = next((e for e in elements if isinstance(e, dict) and e.get("element_id") == eid), None) \
            if isinstance(elements, list) else None
        if el:
            out[no] = {"text": el.get("text") or el.get("aria_label"), "role": guidelines.element_role(el)}
    return out


def build_findings(path_result: dict, verdict: dict, cause: dict | None, friction: dict | None,
                   elements: dict | None = None) -> list:
    """결과 화면의 '발견한 점과 개선 방향'. 판정·측정값·분류를 규칙으로 문장화할 뿐 새 점수를 만들지 않는다.
    UX 문제라고 단정하지 않는다: 측정된 사실과 추정을 basis로 구분해 표시한다. 항상 1개 이상을 낸다."""
    findings = []
    steps = path_result.get("steps") or []
    ne = measured_effort(path_result)
    signal = navigation_signal_steps(steps)
    elements = elements or {}

    def el(s):  # 단계 기록 + 관찰 파일의 요소 종류
        no = s.get("step_no")
        return {"text": s.get("element_text"), "role": (elements.get(no) or {}).get("role")}

    if not verdict["navigation_required"]:
        if verdict["zero_click_confirmed"]:
            title = "찾던 내용이 시작 페이지에 이미 있습니다"
            evidence = "AI가 다른 곳으로 이동하지 않고 끝냈고, 성공 여부를 따로 판단한 AI도 시작 페이지의 글자에서 성공 기준을 확인했습니다."
        else:
            title = "AI가 시작 페이지에서 바로 끝냈습니다"
            evidence = "AI가 다른 곳으로 이동하지 않고 끝냈습니다. 성공 여부를 따로 판단한 기록이 없어 아직 확인되지 않았습니다."
        findings.append(_finding(
            title, evidence,
            "시작 페이지 안에 답이 있다는 뜻입니다. 다만 다른 페이지로 찾아가는 길을 시험한 결과는 아닙니다.",
            "사이트의 첫 화면 주소로 다시 진단하면, 사용자가 이 페이지까지 찾아오는 길도 함께 볼 수 있습니다.",
            "method", "zero_click"))
        return findings

    if verdict["code"] == "NONE":
        findings.append(_finding(
            "독립 판정이 없는 실행입니다",
            "성공 기준과 독립 판정 기록이 없습니다(이전 버전 실행이거나 판정 단계 실패).",
            "에이전트의 자기 판정만 있어 목표에 도달했는지 확정할 수 없습니다.",
            "같은 과제를 현재 버전으로 다시 실행하세요.",
            "method", "no_verdict"))

    dead = [s for s in steps if (s.get("outcome") or {}).get("action_effect") == "no_observable_change"]
    if dead:
        names = ", ".join(element_ref(s.get("element_text")) for s in dead[:3])
        findings.append(_finding(
            "눌러도 변화가 관측되지 않은 요소가 있었습니다",
            f"{names} 클릭 후 주소·제목·클릭할 수 있는 요소 목록에 변화가 관측되지 않았습니다({len(dead)}회).",
            "클릭할 수 있어 보이는데 반응이 없으면 사용자는 같은 곳을 다시 누르거나 다른 길을 찾느라 시간을 씁니다. "
            "다만 기다린 시간 뒤에 바뀌었거나, 이 서비스가 비교하지 않는 부분(본문 글·이미지·스타일·스크롤 위치)만 바뀌었을 수도 있습니다.",
            "이 요소가 실제로 무엇을 하는지 확인하고, 동작한다면 결과가 화면에 보이게, 아니라면 클릭할 수 있어 보이지 않게 바꾸세요.",
            "measured", "no_change", [s.get("step_no") for s in dead], el(dead[0])))
    failed_clicks = [s for s in steps if (s.get("outcome") or {}).get("action_effect") == "error"]
    if failed_clicks:
        names = ", ".join(element_ref(s.get("element_text")) for s in failed_clicks[:3])
        kinds = outcome_judge.click_error_kinds(path_result)
        step_nos = [s.get("step_no") for s in failed_clicks]
        same_dd = [s for s in failed_clicks if ((s.get("outcome") or {}).get("intercept") or {}).get("same_dropdown")]
        if "covered" in kinds and same_dd:  # D-110: 같은 드롭다운 안의 요소가 가로챘다 → 자동화 도구의 한계일 가능성
            who = ((same_dd[0].get("outcome") or {}).get("intercept") or {})
            findings.append(_finding(
                "같은 드롭다운 안의 요소가 클릭을 가로챘습니다(자동화 한계 가능성)",
                f"{names} 클릭을 같은 드롭다운 안의 다른 요소({who.get('interceptor_text') or who.get('interceptor') or '이름 없는 요소'})가 가로챘고, "
                "label·상위 요소로 다시 눌러도 실행되지 않았습니다.",
                "드롭다운의 겉 상자와 안쪽 항목이 겹친 구조에서 자동화 도구가 흔히 겪는 일이라, 사람도 막힌다는 근거가 아닙니다.",
                "사이트를 고칠 근거로 쓰지 말고, 사람이 같은 드롭다운을 직접 열어 확인하세요.",
                "measured", "click_covered_auto", step_nos, el(same_dd[0])))
        elif "covered" in kinds:  # 겹친 요소가 클릭을 가로챘다는 브라우저 기록이 있을 때만 사이트 후보
            findings.append(_finding(
                "고른 요소 위에 다른 요소가 겹쳐 클릭되지 않았습니다",
                f"{names} 클릭을 다른 요소가 가로챘습니다(브라우저 기록: intercepts pointer events).",
                "겹친 팝업·배너·고정 메뉴라면 사람도 같은 곳에서 막힐 수 있습니다. 자동화 도구에서만 생기는 겹침일 수도 있습니다.",
                "그 단계 화면에서 요소 위에 팝업·배너·고정 메뉴가 겹쳐 있는지 사람이 확인하세요.",
                "measured", "click_covered", step_nos, el(failed_clicks[0])))
        else:
            gone = "element_not_found" in kinds
            findings.append(_finding(
                "자동화 클릭이 실행되지 않았습니다",
                f"{names} 클릭을 브라우저 자동화가 실행하지 못했습니다({len(failed_clicks)}회). "
                + ("관찰한 뒤 페이지가 다시 그려져 그 요소를 찾지 못했습니다(자동으로 바뀌는 영역 등)." if gone
                   else "원인은 기록만으로 확인되지 않았습니다(겹침 기록은 없음)."),
                "에이전트 실행의 실패이며, 사람도 같은 곳에서 막힌다는 근거가 아닙니다.",
                "사이트를 고칠 근거로 쓰지 마세요. 같은 과제를 다시 실행하거나 사람 테스트로 확인하세요.",
                "measured", "click_failed", step_nos, el(failed_clicks[0])))
    layer = [s for s in steps if s.get("popup")]  # D-106: 화면을 덮은 팝업(레이어)이 열려 있던 단계
    if layer:
        p0 = layer[0]["popup"]
        # 닫기 단계: close_popup이 실제로 닫았거나, 닫기 후보를 눌러 닫은 단계만(D-107)
        closes = [s for s in steps if (s.get("outcome") or {}).get("action_effect") == "popup_closed"
                  or (s.get("action") == "click" and (s.get("outcome") or {}).get("popup_closed"))]
        nameless = not any((s["popup"].get("close_candidates") or 0) for s in layer)
        findings.append(_finding(
            "팝업이 화면을 가렸습니다",
            f"{len(layer)}개 단계에서 ‘{p0.get('label') or '이름 없는 팝업'}’ 팝업이 열려 있었습니다"
            + (f"(팝업 밖 요소 {p0.get('covered_count')}개가 가려짐)" if p0.get("covered_count") else "") + "."
            + (f" AI가 팝업을 닫는 데 {len(closes)}단계를 썼습니다." if closes else "")
            + (" 팝업 안에서 이름이 있는 닫기 버튼을 찾지 못했습니다." if nameless else ""),
            "사용자도 원하는 내용을 보기 전에 팝업부터 닫아야 합니다. 닫기 버튼에 이름이 없으면 화면 낭독기 사용자는 무엇을 눌러야 하는지 알기 어렵습니다.",
            "과제와 관계없는 팝업은 첫 방문에 바로 띄우지 말고, 닫기 버튼에는 ‘닫기’ 같은 이름(aria-label)을 붙이세요.",
            "measured", "popup_overlay", [s.get("step_no") for s in layer], None))
    popups = [s for s in steps if (s.get("outcome") or {}).get("action_effect") == "popup_blocked"
              or (s.get("outcome") or {}).get("opened_in_same_tab")]
    if popups:
        same_tab = all((s.get("outcome") or {}).get("opened_in_same_tab") for s in popups)
        findings.append(_finding(
            "새 창으로 열리는 링크가 있었습니다",
            f"{', '.join(element_ref(s.get('element_text')) for s in popups[:3])} 클릭이 새 탭·팝업을 열려고 했습니다."
            + (" 평가를 이어가려고 같은 탭에서 열었습니다." if same_tab else ""),
            ("새 창은 사람에게도 흐름을 끊을 수 있습니다." if same_tab else
             "이 서비스는 같은 탭만 따라가므로 그 너머는 평가하지 못했습니다. 새 창은 사람에게도 흐름을 끊을 수 있습니다."),
            "중요한 경로라면 같은 탭에서 열리게 하거나, 새 창으로 열린다는 표시를 붙이세요.",
            "method", "new_window", [s.get("step_no") for s in popups], el(popups[0])))
    if ne["backtracking_count"]:
        findings.append(_finding(
            "에이전트가 이미 방문한 주소로 다시 돌아왔습니다",
            f"에이전트가 다른 페이지를 거쳐 이미 지나온 주소로 돌아온 횟수 {ne['backtracking_count']}회.",
            "에이전트의 탐색 경로 기록입니다. 메뉴 이름이 내용과 어긋났을 수도, 에이전트가 잘못 골랐을 수도 있어 "
            "이 기록만으로 사이트 문제라고 할 수 없습니다.",
            "사이트를 고치기 전에, 되돌아오기 직전에 에이전트가 고른 메뉴가 과제에 맞는 선택이었는지 사람이 확인하세요.",
            "measured", "backtrack", signal["backtracking"]))
    if ne["repeated_count"]:
        findings.append(_finding(
            "에이전트가 같은 행동을 반복했습니다",
            f"에이전트가 같은 요소를 연속으로 고른 횟수 {ne['repeated_count']}회.",
            "에이전트의 판단 오류일 수 있고, 다음에 무엇을 해야 할지 화면이 알려 주지 못했을 수도 있습니다. 이 기록만으로 구분할 수 없습니다.",
            "반복된 요소를 누른 뒤의 화면에 다음 단계가 분명히 보이는지 확인하세요.",
            "measured", "repeat", signal["repeated"],
            next((el(s) for s in steps if s.get("step_no") in signal["repeated"]), None)))
    if ne["blocked_by_policy_count"]:
        findings.append(_finding(
            "로그인·결제 같은 제한 행동이 필요했습니다",
            f"안전 정책이 클릭을 막은 횟수 {ne['blocked_by_policy_count']}회.",
            "이 서비스는 로그인·결제·제출을 하지 않으므로 그 너머는 평가하지 못했습니다.",
            "이 과제가 로그인 없이 가능해야 하는지 판단하세요. 로그인이 꼭 필요하다면 과제 범위를 그 앞까지로 줄여 다시 분석하세요.",
            "method", "policy_block", signal["blocked_by_policy"]))

    if cause and cause["code"] == "access_restriction" and not ne["blocked_by_policy_count"]:
        findings.append(_finding(
            "로그인이 필요한 화면에서 멈췄습니다",
            "도착 화면이 로그인 화면이었습니다(비밀번호 입력란과, 주소나 문서 제목의 로그인·계정 표시).",
            "이 서비스는 로그인하지 않으므로 그 너머는 평가하지 못했습니다.",
            "이 과제가 로그인 없이 가능해야 하는지 판단하세요. 로그인이 꼭 필요하다면 과제 범위를 그 앞까지로 줄여 다시 분석하세요.",
            "method", "login_wall"))
    if cause and cause["code"] == "automation_blocked":
        findings.append(_finding(
            "사이트가 자동화 접속을 막아 이 과제를 시험하지 못했습니다",
            cause["rationale"],
            "사람 방문자에게는 나타나지 않을 수 있는 화면입니다. 이 결과를 사이트의 사용성으로 해석하면 안 됩니다.",
            "같은 과제는 사람 테스트(첫 클릭 테스트 등)로 확인하세요. DETOUR는 보안 절차(캡차·제한 해제)를 시도하지 않습니다.",
            "method", "site_blocked"))
    elif cause and cause["code"] == "task_specification_error":
        findings.append(_finding(
            "이 과제는 에이전트로 판정할 수 있는 과제가 아니었습니다",
            cause["rationale"],
            "과제 정의의 문제이므로 사이트의 사용성으로 해석하면 안 됩니다.",
            "대상과 끝 상태가 분명한 과제로 고쳐 쓰거나(예: 클릭으로 갈 수 있는 화면), 사람 테스트로 확인하세요.",
            "method", "task_unrunnable"))
    elif cause and (cause["code"] in ("environment_failure", "service_error")
                    or (cause["code"] == "action_execution_error" and not failed_clicks)):  # 클릭 실패는 위 항목이 이미 설명한다
        findings.append(_finding(
            "사이트 문제가 아니라 DETOUR 서비스 오류입니다" if cause["code"] == "service_error"
            else "사이트 문제가 아니라 실행 환경 문제일 수 있습니다",
            f"실패 원인 분류가 ‘{cause['title']}’입니다(확신도 {cause['confidence']}).",
            "이 경우 결과를 사이트의 사용성으로 해석하면 안 됩니다.",
            "같은 과제를 한 번 더 실행해 결과가 반복되는지 확인하세요.",
            "method", "env_issue"))
    elif verdict["code"] == "FAILURE" and cause and cause["is_ux_candidate"]:
        findings.append(_finding(
            "목적지로 가는 길을 찾지 못했습니다",
            "실행 오류나 정책 차단 없이, 에이전트가 성공 기준에 맞는 화면에 도달하지 못했습니다.",
            "사람도 같은 곳에서 막힐 수 있다는 후보입니다. 에이전트 판단 오류일 가능성도 함께 남아 있습니다.",
            "첫 화면에서 목적지로 이어지는 링크가 보이는지, 그 이름이 사용자가 쓰는 말인지 사람이 직접 확인하세요.",
            "estimated", "nav_failure", [s.get("step_no") for s in steps if s.get("action") == "click"]))

    # 사이트 시험으로 유효하지 않은 실행(과제 정의 문제·자동화 차단)의 추정 점수, 클릭이 실행되지 않은 단계, 보안 절차 화면
    # 이후 단계의 추정 점수는 사이트 후보로 올리지 않는다(D-064). 실사용 네이버: '제한 해제'·실패한 기사 클릭의 이름 점수가
    # '먼저 볼 문제'에 올라왔다(LLM이 "클릭 결과가 오류였다"를 이름 탓으로 매김).
    invalid_run = bool(cause and cause["code"] in ("automation_blocked", "task_specification_error"))
    errored = {s.get("step_no") for s in failed_clicks}
    sec = [s.get("step_no") for s in steps if s.get("action") == "click"
           and outcome_judge.SECURITY_CONTROL_RE.search(str(s.get("element_text") or ""))]
    after_block = {s.get("step_no") for s in steps if sec and (s.get("step_no") or 0) >= min(sec)}
    clicked_targets = [st for st in (friction or {}).get("steps") or []
                       if st.get("metrics") and (st.get("target") or {}).get("target_type") != "goal_completion"
                       and not invalid_run and st.get("step_no") not in errored | after_block]
    # 추정 점수만으로는 문제를 만들지 않는다(D-044): 이름 점수는 '이름 ↔ 실제 목적·도착 결과'로 매긴 것(v0.3)만,
    # 선택지 수는 같은 단계(또는 바로 다음 단계)에 행동 신호(변화 없음·반복·되돌아옴)가 있을 때만 발견으로 올린다.
    behaved = set(signal["no_effect"]) | set(signal["repeated"]) | {n - 1 for n in signal["backtracking"]} | set(signal["backtracking"])
    for st in clicked_targets:
        m, ref = st["metrics"], element_ref(st["target"].get("text"))
        no = st.get("step_no")
        if not (st["target"].get("text") or "").strip():
            continue  # 이름을 관찰하지 못한 요소(이미지 alt·placeholder 미수집 등)는 '이름이 불명확'의 근거가 아니다(D-064)
        target = {"text": st["target"].get("text"), "role": (elements.get(no) or {}).get("role")}
        label = m["label_clarity"].get("score")
        if label is not None and label < LOW_LABEL_CLARITY and m["label_clarity"].get("basis") == LABEL_BASIS:
            findings.append(_finding(
                f"메뉴 이름 {ref}만으로는 목적을 알기 어려울 수 있습니다",
                f"이름의 명확성 추정 {label}점(LLM 판단). {plain_terms(m['label_clarity'].get('reason'))}".strip(),
                "이름만 보고 어디로 가는지 알기 어려우면 사용자는 망설이거나 다른 메뉴를 먼저 열어 봅니다.",
                "사용자가 과제를 말할 때 쓰는 단어로 이름을 바꾸거나 짧은 설명을 붙여 보세요.",
                "estimated", "label_unclear", [no], target))
        competition = m["choice_competition"].get("score")
        if competition is not None and 100 - competition < LOW_CHOICE_CLARITY and no in behaved:
            findings.append(_finding(
                f"{ref} 주변에 선택지가 많습니다",
                plain_terms(m["choice_competition"].get("reason")) or f"주변 선택지와의 구분 {100 - competition}점",
                "비슷한 위치에 고를 것이 많으면 원하는 항목을 찾는 데 시간이 더 걸립니다.",
                "이 과제에 중요한 항목을 묶거나 강조해 주변 선택지와 구분해 보세요.",
                "estimated", "choice_crowded", [no], target))

    if not findings:
        if verdict["code"] == "SUCCESS":
            findings.append(_finding(
                "이번 실행에서는 눈에 띄는 걸림돌이 없었습니다",
                f"클릭 {ne['click_count']}회로 목표에 도달했고, 변화 미관측·이전 주소 재방문·같은 선택 반복은 0회였습니다.",
                "한 번의 에이전트 실행 결과이므로 사람에게도 쉽다고 단정할 수는 없습니다.",
                "중요한 과제라면 실제 사용자 몇 명으로 같은 과제를 확인해 보세요.",
                "measured", "clean_success"))
        elif verdict["code"] == "INDETERMINATE":
            findings.append(_finding(
                "도달 여부를 판정할 근거가 부족했습니다",
                "도착 화면의 기록만으로는 성공 기준을 확인하거나 부정할 수 없었습니다.",
                "이 실행 결과로는 사이트의 쉬움·어려움을 말할 수 없습니다.",
                "성공 기준이 화면에서 확인 가능한 문장인지 검토하고, 같은 과제를 다시 실행하세요.",
                "method", "indeterminate"))
        else:
            known = f"실패 원인 후보는 위 ‘{cause['title']}’ 분류뿐이고, " if cause else ""
            findings.append(_finding(
                "추가로 측정된 걸림돌은 없습니다",
                f"{known}클릭 {ne['click_count']}회 동안 변화 미관측·이전 주소 재방문·같은 선택 반복·안전 정책 차단은 기록되지 않았습니다.",
                "사이트의 문제인지 에이전트의 판단 문제인지 이 기록만으로는 구분할 수 없습니다.",
                "에이전트가 지나간 화면을 보고, 목적지로 가는 링크가 첫 화면에서 보였는지 사람이 확인하세요.",
                "method", "no_more_signals"))
    return findings


# 실패 원인 분류를 '누구의 문제인가'로 묶는다(Phase 1 신뢰 계약). 사이트 문제 후보와 에이전트·관찰 한계를 섞지 않는다.
CAUSE_KIND = {
    "automation_blocked": "site_block",
    "potential_ux_friction": "site", "access_restriction": "policy", "task_specification_error": "task",
    "perception_error": "agent", "reasoning_error": "agent", "action_execution_error": "agent",
    "observation_failure": "observation", "environment_failure": "observation", "unknown_ambiguous": "unknown",
    "service_error": "service",
}
CAUSE_KIND_TEXT = {
    "site": "사이트의 사용성 문제 후보", "agent": "에이전트·자동화 한계", "observation": "브라우저·관찰 실패",
    "site_block": "사이트의 자동화 차단(사용성 문제 아님)",
    "service": "DETOUR 서비스 오류",
    "policy": "이 서비스의 안전 정책", "task": "과제 문장의 문제", "unknown": "원인 불명",
}
EXECUTION_OK = ("success", "finished_failure")  # 에이전트가 스스로 끝을 선언한 경우만 '끝까지 실행'


def build_summary(view: dict) -> dict:
    """과제 결과 맨 위 요약: 실행 → 판정 → 도달 → 관찰된 문제 → 추정 원인 → 다음 행동을 서로 다른 줄로.
    '에이전트가 완료를 선언함'과 '목표 도달'을 같은 말로 쓰지 않는다. 모든 값은 저장 기록에서 온다.
    다음 행동은 정해 둔 규칙으로 고른 추천이며, 화면 안 근거로 가는 링크를 붙인다."""
    v, ex, cause, b = view["verdict"], view["executor"], view.get("cause"), view["behavior"]
    first_signal = sorted(set(b["steps_of"]["no_effect"] + b["steps_of"]["backtracking"]
                              + b["steps_of"]["repeated"] + b["steps_of"]["blocked"] + b["steps_of"].get("popup", [])))
    rows = []
    finished = ex["status"] in EXECUTION_OK
    rows.append({"key": "run", "label": "수행", "tone": "ok" if finished else "warn",
                 "value": (f"끝까지 수행함 (수행한 AI 스스로는 ‘{ex['status_text']}’)" if finished
                           else f"도중에 멈춤: {ex['status_text']}" if ex["status_text"] else "실행 종료 상태 기록 없음(이전 버전 실행)"),
                 "href": "#journey-title"})
    judged = v["code"] in ("SUCCESS", "FAILURE", "BLOCKED")
    rows.append({"key": "judged", "label": "성공 여부 판단", "tone": "ok" if judged else "warn",
                 "value": "다른 AI가 페이지 글자를 보고 판단함" if judged
                 else ("판정 불가: 페이지 글자만으로는 근거가 부족함" if v["code"] == "INDETERMINATE"
                       else "따로 판단한 기록 없음"),
                 "href": "#verdict-title"})
    reached = {"SUCCESS": ("성공 기준 충족", "ok") if not v.get("needs_recheck") else ("재확인 필요(수행이 오류로 중단됨)", "warn"),
               "FAILURE": ("성공 기준 미충족", "no"),
               "BLOCKED": (f"{v.get('title') or VERDICT_TEXT['BLOCKED'][0]} — 시험하지 못함", "warn")}.get(v["code"], ("알 수 없음", "muted"))
    if not v["navigation_required"]:
        reached = ("시작 페이지에서 확인됨(이동 없음)", "muted")
    rows.append({"key": "reached", "label": "결과", "tone": reached[1], "value": reached[0], "href": "#verdict-title"})
    rows.append({"key": "observed", "label": "관찰된 문제", "tone": "no" if first_signal else "muted",
                 "value": (f"걸림돌 신호가 있는 단계 {len(first_signal)}개" if first_signal else "기록된 걸림돌 신호 없음"),
                 "href": f"#step-{first_signal[0]}" if first_signal else "#behavior-title"})
    if cause:
        kind = CAUSE_KIND.get(cause["code"], "unknown")
        rows.append({"key": "cause", "label": "추정 원인", "tone": "warn",
                     "value": f"{CAUSE_KIND_TEXT[kind]}: {cause['title']} (규칙 기반, 확신도 {cause['confidence']})",
                     "href": "#findings-title", "kind": kind})
    rows.append({"key": "next", "label": "다음에 할 일", "tone": "attention", **_next_action(v, ex, cause, first_signal)})
    return {"rows": rows, "finished": finished, "judged": judged}


def _next_action(v: dict, ex: dict, cause: dict | None, signal_steps: list) -> dict:
    kind = CAUSE_KIND.get((cause or {}).get("code"), None)
    if ex["status"] == "error":
        return {"value": "브라우저 오류로 끝났습니다. 같은 과제를 다시 수행해 재현되는지 먼저 확인하세요.", "href": "#journey-title"}
    if v["code"] == "INDETERMINATE" or v["code"] == "NONE":
        return {"value": "도착 화면과 판정 근거를 보고 사람이 판정을 검수하세요.", "href": "#review"}
    if v["code"] == "BLOCKED":
        return {"value": "로그인·결제·제출이 필요한 과제는 시험할 수 없습니다. 과제를 바꿔 다시 진단하세요.", "href": "#verdict-title"}
    if v["code"] == "FAILURE" and kind in ("agent", "observation", "service"):
        return {"value": "사이트 문제가 아닐 수 있습니다. 다시 수행해 같은 곳에서 막히는지 확인하세요.", "href": "#findings-title"}
    if signal_steps:
        return {"value": f"{signal_steps[0]}단계 화면에서 걸림돌 신호를 확인하세요.", "href": f"#step-{signal_steps[0]}"}
    if v["code"] == "FAILURE":
        return {"value": "지나간 길에서 목적지로 가는 링크가 보였는지 확인하세요.", "href": "#journey-title"}
    return {"value": "도착 화면이 정말 목표 화면인지 검수하세요.", "href": "#review"}


def build_result_view(run: dict, screenshot_url) -> dict:
    pr, judgement, friction = run["path_result"], run.get("judgement"), run.get("friction")
    journey, arrival = build_journey(pr, screenshot_url, run.get("click_targets"))
    ne = measured_effort(pr)
    signal_steps = navigation_signal_steps(pr.get("steps") or [])
    verdict, cause = build_verdict(judgement, pr), build_cause(judgement)
    findings = build_findings(pr, verdict, cause, friction, run.get("clicked_elements"))
    findings.sort(key=lambda f: ORIGIN_ORDER.get(f.get("origin"), 9))  # 사이트 후보가 먼저(번호·앵커도 이 순서)
    shots, first_seen = {j["no"]: j for j in journey}, {}
    for i, f in enumerate(findings, 1):  # 발견 → 근거 단계(화면 링크) + 관련 공식 지침(D-043)
        f["no"] = i
        f["evidence_steps"] = [{"no": n, "screenshot": (shots.get(n) or {}).get("screenshot")}
                               for n in f["steps"] if n in shots]
        # 공식 지침은 사이트 후보에만 붙인다: 에이전트 실패에 지침을 붙이면 위반처럼 보인다(D-064)
        f["guidelines"] = (guidelines.match(f, {"path_result": pr, "criteria_checked": bool(verdict["criteria"])})
                           if f.get("origin") == "site" else None)
        for c in (f["guidelines"] or {}).get("cards") or []:  # 같은 카드는 처음 나온 발견에서만 펼친다
            c["repeat_of"] = first_seen.get(c["card_id"])
            first_seen.setdefault(c["card_id"], i)
    stop_reason = pr.get("stop_reason")
    if pr.get("status") == "error":
        stop_reason = "실행 중 오류로 중단됐습니다. 자세한 내용은 실행 기록 파일(path_result.json)에 있습니다."
    view = {
        "path_run_id": pr.get("path_run_id"),
        "site": site_label(pr.get("start_url")),
        "start_url": pr.get("start_url"),
        "goal": pr.get("task"),
        "model": pr.get("model"),
        "mock": is_mock(pr),
        "started_at": (pr.get("started_at") or "")[:16].replace("T", " "),
        "started_at_kst": kst_text(pr.get("started_at")),
        "duration_s": round((pr.get("total_duration_ms") or 0) / 1000),
        "verdict": verdict,
        "cause": cause,
        "findings": findings,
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
            # 숫자 → 해당 단계 링크(D-020). 같은 단계가 여러 신호에 들어갈 수 있어 합산하지 않는다.
            "steps_of": {
                "no_effect": signal_steps["no_effect"],
                "backtracking": signal_steps["backtracking"],
                "repeated": signal_steps["repeated"],
                "blocked": signal_steps["blocked_by_policy"],
                "popup": [st.get("step_no") for st in pr.get("steps") or [] if st.get("popup")],  # D-107: 화면을 덮은 팝업
            },
        },
        "heuristics": build_heuristics(friction, verdict, ne),
        "human_review": ((judgement or {}).get("human_review") or {}).get("status"),
    }
    view["overview"] = build_summary(view)  # 'summary'는 쓰지 않는다: 저장된 LLM 요약을 내지 않는다는 회귀 검사(R-07)와 겹친다
    return view


def list_runs(project_root: Path, limit: int | None = None) -> list:
    """저장된 실행 목록(최신 순). 실행 ID가 시각으로 시작하므로 이름 역순이 곧 최신 순이다.
    예전에는 말없이 100개에서 잘랐다(Phase 1에서 발견) — 지금은 전부 읽고 화면에서 페이지로 나눈다."""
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
            # 실행 종료 상태와 과제 판정은 다른 축이다 — '완료'가 성공으로 읽히지 않게 따로 보인다(D-020).
            "executor_text": EXECUTOR_STATUS_TEXT.get(pr.get("status"), pr.get("status")),
            "model": pr.get("model"),
            "mock": is_mock(pr),
            "started_at": (pr.get("started_at") or "")[:16].replace("T", " "),
            "result": run_result_kind(verdict, pr),
            **run_states(run, verdict),
        })
    return rows


# ── 과제 기록 목록의 세 축(D-050): 과제 판정 / 실행 상태 / 사람 검토 ──
# 저장된 판정·실행 기록에서만 정한다. 저장 파일과 판정은 바꾸지 않는다. 화면을 채우려고 원인을 만들지 않는다.
VERDICT_KIND_TEXT = {"reached": "도달함", "not_reached": "도달하지 못함", "uncertain": "판정 불확실",
                     "unjudgeable": "판정 불가", "blocked": "로그인·정책으로 중단", "unknown": "판정 확인 필요"}
EXEC_KIND_TEXT = {"running": "실행 중", "completed": "실행 완료", "access_blocked": "접속 차단", "error": "실행 오류",
                  "unknown": "실행 상태 확인 필요"}
_FINISHED = {"success", "finished_failure", "repeated_action_detected", "max_steps_exceeded", "time_budget_exceeded",
             "blocked_by_policy"}  # blocked_by_site는 여기 넣지 않는다: 시험하지 못한 실행(run_states에서 access_blocked)


def _first(criteria: list, met: str) -> str | None:
    return next((c["text"] for c in criteria if c.get("met") == met and c.get("text")), None)


def run_states(run: dict, verdict: dict | None = None) -> dict:
    """실행 하나의 판정·실행 상태와 한 문장 요약(저장된 판정 근거·종료 상태·실행 기록에서만).
    - 접속 차단: 마지막 화면이 브라우저 오류 화면이거나, 1단계 안에 네트워크 실패가 5번 이상(outcome_judge의 환경 실패 신호와 같은 기준).
      단계 수가 적다는 것만으로는 정하지 않는다.
    - 접속 차단·실행 오류로 평가하지 못한 기록은 판정을 '판정 불가'로 보인다(저장된 판정은 상세 화면에 그대로)."""
    pr = run["path_result"]
    verdict = verdict or build_verdict(run.get("judgement"), pr)
    sig = outcome_judge._signals(pr)
    status, n = pr.get("status"), sig["step_count"]
    access = sig["final_is_error_page"] or (sig["network_fetch_failures"] >= 5 and n <= 1) or sig["site_blocked"]
    if status == "error" and sig["llm_call_failures"]:
        exec_kind = "error"
    elif access:
        exec_kind = "access_blocked"
    elif status == "error":
        exec_kind = "error"
    elif status in _FINISHED:
        exec_kind = "completed"
    else:
        exec_kind = "unknown"
    code, criteria = verdict["code"], verdict["criteria"]
    if exec_kind in ("access_blocked", "error"):
        kind = "unjudgeable"
    else:
        kind = {"SUCCESS": "reached", "FAILURE": "not_reached", "INDETERMINATE": "uncertain", "BLOCKED": "blocked"}.get(code, "unknown")
    stop = EXECUTOR_STATUS_TEXT.get(status, "")
    anchor = "#verdict-title"
    if exec_kind == "access_blocked" and sig["site_blocked"]:
        summary, anchor = (f"사이트가 자동화 접속을 막는 화면을 보여 {n}단계에서 멈췄고, 과제는 평가하지 못했습니다"
                           "(사이트의 사용성 문제가 아닙니다)."), "#step-arrival"
    elif exec_kind == "access_blocked":
        summary, anchor = f"사이트 화면이 열리지 않아(브라우저 오류 화면·네트워크 실패) {n}단계에서 멈췄고, 과제는 평가하지 못했습니다.", "#step-arrival"
    elif exec_kind == "error":
        anchor = f"#step-{n}" if n else "#verdict-title"
        if sig["llm_call_failures"]:
            summary = f"DETOUR의 AI 호출이 실패해 {n}단계에서 멈췄습니다. 사이트 문제가 아닙니다."
        elif sig["invalid_decisions"]:
            summary = f"에이전트가 다음 행동을 정하지 못해 {n}단계에서 멈췄습니다."
        else:
            summary = f"실행 오류로 {n}단계에서 멈췄습니다. 중단 원인 확인 필요."
    elif kind == "reached":
        met = _first(criteria, "yes")
        if not verdict["navigation_required"]:
            summary = "시작 페이지에서 이미 목표 상태였습니다(이동 없이 확인, 클릭 0회)."
        else:
            summary = f"성공 기준 ‘{met}’을 도착 화면에서 확인했습니다." if met else "독립 판정에서 도달을 확인했습니다. 판정 근거 확인 필요."
    elif kind == "not_reached":
        miss = _first(criteria, "no")
        head = f"{n}단계 · 에이전트 {stop}" if stop else f"{n}단계에서 멈춤"
        summary = f"{head} · 성공 기준 ‘{miss}’은 확인하지 못했습니다." if miss else f"{head} · 판정 근거 확인 필요."
    elif kind == "uncertain":
        unclear = _first(criteria, "unclear")
        summary = (f"‘{unclear}’을 화면 근거로 확인할 수 없어 판정을 내리지 못했습니다." if unclear
                   else "화면 근거만으로 성공 여부를 정할 수 없었습니다. 판정 근거 확인 필요.")
    elif kind == "blocked":
        summary = f"{verdict['explain']} ({n}단계)"
    else:
        summary = f"독립 판정 기록이 없습니다(에이전트: {stop or '종료 상태 없음'}, {n}단계). 판정 근거 확인 필요."
    return {"verdict_kind": kind, "verdict_kind_text": VERDICT_KIND_TEXT[kind], "exec_kind": exec_kind,
            "exec_kind_text": EXEC_KIND_TEXT[exec_kind], "summary": summary, "anchor": anchor,
            "domain": urlparse(pr.get("start_url") or "").netloc}


# /runs 결과 필터: 판정 코드와 실행 종료 상태를 사용자가 고르는 말로 묶는다. 실행 오류는 판정과 별개 축이다.
RESULT_FILTERS = {"reached": "목표 도달", "not_reached": "도달하지 못함", "blocked": "로그인·안전 정책으로 중단",
                  "undetermined": "판정 불가·판정 없음", "no_navigation": "시작 페이지에서 끝남", "error": "실행 오류"}
RUNS_PER_PAGE = 20
_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def run_result_kind(verdict: dict, pr: dict) -> str:
    if pr.get("status") == "error":
        return "error"
    if not verdict["navigation_required"]:
        return "no_navigation"
    return {"SUCCESS": "reached", "FAILURE": "not_reached", "BLOCKED": "blocked"}.get(verdict["code"], "undetermined")


REVIEW_FILTERS = {"needed": "검토 필요", "none": "검토 전", "done": "검토 완료"}


def filter_runs(rows: list, args) -> dict:
    """GET 인자(q, verdict, review, exec, site, from, to, sort, page)로 거르고 정렬·페이지를 나눈다. 잘못된 값은 조건이 없는 것으로 본다.
    정규화한 조건을 돌려줘 화면의 입력값·페이지 링크가 같은 조건을 유지하게 한다(URL에 저장 → 새로고침·뒤로 가기 보존).
    review 조건은 행의 review_kind·needs_review(화면에서 검수 기록으로 채움)를 쓴다."""
    q = (args.get("q") or "").strip()[:100]
    site = (args.get("site") or "").strip()
    verdict = args.get("verdict") if args.get("verdict") in VERDICT_KIND_TEXT else ""
    exec_kind = args.get("exec") if args.get("exec") in EXEC_KIND_TEXT else ""
    review = args.get("review") if args.get("review") in REVIEW_FILTERS else ""
    # 예전 ?result= 주소(D-033)는 예전 뜻 그대로 거른다(저장된 링크·북마크 호환). 화면의 새 조건은 verdict·exec·review
    legacy = args.get("result") if args.get("result") in RESULT_FILTERS and not (verdict or exec_kind) else ""
    date_from = args.get("from") if _DATE_RE.match(args.get("from") or "") else ""
    date_to = args.get("to") if _DATE_RE.match(args.get("to") or "") else ""
    sort = "old" if args.get("sort") == "old" else "new"
    sites = sorted({r["site"] for r in rows if r["site"]})
    if site not in sites:
        site = ""
    out = rows
    if q:
        needle = q.lower()
        out = [r for r in out if any(needle in (r.get(k) or "").lower() for k in ("goal", "site", "site_name", "domain"))]
    if site:
        out = [r for r in out if r["site"] == site]
    if legacy:
        out = [r for r in out if r["result"] == legacy]
    if verdict:
        out = [r for r in out if r.get("verdict_kind") == verdict]
    if exec_kind:
        out = [r for r in out if r.get("exec_kind") == exec_kind]
    if review == "needed":
        out = [r for r in out if r.get("needs_review")]
    elif review:
        out = [r for r in out if r.get("review_kind") == review]
    if date_from:
        out = [r for r in out if r["started_at"][:10] >= date_from]
    if date_to:
        out = [r for r in out if r["started_at"] and r["started_at"][:10] <= date_to]
    if sort == "old":
        out = list(reversed(out))
    pages = max(1, -(-len(out) // RUNS_PER_PAGE))
    try:
        page = min(max(1, int(args.get("page") or 1)), pages)
    except ValueError:
        page = 1
    params = {k: v for k, v in (("q", q), ("result", legacy), ("verdict", verdict), ("review", review), ("exec", exec_kind), ("site", site),
                                ("from", date_from), ("to", date_to), ("sort", "old" if sort == "old" else "")) if v}
    return {"rows": out[(page - 1) * RUNS_PER_PAGE: page * RUNS_PER_PAGE], "total": len(rows), "matched": len(out),
            "page": page, "pages": pages, "params": params, "sites": sites, "active": bool(params.keys() - {"sort"}),
            "q": q, "site": site, "verdict": verdict, "review": review, "exec": exec_kind, "result": legacy,
            "from": date_from, "to": date_to, "sort": sort}


