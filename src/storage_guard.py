"""무료 운영 보호(INFRA-01 §7): Neon 저장 용량·객체 저장소·전송량을 재고, 한도에 다가가면 경고한다.

- 앱이 직접 잴 수 있는 것: DB 크기(pg_database_size), 저장한 파일·객체 합계, 앱이 Neon에서 받은 바이트(storage_usage).
- 앱이 잴 수 없는 것: Neon 컴퓨트(CU-시간)와 Neon이 세는 정확한 전송량 → Neon 콘솔(또는 API)에서 본다. 화면에 그렇게 적는다.
- 자동 차단은 하지 않는다(사용자 결정 2026-11-16): 실제 사용량과 최근 7일 속도로 예상한 월 사용량을 보여 주고 경고만 한다.
  단 DB·객체 저장소가 95%를 넘으면 쓰기가 곧 실패하므로 새 진단을 받지 않는다(blocked_reason).
"""

from __future__ import annotations

import contextlib
import logging
import os
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

GB = 1024 ** 3
_cache: dict = {"at": 0.0, "report": None}
CACHE_FOR = 600.0


def limits() -> dict:
    """Neon Free(프로젝트당, 2026-11 문서): DB 1GB, Object Storage 5GB, 전송 월 5GB(Postgres·Object Storage 합산), 컴퓨트 100 CU-시간."""
    return {"db_bytes": float(os.environ.get("DETOUR_NEON_DB_LIMIT_GB", "1")) * GB,
            "object_bytes": float(os.environ.get("DETOUR_NEON_OBJECT_LIMIT_GB", "5")) * GB,
            "egress_bytes": float(os.environ.get("DETOUR_NEON_EGRESS_LIMIT_GB", "5")) * GB}


def _daily(root: Path, days: int = 7) -> dict:
    from . import neon_store

    since = (datetime.now(timezone.utc).date() - timedelta(days=days - 1)).isoformat()
    out: dict = {}
    with contextlib.closing(neon_store._conn(root)) as conn:
        for r in conn.execute("SELECT day, metric, value FROM storage_usage WHERE day >= ?", (since,)).fetchall():
            out.setdefault(r["metric"], 0)
            out[r["metric"]] += int(r["value"])
    return out


def report(root: Path) -> dict:
    """사용량 보고. level: ok·warn(70%↑ 또는 예상 월 사용량 80%↑)·critical(90%↑)."""
    from . import neon_store, object_store

    lim = limits()
    s = neon_store.usage_summary(root)
    files = s["files"]
    obj_bytes = files.get("object", {}).get("bytes", 0)
    in_db_objects = object_store.get_store(root).kind == "postgres"  # 객체를 DB에 두면 DB 한도를 함께 쓴다
    usage30 = s["usage"]
    egress30 = usage30.get("bytes_out_db", 0) + usage30.get("bytes_out_ensure", 0)
    week = _daily(root, 7)
    egress7 = week.get("bytes_out_db", 0) + week.get("bytes_out_ensure", 0)
    items = [
        {"key": "db", "label": "DB 저장 용량", "used": s["db_bytes"], "limit": lim["db_bytes"],
         "note": "Postgres 전체(계정·커뮤니티 포함)" + (", 스크린샷도 DB에 있음" if in_db_objects else "")},
        {"key": "object", "label": "객체 저장소(스크린샷)", "used": None if in_db_objects else obj_bytes, "limit": lim["object_bytes"],
         "note": "DB에 저장 중(객체 저장소 미설정)" if in_db_objects else "앱이 올린 파일 합계"},
        {"key": "egress", "label": "Neon에서 받은 양(30일, 앱 측정)", "used": egress30, "limit": lim["egress_bytes"],
         "projected": egress7 / 7 * 30, "note": "Neon 콘솔의 전송량이 기준이다. 앱 측정은 근사치"},
    ]
    level = "ok"
    for it in items:
        used, limit = it.get("used"), it["limit"]
        ratio = (used / limit) if used is not None and limit else None
        proj = it.get("projected")
        it["ratio"] = ratio
        it["level"] = ("critical" if ratio is not None and ratio >= 0.9 else
                       "warn" if (ratio is not None and ratio >= 0.7) or (proj is not None and proj >= 0.8 * limit) else "ok")
        level = max(level, it["level"], key=["ok", "warn", "critical"].index)
    return {"items": items, "level": level, "files": files, "usage30": usage30, "week": week,
            "unmeasured": "Neon 컴퓨트(CU-시간)와 정확한 전송량은 Neon 콘솔에서 확인",
            "at": datetime.now(timezone.utc).isoformat(timespec="seconds")}


def cached(root: Path) -> dict | None:
    """화면용(관리자 경고): 인스턴스마다 CACHE_FOR초에 한 번만 잰다. 못 재면 None."""
    if time.time() - _cache["at"] < CACHE_FOR:
        return _cache["report"]
    try:
        _cache["report"] = report(root)
    except Exception:  # noqa: BLE001
        logging.getLogger("detour.storage_guard").warning("저장소 사용량을 재지 못함", exc_info=True)
        _cache["report"] = None
    _cache["at"] = time.time()
    return _cache["report"]


def check(root: Path, log=None) -> dict:
    """Cron(하루 한 번): 재고, warn·critical이면 로그에 경고(Vercel 로그에서 'storage_guard'로 찾는다)."""
    r = report(root)
    _cache.update(at=time.time(), report=r)
    log = log or logging.getLogger("detour.storage_guard")
    for it in r["items"]:
        if it["level"] != "ok":
            log.warning("storage_guard %s: %s used=%s limit=%s projected=%s", it["level"], it["key"], it.get("used"),
                        int(it["limit"]), it.get("projected"))
    return {"level": r["level"], "items": [{k: it.get(k) for k in ("key", "used", "ratio", "projected", "level")}
                                           for it in r["items"]]}


def blocked_reason(root: Path) -> str | None:
    """DB나 객체 저장소가 95%를 넘었으면 새 진단을 받지 않는다(곧 쓰기가 실패한다). 전송량만으로는 막지 않는다."""
    r = cached(root)
    if not r:
        return None
    for it in r["items"]:
        if it["key"] in ("db", "object") and it.get("ratio") is not None and it["ratio"] >= 0.95:
            return ("진단 기록 저장 공간이 거의 찼습니다. 서비스 운영자가 공간을 정리할 때까지 새 진단을 잠시 받지 않습니다. "
                    "저장된 기록은 그대로 볼 수 있습니다.")
    return None
