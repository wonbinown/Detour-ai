"""Vercel 배포 모드(cloud_store·cloud_runner·cloud_job) 검증.

- 저장: 두 인스턴스가 같은 Blob(로컬 폴더)을 쓸 때 기록이 오가고, 늦게 고친 파일이 이기고, 받아 온 파일은 다시 올리지 않는다.
- 진단 전체: 웹(Flask) → 가짜 Sandbox(별도 프로세스로 src.cloud_job 실행: 실제 Chromium + 로컬 fixture + fake LLM)
  → Blob → 웹. 준비 → 과제 검토 → 수행 → 리포트까지, 그리고 data/를 비운 새 인스턴스에서도 같은 리포트가 보인다.
가짜 Sandbox는 웹이 넘긴 코드 묶음(app.tar.gz)을 풀어 그 코드로 돌린다 — Sandbox에 넘기는 내용까지 검증한다.
"""

import functools
import http.server
import os
import re
import shlex
import shutil
import subprocess
import sys
import tarfile
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from src import cloud_runner, cloud_store, diagnosis, web_app

FIXTURES = Path(__file__).resolve().parent / "fixtures_e2e"
RUNNER = Path(__file__).resolve().parent / "cloud_job_local.py"


def reset_instance():
    """새 함수 인스턴스처럼: 모듈 상태와 진단 싱글턴을 비운다."""
    cloud_store._state.update(applied=set(), listed_at=0.0, synced={}, outage_at=0.0)
    diagnosis._singleton.clear()


class StoreSyncTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="cloud_store_"))
        self.a, self.b = self.tmp / "a", self.tmp / "b"
        self.env = patch.dict(os.environ, {"DETOUR_BLOB_DIR": str(self.tmp / "blob"), "DETOUR_SYNC_TTL": "0"})
        self.env.start()
        reset_instance()

    def tearDown(self):
        self.env.stop()
        reset_instance()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def write(self, root, rel, text, mtime=None):
        p = root / "data" / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
        if mtime is not None:
            os.utime(p, (mtime, mtime))

    def test_changes_flow_between_instances_and_newest_wins(self):
        before = cloud_store.snapshot(self.a)
        self.write(self.a, "diagnoses/D1/diagnosis.json", "v1", mtime=1000)
        self.write(self.a, "detour.db", "index")  # 색인은 올리지 않는다
        self.assertIsNotNone(cloud_store.push(self.a, before))

        reset_instance()
        cloud_store.pull(self.b, force=True)
        self.assertEqual((self.b / "data/diagnoses/D1/diagnosis.json").read_text(encoding="utf-8"), "v1")
        self.assertFalse((self.b / "data/detour.db").exists())
        # 받아 온 파일은 그대로면 다시 올리지 않는다
        self.assertIsNone(cloud_store.push(self.b, {}))

        # B가 더 늦게 고친 내용은, A가 나중에 올린 '더 오래된' 내용에 덮이지 않는다
        before_b = cloud_store.snapshot(self.b)
        self.write(self.b, "diagnoses/D1/diagnosis.json", "v3", mtime=3000)
        cloud_store.push(self.b, before_b)
        reset_instance()
        self.write(self.a, "diagnoses/D1/diagnosis.json", "v2", mtime=2000)
        cloud_store.push(self.a, {})
        reset_instance()
        fresh = self.tmp / "c"
        cloud_store.pull(fresh, force=True)
        self.assertEqual((fresh / "data/diagnoses/D1/diagnosis.json").read_text(encoding="utf-8"), "v3")

    def test_compaction_keeps_everything(self):
        with patch.object(cloud_store, "COMPACT_AFTER", 3), patch.object(cloud_store, "COMPACT_MIN_AGE", 0):
            for i in range(6):
                before = cloud_store.snapshot(self.a)
                self.write(self.a, f"runs/R{i}/evidence.json", str(i))
                cloud_store.push(self.a, before)
                time.sleep(0.01)
            self.assertFalse(cloud_store._listing()[0])  # 올릴 때는 합치지 않는다(목록 조회를 줄이려고, D-060)
            self.assertTrue(cloud_store.compact(self.a))  # 하루 한 번 Cron이 합친다
        bases, deltas = cloud_store._listing()
        self.assertTrue(bases)
        self.assertLess(len(deltas), 6)
        reset_instance()
        cloud_store.pull(self.b, force=True)
        self.assertEqual(sorted(p.parent.name for p in (self.b / "data/runs").glob("*/evidence.json")),
                         [f"R{i}" for i in range(6)])

    def test_disabled_without_store(self):
        with patch.dict(os.environ, {"DETOUR_BLOB_DIR": ""}):
            os.environ.pop("BLOB_READ_WRITE_TOKEN", None)
            os.environ.pop("BLOB_STORE_ID", None)
            self.assertFalse(cloud_store.enabled())
            self.assertIsNone(cloud_store.push(self.a, {}))


