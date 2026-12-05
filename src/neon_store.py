"""Vercel Blob 없는 기록 저장소(INFRA-01): Neon Postgres + 객체 저장소(object_store).

진단 엔진은 그대로 data/ 아래 파일을 읽고 쓴다(모듈 간 연결은 JSON 파일, CLAUDE.md). 이 모듈은 그 파일을
웹 인스턴스(/tmp)와 Neon 사이에서 옮긴다. Blob처럼 data/ 전체를 묶어 오르내리지 않는다.

- storage_files: data/ 상대 경로 하나가 행 하나. kind
    eager  작은 JSON(진단 상태·판정·과제 후보 등). 인스턴스가 동기화할 때 바뀐 것만 받는다(seq 커서).
    lazy   큰 JSON(단계 기록·관찰 원본·마찰 분석). 그 화면을 열 때 ensure()로 그 실행의 것만 받는다.
    object 스크린샷 등 이진 파일. 본문은 객체 저장소, 행에는 크기·해시만.
- seq: storage_counter 행을 잠그고 1씩 올린다 → 커밋 순서와 seq 순서가 같아 커서가 행을 놓치지 않는다.
- 진단 상태(diagnosis.json)는 revision이 더 작은 쓰기를 거절한다(오래된 사본이 새 상태를 덮지 않게).
- Sandbox 결과: Sandbox에는 DB·저장소 자격 증명을 주지 않는다. 작업마다 1회용 토큰으로 웹에 보내고(stage_upload),
  웹이 경로·크기·해시·소유 필드를 검사한 뒤 한 번에 반영한다(commit_job).
"""

from __future__ import annotations

import contextlib
import gzip
import hashlib
import hmac
import io
import json
import logging
import os
import re
import tarfile
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

from . import object_store

log = logging.getLogger("detour.neon_store")

SCHEMA = (
    "CREATE TABLE IF NOT EXISTS storage_files (rel_path TEXT PRIMARY KEY, kind TEXT NOT NULL, body BYTEA, "
    "sha256 TEXT NOT NULL, size BIGINT NOT NULL, revision BIGINT, seq BIGINT NOT NULL, updated_at TEXT NOT NULL)",
    "CREATE INDEX IF NOT EXISTS storage_files_seq ON storage_files (seq)",
    "CREATE TABLE IF NOT EXISTS storage_counter (k TEXT PRIMARY KEY, v BIGINT NOT NULL)",
    "INSERT INTO storage_counter (k, v) VALUES ('seq', 0) ON CONFLICT (k) DO NOTHING",
    "CREATE TABLE IF NOT EXISTS job_uploads (token_hash TEXT NOT NULL, rel_path TEXT NOT NULL, body BYTEA NOT NULL, "
    "sha256 TEXT NOT NULL, size BIGINT NOT NULL, created_at TEXT NOT NULL, PRIMARY KEY (token_hash, rel_path))",
    "CREATE TABLE IF NOT EXISTS storage_usage (day TEXT NOT NULL, metric TEXT NOT NULL, value BIGINT NOT NULL, "
    "PRIMARY KEY (day, metric))",
)
# 모두 CREATE ... IF NOT EXISTS·추가만 한다(기존 표·데이터를 바꾸거나 지우지 않는다)

BINARY_EXT = {".png", ".jpg", ".jpeg", ".webp", ".gif", ".pdf", ".zip"}
LAZY_RE = re.compile(r"^(path_runs/[^/]+/steps/|runs/[^/]+/(evidence|ui_audit)\.json$|friction_analysis/)")
ENSURE_TTL = 300.0
TOPS = ("diagnoses", "runs", "task_candidates", "task_specs", "path_runs", "judgements", "friction_analysis", "task_sets")
_ID = r"[A-Za-z0-9][A-Za-z0-9_\-]{5,80}"
JOB_PATH_RE = re.compile(rf"^(?:(?P<top>{'|'.join(TOPS)})/(?P<id>{_ID})/(?P<rest>[A-Za-z0-9_\-][A-Za-z0-9_.\-/]{{0,160}})"
                         rf"|reviews/(?P<rid>{_ID})\.jsonl)$")
