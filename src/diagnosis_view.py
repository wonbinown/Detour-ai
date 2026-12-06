"""사이트 진단 화면용 view model. 저장된 진단 파일과 실행 파일을 읽어 화면에 그릴 값만 만든다.

새 판정·점수를 만들지 않는다. 숫자는 모두 저장된 기록(diagnosis.json, path_runs, judgements)에서 나온다.
URL은 호출하는 쪽(web_app)이 넘긴 함수로 만든다 — 이 모듈은 Flask를 모른다.
"""

from __future__ import annotations

import re
from datetime import datetime, timezone
from pathlib import Path

from . import diagnosis, result_view

STATUS_TEXT = {
    "preparing": "준비 중",
    "ready": "과제 검토 대기",
    "queued": "수행 대기",
    "running": "수행 중",
    "completed": "수행 끝남",  # '완료'는 성공으로 읽혔다(감사 P0). 끝났다는 것과 도달했다는 것은 다른 말이다
    "interrupted": "중단됨",
    "failed": "실패",
}
STATUS_TONE = {"preparing": "active", "ready": "attention", "queued": "active", "running": "active",
               "completed": "done", "interrupted": "warn", "failed": "error"}

STAGES = [("observe", "첫 화면 관찰"), ("discover", "과제 후보 찾기"), ("validate", "성공 기준 만들기")]

VALIDATION_TEXT = {
    **result_view.VALIDATION_TEXT,
    "likely_met_on_start_page": "시작 페이지에 이미 답이 있어 보입니다. 켜면 다른 페이지로 찾아가는 길은 평가되지 않을 수 있습니다",
    "criteria_from_validator": "과제 세트에서 고친 과제라 성공 기준이 없습니다. 진단을 시작할 때 새로 만듭니다(이 과제만 이전 버전과 같은 조건이 아님)",
}

# 검증에서 빠진 과제를 사용자가 고쳐 쓸 수 있게(D-090): 이유마다 '왜'와 '이렇게 고쳐 보세요(예시)'.
# 예시는 문장 모양만 보여 준다(특정 사이트의 정답이 아니다). human=True면 사람 챌린지로는 쓸 수 있는 과제다
REASON_HELP = {
    "evidence_missing_or_unknown": {"why": "AI가 이 과제를 짐작한 근거가 첫 화면 기록에 없습니다.",
                                    "fix": ("사이트 안내를 본다", "자주 묻는 질문 목록을 연다")},
    "ui_command_not_user_goal": {"why": "어디를 누를지 정해 주면 AI가 길을 찾을 필요가 없어 평가가 되지 않습니다.",
                                 "fix": ("Downloads를 클릭한다", "최신 버전을 내려받는 화면을 연다")},
    "too_vague": {"why": "무엇을 찾으면 끝나는지 알 수 있어야 판정자가 도달 여부를 정할 수 있습니다.",
                  "fix": ("가격", "요금제별 가격이 나온 화면을 연다")},
    "requires_restricted_action": {"why": "안전을 위해 AI는 로그인·결제·글 제출·가입을 하지 않습니다. 그 전 단계까지는 할 수 있습니다.",
                                   "fix": ("회원가입한다", "회원가입 방법 안내를 찾는다")},  # 사람 테스트로도 내지 않는다(first_click)
    "needs_text_input": {"why": "AI는 클릭만 하고 글자를 입력하지 않습니다. 메뉴를 따라 찾을 수 있는 일로 바꾸면 됩니다.",
                         "fix": ("‘환불’을 검색한다", "환불 규정 안내 화면을 연다"), "human": True},
    "vague_target": {"why": "‘관심 있는’, ‘원하는’은 사람마다 달라 판정자가 맞는 화면을 정할 수 없습니다.",
                     "fix": ("관심 있는 학과 정보를 본다", "컴퓨터공학과 교육과정 화면을 연다")},
    "meta_goal_not_user_action": {"why": "DETOUR는 사이트를 쓰는 사람의 일을 대신 해 봅니다. 사이트를 평가하는 문장은 수행할 수 없습니다.",
                                  "fix": ("메뉴 구성이 쉬운지 확인한다", "배송비 안내 화면을 찾는다")},
    "restates_page_copy": {"why": "화면에 보이는 글을 그대로 옮기면 길을 찾지 않고 글자만 맞춰도 끝납니다.",
                           "fix": ("지금 가입하고 첫 달 무료", "첫 달 무료 조건을 확인한다")},
    "duplicate": {"why": "같은 과제를 두 번 수행하면 비용만 듭니다. 다른 일로 바꾸면 수행할 수 있습니다.",
                  "fix": None},
    "no_verifiable_success_criteria": {"why": "도착했을 때 보일 화면을 떠올릴 수 있어야 판정자가 성공 기준을 만듭니다.",
                                       "fix": ("이 학교에 대해 알아본다", "입학 전형 일정 화면을 연다")},
}


