"""INFRA-01 저장소(Neon Postgres + 객체 저장소) 단위 검증. Postgres 대신 로컬 SQLite, 객체 저장소는 로컬 폴더.
Blob·네트워크·Sandbox·LLM을 쓰지 않는다."""
import gzip
import io
import json
import os
import shutil
import tarfile
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

import pytest

from src import cloud_store, neon_store, object_store

pytestmark = pytest.mark.unit


class SigV4Test(unittest.TestCase):
    def test_matches_aws_documented_example(self):
        """AWS 문서의 S3 GET Object 예시(Range 헤더 포함)와 같은 서명이 나와야 한다."""
        headers = {"host": "examplebucket.s3.amazonaws.com", "range": "bytes=0-9",
                   "x-amz-content-sha256": object_store.EMPTY_SHA256, "x-amz-date": "20130524T000000Z"}
        auth = object_store.sign("GET", "examplebucket.s3.amazonaws.com", "/test.txt", headers, object_store.EMPTY_SHA256,
                                 "AKIAIOSFODNN7EXAMPLE", "wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY", "us-east-1",
                                 "20130524T000000Z")
        self.assertTrue(auth.endswith("Signature=f0e8bdb87c964420e857bd35b5d6ed310bd44f0170aba48dd91039c6036bdb41"), auth)
        self.assertIn("SignedHeaders=host;range;x-amz-content-sha256;x-amz-date", auth)

    def test_rejects_unsafe_keys_and_plain_http(self):
        for bad in ("../x", "/abs", "a//b", "a\\b", ""):
            with self.assertRaises(ValueError):
                object_store._check_key(bad)
        with self.assertRaises(ValueError):
            object_store.S3Store("http://example.com", "b", "k", "s")


class StoreBase(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="neon_store_"))
        self.root = self.tmp / "web"
        (self.root / "data").mkdir(parents=True)
        self.env = patch.dict(os.environ, {"DETOUR_OBJECT_DIR": str(self.tmp / "objects")})
        self.env.start()
        for k in ("DATABASE_URL", "POSTGRES_URL", "VERCEL_ENV"):
            os.environ.pop(k, None)
        neon_store._state.update(cursor=0, pulled_at=0.0, ready=None, sha={}, ensured={})
        cloud_store._state["synced"] = {}

    def tearDown(self):
        self.env.stop()
        neon_store._state.update(cursor=0, pulled_at=0.0, ready=None, sha={}, ensured={})
        shutil.rmtree(self.tmp, ignore_errors=True)

    def other_instance(self) -> Path:
        """같은 DB(SQLite 파일)·같은 객체 저장소를 보는 다른 인스턴스의 빈 /tmp."""
        other = self.tmp / "other"
        (other / "data").mkdir(parents=True, exist_ok=True)
        shutil.copy(self.root / "data" / "detour.db", other / "data" / "detour.db")
        return other


class WriteReadTest(StoreBase):
    def test_eager_lazy_object_round_trip_to_another_instance(self):
        items = [("diagnoses/D20261116T000000_abcdef/diagnosis.json", json.dumps({"revision": 1}).encode()),
                 ("path_runs/20261116T000000000000Z_abcdef01/path_result.json", b'{"steps": []}'),
                 ("path_runs/20261116T000000000000Z_abcdef01/steps/step_001.json", b'{"elements": [1, 2, 3]}'),
                 ("path_runs/20261116T000000000000Z_abcdef01/step_001.png", b"\x89PNG fake")]
        neon_store.write_files(self.root, items)
        self.assertEqual([neon_store.classify(r) for r, _ in items], ["eager", "eager", "lazy", "object"])
        # 객체는 저장소에(환경 접두어), 행에는 본문 없음
        self.assertTrue((self.tmp / "objects" / "local" / "files" / items[3][0]).exists())
        # 다른 인스턴스: SQLite 파일을 공유하도록 DB 경로를 맞춘다
        other = self.tmp / "other"
        (other / "data").mkdir(parents=True)
        with patch("src.platform_db.db_path", lambda r: self.root / "data" / "detour.db"):
            neon_store._state.update(cursor=0, pulled_at=0.0, sha={}, ensured={})
            self.assertEqual(neon_store.pull(other, force=True), 2)  # 작은 JSON만
            self.assertFalse((other / "data" / items[2][0]).exists())
            self.assertFalse((other / "data" / items[3][0]).exists())
            self.assertEqual(neon_store.ensure(other, ["path_runs/20261116T000000000000Z_abcdef01/"]), 2)
            self.assertEqual((other / "data" / items[2][0]).read_bytes(), items[2][1])
            self.assertEqual((other / "data" / items[3][0]).read_bytes(), items[3][1])
            self.assertEqual(neon_store.pull(other, force=True), 0)  # 다시 받을 것 없음

    def test_older_diagnosis_revision_is_rejected(self):
        rel = "diagnoses/D20261116T000000_abcdef/diagnosis.json"
        neon_store.write_files(self.root, [(rel, json.dumps({"revision": 5}).encode())])
        with self.assertRaises(neon_store.StorageConflict):
            neon_store.write_files(self.root, [(rel, json.dumps({"revision": 4}).encode())])
        neon_store.write_files(self.root, [(rel, json.dumps({"revision": 6}).encode())])
        self.assertEqual(json.loads(neon_store.load_record(self.root, rel))["revision"], 6)

    def test_push_uploads_only_changed_files_once(self):
        before = cloud_store.snapshot(self.root)
        p = self.root / "data" / "diagnoses" / "D20261116T000000_abcdef" / "diagnosis.json"
        p.parent.mkdir(parents=True)
        p.write_text('{"revision": 1}', encoding="utf-8")
        self.assertEqual(neon_store.push(self.root, before), ["diagnoses/D20261116T000000_abcdef/diagnosis.json"])
        self.assertIsNone(neon_store.push(self.root, before))  # 이미 올린 상태 그대로면 다시 올리지 않는다


