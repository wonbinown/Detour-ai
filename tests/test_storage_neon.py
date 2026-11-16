"""INFRA-01: Vercel Blob 없이 진단 전체 흐름(neon 모드). Blob 환경 변수를 모두 지우고 Blob 호출은 실패하게 막는다.

- "Neon"은 인스턴스 data/ 밖의 SQLite 파일, 객체 저장소는 로컬 폴더. Sandbox는 가짜(별도 프로세스로 src.cloud_job 실행,
  실제 Chromium + 로컬 fixture + fake LLM). 실제 OpenAI·Vercel Sandbox·네트워크 외부 호출 없음.
- 결과 전달: (1) Sandbox → 웹 HTTP(1회용 토큰), (2) 보내지 못하면 웹이 Sandbox 파일에서 직접 가져옴.
"""
import io
import json
import os
import re
import shutil
import tarfile
import tempfile
import threading
import time
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

import pytest
from werkzeug.serving import make_server

from src import cloud_runner, cloud_store, diagnosis, neon_store, object_store, web_app
from tests.test_cloud import FIXTURES, FakeSandbox, FakeSandboxApi, reset_instance

BLOB_VARS = ("BLOB_STORE_ID", "BLOB_READ_WRITE_TOKEN", "DETOUR_BLOB_DIR", "DATABASE_URL", "POSTGRES_URL",
             "DETOUR_STORAGE_PAUSED", "VERCEL_ENV", "DETOUR_LEGACY_UNTIL", "DETOUR_LEGACY_MIGRATED")


def reset_neon():
    reset_instance()
    neon_store._state.update(cursor=0, pulled_at=0.0, ready=None, sha={}, ensured={}, unsaved=set())
    cloud_store._state.update(outage_at=0.0, probe_ok_at=0.0, root=None, db_ready=None)


def no_blob():
    raise AssertionError("neon 모드에서 Vercel Blob을 불렀다")


class NeonBase(unittest.TestCase):
    callback = False

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="neon_e2e_"))
        self.web_root = self.tmp / "web"
        self.neon_db = self.tmp / "neon" / "detour.db"
        self.neon_db.parent.mkdir(parents=True)
        env = {"DETOUR_STORAGE": "neon", "DETOUR_OBJECT_DIR": str(self.tmp / "objects"), "DETOUR_LLM_PROVIDER": "fake",
               "DETOUR_NEON_SYNC_TTL": "0", "DETOUR_CALLBACK_BASE": "", "DETOUR_CREATE_INTERVAL": "0"}
        self.saved = {k: os.environ.pop(k) for k in BLOB_VARS if k in os.environ}
        job_env = {k: v for k, v in {**os.environ, **env}.items() if k not in BLOB_VARS and not k.startswith("BLOB_")}
        job_env.pop("DETOUR_OBJECT_DIR", None)  # Sandbox에는 저장소 설정이 없다
        self.patches = [patch.dict(os.environ, env), patch("src.web_app.PROJECT_ROOT", self.web_root),
                        patch("src.platform_db.db_path", lambda r: self.neon_db),
                        patch.object(cloud_store, "_blob", no_blob),
                        patch.object(cloud_runner, "_sandbox_api", lambda: FakeSandboxApi(self.tmp / "sbx", job_env)),
                        patch.object(cloud_runner, "REFRESH_EVERY", 0)]
        for p in self.patches:
            p.start()
        self.job_env = job_env
        reset_neon()
        FakeSandbox.registry.clear()
        FakeSandbox.created.clear()
        self.client = web_app.app.test_client()
        self.client.environ_base["HTTP_ORIGIN"] = "http://localhost"

    def tearDown(self):
        for p in self.patches:
            p.stop()
        os.environ.update(self.saved)
        reset_neon()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def wait_status(self, did, statuses, timeout=180):
        end, st = time.time() + timeout, None
        while time.time() < end:
            st = self.client.get(f"/api/diagnoses/{did}").get_json()["status"]
            if st in statuses:
                return st
            time.sleep(0.5)
        log = "\n".join(p.read_text(encoding="utf-8")[-1500:] for p in (self.tmp / "sbx").rglob("job.log"))
        self.fail(f"상태 {statuses} 대기 시간 초과(지금 {st}). 작업 로그:\n{log}")