def reason_help(codes: list) -> list:
    """이유 코드 → [{code, title, why, fix:(전,후)|None, human}]. 설명이 없는 코드는 제목만(지어내지 않는다)."""
    out = []
    for c in codes:
        h = REASON_HELP.get(c) or {}
        out.append({"code": c, "title": VALIDATION_TEXT.get(c, c), "why": h.get("why"), "fix": h.get("fix"),
                    "human": bool(h.get("human"))})
    return out


RUN_TONE = {"reached": "ok", "no_navigation": "ok", "not_reached": "no", "blocked": "warn",
            "undetermined": "muted", "missing": "muted"}
TASK_TONE = {"pending": "idle", "queued": "idle", "running": "active", "done": "done", "error": "error",
             "rejected": "muted", "off": "muted", "skipped_budget": "warn", "interrupted": "warn"}
KIND_TONE = {"reached": "ok", "not_reached": "no", "blocked": "warn", "no_navigation": "muted",
             "undetermined": "muted", "missing": "muted"}

_STEP_PNG = re.compile(r"^step_(\d{3})\.png$")


EFFECT_HOP = {"no_observable_change": "변화 없음", "popup_blocked": "새 창으로 열림", "blocked_by_policy": "안전 정책이 막음",
              "error": "클릭 실패"}


def _hop(action: str | None, label: str, effect: str | None) -> str | None:
    """역에서 다음 역으로 간 구간의 이름. 클릭이 아닌 단계(완료·실패 판단)는 종점이라 구간이 없다."""
    if action != "click":
        return None if action in ("finish_success", "finish_failure") else label
    extra = EFFECT_HOP.get(effect or "")
    return f"{label}, {extra}" if extra else label


def route_stops(journey: list, arrival: dict | None = None) -> list:
    """노선도의 역 목록. journey: result_view.build_journey의 단계(제목·행동·효과).
    마지막 단계가 완료·실패 판단이 아니라 클릭이면(최대 단계·반복·시간 초과 등으로 끝난 실행), 판정자가 본
    도착 화면을 종점 역으로 덧붙인다 — 종점 모양이 클릭한 역에 붙던 문제(R1 재검증).
    완료 보류(근거가 부족해 다시 확인한 내부 단계, D-104)는 이동이 아니라 역으로 그리지 않는다(D-107)."""
    journey = [s for s in journey if s.get("action") != "finish_held"]
    stops = [{"title": result_view.element_name(result_view._clean_title(s.get("title")), "제목 없는 화면"),
              "hop": _hop(s.get("action"), s.get("label") or "", s.get("effect")),
              "effect": s.get("effect") if s.get("action") == "click" else None} for s in journey]
    last = journey[-1] if journey else {}
    # 마지막 단계의 클릭이 실제로 실행된 경우에만(반복 감지·결정 실패로 클릭하지 않았으면 같은 역이 겹친다)
    if arrival is not None and last.get("action") == "click" and last.get("effect"):
        stops.append({"title": result_view.element_name(arrival.get("title"), "도착 화면"), "hop": None, "effect": None})
    return stops


