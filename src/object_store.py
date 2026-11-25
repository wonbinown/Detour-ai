"""스크린샷 등 큰 파일 저장소(INFRA-01). Vercel Blob을 쓰지 않는다.

- S3 호환 저장소(Neon Object Storage, Cloudflare R2): 표준 SigV4 서명. 새 라이브러리 없이 urllib로 보낸다.
- Postgres(storage_objects 표): S3 설정이 없을 때의 대안. 같은 DB 한도(1GB)를 쓰므로 임시로만 쓴다.
- 로컬 폴더(DETOUR_OBJECT_DIR): 시험용.

저장소는 비공개다. 공개 주소나 서명된 주소를 화면에 내보내지 않는다 — 웹이 권한을 확인한 뒤 받아서 보낸다(access.can_view_*).
환경 변수(웹에만 둔다. Sandbox에는 넘기지 않는다):
  DETOUR_S3_ENDPOINT  예: https://<endpoint>   DETOUR_S3_BUCKET  DETOUR_S3_REGION(기본 us-east-1)
  DETOUR_S3_ACCESS_KEY_ID  DETOUR_S3_SECRET_ACCESS_KEY  DETOUR_S3_ADDRESSING=path|virtual(기본 path)
  (없으면 AWS_ENDPOINT_URL_S3·AWS_ENDPOINT_URL·AWS_ACCESS_KEY_ID·AWS_SECRET_ACCESS_KEY·AWS_REGION·DETOUR_S3_BUCKET 순으로 읽는다)
"""

from __future__ import annotations

import contextlib
import hashlib
import hmac
import os
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

EMPTY_SHA256 = hashlib.sha256(b"").hexdigest()
MAX_OBJECT = 20 * 1024 * 1024  # 한 파일 상한(관찰된 최대 스크린샷 1.6MB)


class ObjectStoreError(RuntimeError):
    """저장소에 쓰거나 읽지 못했다(네트워크·권한·한도). 화면은 저장소 장애로 안내한다."""


def _check_key(key: str) -> str:
    if not key or key.startswith("/") or "\\" in key or any(p in ("", ".", "..") for p in key.split("/")):
        raise ValueError(f"잘못된 객체 이름: {key!r}")
    return key


# ── SigV4(S3) ──

def _hmac(key: bytes, msg: str) -> bytes:
    return hmac.new(key, msg.encode("utf-8"), hashlib.sha256).digest()


def signing_key(secret: str, date: str, region: str, service: str = "s3") -> bytes:
    k = _hmac(("AWS4" + secret).encode("utf-8"), date)
    k = _hmac(k, region)
    k = _hmac(k, service)
    return _hmac(k, "aws4_request")


def sign(method: str, host: str, path: str, headers: dict, payload_sha256: str, access_key: str, secret: str,
         region: str, amz_date: str, query: str = "") -> str:
    """Authorization 헤더 값. headers에는 서명할 헤더(소문자 이름)를 넣는다(host·x-amz-date·x-amz-content-sha256 포함)."""
    names = sorted(headers)
    canonical_headers = "".join(f"{n}:{' '.join(str(headers[n]).split())}\n" for n in names)
    signed = ";".join(names)
    canonical = "\n".join([method, path, query, canonical_headers, signed, payload_sha256])
    date = amz_date[:8]
    scope = f"{date}/{region}/s3/aws4_request"
    to_sign = "\n".join(["AWS4-HMAC-SHA256", amz_date, scope, hashlib.sha256(canonical.encode("utf-8")).hexdigest()])
    signature = hmac.new(signing_key(secret, date, region), to_sign.encode("utf-8"), hashlib.sha256).hexdigest()
    return f"AWS4-HMAC-SHA256 Credential={access_key}/{scope},SignedHeaders={signed},Signature={signature}"


