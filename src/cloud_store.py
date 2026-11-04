"""Vercel 배포용 영구 저장(Vercel Blob). 로컬 실행에서는 꺼져 있다(BLOB_STORE_ID·BLOB_READ_WRITE_TOKEN이 없으면 아무것도 하지 않는다).

Vercel 함수의 data/는 인스턴스마다 따로이고 사라진다. 그래서 data/에서 바뀐 파일을 묶음(tar.gz)으로 Blob에 쌓고,
인스턴스는 처음과 주기적으로 그 묶음을 받아 펼친다. 진단 작업(Sandbox)도 끝날 때 같은 방식으로 결과를 올린다.

- 묶음: sync/d/<시각>-<난수>.tar.gz. 고쳐 쓰지 않고 새로 추가만 한다(Blob에는 조건부 쓰기가 없어 경합을 이렇게 피한다).
- 압축본: 묶음이 쌓이면 sync/b/<마지막 묶음 이름>.tar.gz 하나로 합치고 그 이전 묶음을 지운다.
- 같은 파일이 여러 묶음에 있으면 파일 수정 시각이 가장 늦은 것이 남는다(적용 순서와 무관).
- 올리지 않는 것: detour.db(파일에서 다시 만드는 색인), *.tmp, llm_usage.jsonl.
- 지운 파일은 전파하지 않는다(다른 인스턴스에는 남는다).
"""

from __future__ import annotations

import io
import os
import secrets
import tarfile
import threading
import time
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath

DELTA_PREFIX = "sync/d/"
BASE_PREFIX = "sync/b/"
COMPACT_AFTER = 40              # 압축본 이후 묶음이 이만큼 쌓이면 합친다
COMPACT_MIN_AGE = 300           # 이보다 최근 묶음은 합치지 않는다(올리는 중인 묶음을 빠뜨리지 않게)

_lock = threading.RLock()
_state: dict = {"applied": set(), "listed_at": 0.0, "synced": {}}  # synced: 받아 온 파일의 (시각, 크기) — 다시 올리지 않는다


def enabled() -> bool:
    # Vercel에서 저장소를 연결하면 BLOB_STORE_ID(+요청의 OIDC 토큰)가, 예전 방식이면 읽기·쓰기 토큰이 들어온다
    has_store = (os.environ.get("BLOB_STORE_ID") or os.environ.get("BLOB_READ_WRITE_TOKEN")
                 or os.environ.get("DETOUR_BLOB_DIR"))
    return bool(has_store) and os.environ.get("DETOUR_CLOUD", "auto") != "off"


def _list_ttl() -> float:
    return float(os.environ.get("DETOUR_SYNC_TTL", "15"))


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

    def get_blob(self, pathname: str, access: str = "private"):
        from types import SimpleNamespace

        return SimpleNamespace(body=(self.base / pathname).read_bytes())

    def put_blob(self, pathname: str, body: bytes, **_kw):
        dest = self.base / pathname
        dest.parent.mkdir(parents=True, exist_ok=True)
        tmp = dest.with_name(dest.name + ".part")
        tmp.write_bytes(body)
        os.replace(tmp, dest)

    def delete_blob(self, pathnames):
        for p in [pathnames] if isinstance(pathnames, str) else pathnames:
            (self.base / p).unlink(missing_ok=True)


def _name(pathname: str) -> str:
    return pathname.rsplit("/", 1)[-1].removesuffix(".tar.gz")


def _listing() -> tuple:
    """(압축본 이름들, 묶음 이름들) — 이름순(=시각순)."""
    bases, deltas = [], []
    for b in _blob().query_blobs(prefix="sync/"):
        if not b.pathname.endswith(".tar.gz"):
            continue
        if b.pathname.startswith(BASE_PREFIX):
            bases.append(_name(b.pathname))
        elif b.pathname.startswith(DELTA_PREFIX):
            deltas.append(_name(b.pathname))
    return sorted(bases), sorted(deltas)


def _get(pathname: str) -> bytes:
    return _blob().get_blob(pathname, access="private").body


def pull(root: Path, force: bool = False) -> int:
    """Blob의 새 묶음을 받아 펼친다. 목록 조회는 DETOUR_SYNC_TTL초에 한 번(force면 바로). 펼친 파일 수."""
    if not enabled():
        return 0
    with _lock:
        if not force and time.time() - _state["listed_at"] < _list_ttl():
            return 0
        bases, deltas = _listing()
        _state["listed_at"] = time.time()
        n = 0
        marker = bases[-1] if bases else ""
        if marker and ("b:" + marker) not in _state["applied"]:
            n += extract(root, _get(f"{BASE_PREFIX}{marker}.tar.gz"))
            _state["applied"].add("b:" + marker)
        for d in deltas:
            if d <= marker or d in _state["applied"]:
                continue
            n += extract(root, _get(f"{DELTA_PREFIX}{d}.tar.gz"))
            _state["applied"].add(d)
        return n


def new_delta_name() -> str:
    return datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%f") + "-" + secrets.token_hex(3)


def push(root: Path, before: dict) -> str | None:
    """before(snapshot) 이후 바뀐 파일을 묶음 하나로 올린다. 올린 묶음 이름(없으면 None)."""
    if not enabled():
        return None
    after = snapshot(root)
    synced = _state["synced"]
    changed = [rel for rel, sig in after.items() if before.get(rel) != sig and synced.get(rel) != sig]
    if not changed:
        return None
    with _lock:
        name = new_delta_name()
        _blob().put_blob(f"{DELTA_PREFIX}{name}.tar.gz", tar_files(root, changed), access="private",
                         content_type="application/gzip")
        _state["applied"].add(name)
    try:
        compact(root)
    except Exception:  # noqa: BLE001 — 압축은 다음 기회에 다시 한다
        pass
    return name


def compact(root: Path) -> bool:
    """압축본 이후 묶음이 COMPACT_AFTER개를 넘으면, 충분히 오래된 묶음까지를 압축본 하나로 합친다."""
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
        _blob().put_blob(f"{BASE_PREFIX}{new_marker}.tar.gz", tar_files(root, snapshot(root).keys()), access="private",
                         content_type="application/gzip")
        _state["applied"].add("b:" + new_marker)
        stale = [f"{DELTA_PREFIX}{d}.tar.gz" for d in deltas if d <= new_marker]
        stale += [f"{BASE_PREFIX}{b}.tar.gz" for b in bases if b < new_marker]
        for i in range(0, len(stale), 100):
            _blob().delete_blob(stale[i:i + 100])
        return True