def with_route(view: dict) -> dict:
    """과제 결과 화면 값에 노선도를 붙인다(리포트와 같은 모양, D-023)."""
    v = view["verdict"]
    if not v["navigation_required"]:
        kind = "no_navigation"
    else:
        kind = {"SUCCESS": "reached", "FAILURE": "not_reached", "BLOCKED": "blocked"}.get(v["code"], "undetermined")
    return {**view, "route": route_stops(view["journey"], view.get("arrival")), "route_kind": kind}


def trail_stops(trail: list) -> list:
    """수행 중 노선: 작업 스레드가 단계마다 쌓은 기록(완료 보류 단계는 빼고)."""
    trail = [s for s in trail or [] if s.get("action") != "finish_held"]
    return [{"title": result_view.element_name(result_view._clean_title(s.get("title")), "제목 없는 화면"),
             "hop": _hop(s.get("action"), s.get("label") or "", s.get("effect")),
             "effect": s.get("effect") if s.get("action") == "click" else None} for s in trail]


def _since(iso: str | None) -> str:
    """수행 중 화면의 '마지막 기록 n초 전'(U7). 1분 안쪽은 초까지 보인다."""
    if not iso:
        return ""
    try:
        sec = max(0, int((datetime.now(timezone.utc) - datetime.fromisoformat(iso)).total_seconds()))
    except ValueError:
        return ""
    return f"{sec}초 전" if sec < 60 else relative_time(iso)


def relative_time(iso: str | None, now: datetime | None = None) -> str:
    if not iso:
        return ""
    try:
        t = datetime.fromisoformat(iso)
    except ValueError:
        return ""
    now = now or datetime.now(timezone.utc)
    sec = int((now - t).total_seconds())
    if sec < 60:
        return "방금"
    if sec < 3600:
        return f"{sec // 60}분 전"
    if sec < 86400:
        return f"{sec // 3600}시간 전"
    if sec < 86400 * 7:
        return f"{sec // 86400}일 전"
    return t.astimezone().strftime("%Y-%m-%d")


def duration_text(start: str | None, end: str | None) -> str:
    if not start or not end:
        return ""
    try:
        sec = int((datetime.fromisoformat(end) - datetime.fromisoformat(start)).total_seconds())
    except ValueError:
        return ""
    return f"{sec // 60}분 {sec % 60}초" if sec >= 60 else f"{sec}초"


def seconds_text(sec: int) -> str:
    if not sec:
        return ""
    return f"{sec // 60}분 {sec % 60}초" if sec >= 60 else f"{sec}초"


def latest_step_png(project_root: Path, path_run_id: str | None) -> str | None:
    """실행 중 과제의 가장 최근 단계 화면 파일 이름(실제로 저장된 파일만)."""
    if not path_run_id:
        return None
    from . import cloud_store

    cloud_store.ensure_run(project_root, path_run_id)
    d = Path(project_root) / "data" / "path_runs" / path_run_id
    if not d.exists():
        return None
    names = sorted(p.name for p in d.iterdir() if _STEP_PNG.match(p.name))
    return names[-1] if names else None


def observation_screenshot_exists(project_root: Path, run_id: str | None) -> bool:
    from . import cloud_store

    cloud_store.ensure_observation(project_root, run_id)
    return bool(run_id) and (Path(project_root) / "data" / "runs" / run_id / "screenshot.png").exists()


