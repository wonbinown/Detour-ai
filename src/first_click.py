"""첫 클릭 테스트(FC-01, D-059): 저장된 첫 화면에서 '어디를 먼저 누를지'만 본다. AI가 과제를 끝까지 성공하지 못해도 만들 수 있다.

- 화면: 진단의 첫 화면 관찰 기록(data/runs/<run>/screenshot.png, evidence.json). 새 Sandbox·AI 호출 없음.
- 미션: 그 진단에서 검증을 거친 과제 문장. 정답: 진단 소유자가 관찰된 요소 중에서 고른 것(1~3개). AI가 정답을 지어내지 않는다.
  AI가 그 과제를 실제로 수행했다면 첫 클릭은 '추천'으로만 미리 고르고, 결과 화면에 'AI 1회 실행 기록'으로 따로 보여 준다.
- 저장: 기존 챌린지 테이블(challenges.mode='first_click')과 참여 기록·동의·하루 시도 제한·30일 삭제를 그대로 쓴다.
  정답 위치는 서버에만 있고 플레이 중 브라우저로 보내지 않는다.
"""
from __future__ import annotations

import json
from pathlib import Path
from urllib.parse import urlparse

from . import challenge, community_hub, quick_ux, result_view

MODE = "first_click"
MAX_TARGETS = 3
HIT_TOLERANCE = 4  # px(원본 화면 기준): 테두리 바로 밖을 누른 것도 정답으로
RESULT_TEXT = {"hit": "정답 위치를 먼저 누름", "miss": "다른 곳을 먼저 누름", "timed_out": "시간 초과", "gave_up": "포기"}


def _elements(evidence: dict) -> list:
    return challenge._page_elements([e for e in evidence.get("elements") or [] if e.get("is_interactive", True)])


def _ai_first(root: Path, task: dict) -> dict | None:
    """AI가 이 과제를 실제로 수행한 기록의 첫 클릭(1회 실행). 없으면 None — 지어내지 않는다."""
    pid = task.get("path_run_id")
    if not pid:
        return None
    try:
        run = result_view.load_run(root, pid)
    except Exception:  # noqa: BLE001
        return None
    pr = (run or {}).get("path_result") or {}
    st = next((s for s in pr.get("steps") or [] if s.get("action") == "click"), None)
    if not st:
        return None
    els = challenge._step_elements(root, pid, int(st["step_no"])) or []
    el = next((e for e in els if e.get("element_id") == st.get("element_id")), None)
    box = (el or {}).get("bounding_box") or {}
    if not box.get("width"):
        return None
    j = ((run.get("judgement") or {}).get("judgement") or {})
    return {"text": (el.get("text") or el.get("aria_label") or "")[:40], "box": [box["x"], box["y"], box["width"], box["height"]],
            "step_no": int(st["step_no"]), "verdict": j.get("verdict"), "path_run_id": pid,
            "first_decision_ms": challenge._agent_metrics(pr).get("agent_first_decision_time")}


def _center_in(box: list, x: float, y: float, pad: float = 0) -> bool:
    return box[0] - pad <= x <= box[0] + box[2] + pad and box[1] - pad <= y <= box[1] + box[3] + pad


def setup(root: Path, diag: dict) -> dict:
    """만들기 화면: 과제마다 만들 수 있는지(이유), 고를 수 있는 요소, AI 첫 클릭 추천."""
    ev = quick_ux.load_evidence(root, diag.get("observation_run_id"))
    shot_ok = bool(ev) and (root / "data" / "runs" / diag["observation_run_id"] / "screenshot.png").exists()
    els = _elements(ev) if ev else []
    public = community_hub.is_public(root, diag["diagnosis_id"])
    rows = []
    for t in diag.get("tasks") or []:
        if t.get("status") == "rejected" or not t.get("goal"):
            continue
        ai = _ai_first(root, t)
        suggest = [e["id"] for e in els if ai and _center_in(e["box"], ai["box"][0] + ai["box"][2] / 2, ai["box"][1] + ai["box"][3] / 2)][:1]
        reason = None if public and shot_ok and els else ("private" if not public else "no_evidence")
        rows.append({"task": t, "ok": reason is None, "reason": reason, "suggest": suggest, "ai": ai})
    return {"elements": els, "rows": rows, "public": public, "shot_ok": shot_ok}


