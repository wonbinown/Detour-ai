"""사람 vs AI 60초 챌린지(CHALLENGE-01, D-055). 설계: docs/product/specs/CHALLENGE-01-human-vs-ai.md

- 진단 엔진은 고치지 않는다. 이미 저장된 실행 기록(path_result, steps/step_NNN.json, 판정)을 **읽기만** 해서
  챌린지를 만들 때 스냅숏으로 고정한다. 그 뒤로 AI 실행이 실패해도 챌린지는 따로 돌아간다.
- 사람은 저장된 화면(캡처) 위에서 걷는다. 성공은 '저장된 AI 목적지 화면 도달'(outcome_basis=capture_destination)이며
  실제 사이트에서의 과제 성공과 다르다. AI는 기존 판정자 결과(outcome_judge)다.
- 지표는 사람·AI를 따로 저장하고 한 점수로 합치지 않는다. 지표는 이벤트에서 다시 계산할 수 있다.
- 저장: 계정·커뮤니티와 같은 곳(Neon, 로컬은 SQLite). 플레이 기록은 Blob에 쓰지 않는다. 화면 이미지는 원본 실행 파일을 참조한다.
- 플레이 기록은 끝난 뒤 30일이 지나면 지운다. URL은 쿼리를 빼고 저장한다. 키보드·입력값·IP는 받지 않는다.
"""

from __future__ import annotations

import contextlib
import json
import re
import secrets
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlparse

from . import community_hub, platform_db, result_view

PLAY_SECONDS = 60             # 예전 챌린지·짧은 길(L1) 제한 시간. 챌린지별 값은 time_limit()(CHALLENGE-02 §3)
DEADLINE_GRACE_S = 20          # 화면 이미지를 미리 받는 시간(시작 시각은 서버가 시도를 만든 때)
TIME_TOLERANCE_MS = 2000       # 클라이언트 시간이 서버 경과 시간보다 이만큼 넘게 앞서면 시간 검증 실패
OVERTIME_S = 180               # 연장전(D-088): 제한 시간이 끝난 뒤 '계속 찾아보기'를 고르면 이만큼 더 받는다. 공식 결과는 시간 초과
MIN_HUMAN_MS = 150             # 화면을 본 뒤 이보다 빠른 첫 클릭은 사람의 반응으로 보기 어렵다 → 시간 검증 실패(리뷰 L-2)
MAX_EVENTS = 200               # 시도 하나
MAX_BATCH = 50                 # 전송 한 번
MAX_POSTS_PER_SECOND = 5
MAX_DAILY_ATTEMPTS = 5         # 참여자·챌린지·하루
RETENTION_DAYS = 30            # 끝난 시도(사람) 보존
SNAPSHOT_VERSION = 1
EFFECTIVE = ("navigation", "dom_changed")   # 화면을 바꾼 클릭만 사람이 걸어갈 경로가 된다
BOX_TOLERANCE = 4
VIEW_W, VIEW_H = 1280, 800
# 난이도(CHALLENGE-02 §3): 사람이 화면을 넘겨야 하는 횟수(저장 화면 수 − 1)로만 정한다. (번호, 열쇠, 이름, 제한 시간 초)
LEVELS = {1: ("short", "짧은 길", 60), 2: ("multi", "여러 단계", 90), 3: ("long", "긴 탐색", 120)}
LEVEL_KEYS = {v[0]: k for k, v in LEVELS.items()}
TITLE_MAX, BLURB_MAX = 30, 80

SCHEMA = """
    CREATE TABLE IF NOT EXISTS challenges (
        id TEXT PRIMARY KEY, mode TEXT NOT NULL, origin_kind TEXT NOT NULL, diagnosis_id TEXT NOT NULL, task_id TEXT NOT NULL,
        source_path_run_id TEXT NOT NULL, site_key TEXT NOT NULL, goal TEXT NOT NULL, status TEXT NOT NULL,
        created_by TEXT NOT NULL, created_at TEXT NOT NULL, closed_at TEXT, close_reason TEXT);
    CREATE INDEX IF NOT EXISTS challenges_source ON challenges(diagnosis_id, task_id);
    CREATE TABLE IF NOT EXISTS mission_snapshots (
        challenge_id TEXT PRIMARY KEY, snapshot_version INTEGER NOT NULL, data TEXT NOT NULL, created_at TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS challenge_attempts (
        id TEXT PRIMARY KEY, challenge_id TEXT NOT NULL, actor_kind TEXT NOT NULL, origin TEXT NOT NULL, participant TEXT,
        persona TEXT, consent_at TEXT, started_at TEXT NOT NULL, deadline_at TEXT, ended_at TEXT, status TEXT NOT NULL,
        result TEXT, outcome_basis TEXT NOT NULL, client TEXT, capture_mode TEXT NOT NULL, current_page INTEGER NOT NULL DEFAULT 0,
        last_seq INTEGER NOT NULL DEFAULT 0, events_count INTEGER NOT NULL DEFAULT 0, window_start TEXT, window_posts INTEGER NOT NULL DEFAULT 0,
        time_check TEXT, void_reason TEXT, engine TEXT);
    CREATE INDEX IF NOT EXISTS challenge_attempts_who ON challenge_attempts(participant, challenge_id, started_at);
    CREATE TABLE IF NOT EXISTS challenge_metrics (
        attempt_id TEXT PRIMARY KEY, actor_kind TEXT NOT NULL, data TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS challenge_events (
        attempt_id TEXT NOT NULL, seq INTEGER NOT NULL, client_event_id TEXT NOT NULL, t_ms INTEGER NOT NULL, received_at TEXT NOT NULL,
        page_ref TEXT NOT NULL, x INTEGER, y INTEGER, element_ref TEXT, element_role TEXT, element_href TEXT,
        path_relation TEXT, kind TEXT NOT NULL, PRIMARY KEY (attempt_id, seq), UNIQUE (attempt_id, client_event_id));
    CREATE TABLE IF NOT EXISTS challenge_reports (
        challenge_id TEXT NOT NULL, reporter TEXT NOT NULL, reason TEXT NOT NULL, created_at TEXT NOT NULL, PRIMARY KEY (challenge_id, reporter))
"""
_ready: set = set()
_purged_at: dict = {}

PERSONAS = {"first_time": "이 사이트에 처음 와 봄", "familiar": "이 분야를 어느 정도 앎", "it_savvy": "IT·웹에 익숙함"}
RESULT_TEXT = {"reached": "저장된 목적지 화면에 도달함", "reached_overtime": "연장전에 도착", "timed_out": "시간 초과", "gave_up": "포기", "error": "오류",
               "hit": "첫 클릭: 정답 위치", "miss": "첫 클릭: 다른 곳"}  # 첫 클릭 테스트(D-059)도 같은 기록 목록에 보인다