MAX_JOB_FILE = object_store.MAX_OBJECT
MAX_JOB_TOTAL = 150 * 1024 * 1024
MAX_JOB_FILES = 2000
# Sandbox가 보낸 진단 상태에서 그대로 받지 않는 값: 소유·공개·공유·이용 횟수·대기열은 웹만 바꾼다
PROTECTED_KEYS = ("workspace_id", "quota_owner", "share", "visibility", "job", "cloud_job", "cloud_started_day",
                  "url", "created_at", "diagnosis_id")

_lock = threading.RLock()
_state: dict = {"cursor": 0, "pulled_at": 0.0, "ready": None, "sha": {}, "ensured": {}}


class StorageConflict(RuntimeError):
    """더 새로운 진단 상태가 이미 저장돼 있어 이 쓰기를 거절했다."""


class JobRejected(ValueError):
    """Sandbox 결과 전송을 받지 않는다(토큰·경로·크기·해시가 맞지 않음). 사유는 로그에만 남긴다."""

    def __init__(self, reason: str, status: int = 400):
        super().__init__(reason)
        self.status = status


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def env_name() -> str:
    return os.environ.get("VERCEL_ENV") or "local"


def object_key(rel: str) -> str:
    """객체 이름에 환경을 붙인다(Preview와 Production이 같은 저장소를 보더라도 섞이지 않게 — 이중 안전장치)."""
    return f"{env_name()}/files/{rel}"


def classify(rel: str) -> str:
    if os.path.splitext(rel)[1].lower() in BINARY_EXT:
        return "object"
    return "lazy" if LAZY_RE.match(rel) else "eager"


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


class StorageEnvMismatch(RuntimeError):
    """이 DB는 다른 환경(예: Production) 것이다. Preview가 운영 DB에 쓰지 않도록 저장소를 쓰지 않는다."""


def _check_env(conn) -> None:
    """Postgres의 app_settings에 이 DB의 환경을 한 번 적고, 다른 환경에서 열면 거절한다(INFRA-01 §8 이중 안전장치).
    Neon 브랜치를 Production에서 복제했다면 브랜치에서 storage_env를 'preview'로 바꿔 둔다."""
    want = env_name()
    conn.execute("INSERT INTO app_settings (key, value) VALUES ('storage_env', ?) ON CONFLICT (key) DO NOTHING", (want,))
    conn.commit()
    got = conn.execute("SELECT value FROM app_settings WHERE key = 'storage_env'").fetchone()[0]
    if got != want:
        raise StorageEnvMismatch(f"DB environment is {got!r}, this deployment is {want!r}")


def _conn(root: Path):
    from . import platform_db

    conn = platform_db.account_db(root)
    key = platform_db.database_url() or str(platform_db.db_path(root))
    if _state.get("ready") != key:
        try:
            for statement in SCHEMA:
                conn.execute(statement)
            conn.commit()
            if platform_db.database_url():
                _check_env(conn)
        except Exception:
            conn.close()
            raise
        _state["ready"] = key
    return conn


def _next_seq(conn) -> int:
    return int(conn.execute("UPDATE storage_counter SET v = v + 1 WHERE k = 'seq' RETURNING v").fetchone()[0])


def _content_type(rel: str) -> str:
    return {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".webp": "image/webp",
            ".gif": "image/gif", ".pdf": "application/pdf", ".zip": "application/zip"}.get(
        os.path.splitext(rel)[1].lower(), "application/octet-stream")


def _revision(rel: str, data: bytes) -> int | None:
    if not rel.endswith("/diagnosis.json"):
        return None
    try:
        return int(json.loads(data).get("revision") or 0)
    except (ValueError, TypeError, AttributeError):
        return None


def _write_local(root: Path, rel: str, data: bytes) -> None:
    from . import cloud_store

    p = Path(root) / "data" / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(p.name + ".tmp")
    tmp.write_bytes(data)
    os.replace(tmp, p)
    cloud_store.mark_synced(root, p)  # 받아 온 파일은 다시 올리지 않는다
    _state["sha"][rel] = sha256(data)


def usage_add(root: Path, metric: str, value: int) -> None:
    """하루 사용량(바이트 등)을 더한다. 실패해도 요청은 계속한다."""
    if value <= 0:
        return
    day = datetime.now(timezone.utc).date().isoformat()
    try:
        with contextlib.closing(_conn(root)) as conn:
            conn.execute("INSERT INTO storage_usage (day, metric, value) VALUES (?, ?, ?) "
                         "ON CONFLICT (day, metric) DO UPDATE SET value = storage_usage.value + excluded.value",
                         (day, metric, int(value)))
            conn.commit()
    except Exception:  # noqa: BLE001
        log.warning("사용량을 기록하지 못함: %s", metric, exc_info=True)