@pytest.mark.browser
class NeonDiagnosisE2E(NeonBase):
    @classmethod
    def setUpClass(cls):
        import functools
        import http.server

        handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=str(FIXTURES))
        handler.log_message = lambda *a: None
        cls.site = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
        cls.site_url = f"http://127.0.0.1:{cls.site.server_address[1]}/index.html"
        threading.Thread(target=cls.site.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.site.shutdown()

    def start_web_server(self):
        """Sandbox가 결과를 보낼 웹(같은 Flask 앱)을 실제 HTTP로 띄운다."""
        srv = make_server("127.0.0.1", 0, web_app.app, threaded=True)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.shutdown)
        base = f"http://127.0.0.1:{srv.server_port}"
        os.environ["DETOUR_CALLBACK_BASE"] = base
        return base

    def run_full(self):
        r = self.client.post("/diagnoses", data={"url": self.site_url})
        self.assertEqual(r.status_code, 303, r.get_data(as_text=True)[:500])
        did = re.search(r"/d/(D\d{8}T\d{6}_[0-9a-f]{6})", r.headers["Location"]).group(1)
        env_text = next((self.tmp / "sbx").rglob("job.env")).read_text(encoding="utf-8")
        # Sandbox에는 저장소 자격 증명을 주지 않는다: Blob·OIDC·DB·객체 저장소 설정 없음, 1회용 토큰만
        for secret in ("BLOB_", "VERCEL_OIDC_TOKEN", "DATABASE_URL", "DETOUR_OBJECT_DIR", "DETOUR_S3_", "AWS_"):
            self.assertNotIn(secret, env_text)
        self.assertIn("DETOUR_STORAGE=neon", env_text)
        self.assertIn("DETOUR_JOB_TOKEN=", env_text)
        diag = diagnosis.DiagnosisStore(self.web_root).load(did)
        self.assertNotIn(re.search(r"DETOUR_JOB_TOKEN=(\S+)", env_text).group(1), json.dumps(diag))  # 기록에는 해시만

        self.assertEqual(self.wait_status(did, ("ready", "failed")), "ready")
        diag = diagnosis.DiagnosisStore(self.web_root).load(did)
        self.assertGreaterEqual(len(diag["tasks"]), 1)
        form = {"enabled": [t["task_id"] for t in diag["tasks"] if t.get("enabled", True)]}
        for t in diag["tasks"]:
            form[f"goal_{t['task_id']}"] = t["goal"]
        self.assertEqual(self.client.post(f"/d/{did}/start", data=form).status_code, 303)
        self.assertEqual(self.wait_status(did, ("completed", "interrupted")), "completed")
        for sbx in FakeSandbox.registry.values():
            self.assertEqual(sbx.status, "stopped")  # 끝난 Sandbox는 웹이 멈췄다
        # Sandbox는 DB를 열지 않았다(자격 증명이 없으니 열 수도 없다)
        self.assertFalse(list((self.tmp / "sbx").rglob("detour.db")))
        return did

    def check_fresh_instance(self, did):
        """서버 재시작·새 인스턴스: data/를 비워도 Neon·객체 저장소에서 같은 결과를 보여 준다."""
        diag = diagnosis.DiagnosisStore(self.web_root).load(did)
        done = [t for t in diag["tasks"] if t["status"] == "done"]
        self.assertTrue(done, diag["tasks"])
        shutil.rmtree(self.web_root / "data")
        reset_neon()
        page = self.client.get(f"/d/{did}")
        self.assertEqual(page.status_code, 200)
        self.assertNotIn("Traceback", page.get_data(as_text=True))
        restored = diagnosis.DiagnosisStore(self.web_root).load(did)
        self.assertEqual([t["status"] for t in restored["tasks"]], [t["status"] for t in diag["tasks"]])
        pid = done[0]["path_run_id"]
        task_page = self.client.get(f"/d/{did}/t/{done[0]['task_id']}")
        self.assertEqual(task_page.status_code, 200)
        pr = json.loads((self.web_root / "data" / "path_runs" / pid / "path_result.json").read_text(encoding="utf-8"))
        shots = sorted(p.name for p in (self.tmp / "objects").rglob("*.png") if pid in str(p))
        self.assertTrue(shots, "스크린샷이 객체 저장소에 없다")
        img = self.client.get(f"/screenshots/{pid}/{shots[0]}")
        self.assertEqual(img.status_code, 200)
        self.assertTrue(img.data.startswith(b"\x89PNG"))
        # 다른 방문자(쿠키 없음·다른 공간)는 비공개 진단의 이미지를 볼 수 없다
        stranger = web_app.app.test_client(use_cookies=False)
        self.assertEqual(stranger.get(f"/screenshots/{pid}/{shots[0]}").status_code, 404)
        self.assertEqual(stranger.get(f"/d/{did}").status_code, 404)
        self.assertTrue(pr.get("steps") is not None)

    def test_full_flow_with_result_callback(self):
        self.start_web_server()
        did = self.run_full()
        log = "\n".join(p.read_text(encoding="utf-8") for p in (self.tmp / "sbx").rglob("job.log"))
        self.assertIn("commit: 200", log)  # 결과는 HTTP로 반영됐다(예비 경로가 아님)
        self.check_fresh_instance(did)

    def test_full_flow_falls_back_to_reading_sandbox_files(self):
        did = self.run_full()  # 보낼 주소가 없다: 웹이 작업 끝을 볼 때 result.tar.gz를 직접 가져온다
        self.check_fresh_instance(did)

    def test_lab_evidence_and_shared_shot_from_fresh_instance(self):
        """LAB-01(D-063) neon 모드: 새 인스턴스(data/ 비움)에서도 제안 근거(관찰 사실)와 공유 캡처를 저장소에서 받아 쓴다."""
        self.enterContext(patch.dict(web_app.app.config, {"SECRET_KEY": "neon-lab-test"}))  # 운영은 ensure_secret이 넣는다(flash)
        self.start_web_server()
        did = self.run_full()
        shutil.rmtree(self.web_root / "data")
        reset_neon()
        page = self.client.get(f"/d/{did}/lab").get_data(as_text=True)
        self.assertIn('data-testid="lab-generate"', page)  # 관찰 기록을 받아 와서 제안 버튼이 보인다
        self.assertNotIn('data-testid="lab-no-evidence"', page)
        self.assertEqual(self.client.post(f"/d/{did}/lab").status_code, 303)
        page = self.client.get(f"/d/{did}/lab").get_data(as_text=True)
        self.assertIn('data-testid="lab-ideas"', page)
        sid = re.search(r"/lab/([^/\"]+)/demo/", page).group(1)
        self.assertEqual(self.client.post(f"/lab/{sid}/share", data={"with_shot": "yes"}).status_code, 303)
        page = self.client.get(f"/d/{did}/lab").get_data(as_text=True)
        token = re.search(r'data-testid="lab-share-url">[^<]*/t/([^<]+)</code>', page).group(1)

        shutil.rmtree(self.web_root / "data")  # 공유 링크를 처음 여는 인스턴스
        reset_neon()
        stranger = web_app.app.test_client(use_cookies=False)
        self.assertEqual(stranger.get(f"/t/{token}", follow_redirects=True).status_code, 200)
        demo = stranger.get(f"/t/{token}/playful")  # 미션형 안이 첫 화면 캡처 위에서 진행된다
        self.assertEqual(demo.status_code, 200)
        self.assertIn(f"/t/{token}/shot.png", demo.get_data(as_text=True))
        shot = stranger.get(f"/t/{token}/shot.png")
        self.assertEqual(shot.status_code, 200)
        self.assertTrue(shot.data.startswith(b"\x89PNG"))
        self.assertEqual(stranger.get(f"/d/{did}").status_code, 404)  # 진단 리포트는 공개되지 않는다
        # 공유 취소 뒤에는 캡처도 열리지 않는다
        self.assertEqual(self.client.post(f"/lab/{sid}/share", data={"off": "1"}).status_code, 303)
        self.assertEqual(stranger.get(f"/t/{token}/shot.png").status_code, 404)


