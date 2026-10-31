"""플랫폼 메타데이터(F1, docs/platform/DATA_MODEL.md §3): 워크스페이스·사용자·사이트별 프로젝트와 기존 기록의 색인.

원칙
- 실행이 만든 증거(data/diagnoses, data/path_runs의 JSON·PNG)는 원본이다. 이 모듈은 읽기만 하고 절대 쓰지 않는다.
- DB(data/detour.db)는 색인과 소유 관계만 가진다. 지워도 sync()로 같은 ID·같은 연결을 다시 만든다.
- 진단 작업 스레드는 DB를 건드리지 않는다. 화면을 열 때 sync()가 수정 시각이 바뀐 기록만 다시 색인한다.
- 진단별 판정·도달 수는 리포트와 같은 규칙(판정 코드)으로, 기록 필터용 결과 종류는 /runs와 같은 함수로 계산한다.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import re
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlparse

from . import result_view, reviews

LOCAL_WORKSPACE = "ws_local"
LOCAL_USER = "user_local"
PROJECT_ID_RE = re.compile(r"^[a-z0-9-]{1,80}$")
JUDGED_KINDS = ("reached", "not_reached", "blocked", "no_navigation")

# 번호 순서로 한 번씩 적용한다. 이미 적용한 번호는 바꾸지 않는다(바꿀 일이 생기면 새 번호를 더한다).
MIGRATIONS = [
    (1, "init: workspace, user, membership, project, indexes", """
        CREATE TABLE workspaces (id TEXT PRIMARY KEY, name TEXT NOT NULL, created_at TEXT NOT NULL);
        CREATE TABLE users (id TEXT PRIMARY KEY, display_name TEXT NOT NULL, email TEXT, created_at TEXT NOT NULL);
        CREATE TABLE memberships (
            workspace_id TEXT NOT NULL REFERENCES workspaces(id),
            user_id TEXT NOT NULL REFERENCES users(id),
            role TEXT NOT NULL CHECK (role IN ('owner', 'admin', 'editor', 'viewer')),
            PRIMARY KEY (workspace_id, user_id));
        CREATE TABLE projects (
            id TEXT PRIMARY KEY, workspace_id TEXT NOT NULL REFERENCES workspaces(id),
            origin TEXT NOT NULL, name TEXT NOT NULL, created_at TEXT NOT NULL,
            UNIQUE (workspace_id, origin));
        CREATE TABLE diagnosis_index (
            diagnosis_id TEXT PRIMARY KEY, project_id TEXT NOT NULL REFERENCES projects(id),
            url TEXT, status TEXT, created_at TEXT, finished_at TEXT, task_count INTEGER,
            source_mtime REAL, indexed_at TEXT NOT NULL);
        CREATE TABLE run_index (
            path_run_id TEXT PRIMARY KEY, project_id TEXT NOT NULL REFERENCES projects(id),
            diagnosis_id TEXT, task_id TEXT, goal TEXT, start_url TEXT, started_at TEXT,
            executor_status TEXT, verdict_code TEXT, result_kind TEXT, outcome_kind TEXT,
            mock INTEGER NOT NULL DEFAULT 0, model TEXT, steps INTEGER,
            source_mtime REAL, indexed_at TEXT NOT NULL);
        CREATE INDEX run_index_project ON run_index(project_id, started_at);
        CREATE INDEX run_index_diagnosis ON run_index(diagnosis_id);
        CREATE INDEX diagnosis_index_project ON diagnosis_index(project_id, created_at);
    """),
]


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def db_path(project_root: Path) -> Path:
    return Path(project_root) / "data" / "detour.db"


def connect(project_root: Path) -> sqlite3.Connection:
    """요청마다 열고 닫는다. WAL·busy timeout으로 화면 요청이 겹쳐도 기다렸다 쓴다."""
    path = db_path(project_root)
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path, timeout=5)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    migrate(conn)
    return conn


def migrate(conn: sqlite3.Connection) -> list:
    """적용하지 않은 마이그레이션을 순서대로, 각각 한 트랜잭션으로 적용한다. 적용한 번호 목록을 돌려준다."""
    conn.execute("CREATE TABLE IF NOT EXISTS schema_migrations (version INTEGER PRIMARY KEY, name TEXT NOT NULL, applied_at TEXT NOT NULL)")
    done = {r[0] for r in conn.execute("SELECT version FROM schema_migrations")}
    applied = []
    for version, name, sql in MIGRATIONS:
        if version in done:
            continue
        try:
            conn.execute("BEGIN")
            for statement in [s for s in sql.split(";") if s.strip()]:
                conn.execute(statement)
            conn.execute("INSERT INTO schema_migrations VALUES (?, ?, ?)", (version, name, _now()))
            if version == 1:
                _seed_local(conn)
            conn.execute("COMMIT")
        except Exception:
            conn.execute("ROLLBACK")
            raise
        applied.append(version)
    return applied


def _seed_local(conn: sqlite3.Connection) -> None:
    """로컬 단계: 이 컴퓨터의 한 사람과 기본 워크스페이스. 다중 사용자 단계에서 실제 계정으로 옮긴다."""
    now = _now()
    conn.execute("INSERT INTO workspaces VALUES (?, ?, ?)", (LOCAL_WORKSPACE, "이 컴퓨터", now))
    conn.execute("INSERT INTO users VALUES (?, ?, NULL, ?)", (LOCAL_USER, "로컬 사용자", now))
    conn.execute("INSERT INTO memberships VALUES (?, ?, 'owner')", (LOCAL_WORKSPACE, LOCAL_USER))


def schema_version(conn: sqlite3.Connection) -> int:
    return conn.execute("SELECT COALESCE(MAX(version), 0) FROM schema_migrations").fetchone()[0]


# ── 사이트 → 프로젝트 ──
def origin_of(url: str | None) -> str | None:
    """scheme://host[:port], 소문자. www.는 지우지 않는다(다른 사이트일 수 있다). 해석할 수 없으면 None."""
    try:
        p = urlparse(url or "")
    except ValueError:
        return None
    if p.scheme not in ("http", "https") or not p.hostname:
        return None
    host = p.hostname.lower()
    default = {"http": 80, "https": 443}[p.scheme]
    try:
        port = p.port
    except ValueError:
        return None
    return f"{p.scheme}://{host}" + (f":{port}" if port and port != default else "")