def observation_boxes(project_root: Path, run_id: str | None) -> dict:
    """관찰 기록의 요소·본문 글 영역을 첫 화면 스크린샷 대비 %로(D-033 과제 근거 상자). 파일이 없거나 읽을 수 없으면 빈 dict.
    D-107: 본문 글(C-번호) 근거도 찾는다. 첫 화면 밖이면 위치(left 등)는 None이고 글자만 남긴다."""
    import json
    import struct
    if not run_id:
        return {}
    from . import cloud_store

    cloud_store.ensure_observation(project_root, run_id)
    d = Path(project_root) / "data" / "runs" / run_id
    try:
        with open(d / "screenshot.png", "rb") as f:
            head = f.read(24)
        w, h = struct.unpack(">II", head[16:24])
        ev = json.loads((d / "evidence.json").read_text(encoding="utf-8"))
    except (OSError, ValueError, struct.error):
        return {}
    out = {}
    for e in (ev.get("elements") or []) + (ev.get("content_blocks") or []):
        key = e.get("element_id") or e.get("content_id")
        text = " ".join(str(e.get("text") or e.get("aria_label") or e.get("name_hint") or "").split())[:40]
        if not key or not text:
            continue
        b = e.get("bounding_box") or {}
        if b and w and h and e.get("in_viewport"):
            out[key] = {"left": round(b["x"] / w * 100, 2), "top": round(b["y"] / h * 100, 2),
                        "width": round(b["width"] / w * 100, 2), "height": round(b["height"] / h * 100, 2), "text": text}
        else:
            out[key] = {"left": None, "top": None, "width": None, "height": None, "text": text}
    return out


def task_rows(project_root: Path, diag: dict, urls) -> list:
    rows = []
    boxes = observation_boxes(project_root, diag.get("observation_run_id")) if diag.get("status") == "ready" else {}
    for t in diag["tasks"]:
        v = t.get("validation") or {}
        reasons = [VALIDATION_TEXT.get(c, c) for c in (v.get("issues") or []) + (v.get("warnings") or [])]
        row = {
            "task": t,
            "status_text": diagnosis.TASK_STATUS_TEXT.get(t["status"], t["status"]),
            "tone": TASK_TONE.get(t["status"], "idle"),
            "reasons": reasons,
            "reason_help": reason_help((v.get("issues") or []) + (v.get("warnings") or [])),
            "editable": t["status"] != "rejected",
            # 검증에서 빠진 과제도 문장을 고치면 다시 검증한다(D-090, 과제 검토 단계에서만)
            "rewritable": t["status"] == "rejected" and t.get("source") != "user" and diag.get("status") == "ready",
            "human_ok": any((REASON_HELP.get(c) or {}).get("human") for c in v.get("issues") or []),
            "user_written": t.get("source") == "user",
            "phase_text": diagnosis.PHASE_TEXT.get(t.get("phase") or "", ""),
            "live": ({**t["live"], "title": result_view._clean_title(t["live"].get("title"))} if t.get("live") else None),
            "screenshot": None,
            "detail_url": None,
            "duration": duration_text(t.get("started_at"), t.get("finished_at")),
            # 과제 후보의 화면 근거(관찰 요소 영역). 근거 ID가 없거나 첫 화면 밖이면 비어 있다(지어내지 않는다)
            "evidence": [boxes[i] for i in (t.get("evidence_ids") or []) if i in boxes],
        }
        if t["status"] == "running":
            png = latest_step_png(project_root, t.get("path_run_id"))
            row["screenshot"] = urls["screenshot"](t["path_run_id"], png) if png else None
            row["route"] = trail_stops(t.get("trail"))
            row["route_kind"] = "live"
        if t["status"] == "done":
            # D-111: 진단이 도는 중에는 과제 결과 파일이 아직 이 서버에 없을 수 있다(클라우드 수행은 진단이 끝난 뒤 한꺼번에 올림).
            # 파일이 있을 때만 결과 링크를 걸고, 없으면 '진단이 끝나면 볼 수 있음'으로 안내한다
            ready = diag.get("status") not in diagnosis.ACTIVE or \
                (Path(project_root) / "data" / "path_runs" / (t.get("path_run_id") or "_") / "path_result.json").exists()
            row["detail_url"] = urls["task"](diag["diagnosis_id"], t["task_id"]) if ready else None
            row["result_pending"] = not ready
            out = diagnosis.task_outcome(project_root, t)
            if out["kind"] != "missing":
                row["route"] = route_stops(out["journey"], out.get("arrival"))
                row["route_kind"] = out["kind"]
                row["kind_text"] = diagnosis.KIND_TEXT[out["kind"]]
                row["tone"] = RUN_TONE.get(out["kind"], "done")  # 실패한 과제를 초록 '완료'로 보이지 않게
        rows.append(row)
    return rows