# 챌린지를 만들 수 없는 이유(설계 §3-1)
REASONS = {
    "run_failed": ("AI 실행 오류", "AI 실행이 도중에 오류로 멈춰 AI 결과를 판정할 수 없습니다. 사이트 문제로 단정하지 않습니다. "
                   "사람 테스트(첫 클릭)는 따로 만들 수 있습니다."),
    "blocked": ("사이트 접속 차단", "사이트가 자동 접속을 막았거나 화면이 열리지 않아 AI가 화면을 저장하지 못했습니다(사람 방문자와 다를 수 있음). "
                "사람 테스트(첫 클릭)는 따로 만들 수 있습니다."),
    "ai_failed": ("AI가 목적지에 도달하지 못함", "사람 vs AI 챌린지는 AI가 실제로 지나간 화면을 사람이 따라가는 방식이라, 확인된 목적지 화면이 없으면 "
                  "만들 수 없습니다. 사람 테스트(첫 클릭)는 AI 결과와 상관없이 만들 수 있습니다."),
    "agent_unrunnable": ("AI가 수행할 수 없는 과제", "글자 입력이 필요하거나 대상이 정해지지 않아 AI 수행에서 뺀 과제입니다. "
                         "사람 테스트(첫 클릭)로는 만들 수 있습니다(대상이 모호하면 문장을 고쳐서)."),
    "no_evidence": ("화면 증거 부족", "목적지는 확인됐지만 걸어갈 화면이 다 저장되지 않았습니다."),
    "no_path": ("걸어갈 경로 없음", "AI가 화면을 바꾸는 클릭 없이 끝낸 과제라 사람이 걸어갈 경로가 없습니다."),
    "offscreen": ("AI가 누른 곳이 저장 화면 밖", "AI가 화면을 아래로 내려서 누른 단계가 있습니다. 저장 화면에는 첫 화면 크기만 담기고 챌린지에서는 "
                  "스크롤할 수 없어, 사람이 같은 길을 걸을 수 없습니다. 사람 테스트(첫 클릭)는 따로 만들 수 있습니다."),
    "private": ("원본 진단 비공개", "챌린지는 커뮤니티에 공개한 진단에서만 만들 수 있습니다. 공개 전에 개인정보 확인을 거칩니다."),
    "not_run": ("아직 수행하지 않음", "이 과제는 아직 수행되지 않았습니다."),
}


class ChallengeError(ValueError):
    """사용자에게 그대로 보여도 되는 오류. status는 HTTP 상태."""

    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.status = status


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _iso(dt: datetime) -> str:
    return dt.isoformat(timespec="milliseconds")


def _parse(s: str | None) -> datetime | None:
    return datetime.fromisoformat(s) if s else None


def _id(prefix: str) -> str:
    return f"{prefix}{secrets.token_hex(6)}"


@contextlib.contextmanager
def _db(root: Path):
    with contextlib.closing(platform_db.account_db(root)) as conn:
        key = platform_db.database_url() or str(platform_db.db_path(root))
        if key not in _ready:
            for statement in [s for s in SCHEMA.split(";") if s.strip()]:
                conn.execute(statement)
            conn.commit()
            _ready.add(key)
        yield conn


# ── 개인정보: URL 정리 ──
_LONG_ID = re.compile(r"(?<=/)(\d{6,}|[0-9a-f]{16,}|[^/@]+@[^/]+)(?=/|$)", re.I)


def clean_url(url: str | None) -> str:
    """scheme://host/path 만 남긴다(쿼리·프래그먼트 제거). 경로의 긴 숫자·해시·이메일 형태는 {id}로."""
    u = urlparse(url or "")
    if not u.scheme or not u.netloc:
        return ""
    return f"{u.scheme}://{u.netloc}{_LONG_ID.sub('{id}', u.path or '/')}"


# ── 챌린지를 만들 수 있는가(기존 기록만 읽는다) ──
def _effect(step: dict) -> str | None:
    return (step.get("outcome") or {}).get("action_effect")


def _step_elements(root: Path, run_id: str, step_no: int) -> list | None:
    from . import cloud_store

    cloud_store.ensure_run(root, run_id)  # neon 모드: 단계 기록은 필요할 때만 받는다(INFRA-01)
    f = root / "data" / "path_runs" / run_id / "steps" / f"step_{step_no:03d}.json"
    try:
        return json.loads(f.read_text(encoding="utf-8")).get("elements") or []
    except (OSError, ValueError):
        return None


def _shot(root: Path, run_id: str, path: str | None) -> str | None:
    """실행 폴더 안의 스크린샷 파일 이름(존재할 때만)."""
    name = Path(path or "").name
    if name:
        from . import cloud_store

        cloud_store.ensure_run(root, run_id)
    return name if name and (root / "data" / "path_runs" / run_id / name).exists() else None


def _page_elements(els: list) -> list:
    """화면에 보이는 누를 수 있는 요소만(위치·역할·주소·짧은 글자). 화면 밖 요소는 캡처 위에서 누를 수 없다."""
    out = []
    for e in els:
        box = e.get("bounding_box") or {}
        if not (e.get("visible") and e.get("in_viewport") and box.get("width", 0) > 0 and box.get("height", 0) > 0):
            continue
        out.append({"id": e.get("element_id"), "role": e.get("role") or e.get("tag"), "href": clean_url(e.get("href")),
                    "text": (e.get("text") or e.get("aria_label") or "")[:40],
                    "box": [round(box["x"], 1), round(box["y"], 1), round(box["width"], 1), round(box["height"], 1)]})
    return out


def build_path(root: Path, run: dict) -> list | None:
    """사람이 걸어갈 화면들: 화면을 바꾼 클릭 단계마다 그 직전 화면 + 마지막 목적지 화면. 증거가 빠지면 None."""
    pr = run["path_result"]
    run_id = pr.get("path_run_id") or ""
    steps = pr.get("steps") or []
    pages = []
    for st in steps:
        if st.get("action") == "click" and _effect(st) in EFFECTIVE:
            shot, els = _shot(root, run_id, st.get("screenshot_path")), _step_elements(root, run_id, int(st["step_no"]))
            if not shot or els is None:
                return None
            target = next((e for e in els if e.get("element_id") == st.get("element_id")), None)
            if not target or not (target.get("bounding_box") or {}).get("width"):
                return None
            box = target["bounding_box"]
            pages.append({"step_no": int(st["step_no"]), "shot": shot, "url": clean_url(st.get("url")),
                          "elements": _page_elements(els),
                          "go": {"id": target.get("element_id"), "href": clean_url(target.get("href")),
                                 "text": (target.get("text") or target.get("aria_label") or "")[:40],
                                 "box": [box["x"], box["y"], box["width"], box["height"]]}})
    finish = next((st for st in reversed(steps) if st.get("action") == "finish_success"), None)
    if not pages or not finish or int(finish["step_no"]) <= pages[-1]["step_no"]:
        return [] if not pages else None
    shot = _shot(root, run_id, finish.get("screenshot_path"))
    if not shot:
        return None
    pages.append({"step_no": int(finish["step_no"]), "shot": shot, "url": clean_url(finish.get("url")), "elements": [], "go": None})
    return pages