def project_id_for(origin: str) -> str:
    """origin에서 정해지는 ID: DB를 지우고 다시 만들어도 같은 주소(/projects/<id>)가 유지된다."""
    host = urlparse(origin).netloc
    slug = re.sub(r"[^a-z0-9]+", "-", host.lower()).strip("-")[:60] or "site"
    return f"{slug}-{hashlib.sha1(origin.encode('utf-8')).hexdigest()[:6]}"


def _ensure_project(conn: sqlite3.Connection, origin: str) -> str:
    pid = project_id_for(origin)
    conn.execute("INSERT INTO projects (id, workspace_id, origin, name, created_at) VALUES (?, ?, ?, ?, ?) "
                 "ON CONFLICT(id) DO NOTHING", (pid, LOCAL_WORKSPACE, origin, urlparse(origin).netloc, _now()))
    return pid


# ── 색인 ──
def _mtime(*paths: Path) -> float:
    return max((p.stat().st_mtime for p in paths if p.exists()), default=0.0)


def _read_json(path: Path) -> dict | None:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def outcome_kind(verdict: dict) -> str:
    """리포트(diagnosis.task_outcome)와 같은 규칙: 판정 코드로 정한다."""
    if not verdict["navigation_required"]:
        return "no_navigation"
    return {"SUCCESS": "reached", "FAILURE": "not_reached", "BLOCKED": "blocked"}.get(verdict["code"], "undetermined")


