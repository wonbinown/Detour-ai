"""분류·기관·사이트 카탈로그와 프로젝트↔사이트 연결(PLAT-03·04, docs/platform/COMMUNITY_DATA_PLATFORM.md 6·7절, D-036).

원칙
- origin을 자동으로 합치지 않는다(http/https·www·포트·하위 도메인은 다른 주소). 정확히 같은 origin만 연결 후보다.
- 사이트는 사용자가 ‘등록 제안’하고 플랫폼 관리자가 승인한다. 승인 전에는 목록·검색에 나오지 않는다.
- 같은 origin(+경로 범위)이 승인된 두 사이트에 겹치면 승인을 막는다.
- 프로젝트를 사이트에 연결해도 기록은 공개되지 않는다. 사이트 화면은 어떤 프로젝트가 연결됐는지 보이지 않는다.
- 연결·해제는 이력에 남긴다. 프로젝트·실행 ID는 바뀌지 않는다.
"""

from __future__ import annotations

import contextlib
import os
import re
import secrets
from pathlib import Path

from . import platform_db

CATEGORIES = {"uncategorized": "미분류", "public": "공공기관", "education": "교육", "shopping": "쇼핑",
              "content": "콘텐츠", "business": "업무 서비스", "other": "기타"}
INSTITUTION_KINDS = {"central": "중앙행정기관", "local": "지방자치단체", "agency": "공공기관·공기업",
                     "school": "교육청·학교", "etc": "기타"}
PAGE = 20
# 주소 끝으로 분류를 짐작한다(D-043). 제안일 뿐 저장은 사람이 고른다 — 자동으로 바꾸지 않는다
_SUGGEST = ((("go.kr", "gov", "mil.kr", "re.kr", "or.kr"), "public"),
            (("ac.kr", "sc.kr", "hs.kr", "ms.kr", "es.kr", "kg.kr", "edu", "kmooc.kr"), "education"),
            (("coupang.com", "11st.co.kr", "gmarket.co.kr", "auction.co.kr", "musinsa.com", "smartstore.naver.com"), "shopping"),
            (("tistory.com", "blog.naver.com", "brunch.co.kr", "velog.io", "medium.com", "youtube.com"), "content"))


class CatalogError(ValueError):
    """사용자에게 그대로 보여도 되는 오류 문구."""


def platform_admins() -> set:
    return {platform_db.normalize_email(e) for e in os.environ.get("DETOUR_PLATFORM_ADMINS", "").split(",") if e.strip()}


def is_admin(user: dict | None) -> bool:
    return bool(user) and platform_db.normalize_email(user.get("email")) in platform_admins()


def _id(prefix: str) -> str:
    return f"{prefix}_{secrets.token_hex(6)}"


def _conn(root: Path):
    """계정 저장소(운영: Neon). 사용자가 만든 데이터라 인스턴스마다 다시 만드는 SQLite 색인에 두지 않는다(D-073)."""
    return contextlib.closing(platform_db.account_db(root))


def _project_origin(root: Path, project_id: str) -> str | None:
    """프로젝트 주소는 색인(projects, SQLite)에서 읽는다. 진단 기록에서 다시 세므로 어느 인스턴스에서나 같다."""
    with contextlib.closing(platform_db.connect(root)) as conn:
        platform_db.sync(root, conn)
        row = conn.execute("SELECT origin FROM projects WHERE id = ?", (project_id,)).fetchone()
    return row["origin"] if row else None


# ── 프로젝트 분류 ──
def suggest_category(host: str) -> str | None:
    """주소로 짐작한 분류. 모르면 None(억지로 고르지 않는다)."""
    h = (host or "").lower().split(":")[0]
    for suffixes, cat in _SUGGEST:
        if any(h == s or h.endswith("." + s) for s in suffixes):
            return cat
    return "content" if h.startswith("news.") else None


def set_project_category(root: Path, actor: str | None, project_id: str, category: str) -> None:
    if category not in CATEGORIES:
        raise CatalogError("분류를 골라 주세요.")
    if not _project_origin(root, project_id):
        raise CatalogError("프로젝트를 찾을 수 없습니다.")
    platform_db.save_project_setting(root, project_id, actor, category=category)


