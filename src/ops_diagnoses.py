"""운영팀 정밀 진단(D-077): 사이트 탐색 대표 사이트를 운영팀이 정한 과제로 실제 모델에 1회씩 실행하고, 도착 화면을 사람이 확인한 기록.

- 기록은 src/knowledge/ops_diagnoses/<site_key>.json, 도착 화면 사진은 같은 폴더의 img/에 코드와 함께 배포된다.
  그래서 어느 운영 인스턴스에서나 같고, 사용자 진단 기록(비공개)과 섞이지 않는다.
- 진단할 수 없었던 사이트는 과제 대신 그 이유(skipped)를 남긴다.
- 만드는 도구: tools/build_ops_diagnosis.py. 같은 과제를 성공할 때까지 다시 돌리지 않는다(실패도 실패로 남긴다).
"""

from __future__ import annotations

import json
import re
from pathlib import Path

DIR = Path(__file__).resolve().parent / "knowledge" / "ops_diagnoses"
_IMG = re.compile(r"^[a-z0-9][a-z0-9._-]{0,80}\.(jpg|png)$")
_cache: dict = {}


def load_all(path: Path | None = None) -> dict:
    """사이트 열쇠 → 기록. 파일이 바뀌면 다시 읽는다. 형식이 틀린 파일은 건너뛴다."""
    d = path or DIR
    files = sorted(d.glob("*.json")) if d.exists() else []
    key = (str(d), tuple((f.name, f.stat().st_mtime_ns) for f in files))
    if _cache.get("key") == key:
        return _cache["data"]
    out = {}
    for f in files:
        try:
            rec = json.loads(f.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if isinstance(rec, dict) and rec.get("site_key") == f.stem and (rec.get("tasks") or rec.get("skipped")):
            done = [t for t in rec.get("tasks") or [] if (t.get("verified") or {}).get("by")]
            rec["tasks"] = done  # 사람이 확인하지 않은 과제는 보이지 않는다
            rec["reached"] = sum(1 for t in done if t.get("kind") == "reached")
            out[rec["site_key"]] = rec
    _cache.update(key=key, data=out)
    return out


def image_path(name: str, path: Path | None = None) -> Path | None:
    """img/ 안의 사진만(이름 검사). 없으면 None."""
    if not _IMG.match(name or ""):
        return None
    p = (path or DIR) / "img" / name
    return p if p.is_file() else None
