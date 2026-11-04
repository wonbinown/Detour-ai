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