# ── 올리기 ──

def write_files(root: Path, items: list, *, conn=None) -> list:
    """items: [(rel, data)] → 객체는 저장소에, 나머지는 행으로. 객체를 먼저 올려 행이 없는 객체를 가리키지 않게 한다.
    한 트랜잭션으로 행을 쓴다. revision이 더 작은 진단 상태는 거절한다(StorageConflict). 쓴 경로 목록."""
    store = object_store.get_store(root)
    rows = []
    for rel, data in items:
        kind = classify(rel)
        digest = sha256(data)
        if kind == "object":
            store.put(object_key(rel), data, _content_type(rel))
            rows.append((rel, kind, None, digest, len(data), None))
        else:
            rows.append((rel, kind, gzip.compress(data, 6), digest, len(data), _revision(rel, data)))
    if not rows:
        return []
    own = conn is None
    conn = conn or _conn(root)
    try:
        seq = _next_seq(conn)
        now = _now()
        for rel, kind, body, digest, size, rev in rows:
            cur = conn.execute(
                "INSERT INTO storage_files (rel_path, kind, body, sha256, size, revision, seq, updated_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?) ON CONFLICT (rel_path) DO UPDATE SET kind = excluded.kind, "
                "body = excluded.body, sha256 = excluded.sha256, size = excluded.size, revision = excluded.revision, "
                "seq = excluded.seq, updated_at = excluded.updated_at "
                "WHERE storage_files.revision IS NULL OR excluded.revision IS NULL OR excluded.revision >= storage_files.revision",
                (rel, kind, body, digest, size, rev, seq, now))
            if cur.rowcount == 0:
                raise StorageConflict(rel)
        if own:
            conn.commit()
    except Exception:
        if own:
            with contextlib.suppress(Exception):
                conn.execute("ROLLBACK")
        raise
    finally:
        if own:
            conn.close()
    for rel, _k, _b, digest, _s, _r in rows:
        _state["sha"][rel] = digest
    usage_add(root, "bytes_in", sum(r[4] for r in rows))
    return [r[0] for r in rows]


def push(root: Path, before: dict) -> list | None:
    """요청 전(before) 이후 바뀐 data/ 파일을 올린다. 올린 경로(없으면 None)."""
    from . import cloud_store

    after = cloud_store.snapshot(root)
    synced = cloud_store._state["synced"]
    changed = {rel for rel, sig in after.items() if before.get(rel) != sig and synced.get(rel) != sig}
    changed |= {rel for rel in _state.setdefault("unsaved", set()) if rel in after}  # 앞서 저장하지 못한 것도 다시
    if not changed:
        return None
    base = Path(root) / "data"
    items = []
    for rel in sorted(changed):
        try:
            items.append((rel, (base / rel).read_bytes()))
        except OSError:
            continue
    with _lock:
        try:
            written = write_files(root, items)
        except StorageConflict:
            raise
        except Exception:
            _state["unsaved"] |= {rel for rel, _d in items}  # 다음에 저장이 될 때 함께 올린다(이 인스턴스가 살아 있는 동안)
            raise
        _state["unsaved"] -= set(written)
    for rel in written:
        cloud_store.mark_synced(root, base / rel)
    return written or None


# ── 받기 ──

def pull(root: Path, force: bool = False, once: bool = False, ttl: float = 60.0) -> int:
    """다른 인스턴스·작업이 바꾼 작은 JSON(eager)만 받는다. 받은 파일 수.
    force: 바로. once: 이 인스턴스가 아직 한 번도 받지 않았을 때만(크롤러·첫 방문자). 그 밖에는 ttl초에 한 번."""
    with _lock:
        if once and _state["pulled_at"]:
            return 0
        if not force and not once and time.time() - _state["pulled_at"] < ttl:
            return 0
        n, size = 0, 0
        with contextlib.closing(_conn(root)) as conn:
            rows = conn.execute("SELECT rel_path, body, sha256, seq FROM storage_files WHERE kind = 'eager' AND seq > ? "
                                "ORDER BY seq", (int(_state["cursor"]),)).fetchall()
        for r in rows:
            rel, digest = r["rel_path"], r["sha256"]
            _state["cursor"] = max(_state["cursor"], int(r["seq"]))
            if _state["sha"].get(rel) == digest or not _safe_rel(rel):
                continue
            data = gzip.decompress(bytes(r["body"]))
            size += len(r["body"])
            _write_local(root, rel, data)
            n += 1
        _state["pulled_at"] = time.time()
    usage_add(root, "bytes_out_db", size)
    return n


