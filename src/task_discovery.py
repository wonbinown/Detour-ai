"""Evidence(evidence.json) -> Representative Task Candidate 자동 추출 Baseline (v0.1).

observer.py와 완전히 분리된 모듈이다. observer.py나 기존 Observer 테스트는
이 모듈에서 import하지 않고, 수정하지도 않는다.

data/human_reference/ 아래 파일은 이 모듈의 어떤 함수에서도 읽지 않는다.
Human Reference는 이 baseline이 만든 결과를 "나중에 평가할 때만" 쓰는 것이지,
Task를 생성하는 이 코드 경로에는 절대 들어오지 않는다.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

from .llm_client import DEFAULT_MODEL, LLMClientError, call_llm_json
from .task_discovery_prompts import SYSTEM_PROMPT, build_user_prompt

VALID_CONFIDENCE = {"high", "medium", "low"}
REQUIRED_TASK_FIELDS = {"task_id", "task", "confidence", "evidence_ids", "rationale"}
MAX_TASKS = 5


class TaskDiscoveryError(Exception):
    """예상된 실행 실패(LLM 출력이 스키마/근거 검증을 통과하지 못한 경우 등)."""


# ---------------------------------------------------------------------------
# Evidence 로딩 / 최소 가공
# ---------------------------------------------------------------------------


def load_evidence(evidence_path: Path) -> dict:
    with open(evidence_path, "r", encoding="utf-8") as f:
        return json.load(f)


def trim_evidence(evidence: dict) -> dict:
    """Task 추론에 필요한 최소 필드만 남긴다.

    무엇을 남기고 뺐는지는 요약/판단이 아니라 필드 단위 투영(projection)이다 —
    text/heading 등 어떤 값도 줄이거나 고쳐 쓰지 않는다. excluded_elements와
    bounding_box는 이번 baseline의 Task 추론에 쓰지 않아 제외한다.
    """
    page = evidence.get("page", {})
    elements = evidence.get("elements", [])
    content_blocks = evidence.get("content_blocks", [])

    return {
        "page": {
            "url": page.get("url"),
            "title": page.get("title"),
        },
        "elements": [
            {
                "element_id": e.get("element_id"),
                "tag": e.get("tag"),
                "role": e.get("role"),
                "text": e.get("text"),
                "aria_label": e.get("aria_label"),
                "href": e.get("href"),
                "section_heading": e.get("section_heading"),
                "in_viewport": e.get("in_viewport"),
                "link_behavior_hint": e.get("link_behavior_hint"),
                "name_hint": e.get("name_hint"),
                "in_nav": e.get("in_nav"),
            }
            for e in elements
        ],
        "content_blocks": [
            {
                "content_id": c.get("content_id"),
                "tag": c.get("tag"),
                "text": c.get("text"),
                "heading": c.get("heading"),
                "in_viewport": c.get("in_viewport"),
            }
            for c in content_blocks
        ],
    }


def collect_valid_evidence_ids(trimmed: dict) -> set:
    ids = {e["element_id"] for e in trimmed["elements"] if e.get("element_id")}
    ids |= {c["content_id"] for c in trimmed["content_blocks"] if c.get("content_id")}
    return ids


# ---------------------------------------------------------------------------
# 검증
# ---------------------------------------------------------------------------


def validate_task_candidates(result: dict, valid_ids: set) -> list:
    """스키마/근거ID/개수 위반을 전부 모아서 반환한다. 위반이 없으면 빈 리스트.

    하나 걸렸다고 바로 멈추지 않고 전부 모아서 반환한다 — 어디서 얼마나
    실패하는지 관찰하는 것이 이번 baseline의 목적이기 때문이다.
    """
    errors: list[str] = []

    if "task_candidates" not in result:
        return ["task_candidates 필드가 없습니다"]

    candidates = result["task_candidates"]
    if not isinstance(candidates, list):
        return ["task_candidates가 배열이 아닙니다"]

    if len(candidates) > MAX_TASKS:
        errors.append(f"task_candidates가 {MAX_TASKS}개를 초과합니다: {len(candidates)}개")

    seen_task_ids = set()
    for i, c in enumerate(candidates):
        if not isinstance(c, dict):
            errors.append(f"[{i}] task_candidate가 객체가 아닙니다")
            continue

        missing = REQUIRED_TASK_FIELDS - set(c.keys())
        if missing:
            errors.append(f"[{i}] 필수 필드 누락: {sorted(missing)}")
            continue

        if c["task_id"] in seen_task_ids:
            errors.append(f"[{i}] task_id 중복: {c['task_id']!r}")
        seen_task_ids.add(c["task_id"])

        if not isinstance(c["task"], str) or not c["task"].strip():
            errors.append(f"[{i}] task가 비어있습니다")

        if c["confidence"] not in VALID_CONFIDENCE:
            errors.append(f"[{i}] confidence 값이 올바르지 않음: {c['confidence']!r}")

        if not isinstance(c["evidence_ids"], list) or len(c["evidence_ids"]) == 0:
            errors.append(f"[{i}] evidence_ids가 비어있거나 배열이 아닙니다")
        else:
            unknown = [eid for eid in c["evidence_ids"] if eid not in valid_ids]
            if unknown:
                errors.append(f"[{i}] evidence.json에 존재하지 않는 evidence_id 사용: {unknown}")

        if not isinstance(c["rationale"], str) or not c["rationale"].strip():
            errors.append(f"[{i}] rationale이 비어있습니다")

    return errors


# ---------------------------------------------------------------------------
# 생성
# ---------------------------------------------------------------------------


def generate_task_candidates(
    evidence: dict,
    run_id: str,
    llm_call: Callable[[str, str], dict] = call_llm_json,
) -> dict:
    """evidence 전체(dict)를 받아 Task Discovery 결과 dict를 반환한다.

    llm_call은 (system_prompt, user_prompt) -> dict 형태의 함수다. 기본값은
    실제 LLM을 호출하는 call_llm_json이지만, 테스트에서는 fake 함수를 넘겨
    실제 API 호출 없이 검증 로직만 확인할 수 있다.

    이 함수는 evidence(메모리상의 dict)만 입력으로 받는다 — 디스크의 어떤
    경로도 직접 읽지 않으므로, 호출자가 data/human_reference/ 아래 파일을
    이 함수에 넘기지 않는 한 구조적으로 섞일 수 없다.
    """
    trimmed = trim_evidence(evidence)
    valid_ids = collect_valid_evidence_ids(trimmed)

    user_prompt = build_user_prompt(trimmed)
    raw_result = llm_call(SYSTEM_PROMPT, user_prompt)

    errors = validate_task_candidates(raw_result, valid_ids)
    if errors:
        raise TaskDiscoveryError(
            "LLM 출력이 스키마/근거 검증을 통과하지 못했습니다:\n- " + "\n- ".join(errors)
        )

    candidates = rank_candidates(raw_result["task_candidates"], trimmed)

    if llm_call is call_llm_json:
        model_name = _current_model_name()
    else:
        model_name = getattr(llm_call, "__name__", "fake_llm")

    return {
        "run_id": run_id,
        "page": trimmed["page"],
        "method": "llm_single_pass_v0.1",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "model": model_name,
        "task_candidates": candidates,
    }


# 날짜·기간 표시(그날의 소식인 배너·공지): 12.1, 12/31, 2026.12, 12월 1일, ~ 12, (월), D-3
_DATED_RE = re.compile(r"\d{1,2}\s*[./]\s*\d{1,2}|\d{4}\s*[.\-/년]\s*\d{1,2}|\d{1,2}\s*월\s*\d{1,2}\s*일|~\s*\d|\([월화수목금토일]\)|D-\d+")


def rank_candidates(candidates: list, trimmed: dict) -> list:
    """D-107: 근거가 상단 메뉴(in_nav)에 있는 과제를 앞에, 근거가 모두 날짜·기간이 붙은 글(배너·공지)인 과제를 뒤에 둔다.
    같은 칸 안에서는 AI가 낸 순서를 지킨다. task_id는 새 순서대로 다시 매긴다."""
    by_id = {e["element_id"]: e for e in trimmed["elements"] if e.get("element_id")}
    by_id.update({c["content_id"]: c for c in trimmed["content_blocks"] if c.get("content_id")})

    def rank(c):
        ev = [by_id.get(i) or {} for i in c.get("evidence_ids") or []]
        if any(e.get("in_nav") for e in ev):
            return 0
        texts = [str(e.get("text") or "") for e in ev]
        return 2 if texts and all(_DATED_RE.search(t) for t in texts) else 1

    ordered = sorted(candidates, key=rank)
    return [{**c, "task_id": f"T-{i:03d}"} for i, c in enumerate(ordered, start=1)]


def _current_model_name() -> str:
    import os

    from .llm_client import current_model_name

    return current_model_name()


# ---------------------------------------------------------------------------
# 저장
# ---------------------------------------------------------------------------


def save_task_candidates(project_root: Path, run_id: str, result: dict) -> Path:
    out_dir = project_root / "data" / "task_candidates" / run_id
    out_dir.mkdir(parents=True, exist_ok=True)
    out_path = out_dir / "task_candidates.json"
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(result, f, ensure_ascii=False, indent=2)
    return out_path


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def run_for_run_id(
    project_root: Path,
    run_id: str,
    llm_call: Callable[[str, str], dict] = call_llm_json,
) -> dict:
    """evidence.json 로드 -> 생성 -> 저장까지의 전체 흐름.

    llm_call을 주입할 수 있게 해서, 테스트에서 실제 API 호출 없이 전체
    파이프라인(로드 -> trim -> prompt 구성 -> 검증 -> 저장)을 검증할 수 있다.
    """
    evidence_path = project_root / "data" / "runs" / run_id / "evidence.json"
    if not evidence_path.exists():
        raise TaskDiscoveryError(f"evidence.json을 찾을 수 없습니다: {evidence_path}")

    evidence = load_evidence(evidence_path)
    result = generate_task_candidates(evidence, run_id=run_id, llm_call=llm_call)
    out_path = save_task_candidates(project_root, run_id, result)
    return {"result": result, "out_path": out_path}


def main(argv=None) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")
        except (AttributeError, ValueError):
            pass

    parser = argparse.ArgumentParser(
        description="evidence.json 하나로부터 Representative Task 후보를 생성한다."
    )
    parser.add_argument("run_id", help="data/runs/<run_id>/evidence.json의 run_id")
    args = parser.parse_args(argv)

    project_root = Path(__file__).resolve().parents[1]

    try:
        outcome = run_for_run_id(project_root, args.run_id)
    except (TaskDiscoveryError, LLMClientError) as e:
        print(f"[실패] {e}", file=sys.stderr)
        return 1
    except Exception as e:  # noqa: BLE001
        print(f"[실패] 예상하지 못한 오류: {e}", file=sys.stderr)
        return 1

    result = outcome["result"]
    print("[성공] Task Discovery 완료")
    print(f"  run_id: {result['run_id']}")
    print(f"  url: {result['page']['url']}")
    print(f"  생성된 Task 수: {len(result['task_candidates'])}개")
    print(f"  저장 위치: {outcome['out_path']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
