"""Vercel 배포용 영구 저장(Vercel Blob). 로컬 실행에서는 꺼져 있다(BLOB_STORE_ID·BLOB_READ_WRITE_TOKEN이 없으면 아무것도 하지 않는다).

Vercel 함수의 data/는 인스턴스마다 따로이고 사라진다. 그래서 data/에서 바뀐 파일을 묶음(tar.gz)으로 Blob에 쌓고,
인스턴스는 처음과 주기적으로 그 묶음을 받아 펼친다. 진단 작업(Sandbox)도 끝날 때 같은 방식으로 결과를 올린다.

- 묶음: sync/<환경>/d/<시각>-<난수>.tar.gz. 고쳐 쓰지 않고 새로 추가만 한다(Blob에는 조건부 쓰기가 없어 경합을 이렇게 피한다).
- 압축본: 묶음이 쌓이면 sync/<환경>/b/<마지막 묶음 이름>.tar.gz 하나로 합치고 그 이전 묶음을 지운다.
- 같은 파일이 여러 묶음에 있으면 파일 수정 시각이 가장 늦은 것이 남는다(적용 순서와 무관).
- 올리지 않는 것: detour.db(파일에서 다시 만드는 색인), *.tmp, llm_usage.jsonl.
- 지운 파일은 전파하지 않는다(다른 인스턴스에는 남는다).
"""

from __future__ import annotations

import hashlib
import io
import os
import secrets
import tarfile
import threading
import time
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath
from types import SimpleNamespace

def _root_prefix() -> str:
    """환경마다 따로 쌓는다: Preview와 Production이 같은 저장소를 써도 기록이 섞이지 않는다(VERCEL_ENV)."""
    return f"sync/{os.environ.get('VERCEL_ENV') or 'local'}/"


def _dp() -> str:
    return _root_prefix() + "d/"


def _bp() -> str:
    return _root_prefix() + "b/"


COMPACT_AFTER = 40              # 압축본 이후 묶음이 이만큼 쌓이면 합친다
COMPACT_MIN_AGE = 300           # 이보다 최근 묶음은 합치지 않는다(올리는 중인 묶음을 빠뜨리지 않게)

_lock = threading.RLock()
_state: dict = {"applied": set(), "listed_at": 0.0, "synced": {}, "outage_at": 0.0}  # synced: 받아 온 파일의 (시각, 크기) — 다시 올리지 않는다

# 저장소 장애: 사용 한도 초과로 정지(BlobStoreSuspendedError, 읽기는 HTTP 403), 서비스 불가·요청 제한 등.
# 2026-11-16 운영에서 Hobby 한도 초과로 저장소가 정지돼 새 진단 요청이 HTTP 500으로 끝났다. 감지하면 OUTAGE_HOLD초 동안
# 새 진단·수행 시작을 받지 않고 안내한다(기록은 저장소에 남아 있고, 정지가 풀리면 다시 받는다).
OUTAGE_ERRORS = ("BlobStoreSuspendedError", "BlobAccessError", "BlobServiceNotAvailable", "BlobServiceRateLimited",
                 "BlobStoreNotFoundError", "BlobCredentialsError")
OUTAGE_HOLD = 300.0


OUTAGE_ERRORS += ("ObjectStoreError", "StorageEnvMismatch")  # INFRA-01: 객체 저장소·DB 환경 불일치


def storage_mode() -> str:
    """기록 저장소: 'neon'(INFRA-01, Neon Postgres + 객체 저장소, Blob을 부르지 않음) 또는 'blob'(예전 방식)."""
    return "neon" if os.environ.get("DETOUR_STORAGE", "").strip().lower() == "neon" else "blob"


def neon_mode() -> bool:
    return storage_mode() == "neon"


def is_outage_error(e: BaseException | None) -> bool:
    """예외(또는 그 원인 사슬)에 저장소 장애가 있는가. Neon 연결 실패(psycopg의 연결·작업 오류)도 장애로 본다."""
    seen = 0
    while e is not None and seen < 5:
        if type(e).__name__ in OUTAGE_ERRORS:
            return True
        if (type(e).__module__ or "").startswith("psycopg") and type(e).__name__ in ("OperationalError", "InterfaceError"):
            return True
        e, seen = e.__cause__ or e.__context__, seen + 1
    return False