def _safe_rel(rel: str) -> bool:
    parts = rel.split("/")
    return bool(rel) and not rel.startswith("/") and "\\" not in rel and all(p not in ("", ".", "..") for p in parts)


def ensure(root: Path, prefixes, force: bool = False) -> int:
    """화면을 열기 전에: 그 실행의 큰 JSON·스크린샷을 이 인스턴스로 받는다(없거나 바뀐 것만). 받은 파일 수.
    prefix마다 ENSURE_TTL초에 한 번만 확인한다(실행 기록은 끝나면 바뀌지 않는다)."""
    got, size = 0, 0
    store = None
    for prefix in [p for p in prefixes if p]:
        if not _safe_rel(prefix.rstrip("/")):
            continue
        seen = _state["ensured"].get(prefix)
        if seen and not force and time.time() - seen < ENSURE_TTL:
            continue
        like = prefix.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
        with contextlib.closing(_conn(root)) as conn:
            rows = conn.execute("SELECT rel_path, kind, body, sha256, size FROM storage_files "
                                "WHERE kind IN ('lazy', 'object') AND rel_path LIKE ? ESCAPE '\\'", (like,)).fetchall()
        for r in rows:
            rel = r["rel_path"]
            if not _safe_rel(rel):
                continue
            local = Path(root) / "data" / rel
            if _state["sha"].get(rel) == r["sha256"] and local.exists():
                continue
            if r["kind"] == "object":
                if local.exists() and local.stat().st_size == int(r["size"]):
                    _state["sha"][rel] = r["sha256"]
                    continue
                store = store or object_store.get_store(root)
                data = store.get(object_key(rel))
                if data is None:
                    log.warning("객체가 없음(행만 있음): %s", rel)
                    continue
            else:
                data = gzip.decompress(bytes(r["body"]))
            size += len(data)
            _write_local(root, rel, data)
            got += 1
        _state["ensured"][prefix] = time.time()
    usage_add(root, "bytes_out_ensure", size)
    return got


def load_record(root: Path, rel: str) -> bytes | None:
    """한 파일을 Neon에서 바로 읽는다(로컬에 없을 때 확인용)."""
    with contextlib.closing(_conn(root)) as conn:
        r = conn.execute("SELECT kind, body FROM storage_files WHERE rel_path = ?", (rel,)).fetchone()
    if not r or r["kind"] == "object":
        return None
    return gzip.decompress(bytes(r["body"]))


def health(root: Path) -> None:
    """작은 읽기 한 번. 실패하면 예외."""
    with contextlib.closing(_conn(root)) as conn:
        conn.execute("SELECT v FROM storage_counter WHERE k = 'seq'").fetchone()


# ── Sandbox 결과 받기 ──

def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def check_token(diag: dict | None, token: str, sandbox: str = "") -> str:
    """토큰이 이 진단의 지금 작업 것인지, 만료·사용되지 않았는지. 맞으면 토큰 해시."""
    job = (diag or {}).get("cloud_job") or {}
    want = job.get("token_hash")
    if not want or not token:
        raise JobRejected("no token", 401)
    got = token_hash(token)
    if not hmac.compare_digest(want, got):
        raise JobRejected("token mismatch", 401)
    if sandbox and sandbox != job.get("sandbox"):
        raise JobRejected("sandbox mismatch", 401)
    exp = job.get("token_expires_at")
    if not exp or datetime.fromisoformat(exp) < datetime.now(timezone.utc):
        raise JobRejected("token expired", 401)
    if job.get("committed_at"):
        raise JobRejected("already committed", 409)
    return got


