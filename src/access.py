"""로그인 모드의 접근 판단(PLAT-01, docs/product/specs/PLAT-01-auth-workspaces.md, D-034).

- `DETOUR_AUTH=on`일 때만 켜진다. 꺼져 있으면(기본) 모든 판단이 ‘이 컴퓨터’ 공간 기준으로 통과한다(로컬 도구 그대로).
- 기록의 공간: 진단은 `diagnosis.json`의 `workspace_id`(없으면 ‘이 컴퓨터’). 실행 기록·관찰 화면은 그것을 만든 진단을,
  과제 세트는 프로젝트를 따라간다. 연결된 진단이 없는 실행(예전 단일 과제 흐름)은 ‘이 컴퓨터’ 소속이다.
- 남의 공간 자원은 404로 숨긴다(존재 누출 금지). 쓰기 권한이 없으면 403.
"""

from __future__ import annotations

import hashlib
import os
import secrets
from pathlib import Path
from urllib.parse import urlparse

from flask import g, request, session

from . import diagnosis, platform_db

LOCAL = platform_db.LOCAL_WORKSPACE
# 로그인하지 않아도 보는 화면(D-041·D-042): 소개 홈과 승인된 사이트 목록·사이트 개요·공개 사례.
# 진단·프로젝트·과제 기록(내 정보)과 공동 연구·데이터 제공(게시판)은 로그인 뒤에만.
# 토큰으로만 여는 내부 주소(INFRA-01 Sandbox 결과 받기): 로그인·같은 출처 검사 대신 작업별 1회용 토큰을 검사한다
TOKEN_ENDPOINTS = {"job_upload", "job_commit"}
PUBLIC_ENDPOINTS = {"job_upload", "job_commit", "static", "auth_login", "auth_signup", "healthz", "index", "sites_page", "site_page",
                    "robots_txt", "ads_txt", "sitemap_xml", "rss_xml", "privacy_page", "terms_page", "contact_page", "about_page", "replay_image",
                    "explore_page", "explore_site", "explore_ops_image", "community_page", "community_post",
                    # 60초 챌린지: 로그인 없이 플레이(익명 공간 쿠키). 결과·이미지는 본인 시도만(D-055)
                    "challenges_page", "challenge_random", "challenges_mine", "challenge_intro", "challenge_start", "challenge_play",
                    "challenge_image", "challenge_events", "challenge_result", "challenge_attempt_delete",
                    "challenge_purge_task",
                    # D-059: 화면 이미지 분석·첫 클릭 테스트도 로그인 없이(익명 공간 쿠키). 결과는 본인만
                    "image_analyze", "image_result", "image_delete", "fc_intro", "fc_start", "fc_play", "fc_image", "fc_click", "fc_result",
                    # D-063: 기능 하나 더하기 공유 체험(소유자가 켠 링크)과 시작 화면
                    "lab_page", "lab_try", "lab_try_slot", "lab_try_shot", "lab_vote"}  # Cron: CRON_SECRET으로만 연다
# 공간 소유를 기록하지 않는 예전 경로: 로그인 모드에서는 열지 않는다
LEGACY_ENDPOINTS = {"analyze", "run_task", "api_analyze", "api_run_task", "tasks_page"}
# 공간에 쓰는 요청: viewer 금지(계정·공간 전환·로그아웃·로컬 기록 연결은 각자 따로 검사)
WRITE_ENDPOINTS = {"create_diagnosis", "start_diagnosis", "resume_diagnosis", "review_diagnosis_task", "create_task_set",
                   "task_set_new_version", "task_set_duplicate", "task_set_run", "add_run_review", "add_run_final",
                   "project_category", "project_site_link", "site_suggest", "contribution_new", "contribution_approve",
                   "contribution_withdraw", "site_import_tasks", "share_diagnosis", "unshare_diagnosis",
                   # viewer가 공간의 진단을 멈추거나 커뮤니티에 공개·공개 취소하고, 챌린지·문제 상태를 만들던 구멍(gstack 감사 2026-11-16,
                   # docs/audits/gstack/03-code-review.md H-3). 이 경로들은 공간 소유(owns_diag)만 보고 역할은 보지 않았다
                   "cancel_diagnosis", "publish_diagnosis", "withdraw_diagnosis", "challenge_new", "issue_status_new",
                   "fc_new",  # D-059 첫 클릭 테스트 만들기도 같은 이유(viewer 차단)
                   "lab_set", "lab_share",
                   "delete_diagnosis", "task_set_delete", "project_rename", "challenge_close",
                   "challenges_new_entry", "challenge_build_run", "challenge_build_finish",
                   "challenge_hf_submit", "challenge_hf_delete", "challenge_hf_ai_try"}  # D-083 사람이 만드는 챌린지  # D-075 관리 기능  # D-073 기능 실험실: 아이디어 생성(LLM 호출)·공유 링크 만들기/끊기도 viewer 차단(POST만)