REASON_TEXT = {"private": "진단을 커뮤니티에 공개해야 다른 사람이 첫 화면을 볼 수 있습니다.",
               "no_evidence": "첫 화면 관찰 기록(화면·요소 위치)이 없어 만들 수 없습니다."}


def create(root: Path, diag: dict, task_id: str, target_ids: list, creator: str) -> str:
    s = setup(root, diag)
    row = next((r for r in s["rows"] if r["task"]["task_id"] == task_id), None)
    if not row:
        raise challenge.ChallengeError("과제를 찾지 못했습니다.", 404)
    if not row["ok"]:
        raise challenge.ChallengeError(REASON_TEXT[row["reason"]])
    by_id = {e["id"]: e for e in s["elements"]}
    targets = [by_id[i] for i in dict.fromkeys(target_ids) if i in by_id][:MAX_TARGETS]
    if not targets:
        raise challenge.ChallengeError("정답이 될 요소를 첫 화면에서 1~3개 골라 주세요.")
    with challenge._db(root) as conn:
        dup = conn.execute("SELECT id FROM challenges WHERE diagnosis_id = ? AND task_id = ? AND status = 'open' AND mode = ?",
                           (diag["diagnosis_id"], task_id, MODE)).fetchone()
        if dup:
            return dup["id"]
    ev = quick_ux.load_evidence(root, diag["observation_run_id"]) or {}
    page = ev.get("page") or {}
    site_key = community_hub.site_key(urlparse(page.get("url") or diag.get("url") or "").netloc)
    snapshot = {"mode": MODE, "goal": row["task"]["goal"], "site_key": site_key, "start_url": challenge.clean_url(page.get("url")),
                "obs_run_id": diag["observation_run_id"], "viewport": page.get("viewport") or {"width": 1280, "height": 800},
                "captured_at": page.get("captured_at"), "targets": targets, "elements": s["elements"], "ai_first": row["ai"],
                "answer_basis": "owner_selected"}
    cid, now = challenge._id("fc_"), challenge._iso(challenge._now())
    with challenge._db(root) as conn:
        conn.execute("INSERT INTO challenges VALUES (?, ?, 'user', ?, ?, ?, ?, ?, 'open', ?, ?, NULL, NULL)",
                     (cid, MODE, diag["diagnosis_id"], task_id, diag["observation_run_id"], site_key, row["task"]["goal"], creator, now))
        conn.execute("INSERT INTO mission_snapshots VALUES (?, ?, ?, ?)", (cid, 1, json.dumps(snapshot, ensure_ascii=False), now))
        conn.commit()
    return cid


def start(root: Path, ch: dict, participant: str, persona: str, consent: bool, client: dict) -> str:
    aid = challenge.start_attempt(root, ch, participant, persona, consent, client)
    with challenge._db(root) as conn:
        conn.execute("UPDATE challenge_attempts SET outcome_basis = 'owner_target' WHERE id = ?", (aid,))
        conn.commit()
    return aid


