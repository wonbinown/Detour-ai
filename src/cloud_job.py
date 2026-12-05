"""Sandbox 안에서 진단 작업 하나를 돌린다(cloud_runner가 job.sh로 부른다): python -m src.cloud_job <prepare|run> <diagnosis_id>

기존 Worker._prepare/_run을 그대로 쓰고, 멈추기 요청은 Sandbox 안의 cancel 파일로 받는다.
끝나면(실패해도) 바뀐 파일을 Blob에 묶음 하나로 올린다.
"""

from __future__ import annotations

import logging
import os
import sys
import time
import traceback
from pathlib import Path

from . import cloud_store, diagnosis


def record_setup_seconds(store, diagnosis_id: str, home: Path) -> int | None:
    """job.sh가 남긴 준비 시작·끝 시각(초)으로 준비 시간을 진단 기록 timings.setup_s에 적는다(D-069). 기록이 없으면 그대로 둔다."""
    try:
        seconds = int((home / "setup_done").read_text().strip()) - int((home / "setup_started").read_text().strip())
    except (OSError, ValueError):
        return None
    store.update(diagnosis_id, lambda d: d.setdefault("timings", {}).update(setup_s=max(0, seconds)))
    return seconds


def record_cpu(store, diagnosis_id: str, kind: str) -> dict | None:
    """이 작업이 실제로 쓴 CPU 시간(사용자+시스템, 자기+끝난 자식 프로세스: Chromium·Playwright 포함)을 timings.cpu_<kind>_s에 적는다.
    경과 시간과 달리 Sandbox 과금 기준(Active CPU)에 가깝다(D-100). Linux가 아니면(로컬 Windows) 적지 않는다."""
    try:
        import resource
    except ImportError:
        return None
    me, kids = resource.getrusage(resource.RUSAGE_SELF), resource.getrusage(resource.RUSAGE_CHILDREN)
    cpu = round(me.ru_utime + me.ru_stime + kids.ru_utime + kids.ru_stime, 1)
    peak_mb = round(max(me.ru_maxrss, kids.ru_maxrss) / 1024)  # Linux ru_maxrss는 KB
    try:
        store.update(diagnosis_id, lambda d: d.setdefault("timings", {}).update({f"cpu_{kind}_s": cpu, f"peak_mem_{kind}_mb": peak_mb}))
    except Exception:  # noqa: BLE001 — 기록 실패가 작업을 막지 않는다
        return None
    return {"cpu_s": cpu, "peak_mem_mb": peak_mb}


def main(kind: str, diagnosis_id: str) -> int:
    logging.basicConfig(level=logging.INFO)
    root = Path(os.environ["DETOUR_STORAGE_ROOT"])
    cancel_flag = root.parent / "cancel"
    store = diagnosis.DiagnosisStore(root)
    worker = diagnosis.Worker(store, diagnosis.Engine(root))
    worker.cancel_requested = lambda _id: cancel_flag.exists()  # type: ignore[method-assign]
    tok = os.environ.get("VERCEL_OIDC_TOKEN")
    if tok:  # 결과를 올릴 때 쓰는 토큰의 남은 시간(값은 남기지 않는다)
        try:
            from vercel.oidc import get_token_payload

            print(f"oidc token minutes left: {(get_token_payload(tok)['exp'] - time.time()) / 60:.0f}", flush=True)
        except Exception:  # noqa: BLE001
            pass
    record_setup_seconds(store, diagnosis_id, root.parent)
    before = cloud_store.snapshot(root)
    code = 0
    try:
        if kind == "prepare":
            worker._prepare(diagnosis_id)
        elif kind == "run":
            worker._run(diagnosis_id)
        else:
            raise ValueError(kind)
    except Exception:  # noqa: BLE001 — Worker._loop와 같은 처리: 상태를 남기고 결과는 올린다
        code = 1
        detail = traceback.format_exc(limit=3)
        print(detail, file=sys.stderr)
        try:
            store.update(diagnosis_id, lambda d: (diagnosis._mark_interrupted(d, "worker_error"),
                                                  d.update(error_detail=detail[-800:])))
        except Exception:  # noqa: BLE001
            pass
    record_cpu(store, diagnosis_id, kind)
    if cloud_store.neon_mode():
        # INFRA-01: 이 Sandbox에는 저장소 자격 증명이 없다. 결과를 파일로 남기고(웹의 예비 경로) 1회용 토큰으로 웹에 보낸다.
        # 실행 자리 반환·Sandbox 멈추기는 웹이 결과를 반영한 뒤에 한다
        return code if deliver_results(root, before, diagnosis_id) else 2
    for attempt in range(5):
        try:
            print("uploaded:", cloud_store.push(root, before))
            break
        except Exception:  # noqa: BLE001
            traceback.print_exc()
            time.sleep(2 * (attempt + 1))
    else:
        code = 2
    # 결과를 올린 뒤 실행 자리를 돌려준다(다음 대기 작업이 바로 시작될 수 있게). 못 돌려주면 웹이 끝난 것을 보고 돌려준다
    from . import cloud_runner

    cloud_runner.release((store.load(diagnosis_id) or {}).get("cloud_job"))
    _stop_self()
    return code