def _auth_flag() -> str:
    return os.environ.get("DETOUR_AUTH", "auto").strip().lower()


def enabled() -> bool:
    """로그인 기능을 켜는가. DETOUR_AUTH=on(로그인 필수), 또는 자동: 계정 저장소(DATABASE_URL, Neon)가 연결돼 있으면(D-046)."""
    flag = _auth_flag()
    if flag in ("on", "1", "true", "yes", "required"):
        return True
    if flag in ("off", "0", "false", "no"):
        return False
    return bool(platform_db.database_url())


def login_optional() -> bool:
    """로그인 선택 모드(공개 사이트, D-046): 로그인하지 않아도 익명 공간에서 진단할 수 있고, 로그인하면 내 계정 공간을 쓴다.
    DETOUR_AUTH=on(로컬 서비스 실행, D-041)은 예전처럼 로그인 필수."""
    return enabled() and _auth_flag() not in ("on", "1", "true", "yes", "required")


# ── 비로그인 방문자 분리(공개 배포) ──
# 로그인 없이 쓰는 공개 사이트에서는 방문자(브라우저)마다 익명 공간을 둔다: 추측할 수 없는 쿠키 값의 해시가 공간 ID다.
# 그 공간에서 만든 진단만 보이고, 소유자가 없는 예전 기록(‘이 컴퓨터’)은 아무 방문자에게도 보이지 않는다.
# 로컬 도구(클라우드 저장 없음)는 예전처럼 ‘이 컴퓨터’ 하나를 함께 쓴다. DETOUR_GUEST_ISOLATION=on/off로 강제할 수 있다.
GUEST_COOKIE = "detour_guest"
SHARED_COOKIE = "detour_shared"
GUEST_PREFIX = "ws_guest_"


def guest_isolation() -> bool:
    if enabled():
        return False
    flag = os.environ.get("DETOUR_GUEST_ISOLATION", "auto").strip().lower()
    if flag in ("on", "1", "true", "yes"):
        return True
    if flag in ("off", "0", "false", "no"):
        return False
    from . import cloud_store

    return cloud_store.enabled()


def guest_workspace(token: str) -> str:
    return GUEST_PREFIX + hashlib.sha256(token.encode("utf-8")).hexdigest()[:32]


def _valid_token(value: str | None) -> bool:
    return bool(value) and 32 <= len(value) <= 128 and all(c.isalnum() or c in "-_" for c in value)


def scoped() -> bool:
    """기록을 공간별로 나눠 검사하는가(로그인 모드 또는 비로그인 방문자 분리)."""
    return bool(g.get("auth") or g.get("guest"))


def shared_tokens() -> set:
    """이 브라우저가 공유 링크로 연 진단의 토큰(읽기 전용)."""
    raw = request.cookies.get(SHARED_COOKIE) or ""
    return {t for t in raw.split(".") if _valid_token(t)}


def ensure_secret(app) -> None:
    """로그인 모드는 서명 키 없이 시작하지 않는다(AC-10). 쿠키: HttpOnly, SameSite=Lax.
    키: DETOUR_SECRET_KEY, 없으면 계정 저장소(Neon)에 한 번 만든 공유 키(모든 인스턴스가 같은 키로 세션을 읽는다)."""
    if not enabled():
        return
    key = os.environ.get("DETOUR_SECRET_KEY", "")
    url = platform_db.database_url()
    if len(key) < 16 and url:  # 저장소 키는 그 저장소(주소)에 묶어 둔다
        cached = getattr(app, "_detour_db_secret", None)
        if not cached or cached[0] != url:
            app._detour_db_secret = (url, platform_db.app_secret(Path(app.root_path).parent) or "")
        key = app._detour_db_secret[1]
    if len(key) < 16:
        raise RuntimeError("DETOUR_AUTH=on에는 16자 이상의 DETOUR_SECRET_KEY가 필요합니다.")
    if app.secret_key != key:
        app.secret_key = key
        app.config.update(SESSION_COOKIE_HTTPONLY=True, SESSION_COOKIE_SAMESITE="Lax")