def note_error(e: BaseException) -> bool:
    """저장소 장애면 시각을 남긴다. 장애였으면 True."""
    if is_outage_error(e):
        _state["outage_at"] = time.time()
        return True
    return False


def outage() -> bool:
    """최근 OUTAGE_HOLD초 안에 저장소 장애를 봤거나, DETOUR_STORAGE_PAUSED=1로 명시적으로 멈췄는가(D-060).
    명시적 중단은 정지(Hobby 한도 초과는 30일)가 풀렸는지 운영자가 확인하기 전까지 Blob을 부르지 않고 새 진단을 받지 않는다."""
    if not enabled():
        return False
    if os.environ.get("DETOUR_STORAGE_PAUSED", "").strip().lower() in ("1", "true", "yes", "on"):
        return True
    return time.time() - _state.get("outage_at", 0.0) < OUTAGE_HOLD


PROBE_OK_FOR = 600.0


def healthy(root: Path | None = None) -> bool:
    """새 진단을 만들기 직전 확인: 장애면 False. 페이지 조회는 Blob을 거의 부르지 않아(Neon 색인) 장애를 늦게 알 수 있으므로
    작은 읽기 한 번(단순 작업, 고급 작업 아님)으로 확인하고 PROBE_OK_FOR초 기억한다. 없는 파일이면 저장소는 정상이다.
    neon 모드: Neon에 작은 읽기 한 번(Blob을 부르지 않는다)."""
    if not enabled():
        return True
    if outage():
        return False
    if time.time() - _state.get("probe_ok_at", 0.0) < PROBE_OK_FOR:
        return True
    if neon_mode():
        from . import neon_store
        try:
            neon_store.health(root or Path("."))
        except Exception as e:  # noqa: BLE001
            note_error(e)
            _state["outage_at"] = time.time()  # 모르는 오류여도 Neon에 닿지 못하면 받지 않는다
            return False
        _state["probe_ok_at"] = time.time()
        return True
    try:
        _blob().get_blob(f"{_root_prefix()}health.txt", access="private")
    except Exception as e:  # noqa: BLE001
        if note_error(e):
            return False
        if type(e).__name__ not in ("BlobNotFoundError", "FileNotFoundError"):
            return False  # 모르는 오류: 안전하게 받지 않는다(다음 요청에서 다시 확인)
    _state["probe_ok_at"] = time.time()
    return True


def enabled() -> bool:
    """클라우드 모드(Sandbox 실행 + 인스턴스 사이 기록 동기화)인가. neon 모드면 Blob 설정이 없어도 켜진다."""
    if neon_mode():
        return os.environ.get("DETOUR_CLOUD", "auto") != "off"
    # Vercel에서 저장소를 연결하면 BLOB_STORE_ID(+요청의 OIDC 토큰)가, 예전 방식이면 읽기·쓰기 토큰이 들어온다
    has_store = (os.environ.get("BLOB_STORE_ID") or os.environ.get("BLOB_READ_WRITE_TOKEN")
                 or os.environ.get("DETOUR_BLOB_DIR"))
    return bool(has_store) and os.environ.get("DETOUR_CLOUD", "auto") != "off"


# ── Neon 색인(D-060): Blob 목록 조회(고급 작업)를 대신한다 ──
# 웹 인스턴스가 올린 묶음 이름은 Neon에 바로 적는다. Sandbox가 올린 묶음은 웹이 작업 끝을 확인할 때 한 번 Blob 목록을 보고 채운다.
# 그래서 페이지 요청·POST의 동기화는 Neon만 읽고, Blob 목록은 작업 끝·하루 압축·인스턴스당 몇 시간에 한 번만 본다.
# 대기열의 원자적 기록(한도표·작업표·실행 자리)도 Neon에 둔다(INSERT ... ON CONFLICT, 조건부 DELETE).
_DB_SCHEMA = (
    "CREATE TABLE IF NOT EXISTS blob_sync_index (env TEXT NOT NULL, kind TEXT NOT NULL, name TEXT NOT NULL, added_at TEXT NOT NULL, "
    "PRIMARY KEY (env, kind, name))",
    "CREATE TABLE IF NOT EXISTS queue_kv (path TEXT PRIMARY KEY, body TEXT NOT NULL, etag TEXT NOT NULL, created_at TEXT NOT NULL)",
)
RECONCILE_EVERY = 6 * 3600   # 색인이 놓친 묶음이 있을 수 있어, 인스턴스당 이 간격에 한 번은 Blob 목록으로 맞춘다


