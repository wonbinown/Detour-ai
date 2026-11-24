"""데이터 제공·목적별 동의·검토·철회·사용 이력(PLAT-06·10, docs/platform/COMMUNITY_DATA_PLATFORM.md 9·12·13절, D-037).

원칙
- 원본 실행 기록은 읽기만 한다. 제공은 원본에서 만든 **파생본**(payload)을 따로 저장하고, 승인된 파생본만 공동 데이터가 된다.
- 파생본에서 빼는 것: 주소의 쿼리·조각(#), 시작 주소의 쿼리, 스크린샷(가림 검토 T54 전까지는 넣을 수 없다), 계정·공간 정보.
- MOCK(가짜 LLM) 실행은 제공할 수 없다(운영 데이터와 섞지 않는다).
- 목적 동의는 항목마다 따로이고 기본은 모두 꺼짐이다. 모델 훈련은 이번 범위에 없다(목록에 없음).
- 상태: draft → owner_pending(편집자가 만든 경우) → review_pending → approved / changes_requested / rejected → withdrawn.
- 철회하면 즉시 새 사용을 막는다(공동 화면·집계·지식에서 빠짐). 이미 내려받은 공개 사본까지 회수했다고 말하지 않는다.
"""

from __future__ import annotations

import contextlib
import json
import re
import secrets
from pathlib import Path
from urllib.parse import urlparse

from . import catalog, platform_db, result_view

POLICY_VERSION = "2026-11-01.v1"
PURPOSES = {
    "review": ("연구 내 검수", "검수 배정자가 이 파생 기록을 보고 판정에 의견을 남긴다", "공개 게시·다른 연구 재사용"),
    "aggregate": ("비식별 집계", "같은 조건의 도달·미도달 수 같은 통계에 포함한다", "원본 실행·사용자 식별 공개"),
    "public_case": ("공개 사례", "이 파생 기록을 로그인하지 않은 방문자를 포함해 누구나 보는 사이트 페이지의 사례로 보여 준다", "원본 프로젝트 접근"),
    "knowledge": ("참고 지식 재사용", "과제 문장·실패 패턴을 다음 분석 준비의 참고 자료로 검색한다", "모델 가중치 훈련"),
}
STATUS_TEXT = {"draft": "초안", "owner_pending": "소유자 승인 대기", "review_pending": "검토 대기", "approved": "승인",
               "changes_requested": "보완 요청", "rejected": "거절", "withdrawn": "철회"}
ACTIVE = ("owner_pending", "review_pending", "approved", "changes_requested")


class ContributionError(ValueError):
    """사용자에게 그대로 보여도 되는 오류 문구."""


def _conn(root: Path):
    return contextlib.closing(platform_db.account_db(root))  # 계정 저장소(운영: Neon), D-073


def _clean_url(url: str | None) -> str:
    """origin + 경로만(쿼리·조각 제거)."""
    p = urlparse(url or "")
    if not p.scheme or not p.netloc:
        return ""
    return f"{p.scheme}://{p.netloc.lower()}{p.path or '/'}"


def action_label(step: dict) -> str:
    """결과 화면(result_view.build_journey)과 같은 행동 문구. 내부 행동 이름을 그대로 보이지 않는다."""
    action = step.get("action")
    if action == "click":
        return f"{result_view.element_ref(step.get('element_text'))} 클릭"
    return {"finish_success": "여기서 목표를 이룰 수 있다고 판단", "finish_failure": "더 갈 곳이 없다고 판단"}.get(action, "다음 행동을 정하지 못함")


def derive(root: Path, path_run_id: str, include_steps: bool = True) -> dict:
    """원본 실행 → 받는 사람에게 보일 파생본. 무엇을 뺐는지도 함께 돌려준다."""
    run = result_view.load_run(root, path_run_id)
    if not run:
        raise ContributionError("실행 기록을 찾을 수 없습니다.")
    pr = run["path_result"]
    if result_view.is_mock(pr):
        raise ContributionError("MOCK(가짜 결과) 실행은 제공할 수 없습니다.")
    verdict = result_view.build_verdict(run.get("judgement"), pr)
    origin = platform_db.origin_of(pr.get("start_url"))
    removed = ["스크린샷(가림 검토 전에는 넣지 않음)", "주소의 쿼리·조각(#)", "작업 공간·계정 정보"]
    steps = []
    if include_steps:
        for s in pr.get("steps") or []:
            if not isinstance(s, dict):
                continue
            steps.append({"step_no": s.get("step_no"), "page": _clean_url(s.get("url")), "title": (s.get("title") or "")[:120],
                          "action": s.get("action"), "element_text": (s.get("element_text") or "")[:80],
                          "label": action_label(s)})
    else:
        removed.append("단계 기록")
    payload = {
        "goal": (pr.get("task") or "")[:200],
        "origin": origin,
        "start_page": _clean_url(pr.get("start_url")),
        "outcome": platform_db.outcome_kind(verdict),
        "verdict_title": verdict.get("title"),
        "total_steps": pr.get("total_steps"),
        "conditions": {"model": pr.get("model"), "viewport": (pr.get("conditions") or {}).get("viewport"),
                       "max_steps": (pr.get("conditions") or {}).get("max_steps"), "task_method": pr.get("task_method")},
        "observed_at": (pr.get("started_at") or "")[:10],
        "steps": steps,
    }
    return {"payload": payload, "removed": removed}