def _job_members(blob: bytes):
    """tar.gz에서 일반 파일만 (경로, 내용). 링크·장치·절대 경로·상위 경로는 거절."""
    total = 0
    with tarfile.open(fileobj=io.BytesIO(blob), mode="r:gz") as tf:
        for m in tf.getmembers():
            if m.isdir():
                continue
            if not m.isfile():
                raise JobRejected(f"not a file: {m.name}")
            rel = m.name.removeprefix("./")
            if not JOB_PATH_RE.match(rel) or not _safe_rel(rel):
                raise JobRejected(f"bad path: {rel[:120]}")
            if m.size > MAX_JOB_FILE:
                raise JobRejected(f"file too large: {rel}", 413)
            total += m.size
            if total > MAX_JOB_TOTAL:
                raise JobRejected("upload too large", 413)
            f = tf.extractfile(m)
            yield rel, f.read() if f else b""


def stage_upload(root: Path, th: str, blob: bytes) -> int:
    """Sandbox가 보낸 묶음 하나를 임시 표(job_uploads)에 둔다. 같은 경로를 다시 보내면 바꾼다(재시도). 받은 파일 수."""
    n = 0
    with contextlib.closing(_conn(root)) as conn:
        have = conn.execute("SELECT COUNT(*), COALESCE(SUM(size), 0) FROM job_uploads WHERE token_hash = ?", (th,)).fetchone()
        count, total = int(have[0]), int(have[1])
        for rel, data in _job_members(blob):
            count += 1
            total += len(data)
            if count > MAX_JOB_FILES or total > MAX_JOB_TOTAL:
                raise JobRejected("job upload limit", 413)
            conn.execute("INSERT INTO job_uploads (token_hash, rel_path, body, sha256, size, created_at) VALUES (?, ?, ?, ?, ?, ?) "
                         "ON CONFLICT (token_hash, rel_path) DO UPDATE SET body = excluded.body, sha256 = excluded.sha256, "
                         "size = excluded.size", (th, rel, gzip.compress(data, 6), sha256(data), len(data), _now()))
            n += 1
        conn.commit()
    return n


def _allowed_ids(diag: dict, did: str) -> set:
    ids = {did}
    for k in (diag.get("observation_run_id"), (diag.get("task_set") or {}).get("set_id")):
        if k:
            ids.add(k)
    for t in diag.get("tasks") or []:
        if isinstance(t, dict) and t.get("path_run_id"):
            ids.add(t["path_run_id"])
    return ids


def merge_job_diag(current: dict, sent: dict) -> dict:
    """Sandbox가 보낸 진단 상태를 받되, 소유·공개·공유·이용 횟수·대기열 값은 웹의 것을 지킨다."""
    out = dict(sent)
    for k in PROTECTED_KEYS:
        if k in current:
            out[k] = current[k]
        else:
            out.pop(k, None)
    return out


def commit_job(root: Path, did: str, current: dict, th: str, manifest: dict) -> dict:
    """임시 표의 파일을 검사하고 한 번에 반영한다. manifest: {경로: sha256}. 반영한 진단 상태를 돌려준다.
    - 목록과 받은 파일이 정확히 같아야 하고 해시가 맞아야 한다.
    - 모든 경로가 이 진단의 ID(진단·관찰·과제 실행·과제 세트) 아래여야 한다.
    - 진단 상태의 소유·공개 값은 웹의 것을 지킨다. 반영하면 토큰을 다시 쓸 수 없다(committed_at)."""
    if not isinstance(manifest, dict) or not manifest or len(manifest) > MAX_JOB_FILES:
        raise JobRejected("bad manifest")
    with contextlib.closing(_conn(root)) as conn:
        rows = conn.execute("SELECT rel_path, body, sha256 FROM job_uploads WHERE token_hash = ?", (th,)).fetchall()
        staged = {r["rel_path"]: (bytes(r["body"]), r["sha256"]) for r in rows}
        if set(staged) != set(manifest):
            raise JobRejected(f"manifest mismatch ({len(staged)} staged, {len(manifest)} listed)")
        for rel, digest in manifest.items():
            if staged[rel][1] != digest:
                raise JobRejected(f"hash mismatch: {rel}")
        diag_rel = f"diagnoses/{did}/diagnosis.json"
        sent = current
        if diag_rel in staged:
            try:
                sent = json.loads(gzip.decompress(staged[diag_rel][0]))
            except ValueError as e:
                raise JobRejected("bad diagnosis.json") from e
            if sent.get("diagnosis_id") != did:
                raise JobRejected("diagnosis id mismatch")
        allowed = _allowed_ids(sent, did) | _allowed_ids(current, did)
        for rel in staged:
            m = JOB_PATH_RE.match(rel)
            rid = m.group("id") or m.group("rid")
            if rid not in allowed:
                raise JobRejected(f"path outside job: {rel[:120]}", 403)
        merged = merge_job_diag(current, sent)
        job = dict(merged.get("cloud_job") or {})
        job["committed_at"] = _now()
        merged["cloud_job"] = job
        merged["revision"] = max(int(sent.get("revision") or 0), int(current.get("revision") or 0)) + 1
        items = [(rel, gzip.decompress(body)) for rel, (body, _d) in staged.items() if rel != diag_rel]
        items.append((diag_rel, json.dumps(merged, ensure_ascii=False, indent=2).encode("utf-8")))
        write_files(root, items, conn=conn)
        conn.execute("DELETE FROM job_uploads WHERE token_hash = ?", (th,))
        conn.commit()
    for rel, data in items:  # 이 인스턴스에는 바로 둔다(다른 인스턴스는 pull·ensure로 받는다)
        _write_local(root, rel, data)
    log.info("작업 결과 반영: %s 파일 %d개", did, len(items))
    return merged