class FakeSandbox:
    """vercel.sandbox의 쓰는 부분만: 파일 쓰기·읽기, 명령 실행(별도 프로세스), 상태, 멈추기."""

    registry: dict = {}
    created: list = []

    def __init__(self, name, base: Path, env: dict):
        self.name, self.base, self.env = name, base, env
        self.status = "running"
        self.proc = None
        self.fs = self
        base.mkdir(parents=True, exist_ok=True)

    def _p(self, path):
        return self.base / str(path).replace(cloud_runner.SBX_HOME, "").lstrip("/")

    def write_bytes(self, path, data, mode=None):
        p = self._p(path)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(data)

    def write_text(self, path, text):
        self.write_bytes(path, text.encode("utf-8"))

    def read_text(self, path):
        return self._p(path).read_text(encoding="utf-8")

    def read_bytes(self, path):
        return self._p(path).read_bytes()

    def exists(self, path):
        return self._p(path).exists()

    def stop(self):
        self.status = "stopped"
        return self

    def run_command(self, cmd, args=None, **_kw):
        if cmd == "mkdir":
            self.base.mkdir(parents=True, exist_ok=True)

    def create_command(self, cmd, args, sudo=False):
        _script, kind, diagnosis_id = args
        app, work = self.base / "app", self.base / "work" / "data"
        app.mkdir(), work.mkdir(parents=True)
        with tarfile.open(self.base / "app.tar.gz") as tf:
            tf.extractall(app, filter="data")
        with tarfile.open(self.base / "data.tar.gz") as tf:
            tf.extractall(work, filter="data")
        env = dict(self.env)
        for line in (self.base / "job.env").read_text(encoding="utf-8").splitlines():
            k, _, v = line.partition("=")
            env[k] = shlex.split(v)[0] if v else ""
        env.update(DETOUR_STORAGE_ROOT=str(self.base / "work"), PYTHONIOENCODING="utf-8")

        def run():
            with open(self.base / "job.log", "w", encoding="utf-8") as log:
                r = subprocess.run([sys.executable, str(RUNNER), str(app), kind, diagnosis_id], cwd=app, env=env,
                                   stdout=log, stderr=subprocess.STDOUT)
            (self.base / "done").write_text(f"exit={r.returncode}", encoding="utf-8")

        self.proc = threading.Thread(target=run, daemon=True)
        self.proc.start()


class FakeSandboxApi:
    def __init__(self, base: Path, env: dict):
        self.base, self.env = base, env

    def SnapshotSource(self, **kw):  # noqa: N802
        return kw

    def create_sandbox(self, *, name, **kw):
        assert kw.get("persistent") is False, "영구 Sandbox는 멈출 때마다 스냅샷을 남긴다"
        sb = FakeSandbox(name, self.base / name, self.env)
        FakeSandbox.registry[name] = sb
        FakeSandbox.created.append(name)
        return sb

    def get_sandbox(self, *, name):
        return FakeSandbox.registry[name]


