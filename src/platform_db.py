"""플랫폼 메타데이터(F1, docs/platform/DATA_MODEL.md §3): 워크스페이스·사용자·사이트별 프로젝트와 기존 기록의 색인.

원칙
- 실행이 만든 증거(data/diagnoses, data/path_runs의 JSON·PNG)는 원본이다. 이 모듈은 읽기만 하고 절대 쓰지 않는다.
- DB(data/detour.db)의 색인(projects·diagnosis_index·run_index)은 지워도 sync()로 같은 ID·같은 연결을 다시 만든다.
  단, 계정·작업 공간·membership·감사 기록(PLAT-01, D-034)은 원본 사용자 데이터다. 지우면 되살릴 수 없다(백업은 T71).
- 진단 작업 스레드는 DB를 건드리지 않는다. 화면을 열 때 sync()가 수정 시각이 바뀐 기록만 다시 색인한다.
- 진단별 판정·도달 수는 리포트와 같은 규칙(판정 코드)으로, 기록 필터용 결과 종류는 /runs와 같은 함수로 계산한다.
"""

from __future__ import annotations

import contextlib
import hashlib
import secrets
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
    (2, "PLAT-01: local auth identities, audit events", """
        CREATE TABLE auth_identities (
            user_id TEXT NOT NULL REFERENCES users(id), provider TEXT NOT NULL, subject TEXT NOT NULL,
            password_hash TEXT, created_at TEXT NOT NULL, PRIMARY KEY (provider, subject));
        CREATE INDEX auth_identities_user ON auth_identities(user_id);
        CREATE TABLE audit_events (
            id INTEGER PRIMARY KEY AUTOINCREMENT, at TEXT NOT NULL, actor TEXT, action TEXT NOT NULL,
            target TEXT, outcome TEXT NOT NULL);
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


def project_id_for(origin: str, workspace_id: str | None = None) -> str:
    """origin(+공간)에서 정해지는 ID: DB를 지우고 다시 만들어도 같은 주소(/projects/<id>)가 유지된다.
    ‘이 컴퓨터’ 공간은 예전 ID 그대로, 다른 공간은 같은 사이트라도 프로젝트를 나눈다(PLAT-01, D-034)."""
    host = urlparse(origin).netloc
    slug = re.sub(r"[^a-z0-9]+", "-", host.lower()).strip("-")[:60] or "site"
    pid = f"{slug}-{hashlib.sha1(origin.encode('utf-8')).hexdigest()[:6]}"
    if workspace_id and workspace_id != LOCAL_WORKSPACE:
        pid += "-" + hashlib.sha1(workspace_id.encode("utf-8")).hexdigest()[:4]
    return pid


def _ensure_project(conn: sqlite3.Connection, origin: str, workspace_id: str = LOCAL_WORKSPACE) -> str:
    pid = project_id_for(origin, workspace_id)
    conn.execute("INSERT INTO projects (id, workspace_id, origin, name, created_at) VALUES (?, ?, ?, ?, ?) "
                 "ON CONFLICT(id) DO NOTHING", (pid, workspace_id, origin, urlparse(origin).netloc, _now()))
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
        diag_ws = {}  # diagnosis_id → workspace_id(없으면 ‘이 컴퓨터’)
        known_d = {r["diagnosis_id"]: r["source_mtime"] for r in conn.execute("SELECT diagnosis_id, source_mtime FROM diagnosis_index")}
        for d in sorted((root / "data" / "diagnoses").glob("*/diagnosis.json")):
            diag = _read_json(d)
            if not diag or not diag.get("diagnosis_id"):
                continue
            diag_ws[diag["diagnosis_id"]] = diag.get("workspace_id") or LOCAL_WORKSPACE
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
            pid = _ensure_project(conn, origin, diag_ws[diag["diagnosis_id"]])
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
            pid = _ensure_project(conn, origin, diag_ws.get(link[0], LOCAL_WORKSPACE))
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


def list_projects(project_root: Path, workspace_id: str = LOCAL_WORKSPACE) -> list:
    with contextlib.closing(connect(project_root)) as conn:
        sync(project_root, conn)
        out = []
        for p in conn.execute("SELECT * FROM projects WHERE workspace_id = ?", (workspace_id,)):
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


def get_project(project_root: Path, project_id: str, recent: int = 5, workspace_id: str = LOCAL_WORKSPACE) -> dict | None:
    if not PROJECT_ID_RE.match(project_id or ""):
        return None
    with contextlib.closing(connect(project_root)) as conn:
        sync(project_root, conn)
        p = conn.execute("SELECT * FROM projects WHERE id = ? AND workspace_id = ?", (project_id, workspace_id)).fetchone()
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


def project_workspace(project_root: Path, project_id: str | None) -> str | None:
    """프로젝트가 속한 공간(과제 세트 접근 판단용). 모르는 프로젝트는 None."""
    if not project_id or not PROJECT_ID_RE.match(project_id):
        return None
    with contextlib.closing(connect(project_root)) as conn:
        sync(project_root, conn)
        row = conn.execute("SELECT workspace_id FROM projects WHERE id = ?", (project_id,)).fetchone()
    return row["workspace_id"] if row else None


# ── 계정·작업 공간(PLAT-01, D-034) ──
# 비밀번호는 Werkzeug의 scrypt 해시로만 저장한다. 평문·쿠키 값은 DB와 감사 기록에 남기지 않는다.
ROLES = ("owner", "admin", "editor", "viewer")
WRITE_ROLES = ("owner", "admin", "editor")
EMAIL_RE = re.compile(r"^[^@\s]{1,64}@[^@\s]{1,190}\.[^@\s]{2,}$")
MIN_PASSWORD = 10


class AuthError(ValueError):
    """사용자에게 그대로 보여도 되는 오류 문구."""


def normalize_email(email: str | None) -> str:
    return (email or "").strip().lower()


def audit(conn: sqlite3.Connection, action: str, outcome: str, actor: str | None = None, target: str | None = None) -> None:
    conn.execute("INSERT INTO audit_events (at, actor, action, target, outcome) VALUES (?, ?, ?, ?, ?)",
                 (_now(), actor, action, target, outcome))


def _new_id(prefix: str) -> str:
    return f"{prefix}_{secrets.token_hex(8)}"


def create_account(project_root: Path, email: str, password: str, display_name: str) -> dict:
    """가입: 계정 + 개인 작업 공간(owner). 기존 로컬 기록은 귀속하지 않는다(AC-5)."""
    from werkzeug.security import generate_password_hash
    email = normalize_email(email)
    name = (display_name or "").strip()[:40]
    if not EMAIL_RE.match(email):
        raise AuthError("이메일 형식을 확인해 주세요.")
    if len(password or "") < MIN_PASSWORD:
        raise AuthError(f"비밀번호는 {MIN_PASSWORD}자 이상으로 정해 주세요.")
    if not name:
        raise AuthError("이름을 입력해 주세요.")
    with contextlib.closing(connect(project_root)) as conn:
        if conn.execute("SELECT 1 FROM auth_identities WHERE provider = 'local' AND subject = ?", (email,)).fetchone():
            audit(conn, "signup", "duplicate")
            conn.commit()
            raise AuthError("이미 가입한 이메일입니다. 로그인해 주세요.")
        user_id, ws_id, now = _new_id("user"), _new_id("ws"), _now()
        conn.execute("INSERT INTO users VALUES (?, ?, ?, ?)", (user_id, name, email, now))
        conn.execute("INSERT INTO auth_identities VALUES (?, 'local', ?, ?, ?)",
                     (user_id, email, generate_password_hash(password), now))
        conn.execute("INSERT INTO workspaces VALUES (?, ?, ?)", (ws_id, f"{name}의 작업 공간", now))
        conn.execute("INSERT INTO memberships VALUES (?, ?, 'owner')", (ws_id, user_id))
        audit(conn, "signup", "ok", user_id, ws_id)
        conn.commit()
    return {"user_id": user_id, "workspace_id": ws_id}


def authenticate(project_root: Path, email: str, password: str) -> str | None:
    """맞으면 user_id, 아니면 None. 어느 쪽이 틀렸는지 구분하지 않는다."""
    from werkzeug.security import check_password_hash
    email = normalize_email(email)
    with contextlib.closing(connect(project_root)) as conn:
        row = conn.execute("SELECT user_id, password_hash FROM auth_identities WHERE provider = 'local' AND subject = ?",
                           (email,)).fetchone()
        ok = bool(row and row["password_hash"] and check_password_hash(row["password_hash"], password or ""))
        audit(conn, "login", "ok" if ok else "failed", row["user_id"] if ok else None)
        conn.commit()
    return row["user_id"] if ok else None


def get_user(project_root: Path, user_id: str | None) -> dict | None:
    if not user_id:
        return None
    with contextlib.closing(connect(project_root)) as conn:
        row = conn.execute("SELECT id, display_name, email FROM users WHERE id = ?", (user_id,)).fetchone()
    return dict(row) if row else None


def workspaces_for(project_root: Path, user_id: str) -> list:
    """사용자가 속한 공간(만든 순, ‘이 컴퓨터’는 맨 뒤)과 역할."""
    with contextlib.closing(connect(project_root)) as conn:
        rows = conn.execute("SELECT w.id, w.name, m.role FROM memberships m JOIN workspaces w ON w.id = m.workspace_id "
                            "WHERE m.user_id = ? ORDER BY w.id = ?, w.created_at", (user_id, LOCAL_WORKSPACE)).fetchall()
    return [dict(r) for r in rows]


def role_in(project_root: Path, user_id: str | None, workspace_id: str | None) -> str | None:
    if not user_id or not workspace_id:
        return None
    with contextlib.closing(connect(project_root)) as conn:
        row = conn.execute("SELECT role FROM memberships WHERE user_id = ? AND workspace_id = ?", (user_id, workspace_id)).fetchone()
    return row["role"] if row else None


def record_event(project_root: Path, action: str, outcome: str, actor: str | None = None, target: str | None = None) -> None:
    with contextlib.closing(connect(project_root)) as conn:
        audit(conn, action, outcome, actor, target)
        conn.commit()


def local_records_preview(project_root: Path) -> dict:
    """‘이 컴퓨터’ 공간에 있는 기록 수(연결 전 미리보기). 내용은 보여 주지 않는다."""
    with contextlib.closing(connect(project_root)) as conn:
        sync(project_root, conn)

        def q(sql):
            return conn.execute(sql, (LOCAL_WORKSPACE,)).fetchone()[0]
        return {"projects": q("SELECT COUNT(*) FROM projects WHERE workspace_id = ?"),
                "diagnoses": q("SELECT COUNT(*) FROM diagnosis_index d JOIN projects p ON p.id = d.project_id WHERE p.workspace_id = ?"),
                "runs": q("SELECT COUNT(*) FROM run_index r JOIN projects p ON p.id = r.project_id WHERE p.workspace_id = ?")}


def link_local_records(project_root: Path, user_id: str) -> None:
    """운영자를 ‘이 컴퓨터’ 공간의 owner로 참여시킨다. 기록 파일·ID는 그대로다(소유 관계만 추가)."""
    with contextlib.closing(connect(project_root)) as conn:
        conn.execute("INSERT INTO memberships VALUES (?, ?, 'owner') ON CONFLICT(workspace_id, user_id) DO NOTHING",
                     (LOCAL_WORKSPACE, user_id))
        audit(conn, "link_local_records", "ok", user_id, LOCAL_WORKSPACE)
        conn.commit()