def offscreen_click(root: Path, run: dict) -> int | None:
    """AI가 저장 화면(뷰포트) 밖의 요소를 누른 단계 번호. 스크린샷은 뷰포트만 담고(full_page=False) 플레이 화면은 스크롤하지 않으므로
    그런 단계가 있으면 사람이 같은 경로를 걸을 수 없다(2026-11-17 스타벅스 데모 실행에서 확인: 3단계 대상이 y=1910)."""
    pr = run["path_result"]
    run_id = pr.get("path_run_id") or ""
    vp = (pr.get("conditions") or {}).get("viewport") or {}
    vw, vh = vp.get("width") or VIEW_W, vp.get("height") or VIEW_H
    for st in pr.get("steps") or []:
        if st.get("action") != "click" or _effect(st) not in EFFECTIVE:
            continue
        els = _step_elements(root, run_id, int(st["step_no"])) or []
        box = next(((e.get("bounding_box") or {}) for e in els if e.get("element_id") == st.get("element_id")), {})
        if not box.get("width"):
            continue  # 증거 부족은 build_path가 따로 판단한다
        cx, cy = box["x"] + box["width"] / 2, box["y"] + box.get("height", 0) / 2
        if not (0 <= cx <= vw and 0 <= cy <= vh):
            return int(st["step_no"])
    return None


def eligibility(root: Path, diag: dict, task: dict) -> dict:
    """{'ok': bool, 'reason': 코드|None, 'title', 'text', 'run'}. 판정을 다시 하지 않고 저장된 기록만 본다."""
    def no(code):
        title, text = REASONS[code]
        return {"ok": False, "reason": code, "title": title, "text": text, "run": None}

    if task.get("status") == "rejected":
        return no("agent_unrunnable")
    if task.get("status") == "error" or (diag.get("status") == "failed" and task.get("status") != "done"):
        return no("run_failed")
    if task.get("status") != "done" or not task.get("path_run_id"):
        return no("not_run")
    run = result_view.load_run(root, task["path_run_id"])
    if not run:
        return no("no_evidence")
    states = result_view.run_states(run)
    if states["exec_kind"] == "access_blocked":
        return no("blocked")
    if states["exec_kind"] in ("error", "unknown"):
        return no("run_failed")
    if states["verdict_kind"] != "reached":
        return no("ai_failed")
    if offscreen_click(root, run) is not None:
        return no("offscreen")
    pages = build_path(root, run)
    if pages is None:
        return no("no_evidence")
    if not pages:
        return no("no_path")
    if not community_hub.is_public(root, diag["diagnosis_id"]) or diag.get("visibility") != "community":
        return no("private")
    return {"ok": True, "reason": None, "title": "만들 수 있음", "text": "", "run": run, "pages": pages}


def _agent_metrics(pr: dict) -> dict:
    steps = pr.get("steps") or []
    timing = [(st.get("timing") or {}) for st in steps]
    first = timing[0] if timing else {}
    return {"agent_execution_time": round(sum(t.get("total_ms") or 0 for t in timing)),
            "agent_first_decision_time": round((first.get("observe_ms") or 0) + (first.get("llm_ms") or 0)) if first else None,
            "agent_action_count": sum(1 for st in steps if st.get("action")),
            "page_moves": sum(1 for st in steps if _effect(st) == "navigation")}


def create(root: Path, diag: dict, task: dict, creator: str, demo: bool = False, title: str = "", blurb: str = "") -> str:
    """검증된 과제만 챌린지로. 같은 과제의 열린 챌린지가 있으면 그것을 돌려준다(중복 생성 없음).
    title·blurb: 목록에 보일 짧은 제목·한 줄 설명(선택, CHALLENGE-02 §4). 과제 문장은 바꾸지 않는다."""
    ok = eligibility(root, diag, task)
    if not ok["ok"]:
        raise ChallengeError(ok["text"])
    with _db(root) as conn:
        row = conn.execute("SELECT id FROM challenges WHERE diagnosis_id = ? AND task_id = ? AND status = 'open' AND mode = 'agent_first'",
                           (diag["diagnosis_id"], task["task_id"])).fetchone()  # 같은 과제의 첫 클릭 테스트(D-059)와 구분
        if row:
            return row["id"]
    run, pages = ok["run"], ok["pages"]
    pr = run["path_result"]
    snapshot = snapshot_from_run(task["goal"], run, pages)
    title, blurb = " ".join((title or "").split())[:TITLE_MAX], " ".join((blurb or "").split())[:BLURB_MAX]
    if title:
        snapshot["title"] = title
    if blurb:
        snapshot["blurb"] = blurb
    cid, now = _id("ch_"), _iso(_now())
    with _db(root) as conn:
        conn.execute("INSERT INTO challenges VALUES (?, 'agent_first', ?, ?, ?, ?, ?, ?, 'open', ?, ?, NULL, NULL)",
                     (cid, "demo" if demo else "user", diag["diagnosis_id"], task["task_id"], pr["path_run_id"], snapshot["site_key"],
                      task["goal"], creator, now))
        conn.execute("INSERT INTO mission_snapshots VALUES (?, ?, ?, ?)", (cid, SNAPSHOT_VERSION, json.dumps(snapshot, ensure_ascii=False), now))
        aid = _id("at_")  # AI 시도: 기존 실행에서 가져온 1건(outcome_judge 기준)
        conn.execute("INSERT INTO challenge_attempts (id, challenge_id, actor_kind, origin, started_at, ended_at, status, result, outcome_basis, "
                     "capture_mode, engine) VALUES (?, ?, 'agent', 'imported_run', ?, ?, 'finished', 'reached', 'outcome_judge', 'capture', ?)",
                     (aid, cid, pr.get("started_at") or now, pr.get("finished_at") or now, json.dumps(agent_engine(pr, snapshot))))
        conn.execute("INSERT INTO challenge_metrics VALUES (?, 'agent', ?)", (aid, json.dumps(_agent_metrics(pr))))
        conn.commit()
    return cid


def agent_engine(pr: dict, snapshot: dict) -> dict:
    return {"model": pr.get("model"), "path_run_id": pr.get("path_run_id"), "judge_version": snapshot["judge_version"]}


def snapshot_from_run(goal: str, run: dict, pages: list) -> dict:
    """사람이 걸어갈 화면·AI 판정·실행 조건. 진단에서 챌린지를 만들 때와 운영팀 데모 시드(D-066)가 같은 함수를 쓴다."""
    pr, j = run["path_result"], ((run.get("judgement") or {}).get("judgement") or {})
    conditions = pr.get("conditions") or {}
    return {
        "goal": goal, "start_url": clean_url(pr.get("start_url")), "site_key": community_hub.site_key(urlparse(pr.get("start_url") or "").netloc),
        "success_criteria": [c.get("criterion") for c in j.get("criteria_results") or []],
        "judgement": {"verdict": j.get("verdict"), "criteria_results": j.get("criteria_results") or [], "notes": j.get("notes") or [],
                      "verification_level": j.get("verification_level")},
        "judge_version": (run.get("judgement") or {}).get("judge_version"), "scoring_version": (run.get("friction") or {}).get("scoring_version"),
        "screenshot_policy": pr.get("screenshot_policy"), "viewport": conditions.get("viewport") or {"width": VIEW_W, "height": VIEW_H},
        "model": pr.get("model"), "agent_started_at": pr.get("started_at"), "path_run_id": pr.get("path_run_id"),
        "arrival": {"shot": pages[-1]["shot"], "met": [c.get("criterion") for c in j.get("criteria_results") or [] if c.get("met") == "yes"],
                    "quotes": [c.get("evidence_quote") for c in j.get("criteria_results") or [] if c.get("evidence_quote")]},
        "pages": pages,
        "time_limit_s": LEVELS[1 if len(pages) - 1 <= 2 else (2 if len(pages) - 1 == 3 else 3)][2],
        "agent_path": [{"step_no": int(st["step_no"]), "action": st.get("action"), "text": (st.get("element_text") or "")[:40],
                        "url": clean_url(st.get("url")), "effect": _effect(st)} for st in pr.get("steps") or []],
    }


