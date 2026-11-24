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
import os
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
    (3, "PLAT-01b: invitations; login attempt index", """
        CREATE TABLE invitations (
            id TEXT PRIMARY KEY, workspace_id TEXT NOT NULL REFERENCES workspaces(id), email TEXT NOT NULL,
            role TEXT NOT NULL CHECK (role IN ('admin', 'editor', 'viewer')), token_hash TEXT NOT NULL UNIQUE,
            created_by TEXT NOT NULL REFERENCES users(id), created_at TEXT NOT NULL, expires_at TEXT NOT NULL,
            accepted_at TEXT, accepted_by TEXT, revoked_at TEXT);
        CREATE INDEX invitations_workspace ON invitations(workspace_id);
        CREATE INDEX audit_events_action ON audit_events(action, target, at);
    """),
    (4, "PLAT-03/04: project category, institutions, site catalog, project-site links", """
        ALTER TABLE projects ADD COLUMN category TEXT NOT NULL DEFAULT 'uncategorized';
        CREATE TABLE institutions (
            id TEXT PRIMARY KEY, name TEXT NOT NULL, kind TEXT, status TEXT NOT NULL DEFAULT 'pending'
                CHECK (status IN ('pending', 'approved', 'rejected')),
            created_by TEXT, created_at TEXT NOT NULL);
        CREATE TABLE sites (
            id TEXT PRIMARY KEY, name TEXT NOT NULL, category TEXT NOT NULL, institution_id TEXT REFERENCES institutions(id),
            status TEXT NOT NULL CHECK (status IN ('pending', 'approved', 'rejected')), note TEXT,
            created_by TEXT, created_at TEXT NOT NULL, reviewed_by TEXT, reviewed_at TEXT, review_note TEXT);
        CREATE TABLE site_origins (
            site_id TEXT NOT NULL REFERENCES sites(id), origin TEXT NOT NULL, path_prefix TEXT NOT NULL DEFAULT '',
            PRIMARY KEY (site_id, origin, path_prefix));
        CREATE INDEX site_origins_origin ON site_origins(origin);
        CREATE TABLE project_site_links (
            project_id TEXT PRIMARY KEY REFERENCES projects(id), site_id TEXT NOT NULL REFERENCES sites(id),
            linked_by TEXT, linked_at TEXT NOT NULL);
        CREATE TABLE project_site_history (
            id INTEGER PRIMARY KEY AUTOINCREMENT, project_id TEXT NOT NULL, site_id TEXT, action TEXT NOT NULL,
            actor TEXT, at TEXT NOT NULL);
    """),
    (5, "PLAT-06/10: contributions, purpose consents, lineage", """
        CREATE TABLE contributions (
            id TEXT PRIMARY KEY, workspace_id TEXT NOT NULL REFERENCES workspaces(id), source_run_id TEXT NOT NULL,
            target_kind TEXT NOT NULL CHECK (target_kind IN ('site', 'group')), target_id TEXT NOT NULL, site_id TEXT REFERENCES sites(id),
            include_steps INTEGER NOT NULL DEFAULT 1,
            status TEXT NOT NULL CHECK (status IN ('draft', 'owner_pending', 'review_pending', 'approved', 'changes_requested', 'rejected', 'withdrawn')),
            payload_json TEXT NOT NULL, removed_json TEXT, policy_version TEXT NOT NULL,
            created_by TEXT NOT NULL, created_at TEXT NOT NULL, owner_approved_by TEXT, owner_approved_at TEXT,
            reviewed_by TEXT, reviewed_at TEXT, review_note TEXT, withdrawn_by TEXT, withdrawn_at TEXT);
        CREATE INDEX contributions_workspace ON contributions(workspace_id, created_at);
        CREATE INDEX contributions_site ON contributions(site_id, status);
        CREATE TABLE consent_grants (
            contribution_id TEXT NOT NULL REFERENCES contributions(id), purpose TEXT NOT NULL, policy_version TEXT NOT NULL,
            granted_by TEXT NOT NULL, granted_at TEXT NOT NULL, withdrawn_at TEXT, PRIMARY KEY (contribution_id, purpose));
        CREATE TABLE lineage_edges (
            source_ref TEXT NOT NULL, derived_ref TEXT NOT NULL, purpose TEXT NOT NULL, at TEXT NOT NULL,
            PRIMARY KEY (source_ref, derived_ref, purpose));
    """),
    (6, "PLAT-05/07: research groups, members, invites, shared reviews", """
        CREATE TABLE research_groups (
            id TEXT PRIMARY KEY, name TEXT NOT NULL, purpose TEXT NOT NULL, created_by TEXT NOT NULL REFERENCES users(id),
            created_at TEXT NOT NULL, starts_on TEXT NOT NULL, ends_on TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'open' CHECK (status IN ('open', 'closed')), data_purposes TEXT NOT NULL, condition_note TEXT);
        CREATE TABLE research_group_sites (group_id TEXT NOT NULL REFERENCES research_groups(id), site_id TEXT NOT NULL REFERENCES sites(id),
            PRIMARY KEY (group_id, site_id));
        CREATE TABLE research_members (
            group_id TEXT NOT NULL REFERENCES research_groups(id), user_id TEXT NOT NULL REFERENCES users(id),
            role TEXT NOT NULL CHECK (role IN ('coordinator', 'reviewer', 'member')), joined_at TEXT NOT NULL,
            PRIMARY KEY (group_id, user_id));
        CREATE TABLE group_invites (
            id TEXT PRIMARY KEY, group_id TEXT NOT NULL REFERENCES research_groups(id), role TEXT NOT NULL CHECK (role IN ('reviewer', 'member')),
            token_hash TEXT NOT NULL UNIQUE, created_by TEXT NOT NULL, created_at TEXT NOT NULL, expires_at TEXT NOT NULL,
            used_at TEXT, used_by TEXT, revoked_at TEXT);
        CREATE TABLE shared_reviews (
            id INTEGER PRIMARY KEY AUTOINCREMENT, contribution_id TEXT NOT NULL REFERENCES contributions(id),
            group_id TEXT NOT NULL REFERENCES research_groups(id), reviewer_id TEXT NOT NULL REFERENCES users(id),
            choice TEXT NOT NULL CHECK (choice IN ('agree', 'disagree', 'unsure')), reason TEXT, created_at TEXT NOT NULL);
        CREATE INDEX shared_reviews_contribution ON shared_reviews(contribution_id);
    """),
    # projects는 인스턴스마다 다시 만드는 색인이라, 사람이 고른 분류는 따로 둔다(D-073). 운영에서는 계정 저장소(Neon)에 같은 표가 있다
    (7, "D-073/D-075: project category and display name move out of the rebuilt index", """
        CREATE TABLE project_settings (project_id TEXT PRIMARY KEY, category TEXT, name TEXT, set_by TEXT, set_at TEXT NOT NULL);
        INSERT INTO project_settings (project_id, category, set_at)
            SELECT id, category, created_at FROM projects WHERE category != 'uncategorized';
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


# ── 계정 저장소(D-046) ──
# Vercel에서는 SQLite(data/detour.db)가 인스턴스마다 다시 만들어진다(파일에서 다시 세는 색인). 계정·인증·공간·구성원·초대·
# 로그인 시도 기록은 다시 셀 원본이 없으므로, DATABASE_URL(Vercel에 연결한 Neon Postgres)이 있으면 그곳에 둔다.
# 같은 SQL을 쓴다(? 자리표시자만 바꾼다). DATABASE_URL이 없으면(로컬 도구) 예전처럼 SQLite.
ACCOUNT_SCHEMA = """
    CREATE TABLE IF NOT EXISTS workspaces (id TEXT PRIMARY KEY, name TEXT NOT NULL, created_at TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS users (id TEXT PRIMARY KEY, display_name TEXT NOT NULL, email TEXT, created_at TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS memberships (
        workspace_id TEXT NOT NULL, user_id TEXT NOT NULL,
        role TEXT NOT NULL CHECK (role IN ('owner', 'admin', 'editor', 'viewer')), PRIMARY KEY (workspace_id, user_id));
    CREATE TABLE IF NOT EXISTS auth_identities (
        user_id TEXT NOT NULL, provider TEXT NOT NULL, subject TEXT NOT NULL,
        password_hash TEXT, created_at TEXT NOT NULL, PRIMARY KEY (provider, subject));
    CREATE INDEX IF NOT EXISTS auth_identities_user ON auth_identities(user_id);
    CREATE TABLE IF NOT EXISTS audit_events (
        id BIGSERIAL PRIMARY KEY, at TEXT NOT NULL, actor TEXT, action TEXT NOT NULL, target TEXT, outcome TEXT NOT NULL);
    CREATE INDEX IF NOT EXISTS audit_events_login ON audit_events(action, target, at);
    CREATE TABLE IF NOT EXISTS invitations (
        id TEXT PRIMARY KEY, workspace_id TEXT NOT NULL, email TEXT NOT NULL,
        role TEXT NOT NULL CHECK (role IN ('admin', 'editor', 'viewer')), token_hash TEXT NOT NULL UNIQUE,
        created_by TEXT NOT NULL, created_at TEXT NOT NULL, expires_at TEXT NOT NULL,
        accepted_at TEXT, accepted_by TEXT, revoked_at TEXT);
    CREATE TABLE IF NOT EXISTS app_settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
    -- 사이트 카탈로그·데이터 제공·공동 연구·프로젝트 분류(D-073). 다시 셀 원본 파일이 없는 사용자 데이터라 계정 저장소에 둔다.
    -- 열 순서는 SQLite 마이그레이션 4~7과 같다(위치로 넣는 INSERT가 있다)
    CREATE TABLE IF NOT EXISTS institutions (
        id TEXT PRIMARY KEY, name TEXT NOT NULL, kind TEXT, status TEXT NOT NULL DEFAULT 'pending'
            CHECK (status IN ('pending', 'approved', 'rejected')),
        created_by TEXT, created_at TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS sites (
        id TEXT PRIMARY KEY, name TEXT NOT NULL, category TEXT NOT NULL, institution_id TEXT,
        status TEXT NOT NULL CHECK (status IN ('pending', 'approved', 'rejected')), note TEXT,
        created_by TEXT, created_at TEXT NOT NULL, reviewed_by TEXT, reviewed_at TEXT, review_note TEXT);
    CREATE TABLE IF NOT EXISTS site_origins (
        site_id TEXT NOT NULL, origin TEXT NOT NULL, path_prefix TEXT NOT NULL DEFAULT '', PRIMARY KEY (site_id, origin, path_prefix));
    CREATE INDEX IF NOT EXISTS site_origins_origin ON site_origins(origin);
    CREATE TABLE IF NOT EXISTS project_site_links (
        project_id TEXT PRIMARY KEY, site_id TEXT NOT NULL, linked_by TEXT, linked_at TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS project_site_history (
        id BIGSERIAL PRIMARY KEY, project_id TEXT NOT NULL, site_id TEXT, action TEXT NOT NULL, actor TEXT, at TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS project_settings (project_id TEXT PRIMARY KEY, category TEXT, name TEXT, set_by TEXT, set_at TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS contributions (
        id TEXT PRIMARY KEY, workspace_id TEXT NOT NULL, source_run_id TEXT NOT NULL,
        target_kind TEXT NOT NULL CHECK (target_kind IN ('site', 'group')), target_id TEXT NOT NULL, site_id TEXT,
        include_steps INTEGER NOT NULL DEFAULT 1,
        status TEXT NOT NULL CHECK (status IN ('draft', 'owner_pending', 'review_pending', 'approved', 'changes_requested', 'rejected', 'withdrawn')),
        payload_json TEXT NOT NULL, removed_json TEXT, policy_version TEXT NOT NULL,
        created_by TEXT NOT NULL, created_at TEXT NOT NULL, owner_approved_by TEXT, owner_approved_at TEXT,
        reviewed_by TEXT, reviewed_at TEXT, review_note TEXT, withdrawn_by TEXT, withdrawn_at TEXT);
    CREATE INDEX IF NOT EXISTS contributions_workspace ON contributions(workspace_id, created_at);
    CREATE INDEX IF NOT EXISTS contributions_site ON contributions(site_id, status);
    CREATE TABLE IF NOT EXISTS consent_grants (
        contribution_id TEXT NOT NULL, purpose TEXT NOT NULL, policy_version TEXT NOT NULL,
        granted_by TEXT NOT NULL, granted_at TEXT NOT NULL, withdrawn_at TEXT, PRIMARY KEY (contribution_id, purpose));
    CREATE TABLE IF NOT EXISTS lineage_edges (
        source_ref TEXT NOT NULL, derived_ref TEXT NOT NULL, purpose TEXT NOT NULL, at TEXT NOT NULL,
        PRIMARY KEY (source_ref, derived_ref, purpose));
    CREATE TABLE IF NOT EXISTS research_groups (
        id TEXT PRIMARY KEY, name TEXT NOT NULL, purpose TEXT NOT NULL, created_by TEXT NOT NULL,
        created_at TEXT NOT NULL, starts_on TEXT NOT NULL, ends_on TEXT NOT NULL,
        status TEXT NOT NULL DEFAULT 'open' CHECK (status IN ('open', 'closed')), data_purposes TEXT NOT NULL, condition_note TEXT);
    CREATE TABLE IF NOT EXISTS research_group_sites (group_id TEXT NOT NULL, site_id TEXT NOT NULL, PRIMARY KEY (group_id, site_id));
    CREATE TABLE IF NOT EXISTS research_members (
        group_id TEXT NOT NULL, user_id TEXT NOT NULL,
        role TEXT NOT NULL CHECK (role IN ('coordinator', 'reviewer', 'member')), joined_at TEXT NOT NULL, PRIMARY KEY (group_id, user_id));
    CREATE TABLE IF NOT EXISTS group_invites (
        id TEXT PRIMARY KEY, group_id TEXT NOT NULL, role TEXT NOT NULL CHECK (role IN ('reviewer', 'member')),
        token_hash TEXT NOT NULL UNIQUE, created_by TEXT NOT NULL, created_at TEXT NOT NULL, expires_at TEXT NOT NULL,
        used_at TEXT, used_by TEXT, revoked_at TEXT);
    CREATE TABLE IF NOT EXISTS shared_reviews (
        id BIGSERIAL PRIMARY KEY, contribution_id TEXT NOT NULL, group_id TEXT NOT NULL, reviewer_id TEXT NOT NULL,
        choice TEXT NOT NULL CHECK (choice IN ('agree', 'disagree', 'unsure')), reason TEXT, created_at TEXT NOT NULL);
    CREATE INDEX IF NOT EXISTS shared_reviews_contribution ON shared_reviews(contribution_id)
"""
_pg_ready: set = set()


def database_url() -> str | None:
    """Production·로컬: DATABASE_URL(Neon). Preview: DETOUR_DATABASE_URL(Preview 전용 브랜치)만 쓴다(INFRA-01 §8).
    Vercel의 Neon 연동 변수(DATABASE_URL 등)는 Preview와 Production이 같은 값(운영 DB)을 가리키므로, Preview가 운영 계정·기록에
    쓰지 않도록 Preview에서는 읽지 않는다. Preview 전용 값이 없으면 None(인스턴스마다의 SQLite)."""
    if os.environ.get("VERCEL_ENV") == "preview":
        return os.environ.get("DETOUR_DATABASE_URL") or None
    return os.environ.get("DETOUR_DATABASE_URL") or os.environ.get("DATABASE_URL") or os.environ.get("POSTGRES_URL") or None


class _PgRow(dict):
    """sqlite3.Row처럼 이름과 순번 둘 다로 읽는다."""

    def __getitem__(self, key):
        return list(self.values())[key] if isinstance(key, int) else super().__getitem__(key)


def _pg_row_factory(cursor):
    names = [c.name for c in cursor.description or []]
    return lambda values: _PgRow(zip(names, values))


class _PgConn:
    """계정 함수가 쓰는 sqlite3.Connection 부분(execute·commit·close)만 같은 모양으로."""

    def __init__(self, url: str):
        import psycopg

        self._c = psycopg.connect(url, connect_timeout=10, row_factory=_pg_row_factory)
        if url not in _pg_ready:
            for statement in [s for s in ACCOUNT_SCHEMA.split(";") if s.strip()]:
                self._c.execute(statement)
            self._c.commit()
            _pg_ready.add(url)

    def execute(self, sql: str, params=()):
        return self._c.execute(sql.replace("?", "%s"), tuple(params))

    def commit(self) -> None:
        self._c.commit()

    def close(self) -> None:
        self._c.close()


def account_db(project_root: Path):
    """계정 데이터를 읽고 쓰는 연결. contextlib.closing과 함께 쓴다."""
    url = database_url()
    return _PgConn(url) if url else connect(project_root)


def app_secret(project_root: Path) -> str | None:
    """여러 인스턴스가 함께 쓰는 세션 서명 키(계정 저장소에 한 번 만든다). 계정 저장소가 Postgres가 아니면 None."""
    if not database_url():
        return None
    with contextlib.closing(account_db(project_root)) as conn:
        conn.execute("INSERT INTO app_settings (key, value) VALUES ('session_secret', ?) ON CONFLICT (key) DO NOTHING",
                     (secrets.token_urlsafe(48),))
        conn.commit()
        return conn.execute("SELECT value FROM app_settings WHERE key = 'session_secret'").fetchone()[0]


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
    # 이 SQLite에 없는 공간에도 색인용 행을 둔다: 비로그인 방문자의 익명 공간(access.guest_workspace), 그리고
    # 계정이 Postgres에 있을 때의 계정 공간(D-046 — 진짜 공간 행은 Postgres에, 여기는 다시 세는 색인뿐이다)
    if workspace_id.startswith("ws_guest_") or (workspace_id != LOCAL_WORKSPACE and database_url()):
        conn.execute("INSERT INTO workspaces (id, name, created_at) VALUES (?, ?, ?) ON CONFLICT(id) DO NOTHING",
                     (workspace_id, "익명 방문자" if workspace_id.startswith("ws_guest_") else "계정 공간(색인)", _now()))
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
        deleted_runs = set()
        known_d = {r["diagnosis_id"]: r["source_mtime"] for r in conn.execute("SELECT diagnosis_id, source_mtime FROM diagnosis_index")}
        for d in sorted((root / "data" / "diagnoses").glob("*/diagnosis.json")):
            diag = _read_json(d)
            if not diag or not diag.get("diagnosis_id"):
                continue
            if diag.get("deleted_at"):  # 소유자가 지운 진단(D-075): 색인에서 빼고 그 실행도 프로젝트에 세지 않는다
                conn.execute("DELETE FROM diagnosis_index WHERE diagnosis_id = ?", (diag["diagnosis_id"],))
                for t in diag.get("tasks") or []:
                    if isinstance(t, dict) and t.get("path_run_id"):
                        deleted_runs.add(t["path_run_id"])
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
            if run_id in deleted_runs:
                conn.execute("DELETE FROM run_index WHERE path_run_id = ?", (run_id,))
                continue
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


def project_settings(project_root: Path, project_ids: list) -> dict:
    """사람이 고른 프로젝트 분류·표시 이름(D-073, D-075). 색인(projects)은 인스턴스마다 다시 만들어지므로 계정 저장소에서 읽는다.
    project_id → {"category", "name"}(정하지 않은 값은 None)."""
    ids = [i for i in project_ids if i]
    if not ids:
        return {}
    with contextlib.closing(account_db(project_root)) as conn:
        rows = conn.execute("SELECT project_id, category, name FROM project_settings WHERE project_id IN (%s)" % ",".join("?" * len(ids)),
                            ids).fetchall()
    return {r["project_id"]: {"category": r["category"], "name": r["name"]} for r in rows}


def save_project_setting(project_root: Path, project_id: str, actor: str | None, **values) -> None:
    """category 또는 name 하나를 저장한다(다른 값은 그대로). name=None이면 원래 이름(주소)으로 돌아간다."""
    (key, value), = values.items()
    if key not in ("category", "name"):
        raise ValueError(key)
    with contextlib.closing(account_db(project_root)) as conn:
        conn.execute(f"INSERT INTO project_settings (project_id, {key}, set_by, set_at) VALUES (?, ?, ?, ?) "
                     f"ON CONFLICT(project_id) DO UPDATE SET {key} = excluded.{key}, set_by = excluded.set_by, set_at = excluded.set_at",
                     (project_id, value, actor, _now()))
        audit(conn, f"set_project_{key}", "ok", actor, f"{project_id}:{value or ''}"[:200])
        conn.commit()


def list_projects(project_root: Path, workspace_id: str = LOCAL_WORKSPACE) -> list:
    with contextlib.closing(connect(project_root)) as conn:
        sync(project_root, conn)
        out = []
        for p in conn.execute("SELECT * FROM projects WHERE workspace_id = ?", (workspace_id,)):
            diags = conn.execute("SELECT * FROM diagnosis_index WHERE project_id = ? ORDER BY created_at DESC", (p["id"],)).fetchall()
            runs = conn.execute("SELECT COUNT(*) AS n, SUM(mock) AS m, MAX(started_at) AS last FROM run_index WHERE project_id = ?",
                                (p["id"],)).fetchone()
            if not diags and not runs["n"]:  # 진단을 모두 지운 사이트(D-075)
                continue
            last_diag = diags[0] if diags else None
            out.append({
                "id": p["id"], "name": p["name"], "origin": p["origin"], "category": p["category"],
                "diagnoses": len(diags), "runs": runs["n"], "mock_only": bool(runs["n"]) and runs["m"] == runs["n"],
                "last_activity": max(filter(None, [last_diag["created_at"] if last_diag else None, runs["last"]]), default=""),
                "last_diagnosis": ({**dict(last_diag), **_diagnosis_counts(conn, last_diag["diagnosis_id"])} if last_diag else None),
            })
    chosen = project_settings(project_root, [p["id"] for p in out])
    for p in out:
        mine = chosen.get(p["id"]) or {}
        p["category"] = mine.get("category") or "uncategorized"
        p["host_name"], p["name"] = p["name"], mine.get("name") or p["name"]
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
    mine = project_settings(project_root, [p["id"]]).get(p["id"]) or {}
    return {"id": p["id"], "name": mine.get("name") or p["name"], "host_name": p["name"], "origin": p["origin"],
            "host": urlparse(p["origin"]).netloc,
            "category": mine.get("category") or "uncategorized", "workspace_id": p["workspace_id"],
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
    with contextlib.closing(account_db(project_root)) as conn:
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


LOGIN_WINDOW_MIN, LOGIN_MAX_FAILS = 15, 5


class LoginLocked(AuthError):
    pass


def authenticate(project_root: Path, email: str, password: str) -> str | None:
    """맞으면 user_id, 아니면 None. 어느 쪽이 틀렸는지 구분하지 않는다.
    같은 이메일로 15분 안에 5번 틀리면 15분 동안 잠근다(맞는 비밀번호여도). 감사 기록의 target은 이메일 해시다."""
    from datetime import timedelta
    from werkzeug.security import check_password_hash
    email = normalize_email(email)
    key = "email:" + hashlib.sha256(email.encode("utf-8")).hexdigest()[:16]
    since = (datetime.now(timezone.utc) - timedelta(minutes=LOGIN_WINDOW_MIN)).isoformat(timespec="seconds")
    with contextlib.closing(account_db(project_root)) as conn:
        fails = conn.execute("SELECT COUNT(*) FROM audit_events WHERE action = 'login' AND outcome = 'failed' AND target = ? AND at >= ?",
                             (key, since)).fetchone()[0]
        if fails >= LOGIN_MAX_FAILS:
            audit(conn, "login", "locked", None, key)
            conn.commit()
            raise LoginLocked(f"로그인을 여러 번 실패해 {LOGIN_WINDOW_MIN}분 동안 막았습니다. 잠시 뒤 다시 시도해 주세요.")
        row = conn.execute("SELECT user_id, password_hash FROM auth_identities WHERE provider = 'local' AND subject = ?",
                           (email,)).fetchone()
        ok = bool(row and row["password_hash"] and check_password_hash(row["password_hash"], password or ""))
        audit(conn, "login", "ok" if ok else "failed", row["user_id"] if ok else None, key)
        conn.commit()
    return row["user_id"] if ok else None


def get_user(project_root: Path, user_id: str | None) -> dict | None:
    if not user_id:
        return None
    with contextlib.closing(account_db(project_root)) as conn:
        row = conn.execute("SELECT id, display_name, email, created_at FROM users WHERE id = ?", (user_id,)).fetchone()
    return dict(row) if row else None


def update_display_name(project_root: Path, user_id: str, name: str) -> None:
    name = (name or "").strip()[:40]
    if not name:
        raise AuthError("이름을 입력해 주세요.")
    with contextlib.closing(account_db(project_root)) as conn:
        conn.execute("UPDATE users SET display_name = ? WHERE id = ?", (name, user_id))
        conn.commit()


def change_password(project_root: Path, user_id: str, current: str, new: str) -> None:
    """지금 비밀번호를 확인하고 바꾼다. 틀린 시도도 감사 기록에 남긴다(값은 남기지 않음)."""
    from werkzeug.security import check_password_hash, generate_password_hash
    if len(new or "") < MIN_PASSWORD:
        raise AuthError(f"새 비밀번호는 {MIN_PASSWORD}자 이상으로 정해 주세요.")
    with contextlib.closing(account_db(project_root)) as conn:
        row = conn.execute("SELECT password_hash FROM auth_identities WHERE provider = 'local' AND user_id = ?", (user_id,)).fetchone()
        if not (row and row["password_hash"] and check_password_hash(row["password_hash"], current or "")):
            audit(conn, "change_password", "failed", user_id)
            conn.commit()
            raise AuthError("지금 비밀번호가 맞지 않습니다.")
        if check_password_hash(row["password_hash"], new):
            raise AuthError("지금과 다른 비밀번호를 정해 주세요.")
        conn.execute("UPDATE auth_identities SET password_hash = ? WHERE provider = 'local' AND user_id = ?",
                     (generate_password_hash(new), user_id))
        audit(conn, "change_password", "ok", user_id)
        conn.commit()


def workspaces_for(project_root: Path, user_id: str) -> list:
    """사용자가 속한 공간(만든 순, ‘이 컴퓨터’는 맨 뒤)과 역할."""
    with contextlib.closing(account_db(project_root)) as conn:
        rows = conn.execute("SELECT w.id, w.name, m.role FROM memberships m JOIN workspaces w ON w.id = m.workspace_id "
                            "WHERE m.user_id = ? ORDER BY w.id = ?, w.created_at", (user_id, LOCAL_WORKSPACE)).fetchall()
    return [dict(r) for r in rows]


def role_in(project_root: Path, user_id: str | None, workspace_id: str | None) -> str | None:
    if not user_id or not workspace_id:
        return None
    with contextlib.closing(account_db(project_root)) as conn:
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
    with contextlib.closing(account_db(project_root)) as conn:
        conn.execute("INSERT INTO memberships VALUES (?, ?, 'owner') ON CONFLICT(workspace_id, user_id) DO NOTHING",
                     (LOCAL_WORKSPACE, user_id))
        audit(conn, "link_local_records", "ok", user_id, LOCAL_WORKSPACE)
        conn.commit()



# ── 구성원·초대·팀 공간(PLAT-01b, D-035). 메일을 보내지 않는다: 초대 링크를 한 번만 화면에 보여 준다 ──
INVITE_DAYS = 7
MANAGE_ROLES = ("owner", "admin")
ROLE_TEXT = {"owner": "소유자", "admin": "관리자", "editor": "편집자", "viewer": "보기 전용"}


def _token_hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def members(project_root: Path, workspace_id: str) -> list:
    with contextlib.closing(account_db(project_root)) as conn:
        rows = conn.execute("SELECT u.id, u.display_name, u.email, m.role FROM memberships m JOIN users u ON u.id = m.user_id "
                            "WHERE m.workspace_id = ? ORDER BY CASE m.role WHEN 'owner' THEN 0 WHEN 'admin' THEN 1 WHEN 'editor' THEN 2 ELSE 3 END, "
                            "u.display_name", (workspace_id,)).fetchall()
    return [dict(r) for r in rows]


def pending_invites(project_root: Path, workspace_id: str) -> list:
    with contextlib.closing(account_db(project_root)) as conn:
        rows = conn.execute("SELECT id, email, role, created_at, expires_at FROM invitations WHERE workspace_id = ? "
                            "AND accepted_at IS NULL AND revoked_at IS NULL AND expires_at > ? ORDER BY created_at DESC",
                            (workspace_id, _now())).fetchall()
    return [dict(r) for r in rows]


def create_workspace(project_root: Path, user_id: str, name: str) -> str:
    name = (name or "").strip()[:60]
    if not name:
        raise AuthError("공간 이름을 입력해 주세요.")
    ws_id = _new_id("ws")
    with contextlib.closing(account_db(project_root)) as conn:
        conn.execute("INSERT INTO workspaces VALUES (?, ?, ?)", (ws_id, name, _now()))
        conn.execute("INSERT INTO memberships VALUES (?, ?, 'owner')", (ws_id, user_id))
        audit(conn, "create_workspace", "ok", user_id, ws_id)
        conn.commit()
    return ws_id


def rename_workspace(project_root: Path, actor_id: str, workspace_id: str, name: str) -> None:
    """작업 공간 이름 바꾸기(D-075): owner·admin만."""
    name = " ".join((name or "").split())[:60]
    if not name:
        raise AuthError("공간 이름을 입력해 주세요.")
    if role_in(project_root, actor_id, workspace_id) not in MANAGE_ROLES:
        raise AuthError("소유자·관리자만 공간 이름을 바꿀 수 있습니다.")
    with contextlib.closing(account_db(project_root)) as conn:
        conn.execute("UPDATE workspaces SET name = ? WHERE id = ?", (name, workspace_id))
        audit(conn, "rename_workspace", "ok", actor_id, workspace_id)
        conn.commit()


def create_invite(project_root: Path, actor_id: str, workspace_id: str, email: str, role: str) -> str:
    """초대 링크용 토큰을 돌려준다(DB에는 해시만). owner·admin만, admin은 owner를 만들 수 없다."""
    from datetime import timedelta
    actor_role = role_in(project_root, actor_id, workspace_id)
    if actor_role not in MANAGE_ROLES or workspace_id == LOCAL_WORKSPACE:
        raise PermissionError("초대할 권한이 없습니다.")
    email = normalize_email(email)
    if not EMAIL_RE.match(email):
        raise AuthError("이메일 형식을 확인해 주세요.")
    if role not in ("admin", "editor", "viewer"):
        raise AuthError("역할을 골라 주세요.")
    if any(m["email"] == email for m in members(project_root, workspace_id)):
        raise AuthError("이미 이 공간의 구성원입니다.")
    token = secrets.token_urlsafe(24)
    now = datetime.now(timezone.utc)
    with contextlib.closing(account_db(project_root)) as conn:
        conn.execute("INSERT INTO invitations (id, workspace_id, email, role, token_hash, created_by, created_at, expires_at) "
                     "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                     (_new_id("inv"), workspace_id, email, role, _token_hash(token), actor_id,
                      now.isoformat(timespec="seconds"), (now + timedelta(days=INVITE_DAYS)).isoformat(timespec="seconds")))
        audit(conn, "invite", "ok", actor_id, workspace_id)
        conn.commit()
    return token


def invite_for_token(project_root: Path, token: str) -> dict | None:
    """유효한(만료·취소·사용 전) 초대. 없으면 None."""
    if not token or len(token) > 100:
        return None
    with contextlib.closing(account_db(project_root)) as conn:
        row = conn.execute("SELECT i.*, w.name AS workspace_name FROM invitations i JOIN workspaces w ON w.id = i.workspace_id "
                           "WHERE token_hash = ? AND accepted_at IS NULL AND revoked_at IS NULL AND expires_at > ?",
                           (_token_hash(token), _now())).fetchone()
    return dict(row) if row else None


def accept_invite(project_root: Path, token: str, user_id: str) -> str:
    """초대받은 이메일과 같은 계정만 수락한다. 공간 ID를 돌려준다."""
    inv = invite_for_token(project_root, token)
    user = get_user(project_root, user_id)
    if not inv or not user:
        raise AuthError("초대가 없거나 만료됐습니다. 초대한 사람에게 새 링크를 받아 주세요.")
    if normalize_email(user["email"]) != inv["email"]:
        raise AuthError("초대받은 이메일 계정으로 로그인해야 수락할 수 있습니다.")
    with contextlib.closing(account_db(project_root)) as conn:
        conn.execute("INSERT INTO memberships VALUES (?, ?, ?) ON CONFLICT(workspace_id, user_id) DO NOTHING",
                     (inv["workspace_id"], user_id, inv["role"]))
        conn.execute("UPDATE invitations SET accepted_at = ?, accepted_by = ? WHERE id = ?", (_now(), user_id, inv["id"]))
        audit(conn, "accept_invite", "ok", user_id, inv["workspace_id"])
        conn.commit()
    return inv["workspace_id"]


def revoke_invite(project_root: Path, actor_id: str, workspace_id: str, invite_id: str) -> None:
    if role_in(project_root, actor_id, workspace_id) not in MANAGE_ROLES:
        raise PermissionError("초대를 취소할 권한이 없습니다.")
    with contextlib.closing(account_db(project_root)) as conn:
        conn.execute("UPDATE invitations SET revoked_at = ? WHERE id = ? AND workspace_id = ? AND accepted_at IS NULL",
                     (_now(), invite_id, workspace_id))
        audit(conn, "revoke_invite", "ok", actor_id, invite_id)
        conn.commit()


def _owner_count(conn, workspace_id: str) -> int:
    return conn.execute("SELECT COUNT(*) FROM memberships WHERE workspace_id = ? AND role = 'owner'", (workspace_id,)).fetchone()[0]


def set_role(project_root: Path, actor_id: str, workspace_id: str, target_id: str, role: str) -> None:
    """owner는 누구든, admin은 owner가 아닌 사람만 바꾼다. 마지막 owner는 낮출 수 없다."""
    if role not in ROLES:
        raise AuthError("역할을 골라 주세요.")
    actor, target = role_in(project_root, actor_id, workspace_id), role_in(project_root, target_id, workspace_id)
    if actor not in MANAGE_ROLES or not target:
        raise PermissionError("역할을 바꿀 권한이 없습니다.")
    if actor == "admin" and ("owner" in (target, role)):
        raise PermissionError("관리자는 소유자를 바꾸거나 만들 수 없습니다.")
    with contextlib.closing(account_db(project_root)) as conn:
        if target == "owner" and role != "owner" and _owner_count(conn, workspace_id) <= 1:
            raise AuthError("마지막 소유자는 역할을 낮출 수 없습니다. 다른 사람을 먼저 소유자로 정해 주세요.")
        conn.execute("UPDATE memberships SET role = ? WHERE workspace_id = ? AND user_id = ?", (role, workspace_id, target_id))
        audit(conn, "set_role", "ok", actor_id, f"{workspace_id}:{target_id}:{role}")
        conn.commit()


def remove_member(project_root: Path, actor_id: str, workspace_id: str, target_id: str) -> None:
    """내보내기(본인이면 나가기). 마지막 owner는 나갈 수 없다. 이 사람이 만든 기록은 공간에 남는다."""
    actor, target = role_in(project_root, actor_id, workspace_id), role_in(project_root, target_id, workspace_id)
    if not target:
        raise PermissionError("구성원이 아닙니다.")
    if actor_id != target_id and (actor not in MANAGE_ROLES or (actor == "admin" and target == "owner")):
        raise PermissionError("내보낼 권한이 없습니다.")
    with contextlib.closing(account_db(project_root)) as conn:
        if target == "owner" and _owner_count(conn, workspace_id) <= 1:
            raise AuthError("마지막 소유자는 공간을 떠날 수 없습니다.")
        conn.execute("DELETE FROM memberships WHERE workspace_id = ? AND user_id = ?", (workspace_id, target_id))
        audit(conn, "leave" if actor_id == target_id else "remove_member", "ok", actor_id, f"{workspace_id}:{target_id}")
        conn.commit()
