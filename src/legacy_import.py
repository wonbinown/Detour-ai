"""예전 Vercel Blob 기록을 새 저장소(Neon)로 옮긴다(INFRA-01 §6). Blob 접근 제한이 풀린 뒤 운영자가 한 번 실행한다.

- Blob은 읽기만 한다(목록 1회 + 압축본·묶음 내려받기). 지우지 않는다.
- 받은 묶음은 예전 pull과 같은 순서(압축본 → 그 뒤 묶음, 이름순)로 임시 폴더에 펼친다. 같은 경로는 나중 것이 이긴다.
- 원본 묶음은 객체 저장소 backup/legacy-blob/<이름>.tar.gz에 그대로 보관하고 sha256을 기록한다.
- 새 저장소에 이미 있는 경로는 덮어쓰지 않는다(충돌로 보고). 진단·실행 ID는 바꾸지 않으므로 공유 링크(토큰)도 그대로다.
- dry_run=True(기본)면 아무것도 쓰지 않고 무엇을 할지만 보고한다.
"""

from __future__ import annotations

import contextlib
import hashlib
import tempfile
from pathlib import Path

from . import cloud_store, neon_store, object_store


def run(root: Path, dry_run: bool = True) -> dict:
    report = {"dry_run": dry_run, "bundles": [], "files": 0, "imported": 0, "skipped_same": 0, "conflicts": [], "errors": []}
    bases, deltas = cloud_store._listing()  # 고급 작업 1회
    marker = bases[-1] if bases else ""
    names = ([f"{cloud_store._bp()}{marker}.tar.gz"] if marker else []) + \
            [f"{cloud_store._dp()}{d}.tar.gz" for d in deltas if d > marker]
    store = object_store.get_store(root)
    with tempfile.TemporaryDirectory(prefix="legacy_") as tmp:
        staging = Path(tmp)
        (staging / "data").mkdir()
        for name in names:
            blob = cloud_store._blob().get_blob(name, access="private").body  # 단순 작업
            digest = hashlib.sha256(blob).hexdigest()
            report["bundles"].append({"name": name.rsplit("/", 1)[-1], "bytes": len(blob), "sha256": digest})
            if not dry_run:
                store.put(f"backup/legacy-blob/{name.rsplit('/', 1)[-1]}", blob, "application/gzip")
            cloud_store.extract(staging, blob)
        files = sorted(p for p in (staging / "data").rglob("*") if p.is_file())
        report["files"] = len(files)
        items = []
        with contextlib.closing(neon_store._conn(root)) as conn:
            for p in files:
                rel = p.relative_to(staging / "data").as_posix()
                if cloud_store._excluded(rel) or rel.startswith("queue/"):
                    continue
                data = p.read_bytes()
                row = conn.execute("SELECT sha256 FROM storage_files WHERE rel_path = ?", (rel,)).fetchone()
                if row:
                    if row["sha256"] == neon_store.sha256(data):
                        report["skipped_same"] += 1
                    else:
                        report["conflicts"].append(rel)  # 덮어쓰지 않는다
                    continue
                items.append((rel, data))
        if not dry_run:
            for i in range(0, len(items), 200):
                try:
                    neon_store.write_files(root, items[i:i + 200])
                    report["imported"] += len(items[i:i + 200])
                except Exception as e:  # noqa: BLE001
                    report["errors"].append(f"{type(e).__name__}: {str(e)[:200]}")
        else:
            report["imported"] = len(items)
    return report


def verify(root: Path, report: dict) -> dict:
    """옮긴 뒤 확인: 진단 상태 파일 수와, 진단마다 관찰·과제 실행 기록이 새 저장소에 있는지."""
    import json

    missing = []
    with contextlib.closing(neon_store._conn(root)) as conn:
        diags = conn.execute("SELECT rel_path FROM storage_files WHERE rel_path LIKE 'diagnoses/%/diagnosis.json'").fetchall()
        for r in diags:
            d = json.loads(neon_store.load_record(root, r["rel_path"]) or b"{}")
            need = []
            if d.get("observation_run_id"):
                need.append(f"runs/{d['observation_run_id']}/evidence.json")
            for t in d.get("tasks") or []:
                if isinstance(t, dict) and t.get("path_run_id") and t.get("status") == "done":
                    need.append(f"path_runs/{t['path_run_id']}/path_result.json")
            for rel in need:
                if not conn.execute("SELECT 1 FROM storage_files WHERE rel_path = ?", (rel,)).fetchone():
                    missing.append(rel)
    return {"diagnoses": len(diags), "missing": missing[:200], "missing_count": len(missing)}