# ── 읽기 ──
def _challenge(row) -> dict:
    return dict(row) if row else None


def get(root: Path, cid: str) -> dict | None:
    ensure_demo_seeds(root)
    with _db(root) as conn:
        row = conn.execute("SELECT * FROM challenges WHERE id = ?", ((cid or "")[:40],)).fetchone()
        if not row:
            return None
        snap = conn.execute("SELECT data FROM mission_snapshots WHERE challenge_id = ?", (cid,)).fetchone()
        ai = conn.execute("SELECT a.*, m.data AS metrics FROM challenge_attempts a LEFT JOIN challenge_metrics m ON m.attempt_id = a.id "
                          "WHERE a.challenge_id = ? AND a.actor_kind = 'agent' ORDER BY a.started_at LIMIT 1", (cid,)).fetchone()
    ch = dict(row)
    ch["snapshot"] = json.loads(snap["data"]) if snap else None
    ch["agent"] = {**dict(ai), "metrics": json.loads(ai["metrics"] or "{}")} if ai else None
    return ch


def list_open(root: Path, limit: int = 30, offset: int = 0, q: str = "") -> list:
    """열린 챌린지(데모 먼저, 최신순). q는 과제 문장·사이트 검색(대소문자 무시)."""
    ensure_demo_seeds(root)
    where, args = "status = 'open'", []
    if q:
        where += " AND (LOWER(goal) LIKE ? OR LOWER(site_key) LIKE ?)"
        args += [f"%{q.lower()}%"] * 2
    with _db(root) as conn:
        rows = conn.execute(f"SELECT * FROM challenges WHERE {where} ORDER BY CASE WHEN origin_kind = 'demo' THEN 0 ELSE 1 END, "
                            "created_at DESC LIMIT ? OFFSET ?", (*args, limit, offset)).fetchall()
    return [dict(r) for r in rows]


def list_cards(root: Path, q: str = "", level: str = "", limit: int = 300) -> list:
    """목록 카드(CHALLENGE-02 §7): 열린 챌린지 + 스냅숏에서 계산한 난이도·화면 수·제한 시간·표시 제목.
    난이도는 스냅숏에서만 알 수 있어 여기서 거른다(열린 챌린지는 수백 개 이하라 한 번에 읽는다)."""
    ensure_demo_seeds(root)
    where, args = "c.status = 'open'", []
    if q:
        where += " AND (LOWER(c.goal) LIKE ? OR LOWER(c.site_key) LIKE ?)"
        args += [f"%{q.lower()}%"] * 2
    with _db(root) as conn:
        rows = conn.execute(f"SELECT c.*, s.data AS snap FROM challenges c LEFT JOIN mission_snapshots s ON s.challenge_id = c.id "
                            f"WHERE {where} ORDER BY CASE WHEN c.origin_kind = 'demo' THEN 0 ELSE 1 END, c.created_at DESC LIMIT ?",
                            (*args, limit)).fetchall()
    out = []
    for r in rows:
        ch = dict(r)
        try:
            ch["snapshot"] = json.loads(ch.pop("snap") or "{}")
        except ValueError:
            ch["snapshot"] = {}
        ch["level"] = level_info(ch["snapshot"])
        if level and ch["mode"] in ("agent_first", "human_first") and ch["level"]["key"] != level:
            continue
        ch["title"], ch["blurb"] = display_title(ch), display_blurb(ch)
        out.append(ch)
    return out


def for_diagnosis(root: Path, diagnosis_id: str, mode: str = "agent_first") -> dict:
    """과제 ID → 열린 챌린지 ID(같은 모드만: 60초 챌린지 agent_first, 첫 클릭 테스트 first_click)."""
    with _db(root) as conn:
        rows = conn.execute("SELECT id, task_id FROM challenges WHERE diagnosis_id = ? AND status = 'open' AND mode = ?",
                            (diagnosis_id, mode)).fetchall()
    return {r["task_id"]: r["id"] for r in rows}


# ── 운영팀 데모 시드(D-066) ──
# 운영팀이 정한 과제를 진단과 같은 코드·모델로 1회 실행하고, AI 판정이 '도달'이며 사람이 최종 화면과 성공 기준을 확인한 기록만 넣는다.
# 기록(스냅숏)과 화면 이미지는 코드와 함께 배포되므로 어느 인스턴스에서나 같다. 챌린지 행은 처음 읽을 때 DB에 한 번 넣는다.
# 바꾼 데모는 새 slug로 넣는다(같은 slug는 다시 쓰지 않는다). 폴더를 빼면 그 데모는 닫힌다. 만드는 도구: tools/build_demo_challenge.py
DEMO_DIR = Path(__file__).resolve().parent / "knowledge" / "demo_challenges"
SEED_CREATOR = "operator_seed"
_SLUG = re.compile(r"^[a-z0-9][a-z0-9-]{0,40}$")
_seeded: set = set()


