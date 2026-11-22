"""운영팀 데모 챌린지 시드 만들기(D-066).

tools/run_demo_scenario.py로 1회 실행한 기록에서, 진단의 챌린지 만들기와 같은 조건(AI 판정 '도달', 화면 밖 클릭 없음,
걸어갈 화면 증거 있음)을 통과한 것만 src/knowledge/demo_challenges/<slug>/ 에 기록(demo.json)과 화면 이미지를 둔다.
사람이 최종 화면과 성공 기준을 확인했다는 메모(--note)가 없으면 만들지 않는다. 같은 slug는 다시 쓰지 않는다.

  python tools/build_demo_challenge.py <slug> <path_run_id> --by 운영팀 --note "최종 화면에 ... 이 보이고 성공 기준과 맞음"
"""

from __future__ import annotations

import argparse
import json
import shutil
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src import challenge, result_view  # noqa: E402


class DemoBuildError(ValueError):
    pass


def build(root: Path, slug: str, path_run_id: str, by: str, note: str, out_root: Path | None = None) -> Path:
    out_root = out_root or challenge.DEMO_DIR
    if not challenge._SLUG.match(slug or ""):
        raise DemoBuildError(f"slug는 영문 소문자·숫자·-만: {slug!r}")
    if not (by or "").strip() or len((note or "").strip()) < 10:
        raise DemoBuildError("사람이 최종 화면과 성공 기준을 확인한 내용(--by, --note)이 필요합니다")
    out = out_root / slug
    if out.exists():
        raise DemoBuildError(f"이미 있는 slug입니다(다시 쓰지 않음): {slug}")
    run = result_view.load_run(root, path_run_id)
    if not run:
        raise DemoBuildError(f"실행 기록이 없습니다: {path_run_id}")
    states = result_view.run_states(run)
    if states["exec_kind"] in ("access_blocked", "error", "unknown") or states["verdict_kind"] != "reached":
        raise DemoBuildError(f"AI가 목적지에 도달한 기록만 데모가 됩니다(실행 {states['exec_kind']}, 판정 {states['verdict_kind']})")
    step = challenge.offscreen_click(root, run)
    if step is not None:
        raise DemoBuildError(f"{step}단계에서 AI가 저장 화면 밖을 눌렀습니다. 사람이 같은 길을 걸을 수 없습니다")
    pages = challenge.build_path(root, run)
    if not pages:
        raise DemoBuildError("걸어갈 화면 증거가 없습니다")
    pr = run["path_result"]
    snapshot = challenge.snapshot_from_run(pr.get("task") or "", run, pages)
    now = datetime.now(timezone.utc).isoformat()
    snapshot["operator_seed"] = {"slug": slug, "ran_on": "operator_machine", "run_tool": "tools/run_demo_scenario.py",
                                 "observation_run_id": pr.get("source_observation_run_id")}
    out.mkdir(parents=True)
    for p in pages:
        shutil.copy2(root / "data" / "path_runs" / path_run_id / p["shot"], out / p["shot"])
    demo = {"slug": slug, "diagnosis_id": f"operator-demo-{slug}", "task_id": pr.get("task_id") or "T-001", "path_run_id": path_run_id,
            "created_at": now, "snapshot": snapshot,
            "agent": {"started_at": pr.get("started_at") or now, "finished_at": pr.get("finished_at") or now,
                      "engine": challenge.agent_engine(pr, snapshot), "metrics": challenge._agent_metrics(pr)},
            "verified": {"by": by.strip(), "at": now, "note": note.strip()}}
    (out / "demo.json").write_text(json.dumps(demo, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    return out


def main(argv=None) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")
        except (AttributeError, ValueError):
            pass
    ap = argparse.ArgumentParser(description="운영팀 데모 챌린지 시드 만들기")
    ap.add_argument("slug")
    ap.add_argument("path_run_id")
    ap.add_argument("--by", required=True)
    ap.add_argument("--note", required=True)
    args = ap.parse_args(argv)
    try:
        out = build(ROOT, args.slug, args.path_run_id, args.by, args.note)
    except DemoBuildError as e:
        print(f"만들지 않음: {e}")
        return 1
    print(f"만듦: {out} ({len(list(out.iterdir())) - 1}개 화면)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
