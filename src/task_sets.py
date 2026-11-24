"""과제 세트(F3, D-031): 저장·수정(새 버전)·복제·재실행과 같은 조건 비교.

저장: data/task_sets/<set_id>.json — 세트 하나에 버전 목록. 버전은 덧붙이기만 한다(수정 = 새 버전, 이전 버전은 그대로).
- 버전 = 과제 목록(문장 + 성공 기준) + 실행 조건(화면 크기·최대 단계). 같은 버전으로 돈 진단끼리만 '같은 조건'이다.
- 성공 기준은 처음 만든 진단의 기준을 그대로 복사한다. 문장을 고친 과제는 기준을 비우고, 다시 진단을 시작할 때
  기존 검증 흐름(사용자가 '진단 시작'을 누를 때만 도는 기존 LLM 경로)이 새 기준을 만든다 — 이 모듈은 LLM을 부르지 않는다.
- 사이트·프로젝트: start_url의 origin으로 프로젝트에 연결한다(platform_db.project_id_for).
"""

from __future__ import annotations

import json
import os
import re
import secrets
import threading
from datetime import datetime, timezone
from pathlib import Path

from . import platform_db

SET_ID_RE = re.compile(r"^TS\d{8}T\d{6}_[0-9a-f]{6}$")
VIEWPORTS = {"desktop": {"label": "데스크톱 1280×800", "width": 1280, "height": 800},
             "mobile": {"label": "휴대폰 390×844", "width": 390, "height": 844}}
MAX_STEPS_RANGE = (3, 8)
DEFAULT_CONDITIONS = {"viewport": "desktop", "max_steps": 8}
MAX_ITEMS = 5
_lock = threading.Lock()


class TaskSetError(ValueError):
    pass


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _new_id() -> str:
    return "TS" + datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S") + "_" + secrets.token_hex(3)


def _dir(project_root: Path) -> Path:
    return Path(project_root) / "data" / "task_sets"


def _path(project_root: Path, set_id: str) -> Path:
    if not SET_ID_RE.match(set_id or ""):
        raise TaskSetError("과제 세트 ID가 올바르지 않습니다.")
    return _dir(project_root) / f"{set_id}.json"


def _save(project_root: Path, ts: dict) -> None:
    path = _path(project_root, ts["set_id"])
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(ts, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, path)


def load(project_root: Path, set_id: str) -> dict | None:
    try:
        data = json.loads(_path(project_root, set_id).read_text(encoding="utf-8"))
    except (OSError, ValueError, TaskSetError):
        return None
    if isinstance(data, dict) and data.get("deleted_at"):  # 지운 세트(D-075): 어디에서도 열리지 않는다
        return None
    return data if isinstance(data, dict) and data.get("versions") else None


def delete(project_root: Path, set_id: str, actor: str | None = None) -> bool:
    """과제 세트 지우기. 파일은 덧붙이기 동기화 때문에 지우지 않고 표시만 한다. 이 세트로 한 진단 기록은 그대로다."""
    ts = load(project_root, set_id)
    if not ts:
        return False
    ts.update(deleted_at=_now(), deleted_by=actor)
    _save(project_root, ts)
    return True


def list_sets(project_root: Path, project_id: str | None = None) -> list:
    out = []
    for p in sorted(_dir(project_root).glob("TS*.json"), reverse=True):
        ts = load(project_root, p.stem)
        if ts and (project_id is None or ts["project_id"] == project_id):
            out.append(ts)
    return out


def latest(ts: dict) -> dict:
    return ts["versions"][-1]


def version(ts: dict, number: int) -> dict | None:
    return next((v for v in ts["versions"] if v["version"] == number), None)


def clean_conditions(raw: dict | None) -> dict:
    raw = raw or {}
    vp = raw.get("viewport") if raw.get("viewport") in VIEWPORTS else DEFAULT_CONDITIONS["viewport"]
    try:
        steps = int(raw.get("max_steps") or DEFAULT_CONDITIONS["max_steps"])
    except (TypeError, ValueError):
        steps = DEFAULT_CONDITIONS["max_steps"]
    return {"viewport": vp, "max_steps": min(max(steps, MAX_STEPS_RANGE[0]), MAX_STEPS_RANGE[1])}


