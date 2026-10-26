"""Evidence(evidence.json) -> Open Task Candidate 추출 baseline (v0.1).

src/task_discovery.py("constrained_representative_v0.1"으로 취급하는 기존 baseline)와
비교하기 위한 대조군이다. task_discovery.py는 이 모듈에서 수정하지 않는다 — evidence
로딩/trim 유틸(load_evidence, trim_evidence, collect_valid_evidence_ids)만 그대로
재사용한다. 두 baseline이 "완전히 같은 입력"을 보게 만들어야, 결과 차이가 prompt(규칙
유무) 때문인지 다른 이유 때문인지 구분할 수 있기 때문이다.

이 baseline의 prompt(task_discovery_prompts_open.py)에는 Representative Task 정의,
Possible Action과의 구분, 수단/목적 통합, 세부 행동을 상위 목적 하나로 묶으라는 규칙,
"대표적인 것만 남기라"는 규칙을 의도적으로 넣지 않는다. 그래서 이 모듈도 constrained
baseline과 달리 후보 개수 상한(MAX_TASKS)을 두지 않는다 — 개수를 제한하는 것 자체가
"대표적인 것만 남기라"는 규칙을 코드로 강제하는 것과 같기 때문이다.

data/human_reference/ 아래 파일은 이 모듈의 어떤 함수에서도 읽지 않는다.
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

from .llm_client import DEFAULT_MODEL, LLMClientError, call_llm_json
from .task_discovery import collect_valid_evidence_ids, load_evidence, trim_evidence
from .task_discovery_prompts_open import OPEN_SYSTEM_PROMPT, build_open_user_prompt

METHOD = "open_v0.1"
VALID_CONFIDENCE = {"high", "medium", "low"}
REQUIRED_TASK_FIELDS = {"task_id", "task", "confidence", "evidence_ids", "rationale"}


class OpenTaskDiscoveryError(Exception):
    """Open baseline 실행 실패(LLM 출력이 스키마/근거 검증을 통과하지 못한 경우 등)."""


# ---------------------------------------------------------------------------
# 검증 (constrained baseline과 달리 개수 상한이 없다)
# ---------------------------------------------------------------------------


def validate_open_task_candidates(result: dict, valid_ids: set) -> list:
    """스키마/근거ID 위반을 전부 모아서 반환한다. 위반이 없으면 빈 리스트.

    task_discovery.validate_task_candidates()와 거의 같지만, MAX_TASKS 검사가
    없다 — Open baseline은 몇 개를 찾아내든(0개든 20개든) 그 자체가 관찰 대상이다.
    """
    errors: list[str] = []

    if "task_candidates" not in result:
        return ["task_candidates 필드가 없습니다"]

    candidates = result["task_candidates"]
    if not isinstance(candidates, list):
        return ["task_candidates가 배열이 아닙니다"]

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


def generate_open_task_candidates(
    evidence: dict,
    run_id: str,
    llm_call: Callable[[str, str], dict] = call_llm_json,
) -> dict:
    """evidence 전체(dict)를 받아 Open Task Discovery 결과 dict를 반환한다.

    task_discovery.generate_task_candidates()와 시그니처/구조를 맞췄다 — 두 baseline을
    같은 방식으로 호출/비교할 수 있게 하기 위함이다. 이 함수도 evidence(메모리상의
    dict)만 입력으로 받으므로 human_reference 파일에 구조적으로 접근할 수 없다.
    """
    trimmed = trim_evidence(evidence)
    valid_ids = collect_valid_evidence_ids(trimmed)

    user_prompt = build_open_user_prompt(trimmed)
    raw_result = llm_call(OPEN_SYSTEM_PROMPT, user_prompt)

    errors = validate_open_task_candidates(raw_result, valid_ids)
    if errors:
        raise OpenTaskDiscoveryError(
            "LLM 출력이 스키마/근거 검증을 통과하지 못했습니다:\n- " + "\n- ".join(errors)
        )

    if llm_call is call_llm_json:
        model_name = _current_model_name()
    else:
        model_name = getattr(llm_call, "__name__", "fake_llm")

    return {
        "run_id": run_id,
        "page": trimmed["page"],
        "method": METHOD,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "model": model_name,
        "task_candidates": raw_result["task_candidates"],
    }


def _current_model_name() -> str:
    import os

    from .llm_client import current_model_name

    return current_model_name()


# ---------------------------------------------------------------------------
# 저장
# ---------------------------------------------------------------------------


def save_open_task_candidates(project_root: Path, run_id: str, result: dict) -> Path:
    out_dir = project_root / "data" / "task_candidates" / run_id
    out_dir.mkdir(parents=True, exist_ok=True)
    out_path = out_dir / "open_v0.1.json"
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
    evidence_path = project_root / "data" / "runs" / run_id / "evidence.json"
    if not evidence_path.exists():
        raise OpenTaskDiscoveryError(f"evidence.json을 찾을 수 없습니다: {evidence_path}")

    evidence = load_evidence(evidence_path)
    result = generate_open_task_candidates(evidence, run_id=run_id, llm_call=llm_call)
    out_path = save_open_task_candidates(project_root, run_id, result)
    return {"result": result, "out_path": out_path}


def main(argv=None) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")
        except (AttributeError, ValueError):
            pass

    parser = argparse.ArgumentParser(
        description="evidence.json 하나로부터 Open(비제약) Task 후보를 생성한다."
    )
    parser.add_argument("run_id", help="data/runs/<run_id>/evidence.json의 run_id")
    args = parser.parse_args(argv)

    project_root = Path(__file__).resolve().parents[1]

    try:
        outcome = run_for_run_id(project_root, args.run_id)
    except (OpenTaskDiscoveryError, LLMClientError) as e:
        print(f"[실패] {e}", file=sys.stderr)
        return 1
    except Exception as e:  # noqa: BLE001
        print(f"[실패] 예상하지 못한 오류: {e}", file=sys.stderr)
        return 1

    result = outcome["result"]
    print("[성공] Open Task Discovery 완료")
    print(f"  run_id: {result['run_id']}")
    print(f"  url: {result['page']['url']}")
    print(f"  생성된 Task 수: {len(result['task_candidates'])}개")
    print(f"  저장 위치: {outcome['out_path']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