def record_click(root: Path, ch: dict, a: dict, x, y, t_ms, give_up: bool = False) -> dict:
    """한 번만 받는다. 서버 시간과 맞지 않는 시간은 '검증 실패'로 남긴다(정답 여부는 그대로)."""
    if a["status"] != "active":
        raise challenge.ChallengeError("이미 끝난 시도입니다.", 409)
    snap = ch["snapshot"]
    vp = snap["viewport"]
    now, result = challenge._now(), None
    elapsed = (now - challenge._parse(a["started_at"])).total_seconds() * 1000
    if elapsed > (challenge.PLAY_SECONDS + challenge.DEADLINE_GRACE_S) * 1000:
        give_up, result = True, "timed_out"
    try:
        t = max(0, int(t_ms))
    except (TypeError, ValueError):
        t = None
    hit, el, rel, xi, yi = False, None, None, None, None
    if not give_up:
        try:
            xi, yi = float(x), float(y)
        except (TypeError, ValueError):
            raise challenge.ChallengeError("누른 위치를 읽지 못했습니다.") from None
        if not (0 <= xi <= vp["width"] and 0 <= yi <= vp["height"]):
            raise challenge.ChallengeError("화면 밖을 눌렀습니다.")
        hit = any(_center_in(tg["box"], xi, yi, HIT_TOLERANCE) for tg in snap["targets"])
        inside = [e for e in snap["elements"] if _center_in(e["box"], xi, yi)]
        el = min(inside, key=lambda e: e["box"][2] * e["box"][3]) if inside else None
        rel = "target" if hit else ("other_element" if el else "non_interactive")
        result = "hit" if hit else "miss"
    elif result != "timed_out":
        result = "gave_up"
    time_ok = t is not None and t <= challenge.PLAY_SECONDS * 1000 + 1000 and t <= elapsed + challenge.TIME_TOLERANCE_MS
    metrics = {"first_click_ms": t if (time_ok and not give_up) else None, "hit": hit, "relation": rel,
               "element_text": (el or {}).get("text"), "time_check": "ok" if time_ok else "failed"}
    iso = challenge._iso(now)
    with challenge._db(root) as conn:
        cur = conn.execute("UPDATE challenge_attempts SET status = 'finished', result = ?, ended_at = ?, last_seq = 1, events_count = ?, "
                           "time_check = ? WHERE id = ? AND status = 'active'", (result, iso, 0 if give_up else 1, metrics["time_check"], a["id"]))
        if not cur.rowcount:
            conn.commit()
            raise challenge.ChallengeError("이미 끝난 시도입니다.", 409)
        if not give_up:
            conn.execute("INSERT INTO challenge_events VALUES (?, 1, 'fc', ?, ?, 'p0', ?, ?, ?, ?, ?, ?, 'click')",
                         (a["id"], t or 0, iso, round(xi), round(yi), (el or {}).get("id"), (el or {}).get("role"), (el or {}).get("href"), rel))
        conn.execute("INSERT INTO challenge_metrics VALUES (?, 'human', ?)", (a["id"], json.dumps(metrics, ensure_ascii=False)))
        conn.commit()
    return {"result": result, **metrics}


def my_result(root: Path, a: dict) -> dict:
    with challenge._db(root) as conn:
        m = conn.execute("SELECT data FROM challenge_metrics WHERE attempt_id = ?", (a["id"],)).fetchone()
        e = conn.execute("SELECT x, y FROM challenge_events WHERE attempt_id = ? AND seq = 1", (a["id"],)).fetchone()
    return {"metrics": json.loads(m["data"]) if m else {}, "click": [e["x"], e["y"]] if e and e["x"] is not None else None}


MIN_PEOPLE = 5  # 서로 다른 참여자가 이보다 적으면 집계를 공개하지 않는다(재식별 방지)


def stats(root: Path, ch: dict) -> dict:
    """익명 통계: 결과 공유에 동의한 참여자의 끝난 첫 시도만. 사람마다 첫 시도 하나만 센다."""
    with challenge._db(root) as conn:
        rows = conn.execute("SELECT a.id, a.participant, a.client, a.started_at, m.data FROM challenge_attempts a "
                            "LEFT JOIN challenge_metrics m ON m.attempt_id = a.id WHERE a.challenge_id = ? AND a.actor_kind = 'human' "
                            "AND a.status = 'finished' ORDER BY a.started_at", (ch["id"],)).fetchall()
        firsts = {}
        for r in rows:
            try:
                ok = json.loads(r["client"] or "{}").get("share_stats") is True
            except ValueError:
                ok = False
            if ok and r["participant"] not in firsts:
                firsts[r["participant"]] = r
        pts = {r["id"]: conn.execute("SELECT x, y FROM challenge_events WHERE attempt_id = ? AND seq = 1", (r["id"],)).fetchone()
               for r in firsts.values()}
    people = len(firsts)
    if people < MIN_PEOPLE:
        return {"people": people, "enough": False, "min": MIN_PEOPLE}
    ms = [json.loads(r["data"] or "{}") for r in firsts.values()]
    times = sorted(m["first_click_ms"] for m in ms if m.get("first_click_ms") is not None)
    return {"people": people, "enough": True, "min": MIN_PEOPLE, "hit_rate": round(sum(1 for m in ms if m.get("hit")) / people * 100),
            "median_first_click_ms": times[len(times) // 2] if times else None, "timed": len(times),
            "points": [[p["x"], p["y"]] for p in pts.values() if p and p["x"] is not None]}
