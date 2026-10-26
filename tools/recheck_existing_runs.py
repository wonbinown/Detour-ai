"""기존 실제 실행 데이터(data/path_runs, data/friction_analysis)를 v0.2 로직으로 다시 계산해 전후를 비교한다.

- LLM을 호출하지 않는다: 저장된 Step 지표(friction_result.json의 steps)를 재사용하고,
  navigation effort·종합 점수 산출 여부·요약 문장만 v0.2 규칙으로 다시 만든다.
- 원본 data/ 파일은 읽기만 한다. 결과는 --out 마크다운 파일로만 쓴다.
- 독립 판정(Judge)은 과거 실행에 final_state·성공 기준이 없어 적용할 수 없다 -> completion_basis는
  executor_self_report로 남는다(한계로 명시).

Usage: python tools/recheck_existing_runs.py --out docs/test_artifacts/real_data_recheck.md
"""

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src import step_friction_analyzer as sfa  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    args = ap.parse_args()

    rows = []
    for fr_path in sorted((ROOT / "data" / "friction_analysis").glob("*/friction_result.json")):
        run_id = fr_path.parent.name
        pr_path = ROOT / "data" / "path_runs" / run_id / "path_result.json"
        if not pr_path.exists():
            continue
        old = json.loads(fr_path.read_text(encoding="utf-8"))
        pr = json.loads(pr_path.read_text(encoding="utf-8"))
        ne = sfa.compute_navigation_effort(pr)
        overall = sfa.compute_overall(old["steps"], ne, task_completed=bool(pr.get("success")))
        summary = sfa.build_summary(pr["task"], old["steps"], overall, ne, pr.get("status"))
        host = pr["start_url"].split("/")[2]
        rows.append({
            "run": run_id[:24], "host": host, "status": pr.get("status"), "steps": pr.get("total_steps"),
            "old_F": old["overall"].get("estimated_ux_friction"), "new_F": overall["estimated_ux_friction"],
            "old_nav": old["overall"].get("navigation_effort"), "new_nav": ne["score"],
            "old_backtrack": (old.get("navigation_effort_detail") or {}).get("backtracking_count"),
            "new_backtrack": ne["backtracking_count"], "same_url": ne["same_url_step_count"],
            "old_claims_reached": "완료 지점에 도달" in (old.get("summary") or ""),
            "new_claims_reached": "도달했다" in summary,
            "composite_status": overall["composite_status"],
        })

    lines = [
        "# 기존 실제 실행 데이터 재계산 (v0.1 → v0.2)",
        "",
        "생성: `python tools/recheck_existing_runs.py` · 원본: `data/path_runs`, `data/friction_analysis`(2026-09, Gemini 실행) · "
        "LLM 호출 없음(저장된 Step 지표 재사용). 과거 실행에는 final_state와 성공 기준이 없어 **독립 판정은 적용하지 못했다** "
        "(완료 여부는 Executor 자기 판정 기준).",
        "",
        "| run | host | status | steps | F v0.1 | F v0.2 | Nav v0.1 | Nav v0.2 | 되돌아감 v0.1→v0.2 | 같은 URL | '도달' 주장 v0.1→v0.2 | composite |",
        "|---|---|---|---|---|---|---|---|---|---|---|---|",
    ]
    for r in rows:
        lines.append(
            f"| {r['run']} | {r['host']} | {r['status']} | {r['steps']} | {r['old_F']} | {r['new_F']} | {r['old_nav']} | "
            f"{r['new_nav']} | {r['old_backtrack']}→{r['new_backtrack']} | {r['same_url']} | "
            f"{r['old_claims_reached']}→{r['new_claims_reached']} | {r['composite_status']} |"
        )
    failed = [r for r in rows if r["status"] != "success"]
    lines += [
        "",
        f"- 실행 {len(rows)}건 중 실패 {len(failed)}건: v0.1은 그중 {sum(r['old_claims_reached'] for r in failed)}건에 '완료 지점에 도달'을 썼고, "
        f"v0.2는 {sum(r['new_claims_reached'] for r in failed)}건.",
        f"- 실패 실행의 종합 friction: v0.1 {[r['old_F'] for r in failed]} → v0.2 {[r['new_F'] for r in failed]}(산출 안 함).",
        f"- 되돌아감 횟수가 바뀐 실행: {sum(1 for r in rows if r['old_backtrack'] != r['new_backtrack'])}건.",
    ]
    Path(args.out).parent.mkdir(parents=True, exist_ok=True)
    Path(args.out).write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("\n".join(lines[-3:]))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
