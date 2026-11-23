"""운영팀 정밀 진단 기록 만들기(D-077).

tools/run_demo_scenario.py로 과제마다 1회 실행한 기록과, 사람이 도착 화면을 확인한 메모로 src/knowledge/ops_diagnoses/<site_key>.json과
도착 화면 사진(JPEG)을 만든다. 확인 메모가 없는 과제는 넣지 않는다. 진단할 수 없었던 사이트는 이유만 남긴다.

  python tools/build_ops_diagnosis.py <results.jsonl> <notes.json> [<skipped.json>]
  notes.json: {"<path_run_id>": "도착 화면에 ... 이 보여 성공 기준과 맞음" , ...}
"""

from __future__ import annotations

import json
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src import community_hub, diagnosis, ops_diagnoses, result_view  # noqa: E402

# 과제 리포트 요약(D-068)과 같은 말: 판정 코드 · 종료 상태
HEAD_VERDICT = {"SUCCESS": "목표 도달 확인", "FAILURE": "목표 도달 못 함", "INDETERMINATE": "도달 여부 불확실", "BLOCKED": "제한으로 판정 중단"}
HEAD_EXIT = {"success": "정상 종료", "finished_failure": "에이전트가 실패를 선언하고 종료", "error": "오류로 종료",
             "max_steps_exceeded": "단계 한도로 종료", "repeated_action_detected": "같은 행동 반복으로 종료",
             "blocked_by_site": "사이트의 자동화 차단으로 종료"}
STEP_TEXT = {"finish_success": "여기서 목표를 이룰 수 있다고 판단", "finish_failure": "더 갈 곳이 없다고 판단"}


def path_lines(pr: dict) -> list:
    out = []
    for st in pr.get("steps") or []:
        act, eff = st.get("action"), (st.get("outcome") or {}).get("action_effect")
        if act == "click":
            line = f"{result_view.element_ref(st.get('element_text'))} 클릭"
            if eff in ("no_observable_change", "error", "popup_blocked", "blocked_by_policy"):
                line += f" ({result_view.EFFECT_TEXT.get(eff, eff)})"
        else:
            line = STEP_TEXT.get(act, act or "판단")
        out.append(line)
    return out


def to_jpeg(png: Path, out: Path) -> bool:
    """PNG 도착 화면을 JPEG(품질 70)로. Pillow 없이 Chromium으로 다시 찍는다."""
    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        b = p.chromium.launch()
        page = b.new_page(viewport={"width": 1280, "height": 800})
        page.goto(png.resolve().as_uri())
        page.screenshot(path=str(out), type="jpeg", quality=70, clip={"x": 0, "y": 0, "width": 1280, "height": 800})
        b.close()
    return out.exists()


def build(results: list, notes: dict, skipped: list, out_dir: Path | None = None) -> list:
    out_dir = out_dir or ops_diagnoses.DIR
    (out_dir / "img").mkdir(parents=True, exist_ok=True)
    names = {community_hub.site_key(x.get("url", "").split("/")[2]): x.get("name") for x in
             json.loads(community_hub.SEED_FILE.read_text(encoding="utf-8")).get("sites", [])}
    code = subprocess.run(["git", "-C", str(ROOT), "rev-parse", "--short", "HEAD"], capture_output=True, text=True).stdout.strip()
    sites: dict = {}
    for r in results:
        pid = r.get("path_run_id")
        if not pid or pid not in notes:
            continue
        run = result_view.load_run(ROOT, pid)
        if not run:
            continue
        pr = run["path_result"]
        view = result_view.build_result_view(run, lambda f: f)
        kind = diagnosis.task_outcome(ROOT, {"path_run_id": pid})["kind"]
        key = community_hub.site_key(r["site"])
        site = sites.setdefault(key, {"site_key": key, "site_name": names.get(key) or key, "url": r["url"], "model": pr.get("model"),
                                       "run_date": (pr.get("started_at") or "")[:10], "code": code, "tasks": []})
        n = len(site["tasks"]) + 1
        shot = next((ROOT / "data" / "path_runs" / pid / f for f in ("final.png",) if (ROOT / "data" / "path_runs" / pid / f).exists()), None)
        img = f"{key.replace('.', '-')}-{n}.jpg"
        final_img = img if shot and to_jpeg(shot, out_dir / "img" / img) else None
        v = view["verdict"]
        quote = next((c["quote"] for c in v["criteria"] if c["met"] == "yes" and c.get("quote") and not c.get("downgraded")), None)
        site["tasks"].append({
            "goal": pr.get("task"), "kind": kind, "kind_text": diagnosis.KIND_TEXT.get(kind, kind),
            "line": f"{HEAD_VERDICT.get(v['code'], '판정 기록 없음')} · {HEAD_EXIT.get(pr.get('status'), result_view.EXECUTOR_STATUS_TEXT.get(pr.get('status'), '종료'))}",
            "clicks": sum(1 for s in pr.get("steps") or [] if s.get("action") == "click"),
            "seconds": round((pr.get("total_duration_ms") or 0) / 1000), "llm_calls": int(r["llm"]) if r.get("llm") else None,
            "path": path_lines(pr), "observation": None,
            "quote": (quote[:117] + "…") if quote and len(quote) > 120 else quote, "final_img": final_img, "path_run_id": pid,
            "verified": {"by": "운영팀", "at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "note": notes[pid]}})
    for s in skipped:
        key = community_hub.site_key(s["site"])
        sites.setdefault(key, {"site_key": key, "site_name": names.get(key) or key, "url": s["url"], "tasks": [],
                               "run_date": datetime.now(timezone.utc).date().isoformat(), "code": code})["skipped"] = s["reason"]
    written = []
    for key, rec in sites.items():
        p = out_dir / f"{key}.json"
        p.write_text(json.dumps(rec, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
        written.append(p)
    return written


if __name__ == "__main__":
    res = [json.loads(line) for line in Path(sys.argv[1]).read_text(encoding="utf-8").splitlines() if line.strip()]
    nts = json.loads(Path(sys.argv[2]).read_text(encoding="utf-8"))
    skp = json.loads(Path(sys.argv[3]).read_text(encoding="utf-8")) if len(sys.argv) > 3 else []
    for w in build(res, nts, skp):
        print("wrote", w)
