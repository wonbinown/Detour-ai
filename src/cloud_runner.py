"""Vercel 배포용 진단 실행: 진단 준비·수행을 Vercel Sandbox(마이크로 VM)에서 돌린다. 로컬 실행에서는 쓰지 않는다.

Vercel 함수에는 Chromium이 없고, 응답 뒤에는 멈출 수 있다. 그래서 웹은 작업마다 Sandbox를 하나 만들어
코드·필요한 기록·작업 스크립트를 넣고 바로 응답한다. Sandbox 안에서는 기존 Worker._prepare/_run이 그대로 돈다(src.cloud_job).
- 진행 상황: 진단 화면을 열면(폴링) Sandbox 안의 diagnosis.json을 읽어 온다.
- 결과: 작업이 끝나면 Sandbox가 바뀐 파일을 Blob에 묶음으로 올리고(cloud_store), 웹은 그것을 받아 펼친다.
- 멈추기: 웹이 Sandbox 안에 cancel 파일을 쓰고, 작업은 과제 사이에서 그것을 본다.
"""

from __future__ import annotations

import io
import logging
import os
import re
import secrets
import shlex
import tarfile
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

from . import cloud_store, diagnosis

log = logging.getLogger("detour.cloud")

APP_ROOT = Path(__file__).resolve().parents[1]
SBX_HOME = "/vercel/sandbox"
SBX_WORK = f"{SBX_HOME}/work"             # Sandbox 안의 DETOUR_STORAGE_ROOT
SANDBOX_REQUIREMENTS = ["playwright==1.63.0", "openai==3.22.1", "python-dotenv==1.2.3", "flask==3.1.3", "vercel==0.12.2"]
# Sandbox로 넘기는 환경 변수(LLM·예산·Blob). 파일(job.env, 0600)로 넘기고 화면·로그에는 남기지 않는다
PASS_ENV = re.compile(r"^(OPENAI_|DETOUR_LLM_PROVIDER$|DETOUR_DIAGNOSIS_|BLOB_READ_WRITE_TOKEN$|BLOB_STORE_ID$|VERCEL_ENV$)")
REFRESH_EVERY = 2.0
START_GRACE = 240                          # Sandbox가 사라졌는데 결과가 없으면 이 시간 뒤 중단으로 본다

JOB_SH = r"""#!/bin/bash
# DETOUR 진단 작업(Sandbox 안). 인자: kind diagnosis_id
set -uo pipefail
H=/vercel/sandbox
V=/vercel/detour-venv
cd "$H"
mkdir -p app work/data
tar -xzf app.tar.gz -C app
tar -xzf data.tar.gz -C work/data
if [ ! -x "$V/bin/python" ]; then
  python3 -m venv "$V" && "$V/bin/pip" install -q -r app/requirements-sandbox.txt \
    && "$V/bin/python" -m playwright install-deps chromium >/dev/null \
    && "$V/bin/python" -m playwright install chromium >/dev/null || { echo setup_failed > "$H/done"; }
fi
set -a; . "$H/job.env"; set +a
export DETOUR_STORAGE_ROOT="$H/work" PYTHONIOENCODING=utf-8
cd app && "$V/bin/python" -m src.cloud_job "$1" "$2" > "$H/job.log" 2>&1
echo "exit=$?" >> "$H/done"
"""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def sandbox_name(diagnosis_id: str, kind: str) -> str:
    return f"dx-{diagnosis_id.lower().replace('_', '-')}-{kind}-{secrets.token_hex(2)}"


def _timeout() -> int:
    return int(os.environ.get("DETOUR_SANDBOX_TIMEOUT", "2400"))


def _max_active() -> int:
    """동시에 수행 중인 진단 수 상한(Sandbox 사용량·LLM 비용)."""
    return int(os.environ.get("DETOUR_MAX_ACTIVE", "1"))


def _daily_limit() -> int:
    """하루(한국 시간)에 새로 시작할 수 있는 진단 수. 0이면 제한 없음."""
    return int(os.environ.get("DETOUR_DAILY_LIMIT", "3"))


KST = timezone(timedelta(hours=9))