def sync(project_root: Path, conn: sqlite3.Connection | None = None) -> dict:
    """data/diagnoses와 data/path_runs를 훑어 바뀐 기록만 색인한다. 원본 파일은 읽기만 한다."""
    own = conn is None
    conn = conn or connect(project_root)
    root = Path(project_root)
    stats = {"diagnoses": 0, "runs": 0, "skipped": 0}
    try:
        links = {}  # path_run_id → (diagnosis_id, task_id): 진단의 현재 과제가 가리키는 실행만(다시 수행하면 새 실행)
        known_d = {r["diagnosis_id"]: r["source_mtime"] for r in conn.execute("SELECT diagnosis_id, source_mtime FROM diagnosis_index")}
        for d in sorted((root / "data" / "diagnoses").glob("*/diagnosis.json")):
            diag = _read_json(d)
            if not diag or not diag.get("diagnosis_id"):
                continue
            for t in diag.get("tasks") or []:
                if isinstance(t, dict) and t.get("path_run_id"):
                    links[t["path_run_id"]] = (diag["diagnosis_id"], t.get("task_id"))
            mtime = _mtime(d)
            if known_d.get(diag["diagnosis_id"]) == mtime:
                stats["skipped"] += 1
                continue
            origin = origin_of(diag.get("url"))
            if not origin:
                continue
            pid = _ensure_project(conn, origin)
            conn.execute(
                "INSERT INTO diagnosis_index VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?) ON CONFLICT(diagnosis_id) DO UPDATE SET "
                "project_id=excluded.project_id, url=excluded.url, status=excluded.status, created_at=excluded.created_at, "
                "finished_at=excluded.finished_at, task_count=excluded.task_count, source_mtime=excluded.source_mtime, "
                "indexed_at=excluded.indexed_at",
                (diag["diagnosis_id"], pid, diag.get("url"), diag.get("status"), diag.get("created_at"), diag.get("finished_at"),
                 sum(1 for t in diag.get("tasks") or [] if isinstance(t, dict) and t.get("enabled") and t.get("status") != "off"),
                 mtime, _now()))
            stats["diagnoses"] += 1

        known_r = {r["path_run_id"]: (r["source_mtime"], r["diagnosis_id"], r["task_id"])
                   for r in conn.execute("SELECT path_run_id, source_mtime, diagnosis_id, task_id FROM run_index")}
        for pr_path in sorted((root / "data" / "path_runs").glob("*/path_result.json")):
            run_id = pr_path.parent.name
            mtime = _mtime(pr_path, root / "data" / "judgements" / run_id / "judgement.json")
            link = links.get(run_id, (None, None))
            if known_r.get(run_id) == (mtime, *link):
                stats["skipped"] += 1
                continue
            run = result_view.load_run(root, run_id)
            if not run:
                continue
            pr = run["path_result"]
            origin = origin_of(pr.get("start_url"))
            if not origin:
                continue
            pid = _ensure_project(conn, origin)
            verdict = result_view.build_verdict(run.get("judgement"), pr)
            conn.execute(
                "INSERT INTO run_index VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?) ON CONFLICT(path_run_id) DO UPDATE SET "
                "project_id=excluded.project_id, diagnosis_id=excluded.diagnosis_id, task_id=excluded.task_id, goal=excluded.goal, "
                "start_url=excluded.start_url, started_at=excluded.started_at, executor_status=excluded.executor_status, "
                "verdict_code=excluded.verdict_code, result_kind=excluded.result_kind, outcome_kind=excluded.outcome_kind, "
                "mock=excluded.mock, model=excluded.model, steps=excluded.steps, source_mtime=excluded.source_mtime, "
                "indexed_at=excluded.indexed_at",
                (run_id, pid, link[0], link[1], pr.get("task"), pr.get("start_url"), pr.get("started_at"), pr.get("status"),
                 verdict["code"], result_view.run_result_kind(verdict, pr), outcome_kind(verdict),
                 int(result_view.is_mock(pr)), pr.get("model"), pr.get("total_steps"), mtime, _now()))
            stats["runs"] += 1
        conn.commit()
    finally:
        if own:
            conn.close()
    return stats