def _db_on(kind: str) -> bool:
    """Neon(DATABASE_URL)이 있으면 쓴다. 로컬 폴더 Blob(시험)에서는 DETOUR_SYNC_INDEX·DETOUR_QUEUE_KV=db로만 켠다."""
    from . import platform_db
    if neon_mode():
        return kind == "kv"  # neon 모드: 대기열은 DB(Neon, 로컬은 SQLite). Blob 묶음 색인은 쓰지 않는다
    if not platform_db.database_url():
        return False
    if os.environ.get("DETOUR_BLOB_DIR"):
        return os.environ.get("DETOUR_SYNC_INDEX" if kind == "index" else "DETOUR_QUEUE_KV", "") in ("on", "db")
    return True


def _db(root: Path | None = None):
    from . import platform_db
    base = root or _state.get("root") or Path(".")
    conn = platform_db.account_db(base)
    key = platform_db.database_url() or f"sqlite:{platform_db.db_path(base)}"  # DATABASE_URL이 없을 때(로컬)도 표를 만든다
    if _state.get("db_ready") != key:
        for statement in _DB_SCHEMA:
            conn.execute(statement)
        conn.commit()
        _state["db_ready"] = key
    return conn


def _env() -> str:
    return os.environ.get("VERCEL_ENV") or "local"


def _index_listing(root: Path) -> tuple | None:
    import contextlib
    with contextlib.closing(_db(root)) as conn:
        rows = conn.execute("SELECT kind, name FROM blob_sync_index WHERE env = ?", (_env(),)).fetchall()
    if not rows:
        return None  # 아직 채우지 않았다: Blob 목록으로 한 번 채운다
    return sorted(r["name"] for r in rows if r["kind"] == "b"), sorted(r["name"] for r in rows if r["kind"] == "d")


def _index_add(root: Path, kind: str, names) -> None:
    import contextlib
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    with contextlib.closing(_db(root)) as conn:
        for n in names:
            conn.execute("INSERT INTO blob_sync_index (env, kind, name, added_at) VALUES (?, ?, ?, ?) ON CONFLICT DO NOTHING",
                         (_env(), kind, n, now))
        conn.commit()


def _index_remove(root: Path, kind: str, names) -> None:
    import contextlib
    with contextlib.closing(_db(root)) as conn:
        for n in names:
            conn.execute("DELETE FROM blob_sync_index WHERE env = ? AND kind = ? AND name = ?", (_env(), kind, n))
        conn.commit()


def _kv_create(pathname: str, body: bytes) -> str | None:
    import contextlib
    etag = secrets.token_hex(8)
    with contextlib.closing(_db()) as conn:
        row = conn.execute("INSERT INTO queue_kv (path, body, etag, created_at) VALUES (?, ?, ?, ?) ON CONFLICT DO NOTHING RETURNING etag",
                           (pathname, body.decode("utf-8"), etag, datetime.now(timezone.utc).isoformat(timespec="seconds"))).fetchone()
        conn.commit()
    return row["etag"] if row else None


def _kv_read(pathname: str) -> tuple | None:
    import contextlib
    with contextlib.closing(_db()) as conn:
        row = conn.execute("SELECT body, etag FROM queue_kv WHERE path = ?", (pathname,)).fetchone()
    return (row["body"].encode("utf-8"), row["etag"]) if row else None


def _kv_delete(pathname: str, etag: str) -> bool:
    import contextlib
    with contextlib.closing(_db()) as conn:
        n = conn.execute("DELETE FROM queue_kv WHERE path = ? AND etag = ?", (pathname, etag)).rowcount
        conn.commit()
    return bool(n)