def demo_seeds(path: Path | None = None) -> list:
    """폴더 안의 데모 기록. slug가 폴더 이름과 같고, 사람 확인이 있고, 모든 화면 이미지가 있는 것만."""
    out = []
    for f in sorted((path or DEMO_DIR).glob("*/demo.json")):
        try:
            d = json.loads(f.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        pages = ((d.get("snapshot") or {}).get("pages")) or []
        if (d.get("slug") == f.parent.name and _SLUG.match(d["slug"]) and (d.get("verified") or {}).get("by") and pages
                and all((f.parent / Path(p.get("shot") or "").name).is_file() for p in pages)):
            out.append(d)
    return out


def ensure_demo_seeds(root: Path, path: Path | None = None) -> None:
    path = path or DEMO_DIR
    key = (platform_db.database_url() or str(platform_db.db_path(root)), str(path))
    if key in _seeded:
        return
    seeds = demo_seeds(path)
    with _db(root) as conn:
        for d in seeds:
            cid, aid, snap, a = f"ch_demo_{d['slug']}", f"at_demo_{d['slug']}", d["snapshot"], d["agent"]
            conn.execute("INSERT INTO challenges VALUES (?, 'agent_first', 'demo', ?, ?, ?, ?, ?, 'open', ?, ?, NULL, NULL) ON CONFLICT(id) DO NOTHING",
                         (cid, d["diagnosis_id"], d["task_id"], d["path_run_id"], snap["site_key"], snap["goal"], SEED_CREATOR, d["created_at"]))
            conn.execute("INSERT INTO mission_snapshots VALUES (?, ?, ?, ?) ON CONFLICT(challenge_id) DO NOTHING",
                         (cid, SNAPSHOT_VERSION, json.dumps(snap, ensure_ascii=False), d["created_at"]))
            conn.execute("INSERT INTO challenge_attempts (id, challenge_id, actor_kind, origin, started_at, ended_at, status, result, outcome_basis, "
                         "capture_mode, engine) VALUES (?, ?, 'agent', 'imported_run', ?, ?, 'finished', 'reached', 'outcome_judge', 'capture', ?) "
                         "ON CONFLICT(id) DO NOTHING", (aid, cid, a["started_at"], a["finished_at"], json.dumps(a["engine"])))
            conn.execute("INSERT INTO challenge_metrics VALUES (?, 'agent', ?) ON CONFLICT(attempt_id) DO NOTHING", (aid, json.dumps(a["metrics"])))
        keep = {f"ch_demo_{d['slug']}" for d in seeds}
        for r in conn.execute("SELECT id FROM challenges WHERE created_by = ? AND status = 'open'", (SEED_CREATOR,)).fetchall():
            if r["id"] not in keep:  # 저장소에서 뺀 데모는 닫는다(사람 기록은 보존 기간 규칙대로 지운다)
                conn.execute("UPDATE challenges SET status = 'closed', closed_at = ?, close_reason = 'seed_removed' WHERE id = ?",
                             (_iso(_now()), r["id"]))
        conn.commit()
    _seeded.add(key)


def demo_meta(ch: dict) -> dict:
    """운영팀 데모의 짧은 표시 제목·한 줄 설명(시드 demo.json의 title·blurb). 과제 문장과 판정 데이터는 바꾸지 않는다."""
    d = seed_dir(ch)
    if not d:
        return {}
    try:
        meta = json.loads((d / "demo.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return {k: meta[k] for k in ("title", "blurb") if isinstance(meta.get(k), str) and meta[k].strip()}


def display_title(ch: dict) -> str:
    """목록·플레이 상단에 쓰는 짧은 제목. 운영팀 데모는 demo.json의 title, 직접 만든 챌린지는 만든 사람이 붙인 제목(스냅숏),
    없으면 과제 문장 그대로(자르지 않는다)."""
    return demo_meta(ch).get("title") or ((ch.get("snapshot") or {}).get("title") or "").strip() or ch.get("goal") or ""


def display_blurb(ch: dict) -> str | None:
    return demo_meta(ch).get("blurb") or ((ch.get("snapshot") or {}).get("blurb") or "").strip() or None


def moves(snapshot: dict | None) -> int:
    """사람이 목적지까지 화면을 넘겨야 하는 횟수(저장 화면 수 − 1)."""
    return max(0, len((snapshot or {}).get("pages") or []) - 1)


def level_no(snapshot: dict | None) -> int:
    m = moves(snapshot)
    return 1 if m <= 2 else (2 if m == 3 else 3)


def time_limit(snapshot: dict | None) -> int:
    """제한 시간(초). 만들 때 스냅숏에 고정한 값, 없으면(예전 챌린지) 난이도로 다시 계산한다(1~2번 넘김 → 60초, 예전과 같다)."""
    t = (snapshot or {}).get("time_limit_s")
    return int(t) if isinstance(t, int) and 30 <= t <= 300 else LEVELS[level_no(snapshot)][2]


def level_info(snapshot: dict | None) -> dict:
    n = level_no(snapshot)
    key, name, _ = LEVELS[n]
    return {"no": n, "key": key, "name": name, "moves": moves(snapshot), "seconds": time_limit(snapshot)}


def attempt_limit_s(a: dict) -> float:
    """시도의 제한 시간: 서버가 정한 마감에서 미리 받기 여유를 뺀 값(예전 시도도 같은 식으로 60초가 나온다)."""
    start, end = _parse(a.get("started_at")), _parse(a.get("deadline_at"))
    if not start or not end:
        return PLAY_SECONDS
    return max(1.0, (end - start).total_seconds() - DEADLINE_GRACE_S)


def first_click(ch: dict, events: list) -> dict | None:
    """결과 화면용: 플레이에서 처음 누른 곳. 첫 화면(시작 이미지)에서 누른 것이면 이미지 대비 비율 좌표도 준다."""
    e = next((e for e in events if e["kind"] == "click" and e.get("x") is not None), None)
    if not e:
        return None
    pages = (ch.get("snapshot") or {}).get("pages") or []
    vp = (ch.get("snapshot") or {}).get("viewport") or {}
    w, h = vp.get("width") or VIEW_W, vp.get("height") or VIEW_H
    on_start = bool(pages) and str(e.get("page_ref")) == str(pages[0]["step_no"])
    return {"relation": e.get("path_relation"), "t_ms": e["t_ms"], "on_start": on_start,
            "left": round(100 * e["x"] / w, 2), "top": round(100 * e["y"] / h, 2)}


def is_seeded(ch: dict) -> bool:
    return ch.get("created_by") == SEED_CREATOR


def seed_dir(ch: dict) -> Path | None:
    slug = (ch.get("id") or "").removeprefix("ch_demo_")
    return DEMO_DIR / slug if is_seeded(ch) and _SLUG.match(slug) else None


# ── 원본 공개 상태 재확인(공개 취소 → 챌린지 닫기·진행 중 시도 무효) ──
def ensure_source_public(root: Path, ch: dict) -> bool:
    """원본 진단의 공개 여부는 커뮤니티 공개 색인(Neon)으로만 본다. 공개·취소가 이 색인을 함께 바꾼다.
    진단 파일(Blob 동기화)을 읽지 않으므로 새로 뜬 인스턴스에서 파일이 아직 없어도 챌린지를 잘못 닫지 않는다."""
    if ch["status"] != "open":
        return False
    if is_seeded(ch):  # 운영팀 데모: 사용자의 진단이 아니라 코드와 함께 배포된 기록이다(D-066)
        return True
    if ch.get("mode") == "human_first":  # 사람이 만든 챌린지(D-083): 원본 진단이 없다. 운영팀 승인으로 열린다
        return True
    if community_hub.is_public(root, ch["diagnosis_id"]):
        return True
    now = _iso(_now())
    with _db(root) as conn:
        conn.execute("UPDATE challenges SET status = 'closed', closed_at = ?, close_reason = 'source_withdrawn' WHERE id = ? AND status = 'open'",
                     (now, ch["id"]))
        conn.execute("UPDATE challenge_attempts SET status = 'voided', void_reason = 'source_withdrawn', ended_at = ? "
                     "WHERE challenge_id = ? AND status = 'active'", (now, ch["id"]))
        conn.commit()
    ch["status"], ch["close_reason"] = "closed", "source_withdrawn"
    return False


# ── 사람 시도 ──
def start_attempt(root: Path, ch: dict, participant: str, persona: str, consent: bool, client: dict,
                  outcome_basis: str = "capture_destination") -> str:
    if ch["status"] != "open":
        raise ChallengeError("닫힌 챌린지입니다.", 404)
    if not consent:
        raise ChallengeError("기록 수집에 동의해야 시작할 수 있습니다.")
    if not participant:
        raise ChallengeError("로그인하거나 쿠키를 허용해야 참여할 수 있습니다.", 403)
    now = _now()
    day_ago = _iso(now - timedelta(days=1))
    with _db(root) as conn:
        _expire_overdue(conn, now)
        active = conn.execute("SELECT id, challenge_id FROM challenge_attempts WHERE participant = ? AND status = 'active'", (participant,)).fetchone()
        if active:  # 동시에 하나만: 이전 것을 포기로 닫는다
            conn.execute("UPDATE challenge_attempts SET status = 'finished', result = 'gave_up', ended_at = ? WHERE id = ?", (_iso(now), active["id"]))
        n = conn.execute("SELECT COUNT(*) FROM challenge_attempts WHERE participant = ? AND challenge_id = ? AND actor_kind = 'human' "
                         "AND started_at >= ?", (participant, ch["id"], day_ago)).fetchone()[0]
        if n >= MAX_DAILY_ATTEMPTS:
            conn.commit()
            raise ChallengeError(f"이 챌린지는 하루에 {MAX_DAILY_ATTEMPTS}번까지 할 수 있습니다. 내일 다시 해 주세요.", 429)
        aid = _id("at_")
        conn.execute("INSERT INTO challenge_attempts (id, challenge_id, actor_kind, origin, participant, persona, consent_at, started_at, "
                     "deadline_at, status, outcome_basis, client, capture_mode) VALUES (?, ?, 'human', 'live_play', ?, ?, ?, ?, ?, 'active', "
                     "?, ?, 'capture')",
                     (aid, ch["id"], participant, persona if persona in PERSONAS else None, _iso(now), _iso(now),
                      _iso(now + timedelta(seconds=time_limit(ch.get("snapshot")) + DEADLINE_GRACE_S)), outcome_basis, json.dumps(client)))
        conn.commit()
    return aid


def get_attempt(root: Path, aid: str) -> dict | None:
    with _db(root) as conn:
        row = conn.execute("SELECT a.*, m.data AS metrics FROM challenge_attempts a LEFT JOIN challenge_metrics m ON m.attempt_id = a.id "
                           "WHERE a.id = ?", ((aid or "")[:40],)).fetchone()
    if not row:
        return None
    a = dict(row)
    a["metrics"] = json.loads(a["metrics"]) if a.get("metrics") else None
    return a


_IN_OVERTIME = "EXISTS (SELECT 1 FROM challenge_events e WHERE e.attempt_id = challenge_attempts.id AND e.kind = 'overtime')"


def _expire_overdue(conn, now: datetime) -> None:
    # 연장전 중인 시도는 마감 + 연장전 시간까지 둔다(그 뒤에는 똑같이 시간 초과로 닫는다)
    conn.execute("UPDATE challenge_attempts SET status = 'expired', result = 'timed_out', ended_at = deadline_at "
                 f"WHERE status = 'active' AND deadline_at < ? AND NOT {_IN_OVERTIME}", (_iso(now),))
    conn.execute("UPDATE challenge_attempts SET status = 'expired', result = 'timed_out', ended_at = ? "
                 f"WHERE status = 'active' AND deadline_at < ? AND {_IN_OVERTIME}", (_iso(now), _iso(now - timedelta(seconds=OVERTIME_S))))


def is_first_attempt(root: Path, a: dict) -> bool:
    """이 참여자가 이 챌린지를 처음 한 시도인가(D-088). 이전 시도가 있으면 '연습 기록'이다.
    비로그인 참여자는 이 브라우저(익명 공간) 안에서만 알 수 있고, 보관 기간(30일)이 지나 지워진 시도는 세지 못한다."""
    with _db(root) as conn:
        n = conn.execute("SELECT COUNT(*) FROM challenge_attempts WHERE participant = ? AND challenge_id = ? AND actor_kind = 'human' "
                         "AND started_at < ? AND status != 'voided'", (a["participant"], a["challenge_id"], a["started_at"])).fetchone()[0]
    return n == 0


def in_overtime(root: Path, aid: str) -> bool:
    with _db(root) as conn:
        return bool(conn.execute("SELECT 1 FROM challenge_events WHERE attempt_id = ? AND kind = 'overtime'", (aid,)).fetchone())


TEXT_INPUT_ROLES = {"textbox", "searchbox", "combobox", "input", "textarea", "select"}
_SEARCH_TEXT = re.compile(r"검색|search", re.I)


def limited_control(el: dict | None) -> str | None:
    """저장 화면에서는 할 수 없는 조작인지(기록 데이터만 본다). 입력칸 → text_input, 검색 버튼 → search, 그 밖 → None.
    저장 화면의 입력칸은 촬영할 때 회색으로 가려져 있다(screenshot_policy.masked=form_fields)."""
    if not el:
        return None
    if (el.get("role") or "").lower() in TEXT_INPUT_ROLES:
        return "text_input"
    if (el.get("role") or "").lower() in ("button", "a", "link") and _SEARCH_TEXT.search(el.get("text") or ""):
        return "search"
    return None


def _hit(page: dict, x: float, y: float) -> tuple:
    """(관계, 요소). 목적지로 가는 AI 클릭 위치면 on_ai_path, 다른 누를 수 있는 요소면 unobserved, 아니면 non_interactive."""
    t = BOX_TOLERANCE
    go = page.get("go")
    if go:
        bx, by, bw, bh = go["box"]
        if bx - t <= x <= bx + bw + t and by - t <= y <= by + bh + t:
            return "on_ai_path", go
    best = None
    for e in page.get("elements") or []:
        bx, by, bw, bh = e["box"]
        if bx <= x <= bx + bw and by <= y <= by + bh and (best is None or bw * bh < best["box"][2] * best["box"][3]):
            best = e  # 겹치면 가장 작은(안쪽) 요소
    return ("unobserved", best) if best else ("non_interactive", None)


def record_events(root: Path, ch: dict, a: dict, events: list) -> dict:
    """이벤트 묶음을 검증·저장하고 상태를 돌려준다(서버가 경로·도달을 판단). 같은 묶음을 다시 보내도 한 번만 저장된다."""
    if a["actor_kind"] != "human":
        raise ChallengeError("잘못된 요청입니다.", 400)
    now = _now()
    if a["status"] != "active":
        raise ChallengeError("끝난 시도입니다.", 409)
    overtime = in_overtime(root, a["id"])
    if now > _parse(a["deadline_at"]) + timedelta(seconds=OVERTIME_S if overtime else 0):
        with _db(root) as conn:
            _expire_overdue(conn, now)
            conn.commit()
        raise ChallengeError("시간이 지나 끝난 시도입니다.", 409)
    limit_ms = attempt_limit_s(a) * 1000
    elapsed_ms = (now - _parse(a["started_at"])).total_seconds() * 1000
    if not isinstance(events, list) or not events or len(events) > MAX_BATCH:
        raise ChallengeError("이벤트 묶음이 올바르지 않습니다.", 400)
    pages = ch["snapshot"]["pages"]
    with _db(root) as conn:
        win = _parse(a.get("window_start"))
        posts = a["window_posts"] + 1 if win and (now - win).total_seconds() < 1 else 1
        if posts > MAX_POSTS_PER_SECOND:
            raise ChallengeError("요청이 너무 잦습니다. 잠시 뒤 다시 시도해 주세요.", 429)
        conn.execute("UPDATE challenge_attempts SET window_start = ?, window_posts = ? WHERE id = ?",
                     (_iso(now) if posts == 1 else a["window_start"], posts, a["id"]))
        last_seq, page, count = a["last_seq"], a["current_page"], a["events_count"]
        last_t = conn.execute("SELECT MAX(t_ms) FROM challenge_events WHERE attempt_id = ?", (a["id"],)).fetchone()[0] or 0
        status, result, relation, ended, limit = "active", None, None, False, None
        for ev in sorted(events, key=lambda e: int(e.get("seq") or 0)):
            seq, cev, t_ms, kind = int(ev.get("seq") or 0), str(ev.get("cid") or "")[:40], int(ev.get("t_ms") or 0), ev.get("kind")
            if seq <= last_seq:
                continue  # 이미 받은 순번(다시 보낸 묶음)
            if kind == "load_failed" and last_seq == 0 and seq == 1:
                # 화면 이미지를 받지 못해 시작하지 못한 시도: 시간 초과·포기로 세지 않고 집계에서 뺀다
                conn.execute("UPDATE challenge_attempts SET status = 'voided', void_reason = 'load_failed', ended_at = ? WHERE id = ?",
                             (_iso(now), a["id"]))
                conn.commit()
                return {"page": page, "last_seq": 0, "relation": None, "limit": None, "ended": True, "result": None}
            if seq != last_seq + 1 or not cev or kind not in ("click", "back", "give_up", "timeout", "overtime") or t_ms < last_t or t_ms < 0:
                break  # 순서가 끊기거나 시간이 거꾸로 가면 여기까지만 받는다
            if kind == "overtime" and (overtime or t_ms < limit_ms - 1000 or elapsed_ms < limit_ms - TIME_TOLERANCE_MS):
                break  # 연장전은 제한 시간이 실제로 끝난 뒤 한 번만 시작할 수 있다
            if count >= MAX_EVENTS:
                conn.execute("UPDATE challenge_attempts SET status = 'voided', void_reason = 'too_many_events', ended_at = ? WHERE id = ?",
                             (_iso(now), a["id"]))
                conn.commit()
                raise ChallengeError("기록이 너무 많아 이 시도를 멈췄습니다.", 429)
            cur = pages[page]
            x = y = None
            el, relation, limit = None, None, None
            if kind == "click":
                x, y = float(ev.get("x") or -1), float(ev.get("y") or -1)
                relation, el = _hit(cur, x, y)
                limit = limited_control(el) if relation != "on_ai_path" else None
            conn.execute("INSERT INTO challenge_events VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?) ON CONFLICT DO NOTHING",
                         (a["id"], seq, cev, t_ms, _iso(now), str(cur["step_no"]), None if x is None else round(x), None if y is None else round(y),
                          (el or {}).get("id"), (el or {}).get("role"), (el or {}).get("href"), relation, kind))
            last_seq, last_t, count = seq, t_ms, count + 1
            if kind == "overtime":
                overtime = True  # 공식 결과는 시간 초과로 정해졌고, 여기부터 연장전으로 따로 잰다
            elif kind == "click" and relation == "on_ai_path":
                page += 1
                if page == len(pages) - 1:
                    status, result = "finished", "reached_overtime" if overtime else "reached"
            elif kind == "back" and page > 0:
                page -= 1
            elif kind in ("give_up", "timeout"):
                # 연장전에서 그만두면 공식 결과(시간 초과) 그대로
                status, result = "finished", "gave_up" if kind == "give_up" and not overtime else "timed_out"
            if status != "active":
                ended = True
                break
        conn.execute("UPDATE challenge_attempts SET last_seq = ?, current_page = ?, events_count = ? WHERE id = ?",
                     (last_seq, page, count, a["id"]))
        if ended:
            conn.execute("UPDATE challenge_attempts SET status = ?, result = ?, ended_at = ? WHERE id = ?", (status, result, _iso(now), a["id"]))
        conn.commit()
    if ended:
        finalize_metrics(root, a["id"])
    return {"page": page, "last_seq": last_seq, "relation": relation, "limit": limit, "ended": ended, "result": result}


def human_metrics(attempt: dict, events: list) -> dict:
    """이벤트에서 다시 계산한다. 클라이언트 시간이 서버 경과보다 크게 앞서면 시간 지표를 검증 실패로 둔다."""
    clicks = [e for e in events if e["kind"] == "click"]
    end_t = max((e["t_ms"] for e in events), default=None)
    server_ms = None
    if attempt.get("ended_at"):
        server_ms = (_parse(attempt["ended_at"]) - _parse(attempt["started_at"])).total_seconds() * 1000
    time_ok = (end_t is not None and end_t <= attempt_limit_s(attempt) * 1000 + 1000 and (server_ms is None or end_t <= server_ms + TIME_TOLERANCE_MS)
               and (not clicks or clicks[0]["t_ms"] >= MIN_HUMAN_MS))
    rel = lambda r: sum(1 for e in clicks if e["path_relation"] == r)  # noqa: E731
    over = next((e for e in events if e["kind"] == "overtime"), None)
    extra = None
    if over and end_t is not None and (server_ms is None or end_t <= server_ms + TIME_TOLERANCE_MS):
        # 연장전(D-088): 공식 시간(human_interaction_time)에는 넣지 않고 따로 남긴다. 서버 경과 시간으로 같은 검증을 한다
        extra = {"total_ms": end_t, "extra_ms": max(0, end_t - round(attempt_limit_s(attempt) * 1000))}
    if over:
        time_ok = False
    return {"overtime": extra, "human_interaction_time": end_t if time_ok else None,
            "human_first_click_time": clicks[0]["t_ms"] if clicks and time_ok else None,
            "human_click_count": len(clicks), "on_ai_path_clicks": rel("on_ai_path"), "unobserved_clicks": rel("unobserved"),
            "non_interactive_clicks": rel("non_interactive"), "back_count": sum(1 for e in events if e["kind"] == "back"),
            "page_moves": rel("on_ai_path"), "time_check": "overtime" if over else ("ok" if time_ok else "failed")}


def events_of(root: Path, aid: str) -> list:
    with _db(root) as conn:
        return [dict(r) for r in conn.execute("SELECT * FROM challenge_events WHERE attempt_id = ? ORDER BY seq", (aid,)).fetchall()]


def finalize_metrics(root: Path, aid: str) -> dict:
    a = get_attempt(root, aid)
    m = human_metrics(a, events_of(root, aid))
    with _db(root) as conn:
        conn.execute("DELETE FROM challenge_metrics WHERE attempt_id = ?", (aid,))
        conn.execute("INSERT INTO challenge_metrics VALUES (?, 'human', ?)", (aid, json.dumps(m)))
        conn.execute("UPDATE challenge_attempts SET time_check = ? WHERE id = ?", (m["time_check"], aid))
        conn.commit()
    return m


# ── 내 기록·삭제·보존 기간 ──
def is_expired(a: dict, now: datetime | None = None) -> bool:
    """보존 기간이 지난 사람 시도(삭제 작업이 아직 돌지 않았어도 보이지 않게 한다)."""
    return a.get("actor_kind") == "human" and bool(a.get("ended_at")) and         _parse(a["ended_at"]) < (now or _now()) - timedelta(days=RETENTION_DAYS)


def my_attempts(root: Path, participant: str) -> list:
    cutoff = _iso(_now() - timedelta(days=RETENTION_DAYS))
    with _db(root) as conn:
        rows = conn.execute("SELECT a.id, a.challenge_id, a.started_at, a.status, a.result, c.goal, c.site_key, c.origin_kind "
                            "FROM challenge_attempts a JOIN challenges c ON c.id = a.challenge_id "
                            "WHERE a.participant = ? AND a.actor_kind = 'human' AND (a.ended_at IS NULL OR a.ended_at >= ?) "
                            "ORDER BY a.started_at DESC", (participant, cutoff)).fetchall()
    return [dict(r) for r in rows]


def my_latest(root: Path, participant: str) -> dict:
    """챌린지별 이 참여자의 가장 최근 끝난 기록(목록 카드의 '내 기록', D-086). 한 번의 조회로 읽는다(카드마다 따로 읽지 않음).
    시간은 서버가 검증한 값(human_interaction_time)만 쓴다. 보관 기간이 지난 기록은 넣지 않는다."""
    cutoff = _iso(_now() - timedelta(days=RETENTION_DAYS))
    with _db(root) as conn:
        rows = conn.execute("SELECT a.challenge_id, a.result, m.data AS metrics FROM challenge_attempts a "
                            "LEFT JOIN challenge_metrics m ON m.attempt_id = a.id "
                            "WHERE a.participant = ? AND a.actor_kind = 'human' AND a.result IS NOT NULL AND (a.ended_at IS NULL OR a.ended_at >= ?) "
                            "ORDER BY a.started_at DESC", (participant, cutoff)).fetchall()
    out: dict = {}
    for r in rows:
        if r["challenge_id"] in out:
            continue
        try:
            m = json.loads(r["metrics"]) if r["metrics"] else {}
        except ValueError:
            m = {}
        out[r["challenge_id"]] = {"result": r["result"], "reached": r["result"] == "reached", "time_ms": m.get("human_interaction_time"),
                                  "overtime_ms": (m.get("overtime") or {}).get("total_ms")}
    return out


def close(root: Path, cid: str, reason: str = "owner_closed") -> bool:
    """챌린지·첫 클릭 테스트를 닫는다(설계 §2 close_reason owner_closed, D-075). 진행 중 시도는 무효(집계 제외)로 닫고,
    끝난 시도 기록은 참여자가 '내 플레이 기록'에서 계속 본다(보존 기간 그대로)."""
    now = _iso(_now())
    with _db(root) as conn:
        n = conn.execute("UPDATE challenges SET status = 'closed', closed_at = ?, close_reason = ? WHERE id = ? AND status = 'open'",
                         (now, reason, cid)).rowcount
        conn.execute("UPDATE challenge_attempts SET status = 'voided', void_reason = ?, ended_at = ? WHERE challenge_id = ? AND status = 'active'",
                     (reason, now, cid))
        conn.commit()
    return bool(n)


def close_for_diagnosis(root: Path, diagnosis_id: str, reason: str) -> int:
    with _db(root) as conn:
        ids = [r["id"] for r in conn.execute("SELECT id FROM challenges WHERE diagnosis_id = ? AND status = 'open'", (diagnosis_id,)).fetchall()]
    return sum(1 for cid in ids if close(root, cid, reason))


def created_by(root: Path, participant: str) -> list:
    """내가 만든 챌린지·첫 클릭 테스트(열린 것과 닫힌 것), 참여 수(사람 시도, 무효 제외)와 함께."""
    with _db(root) as conn:
        rows = conn.execute("SELECT c.id, c.mode, c.goal, c.site_key, c.status, c.close_reason, c.created_at, c.diagnosis_id, "
                            "(SELECT COUNT(*) FROM challenge_attempts a WHERE a.challenge_id = c.id AND a.actor_kind = 'human' "
                            "AND a.status <> 'voided') AS plays "
                            "FROM challenges c WHERE c.created_by = ? ORDER BY c.created_at DESC", (participant,)).fetchall()
    return [dict(r) for r in rows]


def claim_attempts(root: Path, guest: str, participant: str) -> int:
    """로그인 전 익명 공간(쿠키 해시)으로 남긴 사람 시도를 계정 참여자 키로 옮긴다(설계 CHALLENGE-01 §7, D-073).
    챌린지와 첫 클릭 테스트 시도가 같은 표에 있다."""
    if not guest or not participant or guest == participant:
        return 0
    with _db(root) as conn:
        n = conn.execute("UPDATE challenge_attempts SET participant = ? WHERE participant = ? AND actor_kind = 'human'",
                         (participant, guest)).rowcount
        conn.commit()
    return n or 0


def _delete_attempts(conn, ids: list) -> None:
    for aid in ids:
        conn.execute("DELETE FROM challenge_events WHERE attempt_id = ?", (aid,))
        conn.execute("DELETE FROM challenge_metrics WHERE attempt_id = ?", (aid,))
        conn.execute("DELETE FROM challenge_attempts WHERE id = ?", (aid,))


def delete_attempt(root: Path, aid: str, participant: str) -> bool:
    with _db(root) as conn:
        row = conn.execute("SELECT id FROM challenge_attempts WHERE id = ? AND participant = ? AND actor_kind = 'human'", (aid, participant)).fetchone()
        if not row:
            return False
        _delete_attempts(conn, [aid])
        conn.commit()
    return True


def purge(root: Path, now: datetime | None = None) -> int:
    """끝난 지 30일이 지난 사람 시도(지표·이벤트 포함)를 지운다. 시간이 지난 진행 중 시도는 먼저 시간 초과로 닫는다."""
    now = now or _now()
    cutoff = _iso(now - timedelta(days=RETENTION_DAYS))
    with _db(root) as conn:
        _expire_overdue(conn, now)
        ids = [r["id"] for r in conn.execute("SELECT id FROM challenge_attempts WHERE actor_kind = 'human' AND status <> 'active' "
                                             "AND ended_at IS NOT NULL AND ended_at < ?", (cutoff,)).fetchall()]
        _delete_attempts(conn, ids)
        conn.commit()
    return len(ids)


def purge_if_due(root: Path) -> None:
    """요청을 처리하다가 한 시간에 한 번만(무료 환경에 예약 작업을 두지 않는다)."""
    key = platform_db.database_url() or str(root)
    if (_now() - _purged_at.get(key, datetime.min.replace(tzinfo=timezone.utc))).total_seconds() > 3600:
        _purged_at[key] = _now()
        purge(root)