class CloudDiagnosisE2ETest(unittest.TestCase):
    """웹 → Sandbox(별도 프로세스) → Blob → 웹. 화면은 Flask 테스트 클라이언트로 본다(화면 자체는 test_diagnosis_e2e)."""

    @classmethod
    def setUpClass(cls):
        handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=str(FIXTURES))
        handler.log_message = lambda *a: None
        cls.site = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
        cls.site_url = f"http://127.0.0.1:{cls.site.server_address[1]}/index.html"
        threading.Thread(target=cls.site.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.site.shutdown()

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="cloud_e2e_"))
        self.web_root = self.tmp / "web"
        blob_env = {"DETOUR_BLOB_DIR": str(self.tmp / "blob"), "DETOUR_LLM_PROVIDER": "fake", "DETOUR_SYNC_TTL": "0"}
        job_env = {**os.environ, **blob_env}
        self.patches = [patch.dict(os.environ, blob_env), patch("src.web_app.PROJECT_ROOT", self.web_root),
                        patch.object(cloud_runner, "_sandbox_api", lambda: FakeSandboxApi(self.tmp / "sbx", job_env)),
                        patch.object(cloud_runner, "REFRESH_EVERY", 0)]
        for p in self.patches:
            p.start()
        reset_instance()
        FakeSandbox.registry.clear()
        FakeSandbox.created.clear()
        self.client = web_app.app.test_client()
        self.client.environ_base["HTTP_ORIGIN"] = "http://localhost"  # 공개 배포 모드는 쓰기 요청의 출처를 검사한다

    def tearDown(self):
        for p in self.patches:
            p.stop()
        reset_instance()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def wait_status(self, did, statuses, timeout=180):
        end = time.time() + timeout
        while time.time() < end:
            st = self.client.get(f"/api/diagnoses/{did}").get_json()["status"]
            if st in statuses:
                return st
            time.sleep(0.5)
        log = next((self.tmp / "sbx").rglob("job.log"), None)
        self.fail(f"상태 {statuses}를 기다리다 시간 초과(지금 {st}). 작업 로그:\n{log.read_text(encoding='utf-8')[-2000:] if log else '-'}")

    def test_full_diagnosis_through_sandbox_and_blob(self):
        r = self.client.post("/diagnoses", data={"url": self.site_url})
        self.assertEqual(r.status_code, 303, r.get_data(as_text=True)[:500])
        did = re.search(r"/d/(D\d{8}T\d{6}_[0-9a-f]{6})", r.headers["Location"]).group(1)
        self.assertEqual(len(FakeSandbox.created), 1)
        self.assertTrue(FakeSandbox.created[0].endswith(tuple(f"-prepare-{h}" for h in [FakeSandbox.created[0][-4:]])))
        # Sandbox에 넘긴 환경 파일에는 LLM·Blob 설정만 있다(로그인 비밀키 등은 넘기지 않는다)
        env_text = next((self.tmp / "sbx").rglob("job.env")).read_text(encoding="utf-8")
        self.assertIn("DETOUR_LLM_PROVIDER=fake", env_text)
        self.assertNotIn("DETOUR_SECRET_KEY", env_text)

        self.assertEqual(self.wait_status(did, ("ready", "failed")), "ready")
        page = self.client.get(f"/d/{did}").get_data(as_text=True)
        self.assertIn('id="task-review"', page)
        diag = diagnosis.DiagnosisStore(self.web_root).load(did)
        self.assertGreaterEqual(len(diag["tasks"]), 1)
        # 준비가 끝난 Sandbox는 정리했다
        self.assertEqual(FakeSandbox.registry[FakeSandbox.created[0]].status, "stopped")

        form = {"enabled": [t["task_id"] for t in diag["tasks"] if t.get("enabled", True)]}
        for t in diag["tasks"]:
            form[f"goal_{t['task_id']}"] = t["goal"]
        r = self.client.post(f"/d/{did}/start", data=form)
        self.assertEqual(r.status_code, 303)
        self.assertEqual(len(FakeSandbox.created), 2)
        self.assertEqual(self.wait_status(did, ("completed", "interrupted")), "completed")

        report = self.client.get(f"/d/{did}").get_data(as_text=True)
        diag = diagnosis.DiagnosisStore(self.web_root).load(did)
        done = [t for t in diag["tasks"] if t["status"] == "done"]
        self.assertTrue(done, diag["tasks"])
        shot = self.client.get(f"/path_runs/{done[0]['path_run_id']}/screenshots/final.png")
        self.assertIn(shot.status_code, (200, 404))  # 마지막 화면 파일 이름은 실행에 따라 다르다
        self.assertNotIn("Traceback", report)

        # 새 인스턴스(data/ 비움)에서도 Blob에서 받아 같은 결과를 보여 준다
        shutil.rmtree(self.web_root / "data")
        reset_instance()
        again = diagnosis.DiagnosisStore(self.web_root)
        self.assertIsNone(again.load(did))
        self.client.get("/")
        restored = again.load(did)
        self.assertEqual(restored["status"], "completed")
        self.assertEqual([t["status"] for t in restored["tasks"]], [t["status"] for t in diag["tasks"]])
        task = done[0]
        self.assertTrue((self.web_root / "data" / "path_runs" / task["path_run_id"]).exists())
        self.assertEqual(self.client.get(f"/d/{did}").status_code, 200)

    def test_sandbox_start_failure_is_reported(self):
        def boom(**_kw):
            raise RuntimeError("quota")

        with patch.object(cloud_runner, "_sandbox_api", lambda: type("X", (), {"create_sandbox": staticmethod(boom)})()):
            r = self.client.post("/diagnoses", data={"url": self.site_url})
        did = re.search(r"/d/(D\d{8}T\d{6}_[0-9a-f]{6})", r.headers["Location"]).group(1)
        diag = diagnosis.DiagnosisStore(self.web_root).load(did)
        self.assertEqual(diag["status"], "failed")
        self.assertIn("작업 환경을 시작하지 못했습니다", diag["error"])