def rename_project(root: Path, actor: str | None, project_id: str, name: str) -> None:
    """프로젝트 표시 이름(D-075). 비우면 사이트 주소 이름으로 돌아간다. 프로젝트 ID·주소는 바뀌지 않는다."""
    name = " ".join((name or "").split())[:60]
    if not _project_origin(root, project_id):
        raise CatalogError("프로젝트를 찾을 수 없습니다.")
    platform_db.save_project_setting(root, project_id, actor, name=name or None)


# ── 사이트 읽기 ──
def _site_row(conn, site_id: str) -> dict | None:
    row = conn.execute("SELECT s.*, i.name AS institution_name, i.kind AS institution_kind FROM sites s "
                       "LEFT JOIN institutions i ON i.id = s.institution_id WHERE s.id = ?", (site_id,)).fetchone()
    if not row:
        return None
    site = dict(row)
    site["origins"] = [dict(o) for o in conn.execute("SELECT origin, path_prefix FROM site_origins WHERE site_id = ? ORDER BY origin",
                                                     (site_id,))]
    return site


def get_site(root: Path, site_id: str, viewer: dict | None = None) -> dict | None:
    """승인된 사이트. 관리자와 제안한 사람은 승인 전 사이트도 본다."""
    if not re.fullmatch(r"site_[0-9a-f]{12}", site_id or ""):
        return None
    with _conn(root) as conn:
        site = _site_row(conn, site_id)
    if not site:
        return None
    if site["status"] != "approved" and not (is_admin(viewer) or (viewer and viewer.get("id") == site["created_by"])):
        return None
    return site


def _site_where(q: str, category: str = "") -> tuple:
    where, args = ["s.status = 'approved'"], []
    if q:
        # SQLite LIKE는 영문 대소문자를 가리지 않고 Postgres LIKE는 가린다 — 양쪽 다 LOWER로 맞춘다
        where.append("(LOWER(s.name) LIKE ? OR LOWER(i.name) LIKE ? OR EXISTS (SELECT 1 FROM site_origins o WHERE o.site_id = s.id "
                     "AND LOWER(o.origin) LIKE ?))")
        like = f"%{q.lower()}%"
        args += [like, like, like]
    if category in CATEGORIES:
        where.append("s.category = ?")
        args.append(category)
    return " FROM sites s LEFT JOIN institutions i ON i.id = s.institution_id WHERE " + " AND ".join(where), args


def site_counts(root: Path, q: str = "") -> dict:
    """검색어 안에서 분류별 승인 사이트 수(분류 칩에 쓴다)."""
    sql, args = _site_where((q or "").strip()[:100])
    with _conn(root) as conn:
        return {r[0]: r[1] for r in conn.execute("SELECT s.category, COUNT(*)" + sql + " GROUP BY s.category", args)}


def site_overview(root: Path, per: int = 6) -> list:
    """분류별 묶음(전체 보기, D-043): 분류마다 이름순 앞 per개와 그 분류의 전체 수."""
    counts = site_counts(root)
    return [{"key": k, "total": counts[k], "rows": list_sites(root, "", k)["rows"][:per]} for k in CATEGORIES if counts.get(k)]