def operators() -> set:
    return {platform_db.normalize_email(e) for e in os.environ.get("DETOUR_LOCAL_OPERATORS", "").split(",") if e.strip()}


def load_context(project_root: Path) -> None:
    """요청마다 현재 사용자·공간·역할을 g에 둔다. 세션의 공간 ID는 membership으로 다시 확인한다."""
    g.auth = enabled()
    g.user, g.workspaces, g.workspace_id, g.role, g._owners = None, [], LOCAL, "owner", None
    g.guest, g.new_guest_token = False, None
    if not g.auth:
        if guest_isolation():
            token = request.cookies.get(GUEST_COOKIE)
            if not _valid_token(token):
                token = g.new_guest_token = secrets.token_urlsafe(32)  # 응답에서 쿠키로 준다(web_app)
            g.guest, g.workspace_id = True, guest_workspace(token)
        return
    g.role = None
    user = platform_db.get_user(project_root, session.get("uid"))
    if not user:
        if session.get("uid"):
            session.clear()
        g.workspace_id = None  # 로그인하지 않은 방문자는 어떤 공간의 기록도 소유하지 않는다(‘이 컴퓨터’ 기록 누출 금지, D-041)
        if login_optional():  # 로그인 선택 모드: 익명 공간(쿠키)에서 쓴다 — 비로그인 방문자 분리와 같다
            token = request.cookies.get(GUEST_COOKIE)
            if not _valid_token(token):
                token = g.new_guest_token = secrets.token_urlsafe(32)
            g.guest, g.workspace_id, g.role = True, guest_workspace(token), "owner"
        return
    wss = platform_db.workspaces_for(project_root, user["id"])
    current = next((w for w in wss if w["id"] == session.get("ws")), wss[0] if wss else None)
    g.user, g.workspaces = user, wss
    g.workspace_id = current["id"] if current else None
    g.role = current["role"] if current else None


def same_origin() -> bool:
    """쓰기 요청의 출처 검사(CSRF, AC-8). Origin이 없으면 Referer를 본다. 둘 다 없으면 거절."""
    src = request.headers.get("Origin") or ""
    if not src or src == "null":
        ref = request.headers.get("Referer") or ""
        p = urlparse(ref)
        src = f"{p.scheme}://{p.netloc}" if p.scheme and p.netloc else ""
    # 호스트만 비교한다: 프록시(Vercel) 뒤에서는 앱이 보는 scheme이 http일 수 있다
    return bool(src) and urlparse(src).netloc == urlparse(request.host_url).netloc


def can_write() -> bool:
    return not g.get("auth") or g.get("role") in platform_db.WRITE_ROLES


def guest_token() -> str | None:
    """이 브라우저의 익명 공간 쿠키(소유 증명). 없거나 형식이 틀리면 None."""
    token = request.cookies.get(GUEST_COOKIE)
    return token if _valid_token(token) else None


# 로그인 선택 모드에서도 계정이 있어야 하는 화면(공간·구성원·초대·데이터 제공·공동 연구·관리)
ACCOUNT_ENDPOINTS = {"workspace_new", "workspace_switch", "local_records", "members_page", "members_invite",
                     "members_remove", "members_role", "invite_accept", "invite_revoke", "contributions_page",
                     "contribution_new", "contribution_page", "contribution_approve", "contribution_withdraw",
                     "groups_page", "group_new", "group_page", "group_close", "group_leave", "group_invite_new",
                     "group_invite_accept", "group_contribution", "group_contribution_decide", "group_contribution_review",
                     "admin_sites", "admin_site_review", "admin_contributions", "admin_contribution_review",
                     "project_site_link", "site_import_tasks", "site_suggest", "profile_page", "profile_update", "profile_password", "community_new", "community_edit", "community_comment", "community_preview",
                     "publish_diagnosis", "withdraw_diagnosis", "comment_new", "comment_agree", "comment_flag",
                     "comment_delete", "issue_status_new", "admin_flags", "admin_flag_resolve"}