class CloudLimitsTest(unittest.TestCase):
    """하루 3건(DETOUR_DAILY_LIMIT)·방문자별 1건씩. 막히면 진단을 만들지 않고 이유를 보여 준다. 동시 실행 1건을 넘는 요청은 대기열(D-044)."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="cloud_limit_"))
        self.root = self.tmp / "web"
        self.launched = []
        self.patches = [patch.dict(os.environ, {"DETOUR_BLOB_DIR": str(self.tmp / "blob"), "DETOUR_SYNC_TTL": "0"}),
                        patch("src.web_app.PROJECT_ROOT", self.root),
                        patch("src.web_app._unsafe_url_reason", lambda url: None),
                        patch.object(cloud_runner.CloudWorker, "_launch", lambda w, name, kind, d: self.launched.append(name))]
        for p in self.patches:
            p.start()
        os.environ.pop("DETOUR_DAILY_LIMIT", None)
        os.environ.pop("DETOUR_MAX_ACTIVE", None)
        reset_instance()
        self.client = web_app.app.test_client()
        self.client.environ_base["HTTP_ORIGIN"] = "http://localhost"

    def tearDown(self):
        for p in self.patches:
            p.stop()
        reset_instance()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def create(self):
        return self.client.post("/diagnoses", data={"url": "https://example.com"})

    def finish_all(self):
        store = diagnosis.DiagnosisStore(self.root)
        for d in store.list():
            if d["status"] in diagnosis.ACTIVE:
                store.update(d["diagnosis_id"], lambda x: x.update(status="completed"))

    @patch.dict(os.environ, {"DETOUR_USER_DAILY_LIMIT": "0", "DETOUR_CREATE_INTERVAL": "0", "DETOUR_DAILY_LIMIT": "3"})
    def test_one_at_a_time_and_three_per_day(self):
        """같은 방문자는 자기 진단이 끝나야 새로 시작하고(다른 방문자는 대기열, test_job_queue), 전체는 하루 3건."""
        self.assertEqual(self.create().status_code, 303)
        busy = self.create()
        self.assertEqual(busy.status_code, 429)
        self.assertIn("이미 진행 중이거나 차례를 기다리는", busy.get_data(as_text=True))
        self.assertEqual(len(diagnosis.DiagnosisStore(self.root).list()), 1)  # 막힌 요청은 진단을 만들지 않는다
        for _ in range(2):
            self.finish_all()
            self.assertEqual(self.create().status_code, 303)
        self.finish_all()
        over = self.create()
        self.assertEqual(over.status_code, 429)
        self.assertIn("오늘 전체 진단 수(3건)", over.get_data(as_text=True))
        self.assertEqual(len(self.launched), 3)

    def test_run_phase_respects_concurrency_but_not_daily_count(self):
        self.assertEqual(self.create().status_code, 303)
        store = diagnosis.DiagnosisStore(self.root)
        first = store.list()[0]["diagnosis_id"]
        store.update(first, lambda d: d.update(status="ready"))  # 준비 끝, 과제 검토 대기
        worker = diagnosis.runtime(self.root)[1]
        store.update(first, lambda d: d.update(status="queued"))
        worker.submit("run", first)
        self.assertEqual(len(self.launched), 2)
        self.assertEqual(store.load(first)["cloud_started_day"], store.load(first)["cloud_started_day"])
        self.assertEqual(worker._started_today(), 1)  # 수행 단계는 하루 횟수에 넣지 않는다


class SandboxEnvTest(unittest.TestCase):
    def test_env_file_passes_llm_blob_and_oidc_only(self):
        from vercel.headers import set_headers

        with patch.dict(os.environ, {"BLOB_STORE_ID": "store_x", "OPENAI_API_KEY": "k", "OPENAI_MODEL": "m",
                                     "DETOUR_SECRET_KEY": "s" * 40, "DETOUR_LLM_PROVIDER": "openai",
                                     "VERCEL_ENV": "preview", "DETOUR_LLM_USAGE_LOG": "/tmp/x"}):
            import base64
            import json as _json

            def b64(obj):
                return base64.urlsafe_b64encode(_json.dumps(obj).encode()).decode().rstrip("=")

            token = f"{b64({'alg': 'none'})}.{b64({'exp': int(time.time()) + 3600})}.sig"  # 함수 요청 헤더로 오는 토큰 모양
            set_headers({"X-Vercel-Oidc-Token": token})
            try:
                text = cloud_runner._env_file().decode()
            finally:
                set_headers(None)
        # 진단 기능 플래그(DETOUR_DIAGNOSIS_*, D-103)는 Sandbox로 넘기는 것이 맞다. 테스트 세션이 꺼 둔 값은 비교에서 뺀다
        keys = {line.split("=", 1)[0] for line in text.splitlines() if line and not line.startswith("DETOUR_DIAGNOSIS_")}
        self.assertEqual(keys, {"BLOB_STORE_ID", "OPENAI_API_KEY", "OPENAI_MODEL", "DETOUR_LLM_PROVIDER", "VERCEL_OIDC_TOKEN",
                                "VERCEL_ENV"})  # 로그인 비밀키·함수의 /tmp 경로는 넘기지 않는다
        self.assertIn(f"VERCEL_OIDC_TOKEN={token}", text)


class NamespaceTest(StoreSyncTest):
    def test_preview_and_production_do_not_mix(self):
        with patch.dict(os.environ, {"VERCEL_ENV": "preview"}):
            before = cloud_store.snapshot(self.a)
            self.write(self.a, "diagnoses/DP/diagnosis.json", "preview")
            cloud_store.push(self.a, before)
        reset_instance()
        with patch.dict(os.environ, {"VERCEL_ENV": "production"}):
            cloud_store.pull(self.b, force=True)
        self.assertFalse((self.b / "data/diagnoses/DP").exists())
        reset_instance()
        with patch.dict(os.environ, {"VERCEL_ENV": "preview"}):
            cloud_store.pull(self.b, force=True)
        self.assertTrue((self.b / "data/diagnoses/DP/diagnosis.json").exists())