class JobEndpointSecurityTest(NeonBase):
    DID = "D20261116T010203_abcdef"
    RUN = "20261116T010300000000Z_aaaabbbb"

    def setUp(self):
        super().setUp()
        (self.web_root / "data").mkdir(parents=True, exist_ok=True)
        self.diag = {"diagnosis_id": self.DID, "revision": 2, "status": "running", "workspace_id": "ws_owner",
                     "visibility": "private", "tasks": [{"task_id": "T-001", "status": "running", "path_run_id": self.RUN}],
                     "cloud_job": {"sandbox": "dx-test", "token_hash": neon_store.token_hash("good-token"),
                                   "token_expires_at": (datetime.now(timezone.utc) + timedelta(minutes=10)).isoformat()}}
        neon_store.write_files(self.web_root, [(f"diagnoses/{self.DID}/diagnosis.json", json.dumps(self.diag).encode())])
        self.web = web_app.app.test_client(use_cookies=False)

    def tar(self, files):
        buf = io.BytesIO()
        with tarfile.open(fileobj=buf, mode="w:gz") as tf:
            for name, data in files.items():
                info = tarfile.TarInfo(name)
                info.size = len(data)
                tf.addfile(info, io.BytesIO(data))
        return buf.getvalue()

    def post(self, path, body, token="good-token", sandbox="dx-test", ctype="application/gzip"):
        return self.web.post(f"/internal/jobs/{self.DID}/{path}", data=body, content_type=ctype,
                             headers={"Authorization": f"Bearer {token}", "X-Detour-Sandbox": sandbox})

    def test_valid_upload_and_commit_then_replay_is_refused(self):
        sent = dict(self.diag, status="completed", revision=7, visibility="community", workspace_id="ws_evil")
        files = {f"diagnoses/{self.DID}/diagnosis.json": json.dumps(sent).encode(),
                 f"path_runs/{self.RUN}/path_result.json": b'{"steps": []}'}
        self.assertEqual(self.post("upload", self.tar(files)).status_code, 200)
        manifest = json.dumps({"files": {k: neon_store.sha256(v) for k, v in files.items()}})
        self.assertEqual(self.post("commit", manifest, ctype="application/json").status_code, 200)
        stored = json.loads(neon_store.load_record(self.web_root, f"diagnoses/{self.DID}/diagnosis.json"))
        self.assertEqual((stored["status"], stored["visibility"], stored["workspace_id"]), ("completed", "private", "ws_owner"))
        self.assertEqual(self.post("upload", self.tar(files)).status_code, 409)  # 같은 토큰으로 다시 보낼 수 없다
        self.assertEqual(self.post("commit", manifest, ctype="application/json").status_code, 409)

    def test_rejects_bad_token_wrong_sandbox_expired_and_unknown(self):
        body = self.tar({f"path_runs/{self.RUN}/a.json": b"{}"})
        self.assertEqual(self.post("upload", body, token="nope").status_code, 401)
        self.assertEqual(self.post("upload", body, sandbox="dx-other").status_code, 401)
        self.assertEqual(self.web.post(f"/internal/jobs/{self.DID}/upload", data=body).status_code, 401)
        self.assertEqual(self.web.post("/internal/jobs/not-an-id/upload", data=body).status_code, 404)
        expired = dict(self.diag, revision=3)
        expired["cloud_job"] = dict(self.diag["cloud_job"], token_expires_at="2020-01-01T00:00:00+00:00")
        neon_store.write_files(self.web_root, [(f"diagnoses/{self.DID}/diagnosis.json", json.dumps(expired).encode())])
        self.assertEqual(self.post("upload", body).status_code, 401)

    def test_rejects_paths_outside_job_traversal_and_oversize(self):
        other = "20261116T019999000000Z_ccccdddd"
        files = {f"path_runs/{other}/path_result.json": b"{}"}
        self.assertEqual(self.post("upload", self.tar(files)).status_code, 200)  # 형식은 맞아 임시로는 받는다
        manifest = json.dumps({"files": {k: neon_store.sha256(v) for k, v in files.items()}})
        self.assertEqual(self.post("commit", manifest, ctype="application/json").status_code, 403)  # 이 작업의 ID가 아니다
        self.assertIsNone(neon_store.load_record(self.web_root, f"path_runs/{other}/path_result.json"))
        self.assertEqual(self.post("upload", self.tar({"../../etc/passwd": b"x"})).status_code, 400)
        self.assertEqual(self.post("upload", b"not a tar").status_code, 400)
        big = b"x" * (web_app.JOB_UPLOAD_LIMIT + 10)
        self.assertEqual(self.post("upload", big).status_code, 413)

    def test_endpoint_is_off_outside_neon_mode(self):
        with patch.dict(os.environ, {"DETOUR_STORAGE": "blob"}):
            self.assertEqual(self.post("upload", b"x").status_code, 404)