def run_origin(root: Path, path_run_id: str) -> str | None:
    run = result_view.load_run(root, path_run_id)
    return platform_db.origin_of(run["path_result"].get("start_url")) if run else None


def site_for_run(root: Path, project_id: str | None) -> dict | None:
    """실행이 속한 프로젝트가 연결된 승인 사이트(없으면 제공할 수 없다)."""
    link = catalog.project_link(root, project_id) if project_id else None
    return link if link and link.get("status") == "approved" else None


def create(root: Path, actor_id: str, workspace_id: str, path_run_id: str, site_id: str, purposes: list,
           include_steps: bool = True, group_id: str | None = None) -> str:
    """제공 초안을 만들고 바로 제출한다. owner·admin이면 검토 대기, editor면 소유자 승인 대기.
    같은 실행·같은 대상의 진행 중 제공이 있으면 그것을 돌려준다(중복 제출 방지)."""
    role = platform_db.role_in(root, actor_id, workspace_id)
    if role not in platform_db.WRITE_ROLES:
        raise PermissionError("제공할 권한이 없습니다.")
    chosen = [p for p in purposes if p in PURPOSES]
    if not chosen:
        raise ContributionError("사용 목적을 하나 이상 골라 주세요.")
    derived = derive(root, path_run_id, include_steps)
    target_kind, target_id = ("group", group_id) if group_id else ("site", site_id)
    with _conn(root) as conn:
        dup = conn.execute("SELECT id FROM contributions WHERE source_run_id = ? AND target_kind = ? AND target_id = ? AND workspace_id = ? "
                           "AND status IN (%s)" % ",".join("?" * len(ACTIVE)),
                           (path_run_id, target_kind, target_id, workspace_id, *ACTIVE)).fetchone()
        if dup:
            return dup["id"]
        cid, now = f"ctb_{secrets.token_hex(8)}", platform_db._now()
        status = "review_pending" if role in platform_db.MANAGE_ROLES else "owner_pending"
        conn.execute("INSERT INTO contributions (id, workspace_id, source_run_id, target_kind, target_id, site_id, include_steps, "
                     "status, payload_json, removed_json, policy_version, created_by, created_at, owner_approved_by, owner_approved_at) "
                     "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                     (cid, workspace_id, path_run_id, target_kind, target_id, site_id, int(include_steps), status,
                      json.dumps(derived["payload"], ensure_ascii=False), json.dumps(derived["removed"], ensure_ascii=False),
                      POLICY_VERSION, actor_id, now, actor_id if status == "review_pending" else None,
                      now if status == "review_pending" else None))
        for p in chosen:
            conn.execute("INSERT INTO consent_grants VALUES (?, ?, ?, ?, ?, NULL)", (cid, p, POLICY_VERSION, actor_id, now))
        platform_db.audit(conn, "contribution_create", status, actor_id, cid)
        conn.commit()
    return cid


def _row(conn, cid: str) -> dict | None:
    if not re.fullmatch(r"ctb_[0-9a-f]{16}", cid or ""):
        return None
    row = conn.execute("SELECT c.*, s.name AS site_name FROM contributions c LEFT JOIN sites s ON s.id = c.site_id WHERE c.id = ?",
                       (cid,)).fetchone()
    if not row:
        return None
    d = dict(row)
    d["payload"] = json.loads(d.pop("payload_json"))
    d["removed"] = json.loads(d.pop("removed_json") or "[]")
    d["consents"] = [dict(r) for r in conn.execute("SELECT purpose, policy_version, granted_by, granted_at, withdrawn_at "
                                                   "FROM consent_grants WHERE contribution_id = ? ORDER BY purpose", (cid,))]
    d["usage"] = [dict(r) for r in conn.execute("SELECT derived_ref, purpose, at FROM lineage_edges WHERE source_ref = ? ORDER BY at",
                                                (cid,))]
    return d


def get(root: Path, cid: str) -> dict | None:
    with _conn(root) as conn:
        return _row(conn, cid)


def list_for_workspace(root: Path, workspace_id: str) -> list:
    with _conn(root) as conn:
        ids = [r[0] for r in conn.execute("SELECT id FROM contributions WHERE workspace_id = ? ORDER BY created_at DESC", (workspace_id,))]
        return [_row(conn, i) for i in ids]


def for_run(root: Path, workspace_id: str, path_run_id: str) -> list:
    with _conn(root) as conn:
        ids = [r[0] for r in conn.execute("SELECT id FROM contributions WHERE workspace_id = ? AND source_run_id = ? ORDER BY created_at DESC",
                                          (workspace_id, path_run_id))]
        return [_row(conn, i) for i in ids]