def viewport_size(conditions: dict) -> dict:
    v = VIEWPORTS[clean_conditions(conditions)["viewport"]]
    return {"width": v["width"], "height": v["height"]}


def conditions_text(conditions: dict) -> str:
    c = clean_conditions(conditions)
    return f"{VIEWPORTS[c['viewport']]['label']}, 최대 {c['max_steps']}단계"


def _item(goal: str, criteria, item_id: str, origin: str) -> dict:
    goal = " ".join((goal or "").split())[:120]
    if not goal:
        raise TaskSetError("과제 문장이 비어 있습니다.")
    criteria = [c for c in (criteria or []) if isinstance(c, dict)] or None
    return {"item_id": item_id, "goal": goal, "success_criteria": criteria, "criteria_origin": origin if criteria else "none"}


def create_from_diagnosis(project_root: Path, diag: dict, specs: list, name: str = "", conditions: dict | None = None) -> dict:
    """진단의 켠 과제(문장 + 그 진단에서 쓴 성공 기준)로 세트 v1을 만든다. 기준은 복사만 하고 새로 만들지 않는다."""
    by_id = {s.get("task_id"): s for s in specs if isinstance(s, dict)}
    picked = [t for t in diag.get("tasks") or [] if t.get("enabled") and t.get("status") not in ("off", "rejected")][:MAX_ITEMS]
    if not picked:
        raise TaskSetError("세트로 저장할 과제가 없습니다.")
    items = []
    for i, t in enumerate(picked, 1):
        spec = by_id.get(t["task_id"])
        same_goal = spec and spec.get("goal") == t["goal"]
        items.append(_item(t["goal"], spec.get("success_criteria") if same_goal else None, f"I-{i:03d}",
                           f"diagnosis {diag['diagnosis_id']} {t['task_id']}"))
    origin = platform_db.origin_of(diag["url"])
    ts = {"set_id": _new_id(), "name": (name or "").strip()[:60] or f"{diag.get('site') or ''} 과제 세트",
          "start_url": diag.get("start_url") or diag["url"], "project_id": platform_db.project_id_for(origin, diag.get("workspace_id")) if origin else None,
          "created_at": _now(), "copied_from": None,
          "versions": [{"version": 1, "created_at": _now(), "note": "진단에서 만듦",
                        "source": {"type": "diagnosis", "diagnosis_id": diag["diagnosis_id"]},
                        "conditions": clean_conditions(conditions), "items": items}]}
    with _lock:
        _save(project_root, ts)
    return ts


def claim(project_root: Path, guest_ws: str, workspace_id: str) -> int:
    """로그인 전 익명 공간의 과제 세트를 계정 공간의 프로젝트로 옮긴다(D-073). 프로젝트 ID는 origin + 공간에서 정해지므로
    익명 공간 기준 ID인 세트만 새 공간 기준 ID로 바꾼다. 과제·버전·실행 기록은 그대로다."""
    moved = 0
    for ts in list_sets(project_root):
        origin = platform_db.origin_of(ts.get("start_url"))
        if origin and ts.get("project_id") == platform_db.project_id_for(origin, guest_ws):
            ts["project_id"] = platform_db.project_id_for(origin, workspace_id)
            _save(project_root, ts)
            moved += 1
    return moved


def create_from_goals(project_root: Path, project_id: str, start_url: str, goals: list, name: str, source: dict) -> dict:
    """문장만 가진 세트 v1(PLAT-09 과제 가져오기, D-038). 성공 기준은 비워 두고, 진단을 시작할 때 기존 검증 흐름이 만든다."""
    goals = [" ".join((g or "").split())[:120] for g in goals if (g or "").strip()][:MAX_ITEMS]
    if not goals:
        raise TaskSetError("가져올 과제가 없습니다.")
    items = [_item(g, None, f"I-{i:03d}", "imported") for i, g in enumerate(goals, 1)]
    ts = {"set_id": _new_id(), "name": (name or "").strip()[:60] or "가져온 과제 세트", "start_url": start_url,
          "project_id": project_id, "created_at": _now(), "copied_from": None,
          "versions": [{"version": 1, "created_at": _now(), "note": "공동 과제에서 가져옴(사이트에 맞는지 검토 필요)",
                        "source": source, "conditions": clean_conditions(None), "items": items}]}
    with _lock:
        _save(project_root, ts)
    return ts