def code_tarball() -> bytes:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tf:
        for p in sorted((APP_ROOT / "src").glob("*.py")):
            tf.add(p, arcname=f"src/{p.name}")
        req = ("\n".join(SANDBOX_REQUIREMENTS) + "\n").encode()
        info = tarfile.TarInfo("requirements-sandbox.txt")
        info.size = len(req)
        tf.addfile(info, io.BytesIO(req))
    return buf.getvalue()


def related_files(root: Path, diag: dict) -> list:
    """작업에 필요한 기록: 진단 폴더, 관찰 기록과 그 과제 후보·성공 기준, 과제 세트."""
    keys = {diag["diagnosis_id"]}
    for k in (diag.get("observation_run_id"), (diag.get("task_set") or {}).get("set_id")):
        if k:
            keys.add(k)
    out = []
    for rel in cloud_store.snapshot(root):
        parts = rel.split("/")
        if any(p in keys or p.split(".")[0] in keys for p in parts):
            out.append(rel)
    return out


def _env_file() -> bytes:
    env = {k: v for k, v in os.environ.items() if PASS_ENV.match(k)}
    if env.get("BLOB_STORE_ID"):
        # Blob은 OIDC로 인증한다. Sandbox에는 요청 헤더가 없으니 지금 요청의 토큰을 넘긴다
        try:
            from vercel.oidc import get_vercel_oidc_token

            env["VERCEL_OIDC_TOKEN"] = get_vercel_oidc_token()
        except Exception:  # noqa: BLE001 — 없으면 결과를 올리지 못한다(웹이 시간이 지나 실패로 표시)
            log.warning("Sandbox에 넘길 OIDC 토큰을 얻지 못함", exc_info=True)
    lines = [f"{k}={shlex.quote(v)}" for k, v in sorted(env.items())]
    return ("\n".join(lines) + "\n").encode()


def _sandbox_api():
    from vercel.sandbox import sync as sbx

    return sbx


class CloudStore(diagnosis.DiagnosisStore):
    """진행 중인 진단은 읽을 때 Sandbox에서 최신 상태를 받아 온다."""

    def __init__(self, project_root: Path):
        super().__init__(project_root)
        self._checked: dict = {}
        self._stopped: set = set()

    def load(self, diagnosis_id: str) -> dict | None:
        diag = super().load(diagnosis_id)
        if diag and diag["status"] in diagnosis.ACTIVE and diag.get("cloud_job"):
            if time.time() - self._checked.get(diagnosis_id, 0) >= REFRESH_EVERY:
                self._checked[diagnosis_id] = time.time()
                try:
                    diag = self._refresh(diag) or diag
                except Exception:  # noqa: BLE001 — 상태를 못 받아 와도 화면은 지금 기록으로 보여 준다
                    log.exception("진행 상황을 받아 오지 못함: %s", diagnosis_id)
        elif diag and diag.get("cloud_job") and diag["cloud_job"]["sandbox"] not in self._stopped:
            # 결과가 Blob으로 먼저 왔으면 작업 Sandbox가 아직 켜져 있을 수 있다: 이 인스턴스에서 한 번 정리한다
            self._stopped.add(diag["cloud_job"]["sandbox"])
            try:
                sb = _sandbox_api().get_sandbox(name=diag["cloud_job"]["sandbox"])
                if str(getattr(sb.status, "value", sb.status)).lower() in ("pending", "running"):
                    sb.stop()
            except Exception:  # noqa: BLE001 — 이미 없으면 그만
                pass
        return diag

    def _write_synced(self, diagnosis_id: str, text: str) -> None:
        """Sandbox에서 받은 진행 상황을 로컬에 둔다. 수정 시각을 0으로 두어 Blob의 최종 결과가 항상 이긴다."""
        path = self._path(diagnosis_id)
        with self._lock:
            tmp = path.with_suffix(".tmp")
            tmp.write_text(text, encoding="utf-8")
            os.utime(tmp, (0, 0))
            os.replace(tmp, path)
        cloud_store.mark_synced(self.root, path)

    def _refresh(self, diag: dict) -> dict | None:
        import json

        did, job = diag["diagnosis_id"], diag["cloud_job"]
        sbx = _sandbox_api()
        try:
            sb = sbx.get_sandbox(name=job["sandbox"])
            status = str(getattr(sb.status, "value", sb.status)).lower()
        except Exception:  # noqa: BLE001 — 없거나 이미 지워짐
            sb, status = None, "gone"
        if sb is not None and status in ("pending", "running"):
            fs = sb.fs
            done = fs.exists(f"{SBX_HOME}/done")
            if not done:
                remote = f"{SBX_WORK}/data/diagnoses/{did}/diagnosis.json"
                if fs.exists(remote):
                    text = fs.read_text(remote)
                    live = json.loads(text)
                    # 끝난 상태는 결과를 Blob에 다 올린 뒤(done)에 Blob에서 받는다 — 그 전에는 진행 중으로 둔다
                    if live.get("status") in diagnosis.ACTIVE and int(live.get("revision") or 0) > int(diag.get("revision") or 0):
                        self._write_synced(did, text)
                        return live
                return None
            try:
                sb.stop()  # 끝났으면 바로 정리(남은 시간만큼 메모리를 쓰지 않게)
            except Exception:  # noqa: BLE001
                pass
        # 끝났거나 Sandbox가 없음: Blob의 결과를 받는다
        cloud_store.pull(self.root, force=True)
        fresh = diagnosis.DiagnosisStore.load(self, did)
        if fresh and fresh["status"] in diagnosis.ACTIVE and fresh.get("cloud_job", {}).get("sandbox") == job["sandbox"]:
            started = datetime.fromisoformat(job["started_at"])
            if (datetime.now(timezone.utc) - started).total_seconds() > START_GRACE:
                def mark(d):
                    if d["status"] == "preparing":
                        d["status"], d["error"] = "failed", "진단 작업이 결과를 남기지 못하고 끝났습니다. 다시 시도해 주세요."
                    else:
                        diagnosis._mark_interrupted(d, "worker_error")
                return self.update(did, mark)
        return fresh