def owner_approve(root: Path, actor_id: str, cid: str) -> None:
    with _conn(root) as conn:
        c = _row(conn, cid)
        if not c or c["status"] not in ("owner_pending", "changes_requested"):
            raise ContributionError("승인할 제공이 없습니다.")
        if platform_db.role_in(root, actor_id, c["workspace_id"]) not in platform_db.MANAGE_ROLES:
            raise PermissionError("소유자·관리자만 제공을 승인할 수 있습니다.")
        conn.execute("UPDATE contributions SET status = 'review_pending', owner_approved_by = ?, owner_approved_at = ? WHERE id = ?",
                     (actor_id, platform_db._now(), cid))
        platform_db.audit(conn, "contribution_owner_approve", "ok", actor_id, cid)
        conn.commit()


def pending_reviews(root: Path) -> list:
    with _conn(root) as conn:
        ids = [r[0] for r in conn.execute("SELECT id FROM contributions WHERE status = 'review_pending' AND target_kind = 'site' "
                                          "ORDER BY created_at")]
        return [_row(conn, i) for i in ids]


def review(root: Path, admin: dict, cid: str, decision: str, note: str = "") -> None:
    """플랫폼 관리자의 품질·권한 검토. 승인 전에는 어떤 공동 화면에도 반영되지 않는다."""
    # 사이트 대상은 플랫폼 관리자, 그룹 대상은 그 그룹 조정자(community.review_group_contribution이 확인하고 부른다)
    if not (catalog.is_admin(admin) or admin.get("_group_coordinator")):
        raise PermissionError("검토할 권한이 없습니다.")
    if decision not in ("approved", "changes_requested", "rejected"):
        raise ContributionError("검토 결과를 골라 주세요.")
    with _conn(root) as conn:
        c = _row(conn, cid)
        if not c or c["status"] != "review_pending":
            raise ContributionError("검토할 제공이 없습니다.")
        conn.execute("UPDATE contributions SET status = ?, reviewed_by = ?, reviewed_at = ?, review_note = ? WHERE id = ?",
                     (decision, admin["id"], platform_db._now(), (note or "").strip()[:300], cid))
        platform_db.audit(conn, "contribution_review", decision, admin["id"], cid)
        conn.commit()


def withdraw(root: Path, actor_id: str, cid: str) -> list:
    """철회: 새 사용을 즉시 막고, 이미 쓰인 곳(사용 이력)을 돌려준다. 원본 기록은 그대로다."""
    with _conn(root) as conn:
        c = _row(conn, cid)
        if not c or c["status"] in ("withdrawn", "rejected"):
            raise ContributionError("철회할 제공이 없습니다.")
        role = platform_db.role_in(root, actor_id, c["workspace_id"])
        if role not in platform_db.MANAGE_ROLES and c["created_by"] != actor_id:
            raise PermissionError("철회할 권한이 없습니다.")
        now = platform_db._now()
        conn.execute("UPDATE contributions SET status = 'withdrawn', withdrawn_by = ?, withdrawn_at = ? WHERE id = ?", (actor_id, now, cid))
        conn.execute("UPDATE consent_grants SET withdrawn_at = ? WHERE contribution_id = ? AND withdrawn_at IS NULL", (now, cid))
        platform_db.audit(conn, "contribution_withdraw", "ok", actor_id, cid)
        conn.commit()
    return c["usage"]


def record_use(root: Path, cid: str, derived_ref: str, purpose: str) -> None:
    """공동 화면·지식이 이 제공을 썼다는 기록(철회 영향 추적용). 같은 사용은 한 번만."""
    with _conn(root) as conn:
        conn.execute("INSERT INTO lineage_edges (source_ref, derived_ref, purpose, at) VALUES (?, ?, ?, ?) "
                     "ON CONFLICT(source_ref, derived_ref, purpose) DO NOTHING", (cid, derived_ref, purpose, platform_db._now()))
        conn.commit()


def usable(root: Path, purpose: str, site_id: str | None = None, group_id: str | None = None) -> list:
    """지금 쓸 수 있는 제공: 승인 + 그 목적 동의가 살아 있음(철회 안 됨). 공동 화면·집계·지식은 이것만 읽는다."""
    where, args = ["c.status = 'approved'", "g.purpose = ?", "g.withdrawn_at IS NULL"], [purpose]
    if site_id:
        where.append("c.site_id = ?")
        args.append(site_id)
    if group_id:
        where += ["c.target_kind = 'group'", "c.target_id = ?"]
        args.append(group_id)
    with _conn(root) as conn:
        ids = [r[0] for r in conn.execute("SELECT c.id FROM contributions c JOIN consent_grants g ON g.contribution_id = c.id WHERE "
                                          + " AND ".join(where) + " ORDER BY c.created_at", args)]
        return [_row(conn, i) for i in ids]