def result_bundle(root: Path, before: dict) -> tuple[bytes, dict]:
    """Sandbox 쪽: 작업 동안 바뀐 파일을 (tar.gz, {경로: sha256})로. 경로 규칙에 맞는 것만 넣는다."""
    from . import cloud_store

    after = cloud_store.snapshot(root)
    changed = sorted(rel for rel, sig in after.items() if before.get(rel) != sig and JOB_PATH_RE.match(rel))
    base = Path(root) / "data"
    manifest = {}
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tf:
        for rel in changed:
            data = (base / rel).read_bytes()
            manifest[rel] = sha256(data)
            info = tarfile.TarInfo(rel)
            info.size = len(data)
            info.mtime = int(time.time())
            tf.addfile(info, io.BytesIO(data))
    return buf.getvalue(), manifest


def split_bundle(blob: bytes, limit: int = 3_500_000) -> list:
    """요청 본문 한도(Vercel 4.5MB) 안에 들도록 tar.gz를 여러 개로 나눈다."""
    parts, cur, size = [], [], 0
    with tarfile.open(fileobj=io.BytesIO(blob), mode="r:gz") as tf:
        for m in tf.getmembers():
            f = tf.extractfile(m)
            data = f.read() if f else b""
            if cur and size + len(data) > limit:
                parts.append(cur)
                cur, size = [], 0
            cur.append((m.name, data))
            size += len(data)
    if cur:
        parts.append(cur)
    out = []
    for members in parts:
        buf = io.BytesIO()
        with tarfile.open(fileobj=buf, mode="w:gz") as tf:
            for name, data in members:
                info = tarfile.TarInfo(name)
                info.size = len(data)
                tf.addfile(info, io.BytesIO(data))
        out.append(buf.getvalue())
    return out


# ── 사용량(무료 한도 보호) ──

def usage_summary(root: Path, days: int = 30) -> dict:
    from datetime import timedelta

    since = (datetime.now(timezone.utc).date() - timedelta(days=days - 1)).isoformat()
    out = {"files": {}, "usage": {}, "db_bytes": None}
    with contextlib.closing(_conn(root)) as conn:
        for r in conn.execute("SELECT kind, COUNT(*) AS n, COALESCE(SUM(size), 0) AS s FROM storage_files GROUP BY kind").fetchall():
            out["files"][r["kind"]] = {"count": int(r["n"]), "bytes": int(r["s"])}
        for r in conn.execute("SELECT metric, COALESCE(SUM(value), 0) AS v FROM storage_usage WHERE day >= ? GROUP BY metric",
                              (since,)).fetchall():
            out["usage"][r["metric"]] = int(r["v"])
        try:
            out["db_bytes"] = int(conn.execute("SELECT pg_database_size(current_database())").fetchone()[0])
        except Exception:  # noqa: BLE001 — SQLite(로컬)에는 없다
            with contextlib.suppress(Exception):
                conn.execute("ROLLBACK")
    return out