def build(project_root: Path, diag: dict, urls, queue_position: int = 0) -> dict:
    """진단 화면 전체 값. urls: {"screenshot": f(pid, file), "observation": f(run_id), "task": f(did, tid)}."""
    status = diag["status"]
    stage_list = STAGES[:1] if diag.get("task_set") else STAGES  # 과제 세트 재진단은 관찰만(F3)
    # 3단계 목록에 없는 준비 단계(실행 차례 대기·작업 환경 준비)는 아직 아무 단계도 시작 전이다(D-108: 전부 '완료'로 그리던 문제)
    stage_index = next((i for i, (k, _) in enumerate(stage_list) if k == diag.get("stage")),
                       -1 if status == "preparing" else len(stage_list))
    stages = [{"label": label, "state": "done" if i < stage_index else ("now" if i == stage_index and status == "preparing" else "todo")}
              for i, (_, label) in enumerate(stage_list)]
    rows = task_rows(project_root, diag, urls)
    to_run = [r for r in rows if r["task"]["status"] != "off" and (r["task"]["status"] != "rejected" or r["task"].get("enabled"))]
    finished = [r for r in to_run if r["task"]["status"] in ("done", "error", "skipped_budget", "interrupted", "rejected")]
    view = {
        "d": diag,
        "status_text": STATUS_TEXT.get(status, status),
        "tone": STATUS_TONE.get(status, "idle"),
        "active": status in diagnosis.ACTIVE,
        "stages": stages,
        "stage_text": diagnosis.STAGE_TEXT.get(diag.get("stage") or "", ""),
        "queue_position": queue_position,
        "last_update_text": _since(diag.get("updated_at")) if status in ("queued", "running") else "",
        "last_update_iso": diag.get("updated_at") if status in ("queued", "running") else None,
        # 수행 시간은 서버 기록이 바뀔 때만 다시 그려지므로, 수행 중에는 브라우저가 1초마다 올린다(D-108)
        "duration_seconds": diagnosis._active_seconds(diag) if status == "running" and diag.get("run_started_at") else None,
        "queue_text": ({"waiting": "실행 차례를 기다리는 중입니다.", "assigned": "작업 환경을 준비하는 중입니다(보통 1분 이내)."}
                       .get((diag.get("job") or {}).get("state"), "곧 수행을 시작합니다.") if status == "queued" else ""),
        "rows": rows,
        "progress": {"done": len(finished), "total": len(to_run)},
        "observation_url": urls["observation"](diag["observation_run_id"])
        if observation_screenshot_exists(project_root, diag.get("observation_run_id")) else None,
        "created": relative_time(diag.get("created_at")),
        "duration": seconds_text(diagnosis._active_seconds(diag)) if (diag.get("active_seconds") or diag.get("run_started_at"))
        else duration_text(diag.get("started_at"), diag.get("finished_at")),
        "max_tasks": diagnosis.MAX_TASKS,
        "report": None,
        "flow_step": {"preparing": 1, "failed": 1, "ready": 2, "queued": 3, "running": 3, "interrupted": 3}.get(status, 4),
        "interrupt_text": diagnosis.INTERRUPT_TEXT.get(diag.get("interrupt_reason") or "restart"),
        "announce": STATUS_TEXT.get(status, status) + (", " + diagnosis.STAGE_TEXT.get(diag.get("stage") or "", "")
                                                        if status == "preparing" and diag.get("stage") else ""),
    }
    if status in ("completed", "interrupted"):
        report = diagnosis.build_report(project_root, diag)
        for r in report["rows"]:
            out = r.get("outcome")
            r["route"] = route_stops(out["journey"], out.get("arrival")) if out and out["kind"] != "missing" else None
            r["tone"] = KIND_TONE.get(out["kind"], "muted") if out else TASK_TONE.get(r["task"]["status"], "idle")
            r["detail_url"] = urls["task"](diag["diagnosis_id"], r["task"]["task_id"]) if out and out["kind"] != "missing" else None
            r["review_text"] = (out or {}).get("review", {}).get("text", "") if out and out.get("review") else ""
        for f in report["top_issues"] + report.get("run_notes", []):
            f["url"] = urls["task"](diag["diagnosis_id"], f["task_id"]) + (f"#finding-{f['no']}" if f.get("no") else "#findings")
        view["report"] = report
    return view


