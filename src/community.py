"""공동 연구·공동 검수·사이트 공동 페이지·참고 과제(PLAT-05·07·08·09, docs/platform/COMMUNITY_DATA_PLATFORM.md 7·8·10·11절, D-038).

원칙
- 공동 화면은 `contributions.usable()`(승인 + 해당 목적 동의가 살아 있음)만 읽는다. 철회되면 즉시 빠진다.
- 집계는 ‘같은 조건’끼리만 묶는다. 조건 하나라도 모르면 ‘조건 미확인’으로 따로 둔다. 서로 다른 제공 공간이 5곳 미만이면 숫자를 숨긴다.
- 도달 비율은 분모와 함께, 사람 성공률이라고 부르지 않는다. 사이트·기관 순위는 만들지 않는다.
- 연구 그룹에 가입해도 아무 기록도 공유되지 않는다. 기록은 사용자가 목적을 골라 따로 제공한다.
- 공동 검수 의견은 덧붙이기만 하고 원판정을 바꾸지 않는다. 이견은 다수결로 정리하지 않고 그대로 보인다.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import re
import secrets
from datetime import datetime, timedelta, timezone
from pathlib import Path

from . import catalog, contributions, platform_db, task_sets

MIN_SPACES = 5
OUTCOME_TEXT = {"reached": "목표 도달", "not_reached": "도달하지 못함", "blocked": "로그인·안전 정책으로 중단", "no_navigation": "이동 없이 가능",
                "undetermined": "판정 불가"}
GROUP_ROLES = {"coordinator": "조정자", "reviewer": "검수자", "member": "참여자"}
REVIEW_CHOICES = {"agree": "판정이 맞음", "disagree": "판정이 틀림", "unsure": "판단 보류"}
INVITE_DAYS = 7


class CommunityError(ValueError):
    """사용자에게 그대로 보여도 되는 오류 문구."""


def _conn(root: Path):
    return contextlib.closing(platform_db.account_db(root))  # 계정 저장소(운영: Neon), D-073


# ── 사이트 공동 페이지(PLAT-08) ──
def _condition_key(c: dict) -> tuple | None:
    cond = c["payload"].get("conditions") or {}
    key = (cond.get("model"), cond.get("viewport"), cond.get("max_steps"), cond.get("task_method"))
    return None if any(v in (None, "") for v in key) else key


def site_results(root: Path, site_id: str) -> list:
    """집계 동의 제공을 같은 조건끼리 묶는다. 공개 가능한 묶음만 사용 이력을 남긴다."""
    groups: dict = {}
    for c in contributions.usable(root, "aggregate", site_id=site_id):
        key = _condition_key(c)
        g = groups.setdefault(key, {"key": key, "rows": [], "spaces": set()})
        g["rows"].append(c)
        g["spaces"].add(c["workspace_id"])
    out = []
    for key, g in groups.items():
        counts = {k: sum(1 for c in g["rows"] if c["payload"].get("outcome") == k) for k in OUTCOME_TEXT}
        shown = key is not None and len(g["spaces"]) >= MIN_SPACES
        dates = sorted(c["payload"].get("observed_at") or "" for c in g["rows"])
        out.append({"condition": dict(zip(("model", "viewport", "max_steps", "task_method"), key)) if key else None,
                    "runs": len(g["rows"]), "spaces": len(g["spaces"]), "shown": shown,
                    "counts": counts if shown else None, "period": (dates[0], dates[-1]) if dates else None,
                    "tasks": len({c["payload"].get("goal") for c in g["rows"]})})
        if shown:
            for c in g["rows"]:
                contributions.record_use(root, c["id"], f"site:{site_id}:aggregate", "aggregate")
    out.sort(key=lambda r: (r["condition"] is None, -r["runs"]))
    return out


def site_cases(root: Path, site_id: str) -> list:
    rows = contributions.usable(root, "public_case", site_id=site_id)
    for c in rows:
        contributions.record_use(root, c["id"], f"site:{site_id}:public_case", "public_case")
    return rows


def site_tasks(root: Path, site_id: str) -> list:
    """참고 지식 동의 제공의 과제 문장(같은 문장은 하나로). 출처 수·최근 관찰일을 함께."""
    by_goal: dict = {}
    for c in contributions.usable(root, "knowledge", site_id=site_id):
        goal = (c["payload"].get("goal") or "").strip()
        if not goal:
            continue
        e = by_goal.setdefault(goal, {"goal": goal, "sources": [], "last": "", "outcomes": {}})
        e["sources"].append(c["id"])
        e["last"] = max(e["last"], c["payload"].get("observed_at") or "")
        o = c["payload"].get("outcome")
        e["outcomes"][o] = e["outcomes"].get(o, 0) + 1
    return sorted(by_goal.values(), key=lambda e: (-len(e["sources"]), e["goal"]))


def import_tasks(root: Path, actor_id: str, workspace_id: str, project_id: str, site_id: str, goals: list) -> dict:
    """공동 과제 → 내 과제 세트 초안(성공 기준 없음, 검토 필요). 쓴 제공은 사용 이력에 남긴다. 분석은 하지 않는다."""
    if platform_db.role_in(root, actor_id, workspace_id) not in platform_db.WRITE_ROLES:
        raise PermissionError("가져올 권한이 없습니다.")
    project = platform_db.get_project(root, project_id, workspace_id=workspace_id)
    if not project:
        raise CommunityError("가져올 프로젝트를 고르세요.")
    available = {t["goal"]: t for t in site_tasks(root, site_id)}
    picked = [g for g in goals if g in available][:task_sets.MAX_ITEMS]
    if not picked:
        raise CommunityError("가져올 과제를 하나 이상 고르세요.")
    site = catalog.get_site(root, site_id)
    ts = task_sets.create_from_goals(root, project_id, project["rediagnose_url"], picked,
                                     f"{site['name'] if site else '공동'} 과제에서 가져옴", {"type": "community", "site_id": site_id})
    for g in picked:
        for cid in available[g]["sources"]:
            contributions.record_use(root, cid, f"task_set:{ts['set_id']}", "knowledge")
    return ts


# ── 공동 연구 그룹(PLAT-05) ──
def _hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def create_group(root: Path, actor_id: str, name: str, purpose: str, site_ids: list, starts_on: str, ends_on: str,
                 data_purposes: list, condition_note: str = "") -> str:
    name, purpose = (name or "").strip(), (purpose or "").strip()
    if not 1 <= len(name) <= 100:
        raise CommunityError("연구명은 1~100자로 적어 주세요.")
    if not 20 <= len(purpose) <= 2000:
        raise CommunityError("목적은 20~2,000자로, 무엇을 비교하는지 적어 주세요.")
    for d in (starts_on, ends_on):
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", d or ""):
            raise CommunityError("참여 기간을 날짜로 입력해 주세요.")
    if starts_on > ends_on:
        raise CommunityError("시작일이 종료일보다 늦습니다.")
    sites = [s for s in dict.fromkeys(site_ids) if catalog.get_site(root, s)]
    if not sites:
        raise CommunityError("대상 사이트를 하나 이상 고르세요(승인된 사이트만).")
    dp = [p for p in data_purposes if p in ("review", "aggregate", "knowledge")]
    if not dp:
        raise CommunityError("데이터 사용 목적을 하나 이상 고르세요.")
    gid, now = f"grp_{secrets.token_hex(6)}", platform_db._now()
    with _conn(root) as conn:
        conn.execute("INSERT INTO research_groups VALUES (?, ?, ?, ?, ?, ?, ?, 'open', ?, ?)",
                     (gid, name, purpose, actor_id, now, starts_on, ends_on, json.dumps(dp), (condition_note or "").strip()[:500]))
        for s in sites:
            conn.execute("INSERT INTO research_group_sites VALUES (?, ?)", (gid, s))
        conn.execute("INSERT INTO research_members VALUES (?, ?, 'coordinator', ?)", (gid, actor_id, now))
        platform_db.audit(conn, "create_group", "ok", actor_id, gid)
        conn.commit()
    return gid


def group_role(root: Path, group_id: str, user_id: str | None) -> str | None:
    if not user_id:
        return None
    with _conn(root) as conn:
        r = conn.execute("SELECT role FROM research_members WHERE group_id = ? AND user_id = ?", (group_id, user_id)).fetchone()
    return r["role"] if r else None


def get_group(root: Path, group_id: str) -> dict | None:
    if not re.fullmatch(r"grp_[0-9a-f]{12}", group_id or ""):
        return None
    with _conn(root) as conn:
        r = conn.execute("SELECT * FROM research_groups WHERE id = ?", (group_id,)).fetchone()
        if not r:
            return None
        g = dict(r)
        g["data_purposes"] = json.loads(g["data_purposes"])
        g["sites"] = [dict(x) for x in conn.execute("SELECT s.id, s.name FROM research_group_sites gs JOIN sites s ON s.id = gs.site_id "
                                                    "WHERE gs.group_id = ? ORDER BY s.name", (group_id,))]
        g["members"] = [dict(x) for x in conn.execute("SELECT u.id, u.display_name, m.role, m.joined_at FROM research_members m "
                                                      "JOIN users u ON u.id = m.user_id WHERE m.group_id = ? ORDER BY m.joined_at", (group_id,))]
    g["active"] = g["status"] == "open" and g["starts_on"] <= datetime.now(timezone.utc).strftime("%Y-%m-%d") <= g["ends_on"]
    return g


def groups_for(root: Path, user_id: str) -> list:
    with _conn(root) as conn:
        ids = [r[0] for r in conn.execute("SELECT group_id FROM research_members WHERE user_id = ? ORDER BY joined_at DESC", (user_id,))]
    return [{**get_group(root, i), "my_role": group_role(root, i, user_id)} for i in ids]


def create_group_invite(root: Path, actor_id: str, group_id: str, role: str) -> str:
    if group_role(root, group_id, actor_id) != "coordinator":
        raise PermissionError("조정자만 초대할 수 있습니다.")
    if role not in ("reviewer", "member"):
        raise CommunityError("역할을 골라 주세요.")
    token, now = secrets.token_urlsafe(24), datetime.now(timezone.utc)
    with _conn(root) as conn:
        conn.execute("INSERT INTO group_invites VALUES (?, ?, ?, ?, ?, ?, ?, NULL, NULL, NULL)",
                     (f"ginv_{secrets.token_hex(6)}", group_id, role, _hash(token), actor_id, now.isoformat(timespec="seconds"),
                      (now + timedelta(days=INVITE_DAYS)).isoformat(timespec="seconds")))
        platform_db.audit(conn, "group_invite", "ok", actor_id, group_id)
        conn.commit()
    return token


def group_invite(root: Path, token: str) -> dict | None:
    if not token or len(token) > 100:
        return None
    with _conn(root) as conn:
        r = conn.execute("SELECT * FROM group_invites WHERE token_hash = ? AND used_at IS NULL AND revoked_at IS NULL AND expires_at > ?",
                         (_hash(token), platform_db._now())).fetchone()
    return dict(r) if r else None


def accept_group_invite(root: Path, token: str, user_id: str) -> str:
    inv = group_invite(root, token)
    if not inv:
        raise CommunityError("초대가 없거나 만료됐습니다.")
    g = get_group(root, inv["group_id"])
    if not g or g["status"] != "open":
        raise CommunityError("종료된 연구입니다.")
    with _conn(root) as conn:
        conn.execute("INSERT INTO research_members VALUES (?, ?, ?, ?) ON CONFLICT(group_id, user_id) DO NOTHING",
                     (inv["group_id"], user_id, inv["role"], platform_db._now()))
        conn.execute("UPDATE group_invites SET used_at = ?, used_by = ? WHERE id = ?", (platform_db._now(), user_id, inv["id"]))
        platform_db.audit(conn, "join_group", "ok", user_id, inv["group_id"])
        conn.commit()
    return inv["group_id"]


def leave_group(root: Path, user_id: str, group_id: str) -> None:
    """탈퇴. 이미 제공한 기록은 그대로 남고, 철회는 ‘내 데이터 제공’에서 따로 한다."""
    with _conn(root) as conn:
        role = conn.execute("SELECT role FROM research_members WHERE group_id = ? AND user_id = ?", (group_id, user_id)).fetchone()
        if not role:
            raise CommunityError("참여하지 않은 연구입니다.")
        if role["role"] == "coordinator" and conn.execute(
                "SELECT COUNT(*) FROM research_members WHERE group_id = ? AND role = 'coordinator'", (group_id,)).fetchone()[0] <= 1:
            raise CommunityError("마지막 조정자는 연구를 떠날 수 없습니다. 연구를 종료하거나 다른 조정자를 정해 주세요.")
        conn.execute("DELETE FROM research_members WHERE group_id = ? AND user_id = ?", (group_id, user_id))
        platform_db.audit(conn, "leave_group", "ok", user_id, group_id)
        conn.commit()


def close_group(root: Path, actor_id: str, group_id: str) -> None:
    if group_role(root, group_id, actor_id) != "coordinator":
        raise PermissionError("조정자만 연구를 종료할 수 있습니다.")
    with _conn(root) as conn:
        conn.execute("UPDATE research_groups SET status = 'closed' WHERE id = ?", (group_id,))
        platform_db.audit(conn, "close_group", "ok", actor_id, group_id)
        conn.commit()


def group_contributions(root: Path, group_id: str, user_id: str) -> dict:
    """그룹에 온 제공. 조정자는 검토 대기까지, 그 밖의 구성원은 승인 + 검수 동의가 살아 있는 것만."""
    role = group_role(root, group_id, user_id)
    usable = contributions.usable(root, "review", group_id=group_id)
    pending = []
    if role == "coordinator":
        with _conn(root) as conn:
            ids = [r[0] for r in conn.execute("SELECT id FROM contributions WHERE target_kind = 'group' AND target_id = ? "
                                              "AND status = 'review_pending' ORDER BY created_at", (group_id,))]
        pending = [contributions.get(root, i) for i in ids]
    return {"usable": usable, "pending": pending}


# ── 공동 검수(PLAT-07) ──
def add_shared_review(root: Path, user_id: str, group_id: str, cid: str, choice: str, reason: str = "") -> None:
    if group_role(root, group_id, user_id) not in ("coordinator", "reviewer"):
        raise PermissionError("조정자·검수자만 검수할 수 있습니다.")
    if choice not in REVIEW_CHOICES:
        raise CommunityError("의견을 골라 주세요.")
    if cid not in {c["id"] for c in contributions.usable(root, "review", group_id=group_id)}:
        raise CommunityError("검수할 수 있는 기록이 아닙니다(승인 전이거나 철회됨).")
    with _conn(root) as conn:
        conn.execute("INSERT INTO shared_reviews (contribution_id, group_id, reviewer_id, choice, reason, created_at) VALUES (?, ?, ?, ?, ?, ?)",
                     (cid, group_id, user_id, choice, (reason or "").strip()[:500], platform_db._now()))
        conn.commit()
    contributions.record_use(root, cid, f"group:{group_id}:review", "review")


def shared_reviews(root: Path, cid: str, group_id: str) -> dict:
    """사람마다 최근 의견 하나씩 집계하고, 이견이면 그대로 표시한다(다수결로 정답을 만들지 않음)."""
    with _conn(root) as conn:
        rows = [dict(r) for r in conn.execute("SELECT r.*, u.display_name FROM shared_reviews r JOIN users u ON u.id = r.reviewer_id "
                                              "WHERE r.contribution_id = ? AND r.group_id = ? ORDER BY r.id", (cid, group_id))]
    latest = {}
    for r in rows:
        latest[r["reviewer_id"]] = r
    choices = {r["choice"] for r in latest.values()}
    return {"history": rows, "latest": list(latest.values()),
            "counts": {k: sum(1 for r in latest.values() if r["choice"] == k) for k in REVIEW_CHOICES},
            "disagreement": len(choices) > 1}


def review_group_contribution(root: Path, actor_id: str, group_id: str, cid: str, decision: str, note: str = "") -> None:
    """그룹 대상 제공은 그 그룹 조정자가 승인한다(플랫폼 관리자 대신)."""
    if group_role(root, group_id, actor_id) != "coordinator":
        raise PermissionError("조정자만 승인할 수 있습니다.")
    c = contributions.get(root, cid)
    if not c or c["target_kind"] != "group" or c["target_id"] != group_id:
        raise CommunityError("이 연구에 온 제공이 아닙니다.")
    contributions.review(root, {"id": actor_id, "_group_coordinator": True}, cid, decision, note)
