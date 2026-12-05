"""Vercel 배포용 진단 실행: 진단 준비·수행을 Vercel Sandbox(마이크로 VM)에서 돌린다. 로컬 실행에서는 쓰지 않는다.

Vercel 함수에는 Chromium이 없고, 응답 뒤에는 멈출 수 있다. 그래서 웹은 작업마다 Sandbox를 하나 만들어
코드·필요한 기록·작업 스크립트를 넣고 바로 응답한다. Sandbox 안에서는 기존 Worker._prepare/_run이 그대로 돈다(src.cloud_job).
- 진행 상황: 진단 화면을 열면(폴링) Sandbox 안의 diagnosis.json을 읽어 온다.
- 결과: 작업이 끝나면 Sandbox가 바뀐 파일을 Blob에 묶음으로 올리고(cloud_store), 웹은 그것을 받아 펼친다.
- 멈추기: 웹이 Sandbox 안에 cancel 파일을 쓰고, 작업은 과제 사이에서 그것을 본다.
"""

from __future__ import annotations

import io
import json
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
# D-069: 작업 환경 준비(코드 풀기·설치) 한도. 정상은 약 35~45초다. 2026-11-23 저녁에 이 단계가 10~26분 걸려
# 준비 한도(15분)까지 결과 없이 기다린 일이 있었다. 넘으면 바로 멈추고 이유를 남긴다(결과가 없으니 이용 횟수는 돌려준다, D-058)
SETUP_LIMIT = int(os.environ.get("DETOUR_SANDBOX_SETUP_LIMIT", "120"))
SETUP_SLOW_ERROR = "진단 작업 환경을 준비하는 데 너무 오래 걸려 멈췄습니다. DETOUR AI 쪽 문제입니다. 잠시 뒤 다시 시도해 주세요."

JOB_SH = r"""#!/bin/bash
# DETOUR 진단 작업(Sandbox 안). 인자: kind diagnosis_id
set -uo pipefail
H=/vercel/sandbox
V=/vercel/detour-venv
cd "$H"
mkdir -p app work/data
tar -xzf app.tar.gz -C app
tar -xzf data.tar.gz -C work/data
date +%s > "$H/setup_started"   # D-069: 준비(설치) 시작 — 웹이 SETUP_LIMIT 넘게 끝나지 않으면 멈춘다
if [ ! -x "$V/bin/python" ]; then
  python3 -m venv "$V" && "$V/bin/pip" install -q -r app/requirements-sandbox.txt \
    && "$V/bin/python" -m playwright install-deps chromium >/dev/null \
    && "$V/bin/python" -m playwright install chromium >/dev/null || { echo setup_failed > "$H/done"; }
fi
date +%s > "$H/setup_done"
set -a; . "$H/job.env"; set +a
export DETOUR_STORAGE_ROOT="$H/work" PYTHONIOENCODING=utf-8
cd app && "$V/bin/python" -m src.cloud_job "$1" "$2" > "$H/job.log" 2>&1
echo "exit=$?" >> "$H/done"
"""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def sandbox_name(diagnosis_id: str, kind: str) -> str:
    return f"dx-{diagnosis_id.lower().replace('_', '-')}-{kind}-{secrets.token_hex(2)}"


def _timeout(kind: str = "run") -> int:
    """Sandbox 제한 시간. 끝난 Sandbox가 남아 있으면 메모리(Hobby 420 GB-시간/월)를 쓰므로 준비는 짧게 둔다."""
    if kind == "prepare":
        return int(os.environ.get("DETOUR_SANDBOX_TIMEOUT_PREPARE", "900"))
    return int(os.environ.get("DETOUR_SANDBOX_TIMEOUT", "2400"))


def _is_preview() -> bool:
    """개발자 시험 환경(Preview 또는 가짜 LLM). 일반 사용자 한도와 따로 센다."""
    return (os.environ.get("VERCEL_ENV") == "preview"
            or os.environ.get("DETOUR_LLM_PROVIDER", "").strip().lower() == "fake")


# 한 달 자원 예산(D-045): Hobby Sandbox Active CPU 5시간/월의 80% = 14,400초. 실측 진단 1건(준비+수행) 평균 99초
# (2026-11-04, 5건 86~123초)를 넉넉히 120초로 잡으면 120건. Preview(개발자 시험)와 Production(사용자)이 같은 Hobby 한도를
# 함께 쓰므로 나눈다: Production 100, Preview 20. 하루 한도는 한 달 몫이 하루에 다 쓰이지 않게 하는 안전장치(월 예산의 1/10).
def _monthly_limit() -> int:
    return int(os.environ.get("DETOUR_MONTHLY_LIMIT", "20" if _is_preview() else "100"))


def _max_active() -> int:
    """동시에 수행 중인 진단 수 상한(서로 다른 사용자의 진단이 동시에 돈다, D-058). 자리는 Blob 원자적 쓰기(slot-n)로
    모든 인스턴스가 함께 센다. 기본 3: Hobby Sandbox 동시 10개·vCPU 할당 분당 20개(기본 2 vCPU × 3 = 6) 안.
    한 달 Active CPU(5시간)는 동시 수가 아니라 _monthly_limit가 지킨다."""
    return int(os.environ.get("DETOUR_MAX_ACTIVE", "3"))


