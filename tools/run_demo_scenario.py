"""운영팀 데모 시나리오를 실제 모델로 1회 실행한다(D-066).

과제 문장만 운영팀이 정하고, 그 밖의 단계(과제 규칙 검사·성공 기준·실행·판정·마찰 분석)는 진단과 같은 코드를 쓴다.
같은 시나리오를 성공할 때까지 다시 돌리지 않는다 — 데모 화면은 'AI가 이 과제를 1회 실행했다'고 알리기 때문이다.

  python tools/run_demo_scenario.py <시작 주소> "<과제 문장>" --evidence "<첫 메뉴 글자>" --dry   # 관찰·규칙 검사만(LLM 0회)
  python tools/run_demo_scenario.py <시작 주소> "<과제 문장>" --evidence "<첫 메뉴 글자>"         # 실제 실행(유료)
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src import (  # noqa: E402
    browser_safety,
    observer,
    outcome_judge,
    path_executor,
    run_pipeline,
    step_friction_analyzer,
    task_discovery,
    task_validator,
)


def main(argv=None) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")
        except (AttributeError, ValueError):
            pass
    ap = argparse.ArgumentParser(description="운영팀 데모 시나리오 1회 실행")
    ap.add_argument("url")
    ap.add_argument("goal")
    ap.add_argument("--evidence", required=True, help="시작 화면에서 과제가 출발하는 요소의 글자(규칙 검사 근거)")
    ap.add_argument("--dry", action="store_true", help="관찰과 규칙 검사만 한다(LLM 호출 없음)")
    args = ap.parse_args(argv)

    env = {"mock": None} if args.dry else run_pipeline.preflight()
    policy = browser_safety.default_policy()
    decision = policy.check_url(args.url)
    if not decision.allowed:
        print(f"공개 인터넷 주소가 아닙니다: {decision.reason}")
        return 2
    usage_start = run_pipeline._usage_lines()

    obs = observer.run_observer(args.url, headless=True, project_root=ROOT, policy=policy)
    run_id = obs["run_id"]
    evidence = task_discovery.load_evidence(ROOT / "data" / "runs" / run_id / "evidence.json")
    trimmed = task_discovery.trim_evidence(evidence)
    print(f"관찰 {run_id}: 요소 {obs['element_count']}개, 제목 {evidence['page'].get('title')!r}")

    # 근거: 시작 화면에서 이 과제가 출발하는 요소(진단의 과제 찾기가 붙이는 evidence_ids와 같은 역할). Executor에게는 가지 않는다
    evidence_ids = [e["element_id"] for e in trimmed.get("elements", []) if (e.get("text") or e.get("aria_label") or "").strip() == args.evidence]
    if not evidence_ids:
        print(f"시작 화면에 {args.evidence!r} 요소가 없습니다. 시나리오를 다시 확인하세요.")
        return 1
    candidate = {"task_id": "T-001", "task": args.goal, "source": "operator_scenario", "confidence": "high",
                 "evidence_ids": evidence_ids[:1], "rationale": "운영팀 데모 시나리오(D-066)"}
    valid_ids = {e.get("element_id") for e in trimmed.get("elements", [])} | {c.get("content_id") for c in trimmed.get("content_blocks", [])}
    rules = task_validator.check_task_rules(candidate, [], valid_ids - {None}, trimmed.get("elements", []), trimmed.get("page"),
                                            trimmed.get("content_blocks"))
    print(f"규칙 검사: issues={rules['issues']} warnings={rules['warnings']}")
    if args.dry or rules["issues"]:
        return 0 if not rules["issues"] else 1

    specs = task_validator.validate_tasks({"run_id": run_id, "task_candidates": [candidate]}, trimmed)
    task_validator.save_task_specs(ROOT, run_id, specs)
    spec = specs["task_specs"][0]
    print(f"검증: {spec['status']} 기준 {len(spec['success_criteria'])}개 {spec['validation']}")
    for c in spec["success_criteria"]:
        print("   -", c.get("criterion"))
    if spec["status"] == "rejected":
        return 1

    task_info = {"task_method": "constrained", "task_id": spec["task_id"], "task": spec["goal"],
                 "start_url": evidence["page"]["url"], "source_observation_run_id": run_id}
    path_run_id = path_executor.make_path_run_id()
    pr = path_executor.execute_path(ROOT, path_run_id, task_info, headless=True, policy=policy)
    print(f"실행 {path_run_id}: {pr['status']} ({pr['total_steps']} 단계) — {pr['stop_reason']}")
    judgement = outcome_judge.judge_and_classify(ROOT, path_run_id, spec)
    verdict = judgement["judgement"]["verdict"]
    friction = step_friction_analyzer.analyze_path_run(ROOT, path_run_id, judge_verdict=verdict)
    step_friction_analyzer.save_friction_result(ROOT, path_run_id, friction)
    usage = run_pipeline._usage_since(usage_start)
    print(f"판정: {verdict} / 원인 {judgement['failure_classification']['category']} · LLM {usage['calls']}회 "
          f"(입력 {usage['input_tokens']} / 출력 {usage['output_tokens']} 토큰)")
    out = ROOT / "data" / "reports" / f"demo_{path_run_id}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps({"kind": "operator_demo_scenario", "url": args.url, "goal": args.goal, "observation_run_id": run_id,
                               "path_run_id": path_run_id, "executor_status": pr["status"], "verdict": verdict,
                               "llm_usage": usage, "model": pr.get("model"), "mock": env.get("mock"),
                               "created_at": datetime.now(timezone.utc).isoformat()}, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"기록: {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