def add_version(project_root: Path, set_id: str, goals: list, conditions: dict, note: str = "", name: str | None = None) -> dict:
    """수정 = 새 버전. 문장이 그대로인 과제는 이전 기준을 이어받고(같은 item_id), 고치거나 새로 넣은 과제는 기준을 비운다."""
    with _lock:
        ts = load(project_root, set_id)
        if not ts:
            raise TaskSetError("과제 세트를 찾을 수 없습니다.")
        prev = latest(ts)
        prev_by_goal = {it["goal"]: it for it in prev["items"]}
        goals = [" ".join((g or "").split()) for g in goals if (g or "").strip()][:MAX_ITEMS]
        if not goals:
            raise TaskSetError("과제가 하나 이상 있어야 합니다.")
        used = {it["item_id"] for v in ts["versions"] for it in v["items"]}
        items = []
        for g in goals:
            old = prev_by_goal.get(g[:120])
            if old:
                items.append(dict(old))
            else:
                n = len(used) + 1
                while f"I-{n:03d}" in used:
                    n += 1
                used.add(f"I-{n:03d}")
                items.append(_item(g, None, f"I-{n:03d}", "none"))
        new = {"version": prev["version"] + 1, "created_at": _now(), "note": " ".join((note or "").split())[:200] or "수정",
               "source": {"type": "edit", "from_version": prev["version"]}, "conditions": clean_conditions(conditions),
               "items": items}
        if new["items"] == prev["items"] and new["conditions"] == prev["conditions"]:
            raise TaskSetError("바뀐 것이 없어 새 버전을 만들지 않았습니다.")
        if name is not None and name.strip():
            ts["name"] = name.strip()[:60]
        ts["versions"].append(new)
        _save(project_root, ts)
    return ts


def duplicate(project_root: Path, set_id: str) -> dict:
    """최신 버전을 새 세트의 v1로 복사한다(원래 세트는 그대로)."""
    src = load(project_root, set_id)
    if not src:
        raise TaskSetError("과제 세트를 찾을 수 없습니다.")
    v = latest(src)
    ts = {"set_id": _new_id(), "name": (src["name"] + " 복제")[:60], "start_url": src["start_url"],
          "project_id": src["project_id"], "created_at": _now(), "copied_from": {"set_id": set_id, "version": v["version"]},
          "versions": [{**json.loads(json.dumps(v)), "version": 1, "created_at": _now(), "note": f"{src['name']} v{v['version']} 복제",
                        "source": {"type": "copy", "set_id": set_id, "version": v["version"]}}]}
    with _lock:
        _save(project_root, ts)
    return ts


def tasks_for_run(ts: dict, v: dict) -> tuple:
    """재실행할 진단의 과제·성공 기준. 기준이 없는 과제는 source='user'로 둬 시작할 때 기존 검증 흐름이 기준을 만든다."""
    tasks, specs = [], []
    for i, it in enumerate(v["items"], 1):
        task_id = f"S-{i:03d}"
        has = bool(it["success_criteria"])
        tasks.append({"task_id": task_id, "item_id": it["item_id"], "goal": it["goal"], "original_goal": it["goal"],
                      "source": "task_set" if has else "user", "evidence_ids": [],
                      "validation": {"status": "accepted" if has else "unvalidated", "issues": [],
                                     "warnings": [] if has else ["criteria_from_validator"]},
                      "predicted_met_on_start": False, "enabled": True, "status": "pending"})
        if has:
            specs.append({"task_id": task_id, "goal": it["goal"], "success_criteria": it["success_criteria"],
                          "persona": "first_time_visitor", "source": "task_set", "status": "accepted",
                          "validation": {"status": "accepted", "issues": [], "warnings": []}, "criteria_errors": []})
    return tasks, {"task_specs": specs}