# 첫 화면 노선 재생(MOTION_SITE_PROMPT §5.4 B). 실제 기록이 없을 때만 쓰는 설명 그림 — 화면에 "설명 그림"이라고 밝힌다.
HERO_ILLUSTRATION = [{"title": "첫 화면", "hop": "‘메뉴’ 클릭", "effect": "navigation"},
                     {"title": "메뉴 페이지", "hop": "‘목표 링크’ 클릭", "effect": "navigation"},
                     {"title": "목표 화면", "hop": None, "effect": None}]
HERO_KINDS = ("reached", "not_reached", "blocked")


def hero_replay(project_root: Path, diags: list, urls, scan: int = 5) -> dict:
    """가장 최근에 끝난 진단의 실제 과제 기록 하나를 고른다. 도착한 과제를 먼저 고르고, MOCK 기록은 쓰지 않는다.
    없으면 설명 그림(real=False). diags는 최근 순(DiagnosisStore.list)."""
    scanned = 0
    for d in diags:
        if d["status"] not in ("completed", "interrupted"):
            continue
        scanned += 1
        if scanned > scan:
            break
        fallback = None
        for t in d["tasks"]:
            if t["status"] != "done":
                continue
            run = result_view.load_run(Path(project_root), t.get("path_run_id") or "")
            if not run or result_view.is_mock(run["path_result"]):
                continue
            out = diagnosis.task_outcome(project_root, t)
            stops = route_stops(out.get("journey") or [], out.get("arrival"))
            if out["kind"] not in HERO_KINDS or len(stops) < 2:
                continue
            hero = {"real": True, "stops": stops, "kind": out["kind"], "kind_text": diagnosis.KIND_TEXT[out["kind"]],
                    "site": d["site"], "goal": t["goal"], "clicks": out["behavior"]["clicks"],
                    "url": urls["task"](d["diagnosis_id"], t["task_id"])}
            if out["kind"] == "reached":
                return hero
            fallback = fallback or hero
        if fallback:
            return fallback
    return {"real": False, "stops": HERO_ILLUSTRATION, "kind": "reached"}


def home_cards(project_root: Path, diags: list, urls) -> list:
    cards = []
    for d in diags:
        tasks_to_run = [t for t in d["tasks"] if t["status"] != "off" and (t["status"] != "rejected" or t.get("enabled"))]
        done = sum(1 for t in tasks_to_run if t["status"] in ("done", "error", "skipped_budget", "interrupted", "rejected"))
        summary = diagnosis.home_summary(project_root, d)
        cards.append({
            "d": d,
            "url": urls["diagnosis"](d["diagnosis_id"]),
            "thumb": urls["observation"](d["observation_run_id"])
            if observation_screenshot_exists(project_root, d.get("observation_run_id")) else None,
            "status_text": STATUS_TEXT.get(d["status"], d["status"]),
            "tone": STATUS_TONE.get(d["status"], "idle"),
            "progress": f"{done}/{len(tasks_to_run)}" if d["status"] in ("queued", "running") else None,
            "created": relative_time(d.get("created_at")),
            "headline": summary["headline"],
            "top_issue": summary["top_issue"],
            "error": d.get("error") if d["status"] == "failed" else None,
        })
    return cards