def workspace_for_new() -> str | None:
    """새 진단에 적을 공간. 로그인 모드·비로그인 방문자 분리가 아니면 기록하지 않는다(기존 파일 형식 그대로)."""
    return g.workspace_id if scoped() else None


def is_operator() -> bool:
    return bool(g.get("user")) and platform_db.normalize_email(g.user.get("email")) in operators()


# ── 기록의 공간 ──
def diag_workspace(diag: dict | None) -> str:
    return (diag or {}).get("workspace_id") or LOCAL


def share_token(diag: dict | None) -> str | None:
    tok = ((diag or {}).get("share") or {}).get("token")
    return tok if _valid_token(tok) else None


def _owners(project_root: Path) -> dict:
    """요청 안에서 한 번만: 실행 기록·관찰 기록 ID → (공간, 공유 토큰)(그것을 만든 진단에서)."""
    if g.get("_owners") is None:
        runs, obs = {}, {}
        for d in diagnosis.DiagnosisStore(project_root).list(limit=100000):
            # 지운 진단의 실행·관찰 기록은 아무 공간의 것도 아니다(D-075)
            owner = (DELETED, None, False) if is_deleted(d) else (diag_workspace(d), share_token(d), is_community(d))
            if d.get("observation_run_id"):
                obs[d["observation_run_id"]] = owner
            for t in d.get("tasks") or []:
                if isinstance(t, dict) and t.get("path_run_id"):
                    runs[t["path_run_id"]] = owner
        g._owners = {"runs": runs, "obs": obs}
    return g._owners


# owns_*: 소유(쓰기 포함). can_view_*: 소유했거나 이 브라우저가 그 진단의 공유 링크를 열었다(읽기 전용).
DELETED = "__deleted__"


def is_deleted(diag: dict | None) -> bool:
    """소유자가 지운 진단(D-075). 기록 파일은 남지만(사용 한도 계산·저장소 구조) 어디에서도 보이거나 열리지 않는다."""
    return bool((diag or {}).get("deleted_at"))


def owns_diag(diag: dict | None) -> bool:
    if is_deleted(diag):
        return False
    return not scoped() or (diag is not None and diag_workspace(diag) == g.get("workspace_id"))


def is_community(diag: dict | None) -> bool:
    """소유자가 커뮤니티에 공개한 진단(D-047). 누구나 읽을 수 있고, 쓰기는 여전히 소유자만."""
    return (diag or {}).get("visibility") == "community"


def can_view_diag(diag: dict | None) -> bool:
    if is_deleted(diag):
        return False
    return owns_diag(diag) or is_community(diag) or (share_token(diag) is not None and share_token(diag) in shared_tokens())


def _owner_ok(owner: tuple, write: bool) -> bool:
    ws, tok, public = owner
    return ws == g.get("workspace_id") or (not write and (public or (tok is not None and tok in shared_tokens())))


def owns_run(project_root: Path, path_run_id: str) -> bool:
    return not scoped() or _owner_ok(_owners(project_root)["runs"].get(path_run_id, (LOCAL, None, False)), write=True)


def can_view_run(project_root: Path, path_run_id: str) -> bool:
    return not scoped() or _owner_ok(_owners(project_root)["runs"].get(path_run_id, (LOCAL, None, False)), write=False)


def owns_observation(project_root: Path, run_id: str) -> bool:
    return not scoped() or _owner_ok(_owners(project_root)["obs"].get(run_id, (LOCAL, None, False)), write=True)


def can_view_observation(project_root: Path, run_id: str) -> bool:
    return not scoped() or _owner_ok(_owners(project_root)["obs"].get(run_id, (LOCAL, None, False)), write=False)


def owns_task_set(project_root: Path, ts: dict | None) -> bool:
    if not scoped():
        return True
    return ts is not None and platform_db.project_workspace(project_root, ts.get("project_id")) == g.get("workspace_id")