class S3Store:
    kind = "s3"

    def __init__(self, endpoint: str, bucket: str, access_key: str, secret: str, region: str = "us-east-1",
                 addressing: str = "path", timeout: float = 20.0):
        u = urllib.parse.urlsplit(endpoint.rstrip("/"))
        if u.scheme != "https" and u.hostname not in ("localhost", "127.0.0.1"):
            raise ValueError("S3 endpoint는 https여야 합니다")
        self.scheme, self.netloc, self.bucket = u.scheme, u.netloc, bucket
        self.access_key, self.secret, self.region = access_key, secret, region or "us-east-1"
        self.addressing, self.timeout = addressing, timeout

    def _target(self, key: str) -> tuple[str, str]:
        quoted = urllib.parse.quote(_check_key(key), safe="/-_.~")
        if self.addressing == "virtual":
            return f"{self.bucket}.{self.netloc}", f"/{quoted}"
        return self.netloc, f"/{urllib.parse.quote(self.bucket, safe='-_.~')}/{quoted}"

    def _request(self, method: str, key: str, body: bytes = b"", content_type: str | None = None):
        host, path = self._target(key)
        amz_date = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        payload = hashlib.sha256(body).hexdigest() if body else EMPTY_SHA256
        headers = {"host": host, "x-amz-date": amz_date, "x-amz-content-sha256": payload}
        auth = sign(method, host, path, headers, payload, self.access_key, self.secret, self.region, amz_date)
        req = urllib.request.Request(f"{self.scheme}://{host}{path}", data=body if method == "PUT" else None, method=method)
        for k, v in headers.items():
            if k != "host":
                req.add_header(k, v)
        req.add_header("Authorization", auth)
        if content_type:
            req.add_header("Content-Type", content_type)
        return urllib.request.urlopen(req, timeout=self.timeout)  # noqa: S310 — https 주소만(위에서 확인)

    def put(self, key: str, data: bytes, content_type: str = "application/octet-stream") -> None:
        if len(data) > MAX_OBJECT:
            raise ObjectStoreError(f"파일이 너무 큽니다({len(data)} bytes)")
        try:
            with self._request("PUT", key, data, content_type) as r:
                r.read()
        except (urllib.error.URLError, OSError) as e:
            raise ObjectStoreError(f"PUT {type(e).__name__}: {getattr(e, 'code', '')}") from e

    def get(self, key: str) -> bytes | None:
        try:
            with self._request("GET", key) as r:
                return r.read(MAX_OBJECT + 1)
        except urllib.error.HTTPError as e:
            if e.code == 404:
                return None
            raise ObjectStoreError(f"GET HTTP {e.code}") from e
        except (urllib.error.URLError, OSError) as e:
            raise ObjectStoreError(f"GET {type(e).__name__}") from e

    def delete(self, key: str) -> None:
        """없는 객체를 지워도 오류가 아니다(S3 DELETE는 204)."""
        try:
            with self._request("DELETE", key) as r:
                r.read()
        except urllib.error.HTTPError as e:
            if e.code != 404:
                raise ObjectStoreError(f"DELETE HTTP {e.code}") from e
        except (urllib.error.URLError, OSError) as e:
            raise ObjectStoreError(f"DELETE {type(e).__name__}") from e


class DirStore:
    """시험용: 로컬 폴더."""
    kind = "dir"

    def __init__(self, base: Path):
        self.base = Path(base)

    def put(self, key: str, data: bytes, content_type: str = "") -> None:
        p = self.base / _check_key(key)
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_name(p.name + ".tmp")
        tmp.write_bytes(data)
        os.replace(tmp, p)

    def get(self, key: str) -> bytes | None:
        p = self.base / _check_key(key)
        return p.read_bytes() if p.exists() else None

    def delete(self, key: str) -> None:
        (self.base / _check_key(key)).unlink(missing_ok=True)


class PgStore:
    """S3 설정이 없을 때: Postgres(또는 로컬 SQLite) storage_objects 표. DB 저장 한도를 함께 쓰므로 사용량을 지켜본다."""
    kind = "postgres"
    SCHEMA = ("CREATE TABLE IF NOT EXISTS storage_objects (key TEXT PRIMARY KEY, body BYTEA NOT NULL, size BIGINT NOT NULL, "
              "created_at TEXT NOT NULL)")

    def __init__(self, project_root: Path):
        self.root = Path(project_root)
        self._ready = False

    def _conn(self):
        from . import platform_db

        conn = platform_db.account_db(self.root)
        if not self._ready:
            conn.execute(self.SCHEMA)
            conn.commit()
            self._ready = True
        return conn

    def put(self, key: str, data: bytes, content_type: str = "") -> None:
        if len(data) > MAX_OBJECT:
            raise ObjectStoreError(f"파일이 너무 큽니다({len(data)} bytes)")
        with contextlib.closing(self._conn()) as conn:
            conn.execute("INSERT INTO storage_objects (key, body, size, created_at) VALUES (?, ?, ?, ?) "
                         "ON CONFLICT (key) DO UPDATE SET body = excluded.body, size = excluded.size",
                         (_check_key(key), data, len(data), datetime.now(timezone.utc).isoformat(timespec="seconds")))
            conn.commit()

    def get(self, key: str) -> bytes | None:
        with contextlib.closing(self._conn()) as conn:
            row = conn.execute("SELECT body FROM storage_objects WHERE key = ?", (_check_key(key),)).fetchone()
        return bytes(row[0]) if row else None

    def delete(self, key: str) -> None:
        with contextlib.closing(self._conn()) as conn:
            conn.execute("DELETE FROM storage_objects WHERE key = ?", (_check_key(key),))
            conn.commit()


def _env(*names: str) -> str:
    for n in names:
        v = os.environ.get(n)
        if v:
            return v
    return ""


_cached: dict = {}


def get_store(project_root: Path):
    """설정에 맞는 저장소. 시험 폴더 → S3 호환 → Postgres 순."""
    d = os.environ.get("DETOUR_OBJECT_DIR")
    if d:
        return DirStore(Path(d))
    endpoint = _env("DETOUR_S3_ENDPOINT", "AWS_ENDPOINT_URL_S3", "AWS_ENDPOINT_URL")
    bucket = _env("DETOUR_S3_BUCKET")
    key_id = _env("DETOUR_S3_ACCESS_KEY_ID", "AWS_ACCESS_KEY_ID")
    secret = _env("DETOUR_S3_SECRET_ACCESS_KEY", "AWS_SECRET_ACCESS_KEY")
    if endpoint and bucket and key_id and secret:
        sig = (endpoint, bucket, key_id)
        if _cached.get("sig") != sig:
            _cached.update(sig=sig, store=S3Store(endpoint, bucket, key_id, secret, _env("DETOUR_S3_REGION", "AWS_REGION"),
                                                  _env("DETOUR_S3_ADDRESSING") or "path"))
        return _cached["store"]
    return PgStore(project_root)