class LegacyAndOutageTest(NeonBase):
    def test_old_record_is_503_waiting_not_404(self):
        os.environ["DETOUR_LEGACY_UNTIL"] = "2026-11-16T12:00:00Z"
        c = web_app.app.test_client()
        old = c.get("/d/D20261115T133538_01722c")  # 전환 전에 만든 ID(K-MOOC): 예전 저장소에 있음
        self.assertEqual(old.status_code, 503)
        self.assertIn("이전 저장소", old.get_data(as_text=True))
        self.assertEqual(c.get("/d/D20991231T000000_abcdef").status_code, 404)  # 전환 뒤 ID인데 없음 = 정말 없음
        self.assertEqual(c.get("/runs/20261101T132229293113Z_9d5f8c95").status_code, 503)
        os.environ["DETOUR_LEGACY_MIGRATED"] = "1"
        self.assertEqual(c.get("/d/D20261115T133538_01722c").status_code, 404)  # 옮긴 뒤에는 정말 없는 것

    def test_neon_down_is_503_notice_not_500(self):
        def down(*_a, **_kw):
            raise object_store.ObjectStoreError("connection refused")  # 저장소에 닿지 못함
        with patch.object(neon_store, "health", down):
            r = self.client.post("/diagnoses", data={"url": "https://example.com"})
        self.assertEqual(r.status_code, 503)
        self.assertIn("저장소를 일시적으로 사용할 수 없어", r.get_data(as_text=True))
        self.assertFalse([d for d in diagnosis.DiagnosisStore(self.web_root).list() if d["status"] in diagnosis.ACTIVE])

    def test_storage_full_blocks_new_diagnosis_only(self):
        from src import storage_guard

        full = {"level": "critical", "items": [{"key": "db", "ratio": 0.97}]}
        with patch.object(storage_guard, "cached", lambda root: full):
            r = self.client.post("/diagnoses", data={"url": "https://example.com"})
        self.assertEqual(r.status_code, 503)
        self.assertIn("저장 공간이 거의 찼습니다", r.get_data(as_text=True))
        self.assertEqual(self.client.get("/").status_code, 200)

    def test_preview_code_refuses_production_db(self):
        """Postgres에 적힌 환경과 배포 환경이 다르면 저장소를 쓰지 않는다(Preview가 운영 DB에 쓰지 않게)."""
        class Conn:
            def __init__(self):
                self.rows = {"storage_env": "production"}

            def execute(self, sql, params=()):
                class R:
                    def __init__(s, v): s.v = v
                    def fetchone(s): return (s.v,)
                if sql.startswith("INSERT"):
                    self.rows.setdefault("storage_env", params[0])
                    return R(None)
                return R(self.rows["storage_env"])

            def commit(self):
                pass
        with patch.dict(os.environ, {"VERCEL_ENV": "preview"}):
            with self.assertRaises(neon_store.StorageEnvMismatch):
                neon_store._check_env(Conn())
        self.assertTrue(cloud_store.is_outage_error(neon_store.StorageEnvMismatch("x")))