# ── 읽기 ──
def _diagnosis_counts(conn: sqlite3.Connection, diagnosis_id: str, project_root: Path | None = None) -> dict:
    rows = conn.execute("SELECT path_run_id, outcome_kind, mock FROM run_index WHERE diagnosis_id = ?", (diagnosis_id,)).fetchall()
    out = {"runs": len(rows), "judged": sum(1 for r in rows if r["outcome_kind"] in JUDGED_KINDS),
           "reached": sum(1 for r in rows if r["outcome_kind"] == "reached"), "mock": sum(r["mock"] for r in rows)}
    if project_root is not None:  # 사람 검수(F2): 검수 기록 파일에서 읽는다(DB에 복사하지 않음)
        states = [reviews.summary(project_root, r["path_run_id"])["status"] for r in rows]
        out.update(reviewed=sum(1 for s in states if s != "none"), split=states.count("split"), final=states.count("final"))
    return out


def list_projects(project_root: Path) -> list:
    with contextlib.closing(connect(project_root)) as conn:
        sync(project_root, conn)
        out = []
        for p in conn.execute("SELECT * FROM projects WHERE workspace_id = ?", (LOCAL_WORKSPACE,)):
            diags = conn.execute("SELECT * FROM diagnosis_index WHERE project_id = ? ORDER BY created_at DESC", (p["id"],)).fetchall()
            runs = conn.execute("SELECT COUNT(*) AS n, SUM(mock) AS m, MAX(started_at) AS last FROM run_index WHERE project_id = ?",
                                (p["id"],)).fetchone()
            last_diag = diags[0] if diags else None
            out.append({
                "id": p["id"], "name": p["name"], "origin": p["origin"],
                "diagnoses": len(diags), "runs": runs["n"], "mock_only": bool(runs["n"]) and runs["m"] == runs["n"],
                "last_activity": max(filter(None, [last_diag["created_at"] if last_diag else None, runs["last"]]), default=""),
                "last_diagnosis": ({**dict(last_diag), **_diagnosis_counts(conn, last_diag["diagnosis_id"])} if last_diag else None),
            })
    out.sort(key=lambda r: r["last_activity"] or "", reverse=True)
    return out


def get_project(project_root: Path, project_id: str, recent: int = 5) -> dict | None:
    if not PROJECT_ID_RE.match(project_id or ""):
        return None
    with contextlib.closing(connect(project_root)) as conn:
        sync(project_root, conn)
        p = conn.execute("SELECT * FROM projects WHERE id = ? AND workspace_id = ?", (project_id, LOCAL_WORKSPACE)).fetchone()
        if not p:
            return None
        diags = [{**dict(d), **_diagnosis_counts(conn, d["diagnosis_id"], project_root)}
                 for d in conn.execute("SELECT * FROM diagnosis_index WHERE project_id = ? ORDER BY created_at DESC", (project_id,))]
        runs = [{**dict(r), "review_text": reviews.summary_text(reviews.summary(project_root, r["path_run_id"]))}
                for r in conn.execute("SELECT * FROM run_index WHERE project_id = ? ORDER BY started_at DESC LIMIT ?",
                                      (project_id, recent))]
        total_runs = conn.execute("SELECT COUNT(*) FROM run_index WHERE project_id = ?", (project_id,)).fetchone()[0]
    return {"id": p["id"], "name": p["name"], "origin": p["origin"], "host": urlparse(p["origin"]).netloc,
            "diagnoses": diags, "recent_runs": runs, "total_runs": total_runs,
            "rediagnose_url": diags[0]["url"] if diags and diags[0]["url"] else p["origin"] + "/"}