def _list_ttl() -> float:
    return float(os.environ.get("DETOUR_SYNC_TTL", "60"))


def _excluded(rel: str) -> bool:
    name = rel.rsplit("/", 1)[-1]
    return name.startswith("detour.db") or name.endswith(".tmp") or name == "llm_usage.jsonl"


def snapshot(root: Path) -> dict:
    """data/ 아래 파일 → (수정 시각 ns, 크기). 요청 전후를 비교해 바뀐 파일을 찾는다."""
    base = Path(root) / "data"
    out = {}
    if not base.exists():
        return out
    for dirpath, _dirs, files in os.walk(base):
        for f in files:
            p = Path(dirpath) / f
            rel = p.relative_to(base).as_posix()
            if _excluded(rel):
                continue
            try:
                st = p.stat()
            except OSError:
                continue
            out[rel] = (st.st_mtime_ns, st.st_size)
    return out


def tar_files(root: Path, rels) -> bytes:
    base = Path(root) / "data"
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz", format=tarfile.PAX_FORMAT) as tf:
        for rel in sorted(rels):
            p = base / rel
            try:
                data = p.read_bytes()
                mtime = p.stat().st_mtime
            except OSError:
                continue
            info = tarfile.TarInfo(rel)
            info.size, info.mtime, info.mode = len(data), mtime, 0o644
            tf.addfile(info, io.BytesIO(data))
    return buf.getvalue()


def extract(root: Path, blob: bytes) -> int:
    """묶음을 data/에 펼친다. 이미 있는 파일은 묶음 쪽이 더 늦게 고쳐졌을 때만 바꾼다. 바꾼 파일 수를 돌려준다."""
    base = (Path(root) / "data").resolve()
    n = 0
    with tarfile.open(fileobj=io.BytesIO(blob), mode="r:gz") as tf:
        for m in tf:
            if not m.isfile():
                continue
            rel = PurePosixPath(m.name)
            if rel.is_absolute() or ".." in rel.parts:
                continue
            dest = base.joinpath(*rel.parts)
            try:
                if dest.exists() and dest.stat().st_mtime >= float(m.mtime):
                    continue
            except OSError:
                pass
            dest.parent.mkdir(parents=True, exist_ok=True)
            tmp = dest.with_name(dest.name + f".{secrets.token_hex(3)}.part")
            tmp.write_bytes(tf.extractfile(m).read())
            os.utime(tmp, (float(m.mtime), float(m.mtime)))
            os.replace(tmp, dest)
            mark_synced(root, dest)
            n += 1
    return n


def mark_synced(root: Path, path: Path) -> None:
    """밖에서 받아 온 파일로 표시한다. 그 뒤로 다시 고치지 않으면 push가 올리지 않는다."""
    try:
        st = Path(path).stat()
        rel = Path(path).resolve().relative_to((Path(root) / "data").resolve()).as_posix()
    except (OSError, ValueError):
        return
    _state["synced"][rel] = (st.st_mtime_ns, st.st_size)


def _blob():
    if os.environ.get("DETOUR_BLOB_DIR"):  # 로컬 폴더를 Blob 대신 쓴다(클라우드 모드를 로컬에서 시험할 때)
        return _DirBlob(Path(os.environ["DETOUR_BLOB_DIR"]))
    from vercel.blob import sync as blob

    return blob