class SaveFailureTest(NeonBase):
    def test_failed_save_is_503_not_silent_success_and_is_retried(self):
        """저장소에 쓰지 못하면 성공처럼 보이지 않는다(503). 바뀐 파일은 다음 저장 때 함께 다시 올린다(리뷰 C-1)."""
        real = neon_store.write_files

        def broken(*_a, **_kw):
            raise object_store.ObjectStoreError("write failed")
        with patch.object(neon_store, "write_files", broken), patch.object(cloud_runner.CloudWorker, "_launch", lambda *a: None):
            r = self.client.post("/diagnoses", data={"url": "https://example.com"})
        self.assertEqual(r.status_code, 503)
        self.assertIn("저장하지 못했습니다", r.get_data(as_text=True))
        unsaved = set(neon_store._state["unsaved"])
        self.assertTrue(any(rel.endswith("/diagnosis.json") for rel in unsaved), unsaved)
        # 저장소가 돌아오면: 새 변경이 없어도 남은 것을 올린다
        cloud_store._state["outage_at"] = 0.0
        written = neon_store.push(self.web_root, cloud_store.snapshot(self.web_root))
        self.assertTrue(unsaved <= set(written or []))
        self.assertFalse(neon_store._state["unsaved"])
        self.assertIs(neon_store.write_files, real)
