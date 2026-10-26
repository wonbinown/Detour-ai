"""DETOUR AI 전체 파이프라인 한 번 실행(CLI). 키만 넣으면 실제 OpenAI로 끝까지 돈다.

  python -m src.run_pipeline https://www.python.org/                # Task 1개 자동 선택
  python -m src.run_pipeline https://www.python.org/ --task T-002   # 지정
  python -m src.run_pipeline https://www.python.org/ --max-tasks 3  # 실행 가능한 Task 최대 3개

흐름: 안전 검사 -> Observer -> Task Discovery -> Task Validator -> (Task 선택) -> Path Executor
     -> Outcome Judge + 실패 분류 -> Step Friction Analyzer -> data/reports/<run_id>.json 요약
비용: 실행 전 OpenAI 키·모델을 확인하고, 이번 실행에서 쓴 토큰을 data/llm_usage.jsonl에서 집계해 보여 준다.
      실행 1개 Task ≈ 15~35회 호출. --max-tasks로 상한을 둔다.
Mock: DETOUR_LLM_PROVIDER=fake면 키 없이 돌고, 보고서에 mock=true가 남는다.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

from . import (
    browser_safety,
    llm_client,
    observer,
    outcome_judge,
    path_executor,
    step_friction_analyzer,
    task_discovery,
    task_validator,
)

PROJECT_ROOT = Path(__file__).resolve().parents[1]


class PipelineError(Exception):
    pass


def _usage_lines() -> int:
    path = llm_client._usage_log_path()
    if not path.exists():
        return 0
    with open(path, encoding="utf-8") as f:
        return sum(1 for _ in f)


def _usage_since(start_line: int) -> dict:
    path = llm_client._usage_log_path()
    totals = {"calls": 0, "failed_calls": 0, "input_tokens": 0, "output_tokens": 0}
    if not path.exists():
        return totals
    with open(path, encoding="utf-8") as f:
        for i, line in enumerate(f):
            if i < start_line:
                continue
            e = json.loads(line)
            totals["calls"] += 1
            totals["failed_calls"] += 0 if e.get("ok") else 1
            totals["input_tokens"] += e.get("input_tokens") or 0
            totals["output_tokens"] += e.get("output_tokens") or 0
    return totals


def preflight() -> dict:
    """실제 호출 전에 설정을 확인한다(과금 없음). fake면 통과."""
    provider = llm_client.current_provider()
    if provider == "fake":
        return {"provider": "fake", "mock": True}
    if not os.environ.get("OPENAI_API_KEY"):
        raise PipelineError("OPENAI_API_KEY가 없습니다. prjprd/.env에 넣으세요. (키 없이 시험: DETOUR_LLM_PROVIDER=fake)")
    if not os.environ.get("OPENAI_MODEL"):
        raise PipelineError("OPENAI_MODEL이 없습니다. `python -m src.llm_client --check`로 사용 가능한 모델을 확인해 .env에 넣으세요.")
    return {"provider": provider, "mock": False, "model": os.environ["OPENAI_MODEL"]}


def choose_tasks(specs: dict, requested: str | None, max_tasks: int) -> list:
    runnable = [s for s in specs["task_specs"] if s["status"] != "rejected"]
    if requested:
        chosen = [s for s in specs["task_specs"] if s["task_id"] == requested]
        if not chosen:
            raise PipelineError(f"task_id {requested!r}가 없습니다. 후보: {[s['task_id'] for s in specs['task_specs']]}")
        if chosen[0]["status"] == "rejected":
            raise PipelineError(f"{requested}는 검증에서 거절된 Task입니다: {chosen[0]['validation']['issues']}")
        return chosen
    # accepted 우선, 그다음 needs_review
    runnable.sort(key=lambda s: 0 if s["status"] == "accepted" else 1)
    return runnable[:max_tasks]


def run(url: str, task_id: str | None = None, max_tasks: int = 1, headless: bool = True,
        project_root: Path = PROJECT_ROOT, log=print) -> dict:
    env = preflight()
    usage_start = _usage_lines()
    policy = browser_safety.default_policy()
    decision = policy.check_url(url)
    if not decision.allowed:
        raise PipelineError(f"공개 인터넷 주소만 분석할 수 있습니다({decision.reason}).")

    log(f"[1/5] 관찰: {url}")
    obs = observer.run_observer(url, headless=headless, project_root=project_root, policy=policy)
    run_id = obs["run_id"]
    log(f"      run_id={run_id}  요소 {obs['element_count']}개, 본문 블록 {obs['content_block_count']}개")

    log("[2/5] Task 발견")
    td = task_discovery.run_for_run_id(project_root, run_id)["result"]
    log(f"      후보 {len(td['task_candidates'])}개")

    log("[3/5] Task 검증(성공 기준은 Judge 전용 파일에만 저장)")
    evidence = task_discovery.load_evidence(project_root / "data" / "runs" / run_id / "evidence.json")
    specs = task_validator.validate_tasks(td, task_discovery.trim_evidence(evidence))
    task_validator.save_task_specs(project_root, run_id, specs)
    for s in specs["task_specs"]:
        notes = s["validation"]["issues"] or s["validation"]["warnings"]
        log(f"      {s['task_id']} [{s['status']}] {s['goal']}" + (f"  ({', '.join(notes)})" if notes else ""))

    chosen = choose_tasks(specs, task_id, max_tasks)
    if not chosen:
        raise PipelineError("실행할 수 있는 Task가 없습니다(모두 거절 또는 후보 0개).")

    executions = []
    for spec in chosen:
        log(f"[4/5] 실행: {spec['task_id']} {spec['goal']}")
        task_info = {"task_method": "constrained", "task_id": spec["task_id"], "task": spec["goal"],
                     "start_url": evidence["page"]["url"], "source_observation_run_id": run_id}
        path_run_id = path_executor.make_path_run_id()
        pr = path_executor.execute_path(project_root, path_run_id, task_info, headless=headless, policy=policy)
        log(f"      에이전트 자기 판정: {pr['status']} ({pr['total_steps']} Step) — {pr['stop_reason']}")

        log("[5/5] 독립 판정 + 실패 분류 + 마찰 분석")
        judgement = outcome_judge.judge_and_classify(project_root, path_run_id, spec)
        verdict = judgement["judgement"]["verdict"]
        friction = step_friction_analyzer.analyze_path_run(project_root, path_run_id, judge_verdict=verdict)
        step_friction_analyzer.save_friction_result(project_root, path_run_id, friction)
        fc = judgement["failure_classification"]
        log(f"      독립 판정: {verdict}" + (f" / 실패 원인 후보: {fc['category']}(확신도 {fc['confidence']})" if fc["category"] else ""))
        executions.append({
            "task_id": spec["task_id"], "goal": spec["goal"], "path_run_id": path_run_id,
            "executor_status": pr["status"], "verdict": verdict, "failure_category": fc["category"],
            "failure_confidence": fc["confidence"], "steps": pr["total_steps"],
            "composite_status": friction["overall"]["composite_status"],
            "files": {
                "path_result": f"data/path_runs/{path_run_id}/path_result.json",
                "final_screenshot": f"data/path_runs/{path_run_id}/final.png",
                "judgement": f"data/judgements/{path_run_id}/judgement.json",
                "friction": f"data/friction_analysis/{path_run_id}/friction_result.json",
            },
        })

    usage = _usage_since(usage_start)
    report = {
        "run_id": run_id, "url": url, "created_at": datetime.now(timezone.utc).isoformat(),
        "mock": env["mock"], "provider": env["provider"], "model": llm_client.current_model_name(),
        "llm_usage": usage, "task_specs_file": f"data/task_specs/{run_id}/task_specs.json",
        "executions": executions,
        "notes": ["판정은 독립 Judge, 실패 원인은 규칙 기반 후보이며 사람 데이터로 검증되지 않았다.",
                  "휴리스틱 점수는 validated_human_metric=false."],
    }
    out = project_root / "data" / "reports" / f"{run_id}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    log(f"완료. LLM 호출 {usage['calls']}회(실패 {usage['failed_calls']}), 토큰 입력 {usage['input_tokens']} / 출력 {usage['output_tokens']}")
    log(f"보고서: {out}")
    return report


def main(argv=None) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")
        except (AttributeError, ValueError):
            pass
    ap = argparse.ArgumentParser(description="DETOUR AI 전체 파이프라인 실행")
    ap.add_argument("url")
    ap.add_argument("--task", help="실행할 task_id(예: T-001). 없으면 자동 선택")
    ap.add_argument("--max-tasks", type=int, default=1, help="자동 선택 시 실행할 최대 Task 수(비용 상한)")
    ap.add_argument("--headed", action="store_true", help="브라우저 창을 띄워 실행 과정을 본다")
    args = ap.parse_args(argv)
    try:
        report = run(args.url, args.task, args.max_tasks, headless=not args.headed)
    except (PipelineError, llm_client.LLMClientError, observer.ObserverError, path_executor.PathExecutorError,
            task_discovery.TaskDiscoveryError) as e:
        print(f"[중단] {e}", file=sys.stderr)
        return 1
    return 0 if report["executions"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