def deliver_results(root: Path, before: dict, did: str) -> bool:
    """neon 모드: 바뀐 파일을 result.tar.gz·result.json(경로별 sha256)으로 남기고, DETOUR_CALLBACK_BASE가 있으면
    나눠 올린 뒤(upload) 목록으로 반영을 요청한다(commit). 반영됐으면 True. 보내지 못해도 파일은 남아 웹이 가져갈 수 있다."""
    import json
    import urllib.error
    import urllib.request

    from . import neon_store

    blob, manifest = neon_store.result_bundle(root, before)
    home = root.parent
    (home / "result.tar.gz").write_bytes(blob)
    (home / "result.json").write_text(json.dumps(manifest), encoding="utf-8")  # 마지막에 쓴다: 있으면 묶음도 완성된 것
    print(f"result files: {len(manifest)}", flush=True)
    base = os.environ.get("DETOUR_CALLBACK_BASE", "").rstrip("/")
    token = os.environ.get("DETOUR_JOB_TOKEN", "")
    if not base or not token or not manifest:
        return False  # 보낼 곳이 없다: 웹이 작업 끝을 볼 때 파일에서 가져간다
    headers ={"Authorization": f"Bearer {token}", "X-Detour-Sandbox": os.environ.get("DETOUR_SANDBOX_NAME", "")}
    if os.environ.get("DETOUR_CALLBACK_BYPASS"):
        headers["x-vercel-protection-bypass"] = os.environ["DETOUR_CALLBACK_BYPASS"]

    def post(path: str, body: bytes, ctype: str) -> int:
        req = urllib.request.Request(f"{base}/internal/jobs/{did}/{path}", data=body, method="POST",
                                     headers={**headers, "Content-Type": ctype})
        for attempt in range(4):
            try:
                with urllib.request.urlopen(req, timeout=60) as r:  # noqa: S310 — 웹 주소(https)
                    return r.status
            except urllib.error.HTTPError as e:
                if e.code in (400, 401, 403, 404, 409, 413):
                    return e.code  # 다시 보내도 같은 결과
                print(f"upload retry {path}: HTTP {e.code}", flush=True)
            except (urllib.error.URLError, OSError) as e:
                print(f"upload retry {path}: {type(e).__name__}", flush=True)
            time.sleep(2 * (attempt + 1))
        return 0

    for part in neon_store.split_bundle(blob):
        status = post("upload", part, "application/gzip")
        if status != 200:
            print(f"upload failed: {status}", flush=True)
            return False
    status = post("commit", json.dumps({"files": manifest}).encode("utf-8"), "application/json")
    print(f"commit: {status}", flush=True)
    return status in (200, 409)  # 409: 이미 반영됨(재시도 중 앞 요청이 성공)


def _stop_self() -> None:
    """결과를 올린 뒤 이 Sandbox를 멈춘다. 켜 둔 채로 두면 아무도 화면을 보지 않을 때 제한 시간까지 메모리
    (Hobby 420 GB-시간/월)를 쓴다(D-045). 실패하면 웹이 끝난 것을 볼 때 멈추고, 그래도 안 되면 제한 시간에 꺼진다."""
    name = os.environ.get("DETOUR_SANDBOX_NAME")
    if not name:
        return
    print("stopping sandbox", flush=True)
    try:
        from vercel.sandbox import sync as sbx

        sbx.get_sandbox(name=name).stop()
    except Exception:  # noqa: BLE001
        traceback.print_exc()


if __name__ == "__main__":
    sys.exit(main(sys.argv[1], sys.argv[2]))