def _daily_limit() -> int:
    """전체(모든 사용자) 하루 새 진단 수 — 한 달 자원 예산이 하루에 다 쓰이지 않게 하는 안전장치. 0이면 제한 없음.
    예전 기본 '하루 3건'(OpenAI 비용 상한)은 없앴다(D-045). 기본은 한 달 예산의 1/10(Production 10, Preview 20)."""
    default = "20" if _is_preview() else str(max(1, _monthly_limit() // 10))
    return int(os.environ.get("DETOUR_DAILY_LIMIT", default))


def _user_daily_limit() -> int:
    """로그인하지 않은 방문자(브라우저 쿠키) 한 명의 하루 진단 수. 0이면 제한 없음. Preview(개발자 시험)는 기본 없음."""
    return int(os.environ.get("DETOUR_USER_DAILY_LIMIT", "0" if _is_preview() else "3"))


def _member_daily_limit() -> int:
    """로그인한 계정 하나의 하루 진단 수(D-058). 0이면 제한 없음. 전체 예산(_daily_limit·_monthly_limit)이 먼저 닿으면 그날은 마감된다."""
    return int(os.environ.get("DETOUR_MEMBER_DAILY_LIMIT", "0" if _is_preview() else "30"))


def _attempt_cap(limit: int) -> int:
    """결과를 못 받아 돌려준 횟수를 포함한 하루 시작 수 상한 — 실패를 되풀이하며 자원을 쓰는 것을 막는다(한도의 2배)."""
    return limit * 2


def _max_waiting() -> int:
    """차례를 기다리는 진단 수 상한(대기열이 끝없이 길어지지 않게)."""
    return int(os.environ.get("DETOUR_MAX_WAITING", "10"))


def _min_interval() -> int:
    """같은 방문자가 새 진단을 연달아 만들 수 있는 최소 간격(초) — 반복 요청 차단. Preview는 기본 없음."""
    return int(os.environ.get("DETOUR_CREATE_INTERVAL", "0" if _is_preview() else "60"))


KST = timezone(timedelta(hours=9))


def _system_failure() -> dict:
    """준비 단계가 DETOUR 쪽 원인으로 실패했다는 표시(diagnosis.failure_record와 같은 키)."""
    return {"error_kind": "service", "error_label": diagnosis.FAILURE_LABELS["service"], "error_retry": True}


def no_result(d: dict) -> bool:
    """유효한 결과 없이 끝난 진단(D-058): 준비 실패(사이트 접속 차단·브라우저·Sandbox·OpenAI·저장 오류 등 원인 무관),
    또는 끝났거나 멈췄는데 판정까지 마친 과제가 하나도 없다. 이런 진단은 이용 횟수에서 빼 준다.
    과제가 하나라도 끝났으면(성공·실패 무관) 정상 이용 1회다. 아직 진행·검토 중이면 쓰는 중으로 센다.
    사이트의 자동화 차단 화면에서 멈춘 과제(blocked_by_site)는 시험하지 못한 과제라 '끝난 과제'로 세지 않는다
    (D-064: 준비 단계의 접속 차단을 환불하는 것과 같은 기준)."""
    if d.get("status") == "failed":
        return True
    if d.get("status") in ("completed", "interrupted"):
        return not any(t.get("status") == "done" and t.get("executor_status") != "blocked_by_site" for t in d.get("tasks") or [])
    return False


def quota_owner(d: dict) -> str | None:
    """이용 횟수를 세는 주인: 로그인했으면 계정(u:<id>), 아니면 브라우저의 익명 공간. 예전 기록은 공간으로 센다."""
    return d.get("quota_owner") or d.get("workspace_id")
QUEUE_TICK = 10.0      # 대기 화면이 열려 있을 때 이 인스턴스가 할당을 다시 시도하는 간격(초)
LAUNCH_GRACE = 300     # 자리를 잡고 이만큼 지났는데 그 Sandbox가 돌고 있지 않으면 버려진 자리로 보고 회수한다

# ── 대기열(D-044) ──
# 상태는 진단 기록에 둔다: diag["job"] = {kind, seq, state: waiting|assigned|cancelled, enqueued_at}.
# 원자적 할당은 Blob의 '이미 있으면 실패' 쓰기로만 한다(cloud_store.create_exclusive):
#   queue/<환경>/slot-<n>.json   동시 실행 자리(DETOUR_MAX_ACTIVE개). 해제는 ETag 조건부 삭제.
#   queue/<환경>/claim/<진단>-<kind>-<seq>.json   같은 작업을 두 인스턴스가 띄우지 않게. 지우지 않는다.
#   queue/<환경>/day/<한국 날짜>/<n>.json   하루 전체 진단 수 상한(DETOUR_DAILY_LIMIT)을 원자적으로.
# 대기 화면의 폴링은 동기화된 기록만 읽는다(Blob 쓰기 없음). Blob 쓰기는 실제 할당·하루 한도 확인 때만 한다.


def _q(path: str) -> str:
    return f"queue/{os.environ.get('VERCEL_ENV') or 'local'}/{path}"


def _waiting(d: dict) -> bool:
    return d["status"] in diagnosis.ACTIVE and (d.get("job") or {}).get("state") == "waiting"


def release(job: dict | None) -> bool:
    """실행 자리를 돌려준다(ETag가 같을 때만). 웹·Sandbox 어디서 불러도 된다. 지웠으면 True."""
    if not job or not job.get("slot"):
        return False
    try:
        return cloud_store.delete_if(job["slot"], job.get("slot_etag"))
    except Exception:  # noqa: BLE001 — 못 지우면 만료 시각에 회수된다
        log.warning("실행 자리를 돌려주지 못함: %s", job.get("slot"), exc_info=True)
        return False



def code_tarball() -> bytes:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tf:
        for p in sorted((APP_ROOT / "src").glob("*.py")):
            tf.add(p, arcname=f"src/{p.name}")
        # UXA-01: 규칙 검사용 axe-core(고정 버전·원본 그대로, MPL-2.0 고지 포함). 관찰이 Sandbox 안에서 돌기 때문에 함께 보낸다
        for name in ("axe.min.js", "LICENSE"):
            p = APP_ROOT / "src" / "vendor" / "axe_core" / name
            if p.exists():
                tf.add(p, arcname=f"src/vendor/axe_core/{name}")
        # UXA-03: AI 화면 분석이 Sandbox 안에서 지침 카드로 제안을 검증한다(Preview 실측에서 빠진 것을 발견, 2026-12-05)
        for p in sorted((APP_ROOT / "src" / "knowledge").glob("ux_cards_*.json")):
            tf.add(p, arcname=f"src/knowledge/{p.name}")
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


def _env_file(extra: dict | None = None) -> bytes:
    env = {k: v for k, v in os.environ.items() if PASS_ENV.match(k)}
    if cloud_store.neon_mode():
        # INFRA-01: Sandbox(외부 사이트를 여는 브라우저가 도는 곳)에는 저장소 자격 증명을 주지 않는다.
        # Blob 설정·OIDC 토큰을 넘기지 않고, 결과는 작업별 1회용 토큰으로 웹에 보낸다
        env = {k: v for k, v in env.items() if not k.startswith("BLOB_")}
        env["DETOUR_STORAGE"] = "neon"
        env.update(extra or {})
        lines = [f"{k}={shlex.quote(v)}" for k, v in sorted(env.items())]
        return ("\n".join(lines) + "\n").encode()
    env.update(extra or {})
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
        self._released: set = set()
        self.on_finished = None  # 작업 하나가 끝나면 부른다(CloudWorker.dispatch: 다음 대기 작업 할당)

    def _finished(self, job: dict | None) -> None:
        """끝난 작업의 실행 자리를 돌려주고 다음 차례를 부른다. 인스턴스마다 한 번만."""
        if not job or job.get("sandbox") in self._released:
            return
        self._released.add(job.get("sandbox"))
        release(job)
        if self.on_finished:
            self.on_finished()

    def update_recorded(self, diagnosis_id: str, fn) -> dict | None:
        """Sandbox 상태를 받아 오지 않고 저장된 기록만으로 읽기-수정-쓰기. 새 작업을 접수할 때 쓴다.
        그 순간 남아 있는 cloud_job은 이미 끝난 이전 단계(준비·중단된 수행)의 기록이다. update()는 load()로 진행 상황을
        받아 오는데, 상태가 막 queued로 바뀐 진단에서 그 기록을 보면 '결과 없이 사라진 작업'(START_GRACE 지남)으로 오인해
        방금 시작한 수행을 시작도 하기 전에 중단으로 바꿨다(2026-11-15 K-MOOC: 준비 시작 4분 뒤 수행 시작 → 과제 5개 모두 중단)."""
        with self._lock:
            diag = diagnosis.DiagnosisStore.load(self, diagnosis_id)
            if diag is None:
                return None
            fn(diag)
            self.save(diag)
            return diag

    def list_recorded(self, limit: int = 50) -> list:
        """저장된 기록만 읽는 목록(Sandbox 진행 상황을 받아 오지 않는다). 누구나 여는 화면의 집계용."""
        base = self.root / "data" / "diagnoses"
        if not base.exists():
            return []
        names = sorted((p.name for p in base.iterdir() if p.is_dir() and diagnosis.valid_id(p.name)), reverse=True)[:limit]
        return [d for d in (diagnosis.DiagnosisStore.load(self, n) for n in names) if d]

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
            if diag["status"] not in diagnosis.ACTIVE:
                self._finished(diag["cloud_job"])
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
            if not done and self._setup_too_slow(fs, job):
                return self._stop_slow_setup(did, sb, job)
            if not done:
                remote = f"{SBX_WORK}/data/diagnoses/{did}/diagnosis.json"
                if fs.exists(remote):
                    from . import neon_store
                    # Sandbox가 쓴 진행 상황을 받되 소유·공개·공유·이용 횟수·대기열 값은 웹의 것을 지킨다(INFRA-01)
                    live = neon_store.merge_job_diag(diag, json.loads(fs.read_text(remote)))
                    # 끝난 상태는 결과를 다 올린 뒤(done)에 저장소에서 받는다 — 그 전에는 진행 중으로 둔다
                    if live.get("status") in diagnosis.ACTIVE and int(live.get("revision") or 0) > int(diag.get("revision") or 0):
                        self._write_synced(did, json.dumps(live, ensure_ascii=False, indent=2))
                        return live
                return None
            if cloud_store.neon_mode():
                self._ingest_from_sandbox(did, sb)  # 결과 전송이 실패했으면 웹이 Sandbox 파일에서 직접 가져온다
            try:
                sb.stop()  # 끝났으면 바로 정리(남은 시간만큼 메모리를 쓰지 않게)
            except Exception:  # noqa: BLE001
                pass
        # 끝났거나 Sandbox가 없음: Blob의 결과를 받는다
        cloud_store.pull(self.root, force=True, blob=True)  # Sandbox가 올린 묶음은 Neon 색인에 없으므로 Blob 목록을 본다(D-060)
        fresh = diagnosis.DiagnosisStore.load(self, did)
        if fresh and fresh["status"] in diagnosis.ACTIVE and (fresh.get("cloud_job") or {}).get("sandbox") == job["sandbox"]:
            started = datetime.fromisoformat(job["started_at"])
            if (datetime.now(timezone.utc) - started).total_seconds() > START_GRACE:
                def mark(d):  # 비정상 종료: 결과 없이 Sandbox가 사라졌다 → 안전하게 실패·중단으로 두고 자리를 돌려준다
                    if d["status"] == "preparing":
                        d["status"], d["error"] = "failed", "진단 작업이 결과를 남기지 못하고 끝났습니다. 다시 시도해 주세요."
                        d.update(_system_failure())
                    else:
                        diagnosis._mark_interrupted(d, "job_lost")
                    if d.get("job"):
                        d["job"]["state"] = "failed"
                fresh = self.update(did, mark)
                self._finished(job)
            return fresh
        self._finished(job)
        return fresh

    @staticmethod
    def _setup_too_slow(fs, job: dict) -> bool:
        """준비(설치)가 SETUP_LIMIT 넘게 끝나지 않았는가. 시작 기록이 아직 없으면 Sandbox 배정 시각부터 센다(명령이 시작조차 못 한 경우)."""
        try:
            if fs.exists(f"{SBX_HOME}/setup_done"):
                return False
            started = None
            if fs.exists(f"{SBX_HOME}/setup_started"):
                started = datetime.fromtimestamp(int(fs.read_text(f"{SBX_HOME}/setup_started").strip()), timezone.utc)
        except Exception:  # noqa: BLE001 — 읽기 실패는 다음 확인 때 다시 본다
            return False
        if started is None:
            started = datetime.fromisoformat(job["started_at"])
        return (datetime.now(timezone.utc) - started).total_seconds() > SETUP_LIMIT

    def _stop_slow_setup(self, did: str, sb, job: dict) -> dict | None:
        """준비가 너무 늦은 Sandbox를 멈추고 진단을 실패(준비)·중단(수행)으로 둔다. 사이트·AI 문제로 판정하지 않는다."""
        try:
            sb.stop()
        except Exception:  # noqa: BLE001
            pass

        def mark(d):
            if (d.get("cloud_job") or {}).get("sandbox") != job["sandbox"]:
                return  # 그사이 다른 작업으로 바뀌었다
            if d["status"] == "preparing":
                d["status"], d["error"] = "failed", SETUP_SLOW_ERROR
                d.update(_system_failure(), error_detail="setup_slow")
            else:
                diagnosis._mark_interrupted(d, "setup_slow")
            if d.get("job"):
                d["job"]["state"] = "failed"
        fresh = self.update(did, mark)
        self._finished(job)
        return fresh

    def _ingest_from_sandbox(self, did: str, sb) -> bool:
        """neon 모드 예비 경로: Sandbox가 남긴 result.tar.gz·result.json을 웹이 읽어 반영한다(같은 검사를 거친다).
        이미 반영됐으면(committed_at) 아무것도 하지 않는다. 반영했으면 True."""
        from . import neon_store

        raw = neon_store.load_record(self.root, f"diagnoses/{did}/diagnosis.json")
        current = json.loads(raw) if raw else None
        job = (current or {}).get("cloud_job") or {}
        if not current or job.get("committed_at") or not job.get("token_hash"):
            return False
        fs = sb.fs
        try:
            if not fs.exists(f"{SBX_HOME}/result.json"):
                log.warning("작업 결과 파일이 없음: %s", did)
                return False
            manifest = json.loads(fs.read_text(f"{SBX_HOME}/result.json"))
            blob = fs.read_bytes(f"{SBX_HOME}/result.tar.gz")
            neon_store.stage_upload(self.root, job["token_hash"], blob)
            neon_store.commit_job(self.root, did, current, job["token_hash"], manifest)
        except neon_store.JobRejected as e:
            log.warning("Sandbox 결과를 받지 않음: %s %s", did, e)
            return False
        except Exception as e:  # noqa: BLE001
            cloud_store.note_error(e)
            log.exception("Sandbox 결과를 가져오지 못함: %s", did)
            return False
        log.info("Sandbox 결과를 웹이 직접 가져옴: %s", did)
        return True


def callback_base() -> str:
    """Sandbox가 결과를 보낼 웹 주소. DETOUR_CALLBACK_BASE > 운영 도메인(VERCEL_PROJECT_PRODUCTION_URL) > 지금 요청의 주소 > 배포 주소.
    비어 있으면 Sandbox는 보내지 않고 파일로만 남긴다(웹이 작업 끝을 볼 때 직접 가져온다)."""
    explicit = os.environ.get("DETOUR_CALLBACK_BASE")
    if explicit is not None:
        return explicit.rstrip("/")
    if os.environ.get("VERCEL_ENV") == "production" and os.environ.get("VERCEL_PROJECT_PRODUCTION_URL"):
        return "https://" + os.environ["VERCEL_PROJECT_PRODUCTION_URL"].strip("/")
    try:
        from flask import has_request_context, request

        if has_request_context() and os.environ.get("VERCEL"):
            return request.url_root.rstrip("/").replace("http://", "https://", 1)
    except Exception:  # noqa: BLE001
        pass
    if os.environ.get("VERCEL_URL"):
        return "https://" + os.environ["VERCEL_URL"]
    return ""


def stop_sandbox(name: str | None) -> None:
    """작업이 끝난 Sandbox를 멈춘다(neon 모드에는 Sandbox에 자격 증명이 없어 스스로 멈추지 못한다). 실패해도 제한 시간에 꺼진다."""
    if not name:
        return
    try:
        sb = _sandbox_api().get_sandbox(name=name)
        if str(getattr(sb.status, "value", sb.status)).lower() in ("pending", "running"):
            sb.stop()
    except Exception:  # noqa: BLE001
        log.warning("Sandbox를 멈추지 못함: %s", name, exc_info=True)


class CloudWorker:
    """diagnosis.Worker와 같은 모양(submit·request_cancel·cancel_requested·position). 작업마다 Sandbox 하나.

    submit은 거절하지 않고 대기열에 넣는다(D-044). 실행 자리가 비면 dispatch가 가장 먼저 들어온 작업부터 원자적으로 할당한다.
    dispatch를 부르는 때: 접수 직후, 작업이 끝난 것을 알았을 때, 대기 화면이 상태를 물을 때(인스턴스마다 QUEUE_TICK초에 한 번)."""

    def __init__(self, store: CloudStore, engine: diagnosis.Engine):
        self.store, self.engine = store, engine
        self._lock = threading.Lock()
        self._dispatch_lock = threading.Lock()
        self._last_tick = 0.0
        self._tokens: dict = {}  # Sandbox 이름 → 결과 전송 토큰 원문(_assign에서 만들어 _launch에서 job.env로만 넘기고 지운다)
        store.on_finished = self.dispatch

    def position(self, diagnosis_id: str) -> int:
        """앞에 있는 진단 수(실행 중 + 먼저 들어온 대기). 숫자만 — 다른 방문자의 진단 정보는 내지 않는다."""
        diags = self.store.list(limit=500)
        me = next((d for d in diags if d["diagnosis_id"] == diagnosis_id), None)
        if not me or not _waiting(me):
            return 0
        mine = me["job"]["enqueued_at"]
        ahead = sum(1 for d in diags if _waiting(d) and d["job"]["enqueued_at"] < mine)
        return ahead + self._active_count()

    def tick(self, diagnosis_id: str = "") -> None:
        """대기 화면의 상태 물음: 기다리는 작업이 있으면 가끔 할당을 다시 시도한다(Blob 쓰기는 자리가 비어 보일 때만)."""
        if time.time() - self._last_tick < QUEUE_TICK:
            return
        self._last_tick = time.time()
        if any(_waiting(d) for d in self.store.list(limit=500)):
            self.dispatch()

    def _cancel_path(self, diagnosis_id: str) -> Path:
        return self.store.dir(diagnosis_id) / "cancel_requested"

    def cancel_requested(self, diagnosis_id: str) -> bool:
        diag = diagnosis.DiagnosisStore.load(self.store, diagnosis_id)
        return bool(diag and diag["status"] in diagnosis.ACTIVE and self._cancel_path(diagnosis_id).exists())

    def request_cancel(self, diagnosis_id: str) -> None:
        diag = diagnosis.DiagnosisStore.load(self.store, diagnosis_id)
        if diag and _waiting(diag):  # 아직 차례가 오지 않았다: 바로 취소(자리를 잡은 적이 없으니 돌려줄 것도 없다)
            def mark(d):
                if _waiting(d):
                    diagnosis._mark_interrupted(d, "user_cancel")
                    d["job"]["state"] = "cancelled"
            self.store.update(diagnosis_id, mark)
            return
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

    def _started_this_month(self) -> int:
        month = datetime.now(KST).strftime("%Y-%m")
        return sum(1 for d in self.store.list(limit=2000) if str(d.get("cloud_started_day") or "").startswith(month))

    def _started_today(self, workspace: str | None = None, records: list | None = None) -> int:
        """오늘 시작한 진단 수(실패 포함). 전체 자원 예산(_daily_limit)은 이 수로 센다 — 실패해도 Sandbox를 썼다."""
        today = datetime.now(KST).date().isoformat()
        return sum(1 for d in (self.store.list(limit=500) if records is None else records) if d.get("cloud_started_day") == today
                   and (workspace is None or d.get("workspace_id") == workspace))

    @staticmethod
    def _owner_today(records: list, owner: str) -> tuple[int, int]:
        """(이용 횟수, 시작 수). 이용 횟수는 결과를 못 받은 진단을 뺀 수. 기록에서 매번 다시 계산하므로
        복구가 두 번 일어나거나 다른 사람 횟수에 영향을 주지 않는다."""
        today = datetime.now(KST).date().isoformat()
        mine = [d for d in records if d.get("cloud_started_day") == today and quota_owner(d) == owner]
        return sum(1 for d in mine if not no_result(d)), len(mine)

    def quota_today(self, owner: str | None, member: bool = False) -> dict | None:
        """새 진단 화면에 미리 보여 줄 하루 한도. 한도가 없거나 주인을 모르면 None. 홈 화면용: Sandbox 조회 없이 기록만 읽는다."""
        limit = _member_daily_limit() if member else _user_daily_limit()
        if not limit or not owner:
            return None
        records = self.store.list_recorded(limit=500)
        used, _ = self._owner_today(records, owner)
        today = datetime.now(KST).date().isoformat()
        pending = sum(1 for d in records if d.get("cloud_started_day") == today and quota_owner(d) == owner
                      and d.get("status") not in ("failed", "completed", "interrupted"))  # 결과 전: 1회를 맡아 둔다
        return {"limit": limit, "used": min(used, limit), "left": max(0, limit - used), "member": member,
                "member_limit": _member_daily_limit(), "pending": pending}

    def start_blocked_reason(self, exclude: str = "", workspace: str | None = None, owner: str | None = None,
                             member: bool = False) -> str | None:
        """새 진단을 받을 수 없으면 그 이유(화면에 그대로 보인다). 다른 진단이 돌고 있다는 이유로는 막지 않는다 — 대기열에 넣는다.
        전체 하루 한도·대기열 길이, 그리고 방문자(공간)별: 진행·대기 중 1건, 하루 한도, 연속 요청 간격."""
        monthly = _monthly_limit()
        if monthly and self._started_this_month() >= monthly:
            return ("이번 달 무료 실행 자원으로 할 수 있는 진단을 모두 사용했습니다. 서비스가 멈추지 않도록 새 진단을 받지 않습니다. "
                    "다음 달 1일(한국 시간)부터 다시 시작할 수 있습니다.")
        limit = _daily_limit()
        if limit and self._started_today() >= limit:
            return (f"오늘 전체 진단 수({limit}건)가 찼습니다. 한 달 무료 자원을 나눠 쓰기 위한 제한입니다. "
                    "내일(한국 시간 0시 이후) 다시 시도해 주세요.")
        diags = [d for d in self.store.list(limit=500) if d["diagnosis_id"] != exclude]
        if sum(1 for d in diags if _waiting(d)) >= _max_waiting():
            return "지금 차례를 기다리는 진단이 많습니다. 잠시 뒤 다시 시도해 주세요."
        if workspace:
            mine = [d for d in diags if d.get("workspace_id") == workspace]
            if any(d["status"] in diagnosis.ACTIVE for d in mine):
                return "이미 진행 중이거나 차례를 기다리는 진단이 있습니다. 그 진단이 끝난 뒤 새 진단을 시작해 주세요."
            ulimit = _member_daily_limit() if member else _user_daily_limit()
            if ulimit:
                used, attempts = self._owner_today(diags, owner or workspace)
                if used >= ulimit:
                    return (f"오늘 AI 진단 {ulimit}회를 모두 사용했습니다. 한국 시간 0시에 다시 채워집니다."
                            + ("" if member or not _member_daily_limit() else f" 로그인하면 하루 최대 {_member_daily_limit()}회 진단할 수 있습니다."))
                if attempts >= _attempt_cap(ulimit):
                    return (f"오늘 결과를 받지 못한 시도를 포함해 진단을 {attempts}번 시작했습니다. 서비스 자원을 지키기 위해 "
                            "오늘은 더 시작할 수 없습니다. 내일 다시 시도해 주세요.")
            last = max((datetime.fromisoformat(d["created_at"]) for d in mine if d.get("created_at")), default=None)
            if last and (datetime.now(timezone.utc) - last).total_seconds() < _min_interval():
                return "방금 진단을 만들었습니다. 잠시 뒤 다시 시도해 주세요."
        return None

    def submit(self, kind: str, diagnosis_id: str) -> None:
        """작업을 받는다: 대기 상태로 기록하고(진단 ID가 작업 ID) 할당을 시도한다. 준비 단계는 하루 전체 한도표를 먼저 받는다."""
        try:
            self._cancel_path(diagnosis_id).unlink()
        except OSError:
            pass
        if kind == "prepare":
            diag = diagnosis.DiagnosisStore.load(self.store, diagnosis_id)
            reason = self._take_budget_tickets(diagnosis_id) if diag and not diag.get("cloud_started_day") else None
            if reason:
                return self._fail(diagnosis_id, kind, reason)

        def mark(d):
            seq = int((d.get("job") or {}).get("seq") or 0) + 1
            d["job"] = {"kind": kind, "seq": seq, "state": "waiting", "enqueued_at": datetime.now(timezone.utc).isoformat()}
            release(d.pop("cloud_job", None))  # 이전 단계(끝난 준비·중단된 수행)의 자리를 돌려주고, '실행 중'으로 세지지 않게
            if kind == "prepare":
                d["stage"] = "waiting"
                d.setdefault("cloud_started_day", datetime.now(KST).date().isoformat())

        if self.store.update_recorded(diagnosis_id, mark) is not None:
            self.dispatch()
        return None

    def _take_budget_tickets(self, diagnosis_id: str) -> str | None:
        """전체 하루 한도와 한 달 자원 예산을 원자적으로 센다(n번 표를 '없을 때만 만들기'로). 못 받으면 그 이유."""
        if not self._take_ticket(f"day/{datetime.now(KST).date().isoformat()}", _daily_limit(), self._started_today(),
                                 diagnosis_id):
            return f"오늘 전체 진단 수({_daily_limit()}건)가 찼습니다. 내일(한국 시간 0시 이후) 다시 시도해 주세요."
        if not self._take_ticket(f"month/{datetime.now(KST).strftime('%Y-%m')}", _monthly_limit(), self._started_this_month(),
                                 diagnosis_id):
            return "이번 달 무료 실행 자원으로 할 수 있는 진단을 모두 사용했습니다. 다음 달 1일(한국 시간)부터 다시 시작할 수 있습니다."
        return None

    def _take_daily_ticket(self, diagnosis_id: str) -> bool:
        return self._take_ticket(f"day/{datetime.now(KST).date().isoformat()}", _daily_limit(), self._started_today(),
                                 diagnosis_id)

    @staticmethod
    def _take_ticket(prefix: str, limit: int, counted: int, diagnosis_id: str) -> bool:
        if not limit:
            return True
        for n in range(min(counted, limit), limit):
            if cloud_store.create_exclusive(_q(f"{prefix}/{n}.json"), diagnosis_id.encode()):
                return True
        return False

    def dispatch(self) -> None:
        """비어 있는 실행 자리에 가장 먼저 들어온 대기 작업부터 할당한다. 이 인스턴스에서 동시에 한 번만 돈다."""
        if not self._dispatch_lock.acquire(blocking=False):
            return
        try:
            for d in self.store.list(limit=500):  # 돌고 있는 작업의 상태부터 확인(끝났으면 자리를 돌려받는다)
                if d["status"] in diagnosis.ACTIVE and d.get("cloud_job"):
                    self.store.load(d["diagnosis_id"])
                elif d.get("cloud_job") and d["status"] not in diagnosis.ACTIVE:
                    self.store._finished(d["cloud_job"])
            running = self._active_count()
            waiting = sorted((d for d in self.store.list(limit=500) if _waiting(d)), key=lambda d: d["job"]["enqueued_at"])
            for d in waiting:
                if running >= _max_active():
                    break
                result = self._assign(d)
                if result == "no_slot":
                    break
                if result == "launched":
                    running += 1
        finally:
            self._dispatch_lock.release()

    def _assign(self, diag: dict) -> str:
        """작업 하나를 원자적으로 맡는다: 작업표(claim) → 실행 자리(slot) → 기록 → Sandbox. 결과: launched·taken·no_slot."""
        did, job = diag["diagnosis_id"], diag["job"]
        kind, seq = job["kind"], job["seq"]
        name = sandbox_name(did, kind)
        now = datetime.now(timezone.utc)
        body = json.dumps({"diagnosis_id": did, "kind": kind, "seq": seq, "sandbox": name, "acquired_at": now.isoformat(),
                           "expires_at": (now + timedelta(seconds=_timeout(kind) + LAUNCH_GRACE)).isoformat()}).encode()
        claim_path = _q(f"claim/{did}-{kind}-{seq}.json")
        claim_etag = cloud_store.create_exclusive(claim_path, body)
        if claim_etag is None:
            return "taken"  # 다른 인스턴스가 이미 맡았다(이 인스턴스의 기록이 늦었다)
        slot = self._take_slot(body)
        if slot is None:
            cloud_store.delete_if(claim_path, claim_etag)  # 다음 기회에 다시 맡을 수 있게
            return "no_slot"
        slot_path, slot_etag = slot
        record = {"sandbox": name, "kind": kind, "started_at": _now(), "slot": slot_path, "slot_etag": slot_etag}
        if cloud_store.neon_mode():
            # 결과 전송용 1회용 토큰: 기록에는 해시만, 원문은 이 Sandbox의 job.env로만(_launch). 만료 = 제한 시간 + 여유
            from . import neon_store
            token = secrets.token_urlsafe(32)
            self._tokens[name] = token
            record.update(token_hash=neon_store.token_hash(token),
                          token_expires_at=(now + timedelta(seconds=_timeout(kind) + LAUNCH_GRACE)).isoformat())

        def mark(d):
            if (d.get("job") or {}).get("seq") != seq or not _waiting(d):
                return  # 그사이 취소·재접수됐다
            d["job"].update(state="assigned", assigned_at=_now())
            d["cloud_job"] = record
            if kind == "prepare":
                d["stage"] = "setup"

        with self._lock:
            fresh = self.store.update(did, mark)
        if not fresh or (fresh.get("cloud_job") or {}).get("sandbox") != name:
            release(record)
            return "taken"
        try:
            self._launch(name, kind, fresh)
        except Exception as e:  # noqa: BLE001
            log.exception("Sandbox를 시작하지 못함: %s", did)
            self._fail(did, kind, f"진단 작업 환경을 시작하지 못했습니다({type(e).__name__}). 잠시 뒤 다시 시도해 주세요.", system=True)
        return "launched"

    def _take_slot(self, body: bytes) -> tuple | None:
        for n in range(_max_active()):
            path = _q(f"slot-{n}.json")
            for _ in range(2):
                etag = cloud_store.create_exclusive(path, body)
                if etag:
                    return path, etag
                cur = cloud_store.read_entry(path)
                if cur is None:
                    continue  # 방금 풀렸다: 한 번 더
                if not self._stale(cur[0]):
                    break
                log.warning("버려진 실행 자리를 회수: %s", path)
                cloud_store.delete_if(path, cur[1])
        return None

    def _stale(self, raw: bytes) -> bool:
        """만료됐거나, 잡은 지 LAUNCH_GRACE가 지났는데 그 Sandbox가 돌고 있지 않은 자리."""
        try:
            lease = json.loads(raw)
            now = datetime.now(timezone.utc)
            if datetime.fromisoformat(lease["expires_at"]) < now:
                return True
            if (now - datetime.fromisoformat(lease["acquired_at"])).total_seconds() < LAUNCH_GRACE:
                return False
        except Exception:  # noqa: BLE001 — 읽을 수 없는 자리는 버려진 것으로 본다
            return True
        try:
            sb = _sandbox_api().get_sandbox(name=lease["sandbox"])
            return str(getattr(sb.status, "value", sb.status)).lower() not in ("pending", "running")
        except Exception:  # noqa: BLE001 — 없다
            return True

    def _fail(self, diagnosis_id: str, kind: str, message: str, system: bool = False) -> None:
        def mark(d):
            release(d.pop("cloud_job", None))
            if d.get("job"):
                d["job"]["state"] = "failed"
            if kind == "prepare":
                d["status"], d["error"] = "failed", message
                if system:
                    d.update(_system_failure())
            else:
                diagnosis._mark_interrupted(d, "launch_failed")
                d["error"] = message
        self.store.update(diagnosis_id, mark)

    def _launch(self, name: str, kind: str, diag: dict) -> None:
        sbx = _sandbox_api()
        root = self.store.root
        # persistent=False: 기본(영구)은 멈출 때마다 약 1.5GB 스냅샷을 남긴다 — Hobby 스냅샷 저장(평생 15GB)을 금방 채운다
        kwargs = {"name": name, "execution_time_limit": _timeout(kind), "destroy": False, "persistent": False,
                  "tags": {"app": "detour", "kind": kind}}
        snap = os.environ.get("DETOUR_SANDBOX_SNAPSHOT")
        if snap:
            kwargs["source"] = sbx.SnapshotSource(snapshot_id=snap)
        sb = sbx.create_sandbox(**kwargs)
        sb.run_command("mkdir", ["-p", SBX_HOME])  # 비영구 Sandbox에는 이 폴더가 처음에 없다
        fs = sb.fs
        fs.write_bytes(f"{SBX_HOME}/app.tar.gz", code_tarball())
        extra = {"DETOUR_SANDBOX_NAME": name}  # blob 모드: 끝나면 스스로 멈추려고
        if cloud_store.neon_mode():
            # 작업에 필요한 기록(관찰·과제 후보·성공 기준·과제 세트)을 이 인스턴스로 먼저 받는다(필요할 때만 받는 기록 포함)
            cloud_store.ensure_observation(root, diag.get("observation_run_id"))
            set_id = (diag.get("task_set") or {}).get("set_id")
            if set_id:
                cloud_store.ensure(root, [f"task_sets/{set_id}/"])
            extra.update(DETOUR_JOB_TOKEN=self._tokens.pop(name, ""), DETOUR_CALLBACK_BASE=callback_base())
            bypass = os.environ.get("VERCEL_AUTOMATION_BYPASS_SECRET")
            if bypass and os.environ.get("VERCEL_ENV") == "preview":  # 보호된 Preview 배포에만(운영 도메인은 공개)
                extra["DETOUR_CALLBACK_BYPASS"] = bypass
        fs.write_bytes(f"{SBX_HOME}/data.tar.gz", cloud_store.tar_files(root, related_files(root, diag)))
        fs.write_bytes(f"{SBX_HOME}/job.env", _env_file(extra), mode=0o600)
        fs.write_bytes(f"{SBX_HOME}/job.sh", JOB_SH.encode(), mode=0o755)
        sb.create_command("bash", [f"{SBX_HOME}/job.sh", kind, diag["diagnosis_id"]], sudo=True)


def make_runtime(project_root: Path) -> tuple:
    store = CloudStore(project_root)
    return store, CloudWorker(store, diagnosis.Engine(project_root))
