"""constrained_representative_v0.1과 open_v0.1을 같은 evidence로 각각 실행하고 비교 저장한다.

src/task_discovery.py("constrained_representative_v0.1"으로 취급하는 기존 baseline)는
이 모듈에서 import만 하고 수정하지 않는다. src/task_discovery_open.py(신규 대조군)도
마찬가지로 import만 한다.

두 baseline은 독립적으로 실행된다 — 한쪽이 실패해도 다른 쪽 시도를 막지 않는다.
evidence.json은 한 번만 읽어 두 baseline에 동일하게 넘긴다(같은 입력이라는 것을
파일을 두 번 읽어 우연히 같게 만드는 게 아니라 구조적으로 보장하기 위함).

저장 결과:
    data/task_candidates/<run_id>/constrained_v0.1.json
    data/task_candidates/<run_id>/open_v0.1.json

기존 `python -m src.task_discovery <run_id>`가 만드는
data/task_candidates/<run_id>/task_candidates.json은 그대로 남아있다(하위 호환,
이 모듈이 건드리지 않음). 이 모듈은 비교용 산출물을 별도 파일명으로 추가할 뿐이다.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Callable

from .llm_client import LLMClientError, call_llm_json
from .task_discovery import TaskDiscoveryError, generate_task_candidates, load_evidence
from .task_discovery_open import OpenTaskDiscoveryError, generate_open_task_candidates


def save_constrained_task_candidates(project_root: Path, run_id: str, result: dict) -> Path:
    out_dir = project_root / "data" / "task_candidates" / run_id
    out_dir.mkdir(parents=True, exist_ok=True)
    out_path = out_dir / "constrained_v0.1.json"
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(result, f, ensure_ascii=False, indent=2)
    return out_path


def save_open_task_candidates(project_root: Path, run_id: str, result: dict) -> Path:
    out_dir = project_root / "data" / "task_candidates" / run_id
    out_dir.mkdir(parents=True, exist_ok=True)
    out_path = out_dir / "open_v0.1.json"
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(result, f, ensure_ascii=False, indent=2)
    return out_path


def run_compare_for_run_id(
    project_root: Path,
    run_id: str,
    constrained_llm_call: Callable[[str, str], dict] = call_llm_json,
    open_llm_call: Callable[[str, str], dict] = call_llm_json,
) -> dict:
    """두 baseline을 같은 evidence로 독립 실행한다.

    반환값의 "constrained"/"open" 각각에 {"ok": True, "result":..., "out_path":...}
    또는 {"ok": False, "error": "..."}를 담는다. 한쪽이 실패해도 예외를 던져 나머지
    시도를 막지 않는다 — 호출자가 반환값을 보고 어느 쪽이 실패했는지 판단한다.
    """
    evidence_path = project_root / "data" / "runs" / run_id / "evidence.json"
    if not evidence_path.exists():
        raise TaskDiscoveryError(f"evidence.json을 찾을 수 없습니다: {evidence_path}")

    evidence = load_evidence(evidence_path)

    outcome: dict = {"run_id": run_id, "constrained": None, "open": None}

    try:
        constrained_result = generate_task_candidates(
            evidence, run_id=run_id, llm_call=constrained_llm_call
        )
        constrained_path = save_constrained_task_candidates(project_root, run_id, constrained_result)
        outcome["constrained"] = {
            "ok": True,
            "result": constrained_result,
            "out_path": constrained_path,
        }
    except (TaskDiscoveryError, LLMClientError) as e:
        outcome["constrained"] = {"ok": False, "error": str(e)}

    try:
        open_result = generate_open_task_candidates(evidence, run_id=run_id, llm_call=open_llm_call)
        open_path = save_open_task_candidates(project_root, run_id, open_result)
        outcome["open"] = {"ok": True, "result": open_result, "out_path": open_path}
    except (OpenTaskDiscoveryError, LLMClientError) as e:
        outcome["open"] = {"ok": False, "error": str(e)}

    return outcome


def main(argv=None) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")
        except (AttributeError, ValueError):
            pass

    parser = argparse.ArgumentParser(
        description="같은 evidence.json으로 constrained_representative_v0.1과 open_v0.1을 각각 실행하고 비교 저장한다."
    )
    parser.add_argument("run_id", help="data/runs/<run_id>/evidence.json의 run_id")
    args = parser.parse_args(argv)

    project_root = Path(__file__).resolve().parents[1]

    try:
        outcome = run_compare_for_run_id(project_root, args.run_id)
    except TaskDiscoveryError as e:
        print(f"[실패] {e}", file=sys.stderr)
        return 1

    all_ok = True
    for label, key in (("constrained_representative_v0.1", "constrained"), ("open_v0.1", "open")):
        entry = outcome[key]
        if entry["ok"]:
            n = len(entry["result"]["task_candidates"])
            print(f"[성공] {label}: Task {n}개, 저장 위치: {entry['out_path']}")
        else:
            all_ok = False
            print(f"[실패] {label}: {entry['error']}", file=sys.stderr)

    return 0 if all_ok else 1


if __name__ == "__main__":
    sys.exit(main())