class _DirBlob:
    """vercel.blob.sync에서 이 모듈이 쓰는 부분만 같은 모양으로(query_blobs·get_blob·put_blob·delete_blob)."""

    def __init__(self, base: Path):
        self.base = base

    def query_blobs(self, prefix: str = ""):
        from types import SimpleNamespace

        if not self.base.exists():
            return []
        return [SimpleNamespace(pathname=p.relative_to(self.base).as_posix()) for p in sorted(self.base.rglob("*"))
                if p.is_file() and p.relative_to(self.base).as_posix().startswith(prefix)]

    @staticmethod
    def _etag(path: Path) -> str:
        st = path.stat()
        return f"{st.st_mtime_ns:x}-{hashlib.sha1(path.read_bytes()).hexdigest()[:12]}"  # 프로세스가 달라도 같은 값

    def get_blob(self, pathname: str, access: str = "private"):
        from types import SimpleNamespace

        p = self.base / pathname
        if not p.exists():
            raise FileNotFoundError(pathname)
        return SimpleNamespace(body=p.read_bytes(), metadata=SimpleNamespace(etag=self._etag(p)))

    def put_blob(self, pathname: str, body: bytes, allow_overwrite: bool = True, **_kw):
        dest = self.base / pathname
        dest.parent.mkdir(parents=True, exist_ok=True)
        if not allow_overwrite:  # Blob의 '이미 있으면 실패'와 같게: 만들기 자체가 원자적이어야 한다
            fd = os.open(dest, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            with os.fdopen(fd, "wb") as f:
                f.write(body)
            return SimpleNamespace(etag=self._etag(dest))
        tmp = dest.with_name(dest.name + ".part")
        tmp.write_bytes(body)
        os.replace(tmp, dest)
        return SimpleNamespace(etag=self._etag(dest))

    def delete_blob(self, pathnames, if_match: str | None = None):
        for p in [pathnames] if isinstance(pathnames, str) else pathnames:
            path = self.base / p
            if if_match is not None:
                if not path.exists() or self._etag(path) != if_match:
                    raise _PreconditionFailed(p)
            path.unlink(missing_ok=True)


class _PreconditionFailed(Exception):
    pass


# ── 원자적 점유(진단 대기열, cloud_runner) ──
# Blob에는 '이미 있으면 실패'하는 쓰기(allow_overwrite=False)와 ETag 조건부 삭제가 있다. 여러 Vercel 인스턴스가
# 같은 자리·같은 작업을 동시에 잡지 않게 이것만 쓴다. 쓰기는 고급 작업(Hobby 월 2,000회)이라 실제 할당 때만, 삭제는 무료다.


def create_exclusive(pathname: str, body: bytes) -> str | None:
    """없을 때만 만든다. 만들었으면 ETag, 이미 있으면 None. Neon이 있으면 Neon에(Blob 고급 작업 0회, D-060)."""
    if _db_on("kv"):
        return _kv_create(pathname, body)
    blob = _blob()
    try:
        if isinstance(blob, _DirBlob):
            return blob.put_blob(pathname, body, allow_overwrite=False).etag
        return blob.put_blob(pathname, body, access="private", allow_overwrite=False,
                             content_type="application/json", cache_control_max_age=60).etag
    except FileExistsError:
        return None
    except Exception:
        if read_entry(pathname) is not None:  # 이미 있어서 거절됐다
            return None
        raise


def read_entry(pathname: str) -> tuple | None:
    """(내용, ETag) 또는 없으면 None."""
    if _db_on("kv"):
        return _kv_read(pathname)
    try:
        r = _blob().get_blob(pathname, access="private")
    except FileNotFoundError:
        return None
    except Exception as e:  # noqa: BLE001
        if type(e).__name__ == "BlobNotFoundError":
            return None
        raise
    return r.body, getattr(r.metadata, "etag", None)


def delete_if(pathname: str, etag: str | None) -> bool:
    """ETag가 같을 때만 지운다(그사이 다른 인스턴스가 다시 잡았으면 지우지 않는다). 지웠으면 True."""
    if not etag:
        return False
    if _db_on("kv"):
        return _kv_delete(pathname, etag)
    try:
        _blob().delete_blob(pathname, if_match=etag)
        return True
    except _PreconditionFailed:
        return False
    except Exception as e:  # noqa: BLE001
        if type(e).__name__ in ("BlobPreconditionFailedError", "BlobNotFoundError"):
            return False
        raise


def _name(pathname: str) -> str:
    return pathname.rsplit("/", 1)[-1].removesuffix(".tar.gz")


def _listing() -> tuple:
    """(압축본 이름들, 묶음 이름들) — 이름순(=시각순)."""
    bases, deltas = [], []
    for b in _blob().query_blobs(prefix=_root_prefix()):
        if not b.pathname.endswith(".tar.gz"):
            continue
        if b.pathname.startswith(_bp()):
            bases.append(_name(b.pathname))
        elif b.pathname.startswith(_dp()):
            deltas.append(_name(b.pathname))
    return sorted(bases), sorted(deltas)


def _get(pathname: str) -> bytes:
    body = _blob().get_blob(pathname, access="private").body
    _state["outage_at"] = 0.0  # 받아졌으면 장애가 풀린 것
    return body


def pull(root: Path, force: bool = False, blob: bool = False) -> int:
    """Blob의 새 묶음을 받아 펼친다. 확인은 DETOUR_SYNC_TTL초에 한 번(force면 바로). 펼친 파일 수.
    묶음 이름은 Neon 색인에서 읽는다(무료). Blob 목록(고급 작업)은 blob=True(Sandbox 작업 끝 확인)·색인이 비었을 때·
    인스턴스당 RECONCILE_EVERY초에 한 번만 본다(D-060). 저장소가 멈춰 있으면 아무것도 부르지 않는다."""
    if not enabled() or outage():  # 장애·명시적 중단 중에는 Blob을 부르지 않는다
        return 0
    if neon_mode():
        return _neon_pull(root, force=force)
    with _lock:
        if not force and time.time() - _state["listed_at"] < _list_ttl():
            return 0
        listing = None
        stale = time.time() - _state.get("blob_listed_at", 0.0) > RECONCILE_EVERY
        if _db_on("index") and not blob and not stale:
            try:
                listing = _index_listing(root)
            except Exception:  # noqa: BLE001 — 색인을 못 읽으면 Blob 목록으로
                listing = None
        try:
            if listing is None:
                listing = _listing()
                _state["blob_listed_at"] = time.time()
                if _db_on("index"):
                    try:
                        _index_add(root, "b", listing[0])
                        _index_add(root, "d", listing[1])
                        _index_add(root, "s", ["seeded"])  # 비어 있어도 '확인함'을 남겨 다시 목록을 보지 않게
                    except Exception:  # noqa: BLE001
                        pass
        except Exception as e:
            note_error(e)
            raise
        bases, deltas = listing
        _state["listed_at"] = time.time()
        n = 0
        marker = bases[-1] if bases else ""
        if marker and ("b:" + marker) not in _state["applied"]:
            n += extract(root, _get(f"{_bp()}{marker}.tar.gz"))
            _state["applied"].add("b:" + marker)
        for d in deltas:
            if d <= marker or d in _state["applied"]:
                continue
            n += extract(root, _get(f"{_dp()}{d}.tar.gz"))
            _state["applied"].add(d)
        return n


def new_delta_name() -> str:
    return datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%f") + "-" + secrets.token_hex(3)


def push(root: Path, before: dict) -> str | None:
    """before(snapshot) 이후 바뀐 파일을 묶음 하나로 올린다. 올린 묶음 이름(없으면 None)."""
    if not enabled() or outage():
        return None
    if neon_mode():
        from . import neon_store
        _state["root"] = root
        try:
            written = neon_store.push(root, before)
        except Exception as e:
            note_error(e)
            raise
        return f"neon:{len(written)}" if written else None
    after = snapshot(root)
    synced = _state["synced"]
    changed = [rel for rel, sig in after.items() if before.get(rel) != sig and synced.get(rel) != sig]
    if not changed:
        return None
    with _lock:
        name = new_delta_name()
        _blob().put_blob(f"{_dp()}{name}.tar.gz", tar_files(root, changed), access="private",
                         content_type="application/gzip")
        _state["applied"].add(name)
        _state["outage_at"] = 0.0
    if _db_on("index"):
        try:
            _index_add(root, "d", [name])
        except Exception:  # noqa: BLE001 — 색인이 놓친 묶음은 다음 Blob 목록 확인 때 채워진다
            pass
    # 압축은 하루 한 번 Cron에서만(compact). 예전에는 올릴 때마다 Blob 목록을 한 번 더 봤다(D-060)
    return name


def _neon_pull(root: Path, force: bool = False, once: bool = False) -> int:
    from . import neon_store
    _state["root"] = root
    try:
        return neon_store.pull(root, force=force, once=once, ttl=_neon_ttl())
    except Exception as e:
        note_error(e)
        raise


def _neon_ttl() -> float:
    return float(os.environ.get("DETOUR_NEON_SYNC_TTL", "60"))


def pull_page(root: Path, own_records: bool) -> int:
    """페이지 조회(GET) 때: 자기 기록이 있을 수 있는 방문자는 TTL마다, 크롤러·첫 방문자는 인스턴스가 처음 뜰 때 한 번만.
    neon 모드에서만 나눈다(blob 모드는 예전 그대로 pull)."""
    if not enabled() or outage():
        return 0
    if neon_mode():
        return _neon_pull(root, once=not own_records)
    return pull(root)


MISS_GAP = 30.0


def pull_missing(root: Path) -> int:
    """찾는 진단이 이 인스턴스에 없을 때(neon 모드): 바로 받되 MISS_GAP초에 한 번까지(없는 주소를 반복해 불러도 DB를 두드리지 않게)."""
    if not neon_mode() or not enabled() or outage():
        return 0
    from . import neon_store
    if time.time() - neon_store._state["pulled_at"] < MISS_GAP:
        return 0
    return _neon_pull(root, force=True)


def ensure(root: Path, prefixes) -> int:
    """화면을 열기 전에 그 실행의 큰 기록·스크린샷을 받아 둔다(neon 모드). 그 밖에는 아무것도 하지 않는다."""
    if not neon_mode() or not enabled():
        return 0
    from . import neon_store
    try:
        return neon_store.ensure(root, prefixes)
    except Exception as e:
        note_error(e)
        raise


def ensure_run(root: Path, path_run_id: str | None) -> int:
    if not path_run_id:
        return 0
    return ensure(root, [f"path_runs/{path_run_id}/", f"judgements/{path_run_id}/", f"friction_analysis/{path_run_id}/"])


def ensure_observation(root: Path, run_id: str | None) -> int:
    if not run_id:
        return 0
    return ensure(root, [f"runs/{run_id}/", f"task_candidates/{run_id}/", f"task_specs/{run_id}/"])


def ensure_diag(root: Path, diag: dict | None) -> int:
    """진단 하나의 관찰·과제 실행 기록 전부."""
    if not diag or not neon_mode():
        return 0
    n = ensure_observation(root, diag.get("observation_run_id"))
    for t in diag.get("tasks") or []:
        if isinstance(t, dict) and t.get("path_run_id"):
            n += ensure_run(root, t["path_run_id"])
    return n


def compact(root: Path) -> bool:
    """압축본 이후 묶음이 COMPACT_AFTER개를 넘으면, 충분히 오래된 묶음까지를 압축본 하나로 합친다."""
    if neon_mode():
        return False  # neon 모드에는 묶음이 없다
    with _lock:
        bases, deltas = _listing()
        marker = bases[-1] if bases else ""
        pending = [d for d in deltas if d > marker]
        if len(pending) <= COMPACT_AFTER:
            return False
        cutoff = datetime.fromtimestamp(time.time() - COMPACT_MIN_AGE, timezone.utc).strftime("%Y%m%dT%H%M%S%f")
        old = [d for d in pending if d < cutoff]
        if not old:
            return False
        _state["listed_at"] = 0.0
        pull(root, force=True)  # 합치기 전에 전부 받아 둔다
        new_marker = old[-1]
        _blob().put_blob(f"{_bp()}{new_marker}.tar.gz", tar_files(root, snapshot(root).keys()), access="private",
                         content_type="application/gzip")
        _state["applied"].add("b:" + new_marker)
        stale = [f"{_dp()}{d}.tar.gz" for d in deltas if d <= new_marker]
        stale += [f"{_bp()}{b}.tar.gz" for b in bases if b < new_marker]
        if _db_on("index"):  # 색인을 먼저 고친다: 다른 인스턴스가 지워질 묶음을 받으러 가지 않게
            try:
                _index_add(root, "b", [new_marker])
                _index_remove(root, "d", [d for d in deltas if d <= new_marker])
                _index_remove(root, "b", [b for b in bases if b < new_marker])
            except Exception:  # noqa: BLE001
                pass
        for i in range(0, len(stale), 100):
            _blob().delete_blob(stale[i:i + 100])
        return True