def _tar(files: dict) -> bytes:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tf:
        for name, data in files.items():
            info = tarfile.TarInfo(name)
            info.size = len(data)
            tf.addfile(info, io.BytesIO(data))
    return buf.getvalue()


class JobIngestTest(StoreBase):
    DID = "D20261116T000000_abcdef"
    OBS = "20261116T000000000000Z_0b5e0b5e"
    RUN = "20261116T000100000000Z_7a5c7a5c"

    def current(self, **job):
        exp = (datetime.now(timezone.utc) + timedelta(minutes=30)).isoformat()
        return {"diagnosis_id": self.DID, "revision": 3, "workspace_id": "ws_owner", "visibility": "private",
                "share": None, "quota_owner": "u:owner", "status": "running", "observation_run_id": self.OBS,
                "tasks": [{"task_id": "T-001", "status": "queued"}],
                "cloud_job": {"sandbox": "dx-1", "token_hash": neon_store.token_hash("tok"), "token_expires_at": exp, **job}}

    def sent(self, **over):
        d = {"diagnosis_id": self.DID, "revision": 9, "workspace_id": "ws_attacker", "visibility": "community",
             "share": {"token": "x" * 40}, "status": "completed", "observation_run_id": self.OBS,
             "tasks": [{"task_id": "T-001", "status": "done", "path_run_id": self.RUN}]}
        d.update(over)
        return json.dumps(d).encode()

    def test_token_checks(self):
        cur = self.current()
        self.assertEqual(neon_store.check_token(cur, "tok", "dx-1"), neon_store.token_hash("tok"))
        for token, sbx, code in (("bad", "dx-1", 401), ("tok", "dx-2", 401), ("", "dx-1", 401)):
            with self.assertRaises(neon_store.JobRejected) as ctx:
                neon_store.check_token(cur, token, sbx)
            self.assertEqual(ctx.exception.status, code)
        old = self.current(token_expires_at=(datetime.now(timezone.utc) - timedelta(seconds=1)).isoformat())
        with self.assertRaises(neon_store.JobRejected):
            neon_store.check_token(old, "tok")
        with self.assertRaises(neon_store.JobRejected) as ctx:
            neon_store.check_token(self.current(committed_at="2026-11-16T00:00:00+00:00"), "tok")
        self.assertEqual(ctx.exception.status, 409)  # 같은 토큰으로 두 번 반영하지 않는다

    def test_commit_applies_files_and_keeps_owner_fields(self):
        th = neon_store.token_hash("tok")
        files = {f"diagnoses/{self.DID}/diagnosis.json": self.sent(),
                 f"path_runs/{self.RUN}/path_result.json": b'{"steps": []}',
                 f"path_runs/{self.RUN}/step_001.png": b"\x89PNG"}
        neon_store.stage_upload(self.root, th, _tar(files))
        merged = neon_store.commit_job(self.root, self.DID, self.current(), th,
                                       {k: neon_store.sha256(v) for k, v in files.items()})
        self.assertEqual(merged["status"], "completed")
        self.assertEqual((merged["workspace_id"], merged["visibility"], merged["share"], merged["quota_owner"]),
                         ("ws_owner", "private", None, "u:owner"))  # Sandbox가 소유·공개·공유를 바꾸지 못한다
        self.assertTrue(merged["cloud_job"]["committed_at"])
        self.assertGreater(merged["revision"], 9)
        stored = json.loads(neon_store.load_record(self.root, f"diagnoses/{self.DID}/diagnosis.json"))
        self.assertEqual(stored["workspace_id"], "ws_owner")

    def test_rejects_paths_outside_this_job_hash_mismatch_and_traversal(self):
        th = neon_store.token_hash("tok")
        other_run = "20261116T000200000000Z_deadbeef"
        files = {f"diagnoses/{self.DID}/diagnosis.json": self.sent(), f"path_runs/{other_run}/path_result.json": b"{}"}
        neon_store.stage_upload(self.root, th, _tar(files))
        with self.assertRaises(neon_store.JobRejected) as ctx:
            neon_store.commit_job(self.root, self.DID, self.current(), th, {k: neon_store.sha256(v) for k, v in files.items()})
        self.assertEqual(ctx.exception.status, 403)
        th2 = neon_store.token_hash("tok2")
        neon_store.stage_upload(self.root, th2, _tar({f"path_runs/{self.RUN}/path_result.json": b"{}"}))
        with self.assertRaises(neon_store.JobRejected):
            neon_store.commit_job(self.root, self.DID, self.current(), th2, {f"path_runs/{self.RUN}/path_result.json": "0" * 64})
        for bad in ("../etc/passwd", "path_runs/x/../../a.json", "/abs/a.json", "secrets/x/a.json"):
            with self.assertRaises(neon_store.JobRejected):
                neon_store.stage_upload(self.root, th2, _tar({bad: b"x"}))

    def test_rejects_symlink_and_oversize(self):
        buf = io.BytesIO()
        with tarfile.open(fileobj=buf, mode="w:gz") as tf:
            info = tarfile.TarInfo(f"path_runs/{self.RUN}/a.json")
            info.type = tarfile.SYMTYPE
            info.linkname = "/etc/passwd"
            tf.addfile(info)
        with self.assertRaises(neon_store.JobRejected):
            neon_store.stage_upload(self.root, "th", buf.getvalue())
        with patch.object(neon_store, "MAX_JOB_FILE", 10):
            with self.assertRaises(neon_store.JobRejected) as ctx:
                neon_store.stage_upload(self.root, "th", _tar({f"path_runs/{self.RUN}/big.json": b"x" * 11}))
            self.assertEqual(ctx.exception.status, 413)

    def test_result_bundle_and_split_round_trip(self):
        before = cloud_store.snapshot(self.root)
        d = self.root / "data" / "path_runs" / self.RUN
        d.mkdir(parents=True)
        (d / "a.json").write_bytes(b"{}")
        (d / "b.png").write_bytes(b"\x89" * 2000)
        (self.root / "data" / "llm_usage.jsonl").write_text("x", encoding="utf-8")  # 규칙 밖: 넣지 않는다
        blob, manifest = neon_store.result_bundle(self.root, before)
        self.assertEqual(set(manifest), {f"path_runs/{self.RUN}/a.json", f"path_runs/{self.RUN}/b.png"})
        parts = neon_store.split_bundle(blob, limit=1000)
        self.assertEqual(len(parts), 2)
        got = {}
        for p in parts:
            got.update(dict(neon_store._job_members(p)))
        self.assertEqual({k: neon_store.sha256(v) for k, v in got.items()}, manifest)


class PreviewIsolationTest(unittest.TestCase):
    def test_preview_never_reads_production_database_url(self):
        from src import platform_db

        prod = "postgresql://owner@prod-host/neondb"
        with patch.dict(os.environ, {"VERCEL_ENV": "preview", "DATABASE_URL": prod, "POSTGRES_URL": prod}, clear=False):
            os.environ.pop("DETOUR_DATABASE_URL", None)
            self.assertIsNone(platform_db.database_url())  # 운영 DB 대신 인스턴스 SQLite
            os.environ["DETOUR_DATABASE_URL"] = "postgresql://preview@branch-host/neondb"
            self.assertEqual(platform_db.database_url(), "postgresql://preview@branch-host/neondb")
        with patch.dict(os.environ, {"VERCEL_ENV": "production", "DATABASE_URL": prod}, clear=False):
            os.environ.pop("DETOUR_DATABASE_URL", None)
            self.assertEqual(platform_db.database_url(), prod)  # 운영은 그대로
