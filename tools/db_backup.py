"""data/detour.db 백업·검증·복원(D-039, T71 일부).

계정·작업 공간·초대·동의·제공·연구 그룹은 원본 사용자 데이터라 DB를 지우면 되살릴 수 없다. 정기 백업이 필요하다.

    python tools/db_backup.py backup [--dest data/backups]     # 서버가 켜져 있어도 일관된 사본(SQLite 온라인 백업)
    python tools/db_backup.py verify <백업 파일>               # 무결성·스키마 버전 확인
    python tools/db_backup.py restore <백업 파일> --yes         # 서버를 끈 뒤에만. 현재 DB는 .before-restore로 남긴다

백업 파일에는 비밀번호 해시와 이메일이 들어 있다. 접근 권한을 제한한 곳에 보관한다.
진단·실행 기록(JSON·PNG)은 data/ 폴더째 따로 백업한다.
"""

from __future__ import annotations

import argparse
import contextlib
import sqlite3
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def db_file(root: Path = ROOT) -> Path:
    return root / "data" / "detour.db"


def backup(root: Path = ROOT, dest: Path | None = None) -> Path:
    src = db_file(root)
    if not src.exists():
        raise SystemExit("data/detour.db가 없습니다.")
    dest = Path(dest or root / "data" / "backups")
    dest.mkdir(parents=True, exist_ok=True)
    out = dest / f"detour-{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')}.db"
    with contextlib.closing(sqlite3.connect(src)) as s, contextlib.closing(sqlite3.connect(out)) as d:
        s.backup(d)  # 연결은 반드시 닫는다(Windows에서 파일 잠김)
    info = verify(out)
    print(f"백업: {out} (스키마 {info['schema']}, 계정 {info['users']}명)")
    return out


def verify(path: Path) -> dict:
    path = Path(path)
    if not path.exists():
        raise SystemExit(f"파일이 없습니다: {path}")
    with contextlib.closing(sqlite3.connect(path)) as c:
        ok = c.execute("PRAGMA integrity_check").fetchone()[0]
        if ok != "ok":
            raise SystemExit(f"무결성 검사 실패: {ok}")
        schema = c.execute("SELECT COALESCE(MAX(version), 0) FROM schema_migrations").fetchone()[0]
        users = c.execute("SELECT COUNT(*) FROM users").fetchone()[0]
    return {"schema": schema, "users": users}


def restore(path: Path, root: Path = ROOT, yes: bool = False) -> Path:
    if not yes:
        raise SystemExit("복원은 현재 DB를 덮어씁니다. 서버를 끈 뒤 --yes로 다시 실행하세요.")
    info = verify(path)
    target = db_file(root)
    keep = target.with_suffix(".db.before-restore")
    if target.exists():  # 지금 DB도 백업 API로 보관(WAL에 남은 변경까지)
        with contextlib.closing(sqlite3.connect(target)) as cur, contextlib.closing(sqlite3.connect(keep)) as k:
            cur.backup(k)
    # WAL·SHM 파일은 직접 지우지 않는다. SQLite 백업 API가 대상 DB 전체를 일관되게 덮어쓴다
    with contextlib.closing(sqlite3.connect(path)) as s, contextlib.closing(sqlite3.connect(target)) as d:
        s.backup(d)
    print(f"복원: {path} → {target} (스키마 {info['schema']}). 이전 DB: {keep if keep.exists() else '없음'}")
    return target


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("backup")
    b.add_argument("--dest")
    v = sub.add_parser("verify")
    v.add_argument("file")
    r = sub.add_parser("restore")
    r.add_argument("file")
    r.add_argument("--yes", action="store_true")
    a = ap.parse_args(argv)
    if a.cmd == "backup":
        backup(dest=Path(a.dest) if a.dest else None)
    elif a.cmd == "verify":
        print(verify(Path(a.file)))
    else:
        restore(Path(a.file), yes=a.yes)


if __name__ == "__main__":
    sys.exit(main())