class CloudWorker:
    """diagnosis.Worker와 같은 모양(submit·request_cancel·cancel_requested·position). 작업마다 Sandbox 하나."""

    def __init__(self, store: CloudStore, engine: diagnosis.Engine):
        self.store, self.engine = store, engine
        self._lock = threading.Lock()

    def position(self, diagnosis_id: str) -> int:
        return 0

    def _cancel_path(self, diagnosis_id: str) -> Path:
        return self.store.dir(diagnosis_id) / "cancel_requested"

    def cancel_requested(self, diagnosis_id: str) -> bool:
        diag = diagnosis.DiagnosisStore.load(self.store, diagnosis_id)
        return bool(diag and diag["status"] in diagnosis.ACTIVE and self._cancel_path(diagnosis_id).exists())

    def request_cancel(self, diagnosis_id: str) -> None:
        diag = diagnosis.DiagnosisStore.load(self.store, diagnosis_id)
        p = self._cancel_path(diagnosis_id)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(_now(), encoding="utf-8")
        job = (diag or {}).get("cloud_job")
        if job:
            try:
                _sandbox_api().get_sandbox(name=job["sandbox"]).fs.write_text(f"{SBX_HOME}/cancel", _now())
            except Exception:  # noqa: BLE001 — Sandbox가 이미 끝났으면 멈출 것도 없다
                log.warning("멈추기 요청을 Sandbox에 전하지 못함: %s", diagnosis_id)

    def _active_count(self, exclude: str = "") -> int:
        """지금 Sandbox에서 돌고 있는 진단 수. 제한 시간이 지난 작업은 끝난 것으로 본다(Sandbox도 그때 꺼진다)."""
        horizon = datetime.now(timezone.utc) - timedelta(seconds=_timeout() + 60)
        return sum(1 for d in self.store.list(limit=200)
                   if d["diagnosis_id"] != exclude and d["status"] in diagnosis.ACTIVE and d.get("cloud_job")
                   and datetime.fromisoformat(d["cloud_job"]["started_at"]) > horizon)

    def _started_today(self) -> int:
        today = datetime.now(KST).date().isoformat()
        return sum(1 for d in self.store.list(limit=500) if d.get("cloud_started_day") == today)

    def start_blocked_reason(self, exclude: str = "") -> str | None:
        """새 진단을 지금 시작할 수 없으면 그 이유(화면에 그대로 보인다)."""
        limit = _daily_limit()
        if limit and self._started_today() >= limit:
            return f"오늘 진단 가능 횟수({limit}건)를 모두 사용했습니다. 내일(한국 시간 0시 이후) 다시 시도해 주세요."
        if self._active_count(exclude) >= _max_active():
            return "지금 다른 진단이 진행 중입니다. 진행 중인 진단이 끝난 뒤 다시 시도해 주세요."
        return None

    def submit(self, kind: str, diagnosis_id: str) -> None:
        name = sandbox_name(diagnosis_id, kind)
        try:
            self._cancel_path(diagnosis_id).unlink()
        except OSError:
            pass
        with self._lock:
            cloud_store.pull(self.store.root, force=True)  # 다른 인스턴스가 방금 시작한 진단까지 세고 판단한다
            if kind == "prepare":
                reason = self.start_blocked_reason(exclude=diagnosis_id)
            else:  # 이미 시작한 진단의 수행·이어서 수행: 하루 횟수는 세지 않고 동시 실행만 본다
                reason = ("지금 다른 진단이 진행 중입니다. 진행 중인 진단이 끝난 뒤 다시 시도해 주세요."
                          if self._active_count(exclude=diagnosis_id) >= _max_active() else None)
            if reason:
                return self._fail(diagnosis_id, kind, reason)

            def mark(d):
                d["cloud_job"] = {"sandbox": name, "kind": kind, "started_at": _now()}
                if kind == "prepare" and not d.get("cloud_started_day"):
                    d["cloud_started_day"] = datetime.now(KST).date().isoformat()

            diag = self.store.update(diagnosis_id, mark)
        if diag is None:
            return None
        try:
            self._launch(name, kind, diag)
        except Exception as e:  # noqa: BLE001
            log.exception("Sandbox를 시작하지 못함: %s", diagnosis_id)
            self._fail(diagnosis_id, kind, f"진단 작업 환경을 시작하지 못했습니다({type(e).__name__}). 잠시 뒤 다시 시도해 주세요.")
        return None

    def _fail(self, diagnosis_id: str, kind: str, message: str) -> None:
        def mark(d):
            d.pop("cloud_job", None)
            if kind == "prepare":
                d["status"], d["error"] = "failed", message
            else:
                diagnosis._mark_interrupted(d, "worker_error")
                d["error"] = message
        self.store.update(diagnosis_id, mark)

    def _launch(self, name: str, kind: str, diag: dict) -> None:
        sbx = _sandbox_api()
        root = self.store.root
        # persistent=False: 기본(영구)은 멈출 때마다 약 1.5GB 스냅샷을 남긴다 — Hobby 스냅샷 저장(평생 15GB)을 금방 채운다
        kwargs = {"name": name, "execution_time_limit": _timeout(), "destroy": False, "persistent": False,
                  "tags": {"app": "detour", "kind": kind}}
        snap = os.environ.get("DETOUR_SANDBOX_SNAPSHOT")
        if snap:
            kwargs["source"] = sbx.SnapshotSource(snapshot_id=snap)
        sb = sbx.create_sandbox(**kwargs)
        sb.run_command("mkdir", ["-p", SBX_HOME])  # 비영구 Sandbox에는 이 폴더가 처음에 없다
        fs = sb.fs
        fs.write_bytes(f"{SBX_HOME}/app.tar.gz", code_tarball())
        fs.write_bytes(f"{SBX_HOME}/data.tar.gz", cloud_store.tar_files(root, related_files(root, diag)))
        fs.write_bytes(f"{SBX_HOME}/job.env", _env_file(), mode=0o600)
        fs.write_bytes(f"{SBX_HOME}/job.sh", JOB_SH.encode(), mode=0o755)
        sb.create_command("bash", [f"{SBX_HOME}/job.sh", kind, diag["diagnosis_id"]], sudo=True)


def make_runtime(project_root: Path) -> tuple:
    store = CloudStore(project_root)
    return store, CloudWorker(store, diagnosis.Engine(project_root))