def list_sites(root: Path, q: str = "", category: str = "", page: int = 1) -> dict:
    """승인된 사이트 목록: 이름·기관·주소 검색, 분류 필터, 20개씩."""
    q = (q or "").strip()[:100]
    sql, args = _site_where(q, category)
    with _conn(root) as conn:
        total = conn.execute("SELECT COUNT(*)" + sql, args).fetchone()[0]
        pages = max(1, -(-total // PAGE))
        page = min(max(1, page), pages)
        rows = conn.execute("SELECT s.id, s.name, s.category, i.name AS institution_name" + sql + " ORDER BY s.name LIMIT ? OFFSET ?",
                            args + [PAGE, (page - 1) * PAGE]).fetchall()
        items = []
        for r in rows:
            d = dict(r)
            d["origins"] = [o["origin"] for o in conn.execute("SELECT origin FROM site_origins WHERE site_id = ?", (r["id"],))]
            items.append(d)
    return {"rows": items, "total": total, "page": page, "pages": pages, "q": q, "category": category}


def candidates_for(root: Path, origin: str) -> list:
    """프로젝트 origin과 정확히 같은 승인 사이트(자동 병합 없음)."""
    with _conn(root) as conn:
        ids = [r[0] for r in conn.execute("SELECT DISTINCT s.id FROM sites s JOIN site_origins o ON o.site_id = s.id "
                                          "WHERE s.status = 'approved' AND o.origin = ?", (origin,))]
        return [_site_row(conn, i) for i in ids]


# ── 프로젝트 ↔ 사이트 ──
def project_link(root: Path, project_id: str) -> dict | None:
    with _conn(root) as conn:
        row = conn.execute("SELECT site_id, linked_at FROM project_site_links WHERE project_id = ?", (project_id,)).fetchone()
        if not row:
            return None
        site = _site_row(conn, row["site_id"])
    return {**site, "linked_at": row["linked_at"]} if site else None


def link_project(root: Path, actor: str | None, project_id: str, site_id: str) -> None:
    origin = _project_origin(root, project_id)
    with _conn(root) as conn:
        site = _site_row(conn, site_id)
        if not origin or not site or site["status"] != "approved":
            raise CatalogError("연결할 수 있는 사이트가 아닙니다.")
        if origin not in {o["origin"] for o in site["origins"]}:
            raise CatalogError("프로젝트 주소와 사이트 주소가 같지 않아 연결할 수 없습니다.")
        now = platform_db._now()
        conn.execute("INSERT INTO project_site_links VALUES (?, ?, ?, ?) ON CONFLICT(project_id) DO UPDATE SET "
                     "site_id = excluded.site_id, linked_by = excluded.linked_by, linked_at = excluded.linked_at",
                     (project_id, site_id, actor, now))
        conn.execute("INSERT INTO project_site_history (project_id, site_id, action, actor, at) VALUES (?, ?, 'link', ?, ?)",
                     (project_id, site_id, actor, now))
        conn.commit()


def unlink_project(root: Path, actor: str | None, project_id: str) -> None:
    with _conn(root) as conn:
        row = conn.execute("SELECT site_id FROM project_site_links WHERE project_id = ?", (project_id,)).fetchone()
        if not row:
            return
        conn.execute("DELETE FROM project_site_links WHERE project_id = ?", (project_id,))
        conn.execute("INSERT INTO project_site_history (project_id, site_id, action, actor, at) VALUES (?, ?, 'unlink', ?, ?)",
                     (project_id, row["site_id"], actor, platform_db._now()))
        conn.commit()


def link_history(root: Path, project_id: str) -> list:
    with _conn(root) as conn:
        return [dict(r) for r in conn.execute("SELECT h.action, h.at, s.name AS site_name FROM project_site_history h "
                                              "LEFT JOIN sites s ON s.id = h.site_id WHERE h.project_id = ? ORDER BY h.id DESC LIMIT 20",
                                              (project_id,))]


# ── 등록 제안·심사 ──
def suggest_site(root: Path, actor: str, name: str, category: str, origins: list, institution_name: str = "",
                 institution_kind: str = "", note: str = "") -> str:
    name = (name or "").strip()[:80]
    if not name:
        raise CatalogError("사이트 이름을 입력해 주세요.")
    if category not in CATEGORIES or category == "uncategorized":
        raise CatalogError("분류를 골라 주세요.")
    clean = []
    for raw in origins:
        o = platform_db.origin_of((raw or "").strip())
        if o and o not in clean:
            clean.append(o)
    if not clean:
        raise CatalogError("http:// 또는 https://로 시작하는 사이트 주소를 하나 이상 입력해 주세요.")
    institution_name = (institution_name or "").strip()[:80]
    if institution_kind and institution_kind not in INSTITUTION_KINDS:
        raise CatalogError("기관 유형을 다시 골라 주세요.")
    now = platform_db._now()
    with _conn(root) as conn:
        inst_id = None
        if institution_name:
            row = conn.execute("SELECT id FROM institutions WHERE name = ? AND status != 'rejected'", (institution_name,)).fetchone()
            inst_id = row["id"] if row else _id("inst")
            if not row:
                conn.execute("INSERT INTO institutions VALUES (?, ?, ?, 'pending', ?, ?)",
                             (inst_id, institution_name, institution_kind or None, actor, now))
        site_id = _id("site")
        conn.execute("INSERT INTO sites (id, name, category, institution_id, status, note, created_by, created_at) "
                     "VALUES (?, ?, ?, ?, 'pending', ?, ?, ?)", (site_id, name, category, inst_id, (note or "").strip()[:300], actor, now))
        for o in clean:
            conn.execute("INSERT INTO site_origins (site_id, origin) VALUES (?, ?)", (site_id, o))
        platform_db.audit(conn, "suggest_site", "ok", actor, site_id)
        conn.commit()
    return site_id


def my_suggestions(root: Path, user_id: str) -> list:
    """내가 제안한 사이트(대기·승인·거절)."""
    with _conn(root) as conn:
        rows = conn.execute("SELECT id, name, category, status, created_at, review_note FROM sites WHERE created_by = ? "
                            "ORDER BY created_at DESC", (user_id,)).fetchall()
    return [dict(r) for r in rows]


def withdraw_suggestion(root: Path, user_id: str, site_id: str) -> None:
    """심사 전 제안 철회(D-075): 제안한 사람만, 대기 중일 때만. 승인된 사이트는 다른 사람의 연결·제공이 걸려 있어 지우지 않는다."""
    with _conn(root) as conn:
        row = conn.execute("SELECT status, created_by FROM sites WHERE id = ?", (site_id,)).fetchone()
        if not row or row["created_by"] != user_id:
            raise PermissionError("내가 제안한 사이트만 철회할 수 있습니다.")
        if row["status"] != "pending":
            raise CatalogError("심사가 끝난 제안은 철회할 수 없습니다.")
        conn.execute("DELETE FROM site_origins WHERE site_id = ?", (site_id,))
        conn.execute("DELETE FROM sites WHERE id = ? AND status = 'pending'", (site_id,))
        platform_db.audit(conn, "withdraw_site_suggestion", "ok", user_id, site_id)
        conn.commit()


def pending_sites(root: Path) -> list:
    with _conn(root) as conn:
        ids = [r[0] for r in conn.execute("SELECT id FROM sites WHERE status = 'pending' ORDER BY created_at")]
        return [_site_row(conn, i) for i in ids]


def review_site(root: Path, admin: dict, site_id: str, decision: str, note: str = "") -> None:
    if not is_admin(admin):
        raise PermissionError("사이트를 심사할 권한이 없습니다.")
    if decision not in ("approved", "rejected"):
        raise CatalogError("승인 또는 거절을 골라 주세요.")
    with _conn(root) as conn:
        site = _site_row(conn, site_id)
        if not site or site["status"] != "pending":
            raise CatalogError("심사할 사이트가 없습니다.")
        if decision == "approved":
            for o in site["origins"]:  # 같은 주소 범위가 이미 승인된 다른 사이트에 있으면 막는다
                clash = conn.execute("SELECT s.name FROM site_origins x JOIN sites s ON s.id = x.site_id WHERE x.origin = ? "
                                     "AND x.path_prefix = ? AND s.status = 'approved' AND s.id != ?",
                                     (o["origin"], o["path_prefix"], site_id)).fetchone()
                if clash:
                    raise CatalogError(f"{o['origin']}는 이미 승인된 사이트 ‘{clash['name']}’의 주소입니다.")
            if site["institution_id"]:
                conn.execute("UPDATE institutions SET status = 'approved' WHERE id = ?", (site["institution_id"],))
        conn.execute("UPDATE sites SET status = ?, reviewed_by = ?, reviewed_at = ?, review_note = ? WHERE id = ?",
                     (decision, admin["id"], platform_db._now(), (note or "").strip()[:300], site_id))
        platform_db.audit(conn, "review_site", decision, admin["id"], site_id)
        conn.commit()


def institution_sites(root: Path, institution_id: str) -> list:
    """같은 기관의 승인된 다른 사이트(기관 페이지 묶음 표시용). 비교는 사이트 단위로만 한다."""
    with _conn(root) as conn:
        return [dict(r) for r in conn.execute("SELECT id, name, category FROM sites WHERE institution_id = ? AND status = 'approved' "
                                              "ORDER BY name", (institution_id,))]
