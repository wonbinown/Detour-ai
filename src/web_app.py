"""Web UI MVP v0.1.

기존 파이프라인(Observer -> Task Discovery -> Path Executor -> Step Friction
Analyzer)을 브라우저에서 처음부터 끝까지 쓸 수 있게 연결하는 orchestration
layer다. 각 모듈의 공개 함수를 직접 import해서 호출하며(subprocess로 CLI를
다시 실행하지 않음), 네 모듈의 내부 로직은 이 파일에서 전혀 수정하지 않는다.
기존 CLI(`python -m src.observer` 등)는 이 파일과 무관하게 그대로 동작한다.

흐름:
  GET  /            -> URL 입력 폼(Jinja2, 레거시)
  POST /analyze      -> Observer + Task Discovery(constrained) 실행 -> Task 선택 화면(HTML)
  POST /run-task      -> Path Executor + Step Friction Analyzer 실행 -> 결과 화면(HTML)
  GET  /screenshots/<path_run_id>/<filename> -> 기존 step_*.png를 그대로 서빙
  POST /api/analyze   -> 위 /analyze와 동일한 단계를 실행하고 JSON으로 반환(frontend_preview용)
  POST /api/run-task  -> 위 /run-task와 동일한 단계를 실행하고 JSON으로 반환(frontend_preview용)

/api/* 두 라우트는 frontend_preview(React SPA, Vite dev server)가 fetch로
호출하는 JSON API다. /analyze, /run-task(HTML) 라우트는 그대로 두고 별도
함수로 추가했다 — 기존 Jinja2 E2E를 절대 건드리지 않기 위해서다.

한 HTTP 요청 안에서 여러 단계(Observer+Task Discovery, 또는 Path Executor+
Step Friction Analyzer)를 동기적으로 처리한다 — WebSocket/Celery 등 비동기
인프라는 v0.1 범위 밖이다. 대신 폼 제출 시 JS(static/app.js)로 처리 중 상태
문구만 보여준다.

/analyze가 실제로 만드는 Task Candidate 파일은
data/task_candidates/<run_id>/task_candidates.json이다(task_discovery.py의
save_task_candidates()가 만드는 파일명). /run-task는 이 파일을
load_web_task_candidate()로 다시 열어 run_id+task_id를 서버에서 재검증한다 —
path_executor.load_task_candidate()가 기대하는 constrained_v0.1.json/
open_v0.1.json(task_discovery_compare.py 전용 파일명)과는 다른 파일이므로
그 함수는 Web UI에서 쓰지 않는다.
"""

from __future__ import annotations

import functools
import json
import tarfile
from datetime import datetime, timezone
import logging
import os
import time
import secrets
import threading
import re
from pathlib import Path
from urllib.parse import urlparse

from flask import Flask, abort, flash, g, jsonify, redirect, render_template, request, send_from_directory, session, url_for
from flask.sessions import SecureCookieSessionInterface

from . import (
    challenge,
    community_hub,
    access,
    cloud_store,
    server_config,
    catalog,
    community,
    contributions,
    browser_safety,
    diagnosis,
    diagnosis_view,
    challenge_stats,
    feature_lab,
    explore_view,
    first_click,
    human_challenge,
    image_ux,
    observer,
    quick_ux,
    outcome_judge,
    path_executor,
    platform_db,
    result_view,
    reviews,
    comparison,
    task_sets,
    step_friction_analyzer,
    task_discovery,
    task_validator,
)
from . import guidelines, ui_audit
from . import ux_dashboard as ux_dashboard_mod
from .llm_client import LLMClientError

APP_ROOT = Path(__file__).resolve().parents[1]  # 코드·templates·static
# 실행 기록·DB를 쌓는 곳(그 아래 data/). 기본은 코드 폴더. Vercel 함수는 코드 폴더가 읽기 전용이고 /tmp만 쓸 수 있어
# 그곳을 쓴다 — 인스턴스마다 따로이고 사라지는 공간이다(영구 저장은 docs/VERCEL_DEPLOYMENT.md).
if os.environ.get("VERCEL") == "1":
    os.environ.setdefault("DETOUR_STORAGE_ROOT", "/tmp/detour")
    os.environ.setdefault("DETOUR_LLM_USAGE_LOG", "/tmp/detour/data/llm_usage.jsonl")
PROJECT_ROOT = Path(os.environ.get("DETOUR_STORAGE_ROOT") or APP_ROOT)

# Task Discovery는 constrained_representative_v0.1만 사용한다 — open_v0.1은
# baseline 비교 연구용이고, 최종 사용자에게 노출할 대표 Task 목록으로는
# constrained가 적합하다(0~5개로 제한되고 "대표성" 규칙이 명시돼 있음).
TASK_METHOD = "constrained"

_SAFE_ID_RE = re.compile(r"^[A-Za-z0-9_]+$")
_SAFE_TASK_ID_RE = re.compile(r"^[A-Za-z0-9_-]+$")
_SAFE_SCREENSHOT_RE = re.compile(r"^(step_\d{3}(_after)?|final)\.png$")  # _after: 단계 직후 화면(C1)

METRIC_LABELS = {
    "predicted_findability": "Target Findability",
    "label_clarity": "Label Clarity",
    "choice_clarity": "Choice Clarity",
    "visual_clarity": "Visual Clarity",
    "navigation_effort": "Navigation Effort",
}

app = Flask(
    __name__,
    template_folder=str(APP_ROOT / "templates"),
    static_folder=str(APP_ROOT / "static"),
)
app.logger.setLevel(logging.INFO)
# 로그인 모드(PLAT-01, D-034)는 시작할 때 서명 키를 정한다. 세션은 요청 처리보다 먼저 열리므로 여기서 해야 한다.
if access.enabled():
    access.ensure_secret(app)


class _LazySecretSession(SecureCookieSessionInterface):
    """세션을 여는 순간에 서명 키를 준비한다. 키를 계정 저장소(Neon)에서 받는 경우(D-046), 새 인스턴스의 첫 요청이
    가입·로그인이어도 세션을 쓸 수 있게(import 때 저장소에 닿지 못했어도)."""

    def get_signing_serializer(self, app):
        if not app.secret_key and access.enabled():
            try:
                access.ensure_secret(app)
            except Exception:  # noqa: BLE001 — 키가 없으면 세션 없이 응답한다(로그인만 안 된다)
                app.logger.exception("세션 서명 키를 준비하지 못함")
        return super().get_signing_serializer(app)


app.session_interface = _LazySecretSession()
server_config.apply(app)  # 세션 만료·쿠키·보안 헤더·프록시(D-039)
# 값 자체는 절대 로그에 남기지 않는다 — .llm_client가 .env를 이미 읽은
# 뒤이므로(위 import 시점에 처리됨), 여기서는 그 결과만 확인한다. 매번
# 새 PowerShell 세션에서 $env:OPENAI_API_KEY를 다시 설정했는지 헷갈릴 때
# 이 한 줄로 바로 확인할 수 있다.
app.logger.info("OPENAI_API_KEY loaded: %s", bool(os.environ.get("OPENAI_API_KEY")))


# 챌린지 기록은 Neon에만 쓴다: 이벤트·결과·내 기록 요청은 Blob 목록 조회·올리기를 하지 않는다(무료 한도, D-055)
_NO_SYNC = {"challenge_events", "challenge_start", "challenge_result", "challenges_mine", "challenge_attempt_delete",
            "challenges_page", "challenge_random", "challenge_intro", "challenge_play", "challenge_image", "challenge_purge_task",
            "image_analyze", "image_result", "image_delete", "fc_intro", "fc_start", "fc_play", "fc_image", "fc_click", "fc_result",
            "lab_try", "lab_try_slot", "lab_vote",  # 공유 체험은 Neon만 읽는다(D-063)
            "static", "healthz", "robots_txt", "ads_txt", "sitemap_xml", "rss_xml", "privacy_page", "terms_page", "contact_page", "about_page",
            "challenge_hf_raw", "challenge_hf_cover", "replay_image",  # 사람 챌린지 이미지는 객체 저장소에서 바로 읽는다(D-083)
            "job_upload", "job_commit"}  # Sandbox 결과 받기는 저장소에 직접 반영한다(INFRA-01)


@app.before_request
def _cloud_sync_in():
    """Vercel(Blob 연결 시): 요청 전에 다른 인스턴스·작업이 올린 기록을 받고, 바뀐 파일을 찾을 기준을 잡는다."""
    if not cloud_store.enabled() or request.endpoint in _NO_SYNC:
        return None
    from vercel.headers import set_headers

    set_headers(dict(request.headers))  # Sandbox를 만들 때 쓰는 OIDC 토큰은 요청 헤더로 온다
    try:
        # 진단 상태 폴링(2초마다)은 Blob 목록을 보지 않는다 — 진행 상황은 Sandbox에서, 끝난 결과는 끝을 안 순간 받는다.
        # Blob 목록 조회는 Hobby 고급 작업(월 2,000회)이라 폴링마다 하면 한도를 넘는다(D-045)
        if request.endpoint == "diagnosis_api":
            pass
        elif request.method == "POST":
            cloud_store.pull(PROJECT_ROOT, force=True)  # 기록을 바꾸는 요청: 오래된 사본 위에 쓰지 않게 바로 받는다
        else:
            # neon 모드: 자기 기록이 있을 수 있는 방문자만 TTL마다, 크롤러·첫 방문자는 인스턴스당 한 번(INFRA-01)
            cloud_store.pull_page(PROJECT_ROOT, _may_own_records())
    except Exception as e:  # noqa: BLE001 — 받지 못해도 지금 기록으로 응답한다
        cloud_store.note_error(e)
        app.logger.exception("기록을 받지 못함")
    g._sync_before = cloud_store.snapshot(PROJECT_ROOT)
    return None


def _may_own_records() -> bool:
    """로그인했거나 익명 공간·공유 링크 쿠키가 있는 방문자(자기 기록을 볼 수 있다). 크롤러·처음 온 방문자는 아니다."""
    return bool(session.get("uid") or request.cookies.get(access.GUEST_COOKIE) or request.cookies.get(access.SHARED_COOKIE))


@app.after_request
def _guest_cookie(response):
    """비로그인 방문자 분리: 처음 온 브라우저에 익명 공간 쿠키를 준다. 사람마다 다른 화면이므로 공유 캐시에 두지 않는다."""
    if g.get("new_guest_token"):
        response.set_cookie(access.GUEST_COOKIE, g.new_guest_token, max_age=365 * 24 * 3600, httponly=True,
                            secure=request.is_secure or bool(os.environ.get("VERCEL")), samesite="Lax")
    if g.get("guest") and request.endpoint != "static":
        response.headers["Cache-Control"] = "private, no-store"
        response.vary.add("Cookie")
    return response


@app.after_request
def _cloud_sync_out(response):
    before = g.pop("_sync_before", None)
    if before is not None:
        try:
            cloud_store.push(PROJECT_ROOT, before)
        except Exception as e:  # noqa: BLE001
            cloud_store.note_error(e)
            app.logger.exception("기록을 올리지 못함")
            if cloud_store.neon_mode() and request.method == "POST" and response.status_code < 400:
                # 저장하지 못했는데 성공처럼 보이지 않게(INFRA-01). 바뀐 파일은 다음에 저장이 될 때 함께 다시 올린다
                return app.make_response((render_template("error.html", stage="저장 실패", message=SAVE_FAILED_MESSAGE), 503))
    return response


SAVE_FAILED_MESSAGE = ("방금 바꾼 내용을 진단 기록 저장소에 저장하지 못했습니다. 저장소가 복구되면 자동으로 다시 저장하지만, "
                       "그 전까지 다른 화면이나 다른 기기에서는 바뀌기 전 상태로 보일 수 있습니다. 잠시 뒤 다시 확인해 주세요.")


# 저장소 장애(cloud_store.outage) 때 보이는 안내. 내부 원인·서비스 이름은 넣지 않는다
STORAGE_DOWN_MESSAGE = ("진단 기록 저장소를 일시적으로 사용할 수 없어 새 진단과 과제 수행을 잠시 받지 않습니다. "
                        "이미 저장된 기록은 지워지지 않았고, 저장소가 복구되면 다시 보입니다. 잠시 뒤 다시 시도해 주세요.")


@app.context_processor
def _inject_storage_outage():
    return {"storage_outage": cloud_store.outage()}


@app.errorhandler(Exception)
def _storage_outage_error(e):
    """저장소 장애로 요청을 끝내지 못했으면 HTTP 500 대신 503과 안내(원인은 로그에만). 그 밖의 오류는 그대로 둔다."""
    from werkzeug.exceptions import HTTPException

    if isinstance(e, HTTPException):
        return e  # 404·405 등은 원래 응답 그대로(다시 올리면 500이 된다)
    if not cloud_store.note_error(e):
        raise e
    app.logger.exception("저장소 장애로 요청을 끝내지 못함: %s %s", request.method, request.path)
    return render_template("error.html", stage="저장소 일시 중단", message=STORAGE_DOWN_MESSAGE), 503


@app.before_request
def _canonical_host():
    """대표 주소 유지(검색 등록): DETOUR_REDIRECT_HOSTS(쉼표 구분, 예: detourai.co.kr)로 들어오면
    DETOUR_SITE_URL(예: https://www.detourai.co.kr)의 같은 경로로 301. 둘 중 하나라도 없으면 아무것도 하지 않는다."""
    site = os.environ.get("DETOUR_SITE_URL", "").rstrip("/")
    hosts = {h.strip().lower() for h in os.environ.get("DETOUR_REDIRECT_HOSTS", "").split(",") if h.strip()}
    if site and request.host.split(":")[0].lower() in hosts:
        return redirect(site + request.full_path.rstrip("?"), code=301)
    return None


@app.before_request
def _auth_gate():
    """로그인 모드(PLAT-01, D-034): 사용자·공간 확인 → 예전 경로 차단 → 쓰기 출처 검사 → 로그인 요구 → 쓰기 권한."""
    access.ensure_secret(app)
    access.load_context(PROJECT_ROOT)
    if not access.enabled():
        if g.get("guest"):  # 공개 배포의 비로그인 방문자: 공간 소유를 남기지 않는 예전 경로를 닫고, 쓰기는 같은 출처만
            if (request.endpoint or "") in access.LEGACY_ENDPOINTS:
                abort(404)
            if request.method == "POST" and not access.same_origin() and (request.endpoint or "") not in access.TOKEN_ENDPOINTS:
                abort(403)
        return None
    endpoint = request.endpoint or ""
    if endpoint in access.LEGACY_ENDPOINTS:
        abort(404)
    if request.method == "POST" and not access.same_origin() and endpoint not in access.TOKEN_ENDPOINTS:
        abort(403)
    if endpoint in access.PUBLIC_ENDPOINTS or not request.endpoint:  # 없는 경로는 그대로 404(로그인으로 보내지 않는다)
        return None
    if not g.user and access.login_optional() and endpoint not in access.ACCOUNT_ENDPOINTS:
        return None  # 로그인 선택 모드(D-046): 익명 공간에서 진단·기록을 쓴다. 계정 화면만 로그인을 요구한다
    if not g.user:
        if request.method == "POST" and endpoint == "create_diagnosis":
            # 홈에서 주소를 넣고 시작했으면 로그인 뒤 그 주소가 채워진 홈으로 돌아온다(D-041)
            return redirect(url_for("auth_login", next=url_for("index", url=(request.form.get("url") or "")[:500].strip() or None)))
        return redirect(url_for("auth_login", next=request.full_path.rstrip("?") if request.method == "GET" else _same_site_referrer()))
    if request.method == "POST" and endpoint in access.WRITE_ENDPOINTS and not access.can_write():
        abort(403)
    return None


@app.context_processor
def _inject_auth():
    return {"auth_on": g.get("auth", False), "current_user": g.get("user"), "my_workspaces": g.get("workspaces") or [],
            "current_workspace": g.get("workspace_id"), "can_write": access.can_write(), "is_operator": access.is_operator(),
            "is_platform_admin": catalog.is_admin(g.get("user")),
            "login_optional": bool(g.get("auth")) and access.login_optional()}


@app.context_processor
def _inject_llm_mode():
    """모든 화면에 현재 LLM provider를 알린다. fake면 결과 내용이 규칙으로 만든 Mock임을 배너로 표시."""
    from .llm_client import current_provider

    try:
        return {"llm_provider": current_provider()}
    except LLMClientError:
        return {"llm_provider": "invalid"}


@app.context_processor
def _inject_diag_quota():
    """새 진단 폼에 오늘 남은 횟수를 미리 보여 준다(QA-01, D-058). 폼이 있는 화면에서 부를 때만 센다. 로컬 실행은 한도 없음(None).
    로그인 혜택 안내는 운영에서 로그인·가입이 실제로 열려 있을 때(로그인 선택 모드)만 보인다."""
    def diag_quota():
        if cloud_store.outage():  # 저장소가 멈춘 동안에는 '남은 횟수'로 새 진단이 되는 것처럼 보이지 않게(D-060)
            return None
        try:
            fn = getattr(_diag_runtime()[1], "quota_today", None)
            q = fn(_quota_owner(), member=bool(g.get("user"))) if fn else None
        except Exception:  # noqa: BLE001 — 안내가 실패해도 폼은 보인다
            app.logger.exception("남은 진단 수를 세지 못함")
            return None
        if q:
            q["login_benefit"] = (not q["member"] and access.enabled() and access.login_optional()
                                  and q["member_limit"] > q["limit"])
        return q

    def quota_refunded(d: dict) -> bool:
        """이 진단이 결과 없이 끝나 이용 횟수에서 빠졌는지(한도를 세는 운영 기록만)."""
        if not d.get("cloud_started_day"):
            return False
        from . import cloud_runner
        return cloud_runner.no_result(d)
    return {"diag_quota": diag_quota, "quota_refunded": quota_refunded}


def _vr_cards(vr: dict | None) -> dict:
    """AI 화면 분석 제안이 참고한 지침 카드(검증을 통과한 ID만) → 화면값."""
    ids = {g for s in (vr or {}).get("suggestions") or [] for g in s.get("guide_ids") or []}
    return {c["card_id"]: c for c in guidelines.rule_cards(sorted(ids))}


@app.context_processor
def _inject_quick_ux():
    """빠른 UX 점검(D-059): 진단 화면이 부를 때만 관찰 기록을 읽는다. 새 AI 호출·Sandbox 없음."""
    def quick_ux_for(d: dict):
        try:
            return quick_ux.for_diagnosis(PROJECT_ROOT, d)
        except Exception:  # noqa: BLE001 — 점검이 실패해도 진단 화면은 그대로
            app.logger.exception("빠른 UX 점검을 만들지 못함")
            return None
    def _png_size(path):
        """PNG 머리에서 (폭, 높이). 없거나 읽지 못하면 None."""
        import struct
        try:
            with open(path, "rb") as f:
                head = f.read(24)
            return struct.unpack(">II", head[16:24]) if head[:8] == b"\x89PNG\r\n\x1a\n" else None
        except (OSError, struct.error):
            return None

    def ui_audit_for(d: dict, shot_url: str | None = None):
        """UXA-01·02: 관찰 단계에서 저장한 화면·접근성 규칙 검사 결과. 기록이 없는 진단(플래그를 켜기 전·예전 진단)은 None."""
        try:
            run_id = d.get("observation_run_id")
            raw = ui_audit.load(PROJECT_ROOT, run_id)
            if not raw:
                return None
            return ui_audit.report_view(raw, guidelines.rule_cards, shot_url,
                                        url_for("observation_mobile_screenshot", run_id=run_id),
                                        shot_size=_png_size(PROJECT_ROOT / "data" / "runs" / run_id / "screenshot.png"))
        except Exception:  # noqa: BLE001 — 검사 화면이 실패해도 진단 화면은 그대로
            app.logger.exception("규칙 검사 결과를 그리지 못함")
            return None
    def visual_for(d: dict):
        """UXA-03: 상세 진단의 AI 화면 분석(검증을 통과한 제안만). 기록이 없으면 None."""
        try:
            from . import visual_review

            return visual_review.view(visual_review.load(PROJECT_ROOT, d.get("observation_run_id")))
        except Exception:  # noqa: BLE001
            app.logger.exception("AI 화면 분석 결과를 그리지 못함")
            return None
    return {"quick_ux_for": quick_ux_for, "quick_ux_view": quick_ux.review_view, "ui_audit_for": ui_audit_for, "visual_for": visual_for,
            "detailed_available": ui_audit.detailed_available, "diag_mode": ui_audit.mode_of, "rule_cards_by_id": _vr_cards}


def _quota_owner() -> str | None:
    """이용 횟수를 세는 주인: 로그인했으면 계정, 아니면 브라우저의 익명 공간(쿠키)."""
    return ("u:" + g.user["id"]) if g.get("user") else access.workspace_for_new()


@app.template_filter("score_or_dash")
def score_or_dash(value):
    return value if value is not None else "—"


UNSAFE_URL_MESSAGE = (
    "공개 인터넷 주소만 분석할 수 있습니다. 내부망·localhost·사설 IP·허용되지 않은 포트는 "
    "보안 정책상 열지 않습니다."
)


def _unsafe_url_reason(url: str) -> str | None:
    """브라우저를 띄우기 전에 SSRF 정책을 검사한다. 허용되면 None."""
    decision = browser_safety.default_policy().check_url(url)
    return None if decision.allowed else decision.reason


def _run_task_validation(run_id: str, td_result: dict) -> dict:
    """Task Validator 실행 -> data/task_specs/<run_id>/task_specs.json 저장.
    성공 기준은 이 파일에만 있고, Executor로 가는 task_info에는 들어가지 않는다."""
    evidence = task_discovery.load_evidence(PROJECT_ROOT / "data" / "runs" / run_id / "evidence.json")
    specs = task_validator.validate_tasks(td_result, task_discovery.trim_evidence(evidence))
    task_validator.save_task_specs(PROJECT_ROOT, run_id, specs)
    return specs


def _run_judgement(path_run_id: str, run_id: str, task_id: str) -> dict:
    """Outcome Judge + 실패 원인 분류 -> data/judgements/<path_run_id>/judgement.json."""
    spec = task_validator.load_task_spec(PROJECT_ROOT, run_id, task_id)
    return outcome_judge.judge_and_classify(PROJECT_ROOT, path_run_id, spec)


def _merge_validation(tasks: list, specs: dict | None) -> list:
    """화면에 보여줄 검증 상태만 붙인다. success_criteria는 응답에 넣지 않는다(서버 파일에만 존재)."""
    by_id = {s["task_id"]: s for s in (specs or {}).get("task_specs", [])}
    merged = []
    for t in tasks:
        spec = by_id.get(t.get("task_id"))
        validation = {
            "status": spec["status"] if spec else "unvalidated",
            "issues": spec["validation"]["issues"] if spec else [],
            "warnings": spec["validation"]["warnings"] if spec else ["validator_not_run"],
            "has_success_criteria": bool(spec and spec["success_criteria"]),
        }
        merged.append({**t, "validation": validation, "selectable": validation["status"] != "rejected"})
    return merged


def _task_rejected(run_id: str, task_id: str) -> bool:
    spec = task_validator.load_task_spec(PROJECT_ROOT, run_id, task_id)
    return bool(spec and spec.get("status") == "rejected")


def _judge_safely(path_run_id: str, run_id: str, task_id: str) -> dict | None:
    """판정 실패가 결과 화면 전체를 막지 않게 한다. 실패하면 None(=판정 없음)으로 두고,
    Friction은 Executor 자기 판정 기준(completion_basis=executor_self_report)으로 표시된다."""
    try:
        return _run_judgement(path_run_id, run_id, task_id)
    except Exception:  # noqa: BLE001
        app.logger.exception("Outcome Judge 실패: path_run_id=%s", path_run_id)
        return None


def _site_label(url: str) -> str:
    netloc = urlparse(url).netloc
    return netloc or url


def load_web_task_candidate(project_root: Path, run_id: str, task_id: str) -> dict:
    """/analyze가 실제로 만든 data/task_candidates/<run_id>/task_candidates.json을
    source of truth로 다시 열어, run_id+task_id로 candidate를 서버에서 재검증해
    찾는다. 브라우저가 hidden field로 보낸 task 문구는 신뢰하지 않는다 —
    task_id로 이 파일을 다시 조회해서 얻은 값만 쓴다.

    task_discovery.run_for_run_id()가 실제로 저장하는 파일이 바로 이것이다
    (task_discovery.py의 save_task_candidates()가 만드는 파일명).
    path_executor.load_task_candidate()는 method별 파일(constrained_v0.1.json /
    open_v0.1.json, task_discovery_compare.py 전용)을 읽는 별개의 용도라서
    Web UI에서는 쓰지 않는다 — path_executor.py는 이 함수와 무관하게 그대로 둔다.

    실패 시 path_executor.PathExecutorError를 던진다 — /run-task의 기존
    예외 처리(except path_executor.PathExecutorError)를 그대로 재사용하기
    위함이며, path_executor.py 자체를 import만 하고 수정하지 않는다.
    """
    path = project_root / "data" / "task_candidates" / run_id / "task_candidates.json"
    if not path.exists():
        raise path_executor.PathExecutorError(f"Task Candidate 파일을 찾을 수 없습니다: {path}")

    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, json.JSONDecodeError) as e:
        raise path_executor.PathExecutorError(
            f"Task Candidate 파일을 읽을 수 없습니다: {path} ({e})"
        ) from e

    candidates = data.get("task_candidates", [])
    match = next((c for c in candidates if c.get("task_id") == task_id), None)
    if match is None:
        raise path_executor.PathExecutorError(f"task_id {task_id!r}를 {path}에서 찾을 수 없습니다.")

    start_url = (data.get("page") or {}).get("url")
    if not start_url:
        raise path_executor.PathExecutorError(f"{path}에 page.url이 없습니다.")

    return {
        "task_method": TASK_METHOD,
        "task_id": task_id,
        "task": match["task"],
        "start_url": start_url,
        "source_observation_run_id": data.get("run_id", run_id),
    }


def _build_steps_view(path_run_id: str, path_result: dict, friction_result: dict) -> list:
    """path_result.json(title 보유)과 friction_result.json(metrics 보유)을
    step_no 기준으로 화면 표시용으로만 합친다 — 새로운 분석을 만들지 않고,
    두 기존 결과의 필드를 그대로 나열한다."""
    path_steps_by_no = {s["step_no"]: s for s in path_result.get("steps", [])}
    views = []
    for fs in friction_result.get("steps", []):
        ps = path_steps_by_no.get(fs["step_no"], {})
        metrics = fs.get("metrics")

        # choice_competition(높을수록 나쁨)을 overall과 같은 방향(choice_clarity,
        # 높을수록 좋음)으로 화면에 보여주기 위한 표시 전용 변환이다. 값 자체는
        # step_friction_analyzer.compute_overall()이 쓰는 것과 동일한 공식
        # (100 - choice_competition)이며, 여기서는 저장된 값을 다시 계산하지
        # 않고 그대로 뒤집기만 한다.
        choice_clarity = None
        if metrics and metrics["choice_competition"]["score"] is not None:
            choice_clarity = 100 - metrics["choice_competition"]["score"]

        views.append(
            {
                "step_no": fs["step_no"],
                "title": ps.get("title") or fs.get("url"),
                "url": fs.get("url"),
                "goal_candidates": fs.get("goal_candidates"),
                "target": fs.get("target"),
                "metrics": metrics,
                "choice_clarity": choice_clarity,
                "skipped_reason": fs.get("skipped_reason"),
                "screenshot_url": url_for(
                    "screenshot", path_run_id=path_run_id, filename=f"step_{fs['step_no']:03d}.png"
                ),
            }
        )
    return views


def _load_target_bounding_box(project_root: Path, path_run_id: str, step_no: int, element_id: str | None) -> dict | None:
    """path_executor.execute_path()가 각 Step마다 이미 저장해 둔
    data/path_runs/<path_run_id>/steps/step_NNN.json evidence(elements 배열,
    각 요소에 bounding_box 포함)에서 target element_id와 일치하는 좌표를
    찾는다. 이 파일은 path_executor.py가 실행 중 이미 쓰는 파일을 읽기만
    할 뿐이며, path_executor.py 자체는 전혀 수정하지 않는다.

    friction_result.json의 target에는 bounding_box가 없으므로(그 구조는
    step_friction_analyzer.py가 고정하며 이 함수는 그 모듈도 건드리지
    않는다) API 응답을 만들 때 이 web orchestration layer에서만 합친다.
    파일이 없거나, 파싱에 실패하거나, 일치하는 element_id가 없으면 None을
    반환한다 — 이 경우 프론트는 임의 좌표를 그리지 않고 overlay 없이
    Screenshot만 보여준다.
    """
    if not element_id:
        return None
    step_path = project_root / "data" / "path_runs" / path_run_id / "steps" / f"step_{step_no:03d}.json"
    if not step_path.exists():
        return None
    try:
        with open(step_path, "r", encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, json.JSONDecodeError):
        return None
    for element in data.get("elements", []):
        if element.get("element_id") == element_id:
            return element.get("bounding_box")
    return None


def _diag_runtime():
    return diagnosis.runtime(PROJECT_ROOT)


DIAG_URLS = {
    "screenshot": lambda pid, filename: url_for("screenshot", path_run_id=pid, filename=filename),
    "observation": lambda run_id: url_for("observation_screenshot", run_id=run_id),
    "task": lambda did, tid: url_for("diagnosis_task", diagnosis_id=did, task_id=tid),
    "diagnosis": lambda did: url_for("diagnosis_page", diagnosis_id=did),
}


@app.errorhandler(404)
def not_found(_e):
    g.thin_page = True  # 오류 화면에는 광고를 싣지 않고 검색에서도 뺀다(D-072)
    return render_template("error.html", stage="찾을 수 없음",
                           message="주소에 해당하는 진단이나 기록이 없습니다. 진단 목록에서 다시 찾아 주세요."), 404


@app.errorhandler(403)
def forbidden(_e):
    g.thin_page = True
    return render_template("error.html", stage="권한 없음",
                           message="이 작업 공간에서 이 일을 할 권한이 없거나, 다른 사이트에서 보낸 요청입니다."), 403


@app.errorhandler(400)
def bad_request(_e):
    g.thin_page = True
    return render_template("error.html", stage="잘못된 요청",
                           message="보낸 값이 올바르지 않습니다. 화면을 새로 고친 뒤 다시 시도해 주세요."), 400


@app.template_filter("validation_text")
def validation_text(code):
    return diagnosis_view.VALIDATION_TEXT.get(code, code)


# 첫 화면 '예시로 해보기' 주소: 사이트 탐색의 운영팀 등록 사이트 가운데 로그인 없이 과제를 해 볼 수 있는 곳(D-049·D-052)
# 정부24는 자동 브라우저에 접속 차단 화면을 보여 진단이 늘 실패한다(2026-11-23 국내망·운영 모두 확인, D-071)
HOME_EXAMPLES = [("K-MOOC", "https://www.kmooc.kr/"), ("교보문고", "https://www.kyobobook.co.kr/"), ("GitHub Docs", "https://docs.github.com/")]


def _home(form_error=None, prefill_url=None, status=200):
    store, _ = _diag_runtime()
    diags = store.list(limit=30, where=access.owns_diag)
    cards = diagnosis_view.home_cards(PROJECT_ROOT, diags, DIAG_URLS)
    # 판정 검수 집계는 공간 구분 없이 세므로 로그인 모드에서는 보이지 않는다(다른 공간 수치 누출 금지)
    quality = diagnosis.review_agreement(PROJECT_ROOT) if not access.scoped() else {"agree": 0, "disagree": 0, "unsure": 0, "split": 0, "rate": None}
    hero = diagnosis_view.hero_replay(PROJECT_ROOT, diags, DIAG_URLS)
    try:  # 첫 화면의 실제 사례(공개 진단만). 없거나 못 읽으면 그 구간을 생략한다
        cases = _featured_cases()
    except Exception:  # noqa: BLE001
        app.logger.exception("첫 화면 사례를 읽지 못함")
        cases = []
    try:  # 사람 vs AI 구간(D-084): 실제 챌린지·실제 기록만. 못 읽으면 빈 상태로 보인다(첫 화면이 깨지지 않게)
        play = _home_play()
    except Exception:  # noqa: BLE001
        app.logger.exception("첫 화면 챌린지 구간을 읽지 못함")
        play = {"featured": None, "others": [], "cards": [], "stats": None, "cta": url_for("challenges_page"), "compare": None, "posts": []}
    try:  # 내 기록(D-085): 이 방문자 자신의 기록만. 캐시하지 않는다(사람마다 다름). 참여 기록이 없는 방문자는 DB를 읽지 않는다
        mine = _home_my_record((play.get("compare") or {}).get("ch"))
    except Exception:  # noqa: BLE001
        app.logger.exception("첫 화면 내 기록을 읽지 못함")
        mine = None
    return render_template("home.html", cards=cards, quality=quality, form_error=form_error,
                           prefill_url=prefill_url, hero=hero, cases=cases, examples=HOME_EXAMPLES, play=play, mine=mine), status


_HOME_PLAY: dict = {}
HOME_PLAY_TTL = 60  # 초. 접속이 늘어도 메인 한 번에 DB를 다시 읽지 않는다(같은 인스턴스 안에서 1분에 한 번)


def _home_play() -> dict:
    """메인의 사람 vs AI 구간 데이터: 열린 챌린지 카드 3개, 실제 수치, 바로 시작할 60초 챌린지, 사람·AI 비교 1건, 최근 공개 글.
    LLM·브라우저·외부 호출 없음. 숫자는 저장된 기록에서만 센다(가짜 참여 수·순위·승률 없음)."""
    key = platform_db.database_url() or str(PROJECT_ROOT)
    hit = _HOME_PLAY.get(key)
    now = time.monotonic()
    if hit and now - hit[0] < HOME_PLAY_TTL:
        return hit[1]
    paths = [c for c in challenge.list_cards(PROJECT_ROOT, limit=60) if c["mode"] != first_click.MODE]
    ids = [c["id"] for c in paths]
    people, ai_ms = challenge_stats.people_counts(PROJECT_ROOT, ids), challenge_stats.agent_times(PROJECT_ROOT, ids)
    for c in paths:
        c["people"], c["ai_ms"] = people.get(c["id"], 0), ai_ms.get(c["id"])
    featured, others = _home_pick(paths)
    shown = [c for c in [featured, *others] if c]
    short = featured or next((c for c in paths if c["level"]["key"] == "short"), None)
    cta = url_for("challenge_intro", cid=short["id"]) if short else url_for("challenges_page")
    compare = None
    pick = featured or next((c for c in paths if c.get("origin_kind") != "manual"), None)
    if pick:
        ch = challenge.get(PROJECT_ROOT, pick["id"])
        if ch and ch.get("agent"):
            snap = ch["snapshot"] or {}
            steps = [(p.get("go") or {}).get("text") or "글자 없는 요소" for p in (snap.get("pages") or [])[:-1]]
            compare = {"ch": ch, "title": challenge.display_title(ch), "level": challenge.level_info(snap), "ai": ch["agent"]["metrics"] or {},
                       "steps": steps, "crowd": challenge_stats.crowd(PROJECT_ROOT, ch), "model": snap.get("model"),
                       "ran": (snap.get("agent_started_at") or "")[:10]}
    data = {"featured": featured, "others": others, "cards": shown, "stats": challenge_stats.overview(PROJECT_ROOT), "cta": cta,
            "cta_short": bool(short), "compare": compare, "posts": community_hub.public_posts(PROJECT_ROOT, limit=4)}
    for p in data["posts"]:  # 매거진 썸네일(D-085): 글 본문에 실제로 들어 있는 첫 화면 캡처만(꾸밈 그림을 새로 만들지 않는다)
        m = next((community_hub.POST_IMAGE.match(line.strip()) for line in (p.get("body") or "").splitlines()
                  if community_hub.POST_IMAGE.match(line.strip())), None)
        p["thumb"] = m.group(2) if m else None
    _HOME_PLAY[key] = (now, data)
    return data


def _home_pick(paths: list) -> tuple:
    """메인 대표 챌린지 1개 + 일반 2개(D-085). 대표는 처음 온 사람이 고르기 쉬운 것: AI가 먼저 간 챌린지 가운데
    AI 실행 기록(시간)이 있고, 화면을 적게 넘기고, 제한 시간이 짧은 것(같으면 운영팀 데모 먼저 — 저장 화면을 운영팀이 확인함).
    일반 2개는 대표와 다른 사이트를 먼저 고른다. 참여 수·인기로 고르지 않는다(가짜 인기 연출 금지)."""
    ok = [c for c in paths if c["mode"] == "agent_first" and c.get("ai_ms")]
    ok.sort(key=lambda c: (c["level"]["no"], c["level"]["seconds"], c.get("origin_kind") != "demo"))
    featured = ok[0] if ok else None
    rest = [c for c in paths if not featured or c["id"] != featured["id"]]
    others = [c for c in rest if not featured or c["site_key"] != featured["site_key"]][:2]
    others += [c for c in rest if c not in others][:2 - len(others)]
    return featured, others


def _home_my_record(ch: dict | None) -> dict | None:
    """대표 과제에서 이 방문자 자신의 가장 최근 끝난 기록(D-085). 다른 사람 기록은 보지 않는다.
    시간은 서버가 검증한 값(human_interaction_time)만 쓰고, 검증에 실패했으면 시간 없이 결과만 보인다."""
    if not ch:
        return None
    who = _participant()
    if not who or (who != "local" and not g.get("user") and not request.cookies):
        return None
    done = [a for a in challenge.my_attempts(PROJECT_ROOT, who) if a["challenge_id"] == ch["id"] and a.get("result")]
    if not done:
        return {"played": False}
    a = challenge.get_attempt(PROJECT_ROOT, done[0]["id"]) or {}
    m = a.get("metrics") or {}
    return {"played": True, "result": done[0]["result"], "result_text": challenge.RESULT_TEXT.get(done[0]["result"], done[0]["result"]),
            "time_ms": m.get("human_interaction_time"), "clicks": m.get("human_click_count"), "url": url_for("challenge_result", cid=ch["id"], aid=a["id"]) if a.get("id") else None}


@app.route("/")
def index():
    prefill = (request.args.get("url") or "")[:500].strip() or None  # 로그인 뒤 돌아왔을 때 넣었던 주소(D-041)
    if access.enabled() and g.get("user"):
        # 로그인한 사람의 처음 화면은 작업 공간 안의 '진단'(D-042): 바깥 소개 화면으로 나가지 않는다
        return redirect(url_for("diagnosis_new", url=prefill))
    return _home(prefill_url=prefill)


def _diagnoses_page(form_error=None, prefill_url=None, status=200, new_only=False):
    """작업 공간 안의 '진단'(D-042): 사이드바를 유지한 채 새 진단과 내 진단 목록."""
    store, _ = _diag_runtime()
    q = (request.args.get("q") or "").strip()[:100].lower()
    page = max(1, min(request.args.get("page", 1, type=int) or 1, 200))
    # 내 진단만, 주소·사이트 이름 검색, 한 쪽에 DIAG_PAGE개(D-075). 하나 더 읽어 다음 쪽이 있는지 안다
    mine = store.list(limit=page * DIAG_PAGE + 1, where=lambda d: access.owns_diag(d) and (
        not q or q in (d.get("url") or "").lower() or q in (d.get("site") or "").lower()))
    has_next = len(mine) > page * DIAG_PAGE
    diags = mine[(page - 1) * DIAG_PAGE: page * DIAG_PAGE]
    cards = diagnosis_view.home_cards(PROJECT_ROOT, diags, DIAG_URLS)
    quality = diagnosis.review_agreement(PROJECT_ROOT) if not access.scoped() else {"agree": 0, "disagree": 0, "unsure": 0, "split": 0, "rate": None}
    prefill = prefill_url or (request.args.get("url") or "")[:500].strip() or None
    return render_template("diagnoses.html", cards=cards, quality=quality, form_error=form_error, prefill_url=prefill,
                           q=q, page=page, has_next=has_next, new_only=new_only), status


DIAG_PAGE = 30


@app.route("/diagnoses", methods=["GET"])
def diagnoses_page():
    """내 진단 목록. 새 진단은 따로(/diagnoses/new, D-095): 사이드바 '새 진단'과 '진단'이 같은 화면을 가리키지 않게."""
    if request.args.get("url"):  # 예전 링크(주소 채운 새 진단)
        return redirect(url_for("diagnosis_new", url=request.args.get("url")[:500]))
    return _diagnoses_page()


@app.route("/diagnoses/new", methods=["GET"])
def diagnosis_new():
    return _diagnoses_page(new_only=True)


# ── 과제 세트(F3)와 개선 전후 비교(D-031) ──
def _task_set_or_404(set_id):
    ts = task_sets.load(PROJECT_ROOT, set_id)
    if not ts or not access.owns_task_set(PROJECT_ROOT, ts):
        abort(404)
    return ts


def _set_diagnoses(set_id: str) -> list:
    """이 세트로 돈 진단(오래된 순)과 진단별 판정·도달 수(리포트와 같은 계산)."""
    store, _ = _diag_runtime()
    out = []
    for d in store.list(limit=100000):
        if (d.get("task_set") or {}).get("set_id") == set_id:
            rep = diagnosis.build_report(PROJECT_ROOT, d) if d["status"] in ("completed", "interrupted") else None
            c = rep["counts"] if rep else None
            out.append({"d": d, "judged": sum(c[k] for k in ("reached", "not_reached", "blocked", "no_navigation")) if c else None,
                        "reached": rep["summary"]["met"] if rep else None})
    return sorted(out, key=lambda x: x["d"]["created_at"])


def _spec_for(worker, diag: dict, task_id: str) -> dict | None:
    store = worker.store
    spec = store.load_spec(diag["diagnosis_id"], task_id)
    if spec:
        return spec
    try:
        return worker.engine.load_original_spec(diag, task_id) if diag.get("observation_run_id") else None
    except Exception:  # noqa: BLE001 — 기준 파일이 없으면 기준 없는 과제로 저장한다
        return None


@app.route("/d/<diagnosis_id>/task-set", methods=["POST"])
def create_task_set(diagnosis_id):
    store, worker, diag = _load_diag_or_404(diagnosis_id)
    specs = [s for s in (_spec_for(worker, diag, t["task_id"]) for t in diag["tasks"]) if s]
    try:
        ts = task_sets.create_from_diagnosis(PROJECT_ROOT, diag, specs, name=request.form.get("name") or "")
    except task_sets.TaskSetError:
        abort(400)
    return redirect(url_for("task_set_page", set_id=ts["set_id"], saved="created"), code=303)


@app.route("/task-sets/<set_id>")
def task_set_page(set_id):
    ts = _task_set_or_404(set_id)
    runs = _set_diagnoses(set_id)
    same_version_pairs = []
    for v in ts["versions"]:
        done = [r for r in runs if r["d"]["task_set"]["version"] == v["version"] and r["d"]["status"] == "completed"]
        same_version_pairs += [(done[i]["d"], done[i + 1]["d"]) for i in range(len(done) - 1)]
    return render_template("task_set.html", ts=ts, latest=task_sets.latest(ts), runs=runs, pairs=same_version_pairs,
                           viewports=task_sets.VIEWPORTS, steps_range=range(task_sets.MAX_STEPS_RANGE[0], task_sets.MAX_STEPS_RANGE[1] + 1),
                           conditions_text=task_sets.conditions_text, max_items=task_sets.MAX_ITEMS,
                           saved=request.args.get("saved"), error=request.args.get("error"))


@app.route("/task-sets")
def task_sets_page():
    """내 공간의 과제 세트 전체(D-075). 지운 세트는 빠진다."""
    sets = [ts for ts in task_sets.list_sets(PROJECT_ROOT) if access.owns_task_set(PROJECT_ROOT, ts)]
    return render_template("task_sets.html", sets=sets, conditions_text=task_sets.conditions_text, latest=task_sets.latest)


@app.route("/task-sets/<set_id>/delete", methods=["POST"])
def task_set_delete(set_id):
    _task_set_or_404(set_id)
    task_sets.delete(PROJECT_ROOT, set_id, (g.get("user") or {}).get("id"))
    flash("과제 세트를 지웠습니다. 이 세트로 한 진단 기록은 그대로 남습니다.")
    return redirect(url_for("task_sets_page"), code=303)


@app.route("/task-sets/<set_id>/versions", methods=["POST"])
def task_set_new_version(set_id):
    _task_set_or_404(set_id)
    try:
        task_sets.add_version(PROJECT_ROOT, set_id, request.form.getlist("goal"),
                              {"viewport": request.form.get("viewport"), "max_steps": request.form.get("max_steps")},
                              note=request.form.get("note") or "", name=request.form.get("name"))
    except task_sets.TaskSetError as e:
        return redirect(url_for("task_set_page", set_id=set_id, error=str(e)) + "#edit", code=303)
    return redirect(url_for("task_set_page", set_id=set_id, saved="version"), code=303)


@app.route("/task-sets/<set_id>/duplicate", methods=["POST"])
def task_set_duplicate(set_id):
    _task_set_or_404(set_id)
    ts = task_sets.duplicate(PROJECT_ROOT, set_id)
    return redirect(url_for("task_set_page", set_id=ts["set_id"], saved="copied"), code=303)


@app.route("/task-sets/<set_id>/run", methods=["POST"])
def task_set_run(set_id):
    """같은 과제·성공 기준·조건으로 다시 진단한다. 준비는 관찰만 하고, 수행은 사용자가 과제 검토 화면에서 시작한다."""
    ts = _task_set_or_404(set_id)
    try:
        number = int(request.form.get("version") or task_sets.latest(ts)["version"])
    except ValueError:
        abort(400)
    if not task_sets.version(ts, number):
        abort(400)
    try:
        url = observer.validate_url(ts["start_url"])
    except observer.ObserverError:
        abort(400)
    if _unsafe_url_reason(url):
        abort(400)
    diag, error, _status = _admit_diagnosis(lambda store: diagnosis.create_for_task_set(
        store, ts, number, request.form.get("change_note") or "", access.workspace_for_new()))
    if error:  # 하루 한도·진행 중 진단·저장소 상태(새 진단과 같은 관문, D-073)
        flash(error)
        return redirect(url_for("task_set_page", set_id=set_id), code=303)
    return redirect(url_for("diagnosis_page", diagnosis_id=diag["diagnosis_id"]), code=303)


@app.route("/task-sets/<set_id>/compare")
def task_set_compare(set_id):
    ts = _task_set_or_404(set_id)
    store, _ = _diag_runtime()
    a, b = store.load(request.args.get("a") or ""), store.load(request.args.get("b") or "")
    if not a or not b or not access.owns_diag(a) or not access.owns_diag(b):
        abort(404)
    a, b = sorted((a, b), key=lambda d: d["created_at"])  # 이전 → 이후
    try:
        if (a.get("task_set") or {}).get("set_id") != set_id or (b.get("task_set") or {}).get("set_id") != set_id:
            raise comparison.CompareError("이 과제 세트로 돈 진단이 아닙니다.")
        result = comparison.compare(PROJECT_ROOT, ts, a, b)
        error = None
    except comparison.CompareError as e:
        result, error = None, str(e)
    return render_template("compare.html", ts=ts, a=a, b=b, c=result, error=error, kind_text=diagnosis.KIND_TEXT)


@app.route("/projects")
def projects():
    """사이트별 프로젝트(F1). 기존 진단·실행 기록을 origin으로 묶은 색인을 보여 준다. 원본 JSON은 읽기만 한다."""
    items = platform_db.list_projects(PROJECT_ROOT, g.workspace_id)
    cat = request.args.get("category") or ""
    counts = {k: sum(1 for p in items if p["category"] == k) for k in catalog.CATEGORIES}
    if cat in catalog.CATEGORIES:
        items = [p for p in items if p["category"] == cat]
    else:
        cat = ""
    # 전체 보기는 분류별 묶음, 분류 안 한 것은 맨 아래에서 바로 분류(D-043)
    order = [k for k in catalog.CATEGORIES if k != "uncategorized"] + ["uncategorized"]
    groups = [] if cat else [{"key": k, "items": [p for p in items if p["category"] == k]} for k in order if counts[k]]
    suggest = {p["id"]: catalog.suggest_category(urlparse(p["origin"]).netloc) for p in items if p["category"] == "uncategorized"}
    return render_template("projects.html", projects=items, categories=catalog.CATEGORIES, category=cat, category_counts=counts,
                           groups=groups, suggest=suggest)


@app.route("/projects/<project_id>")
def project_detail(project_id):
    project = platform_db.get_project(PROJECT_ROOT, project_id, workspace_id=g.workspace_id)
    if not project:
        abort(404)
    # 과제 기록 필터(Phase 1)의 사이트 값은 실행 주소의 netloc 그대로다 — 같은 표기로 넘긴다
    runs = project["recent_runs"]
    site = result_view.site_label(runs[0]["start_url"]) if runs else project["host"]
    site_ctx = {"categories": catalog.CATEGORIES, "site_link": None, "site_candidates": [], "link_history": []}
    if access.enabled():
        site_ctx.update(site_link=catalog.project_link(PROJECT_ROOT, project_id),
                        site_candidates=catalog.candidates_for(PROJECT_ROOT, project["origin"]),
                        link_history=catalog.link_history(PROJECT_ROOT, project_id))
    return render_template("project.html", p=project, runs_site=site, status_text=diagnosis_view.STATUS_TEXT, **site_ctx,
                           kind_text=diagnosis.KIND_TEXT, task_sets=task_sets.list_sets(PROJECT_ROOT, project_id),
                           conditions_text=task_sets.conditions_text)


# 같은 인스턴스에서 동시에 들어온 새 진단 요청(두 번 클릭 등)을 한 줄로 세운다: 한도 검사와 생성 사이에 끼어들어
# 같은 사람이 두 건을 만들거나 횟수가 어긋나지 않게(D-058). 짧은 구간(기록 읽기·쓰기)만 잠근다.
_CREATE_LOCK = threading.Lock()


@app.route("/diagnoses", methods=["POST"])
def create_diagnosis():
    """새 진단: 주소 확인 후 즉시 진단 화면으로 보낸다. 관찰·과제 찾기는 작업 스레드가 한다(AC-1)."""
    url = (request.form.get("url") or "").strip()
    page = functools.partial(_diagnoses_page, new_only=True) if request.form.get("src") == "app" else _home  # 작업 공간에서 보냈으면 오류도 그 화면에(D-042)
    try:
        url = observer.validate_url(url)
    except observer.ObserverError:
        return page("올바른 주소가 아닙니다. http:// 또는 https://로 시작하는 주소를 입력하세요.", url, 400)
    if _unsafe_url_reason(url):
        return page(UNSAFE_URL_MESSAGE, url, 400)

    # 상세 진단(D-100): 상세 진단을 켠 환경에서 사용자가 골랐을 때만. 이용 횟수는 기본 진단과 똑같이 1회
    mode = "detailed" if request.form.get("mode") == "detailed" and ui_audit.detailed_available() else None

    def make(store):
        diag = store.create(url, access.workspace_for_new(), mode=mode)
        if request.form.get("lab") == "1" and feature_on("lab"):  # 기능 하나 더하기(D-063): 대표 과제 1개 자동 수행·가져온 아이디어
            seed = _lab_seed(request.form.get("seed_token"), request.form.get("seed_slot"))
            diag = store.update(diag["diagnosis_id"], lambda d: d.update(lab={"seed": seed})) or diag
        return diag

    diag, error, status = _admit_diagnosis(make)
    if error:
        return page(error, url, status)
    return redirect(url_for("diagnosis_page", diagnosis_id=diag["diagnosis_id"]), code=303)


def _admit_diagnosis(make):
    """새 진단 접수의 공통 관문: 새 주소 진단과 과제 세트 다시 진단(task_set_run)이 같은 한도·저장소 점검을 거친다(D-073).
    make(store) → 만든 진단. 돌려주는 값: (진단, None, None) 또는 (None, 사용자 문구, HTTP 상태)."""
    store, worker = _diag_runtime()
    # Vercel: 하루 한도·대기열 길이·방문자별 한도(cloud_runner). 다른 진단이 돌고 있으면 막지 않고 대기열에 넣는다(D-044)
    with _CREATE_LOCK:
        busy = getattr(worker, "start_blocked_reason", lambda **_: None)(
            workspace=access.workspace_for_new(), owner=_quota_owner(), member=bool(g.get("user")))
        if busy:
            return None, busy, 429
        if not cloud_store.healthy(PROJECT_ROOT):  # 저장소 장애·명시적 중단 중에는 만들지 않는다(D-060: 만들기 직전 작은 읽기로 확인)
            return None, STORAGE_DOWN_MESSAGE, 503
        if cloud_store.neon_mode():  # 저장 공간이 거의 찼으면 받지 않는다(INFRA-01 §7, 전송량만으로는 막지 않는다)
            from . import storage_guard

            full = storage_guard.blocked_reason(PROJECT_ROOT)
            if full:
                return None, full, 503
        diag = make(store)
        if _quota_owner():  # 계정별로 센다(공간이 여러 개여도 한 사람은 한 한도, D-058)
            diag = store.update(diag["diagnosis_id"], lambda d: d.update(quota_owner=_quota_owner())) or diag
    try:
        worker.submit("prepare", diag["diagnosis_id"])
    except Exception as e:  # noqa: BLE001 — 저장소 장애만 처리하고 나머지는 그대로 올린다
        if not cloud_store.note_error(e):
            raise
        app.logger.exception("저장소 장애로 새 진단을 접수하지 못함: %s", diag["diagnosis_id"])
        store.update(diag["diagnosis_id"], lambda d: d.update(status="failed", error=STORAGE_DOWN_MESSAGE,
                                                              error_kind="service", error_label="DETOUR AI 오류"))
        return None, STORAGE_DOWN_MESSAGE, 503
    return diag, None, None


_ID_TIME_RE = re.compile(r"^D?(\d{8})T(\d{6})")


def _legacy_pending(record_id: str | None = None) -> bool:
    """예전 저장소(Vercel Blob)의 기록을 아직 옮기지 못했는가(INFRA-01 §6). record_id가 있으면 그 ID가 전환 전에 만들어졌는지도 본다.
    DETOUR_LEGACY_UNTIL(전환 시각, ISO)이 있고 DETOUR_LEGACY_MIGRATED가 1이 아닐 때만."""
    until = os.environ.get("DETOUR_LEGACY_UNTIL", "").strip()
    if not until or os.environ.get("DETOUR_LEGACY_MIGRATED", "").strip() == "1":
        return False
    if record_id is None:
        return True
    m = _ID_TIME_RE.match(record_id)
    if not m:
        return False
    try:
        made = datetime.strptime(m.group(1) + m.group(2), "%Y%m%d%H%M%S").replace(tzinfo=timezone.utc)
        return made < datetime.fromisoformat(until.replace("Z", "+00:00"))
    except ValueError:
        return False


LEGACY_MESSAGE = ("이 기록은 이전 저장소에 보관돼 있어 지금은 볼 수 없습니다. 기록은 지워지지 않았고, 이전 저장소의 접근 제한이 풀리면 "
                  "새 저장소로 옮겨 다시 볼 수 있게 됩니다(예상: 2026년 12월 중순). 새 진단은 지금 바로 할 수 있습니다.")


def _abort_legacy():
    """'없음(404)'과 구분: 예전 저장소에 있어 일시적으로 볼 수 없는 기록(503)."""
    from flask import make_response

    abort(make_response(render_template("error.html", stage="이전 기록 복구 대기", message=LEGACY_MESSAGE), 503))


def _load_diag_or_404(diagnosis_id, write=True):
    """write=False(보기)면 공유 링크로 연 진단도 연다. 바꾸는 요청은 소유자만."""
    store, worker = _diag_runtime()
    diag = store.load(diagnosis_id)
    if diag is None and cloud_store.neon_mode() and diagnosis.valid_id(diagnosis_id):
        cloud_store.pull_missing(PROJECT_ROOT)  # 이 인스턴스가 아직 받지 못한 새 진단일 수 있다(30초에 한 번까지)
        diag = store.load(diagnosis_id)
        if diag is None and _legacy_pending(diagnosis_id):
            _abort_legacy()
    allowed = access.owns_diag(diag) if write else access.can_view_diag(diag)
    if diag is None or not allowed:  # 다른 공간의 진단은 없는 것처럼(AC-4)
        abort(404)
    return store, worker, diag


def _share_ctx(diag) -> dict:
    """리포트의 공유 상자(소유자에게만, 끝난 진단만)."""
    if not access.scoped() or not access.owns_diag(diag) or diag["status"] not in ("completed", "interrupted"):
        return {"share": {"enabled": False}}
    tok = access.share_token(diag)
    return {"share": {"enabled": True, "url": url_for("shared_link", token=tok, _external=True) if tok else None}}


def _diagnosis_view(diag, worker):
    v = diagnosis_view.build(PROJECT_ROOT, diag, DIAG_URLS, worker.position(diag["diagnosis_id"]))
    v["cancel_requested"] = worker.cancel_requested(diag["diagnosis_id"])
    return v


@app.route("/d/<diagnosis_id>")
def diagnosis_page(diagnosis_id):
    store, worker, diag = _load_diag_or_404(diagnosis_id, write=False)
    v = _diagnosis_view(diag, worker)
    origin = platform_db.origin_of(diag.get("url"))
    can_edit = access.owns_diag(diag)
    ctx = {"v": v, "kind_text": diagnosis.KIND_TEXT,
           "project_id": platform_db.project_id_for(origin, diag.get("workspace_id")) if origin else None,
           "prev_same": None, "can_edit": can_edit, **_share_ctx(diag), **_hub_ctx(diag, can_edit)}
    ts_info = diag.get("task_set")
    if can_edit and ts_info and diag["status"] == "completed":  # 같은 세트·같은 버전의 바로 이전 진단(비교 바로가기)
        earlier = [r["d"] for r in _set_diagnoses(ts_info["set_id"]) if r["d"]["task_set"]["version"] == ts_info["version"]
                   and r["d"]["status"] == "completed" and r["d"]["created_at"] < diag["created_at"]]
        ctx["prev_same"] = earlier[-1] if earlier else None
    if request.headers.get("X-Partial") == "body":
        return render_template("_diagnosis_body.html", **ctx)
    return render_template("diagnosis.html", **ctx)


@app.route("/api/diagnoses/<diagnosis_id>")
def diagnosis_api(diagnosis_id):
    if cloud_store.enabled() and diagnosis.valid_id(diagnosis_id) and \
            diagnosis.DiagnosisStore(PROJECT_ROOT).load(diagnosis_id) is None:
        cloud_store.pull(PROJECT_ROOT, force=True)  # 이 인스턴스가 처음 보는 진단일 때만(새로 뜬 인스턴스)
    store, worker, diag = _load_diag_or_404(diagnosis_id, write=False)
    if diag["status"] in diagnosis.ACTIVE and hasattr(worker, "tick"):  # 대기 중이면 가끔 할당을 다시 시도(cloud_runner)
        if not diag.get("cloud_job"):  # 차례를 기다리는 중: 다른 인스턴스가 맡았는지 알려면 기록을 받아야 한다(60초에 한 번)
            cloud_store.pull(PROJECT_ROOT)
        worker.tick(diagnosis_id)
        diag = store.load(diagnosis_id) or diag
    return jsonify(diagnosis_id=diagnosis_id, status=diag["status"], revision=diag["revision"],
                   active=diag["status"] in diagnosis.ACTIVE)


@app.route("/d/<diagnosis_id>/start", methods=["POST"])
def start_diagnosis(diagnosis_id):
    store, worker, diag = _load_diag_or_404(diagnosis_id)
    if cloud_store.outage():
        return render_template("error.html", stage="저장소 일시 중단", message=STORAGE_DOWN_MESSAGE), 503
    form = {
        "enabled": request.form.getlist("enabled"),
        "goal": {t["task_id"]: request.form.get(f"goal_{t['task_id']}", t["goal"]) for t in diag["tasks"]},
        "new_goals": request.form.getlist("new_goal"),
    }
    try:
        store.update(diagnosis_id, lambda d: diagnosis.apply_task_review(d, form))
    except diagnosis.ReviewError as e:
        v = _diagnosis_view(store.load(diagnosis_id), worker)
        return render_template("diagnosis.html", v=v, kind_text=diagnosis.KIND_TEXT, form_error=str(e)), 400
    worker.submit("run", diagnosis_id)
    return redirect(url_for("diagnosis_page", diagnosis_id=diagnosis_id), code=303)


@app.route("/d/<diagnosis_id>/cancel", methods=["POST"])
def cancel_diagnosis(diagnosis_id):
    """수행 멈추기(U7, D-040). 수행 중이면 지금 과제를 끝까지 기록한 뒤 과제 사이에서 멈춘다(반쪽 기록을 만들지 않는다).
    아직 차례가 오지 않은 대기 진단은 바로 멈춘 상태로 둔다. 끝난 과제 결과는 그대로 남고, '이어서 수행'으로 계속할 수 있다."""
    store, worker, diag = _load_diag_or_404(diagnosis_id)
    if diag["status"] in ("queued", "running"):
        worker.request_cancel(diagnosis_id)
        if diag["status"] == "queued" and worker.position(diagnosis_id) > 0:
            store.update(diagnosis_id, lambda d: diagnosis._mark_interrupted(d, "user_cancel") if d["status"] == "queued" else None)
    return redirect(url_for("diagnosis_page", diagnosis_id=diagnosis_id), code=303)


@app.route("/d/<diagnosis_id>/resume", methods=["POST"])
def resume_diagnosis(diagnosis_id):
    store, worker, diag = _load_diag_or_404(diagnosis_id)
    if cloud_store.outage():
        return render_template("error.html", stage="저장소 일시 중단", message=STORAGE_DOWN_MESSAGE), 503
    try:
        store.update(diagnosis_id, diagnosis.resume)
    except diagnosis.ReviewError:
        pass
    else:
        worker.submit("run", diagnosis_id)
    return redirect(url_for("diagnosis_page", diagnosis_id=diagnosis_id), code=303)


def _diag_task_or_404(diagnosis_id, task_id, write=True, allow_pending=False):
    store, worker, diag = _load_diag_or_404(diagnosis_id, write=write)
    if not diagnosis.valid_task_id(task_id):
        abort(404)
    task = next((t for t in diag["tasks"] if t["task_id"] == task_id), None)
    if task is None or task["status"] != "done":
        abort(404)
    run = result_view.load_run(PROJECT_ROOT, task.get("path_run_id") or "")
    if run is None:
        # D-111: 클라우드 수행은 과제 결과 파일을 진단이 끝난 뒤 한꺼번에 올린다. 진단이 도는 중이면 '준비 중'으로 안내한다
        if allow_pending and diag["status"] in diagnosis.ACTIVE:
            return diag, task, None
        abort(404)
    return diag, task, run


@app.route("/d/<diagnosis_id>/t/<task_id>")
def diagnosis_task(diagnosis_id, task_id):
    diag, task, run = _diag_task_or_404(diagnosis_id, task_id, write=False, allow_pending=True)
    if run is None:
        return render_template("task_pending.html", diag=diag, task=task)
    path_run_id = run["path_result"]["path_run_id"]
    run = {**run, "click_targets": result_view.load_click_targets(PROJECT_ROOT, run["path_result"])}
    view = result_view.build_result_view(
        run, lambda filename: url_for("screenshot", path_run_id=path_run_id, filename=filename))
    others = [t for t in diag["tasks"] if t["status"] == "done"]
    idx = next(i for i, t in enumerate(others) if t["task_id"] == task_id)
    return render_template(
        "diagnosis_task.html", r=_with_review(diagnosis_view.with_route(view), path_run_id), metric_labels=METRIC_LABELS,
        diag=diag, task=task, can_edit=access.owns_diag(diag), hub_public=access.is_community(diag),
        prev_task=others[idx - 1] if idx > 0 else None, next_task=others[idx + 1] if idx + 1 < len(others) else None,
        **_review_ctx(path_run_id, url_for("diagnosis_task", diagnosis_id=diagnosis_id, task_id=task_id)),
        **(_contrib_ctx(path_run_id) if access.owns_diag(diag) else {"contrib": None}))


# ── UX 커뮤니티(3단계, D-047): 공개·토론·문제 상태·신고·사이트 탐색·내 정보 ──
def _login_required():
    if not g.get("user"):
        return redirect(url_for("auth_login", next=request.referrer or url_for("community_page")))
    return None


def _industry_suggestion(diag: dict) -> dict:
    """산업 분류 후보(AI, 실패하면 주소 규칙). 진단 파일에 한 번만 저장한다(LLM 호출은 한 번)."""
    if diag.get("industry_suggestion"):
        return diag["industry_suggestion"]
    host = community_hub.host_of(diag.get("url"))
    title, headings = "", []
    ev = PROJECT_ROOT / "data" / "runs" / (diag.get("observation_run_id") or "_") / "evidence.json"
    if diag.get("observation_run_id") and ev.exists():
        try:
            data = json.loads(ev.read_text(encoding="utf-8"))
            title = (data.get("page") or {}).get("title") or ""
            headings = [c.get("text") for c in data.get("content_blocks") or [] if str(c.get("tag", "")).startswith("h")][:8]
        except (OSError, ValueError):
            pass
    industry, source = community_hub.suggest_industry(host, title, headings)
    sug = {"industry": industry, "source": source}
    diagnosis.DiagnosisStore(PROJECT_ROOT).update(diag["diagnosis_id"], lambda d: d.update(industry_suggestion=sug))
    return sug


def _hub_ctx(diag: dict, can_edit: bool) -> dict:
    """리포트 아래 커뮤니티 칸. 저장소에 닿지 못해도 리포트는 그대로 보인다."""
    if diag["status"] not in ("completed", "interrupted"):
        return {"hub": None}
    try:
        rep = community_hub.get_report(PROJECT_ROOT, diag["diagnosis_id"]) if (can_edit or access.is_community(diag)) else None
        public = bool(rep and rep["visibility"] == "community" and access.is_community(diag))
        hub = {"public": public, "report": rep, "can_edit": can_edit, "industries": community_hub.INDUSTRIES,
               "issue_status": community_hub.ISSUE_STATUS, "flag_reasons": community_hub.FLAG_REASONS,
               "about": request.args.get("about", ""), "logged_in": bool(g.get("user")), "accounts": access.enabled()}
        if public:
            hub["threads"] = community_hub.threads(PROJECT_ROOT, diag["diagnosis_id"], (g.get("user") or {}).get("id"))
            hub["statuses"] = community_hub.issue_statuses(PROJECT_ROOT, diag["diagnosis_id"])
        elif can_edit and g.get("user"):
            hub["suggest"] = _industry_suggestion(diag)
        return {"hub": hub}
    except Exception:  # noqa: BLE001
        app.logger.exception("커뮤니티 정보를 읽지 못함")
        return {"hub": None}


@app.route("/d/<diagnosis_id>/publish", methods=["POST"])
def publish_diagnosis(diagnosis_id):
    """커뮤니티 공개(소유자·로그인, 끝난 진단). 개인정보·민감 화면 확인을 받아야만 공개한다."""
    if (r := _login_required()):
        return r
    store, worker, diag = _load_diag_or_404(diagnosis_id)
    sug = diag.get("industry_suggestion") or {}
    industry = request.form.get("industry") or sug.get("industry") or "other"
    source = "ai" if sug.get("source") == "ai" and industry == sug.get("industry") else "user"
    try:
        community_hub.publish(PROJECT_ROOT, diag, diagnosis.build_report(PROJECT_ROOT, diag), g.user, access.diag_workspace(diag),
                              industry, source, request.form.get("pii_confirmed") == "yes")
    except community_hub.HubError as e:
        flash(str(e))
        return redirect(url_for("diagnosis_page", diagnosis_id=diagnosis_id) + "#community", code=303)
    store.update(diagnosis_id, lambda d: d.update(visibility="community", published_at=platform_db._now()))
    platform_db.record_event(PROJECT_ROOT, "publish", "ok", g.user["id"], diagnosis_id)
    flash("커뮤니티에 공개했습니다. 누구나 이 리포트와 과제 결과·화면을 볼 수 있습니다. 언제든 공개를 취소할 수 있습니다.")
    return redirect(url_for("diagnosis_page", diagnosis_id=diagnosis_id) + "#community", code=303)


@app.route("/d/<diagnosis_id>/withdraw", methods=["POST"])
def withdraw_diagnosis(diagnosis_id):
    if (r := _login_required()):
        return r
    store, worker, diag = _load_diag_or_404(diagnosis_id)
    community_hub.withdraw(PROJECT_ROOT, diagnosis_id)
    store.update(diagnosis_id, lambda d: (d.pop("visibility", None), d.pop("published_at", None)))
    platform_db.record_event(PROJECT_ROOT, "withdraw", "ok", g.user["id"], diagnosis_id)
    flash("공개를 취소했습니다. 이제 나만 볼 수 있습니다(남긴 의견은 보관되며 다시 공개하면 보입니다).")
    return redirect(url_for("diagnosis_page", diagnosis_id=diagnosis_id), code=303)


@app.route("/d/<diagnosis_id>/delete", methods=["POST"])
def delete_diagnosis(diagnosis_id):
    """진단 지우기(D-075). 진행 중이면 먼저 멈춰야 한다. 커뮤니티 공개·공유 링크·챌린지를 함께 닫고, 어디에서도 열리지 않게 한다.
    기록 파일은 하루 사용 한도 계산과 저장소 구조(덧붙이기 동기화) 때문에 남긴다 — 화면 문구에 그대로 밝힌다."""
    store, worker, diag = _load_diag_or_404(diagnosis_id)
    if diag["status"] in diagnosis.ACTIVE:
        flash("진행 중인 진단은 지울 수 없습니다. 먼저 멈춘 뒤 지워 주세요.")
        return redirect(url_for("diagnosis_page", diagnosis_id=diagnosis_id), code=303)
    if access.is_community(diag):
        community_hub.withdraw(PROJECT_ROOT, diagnosis_id)
    challenge.close_for_diagnosis(PROJECT_ROOT, diagnosis_id, "source_deleted")
    try:  # 기능 실험실 공유 링크(실험실이 꺼져 있어도 이전 기록의 링크를 끊는다)
        feature_lab.unshare_diagnosis(PROJECT_ROOT, diagnosis_id)
    except Exception:  # noqa: BLE001
        app.logger.exception("실험실 공유 링크를 끊지 못함: %s", diagnosis_id)
    who = (g.get("user") or {}).get("id")

    def mark(d):
        d.pop("visibility", None)
        d.pop("published_at", None)
        d.pop("share", None)
        d.update(deleted_at=datetime.now(timezone.utc).isoformat(timespec="seconds"), deleted_by=who)

    store.update(diagnosis_id, mark)
    platform_db.record_event(PROJECT_ROOT, "delete_diagnosis", "ok", who, diagnosis_id)
    flash("진단을 지웠습니다. 목록·공유 링크·커뮤니티·챌린지에서 바로 사라집니다.")
    return redirect(url_for("diagnoses_page" if access.enabled() and g.get("user") else "index"), code=303)


def _public_diag_or_404(diagnosis_id):
    store, worker, diag = _load_diag_or_404(diagnosis_id, write=False)
    if not access.is_community(diag):
        abort(404)
    return diag


@app.route("/d/<diagnosis_id>/comments", methods=["POST"])
def comment_new(diagnosis_id):
    if (r := _login_required()):
        return r
    _public_diag_or_404(diagnosis_id)
    try:
        community_hub.add_comment(PROJECT_ROOT, diagnosis_id, g.user, request.form.get("body", ""), request.form.get("anchor", ""),
                                  request.form.get("parent_id", ""), request.form.get("as_operator") == "yes")
    except community_hub.HubError as e:
        flash(str(e))
    return redirect(url_for("diagnosis_page", diagnosis_id=diagnosis_id) + "#discussion", code=303)


def _comment_or_404(comment_id):
    c = community_hub.comment(PROJECT_ROOT, comment_id)
    if not c:
        abort(404)
    if c["diagnosis_id"].startswith(community_hub.POST_TARGET):
        post = community_hub.get_post_by_id(PROJECT_ROOT, c["diagnosis_id"][len(community_hub.POST_TARGET):])
        if not post or not post["is_public"]:
            abort(404)
        c["back"] = url_for("community_post", slug=post["slug"])
    elif not community_hub.is_public(PROJECT_ROOT, c["diagnosis_id"]):
        abort(404)
    else:
        c["back"] = url_for("diagnosis_page", diagnosis_id=c["diagnosis_id"])
    return c


def _local_path(url: str | None) -> str | None:
    """같은 사이트 안 경로만(열린 리디렉트 방지)."""
    return url if url and url.startswith("/") and not url.startswith("//") and "\\" not in url else None


@app.route("/comments/<comment_id>/agree", methods=["POST"])
def comment_agree(comment_id):
    if (r := _login_required()):
        return r
    c = _comment_or_404(comment_id)
    community_hub.toggle_agree(PROJECT_ROOT, comment_id, g.user["id"])
    return redirect(c["back"] + f"#{comment_id}", code=303)


@app.route("/comments/<comment_id>/flag", methods=["POST"])
def comment_flag(comment_id):
    if (r := _login_required()):
        return r
    c = _comment_or_404(comment_id)
    try:
        community_hub.flag(PROJECT_ROOT, comment_id, g.user["id"], request.form.get("reason", ""))
        flash("신고를 받았습니다. 관리자가 확인합니다.")
    except community_hub.HubError as e:
        flash(str(e))
    return redirect(c["back"] + f"#{comment_id}", code=303)


@app.route("/comments/<comment_id>/delete", methods=["POST"])
def comment_delete(comment_id):
    if (r := _login_required()):
        return r
    c = community_hub.comment(PROJECT_ROOT, comment_id) or abort(404)
    try:
        community_hub.delete_comment(PROJECT_ROOT, comment_id, g.user["id"])
    except PermissionError:
        abort(403)
    if c["diagnosis_id"].startswith(community_hub.POST_TARGET):
        post = community_hub.get_post_by_id(PROJECT_ROOT, c["diagnosis_id"][len(community_hub.POST_TARGET):])
        fallback = url_for("community_post", slug=post["slug"]) + "#comments" if post else url_for("community_page")
    else:
        fallback = url_for("diagnosis_page", diagnosis_id=c["diagnosis_id"]) + "#discussion"
    return redirect(_local_path(request.form.get("back")) or fallback, code=303)


@app.route("/comments/<comment_id>/edit", methods=["POST"])
def comment_edit(comment_id):
    """내 의견 고치기(D-075)."""
    if (r := _login_required()):
        return r
    c = community_hub.comment(PROJECT_ROOT, comment_id) or abort(404)
    try:
        community_hub.edit_comment(PROJECT_ROOT, comment_id, g.user["id"], request.form.get("body", ""))
    except PermissionError:
        abort(403)
    except community_hub.HubError as e:
        flash(str(e))
    if c["diagnosis_id"].startswith(community_hub.POST_TARGET):
        post = community_hub.get_post_by_id(PROJECT_ROOT, c["diagnosis_id"][len(community_hub.POST_TARGET):])
        fallback = url_for("community_post", slug=post["slug"]) + "#comments" if post else url_for("community_page")
    else:
        fallback = url_for("diagnosis_page", diagnosis_id=c["diagnosis_id"]) + "#discussion"
    return redirect(_local_path(request.form.get("back")) or fallback, code=303)


@app.route("/community/p/<slug>/delete", methods=["POST"])
def community_delete(slug):
    """글 지우기(D-075): 글쓴이 본인, 또는 운영팀(사용자 글 관리)."""
    if (r := _login_required()):
        return r
    try:
        community_hub.delete_post(PROJECT_ROOT, slug, g.user, catalog.is_admin(g.user))
    except PermissionError:
        abort(403)
    flash("글을 지웠습니다.")
    return redirect(url_for("community_page"), code=303)


@app.route("/d/<diagnosis_id>/issues", methods=["POST"])
def issue_status_new(diagnosis_id):
    """문제 상태 기록(검토·수정·재진단). 진단 소유자, 또는 그 사이트 운영자라고 밝힌 사용자(확인 안 됨 표시)."""
    if (r := _login_required()):
        return r
    diag = _public_diag_or_404(diagnosis_id)
    as_operator = request.form.get("as_operator") == "yes"
    if not access.owns_diag(diag) and not as_operator:
        abort(403)
    try:
        community_hub.set_issue_status(PROJECT_ROOT, diagnosis_id, request.form.get("anchor", ""), request.form.get("status", ""),
                                       g.user, request.form.get("note", ""), as_operator and not access.owns_diag(diag))
    except community_hub.HubError as e:
        flash(str(e))
    return redirect(url_for("diagnosis_page", diagnosis_id=diagnosis_id) + "#issues", code=303)


def _my_site_records(task_limit: int = 3) -> dict:
    """사이트 탐색의 '내 진단'(D-070): 이 방문자(계정 공간 또는 이 브라우저)가 소유한 진단을 사이트별로 모은다.
    본인 화면에만 그린다. 탐색 응답은 private, no-store라 CDN에 남지 않는다. 공개 여부와 상관없이 본인 기록을 보인다."""
    store, _ = _diag_runtime()
    by_site: dict = {}
    for d in store.list(limit=300):
        if not access.owns_diag(d):
            continue
        key = community_hub.site_key(urlparse(d.get("url") or "").netloc)
        if key:
            by_site.setdefault(key, []).append(d)
    out = {}
    for key, diags in by_site.items():
        diags.sort(key=lambda x: x.get("created_at") or "", reverse=True)
        rows = []
        for d in diags[:10]:
            tasks = []
            for t in d.get("tasks") or []:
                if t.get("status") != "done" or not t.get("path_run_id"):
                    continue
                out_t = diagnosis.task_outcome(PROJECT_ROOT, t)
                kind = out_t["kind"]
                bucket = diagnosis.outcome_bucket(kind, (out_t.get("verdict") or {}).get("code"), (out_t.get("verdict") or {}).get("moved", True))
                tasks.append({"goal": t.get("goal"), "kind": kind, "bucket": bucket,
                              "kind_text": diagnosis.SUMMARY_TEXT.get(bucket, diagnosis.KIND_TEXT.get(kind, kind)),
                              "url": url_for("diagnosis_task", diagnosis_id=d["diagnosis_id"], task_id=t["task_id"])})
            rows.append({"diagnosis_id": d["diagnosis_id"], "date": (d.get("created_at") or "")[:10], "status": d.get("status"),
                         "status_text": diagnosis_view.STATUS_TEXT.get(d.get("status"), d.get("status")),
                         "public": access.is_community(d), "tasks": tasks, "done": len(tasks),
                         "reached": sum(1 for x in tasks if x["bucket"] in diagnosis.MET_BUCKETS),
                         "url": url_for("diagnosis_page", diagnosis_id=d["diagnosis_id"])})
        latest = next((r for r in rows if r["done"]), rows[0])
        out[key] = {"count": len(diags), "latest": latest, "rows": rows, "card_tasks": latest["tasks"][:task_limit],
                    "host": urlparse(diags[0].get("url") or "").netloc}
    return out


def _public_tasks(report: dict) -> dict | None:
    """공개 진단 하나의 실제 수행 과제(판정·증거). 진단 파일도 공개 상태여야 한다 — 색인과 파일이 어긋나면 보이지 않는다."""
    store, _ = _diag_runtime()
    diag = store.load(report["diagnosis_id"])
    if not diag or not access.is_community(diag):
        return None
    first_finding = {}
    for f in report.get("findings") or []:
        first_finding.setdefault(f["task_id"], f["title"])
    tasks, models = [], set()
    for t in diag["tasks"]:
        if t["status"] != "done" or not t.get("path_run_id"):
            continue
        out = diagnosis.task_outcome(PROJECT_ROOT, t)
        run_dir = PROJECT_ROOT / "data" / "path_runs" / t["path_run_id"]
        if out["kind"] == "missing" or not any(run_dir.glob("step_*.png")):
            continue  # 실행 기록과 화면 증거가 있는 과제만
        try:
            models.add(json.loads((run_dir / "path_result.json").read_text(encoding="utf-8")).get("model") or "")
        except (OSError, ValueError):
            pass
        tasks.append({"task_id": t["task_id"], "goal": t["goal"], "kind": out["kind"], "kind_text": diagnosis.KIND_TEXT[out["kind"]],
                      "observation": first_finding.get(t["task_id"]),
                      "url": url_for("diagnosis_task", diagnosis_id=diag["diagnosis_id"], task_id=t["task_id"])})
    return {"diag": diag, "tasks": tasks, "mock": bool(models) and all(m in result_view.FAKE_MODELS for m in models),
            "models": sorted(m for m in models if m)}


def _featured_cases(limit: int = 3) -> list:
    """공개 진단 사례(사이트 탐색·첫 화면): 실행 기록과 화면 증거가 있는 과제, 판정이 분명한 과제 먼저. 없으면 빈 목록."""
    out = []
    sites = community_hub._site_entries(PROJECT_ROOT)
    for x in sorted(sites.values(), key=lambda x: x["latest_published"], reverse=True):
        for rep in x["reports"]:
            got = _public_tasks(rep)
            judged = sorted((t for t in (got or {}).get("tasks", []) if t["kind"] in diagnosis.JUDGED_KINDS),
                            key=lambda t: t["kind"] not in ("reached", "not_reached", "blocked"))
            if judged and len(out) < limit:
                t = judged[0]
                out.append({"site": x, "report": rep, "task": t, "mock": got["mock"], "observation": t["observation"] or rep.get("headline"),
                            "run_date": (rep.get("diagnosed_at") or "")[:10]})
        if len(out) >= limit:
            break
    return out


def _explore_args() -> dict:
    a = request.args
    category = a.get("category") or a.get("industry") or ""  # industry: D-047 주소 호환
    page = a.get("page", "1")
    return {"q": (a.get("q") or "").strip()[:100], "category": category if category in community_hub.CATEGORIES else "",
            "state": a.get("state") if a.get("state") in ("public", "none") else "",
            "sort": "name" if a.get("sort") == "name" else "recent",
            "type": a.get("type") if a.get("type") in community_hub.PROBLEM_TYPES else "",
            "page": int(page) if page.isdigit() else 1}


def _explore_url(args: dict, purpose: str = ""):
    """지금 검색·필터를 유지한 주소(바꿀 값만 넘긴다). 빈 값과 기본 정렬은 주소에서 뺀다."""
    def build(**over):
        p = {"q": args["q"], "category": args["category"], "purpose": purpose, "state": args["state"],
             "sort": "" if args["sort"] == "recent" else args["sort"], "type": args["type"], **over}
        return url_for("explore_page", **{k: v for k, v in p.items() if v not in ("", None, 1)})
    return build


def _explore_links() -> dict:
    """사이트 열쇠 → 이 사이트의 열린 챌린지·공개 관찰 글과 대표 화면 재료(D-087). 하나를 못 읽어도 나머지는 보인다."""
    chs, posts = {}, {}
    try:
        for c in challenge.list_cards(PROJECT_ROOT):
            if c["mode"] in ("agent_first", human_challenge.MODE):
                chs.setdefault(c["site_key"], []).append(c)
    except Exception:  # noqa: BLE001
        app.logger.exception("사이트 탐색: 챌린지를 읽지 못함")
    try:
        for p in community_hub.public_posts(PROJECT_ROOT):
            k = community_hub.site_key(p["related"].get("site") or "")
            if k:
                posts.setdefault(k, []).append({**p, "img": explore_view.first_post_image(p["body"])})
    except Exception:  # noqa: BLE001
        app.logger.exception("사이트 탐색: 글을 읽지 못함")
    post_imgs = {k: next((p["img"] for p in ps if p["img"]), None) for k, ps in posts.items()}
    ch_imgs = {k: url_for("challenge_start_image", cid=cs[0]["id"]) for k, cs in chs.items()}
    return {"challenges": chs, "posts": posts, "post_imgs": {k: v for k, v in post_imgs.items() if v}, "ch_imgs": ch_imgs}


def _site_view(s: dict, links: dict, mine: dict | None) -> dict:
    """사이트 하나를 카드·상세에 쓸 모양으로: 대표 화면, 분야 표시, 접근 상태, 실제 기록 수, 목적."""
    s = {"category": "other", "public_count": 0, "ops": None, **s}  # 내 진단으로만 생긴 사이트는 분류·공개 기록이 없다(D-070)
    ops = s.get("ops") or {}
    tasks = ops.get("tasks") or []
    texts = [t["goal"] for t in tasks] + [c["goal"] for c in links["challenges"].get(s["key"], [])] + \
        [p["title"] for p in links["posts"].get(s["key"], [])]
    return {**s, "img": explore_view.pick_image(s, lambda n: url_for("explore_ops_image", name=n), links["post_imgs"], links["ch_imgs"]),
            "style": explore_view.CAT_STYLE.get(s["category"], explore_view.CAT_STYLE["other"]),
            "access": explore_view.access_state(s.get("ops")), "n_walks": len(tasks), "n_reached": ops.get("reached", 0),
            "n_challenges": len(links["challenges"].get(s["key"], [])), "n_posts": len(links["posts"].get(s["key"], [])),
            "purposes": sorted({k for t in texts for k in explore_view.purposes_of(t)}),
            "mine": (mine or {}).get(s["key"]), "teaser": explore_view.story_title(tasks[0]["goal"]) if tasks else None}


@app.route("/explore")
def explore_page():
    """사이트 탐색(D-049 → 화면 재설계 D-087): 실제 저장 화면으로 사이트를 발견하고, AI가 간 길을 보고, 같은 과제에 도전한다.
    목록은 분야·목적·검색 셋으로만 거른다(사이트 수가 적어 정렬·상태 필터는 뺐다). 숫자는 모두 실제 기록."""
    args = _explore_args()
    purpose = request.args.get("purpose") if request.args.get("purpose") in explore_view.PURPOSE_LABEL else ""
    try:
        every = list(community_hub._site_entries(PROJECT_ROOT).values())
    except Exception:  # noqa: BLE001
        app.logger.exception("사이트 탐색 목록을 읽지 못함")
        g.thin_page = True
        return render_template("explore.html", error=True, args=args, purpose=purpose, categories=community_hub.CATEGORIES), 503
    links, mine = _explore_links(), _my_site_records()
    views = [_site_view(s, links, mine) for s in every]
    ql = args["q"].lower()

    def keep(v, use_category=True, use_purpose=True):
        if ql and ql not in v["name"].lower() and ql not in v["key"] and ql not in v["domain"].lower():
            return False
        if use_purpose and purpose and purpose not in v["purposes"]:
            return False
        return not (use_category and args["category"] and v["category"] != args["category"])

    shown = sorted((v for v in views if keep(v)),
                   key=lambda v: (v["img"] is None, v["access"] is not None, -(v["n_walks"] + v["n_challenges"] + v["n_posts"] + v["public_count"]),
                                  v["name"].lower()))
    cat_counts = {k: sum(1 for v in views if keep(v, use_category=False) and v["category"] == k) for k in community_hub.CATEGORIES}
    pur_counts = {k: sum(1 for v in views if keep(v, use_purpose=False) and k in v["purposes"]) for k, _, _ in explore_view.PURPOSES}
    filtered = bool(args["q"] or args["category"] or purpose)
    by_key = {v["key"]: v for v in views}
    picks = [] if filtered else [{**c, "site": by_key[c["site_key"]]} for k, cs in links["challenges"].items() if k in by_key for c in cs[:1]][:3]
    featured = [] if filtered else _featured_cases()
    totals = {"sites": len(views), "walks": sum(v["n_walks"] for v in views), "challenges": sum(v["n_challenges"] for v in views),
              "posts": sum(v["n_posts"] for v in views), "public": sum(1 for v in views if v["public_count"])}
    # 공개 진단도 운영팀 기록도 없으면 등록 정보뿐이라 광고를 싣지 않는다(검색에는 둔다, D-072·D-077)
    g.no_ads = not featured and not any(v["public_count"] or v["n_walks"] for v in views)
    return render_template("explore.html", error=False, args=args, purpose=purpose, sites=shown, cat_counts=cat_counts,
                           purposes=[(k, lbl, pur_counts[k]) for k, lbl, _ in explore_view.PURPOSES if pur_counts[k]],
                           picks=picks, featured=featured, totals=totals,
                           mine=mine, filtered=filtered, categories=community_hub.CATEGORIES, qs=_explore_url(args, purpose),
                           replays=[] if filtered else _replays())


REPLAY_NAMES = {"starbucks.co.kr": "스타벅스"}  # 사이트 탐색에 등록되지 않은 데모 사이트의 이름


def _replays(site_key: str | None = None) -> list:
    """AI 탐색 리플레이(D-087 3차): 운영팀 데모 챌린지의 실제 단계 화면과 AI가 실제로 누른 자리(좌표).
    단계 화면과 좌표가 모두 있는 기록만 쓴다. 날마다 다른 것을 앞에 둔다."""
    from datetime import date
    out = []
    try:
        for d in challenge.demo_seeds():
            s = d["snapshot"]
            if site_key and s.get("site_key") != site_key:
                continue
            pages = s.get("pages") or []
            if len(pages) < 2 or not all(p.get("go") for p in pages[:-1]):
                continue
            vp = s.get("viewport") or {"width": 1280, "height": 800}
            quotes = (s.get("arrival") or {}).get("quotes") or []
            out.append({"slug": d["slug"], "cid": "ch_demo_" + d["slug"], "site": s.get("site_key"), "goal": s.get("goal"),
                        "w": vp.get("width", 1280), "h": vp.get("height", 800), "quote": (quotes[0] if quotes else "")[:90],
                        "pages": [{"img": url_for("replay_image", slug=d["slug"], name=p["shot"]),
                                   "box": (p.get("go") or {}).get("box"), "text": ((p.get("go") or {}).get("text") or "").strip()[:30]}
                                  for p in pages]})
    except Exception:  # noqa: BLE001
        app.logger.exception("리플레이 기록을 읽지 못함")
        return []
    names = community_hub.site_names(PROJECT_ROOT) if out else {}
    for r in out:
        r["name"] = names.get(r["site"]) or REPLAY_NAMES.get(r["site"], r["site"])
    if out and not site_key:
        k = date.today().toordinal() % len(out)
        out = out[k:] + out[:k]
    return out


@app.route("/replay/<slug>/<name>")
def replay_image(slug, name):
    """운영팀 데모의 단계 화면(공개 사이트의 공개 화면, D-066). 그 데모 스냅숏에 있는 파일 이름만."""
    for d in challenge.demo_seeds():
        if d["slug"] == slug and name in {p.get("shot") for p in d["snapshot"].get("pages") or []}:
            resp = send_from_directory(challenge.DEMO_DIR / slug, name)
            resp.headers["Cache-Control"] = "public, max-age=86400"
            return resp
    abort(404)


@app.route("/explore-ops/img/<name>")
def explore_ops_image(name):
    """운영팀 정밀 진단의 도착 화면 사진(공개 사이트의 공개 화면, D-077)."""
    from . import ops_diagnoses

    p = ops_diagnoses.image_path(name)
    if not p:
        abort(404)
    resp = send_from_directory(p.parent, p.name)
    resp.headers["Cache-Control"] = "public, max-age=86400"
    return resp


@app.route("/explore/<host>")
def explore_site(host):
    try:
        site = community_hub.explore_site(PROJECT_ROOT, host[:200])
    except Exception:  # noqa: BLE001
        app.logger.exception("사이트 기록을 읽지 못함")
        g.thin_page = True
        return render_template("explore_site.html", error=True, site=None, view=None, walks=[], challenges=[], reports=[], site_posts=[]), 503
    mine = _my_site_records().get(community_hub.site_key(host[:200]))
    if not site and mine:  # 등록·공개 전 사이트라도 내 진단이 있으면 내 기록을 보여 준다(D-070)
        h = mine["host"]
        site = {"key": community_hub.site_key(h), "name": h, "url": f"https://{h}/", "domain": h, "category_text": "분류 전",
                "description": None, "candidate_tasks": [], "source": "mine", "reports": []}
    if not site:
        abort(404)
    counts = community_hub.comment_counts(PROJECT_ROOT, [r["diagnosis_id"] for r in site["reports"]])
    reports = []
    for rep in site["reports"]:
        got = _public_tasks(rep)
        if got is None:
            continue
        reports.append({**rep, "tasks": got["tasks"], "mock": got["mock"], "models": got["models"], "comments": counts.get(rep["diagnosis_id"], 0),
                        "start_url": got["diag"].get("url"), "run_date": (rep.get("diagnosed_at") or "")[:10]})
    site_posts = _site_posts(site["key"])
    links = _explore_links()
    view = _site_view(site, links, {site["key"]: mine} if mine else None)
    walks = [{**t, "no": i + 1, "tag": explore_view.task_tag(t), "title": explore_view.story_title(t["goal"])}
             for i, t in enumerate(((site.get("ops") or {}).get("tasks")) or [])]
    challenges = links["challenges"].get(site["key"], [])
    # 공개 진단도, 이 사이트를 다룬 글도 없으면 등록 정보뿐인 빈 화면: 광고를 싣지 않고 검색에서도 뺀다(D-072)
    g.thin_page = not reports and not site_posts and not site.get("ops_count") and not challenges  # 운영팀 기록·챌린지도 읽을 내용(D-077·D-087)
    return render_template("explore_site.html", error=False, site=site, view=view, walks=walks, challenges=challenges, reports=reports,
                           mine=mine, site_posts=site_posts, new_url=url_for("diagnosis_new", url=site["url"]),
                           replays=_replays(site["key"]))


def _site_posts(key: str) -> list:
    """이 사이트를 다룬 공개 글(글의 관련 사이트가 이 사이트, D-072). 못 읽으면 빈 목록."""
    try:
        return [p for p in community_hub.public_posts(PROJECT_ROOT)
                if community_hub.site_key(p["related"].get("site") or "") == key]
    except Exception:  # noqa: BLE001
        app.logger.exception("사이트 기록: 관련 글을 읽지 못함")
        return []


def _diag_comment_context(rows: list) -> list:
    """공개 진단 의견에 맥락을 붙인다: 사이트·과제·연결된 문제·원래 진단 링크. 진단 파일이 공개 상태가 아니면 뺀다."""
    store, _ = _diag_runtime()
    out, cache = [], {}
    for c in rows:
        did = c["diagnosis_id"]
        if did not in cache:
            cache[did] = store.load(did)
        diag = cache[did]
        if not diag or not access.is_community(diag):
            continue
        task_id = (c.get("anchor") or "").split("#")[0]
        goal = next((t["goal"] for t in diag["tasks"] if t["task_id"] == task_id), None)
        out.append({**c, "task_id": task_id or None, "goal": goal, "url": url_for("diagnosis_page", diagnosis_id=did) + f"#{c['id']}"})
    return out


def _community_args() -> dict:
    a = request.args
    page = a.get("page", "1")
    return {"q": (a.get("q") or "").strip()[:100], "kind": a.get("kind") if a.get("kind") in community_hub.POST_KINDS else "",
            "tag": a.get("tag") if a.get("tag") in community_hub.POST_TAGS else "", "sort": "picked" if a.get("sort") == "picked" else "latest",
            "scope": "team" if a.get("scope") == "team" else "", "page": int(page) if page.isdigit() else 1}


@app.route("/community")
def community_page():
    """UX 커뮤니티(D-051): 연구·가이드, 사례 분석, 설계 노트, 질문·토론. 공개·게시된 글만 보이고, 운영팀은 '팀 초안'을 따로 본다.
    질문·토론 탭에는 공개 진단에 달린 의견을 그 진단의 맥락과 함께 보인다."""
    args = _community_args()
    is_team = catalog.is_admin(g.get("user"))
    args["scope"] = args["scope"] if is_team else ""

    def url(**over):
        p = {k: v for k, v in {**{k: args[k] for k in ("q", "kind", "tag", "scope")}, "sort": "" if args["sort"] == "latest" else args["sort"],
                                **over}.items() if v not in ("", None, 1)}
        return url_for("community_page", **p)

    try:
        data = community_hub.list_posts(PROJECT_ROOT, args["q"], args["kind"], args["tag"], args["sort"], args["scope"] or "public",
                                        is_team, args["page"])
        diag_comments = []
        if args["kind"] in ("", "question") and not args["scope"] and not args["tag"]:
            rows = community_hub.latest_comments(PROJECT_ROOT, 30)
            if args["q"]:
                rows = [c for c in rows if args["q"].lower() in (c["body"] + " " + (c.get("host") or "") + " " + (c.get("anchor_label") or "")).lower()]
            diag_comments = _diag_comment_context(rows)[:8]
    except Exception:  # noqa: BLE001
        app.logger.exception("커뮤니티를 읽지 못함")
        return render_template("community.html", error=True, args=args, data=None, diag_comments=[], is_team=is_team, url=url,
                               kinds=community_hub.POST_KINDS, tags=community_hub.POST_TAGS), 503
    return render_template("community.html", error=False, args=args, data=data, diag_comments=diag_comments, is_team=is_team, url=url,
                           kinds=community_hub.POST_KINDS, tags=community_hub.POST_TAGS)


def _post_or_404(slug: str) -> dict:
    post = community_hub.get_post(PROJECT_ROOT, slug)
    if not post or not community_hub.can_view_post(post, g.get("user"), catalog.is_admin(g.get("user"))):
        abort(404)  # 초안·팀 내부 글은 주소를 알아도 없는 것처럼
    return post


@app.route("/community/p/<slug>")
def community_post(slug):
    post = _post_or_404(slug)
    is_team = catalog.is_admin(g.get("user"))
    sections = community_hub.parse_body(post["body"])
    diags = []
    for did in post["related"].get("diagnoses") or []:
        rep = community_hub.get_report(PROJECT_ROOT, did.split("#")[0])
        if rep and rep["visibility"] == "community":  # 공개 취소·비공개 진단은 링크도 남기지 않는다
            diags.append(rep)
    site = community_hub.explore_site(PROJECT_ROOT, post["related"]["site"]) if post["related"].get("site") else None
    threads = (community_hub.threads(PROJECT_ROOT, community_hub.post_target(post["id"]), (g.get("user") or {}).get("id"))
               if post["is_public"] else [])
    # 운영팀 표시는 역할로만(플랫폼 관리자). 이름으로 고를 수 없다
    authors = {c["author_id"] for t in threads for c in [t, *t["replies"]]}
    team_ids = {a for a in authors if catalog.is_admin(platform_db.get_user(PROJECT_ROOT, a))}
    return render_template("community_post.html", post=post, post_image=explore_view.first_post_image(post.get("body") or ""), sections=sections, is_team=is_team,
                           can_edit=community_hub.can_edit_post(post, g.get("user"), is_team),
                           can_delete=community_hub.can_delete_post(post, g.get("user"), is_team),
                           related=community_hub.related_posts(PROJECT_ROOT, post), related_diags=diags, related_site=site,
                           threads=threads, team_ids=team_ids, read_min=max(1, round(len(post["body"]) / 500)),
                           comment_total=sum(1 + len(t["replies"]) for t in threads), flag_reasons=community_hub.FLAG_REASONS)


def _post_form_ctx(post=None, form=None, error=None, error_field=None):
    is_team = catalog.is_admin(g.user)
    team_fields = is_team and (post is None or bool(post["author_team"]))
    if form is None and post:  # 고치기 처음 화면: 저장된 값
        form = {**{k: post[k] or "" for k in ("kind", "title", "summary", "body", "visibility", "status", "internal_note")},
                "featured": "yes" if post["featured"] else "", "sources": community_hub.sources_text(post["sources"]), "tags": post["tags"],
                "related_diagnoses": "\n".join(post["related"].get("diagnoses") or []),
                "related_posts": "\n".join(post["related"].get("posts") or []), "related_site": post["related"].get("site") or ""}
    form = {"kind": "guide" if team_fields else "question", "visibility": "team", "status": "draft", "tags": [], **(form or {})}
    try:  # 관련 진단 고르기: 내가 커뮤니티에 공개한 진단만(남의 진단·비공개 진단은 목록에 없다)
        mine = [r for r in community_hub.my_reports(PROJECT_ROOT, g.user["id"]) if r["visibility"] == "community"]
    except Exception:  # noqa: BLE001
        mine = []
    return render_template("community_edit.html", post=post, form=form, error=error, error_field=error_field, team_fields=team_fields,
                           kinds=community_hub.POST_KINDS, tags=community_hub.POST_TAGS, statuses=community_hub.POST_STATUS,
                           visibilities=community_hub.POST_VISIBILITY, labels=community_hub.BLOCK_LABELS,
                           outlines=community_hub.KIND_OUTLINES, my_reports=mine, max_post=community_hub.MAX_POST,
                           sources_text=community_hub.sources_text), (400 if error else 200)


@app.route("/community/preview", methods=["POST"])
def community_preview():
    """글쓰기 미리보기: 게시 화면과 같은 규칙으로 본문(과 운영팀이면 출처)을 그린다. 저장하지 않는다."""
    if not g.get("user"):
        abort(401)
    body = (request.form.get("body") or "")[:community_hub.MAX_POST]
    sources = community_hub.parse_sources(request.form.get("sources") or "") if catalog.is_admin(g.user) else []
    return render_template("_post_body.html", sections=community_hub.parse_body(body), sources=sources, preview=True)


def _post_form() -> dict:
    f = request.form
    out = {k: f.get(k, "") for k in ("kind", "title", "summary", "body", "visibility", "status", "featured", "internal_note", "sources",
                                     "related_diagnoses", "related_posts", "related_site")} | {"tags": f.getlist("tags")}
    if f.get("related_diag_pick"):  # '내가 공개한 진단' 고르기 + 직접 붙여 넣은 주소
        out["related_diagnoses"] = (f["related_diag_pick"] + " " + out["related_diagnoses"]).strip()
    return out


@app.route("/community/new", methods=["GET", "POST"])
def community_new():
    if (r := _login_required()):
        return r
    if request.method == "GET":
        form = {"related_diagnoses": request.args.get("diagnosis", "")}
        if request.args.get("kind") in community_hub.POST_KINDS:
            form["kind"] = request.args["kind"]
        return _post_form_ctx(form=form)
    try:
        post = community_hub.create_post(PROJECT_ROOT, g.user, catalog.is_admin(g.user), _post_form())
    except community_hub.HubError as e:
        return _post_form_ctx(form=_post_form(), error=str(e), error_field=e.field)
    flash("글을 저장했습니다. 아직 공개되지 않았습니다." if not post["is_public"] else "글을 게시했습니다.")
    return redirect(url_for("community_post", slug=post["slug"]), code=303)


@app.route("/community/p/<slug>/edit", methods=["GET", "POST"])
def community_edit(slug):
    if (r := _login_required()):
        return r
    post = _post_or_404(slug)
    if not community_hub.can_edit_post(post, g.user, catalog.is_admin(g.user)):
        abort(403)
    if request.method == "GET":
        return _post_form_ctx(post=post)
    try:
        post = community_hub.update_post(PROJECT_ROOT, slug, g.user, catalog.is_admin(g.user), _post_form())
    except community_hub.HubError as e:
        return _post_form_ctx(post=post, form=_post_form(), error=str(e), error_field=e.field)
    except PermissionError:
        abort(403)
    flash("고친 내용을 저장했습니다.")
    return redirect(url_for("community_post", slug=post["slug"]), code=303)


@app.route("/community/p/<slug>/comments", methods=["POST"])
def community_comment(slug):
    if (r := _login_required()):
        return r
    post = _post_or_404(slug)
    try:
        cid = community_hub.add_post_comment(PROJECT_ROOT, post, g.user, request.form.get("body", ""), request.form.get("parent_id", ""))
        return redirect(url_for("community_post", slug=slug) + f"#{cid}", code=303)
    except community_hub.HubError as e:
        flash(str(e))
    return redirect(url_for("community_post", slug=slug) + "#comments", code=303)


# ── 사람 vs AI 60초 챌린지(CHALLENGE-01, D-055): 기존 진단 기록을 읽기만 한다 ──
def _participant() -> str | None:
    """참여자 키: 로그인하면 사용자, 아니면 기존 익명 공간(쿠키 해시)을 그대로 쓴다. 새 식별자를 만들지 않는다."""
    if g.get("user"):
        return "u:" + g.user["id"]
    if g.get("guest") and g.get("workspace_id"):
        return g.workspace_id
    return "local" if not access.enabled() else None


def _same_site_referrer() -> str | None:
    """POST가 로그인으로 튕기면 그 글을 쓰던 화면으로 돌아오게 한다(같은 사이트 경로만, 입력 내용은 브라우저가 보관: form_draft.js)."""
    ref = urlparse(request.referrer or "")
    if ref.netloc != request.host or not ref.path.startswith("/") or ref.path.startswith("//"):
        return None
    return ref.path + ("?" + ref.query if ref.query else "")


def _challenge_or_404(cid: str, mode: str = "agent_first") -> dict:
    ch = challenge.get(PROJECT_ROOT, cid)
    if not ch:
        abort(404)
    if ch["mode"] != mode and not (mode == "agent_first" and ch["mode"] == human_challenge.MODE):
        # 60초 챌린지와 첫 클릭 테스트(D-059)는 같은 표에 있지만 화면이 다르다. 사람이 만든 챌린지(D-083)는 같은 플레이 화면을 쓴다
        if ch["mode"] == first_click.MODE and request.endpoint == "challenge_intro":
            abort(redirect(url_for("fc_intro", cid=cid)))
        abort(404)
    if ch["mode"] == human_challenge.MODE and ch["status"] in ("pending", "rejected", "deleted"):
        abort(404)  # 승인 전·반려·삭제된 사람 챌린지는 플레이 화면이 없다(만든 사람은 만들기 화면에서 미리 해 본다)
    if ch["status"] == "open":  # 원본 진단 공개가 취소됐으면 여기서 닫는다(진행 중 시도는 무효). Neon 색인만 본다
        challenge.ensure_source_public(PROJECT_ROOT, ch)
    return ch


def _my_attempt_or_404(ch: dict, aid: str) -> dict:
    a = challenge.get_attempt(PROJECT_ROOT, aid)
    if not a or a["challenge_id"] != ch["id"] or a["actor_kind"] != "human" or a["participant"] != _participant():
        abort(404)  # 사람 시도 결과는 본인만 본다
    if challenge.is_expired(a):  # 보존 기간이 지난 기록은 삭제 작업 전이라도 보이지 않는다
        abort(404)
    return a


@app.route("/challenges")
def challenges_page():
    """사람 vs AI 챌린지 목록(CHALLENGE-02 §7): 실제 수치, 비교 방식, 난이도 필터·검색, 데모·사용자 챌린지 카드, 첫 클릭 테스트, 만들기."""
    challenge.purge_if_due(PROJECT_ROOT)
    q = (request.args.get("q") or "").strip()[:100]
    level = request.args.get("level") if request.args.get("level") in challenge.LEVEL_KEYS else ""
    page = max(1, min(request.args.get("page", 1, type=int) or 1, 1000))
    try:
        cards = challenge.list_cards(PROJECT_ROOT, q, level)
        stats = challenge_stats.overview(PROJECT_ROOT)
    except Exception:  # noqa: BLE001
        app.logger.exception("챌린지 목록을 읽지 못함")
        cards, stats = None, None
    paths = [c for c in cards or [] if c["mode"] != first_click.MODE]
    cats = _challenge_categories()
    for c in paths:
        c["cat"] = cats.get(c["site_key"], "other")
        c["cat_text"] = community_hub.INDUSTRIES.get(c["cat"], "기타")
    # 분야 칩은 실제로 챌린지가 있는 분야만(D-086). 고른 분야로 거르기 전의 수로 센다
    cat_counts = {k: sum(1 for c in paths if c["cat"] == k) for k in community_hub.INDUSTRIES}
    cat = request.args.get("cat") if request.args.get("cat") in community_hub.INDUSTRIES else ""
    if cat:
        paths = [c for c in paths if c["cat"] == cat]
    ids = [c["id"] for c in paths]
    ai_ms = challenge_stats.agent_times(PROJECT_ROOT, ids) if cards is not None and ids else {}
    for c in paths:
        c["ai_ms"] = ai_ms.get(c["id"])
    who = _participant()
    mine = challenge.my_latest(PROJECT_ROOT, who) if who and cards is not None else {}
    for c in paths:
        c["mine"] = mine.get(c["id"])
    # 대표 챌린지(첫 쪽, 거르지 않았을 때만): 메인과 같은 기준(_home_pick) — 인기·참여 수로 고르지 않는다
    featured = _home_pick(paths)[0] if page == 1 and not (q or level or cat) else None
    is_demo = lambda c: c["origin_kind"] == "demo" or c["mode"] == "agent_first"  # noqa: E731
    # 대표 챌린지는 카드 목록에서 빼되, 그러면 그 묶음(데모/사용자 제작)이 비는 경우엔 남긴다(챌린지가 하나뿐인데 '없습니다'로 보이지 않게)
    if featured and any(c["id"] != featured["id"] and is_demo(c) == is_demo(featured) for c in paths):
        rest = [c for c in paths if c["id"] != featured["id"]]
    else:
        rest = paths
    has_next = len(rest) > page * CHALLENGE_PAGE
    shown = rest[(page - 1) * CHALLENGE_PAGE: page * CHALLENGE_PAGE]
    fcs = [c for c in cards or [] if c["mode"] == first_click.MODE] if feature_on("first_click") and not (level or cat) else []
    return render_template("challenges.html", items=cards, stats=stats, featured=featured,
                           demos=[c for c in shown if is_demo(c)], others=[c for c in shown if not is_demo(c)],
                           first_clicks=fcs, q=q, level=level, cat=cat, cat_counts=cat_counts, cats=community_hub.INDUSTRIES,
                           levels=challenge.LEVELS, page=page, has_next=has_next, played=len(mine))


_CH_CATS: dict = {}


def _challenge_categories() -> dict:
    """챌린지 사이트의 분야(D-086): 사이트 탐색의 운영팀 등록 사이트 분야를 그대로 쓴다(파일에서 한 번 읽음). 없는 사이트는 '기타'."""
    if not _CH_CATS:
        try:
            for s in json.loads(community_hub.SEED_FILE.read_text(encoding="utf-8")).get("sites", []):
                host = urlparse(s.get("url") or "").hostname
                if host and s.get("category"):
                    _CH_CATS[community_hub.site_key(host)] = s["category"]
        except (OSError, ValueError):
            app.logger.exception("챌린지 분야: 사이트 목록을 읽지 못함")
    return _CH_CATS


@app.route("/challenges/random")
def challenge_random():
    """아무거나 도전(D-086): 열린 챌린지(첫 클릭 테스트 제외) 가운데 아직 끝내지 않은 것을 먼저 무작위로 고른다. 없으면 목록으로."""
    import random
    paths = [c for c in challenge.list_cards(PROJECT_ROOT, limit=300) if c["mode"] != first_click.MODE]
    if not paths:
        return redirect(url_for("challenges_page"))
    who = _participant()
    done = set(challenge.my_latest(PROJECT_ROOT, who)) if who else set()
    pool = [c for c in paths if c["id"] not in done] or paths
    return redirect(url_for("challenge_intro", cid=random.choice(pool)["id"]))


# ── 챌린지 직접 만들기(CHALLENGE-02 §4): 주소 + 과제 한 문장 → AI 실행(과제 찾기 없이) → 확인 → 공개 → 챌린지 ──
GOAL_MIN, GOAL_MAX = 10, 120


def _draft_form() -> dict:
    f = request.form
    return {"url": (f.get("url") or "").strip()[:500], "goal": " ".join((f.get("goal") or "").split())[:GOAL_MAX],
            "title": " ".join((f.get("title") or "").split())[:challenge.TITLE_MAX],
            "blurb": " ".join((f.get("blurb") or "").split())[:challenge.BLURB_MAX]}


def _draft_page(form=None, error=None, status=200):
    store, _ = _diag_runtime()
    mine = []
    if g.get("user"):
        mine = store.list(limit=20, where=lambda d: access.owns_diag(d) and d.get("status") in ("completed", "interrupted")
                          and not d.get("challenge_draft"))
        drafts = store.list(limit=10, where=lambda d: access.owns_diag(d) and bool(d.get("challenge_draft")))
    else:
        drafts = []
    return render_template("challenge_create.html", form=form or {}, error=error, mine=mine, drafts=drafts,
                           goal_min=GOAL_MIN, goal_max=GOAL_MAX, title_max=challenge.TITLE_MAX, blurb_max=challenge.BLURB_MAX,
                           levels=challenge.LEVELS), status


@app.route("/challenges/new", methods=["GET", "POST"])
def challenges_new_entry():
    if request.method == "GET":
        return _draft_page()
    if (r := _login_required()):
        return r
    form = _draft_form()
    try:
        url = observer.validate_url(form["url"])
    except observer.ObserverError:
        return _draft_page(form, "올바른 주소가 아닙니다. http:// 또는 https://로 시작하는 주소를 넣어 주세요.", 400)
    if _unsafe_url_reason(url):
        return _draft_page(form, UNSAFE_URL_MESSAGE, 400)
    if len(form["goal"]) < GOAL_MIN:
        return _draft_page(form, f"과제는 {GOAL_MIN}자 이상, 무엇을 찾으면 끝나는지 알 수 있게 적어 주세요.", 400)
    goal = form["goal"]

    def make(store):
        diag = store.create(url, access.workspace_for_new())

        def fill(d):
            d["challenge_draft"] = {"goal": goal, "title": form["title"], "blurb": form["blurb"], "by": g.user["id"],
                                    "created_at": platform_db._now(), "challenge_id": None}
            d["tasks"] = [{"task_id": "U-001", "goal": goal, "original_goal": goal, "source": "user", "evidence_ids": [],
                           "validation": {"status": "unvalidated", "issues": [], "warnings": []}, "predicted_met_on_start": False,
                           "enabled": True, "status": "pending"}]

        return store.update(diag["diagnosis_id"], fill) or diag

    diag, error, status = _admit_diagnosis(make)
    if error:
        return _draft_page(form, error, status)
    platform_db.record_event(PROJECT_ROOT, "challenge_draft", "ok", g.user["id"], diag["diagnosis_id"])
    return redirect(url_for("challenge_build", diagnosis_id=diag["diagnosis_id"]), code=303)


def _draft_or_404(diagnosis_id):
    if (r := _login_required()):
        abort(r)
    store, worker, diag = _load_diag_or_404(diagnosis_id)
    if not diag.get("challenge_draft"):
        abort(404)
    return store, worker, diag


BUILD_STEPS = (("observe", "첫 화면 관찰"), ("criteria", "성공 기준 만들기"), ("execute", "AI가 길 찾기"), ("judge", "도착 화면 판정"), ("check", "챌린지 조건 확인"))


def _build_state(diag, worker) -> dict:
    """만들기 진행 상태: 지금 단계(BUILD_STEPS 열쇠), 사람이 읽을 문장, 끝났는지."""
    task = (diag.get("tasks") or [{}])[0]
    st = diag["status"]
    if st == "preparing":
        return {"step": "observe", "text": diagnosis.STAGE_TEXT.get(diag.get("stage") or "observe", "사이트 첫 화면을 관찰하는 중"), "done": False}
    if st == "ready":
        return {"step": "criteria", "text": "관찰을 마쳤습니다. AI 실행을 시작합니다.", "done": False, "auto_run": True}
    if st == "queued":
        pos = worker.position(diag["diagnosis_id"])
        return {"step": "criteria", "text": f"실행 차례를 기다리는 중입니다{f'(앞에 {pos}건)' if pos else ''}.", "done": False}
    if st == "running":
        phase = task.get("phase")
        if task.get("status") in ("queued", "pending") or not phase:
            return {"step": "criteria", "text": "과제 문장으로 성공 기준을 만드는 중", "done": False}
        live = task.get("live") or {}
        text = diagnosis.PHASE_TEXT.get(phase, "진행 중")
        if phase == "execute" and live.get("step_no"):
            text += f" · {live['step_no']}단계: {live.get('label') or ''}"
        return {"step": {"execute": "execute", "judge": "judge", "analyze": "judge"}.get(phase, "execute"), "text": text, "done": False}
    return {"step": "check", "text": "", "done": True}


@app.route("/challenges/new/<diagnosis_id>")
def challenge_build(diagnosis_id):
    store, worker, diag = _draft_or_404(diagnosis_id)
    state = _build_state(diag, worker)
    draft, task = diag["challenge_draft"], (diag.get("tasks") or [{}])[0]
    check = preview = level = None
    if state["done"]:
        if draft.get("challenge_id") and (ch := challenge.get(PROJECT_ROOT, draft["challenge_id"])):
            return render_template("challenge_build.html", d=diag, draft=draft, state=state, steps=BUILD_STEPS, done_ch=ch,
                                   title=challenge.display_title(ch), level=challenge.level_info(ch["snapshot"]))
        check = challenge.eligibility(PROJECT_ROOT, diag, task) if task.get("task_id") else None
        if check and (check["ok"] or check["reason"] == "private"):
            run = result_view.load_run(PROJECT_ROOT, task["path_run_id"])
            pages = challenge.build_path(PROJECT_ROOT, run) if run else None
            if pages:
                level = challenge.level_info({"pages": pages})
                preview = [{"no": i + 1, "text": (p.get("go") or {}).get("text") or "", "url": p.get("url")} for i, p in enumerate(pages)]
    sug = diag.get("industry_suggestion") or {}
    return render_template("challenge_build.html", d=diag, draft=draft, task=task, state=state, steps=BUILD_STEPS, check=check,
                           preview=preview, level=level, industries=community_hub.INDUSTRIES, industry=sug.get("industry") or "other",
                           fc_on=feature_on("first_click"), done_ch=None)


@app.route("/challenges/new/<diagnosis_id>/state")
def challenge_build_state(diagnosis_id):
    """진행 화면이 몇 초마다 묻는 상태(JSON). 끝나면 화면을 다시 읽는다."""
    store, worker, diag = _draft_or_404(diagnosis_id)
    st = _build_state(diag, worker)
    return jsonify(step=st["step"], text=st["text"], done=st["done"], auto_run=bool(st.get("auto_run")), status=diag["status"])


@app.route("/challenges/new/<diagnosis_id>/run", methods=["POST"])
def challenge_build_run(diagnosis_id):
    """관찰이 끝난 만들기 진단에서 사용자가 쓴 과제 하나만 수행한다(과제 검토 화면을 거치지 않는다)."""
    store, worker, diag = _draft_or_404(diagnosis_id)
    if diag["status"] == "ready":
        task = diag["tasks"][0]
        form = {"enabled": [task["task_id"]], "goal": {task["task_id"]: diag["challenge_draft"]["goal"]}, "new_goals": []}
        try:
            store.update(diagnosis_id, lambda d: diagnosis.apply_task_review(d, form) if d["status"] == "ready" else None)
        except diagnosis.ReviewError as e:
            flash(str(e))
        else:
            worker.submit("run", diagnosis_id)
    if request.headers.get("Accept", "").startswith("application/json"):
        return jsonify(ok=True)
    return redirect(url_for("challenge_build", diagnosis_id=diagnosis_id), code=303)


@app.route("/challenges/new/<diagnosis_id>/finish", methods=["POST"])
def challenge_build_finish(diagnosis_id):
    """공개 확인(개인정보·산업 분류) → 챌린지 만들기. 이미 공개한 진단이면 공개 단계는 건너뛴다."""
    store, worker, diag = _draft_or_404(diagnosis_id)
    draft, task = diag["challenge_draft"], diag["tasks"][0]
    back = redirect(url_for("challenge_build", diagnosis_id=diagnosis_id), code=303)
    if draft.get("challenge_id"):
        return back
    if not access.is_community(diag):
        sug = diag.get("industry_suggestion") or {}
        industry = request.form.get("industry") or sug.get("industry") or "other"
        source = "ai" if sug.get("source") == "ai" and industry == sug.get("industry") else "user"
        try:
            community_hub.publish(PROJECT_ROOT, diag, diagnosis.build_report(PROJECT_ROOT, diag), g.user, access.diag_workspace(diag),
                                  industry, source, request.form.get("pii_confirmed") == "yes")
        except community_hub.HubError as e:
            flash(str(e))
            return back
        diag = store.update(diagnosis_id, lambda d: d.update(visibility="community", published_at=platform_db._now()))
        platform_db.record_event(PROJECT_ROOT, "publish", "ok", g.user["id"], diagnosis_id)
    try:
        cid = challenge.create(PROJECT_ROOT, diag, diag["tasks"][0], _participant() or "local", title=draft.get("title") or "",
                               blurb=draft.get("blurb") or "")
    except challenge.ChallengeError as e:
        flash(str(e))
        return back
    store.update(diagnosis_id, lambda d: d["challenge_draft"].update(challenge_id=cid))
    platform_db.record_event(PROJECT_ROOT, "challenge_create", "ok", g.user["id"], cid)
    return back


CHALLENGE_PAGE = 30


@app.route("/c/<cid>/close", methods=["POST"])
def challenge_close(cid):
    """만든 사람(또는 원본 진단을 쓸 수 있는 같은 공간 멤버)이 챌린지·첫 클릭 테스트를 닫는다(D-075). 운영팀 데모는 닫을 수 없다."""
    ch = challenge.get(PROJECT_ROOT, cid) or abort(404)
    if challenge.is_seeded(ch) or ch["status"] != "open":
        abort(404)
    who = _participant()
    if not (who and ch["created_by"] == who):
        store, _ = _diag_runtime()
        if not access.owns_diag(store.load(ch["diagnosis_id"])):
            abort(404)
    challenge.close(PROJECT_ROOT, cid)
    if ch["mode"] == human_challenge.MODE:  # 사람이 찍은 화면은 닫으면 바로 지운다(처리방침 4항, D-083)
        human_challenge.purge_images(PROJECT_ROOT, ch)
    flash("닫았습니다. 목록에서 빠지고 더 이상 참여할 수 없습니다. 이미 끝난 참여 기록은 참여자에게 그대로 남습니다.")
    return redirect(url_for("challenges_mine"), code=303)


# ── 사람이 먼저 만드는 챌린지(CHALLENGE-03, D-083): 내가 찍은 화면 + 누른 곳 표시 → 운영팀 승인 → 공개 ──
def _hf_owned_or_404(cid: str) -> dict:
    ch = challenge.get(PROJECT_ROOT, cid)
    if not ch or ch["mode"] != human_challenge.MODE or ch["status"] == "deleted" or ch["created_by"] != _participant():
        abort(404)
    return ch


def _hf_editor(ch=None):
    return render_template("challenge_hf_new.html", ch=ch, min_pages=human_challenge.MIN_PAGES, max_pages=human_challenge.MAX_PAGES,
                           max_image=human_challenge.MAX_IMAGE, max_cover=human_challenge.MAX_COVER, note_max=human_challenge.NOTE_MAX, title_max=challenge.TITLE_MAX,
                           blurb_max=challenge.BLURB_MAX, levels=challenge.LEVELS, daily=human_challenge.DAILY_SUBMITS,
                           raw_urls=[url_for("challenge_hf_raw", cid=ch["id"], page=i) for i in range(len(ch["snapshot"]["pages"]))] if ch else [])


@app.route("/challenges/new/screens", methods=["GET"])
def challenge_hf_new():
    return _hf_editor()


@app.route("/c/<cid>/edit", methods=["GET"])
def challenge_hf_edit(cid):
    if (r := _login_required()):
        return r
    ch = _hf_owned_or_404(cid)
    if ch["status"] not in ("pending", "rejected"):
        abort(404)
    return _hf_editor(ch)


HF_REQUEST_LIMIT = 4_300_000  # 화면 여러 장 + 썸네일을 한 번에(Vercel 함수 요청 상한 4.5MB 아래). 앱 기본 상한은 1MB(D-093)


@app.route("/challenges/new/screens", methods=["POST"])
def challenge_hf_submit():
    """편집기(JS)가 보낸 화면 이미지(순서대로)와 표시(JSON). 새로 만들기, 또는 cid가 있으면 승인 전·반려된 내 챌린지 고치기."""
    if not g.get("user"):
        return jsonify(error="로그인해야 만들 수 있습니다.", login=url_for("auth_login", next=url_for("challenge_hf_new"))), 401
    raw_meta, cid_in = request.form.get("meta") or "{}", request.form.get("cid") or ""
    if len(raw_meta) > human_challenge.MAX_META or (cid_in and not re.fullmatch(r"ch_[A-Za-z0-9_-]{1,40}", cid_in)):
        return jsonify(error="보낸 값이 올바르지 않습니다."), 400
    try:
        meta = json.loads(raw_meta)
    except ValueError:
        return jsonify(error="보낸 값이 올바르지 않습니다."), 400
    files = [f.read(human_challenge.MAX_IMAGE + 1) for f in request.files.getlist("images")]
    cover = request.files.get("cover")
    try:
        cid = human_challenge.submit(PROJECT_ROOT, _participant(), meta, files, cid_in or None,
                                     cover.read(human_challenge.MAX_COVER + 1) if cover else None)
    except challenge.ChallengeError as e:
        return jsonify(error=str(e)), getattr(e, "status", 400) or 400
    platform_db.record_event(PROJECT_ROOT, "challenge_hf_submit", "ok", g.user["id"], cid)
    flash("공개했습니다. 사람 vs AI 챌린지 목록에 바로 보입니다. 개인정보가 보이거나 길이 틀리면 신고를 받아 숨길 수 있습니다.")
    return jsonify(ok=True, next=url_for("challenge_intro", cid=cid))


@app.route("/c/<cid>/raw/<int:page>")
def challenge_hf_raw(cid, page):
    """승인 전 화면: 만든 사람(고치기)·운영팀(검토)만. 공개된 뒤 플레이 화면은 /c/<cid>/img(진행 중 시도만)를 쓴다."""
    ch = challenge.get(PROJECT_ROOT, cid) or abort(404)
    if not human_challenge.can_view_raw(ch, _participant(), catalog.is_admin(g.get("user"))):
        abort(404)
    got = human_challenge.load_image(PROJECT_ROOT, ch, page) or abort(404)
    resp = app.response_class(got[0], mimetype=got[1])
    resp.headers["Cache-Control"] = "private, no-store"
    return resp


@app.route("/c/<cid>/raw/cover")
def challenge_hf_cover(cid):
    """고치기 화면에서 지금 썸네일을 보여 준다(만든 사람·운영팀만)."""
    ch = challenge.get(PROJECT_ROOT, cid) or abort(404)
    if not human_challenge.can_view_raw(ch, _participant(), catalog.is_admin(g.get("user"))):
        abort(404)
    got = human_challenge.load_cover(PROJECT_ROOT, ch) or abort(404)
    resp = app.response_class(got[0], mimetype=got[1])
    resp.headers["Cache-Control"] = "private, no-store"
    return resp


@app.route("/c/<cid>/delete", methods=["POST"])
def challenge_hf_delete(cid):
    if (r := _login_required()):
        return r
    ch = _hf_owned_or_404(cid)
    human_challenge.delete(PROJECT_ROOT, ch)
    flash("지웠습니다. 올린 화면 이미지도 저장소에서 지웠습니다.")
    return redirect(url_for("challenges_mine"), code=303)


@app.route("/c/<cid>/report", methods=["POST"])
def challenge_hf_report(cid):
    ch = challenge.get(PROJECT_ROOT, cid) or abort(404)
    who = _participant()
    if ch["mode"] != human_challenge.MODE or ch["status"] != "open" or not who:
        abort(404)
    try:
        new = human_challenge.report(PROJECT_ROOT, ch, who, request.form.get("reason", ""))
    except challenge.ChallengeError as e:
        flash(str(e))
    else:
        flash("신고했습니다. 운영팀이 확인합니다." if new else "이미 신고한 챌린지입니다.")
    return redirect(url_for("challenge_intro", cid=cid), code=303)


@app.route("/c/<cid>/ai-try", methods=["POST"])
def challenge_hf_ai_try(cid):
    """'AI도 해 보기': 같은 주소·과제로 챌린지 만들기 진단(AI 실행)을 시작하고 이 챌린지에 잇는다. 결과는 소개 화면에 보인다."""
    if (r := _login_required()):
        return r
    ch = _challenge_or_404(cid)
    if ch["mode"] != human_challenge.MODE or ch["status"] != "open":
        abort(404)
    snap = ch["snapshot"]

    def make(store):
        diag = store.create(snap["start_url"], access.workspace_for_new())

        def fill(d):
            d["challenge_draft"] = {"goal": snap["goal"], "title": "", "blurb": "", "by": g.user["id"], "created_at": platform_db._now(),
                                    "challenge_id": None, "hf_for": cid}
            d["tasks"] = [{"task_id": "U-001", "goal": snap["goal"], "original_goal": snap["goal"], "source": "user", "evidence_ids": [],
                           "validation": {"status": "unvalidated", "issues": [], "warnings": []}, "predicted_met_on_start": False,
                           "enabled": True, "status": "pending"}]

        return store.update(diag["diagnosis_id"], fill) or diag

    diag, error, _status = _admit_diagnosis(make)
    if error:
        flash(error)
        return redirect(url_for("challenge_intro", cid=cid), code=303)
    human_challenge.ai_try_link(PROJECT_ROOT, ch, diag["diagnosis_id"])
    return redirect(url_for("challenge_build", diagnosis_id=diag["diagnosis_id"]), code=303)


def _ai_try_state(ch: dict) -> dict | None:
    """사람 챌린지에 이은 AI 시도의 상태: 진행 중 / 도달 / 막힘(멈춘 이유)."""
    t = (ch.get("snapshot") or {}).get("ai_try")
    if not t:
        return None
    store, _ = _diag_runtime()
    diag = store.load(t["diagnosis_id"])
    if not diag:
        return None
    task = (diag.get("tasks") or [{}])[0]
    out = {"diagnosis_id": t["diagnosis_id"], "url": url_for("diagnosis_page", diagnosis_id=t["diagnosis_id"]), "done": False}
    if diag.get("status") in ("completed", "interrupted", "failed"):
        verdict = str(((task.get("judgement") or {}).get("verdict")) or task.get("verdict") or "").upper()
        out.update(done=True, reached=verdict == "SUCCESS", reason=str(task.get("stop_reason") or "")[:200])
    return out


@app.route("/admin/challenges")
def admin_challenges():
    if (r := _login_required()):
        return r
    if not catalog.is_admin(g.user):
        abort(404)
    lists = human_challenge.admin_lists(PROJECT_ROOT)
    raw = {c["id"]: [url_for("challenge_hf_raw", cid=c["id"], page=i) for i in range(len(c["snapshot"]["pages"]))]
           for c in lists["pending"] + lists["reported"]}
    return render_template("admin_challenges.html", **lists, raw=raw, title_of=challenge.display_title, level_of=challenge.level_info)


@app.route("/admin/challenges/<cid>", methods=["POST"])
def admin_challenge_review(cid):
    if (r := _login_required()):
        return r
    if not catalog.is_admin(g.user):
        abort(404)
    ch = challenge.get(PROJECT_ROOT, cid) or abort(404)
    act = request.form.get("action")
    try:
        if act in ("approve", "reject"):
            human_challenge.review(PROJECT_ROOT, ch, g.user["id"], act == "approve", request.form.get("reason", ""))
            flash("승인했습니다. 목록에 공개됩니다." if act == "approve" else "반려했습니다. 만든 사람에게 이유가 보입니다.")
        elif act == "hide" and ch["status"] == "open":
            human_challenge.hide(PROJECT_ROOT, ch)
            flash("숨겼습니다. 목록에서 빠지고 더 이상 참여할 수 없습니다.")
        else:
            abort(400)
    except challenge.ChallengeError as e:
        flash(str(e))
    return redirect(url_for("admin_challenges"), code=303)


@app.route("/challenges/mine")
def challenges_mine():
    challenge.purge_if_due(PROJECT_ROOT)
    who = _participant()
    if who and g.get("user"):
        human_challenge.publish_pending(PROJECT_ROOT, who)  # D-093 전 '승인 대기'로 남은 내 챌린지
    created = challenge.created_by(PROJECT_ROOT, who) if who else []
    for c in created:  # 사람이 만든 챌린지(D-083): 반려 이유를 만든 사람에게 보인다
        if c["mode"] == human_challenge.MODE and c["status"] == "rejected":
            c["reject_reason"] = (((challenge.get(PROJECT_ROOT, c["id"]) or {}).get("snapshot") or {}).get("review") or {}).get("reason")
    return render_template("challenges_mine.html", attempts=challenge.my_attempts(PROJECT_ROOT, who) if who else [],
                           created=created, fc_mode=first_click.MODE, hf_mode=human_challenge.MODE, hf_status=human_challenge.STATUS_TEXT,
                           retention=challenge.RETENTION_DAYS, result_text=challenge.RESULT_TEXT)


@app.route("/internal/challenge-purge")
def challenge_purge_task():
    """Vercel Cron(하루 한 번, vercel.json)이 부른다: 끝난 지 30일 지난 플레이 기록 삭제.
    Vercel은 CRON_SECRET 환경 변수가 있으면 'Authorization: Bearer <값>'을 붙여 보낸다. 값이 없거나 다르면 없는 주소처럼."""
    secret = os.environ.get("CRON_SECRET")
    if not secret or request.headers.get("Authorization") != f"Bearer {secret}":
        abort(404)
    deleted = challenge.purge(PROJECT_ROOT)
    images = image_ux.purge(PROJECT_ROOT)  # 30일 지난 화면 이미지 분석 결과(D-059)
    compacted = False
    if cloud_store.enabled() and not cloud_store.outage():  # 묶음 합치기는 하루 한 번 여기서만(D-060)
        try:
            compacted = cloud_store.compact(PROJECT_ROOT)
        except Exception as e:  # noqa: BLE001
            cloud_store.note_error(e)
            app.logger.exception("묶음을 합치지 못함")
    usage = None
    if cloud_store.neon_mode():  # 무료 한도 점검(하루 한 번): 넘을 듯하면 로그에 경고를 남긴다(관리자 화면에도 보인다)
        try:
            from . import storage_guard

            usage = storage_guard.check(PROJECT_ROOT, log=app.logger)
        except Exception as e:  # noqa: BLE001
            cloud_store.note_error(e)
            app.logger.exception("저장소 사용량을 확인하지 못함")
    return jsonify(deleted=deleted, image_analyses=images, compacted=compacted, storage=usage)


# ── Sandbox 결과 받기(INFRA-01, neon 모드) ──
# Sandbox에는 저장소 자격 증명이 없다. 작업마다 만든 1회용 토큰(기록에는 해시만, 만료 = 제한 시간 + 여유)으로만 받는다.
# 경로·크기·해시·소유 필드는 neon_store가 검사한다. 로그인·같은 출처 검사 대상이 아니다(토큰이 권한). 사유는 로그에만.
JOB_UPLOAD_LIMIT = 4 * 1024 * 1024 + 256 * 1024


def _job_context(diagnosis_id):
    from . import neon_store

    if not cloud_store.neon_mode() or not diagnosis.valid_id(diagnosis_id):
        abort(404)
    auth = request.headers.get("Authorization", "")
    token = auth[7:] if auth.startswith("Bearer ") else ""
    raw = neon_store.load_record(PROJECT_ROOT, f"diagnoses/{diagnosis_id}/diagnosis.json")  # 저장소의 원본 기준
    current = json.loads(raw) if raw else None
    th = neon_store.check_token(current, token, request.headers.get("X-Detour-Sandbox", ""))
    return current, th


@app.route("/internal/jobs/<diagnosis_id>/upload", methods=["POST"])
def job_upload(diagnosis_id):
    from . import neon_store

    try:
        _current, th = _job_context(diagnosis_id)
        n = neon_store.stage_upload(PROJECT_ROOT, th, request.get_data(cache=False))
    except neon_store.JobRejected as e:
        app.logger.warning("작업 결과 전송 거절: %s %s", diagnosis_id, e)
        return jsonify(ok=False), e.status
    except (tarfile.TarError, EOFError, OSError) as e:
        app.logger.warning("작업 결과 묶음을 읽지 못함: %s %s", diagnosis_id, type(e).__name__)
        return jsonify(ok=False), 400
    return jsonify(ok=True, files=n)


@app.route("/internal/jobs/<diagnosis_id>/commit", methods=["POST"])
def job_commit(diagnosis_id):
    from . import cloud_runner, neon_store

    try:
        current, th = _job_context(diagnosis_id)
        manifest = (request.get_json(silent=True) or {}).get("files")
        merged = neon_store.commit_job(PROJECT_ROOT, diagnosis_id, current, th, manifest)
    except neon_store.JobRejected as e:
        app.logger.warning("작업 결과 반영 거절: %s %s", diagnosis_id, e)
        return jsonify(ok=False), e.status
    except neon_store.StorageConflict:
        app.logger.warning("작업 결과 반영 충돌(더 새 상태가 있음): %s", diagnosis_id)
        return jsonify(ok=False), 409
    # 결과를 반영했으니 Sandbox를 멈추고 실행 자리를 돌려준 뒤 다음 대기 작업을 시작한다(웹의 OIDC 토큰으로)
    from vercel.headers import set_headers

    set_headers(dict(request.headers))
    job = merged.get("cloud_job") or {}
    cloud_runner.stop_sandbox(job.get("sandbox"))
    store, _worker = _diag_runtime()
    finished = getattr(store, "_finished", None)
    if finished:
        try:
            finished(job)
        except Exception:  # noqa: BLE001 — 자리는 만료 시각에도 회수된다
            app.logger.exception("실행 자리를 돌려주지 못함: %s", diagnosis_id)
    return jsonify(ok=True)


@app.route("/challenges/attempts/<aid>/delete", methods=["POST"])
def challenge_attempt_delete(aid):
    who = _participant()
    if not who or not challenge.delete_attempt(PROJECT_ROOT, aid, who):
        abort(404)
    flash("플레이 기록을 지웠습니다.")
    return redirect(url_for("challenges_mine"), code=303)


@app.route("/d/<diagnosis_id>/challenge", methods=["GET", "POST"])
def challenge_new(diagnosis_id):
    """진단 소유자: 과제마다 챌린지를 만들 수 있는지(이유별)와 만들기. 판정을 다시 하지 않는다."""
    store, _, diag = _load_diag_or_404(diagnosis_id, write=True)
    if request.method == "POST":
        task = next((t for t in diag["tasks"] if t["task_id"] == request.form.get("task_id")), None) or abort(404)
        try:
            cid = challenge.create(PROJECT_ROOT, diag, task, _participant() or "local",
                                   demo=request.form.get("demo") == "yes" and catalog.is_admin(g.get("user")))
        except challenge.ChallengeError as e:
            flash(str(e))
            return redirect(url_for("challenge_new", diagnosis_id=diagnosis_id), code=303)
        flash("챌린지를 만들었습니다. 주소를 공유하면 누구나 플레이할 수 있습니다.")
        return redirect(url_for("challenge_intro", cid=cid), code=303)
    existing = challenge.for_diagnosis(PROJECT_ROOT, diagnosis_id)
    rows = [{"task": t, "check": challenge.eligibility(PROJECT_ROOT, diag, t), "cid": existing.get(t["task_id"])}
            for t in diag["tasks"] if (t.get("enabled", True) and t["status"] != "off") or first_click._human_only(t)]
    return render_template("challenge_new.html", d=diag, rows=rows, is_admin=catalog.is_admin(g.get("user")),
                           fc_on=feature_on("first_click"))


@app.route("/c/<cid>")
def challenge_intro(cid):
    challenge.purge_if_due(PROJECT_ROOT)
    ch = _challenge_or_404(cid)
    g.index_ok = ch["status"] == "open" and challenge.is_seeded(ch)  # 운영팀 데모만 검색에(사용자 제작은 제외, D-094)
    return render_template("challenge_intro.html", ch=ch, personas=challenge.PERSONAS, can_play=bool(_participant()),
                           seconds=challenge.time_limit(ch["snapshot"]), retention=challenge.RETENTION_DAYS, title=challenge.display_title(ch),
                           blurb=challenge.display_blurb(ch), level=challenge.level_info(ch["snapshot"]), crowd=challenge_stats.crowd(PROJECT_ROOT, ch),
                           hf=ch["mode"] == human_challenge.MODE, ai_try=_ai_try_state(ch) if ch["mode"] == human_challenge.MODE else None,
                           maker=_maker_name(ch), report_reasons=human_challenge.REPORT_REASONS,
                           mine=_home_my_record(ch) if ch["status"] == "open" else None, levels=challenge.LEVELS,
                           similar=_similar_challenges(ch) if ch["status"] == "open" else [])


def _similar_challenges(ch: dict, n: int = 3) -> list:
    """소개 화면 맨 아래 '비슷한 미션'(D-097): 같은 사이트 → 같은 분야 → 나머지 순으로 경로형 챌린지 n개.
    아직 안 해 본 것을 먼저. 인기·참여 수로 고르지 않는다. 읽기 실패는 칸만 빼고 화면은 그대로."""
    try:
        cats = _challenge_categories()
        cat = cats.get(ch["site_key"], "other")
        cards = [c for c in challenge.list_cards(PROJECT_ROOT) if c["mode"] != first_click.MODE and c["id"] != ch["id"]]
        played = challenge.my_latest(PROJECT_ROOT, _participant()) if _participant() else {}
        cards.sort(key=lambda c: (c["site_key"] != ch["site_key"], cats.get(c["site_key"], "other") != cat, c["id"] in played))
        out = cards[:n]
        ai_ms = challenge_stats.agent_times(PROJECT_ROOT, [c["id"] for c in out]) if out else {}
        for c in out:
            c["ai_ms"], c["mine"] = ai_ms.get(c["id"]), played.get(c["id"])
            c["cat_text"] = community_hub.INDUSTRIES.get(cats.get(c["site_key"], "other"), "기타")
        return out
    except Exception:  # noqa: BLE001
        app.logger.exception("비슷한 미션을 고르지 못함")
        return []


def _maker_name(ch: dict) -> str | None:
    """사람이 만든 챌린지의 만든 사람 표시 이름(계정 참여자 키 u:<id>일 때만)."""
    who = ch.get("created_by") or ""
    if ch.get("mode") != human_challenge.MODE or not who.startswith("u:"):
        return None
    try:
        return (platform_db.get_user(PROJECT_ROOT, who[2:]) or {}).get("display_name")
    except Exception:  # noqa: BLE001
        return None


@app.route("/c/<cid>/start", methods=["POST"])
def challenge_start(cid):
    ch = _challenge_or_404(cid)
    try:
        aid = challenge.start_attempt(PROJECT_ROOT, ch, _participant(), request.form.get("persona", ""),
                                      request.form.get("consent") == "yes", _client_info())
    except challenge.ChallengeError as e:
        flash(str(e))
        return redirect(url_for("challenge_intro", cid=cid), code=303)
    return redirect(url_for("challenge_play", cid=cid, aid=aid), code=303)


@app.route("/c/<cid>/play/<aid>")
def challenge_play(cid, aid):
    ch = _challenge_or_404(cid)
    a = _my_attempt_or_404(ch, aid)
    if a["status"] != "active":
        return redirect(url_for("challenge_result", cid=cid, aid=aid))
    return render_template("challenge_play.html", ch=ch, a=a, pages=len(ch["snapshot"]["pages"]), seconds=round(challenge.attempt_limit_s(a)),
                           title=challenge.display_title(ch), overtime_s=challenge.OVERTIME_S,
                           resumed_overtime=challenge.in_overtime(PROJECT_ROOT, a["id"]))


def _send_challenge_shot(ch: dict, page: int, cache: str = "private, no-store"):
    pages = ch["snapshot"]["pages"]
    if ch["mode"] == human_challenge.MODE:  # 사람이 올린 화면(D-083): 객체 저장소에서
        got = human_challenge.load_image(PROJECT_ROOT, ch, page) or abort(404)
        resp = app.response_class(got[0], mimetype=got[1])
        resp.headers["Cache-Control"] = cache
        return resp
    seeded = challenge.seed_dir(ch)  # 운영팀 데모(D-066): 화면 이미지는 코드와 함께 배포된 시드 폴더에 있다
    directory = seeded or PROJECT_ROOT / "data" / "path_runs" / ch["source_path_run_id"]
    if not seeded and not (directory / pages[page]["shot"]).exists():
        # 이 인스턴스가 아직 원본 실행 파일을 받지 못했을 때만 Blob에서 받는다(목록 조회는 동기화 TTL에 한 번).
        # 챌린지 요청은 매번 동기화하지 않는다(_NO_SYNC) — 파일이 이미 있으면 Blob 작업 0회
        if cloud_store.neon_mode():
            cloud_store.ensure_run(PROJECT_ROOT, ch["source_path_run_id"])
        else:
            cloud_store.pull(PROJECT_ROOT)
    if not (directory / pages[page]["shot"]).exists():
        abort(404)
    resp = send_from_directory(directory, pages[page]["shot"])
    resp.headers["Cache-Control"] = cache
    return resp


@app.route("/c/<cid>/img/<int:page>")
def challenge_image(cid, page):
    """요청마다 다시 확인: 챌린지가 열려 있고, 원본 진단이 공개 상태이고, 파일이 스냅숏 경로 안에 있고, 본인의 진행 중 시도다.
    이미지는 복사하지 않고 원본 실행 파일을 내준다."""
    ch = _challenge_or_404(cid)
    if ch["status"] != "open":
        abort(404)
    a = _my_attempt_or_404(ch, request.args.get("a", ""))
    if not 0 <= page < len(ch["snapshot"]["pages"]):
        abort(404)
    if a["status"] != "active":
        # 끝난 본인 시도(D-092 결과 화면의 겹쳐 보기): 실제로 와 본 화면까지만. 오지 않은 화면·목적지는 주지 않는다
        if a["status"] not in ("finished", "expired") or page > challenge_stats.replay(challenge.events_of(PROJECT_ROOT, a["id"]))["far"]:
            abort(404)
    return _send_challenge_shot(ch, page)


@app.route("/c/<cid>/start.png")
def challenge_start_image(cid):
    """시작 화면(첫 저장 화면)만. 목록 썸네일과 결과의 첫 클릭 표시에 쓴다. 도착 화면·정답 위치·AI 경로는 주지 않는다.
    열린 챌린지이고 원본이 공개 상태(운영팀 데모는 시드)일 때만."""
    ch = _challenge_or_404(cid)
    if ch["status"] != "open" or not ch["snapshot"]["pages"]:
        abort(404)
    if ch["mode"] == human_challenge.MODE and (got := human_challenge.load_cover(PROJECT_ROOT, ch)):  # 만든 사람이 넣은 카드 썸네일(D-093)
        resp = app.response_class(got[0], mimetype=got[1])
        resp.headers["Cache-Control"] = "public, max-age=600"
        return resp
    return _send_challenge_shot(ch, 0, cache="public, max-age=600")


@app.route("/c/<cid>/a/<aid>/events", methods=["POST"])
def challenge_events(cid, aid):
    ch = _challenge_or_404(cid)
    a = _my_attempt_or_404(ch, aid)
    if ch["status"] != "open":
        return jsonify(error="만든 사람이 공개를 취소해 이 챌린지가 닫혔습니다.", ended=True,
                       result_url=url_for("challenge_result", cid=cid, aid=aid)), 410
    try:
        out = challenge.record_events(PROJECT_ROOT, ch, a, (request.get_json(silent=True) or {}).get("events"))
    except challenge.ChallengeError as e:
        return jsonify(error=str(e), ended=e.status == 409, result_url=url_for("challenge_result", cid=cid, aid=aid)), e.status
    return jsonify(**out, result_url=url_for("challenge_result", cid=cid, aid=aid))


@app.route("/c/<cid>/a/<aid>")
def challenge_result(cid, aid):
    challenge.purge_if_due(PROJECT_ROOT)
    ch = challenge.get(PROJECT_ROOT, cid) or abort(404)
    if ch["mode"] == first_click.MODE:  # 내 플레이 기록 목록에서 첫 클릭 테스트 결과로
        return redirect(url_for("fc_result", cid=cid, aid=aid))
    a = _my_attempt_or_404(ch, aid)
    if a["status"] in ("finished", "expired") and not a.get("metrics"):
        a["metrics"] = challenge.finalize_metrics(PROJECT_ROOT, aid)
    events = challenge.events_of(PROJECT_ROOT, aid)
    steps = challenge_stats.step_compare(ch, events)
    far = challenge_stats.replay(events)["far"]
    return render_template("challenge_result.html", ch=ch, a=a, events=events, first=challenge.first_click(ch, events),
                           title=challenge.display_title(ch), result_text=challenge.RESULT_TEXT, personas=challenge.PERSONAS,
                           level=challenge.level_info(ch["snapshot"]), steps=steps, my_far=far,
                           crowd=challenge_stats.crowd(PROJECT_ROOT, ch), first_try=challenge.is_first_attempt(PROJECT_ROOT, a),
                           screens=challenge_stats.screens(ch, events, far) if ch["status"] == "open" else [],
                           insights=challenge_stats.insights(steps, a.get("metrics") or {}, a.get("result")),
                           next_ch=_next_challenge(ch["id"]))


def _next_challenge(cur: str) -> dict | None:
    """결과 화면의 '다음 챌린지 도전하기'(D-092): 아직 안 해 본 경로형 챌린지 가운데 목록 대표와 같은 기준(_home_pick 정렬)으로 하나.
    다 해 봤으면 None(버튼 대신 목록으로). 읽기 실패는 버튼만 빼고 결과는 그대로 보인다."""
    try:
        cards = [c for c in challenge.list_cards(PROJECT_ROOT) if c["mode"] != first_click.MODE and c["id"] != cur]
        played = challenge.my_latest(PROJECT_ROOT, _participant()) if _participant() else {}
        todo = [c for c in cards if c["id"] not in played]
        if not todo:
            return None
        ai_ms = challenge_stats.agent_times(PROJECT_ROOT, [c["id"] for c in todo])
        for c in todo:
            c["ai_ms"] = ai_ms.get(c["id"])
        return _home_pick(todo)[0] or todo[0]
    except Exception:  # noqa: BLE001
        app.logger.exception("다음 챌린지를 고르지 못함")
        return None


@app.route("/me")
def profile_page():
    """마이페이지: 프로필 머리말 + 활동 요약, 탭(개요·커뮤니티·설정). 숫자는 모두 실제 기록에서 센다."""
    if (r := _login_required()):
        return r
    tab = request.args.get("tab") if request.args.get("tab") in ("overview", "community", "settings") else "overview"
    store, _ = _diag_runtime()
    diags = store.list(limit=100000, where=access.owns_diag)
    sites = platform_db.list_projects(PROJECT_ROOT, g.workspace_id)
    reports = community_hub.my_reports(PROJECT_ROOT, g.user["id"])
    comments = community_hub.my_comments(PROJECT_ROOT, g.user["id"])
    stats = {"diagnoses": len(diags), "finished": sum(1 for d in diags if d["status"] in ("completed", "interrupted")),
             "sites": len(sites), "public": sum(1 for x in reports if x["visibility"] == "community"), "comments": len(comments)}
    return render_template("profile.html", tab=tab, stats=stats, joined=(g.user.get("created_at") or "")[:10],
                           recent=diagnosis_view.home_cards(PROJECT_ROOT, diags[:5], DIAG_URLS), sites=sites[:5],
                           reports=reports, comments=comments, posts=community_hub.my_posts(PROJECT_ROOT, g.user["id"]),
                           visibility_text=community_hub.VISIBILITY_TEXT,
                           relative_time=diagnosis_view.relative_time, min_password=platform_db.MIN_PASSWORD,
                           status_text=diagnosis_view.STATUS_TEXT, status_tone=diagnosis_view.STATUS_TONE)


@app.route("/me", methods=["POST"])
def profile_update():
    if (r := _login_required()):
        return r
    try:
        platform_db.update_display_name(PROJECT_ROOT, g.user["id"], request.form.get("name", ""))
        flash("이름을 바꿨습니다. 새로 쓰는 의견부터 이 이름으로 보입니다.")
    except platform_db.AuthError as e:
        flash(str(e))
    return redirect(url_for("profile_page", tab="settings"), code=303)


@app.route("/me/password", methods=["POST"])
def profile_password():
    if (r := _login_required()):
        return r
    try:
        platform_db.change_password(PROJECT_ROOT, g.user["id"], request.form.get("current", ""), request.form.get("new", ""))
        flash("비밀번호를 바꿨습니다. 다음 로그인부터 새 비밀번호를 쓰세요.")
    except platform_db.AuthError as e:
        flash(str(e))
    return redirect(url_for("profile_page", tab="settings") + "#security", code=303)


@app.route("/admin/storage")
def admin_storage():
    """운영자: 저장소 사용량과 무료 한도(INFRA-01 §7). 앱이 잴 수 없는 컴퓨트·정확한 전송량은 Neon 콘솔 안내."""
    if not g.get("user") or not catalog.is_admin(g.user):
        abort(404)
    if not cloud_store.neon_mode():
        abort(404)
    from . import storage_guard

    return render_template("admin_storage.html", r=storage_guard.report(PROJECT_ROOT))


@app.route("/admin/legacy-import", methods=["POST"])
def admin_legacy_import():
    """운영자: 예전 Blob 기록을 새 저장소로 옮긴다(INFRA-01 §6). 기본은 시험 실행(apply=1일 때만 쓴다). Blob은 읽기만 한다.
    Blob 정지가 풀린 것을 확인한 뒤에만 쓴다(정지 중이면 저장소 오류로 끝난다)."""
    if not g.get("user") or not catalog.is_admin(g.user) or not cloud_store.neon_mode():
        abort(404)
    from . import legacy_import

    apply = request.form.get("apply") == "1"
    report = legacy_import.run(PROJECT_ROOT, dry_run=not apply)
    if apply:
        report["verify"] = legacy_import.verify(PROJECT_ROOT, report)
    platform_db.record_event(PROJECT_ROOT, "legacy_import", "applied" if apply else "dry_run", session.get("uid"),
                             f"files={report['files']} imported={report['imported']} conflicts={len(report['conflicts'])}")
    return jsonify(report)


@app.context_processor
def _inject_storage_alert():
    """운영자에게만: 저장소 사용량이 경고 수준이면 한 줄 알림(인스턴스마다 10분에 한 번 잰다)."""
    if not cloud_store.neon_mode() or not g.get("user") or not catalog.is_admin(g.get("user")):
        return {}
    from . import storage_guard

    r = storage_guard.cached(PROJECT_ROOT)
    return {"storage_alert": r["level"] if r and r["level"] != "ok" else None}


@app.route("/admin/flags")
def admin_flags():
    if (r := _login_required()):
        return r
    if not catalog.is_admin(g.user):
        abort(404)
    return render_template("admin_flags.html", flags=community_hub.open_flags(PROJECT_ROOT),
                           hidden=community_hub.hidden_comments(PROJECT_ROOT))


@app.route("/admin/hidden/<comment_id>/unhide", methods=["POST"])
def admin_comment_unhide(comment_id):
    """숨긴 의견 다시 보이기(D-075). 관리자만."""
    if (r := _login_required()):
        return r
    if not catalog.is_admin(g.user):
        abort(404)
    community_hub.admin_unhide(PROJECT_ROOT, comment_id)
    flash("의견을 다시 보이게 했습니다.")
    return redirect(url_for("admin_flags"), code=303)


@app.route("/admin/flags/<comment_id>", methods=["POST"])
def admin_flag_resolve(comment_id):
    if (r := _login_required()):
        return r
    if not catalog.is_admin(g.user):
        abort(404)
    try:
        community_hub.resolve_flags(PROJECT_ROOT, comment_id, g.user["id"], request.form.get("action", ""))
    except community_hub.HubError as e:
        flash(str(e))
    return redirect(url_for("admin_flags"), code=303)


@app.route("/d/<diagnosis_id>/share", methods=["POST"])
def share_diagnosis(diagnosis_id):
    """공유 링크 만들기(소유자, 끝난 진단만). 링크를 가진 사람만 읽기 전용으로 연다."""
    store, worker, diag = _load_diag_or_404(diagnosis_id)
    if diag["status"] not in ("completed", "interrupted"):
        abort(400)
    if not access.share_token(diag):
        token = secrets.token_urlsafe(24)
        store.update(diagnosis_id, lambda d: d.update(share={"token": token, "created_at": diagnosis._now()}))
    return redirect(url_for("diagnosis_page", diagnosis_id=diagnosis_id) + "#share", code=303)


@app.route("/d/<diagnosis_id>/unshare", methods=["POST"])
def unshare_diagnosis(diagnosis_id):
    store, worker, diag = _load_diag_or_404(diagnosis_id)
    store.update(diagnosis_id, lambda d: d.pop("share", None))
    return redirect(url_for("diagnosis_page", diagnosis_id=diagnosis_id), code=303)


@app.route("/s/<token>")
def shared_link(token):
    """공유 링크: 토큰이 맞는 진단을 이 브라우저에서 읽기 전용으로 열 수 있게 하고 리포트로 보낸다."""
    store, _ = _diag_runtime()
    diag = next((d for d in store.list(limit=100000) if access.share_token(d) and
                 secrets.compare_digest(access.share_token(d), token)), None) if 32 <= len(token) <= 128 else None
    if diag is None and cloud_store.neon_mode() and 32 <= len(token) <= 128:
        cloud_store.pull_missing(PROJECT_ROOT)
        diag = next((d for d in store.list(limit=100000) if access.share_token(d) and
                     secrets.compare_digest(access.share_token(d), token)), None)
        if diag is None and _legacy_pending():  # 공유 링크에는 만든 시각이 없다: 예전 기록일 수 있음을 알린다
            from flask import make_response

            abort(make_response(render_template(
                "error.html", stage="찾을 수 없음 또는 복구 대기",
                message="이 공유 링크의 기록을 찾지 못했습니다. 이전 저장소에 보관된 기록이라면 접근 제한이 풀린 뒤(예상: 2026년 12월 중순) "
                        "다시 열 수 있습니다. 링크가 정확한지도 확인해 주세요."), 404))
    if diag is None:
        abort(404)
    tokens = [t for t in (request.cookies.get(access.SHARED_COOKIE) or "").split(".") if t and t != token][-19:] + [token]
    resp = redirect(url_for("diagnosis_page", diagnosis_id=diag["diagnosis_id"]), code=303)
    resp.set_cookie(access.SHARED_COOKIE, ".".join(tokens), max_age=90 * 24 * 3600, httponly=True,
                    secure=request.is_secure or bool(os.environ.get("VERCEL")), samesite="Lax")
    return resp


@app.route("/d/<diagnosis_id>/t/<task_id>/review", methods=["POST"])
def review_diagnosis_task(diagnosis_id, task_id):
    diag, task, run = _diag_task_or_404(diagnosis_id, task_id)
    verdict = ((run.get("judgement") or {}).get("judgement") or {}).get("verdict")
    try:
        diagnosis.save_review(PROJECT_ROOT, run["path_result"]["path_run_id"], request.form.get("choice") or "",
                              request.form.get("reason") or "", verdict, reviewer=request.form.get("reviewer") or "",
                              evidence=request.form.getlist("evidence"))
    except diagnosis.ReviewError:
        abort(400)
    return redirect(url_for("diagnosis_task", diagnosis_id=diagnosis_id, task_id=task_id, saved=1) + "#review", code=303)


@app.route("/observations/<run_id>/screenshot.png")
def observation_screenshot(run_id):
    if not _SAFE_ID_RE.fullmatch(run_id) or not access.can_view_observation(PROJECT_ROOT, run_id):
        abort(404)
    directory = PROJECT_ROOT / "data" / "runs" / run_id
    if not (directory / "screenshot.png").exists():  # 권한을 확인한 뒤에만 저장소에서 받는다
        cloud_store.ensure_observation(PROJECT_ROOT, run_id)
    if not (directory / "screenshot.png").exists():
        abort(404)
    return send_from_directory(directory, "screenshot.png")


@app.route("/observations/<run_id>/screenshot_mobile.jpg")
def observation_mobile_screenshot(run_id):
    """UXA-01: 규칙 검사 때 찍은 휴대폰 폭(390px) 화면. 입력칸은 가려 저장했다. 권한은 첫 화면 스크린샷과 같다."""
    if not _SAFE_ID_RE.fullmatch(run_id) or not access.can_view_observation(PROJECT_ROOT, run_id):
        abort(404)
    directory = PROJECT_ROOT / "data" / "runs" / run_id
    if not (directory / "screenshot_mobile.jpg").exists():
        cloud_store.ensure_observation(PROJECT_ROOT, run_id)
    if not (directory / "screenshot_mobile.jpg").exists():
        abort(404)
    return send_from_directory(directory, "screenshot_mobile.jpg")


@app.route("/analyze", methods=["POST"])
def analyze():
    url = (request.form.get("url") or "").strip()

    try:
        observer.validate_url(url)
    except observer.ObserverError:
        return render_template(
            "error.html",
            stage="입력 확인",
            message="올바른 URL이 아닙니다. http:// 또는 https://로 시작하는 주소를 입력하세요.",
        )

    if _unsafe_url_reason(url):
        return render_template("error.html", stage="입력 확인", message=UNSAFE_URL_MESSAGE)

    try:
        observation = observer.run_observer(url, headless=True, project_root=PROJECT_ROOT)
    except observer.ObserverError:
        app.logger.exception("Observer 실패: url=%s", url)
        return render_template(
            "error.html",
            stage="사이트 관찰",
            message="사이트를 분석하지 못했습니다. 페이지 접근 또는 렌더링 단계에서 문제가 발생했습니다.",
        )
    except Exception:  # noqa: BLE001
        app.logger.exception("Observer 단계에서 예상하지 못한 오류: url=%s", url)
        return render_template(
            "error.html",
            stage="사이트 관찰",
            message="사이트를 분석하는 중 예상하지 못한 오류가 발생했습니다.",
        )

    run_id = observation["run_id"]

    try:
        td_outcome = task_discovery.run_for_run_id(PROJECT_ROOT, run_id)
    except (task_discovery.TaskDiscoveryError, LLMClientError):
        app.logger.exception("Task Discovery 실패: run_id=%s", run_id)
        return render_template(
            "error.html",
            stage="과제 찾기",
            message="과제 후보를 찾지 못했습니다. 잠시 후 다시 시도해 주세요.",
        )
    except Exception:  # noqa: BLE001
        app.logger.exception("Task Discovery 단계에서 예상하지 못한 오류: run_id=%s", run_id)
        return render_template(
            "error.html",
            stage="과제 찾기",
            message="과제를 찾는 중 예상하지 못한 오류가 발생했습니다.",
        )

    result = td_outcome["result"]
    try:
        specs = _run_task_validation(run_id, result)
    except Exception:  # noqa: BLE001 - 검증 실패 시 Task는 unvalidated로 표시(성공 기준 없음 -> 판정 INDETERMINATE)
        app.logger.exception("Task Validator 실패: run_id=%s", run_id)
        specs = None
    return render_template(
        "tasks.html",
        run_id=run_id,
        site_label=(result.get("page") or {}).get("title") or _site_label(url),
        tasks=_merge_validation(result.get("task_candidates") or [], specs),
        deep_link=urlparse(url).path not in ("", "/"),
        validation_text=result_view.VALIDATION_TEXT,
    )


@app.route("/run-task", methods=["POST"])
def run_task():
    run_id = (request.form.get("run_id") or "").strip()
    task_id = (request.form.get("task_id") or "").strip()

    if not run_id or not task_id or not _SAFE_ID_RE.fullmatch(run_id) or not _SAFE_TASK_ID_RE.fullmatch(task_id):
        return render_template(
            "error.html",
            stage="입력 확인",
            message="과제를 선택해 주세요. 처음부터 다시 시작해 주세요.",
        )

    try:
        task_info = load_web_task_candidate(PROJECT_ROOT, run_id, task_id)
    except path_executor.PathExecutorError:
        app.logger.exception("Task 정보 로드 실패: run_id=%s task_id=%s", run_id, task_id)
        return render_template(
            "error.html",
            stage="입력 확인",
            message="선택한 과제를 찾을 수 없습니다. 처음부터 다시 시작해 주세요.",
        )

    if _task_rejected(run_id, task_id):
        return render_template(
            "error.html", stage="입력 확인",
            message="이 과제는 검증을 통과하지 못해 실행할 수 없습니다.",
        )

    path_run_id = path_executor.make_path_run_id()

    try:
        path_result = path_executor.execute_path(PROJECT_ROOT, path_run_id, task_info, headless=True)
    except (path_executor.PathExecutorError, LLMClientError):
        app.logger.exception("Path Executor 실패: path_run_id=%s", path_run_id)
        return render_template(
            "error.html",
            stage="과제 수행",
            message=(
                "선택한 과제를 수행하지 못했습니다. "
                "브라우저 자동화 또는 AI 응답 단계에서 문제가 발생했습니다."
            ),
        )
    except Exception:  # noqa: BLE001
        app.logger.exception("Path Executor 단계에서 예상하지 못한 오류: path_run_id=%s", path_run_id)
        return render_template(
            "error.html",
            stage="과제 수행",
            message="과제를 수행하는 중 예상하지 못한 오류가 발생했습니다.",
        )

    judgement = _judge_safely(path_run_id, run_id, task_id)
    verdict = (judgement or {}).get("judgement", {}).get("verdict")

    try:
        friction_result = step_friction_analyzer.analyze_path_run(PROJECT_ROOT, path_run_id, judge_verdict=verdict)
        step_friction_analyzer.save_friction_result(PROJECT_ROOT, path_run_id, friction_result)
    except (step_friction_analyzer.StepFrictionAnalyzerError, LLMClientError):
        app.logger.exception("Friction Analysis 실패: path_run_id=%s", path_run_id)
        return render_template(
            "error.html",
            stage="마찰 분석",
            message="마찰 분석을 완료하지 못했습니다.",
        )
    except Exception:  # noqa: BLE001
        app.logger.exception(
            "Friction Analysis 단계에서 예상하지 못한 오류: path_run_id=%s", path_run_id
        )
        return render_template(
            "error.html",
            stage="마찰 분석",
            message="마찰 분석 중 예상하지 못한 오류가 발생했습니다.",
        )

    run = {"path_result": path_result, "judgement": judgement, "friction": friction_result}
    return _render_result(run)


EVIDENCE_TEXT = {"step-arrival": "도착 화면", "verdict": "판정 근거"}
SAVED_TEXT = {"review": "검수를 남겼습니다.", "final": "최종 판단을 남겼습니다.", "1": "검수를 남겼습니다."}


def _with_review(view: dict, path_run_id: str) -> dict:
    """결과 화면 값에 사람 검수 요약을 붙인다(F2). 요약 6칸의 '판정' 칸에 사람 쪽 상태를 덧붙인다(AI 판정은 그대로)."""
    s = reviews.summary(PROJECT_ROOT, path_run_id)
    text = reviews.summary_text(s)
    out = {**view, "human_review_text": text}
    if s["status"] != "none" and view.get("overview"):
        rows = [dict(r) for r in view["overview"]["rows"]]
        for r in rows:
            if r["key"] == "judged":
                r["value"] = f"{r['value']} (사람 검수: {text})"
        out["overview"] = {**view["overview"], "rows": rows}
    return out


def _review_ctx(path_run_id: str, next_url: str) -> dict:
    s = reviews.summary(PROJECT_ROOT, path_run_id)
    return {"rv": {"summary": s, "status_text": reviews.STATUS_TEXT[s["status"]], "choices": reviews.REVIEW_CHOICES,
                   "finals": reviews.FINAL_DECISIONS,
                   "evidence_text": lambda ref: EVIDENCE_TEXT.get(ref, ref.replace("step-", "") + "단계")},
            "review_action": url_for("add_run_review", path_run_id=path_run_id),
            "final_action": url_for("add_run_final", path_run_id=path_run_id),
            "next_url": next_url, "saved": SAVED_TEXT.get(request.args.get("saved") or "")}


def _safe_next(value: str | None, fallback: str) -> str:
    """검수 뒤 돌아갈 주소: 이 서비스의 과제 화면 경로만(외부 주소로 보내지 않는다)."""
    if value and re.fullmatch(r"/(runs/[A-Za-z0-9_\-]+|d/[A-Za-z0-9_\-]+/t/[A-Za-z0-9_\-]+)", value):
        return value
    return fallback


@app.route("/runs/<path_run_id>/reviews", methods=["POST"])
def add_run_review(path_run_id):
    run = result_view.load_run(PROJECT_ROOT, path_run_id) if access.owns_run(PROJECT_ROOT, path_run_id) else None
    if run is None:
        abort(404)
    j = run.get("judgement") or {}
    try:
        reviews.add_review(PROJECT_ROOT, path_run_id, request.form.get("choice") or "", request.form.get("reason") or "",
                           reviewer=request.form.get("reviewer") or "", evidence=request.form.getlist("evidence"),
                           judge_verdict=(j.get("judgement") or {}).get("verdict"), judge_version=j.get("judge_version"))
    except reviews.ReviewError:
        abort(400)
    nxt = _safe_next(request.form.get("next"), url_for("run_detail", path_run_id=path_run_id))
    return redirect(f"{nxt}?saved=review#review", code=303)


@app.route("/runs/<path_run_id>/final", methods=["POST"])
def add_run_final(path_run_id):
    run = result_view.load_run(PROJECT_ROOT, path_run_id) if access.owns_run(PROJECT_ROOT, path_run_id) else None
    if run is None:
        abort(404)
    s = reviews.summary(PROJECT_ROOT, path_run_id)
    if not s["reviews"]:
        abort(400)  # 검수 없이 최종 판단을 남기지 않는다(화면에서도 막는다)
    try:
        reviews.add_final(PROJECT_ROOT, path_run_id, request.form.get("decision") or "", request.form.get("reason") or "",
                          decider=request.form.get("decider") or "", review_ids=[r["id"] for r in s["opinions"]],
                          judge_verdict=((run.get("judgement") or {}).get("judgement") or {}).get("verdict"))
    except reviews.ReviewError:
        abort(400)
    nxt = _safe_next(request.form.get("next"), url_for("run_detail", path_run_id=path_run_id))
    return redirect(f"{nxt}?saved=final#review", code=303)


def _render_result(run: dict):
    path_run_id = run["path_result"]["path_run_id"]
    run = {**run, "click_targets": result_view.load_click_targets(PROJECT_ROOT, run["path_result"])}
    view = result_view.build_result_view(
        run, lambda filename: url_for("screenshot", path_run_id=path_run_id, filename=filename)
    )
    store, _ = _diag_runtime()
    return render_template("result.html", r=_with_review(diagnosis_view.with_route(view), path_run_id),
                           metric_labels=METRIC_LABELS, parent=diagnosis.find_by_path_run(store, path_run_id),
                           **_review_ctx(path_run_id, url_for("run_detail", path_run_id=path_run_id)), **_contrib_ctx(path_run_id))


def _running_rows() -> list:
    """수행 중인 과제(아직 실행 기록 파일이 없다): 내 공간의 진단에서 가져와 '실행 중'으로만 보인다. 판정·요약은 없다."""
    store, _ = _diag_runtime()
    out = []
    for d in store.list(limit=200):
        if d.get("status") not in ("queued", "running") or not access.owns_diag(d):
            continue
        for t in d["tasks"]:
            if t["status"] == "running":
                out.append({"path_run_id": None, "site": d.get("site") or result_view.site_label(d.get("url")),
                            "domain": result_view.site_label(d.get("url")), "goal": t["goal"], "steps": None, "mock": False,
                            "started_at": (d.get("started_at") or d.get("created_at") or "")[:16].replace("T", " "),
                            "result": "", "verdict_kind": "", "verdict_kind_text": "판정 전", "exec_kind": "running",
                            "exec_kind_text": result_view.EXEC_KIND_TEXT["running"], "summary": "지금 수행 중입니다. 끝나면 판정과 요약이 나옵니다.",
                            "href": url_for("diagnosis_task", diagnosis_id=d["diagnosis_id"], task_id=t["task_id"]),
                            "review_kind": "", "needs_review": False})
    return out


@app.route("/runs")
def runs():
    """과제 기록(D-050): 판정·실행 상태·사람 검토를 나눠 보인다. 검토 필요는 위 안내의 건수와 아래 목록 필터 하나로만(같은 기록을 두 번 나열하지 않음)."""
    try:
        all_runs = [r for r in result_view.list_runs(PROJECT_ROOT) if access.owns_run(PROJECT_ROOT, r["path_run_id"])]
        try:
            names = community_hub.site_names(PROJECT_ROOT)
        except Exception:  # noqa: BLE001 — 이름이 없으면 도메인
            app.logger.exception("사이트 이름을 읽지 못함")
            names = {}
        for r in all_runs:
            status = reviews.summary(PROJECT_ROOT, r["path_run_id"])["status"]
            r["review_kind"] = "none" if status == "none" else "done"
            # 검토 필요(D-033 AC U6와 같은 기준): 도달하지 못함·판정 불가인데 사람 검수가 없는 실제(가짜 AI 아닌) 실행
            r["needs_review"] = r["result"] in ("not_reached", "undetermined") and not r["mock"] and status == "none"
            r["href"] = url_for("run_detail", path_run_id=r["path_run_id"])
        rows = _running_rows() + all_runs
        for r in rows:
            r["site_name"] = names.get(community_hub.site_key(r["domain"])) or r["domain"] or r["site"]
    except Exception:  # noqa: BLE001
        app.logger.exception("과제 기록을 읽지 못함")
        return render_template("runs.html", error=True, v=None, review_total=0, review_matched=0), 503
    view = result_view.filter_runs(rows, request.args)
    view["back"] = request.full_path if request.query_string else url_for("runs")
    review_matched = None
    if view["active"] and view["review"] != "needed":
        review_matched =result_view.filter_runs(rows, {**view["params"], "review": "needed"})["matched"]
    # 결과 구성(D-091): 전체 기록을 판정별로 센 막대. 글자 목록만으로는 성공·실패 비율이 보이지 않았다
    counts = {}
    for r in rows:
        if r.get("verdict_kind"):
            counts[r["verdict_kind"]] = counts.get(r["verdict_kind"], 0) + 1
    mix = [{"kind": k, "text": t, "n": counts[k]} for k, t in result_view.VERDICT_KIND_TEXT.items() if counts.get(k)]
    return render_template("runs.html", error=False, v=view, verdict_filters=result_view.VERDICT_KIND_TEXT,
                           exec_filters=result_view.EXEC_KIND_TEXT, review_filters=result_view.REVIEW_FILTERS,
                           review_total=sum(1 for r in rows if r.get("needs_review")), review_matched=review_matched,
                           mix=mix, mix_total=sum(m["n"] for m in mix))


@app.route("/runs/<path_run_id>")
def run_detail(path_run_id):
    run = result_view.load_run(PROJECT_ROOT, path_run_id)
    if run is None and cloud_store.neon_mode() and _legacy_pending(path_run_id):
        _abort_legacy()
    if run is None or not access.owns_run(PROJECT_ROOT, path_run_id):
        abort(404)
    return _render_result(run)


#
# 아래 두 라우트(/api/analyze, /api/run-task)는 frontend_preview(React SPA)
# 전용 JSON API다. 위 HTML 라우트(/analyze, /run-task)와 내부적으로 완전히
# 동일한 핵심 모듈 호출(observer/task_discovery/path_executor/
# step_friction_analyzer)을 반복하지만, render_template 대신 jsonify로
# 결과를 그대로 반환한다 — 여기서 점수나 결과를 새로 계산하지 않는다.
# 기존 HTML 라우트는 하나도 수정하지 않았다(회귀 위험을 없애기 위해
# 로직을 공유하지 않고 각자 독립적으로 둠).
#


@app.route("/api/analyze", methods=["POST"])
def api_analyze():
    payload = request.get_json(silent=True) or {}
    url = (payload.get("url") or "").strip()

    try:
        observer.validate_url(url)
    except observer.ObserverError:
        return (
            jsonify(stage="입력 확인", message="올바른 URL이 아닙니다. http:// 또는 https://로 시작하는 주소를 입력하세요."),
            400,
        )

    unsafe_reason = _unsafe_url_reason(url)
    if unsafe_reason:
        return jsonify(stage="입력 확인", message=UNSAFE_URL_MESSAGE, error_type="unsafe_url", reason=unsafe_reason), 400

    try:
        observation = observer.run_observer(url, headless=True, project_root=PROJECT_ROOT)
    except observer.ObserverError:
        app.logger.exception("Observer 실패: url=%s", url)
        return (
            jsonify(
                stage="사이트 관찰",
                message="사이트를 분석하지 못했습니다. 페이지 접근 또는 렌더링 단계에서 문제가 발생했습니다.",
            ),
            500,
        )
    except Exception:  # noqa: BLE001
        app.logger.exception("Observer 단계에서 예상하지 못한 오류: url=%s", url)
        return jsonify(stage="사이트 관찰", message="사이트를 분석하는 중 예상하지 못한 오류가 발생했습니다."), 500

    run_id = observation["run_id"]

    # LLMClientError(예: OPENAI_API_KEY 누락)와 TaskDiscoveryError(예: LLM은
    # 정상 호출됐지만 결과가 스키마에 안 맞음)를 따로 잡는다 — 사용자에게
    # 보여주는 message 문구는 기존과 동일하게 두되(프론트 디자인/문구는
    # 안 바꿈), error_type 필드로 둘을 구분할 수 있게 한다. 어느 쪽이든
    # app.logger.exception()이 서버 콘솔에 실제 예외와 traceback을 그대로
    # 남기므로, 개발 중에는 그 로그로 정확한 원인을 확인할 수 있다.
    try:
        td_outcome = task_discovery.run_for_run_id(PROJECT_ROOT, run_id)
    except LLMClientError:
        app.logger.exception("Task Discovery 실패(LLM 클라이언트 오류): run_id=%s", run_id)
        return (
            jsonify(
                stage="과제 찾기",
                message="과제 후보를 찾지 못했습니다. 잠시 후 다시 시도해 주세요.",
                error_type="llm_client_error",
            ),
            500,
        )
    except task_discovery.TaskDiscoveryError:
        app.logger.exception("Task Discovery 실패: run_id=%s", run_id)
        return (
            jsonify(
                stage="과제 찾기",
                message="과제 후보를 찾지 못했습니다. 잠시 후 다시 시도해 주세요.",
                error_type="task_discovery_failed",
            ),
            500,
        )
    except Exception:  # noqa: BLE001
        app.logger.exception("Task Discovery 단계에서 예상하지 못한 오류: run_id=%s", run_id)
        return (
            jsonify(
                stage="과제 찾기",
                message="과제를 찾는 중 예상하지 못한 오류가 발생했습니다.",
                error_type="unexpected_error",
            ),
            500,
        )

    result = td_outcome["result"]
    task_candidates = result.get("task_candidates") or []
    if not task_candidates:
        app.logger.warning("Task Discovery가 성공했지만 task_candidates가 0개입니다: run_id=%s", run_id)
    validator_error = None
    try:
        specs = _run_task_validation(run_id, result)
    except LLMClientError:
        app.logger.exception("Task Validator 실패(LLM): run_id=%s", run_id)
        specs, validator_error = None, "llm_client_error"
    except Exception:  # noqa: BLE001
        app.logger.exception("Task Validator 단계에서 예상하지 못한 오류: run_id=%s", run_id)
        specs, validator_error = None, "unexpected_error"
    return jsonify(
        run_id=run_id,
        page=result.get("page") or {},
        task_candidates=_merge_validation(task_candidates, specs),
        validator_error=validator_error,
    )


@app.route("/api/run-task", methods=["POST"])
def api_run_task():
    payload = request.get_json(silent=True) or {}
    run_id = (payload.get("run_id") or "").strip()
    task_id = (payload.get("task_id") or "").strip()

    if not run_id or not task_id or not _SAFE_ID_RE.fullmatch(run_id) or not _SAFE_TASK_ID_RE.fullmatch(task_id):
        return jsonify(stage="입력 확인", message="과제를 선택해 주세요. 처음부터 다시 시작해 주세요."), 400

    try:
        task_info = load_web_task_candidate(PROJECT_ROOT, run_id, task_id)
    except path_executor.PathExecutorError:
        app.logger.exception("Task 정보 로드 실패: run_id=%s task_id=%s", run_id, task_id)
        return jsonify(stage="입력 확인", message="선택한 과제를 찾을 수 없습니다. 처음부터 다시 시작해 주세요."), 400

    if _task_rejected(run_id, task_id):
        return jsonify(stage="입력 확인", message="이 과제는 검증을 통과하지 못해 실행할 수 없습니다.",
                       error_type="task_rejected"), 400

    path_run_id = path_executor.make_path_run_id()

    try:
        path_result = path_executor.execute_path(PROJECT_ROOT, path_run_id, task_info, headless=True)
    except (path_executor.PathExecutorError, LLMClientError):
        app.logger.exception("Path Executor 실패: path_run_id=%s", path_run_id)
        return (
            jsonify(
                stage="과제 수행",
                message="선택한 Task의 경로를 실행하지 못했습니다. 브라우저 자동화 또는 AI 응답 단계에서 문제가 발생했습니다.",
            ),
            500,
        )
    except Exception:  # noqa: BLE001
        app.logger.exception("Path Executor 단계에서 예상하지 못한 오류: path_run_id=%s", path_run_id)
        return jsonify(stage="과제 수행", message="과제를 수행하는 중 예상하지 못한 오류가 발생했습니다."), 500

    judgement = _judge_safely(path_run_id, run_id, task_id)
    verdict = (judgement or {}).get("judgement", {}).get("verdict")

    try:
        friction_result = step_friction_analyzer.analyze_path_run(PROJECT_ROOT, path_run_id, judge_verdict=verdict)
        step_friction_analyzer.save_friction_result(PROJECT_ROOT, path_run_id, friction_result)
    except (step_friction_analyzer.StepFrictionAnalyzerError, LLMClientError):
        app.logger.exception("Friction Analysis 실패: path_run_id=%s", path_run_id)
        return jsonify(stage="마찰 분석", message="마찰 분석을 완료하지 못했습니다."), 500
    except Exception:  # noqa: BLE001
        app.logger.exception("Friction Analysis 단계에서 예상하지 못한 오류: path_run_id=%s", path_run_id)
        return (
            jsonify(stage="마찰 분석", message="마찰 분석 중 예상하지 못한 오류가 발생했습니다."),
            500,
        )

    steps_view = _build_steps_view(path_run_id, path_result, friction_result)
    for view in steps_view:
        target = view.get("target") or {}
        view["target_bounding_box"] = _load_target_bounding_box(
            PROJECT_ROOT, path_run_id, view["step_no"], target.get("element_id")
        )

    return jsonify(
        path_run_id=path_run_id,
        site_label=_site_label(task_info["start_url"]),
        start_url=task_info["start_url"],
        friction=friction_result,
        steps_view=steps_view,
        judgement=judgement,
        executor={
            "status": path_result.get("status"),
            "success": path_result.get("success"),
            "stop_reason": path_result.get("stop_reason"),
            "total_steps": path_result.get("total_steps"),
            "safety": path_result.get("safety"),
        },
    )


@app.route("/screenshots/<path_run_id>/<filename>")
def screenshot(path_run_id, filename):
    # path traversal 방지: run_id/파일명 형식을 화이트리스트로 제한한다
    # (path_executor.make_path_run_id()가 실제로 만드는 형식과 일치).
    if not _SAFE_ID_RE.fullmatch(path_run_id) or not _SAFE_SCREENSHOT_RE.fullmatch(filename) \
            or not access.can_view_run(PROJECT_ROOT, path_run_id):
        abort(404)
    directory = PROJECT_ROOT / "data" / "path_runs" / path_run_id
    if not (directory / filename).exists():  # 권한을 확인한 뒤에만 저장소에서 받는다(INFRA-01)
        cloud_store.ensure_run(PROJECT_ROOT, path_run_id)
    if not directory.exists():
        abort(404)
    return send_from_directory(directory, filename)


# ── 계정·작업 공간(PLAT-01, D-034). 로그인 모드에서만 연다 ──
def _auth_only():
    if not access.enabled():
        abort(404)


def _login_next(value: str | None) -> str:
    """로그인 뒤 돌아갈 곳: 이 서비스 안의 경로만(외부·프로토콜 상대 주소 금지)."""
    if value and value.startswith("/") and not value.startswith("//") and "\\" not in value:
        return value.rstrip("?") or "/"
    return url_for("index")


def _start_session(user_id: str, workspace_id: str | None) -> None:
    session.clear()  # 세션 고정 방지
    session.permanent = True  # 12시간 뒤 만료(server_config)
    session["uid"] = user_id
    if workspace_id:
        session["ws"] = workspace_id
        claimed = _claim_guest_records(workspace_id)
        parts = [f"{label} {n}건" for label, n in (("진단", claimed["diagnoses"]), ("과제 세트", claimed["task_sets"]),
                                                    ("챌린지 플레이 기록", claimed["attempts"]), ("화면 이미지 분석", claimed["images"])) if n]
        if parts:
            flash(f"이 브라우저에서 로그인 전에 만든 {', '.join(parts)}을 내 계정으로 가져왔습니다.")


def _claim_guest_records(workspace_id: str) -> dict:
    """로그인 전 익명 기록을 계정으로 옮긴다(D-046, D-073). 소유 증명은 그 익명 공간을 만든 브라우저 쿠키뿐이다 —
    추측할 수 없는 값이고, 공간 ID는 그 해시라 다른 사람의 익명 기록을 가져올 수 없다.
    진단·과제 세트는 계정의 작업 공간으로, 챌린지·첫 클릭 시도와 화면 이미지 분석은 계정 참여자 키(u:<id>)로 옮긴다."""
    out = {"diagnoses": 0, "task_sets": 0, "attempts": 0, "images": 0}
    token = access.guest_token()
    if not token or not access.login_optional():
        return out
    guest_ws = access.guest_workspace(token)
    store = diagnosis.DiagnosisStore(PROJECT_ROOT)
    for d in store.list(limit=100000):
        if d.get("workspace_id") == guest_ws:
            store.update(d["diagnosis_id"], lambda x: x.update(workspace_id=workspace_id) if x.get("workspace_id") == guest_ws else None)
            out["diagnoses"] += 1
    out["task_sets"] = task_sets.claim(PROJECT_ROOT, guest_ws, workspace_id)
    uid = session.get("uid")
    if uid:
        for key, fn in (("attempts", challenge.claim_attempts), ("images", image_ux.claim)):
            try:  # 계정 저장소 오류로 로그인 자체가 실패하지 않게 한다(진단은 위에서 이미 옮겼다)
                out[key] = fn(PROJECT_ROOT, guest_ws, "u:" + uid)
            except Exception:  # noqa: BLE001
                app.logger.exception("익명 기록을 옮기지 못함: %s", key)
    if any(out.values()):
        platform_db.record_event(PROJECT_ROOT, "claim_guest_records", "ok", uid,
                                 f"{workspace_id}:{out['diagnoses']}:{out['task_sets']}:{out['attempts']}:{out['images']}")
    return out


@app.route("/auth/login", methods=["GET", "POST"])
def auth_login():
    _auth_only()
    error, email = None, ""
    if request.method == "POST":
        email = (request.form.get("email") or "").strip()
        try:
            uid = platform_db.authenticate(PROJECT_ROOT, email, request.form.get("password") or "")
        except platform_db.LoginLocked as e:
            return render_template("auth.html", mode="login", error=str(e), email=email, next=""), 429
        if uid:
            wss = platform_db.workspaces_for(PROJECT_ROOT, uid)
            _start_session(uid, wss[0]["id"] if wss else None)
            return redirect(_login_next(request.form.get("next")), code=303)
        error = "이메일 또는 비밀번호가 맞지 않습니다."
    return render_template("auth.html", mode="login", error=error, email=email,
                           next=request.values.get("next") or ""), (401 if error else 200)


@app.route("/auth/signup", methods=["GET", "POST"])
def auth_signup():
    _auth_only()
    error, form = None, {"email": "", "name": ""}
    if request.method == "POST":
        form = {"email": (request.form.get("email") or "").strip(), "name": (request.form.get("name") or "").strip()}
        try:
            made = platform_db.create_account(PROJECT_ROOT, form["email"], request.form.get("password") or "", form["name"])
        except platform_db.AuthError as e:
            error = str(e)
        else:
            _start_session(made["user_id"], made["workspace_id"])
            return redirect(_login_next(request.form.get("next")), code=303)
    return render_template("auth.html", mode="signup", error=error, email=form["email"], name=form["name"],
                           next=request.values.get("next") or ""), \
        (400 if error else 200)


@app.route("/auth/logout", methods=["POST"])
def auth_logout():
    _auth_only()
    if g.user:
        platform_db.record_event(PROJECT_ROOT, "logout", "ok", g.user["id"])
    session.clear()
    return redirect(url_for("auth_login"), code=303)


@app.route("/workspaces/switch", methods=["POST"])
def workspace_switch():
    _auth_only()
    target = request.form.get("workspace_id") or ""
    if not platform_db.role_in(PROJECT_ROOT, g.user["id"], target):  # 속하지 않은 공간(AC-9)
        platform_db.record_event(PROJECT_ROOT, "switch_workspace", "denied", g.user["id"], target[:40])
        abort(403)
    session["ws"] = target
    platform_db.record_event(PROJECT_ROOT, "switch_workspace", "ok", g.user["id"], target)
    return redirect(url_for("index"), code=303)


@app.route("/settings/local-records", methods=["GET", "POST"])
def local_records():
    """이 컴퓨터의 기존 기록 연결: 운영자만, 미리보기 뒤에(AC-5, AC-6). 원본 ID·파일은 그대로."""
    _auth_only()
    if not access.is_operator():
        abort(404)
    linked = bool(platform_db.role_in(PROJECT_ROOT, g.user["id"], platform_db.LOCAL_WORKSPACE))
    if request.method == "POST" and not linked:
        platform_db.link_local_records(PROJECT_ROOT, g.user["id"])
        session["ws"] = platform_db.LOCAL_WORKSPACE
        return redirect(url_for("index"), code=303)
    return render_template("local_records.html", preview=platform_db.local_records_preview(PROJECT_ROOT), linked=linked)


# ── 구성원·초대·팀 공간(PLAT-01b, D-035) ──
def _members_ctx(new_link=None, error=None):
    ws = g.workspace_id
    return {"members": platform_db.members(PROJECT_ROOT, ws), "invites": platform_db.pending_invites(PROJECT_ROOT, ws),
            "can_manage": g.role in platform_db.MANAGE_ROLES and ws != platform_db.LOCAL_WORKSPACE,
            "role_text": platform_db.ROLE_TEXT, "new_link": new_link, "error": error, "me": g.user["id"], "my_role": g.role}


@app.route("/settings/members")
def members_page():
    _auth_only()
    return render_template("members.html", **_members_ctx())


@app.route("/settings/workspace/rename", methods=["POST"])
def workspace_rename():
    _auth_only()
    if (r := _login_required()):
        return r
    try:
        platform_db.rename_workspace(PROJECT_ROOT, g.user["id"], g.workspace_id, request.form.get("name") or "")
    except platform_db.AuthError as e:
        return render_template("members.html", **_members_ctx(), error=str(e)), 403
    flash("작업 공간 이름을 바꿨습니다.")
    return redirect(url_for("members_page"), code=303)


@app.route("/settings/members/invite", methods=["POST"])
def members_invite():
    _auth_only()
    try:
        token = platform_db.create_invite(PROJECT_ROOT, g.user["id"], g.workspace_id, request.form.get("email") or "",
                                          request.form.get("role") or "")
    except PermissionError:
        abort(403)
    except platform_db.AuthError as e:
        return render_template("members.html", **_members_ctx(error=str(e))), 400
    link = url_for("invite_accept", token=token, _external=True)
    return render_template("members.html", **_members_ctx(new_link=link))


@app.route("/settings/members/<user_id>/role", methods=["POST"])
def members_role(user_id):
    _auth_only()
    try:
        platform_db.set_role(PROJECT_ROOT, g.user["id"], g.workspace_id, user_id, request.form.get("role") or "")
    except PermissionError:
        abort(403)
    except platform_db.AuthError as e:
        return render_template("members.html", **_members_ctx(error=str(e))), 400
    return redirect(url_for("members_page"), code=303)


@app.route("/settings/members/<user_id>/remove", methods=["POST"])
def members_remove(user_id):
    _auth_only()
    try:
        platform_db.remove_member(PROJECT_ROOT, g.user["id"], g.workspace_id, user_id)
    except PermissionError:
        abort(403)
    except platform_db.AuthError as e:
        return render_template("members.html", **_members_ctx(error=str(e))), 400
    if user_id == g.user["id"]:
        session.pop("ws", None)
        return redirect(url_for("index"), code=303)
    return redirect(url_for("members_page"), code=303)


@app.route("/settings/invites/<invite_id>/revoke", methods=["POST"])
def invite_revoke(invite_id):
    _auth_only()
    try:
        platform_db.revoke_invite(PROJECT_ROOT, g.user["id"], g.workspace_id, invite_id)
    except PermissionError:
        abort(403)
    return redirect(url_for("members_page"), code=303)


@app.route("/invite/<token>", methods=["GET", "POST"])
def invite_accept(token):
    """초대 링크: 로그인한 뒤, 초대받은 이메일 계정만 수락한다."""
    _auth_only()
    inv = platform_db.invite_for_token(PROJECT_ROOT, token)
    error = None
    if request.method == "POST":
        try:
            ws = platform_db.accept_invite(PROJECT_ROOT, token, g.user["id"])
        except platform_db.AuthError as e:
            error = str(e)
        else:
            session["ws"] = ws
            return redirect(url_for("index"), code=303)
    return render_template("invite.html", inv=inv, token=token, error=error,
                           role_text=platform_db.ROLE_TEXT), (400 if error else (200 if inv else 404))


@app.route("/workspaces/new", methods=["POST"])
def workspace_new():
    _auth_only()
    try:
        ws = platform_db.create_workspace(PROJECT_ROOT, g.user["id"], request.form.get("name") or "")
    except platform_db.AuthError as e:
        return render_template("members.html", **_members_ctx(error=str(e))), 400
    session["ws"] = ws
    return redirect(url_for("members_page"), code=303)


# ── 분류·사이트 카탈로그·프로젝트↔사이트 연결(PLAT-03·04, D-036) ──
def _project_or_404(project_id):
    project = platform_db.get_project(PROJECT_ROOT, project_id, workspace_id=g.workspace_id)
    if not project:
        abort(404)
    return project


@app.route("/projects/<project_id>/category", methods=["POST"])
def project_category(project_id):
    _project_or_404(project_id)
    try:
        catalog.set_project_category(PROJECT_ROOT, (g.user or {}).get("id"), project_id, request.form.get("category") or "")
    except catalog.CatalogError:
        abort(400)
    if request.form.get("back") == "list":  # 프로젝트 목록에서 바로 분류했으면 목록으로(D-043)
        return redirect(url_for("projects") + "#cat-uncategorized", code=303)
    return redirect(url_for("project_detail", project_id=project_id), code=303)


@app.route("/projects/<project_id>/rename", methods=["POST"])
def project_rename(project_id):
    """프로젝트 표시 이름(D-075). 비우면 사이트 주소 이름으로 돌아간다."""
    _project_or_404(project_id)
    try:
        catalog.rename_project(PROJECT_ROOT, (g.user or {}).get("id"), project_id, request.form.get("name") or "")
    except catalog.CatalogError:
        abort(400)
    flash("프로젝트 이름을 저장했습니다.")
    return redirect(url_for("project_detail", project_id=project_id), code=303)


@app.route("/projects/<project_id>/site-link", methods=["POST"])
def project_site_link(project_id):
    _auth_only()
    _project_or_404(project_id)
    if request.form.get("action") == "unlink":
        catalog.unlink_project(PROJECT_ROOT, g.user["id"], project_id)
    else:
        try:
            catalog.link_project(PROJECT_ROOT, g.user["id"], project_id, request.form.get("site_id") or "")
        except catalog.CatalogError:
            abort(400)
    return redirect(url_for("project_detail", project_id=project_id), code=303)


@app.route("/sites")
def sites_page():
    _auth_only()
    try:
        page = int(request.args.get("page") or 1)
    except ValueError:
        page = 1
    data = catalog.list_sites(PROJECT_ROOT, request.args.get("q") or "", request.args.get("category") or "", page)
    counts = catalog.site_counts(PROJECT_ROOT, data["q"])
    # 검색·분류를 고르지 않았으면 분류별 묶음으로 보여 준다(D-043)
    groups = catalog.site_overview(PROJECT_ROOT) if not data["q"] and data["category"] not in catalog.CATEGORIES else None
    mine = catalog.my_suggestions(PROJECT_ROOT, g.user["id"]) if g.get("user") else []
    return render_template("sites.html", s=data, categories=catalog.CATEGORIES, counts=counts, groups=groups, mine=mine)


@app.route("/sites/<site_id>/withdraw", methods=["POST"])
def site_withdraw(site_id):
    """심사 전 사이트 등록 제안 철회(D-075)."""
    _auth_only()
    if (r := _login_required()):
        return r
    try:
        catalog.withdraw_suggestion(PROJECT_ROOT, g.user["id"], site_id)
    except PermissionError:
        abort(404)
    except catalog.CatalogError as e:
        flash(str(e))
        return redirect(url_for("site_page", site_id=site_id), code=303)
    flash("사이트 등록 제안을 철회했습니다.")
    return redirect(url_for("sites_page"), code=303)


@app.route("/sites/<site_id>")
def site_page(site_id):
    _auth_only()
    site = catalog.get_site(PROJECT_ROOT, site_id, g.user)
    if not site:
        abort(404)
    siblings = [x for x in catalog.institution_sites(PROJECT_ROOT, site["institution_id"]) if x["id"] != site_id] \
        if site.get("institution_id") else []
    tab = request.args.get("tab") or "overview"
    data = {}
    if not g.user and tab in ("results", "tasks"):
        # 로그인하지 않은 방문자: 개요와 공개 사례만(D-041). 공동 결과·과제는 로그인 뒤에
        return render_template("site.html", site=site, siblings=siblings, categories=catalog.CATEGORIES,
                               kinds=catalog.INSTITUTION_KINDS, tab=tab, outcome_text=community.OUTCOME_TEXT,
                               min_spaces=community.MIN_SPACES, login_needed=True)
    if site["status"] == "approved":
        if tab == "results":
            data["results"] = community.site_results(PROJECT_ROOT, site_id)
        elif tab == "cases":
            data["cases"] = community.site_cases(PROJECT_ROOT, site_id)
        elif tab == "tasks":
            data["tasks"] = community.site_tasks(PROJECT_ROOT, site_id)
            data["my_projects"] = platform_db.list_projects(PROJECT_ROOT, g.workspace_id)
    return render_template("site.html", site=site, siblings=siblings, categories=catalog.CATEGORIES,
                           kinds=catalog.INSTITUTION_KINDS, tab=tab, outcome_text=community.OUTCOME_TEXT,
                           min_spaces=community.MIN_SPACES, **data)


@app.route("/sites/suggest", methods=["GET", "POST"])
def site_suggest():
    _auth_only()
    form = {"name": "", "category": "", "origins": "", "institution_name": "", "institution_kind": "", "note": ""}
    pid = request.values.get("project") or ""
    if request.method == "GET" and pid:
        project = platform_db.get_project(PROJECT_ROOT, pid, workspace_id=g.workspace_id)
        if project:
            form.update(name=project["name"], origins=project["origin"],
                        category=project["category"] if project["category"] != "uncategorized" else "")
    error = None
    if request.method == "POST":
        form = {k: (request.form.get(k) or "").strip() for k in form}
        try:
            site_id = catalog.suggest_site(PROJECT_ROOT, g.user["id"], form["name"], form["category"], form["origins"].split(),
                                           form["institution_name"], form["institution_kind"], form["note"])
        except catalog.CatalogError as e:
            error = str(e)
        else:
            return redirect(url_for("site_page", site_id=site_id), code=303)
    return render_template("site_suggest.html", form=form, error=error, categories=catalog.CATEGORIES,
                           kinds=catalog.INSTITUTION_KINDS), (400 if error else 200)


@app.route("/admin/sites")
def admin_sites():
    _auth_only()
    if not catalog.is_admin(g.user):
        abort(404)
    return render_template("admin_sites.html", pending=catalog.pending_sites(PROJECT_ROOT), categories=catalog.CATEGORIES,
                           kinds=catalog.INSTITUTION_KINDS, error=None)


@app.route("/admin/sites/<site_id>/review", methods=["POST"])
def admin_site_review(site_id):
    _auth_only()
    if not catalog.is_admin(g.user):
        abort(404)
    try:
        catalog.review_site(PROJECT_ROOT, g.user, site_id, request.form.get("decision") or "", request.form.get("note") or "")
    except catalog.CatalogError as e:
        return render_template("admin_sites.html", pending=catalog.pending_sites(PROJECT_ROOT), categories=catalog.CATEGORIES,
                               kinds=catalog.INSTITUTION_KINDS, error=str(e)), 400
    return redirect(url_for("admin_sites"), code=303)


# ── 데이터 제공·동의·검토·철회(PLAT-06·10, D-037) ──
def _contrib_ctx(path_run_id: str) -> dict:
    """실행 결과 화면의 ‘공동 데이터 제공’ 패널. 로그인 모드에서만."""
    if not access.enabled() or not g.get("user"):
        return {"contrib": None}
    origin = contributions.run_origin(PROJECT_ROOT, path_run_id)
    pid = platform_db.project_id_for(origin, g.workspace_id) if origin else None
    run = result_view.load_run(PROJECT_ROOT, path_run_id)
    return {"contrib": {"rows": contributions.for_run(PROJECT_ROOT, g.workspace_id, path_run_id),
                        "site": contributions.site_for_run(PROJECT_ROOT, pid), "project_id": pid, "run_id": path_run_id,
                        "mock": bool(run and result_view.is_mock(run["path_result"])),
                        "status_text": contributions.STATUS_TEXT}}


def _contribution_or_404(cid: str) -> dict:
    """제공 상세: 제공한 공간의 구성원이나 플랫폼 관리자만(다른 사람에게는 없는 것처럼)."""
    c = contributions.get(PROJECT_ROOT, cid)
    if not c or not (c["workspace_id"] == g.workspace_id or catalog.is_admin(g.user)):
        abort(404)
    return c


@app.route("/contributions")
def contributions_page():
    _auth_only()
    return render_template("contributions.html", rows=contributions.list_for_workspace(PROJECT_ROOT, g.workspace_id),
                           status_text=contributions.STATUS_TEXT, purposes=contributions.PURPOSES)


@app.route("/contributions/new", methods=["GET", "POST"])
def contribution_new():
    _auth_only()
    run_id = request.values.get("run") or ""
    if not access.owns_run(PROJECT_ROOT, run_id) or not result_view.load_run(PROJECT_ROOT, run_id):
        abort(404)
    ctx = _contrib_ctx(run_id)["contrib"]
    error, preview = None, None
    try:
        preview = contributions.derive(PROJECT_ROOT, run_id, request.values.get("include_steps", "1") == "1")
    except contributions.ContributionError as e:
        error = str(e)
    if request.method == "POST" and not error:
        if not ctx["site"]:
            error = "프로젝트를 승인된 사이트에 먼저 연결해 주세요."
        else:
            target = request.form.get("target") or "site"
            group_id = None
            if target != "site":
                ok = {x["id"] for x in _contrib_groups(ctx["site"]["id"])}
                if target not in ok:
                    abort(400)
                group_id = target
            try:
                cid = contributions.create(PROJECT_ROOT, g.user["id"], g.workspace_id, run_id, ctx["site"]["id"],
                                           request.form.getlist("purpose"), request.form.get("include_steps") == "1", group_id)
            except PermissionError:
                abort(403)
            except contributions.ContributionError as e:
                error = str(e)
            else:
                return redirect(url_for("contribution_page", cid=cid), code=303)
    return render_template("contribution_new.html", run_id=run_id, ctx=ctx, preview=preview, error=error,
                           groups=_contrib_groups(ctx["site"]["id"]) if ctx["site"] else [],
                           purposes=contributions.PURPOSES, policy=contributions.POLICY_VERSION,
                           chosen=request.form.getlist("purpose")), (400 if error and request.method == "POST" else 200)


@app.route("/contributions/<cid>")
def contribution_page(cid):
    _auth_only()
    c = _contribution_or_404(cid)
    return render_template("contribution.html", c=c, status_text=contributions.STATUS_TEXT, purposes=contributions.PURPOSES,
                           can_manage=g.role in platform_db.MANAGE_ROLES and c["workspace_id"] == g.workspace_id,
                           confirm=request.args.get("confirm") == "withdraw")


@app.route("/contributions/<cid>/approve", methods=["POST"])
def contribution_approve(cid):
    _auth_only()
    _contribution_or_404(cid)
    try:
        contributions.owner_approve(PROJECT_ROOT, g.user["id"], cid)
    except PermissionError:
        abort(403)
    except contributions.ContributionError:
        abort(400)
    return redirect(url_for("contribution_page", cid=cid), code=303)


@app.route("/contributions/<cid>/withdraw", methods=["POST"])
def contribution_withdraw(cid):
    _auth_only()
    _contribution_or_404(cid)
    try:
        contributions.withdraw(PROJECT_ROOT, g.user["id"], cid)
    except PermissionError:
        abort(403)
    except contributions.ContributionError:
        abort(400)
    return redirect(url_for("contribution_page", cid=cid), code=303)


@app.route("/admin/contributions")
def admin_contributions():
    _auth_only()
    if not catalog.is_admin(g.user):
        abort(404)
    return render_template("admin_contributions.html", rows=contributions.pending_reviews(PROJECT_ROOT),
                           purposes=contributions.PURPOSES, error=None)


@app.route("/admin/contributions/<cid>/review", methods=["POST"])
def admin_contribution_review(cid):
    _auth_only()
    if not catalog.is_admin(g.user):
        abort(404)
    try:
        contributions.review(PROJECT_ROOT, g.user, cid, request.form.get("decision") or "", request.form.get("note") or "")
    except contributions.ContributionError as e:
        return render_template("admin_contributions.html", rows=contributions.pending_reviews(PROJECT_ROOT),
                               purposes=contributions.PURPOSES, error=str(e)), 400
    return redirect(url_for("admin_contributions"), code=303)


# ── 공동 연구·공동 검수·참고 과제(PLAT-05·07·08·09, D-038) ──
def _contrib_groups(site_id: str) -> list:
    """이 사이트를 대상으로 하는, 내가 참여 중이고 진행 중인 연구."""
    return [x for x in community.groups_for(PROJECT_ROOT, g.user["id"]) if x["active"] and site_id in {s["id"] for s in x["sites"]}]


def _group_or_404(group_id: str):
    grp = community.get_group(PROJECT_ROOT, group_id)
    role = community.group_role(PROJECT_ROOT, group_id, g.user["id"]) if grp else None
    if not grp or not role:  # 참여하지 않은 연구는 없는 것처럼
        abort(404)
    return grp, role


@app.route("/sites/<site_id>/import", methods=["POST"])
def site_import_tasks(site_id):
    _auth_only()
    if not catalog.get_site(PROJECT_ROOT, site_id):
        abort(404)
    try:
        ts = community.import_tasks(PROJECT_ROOT, g.user["id"], g.workspace_id, request.form.get("project_id") or "", site_id,
                                    request.form.getlist("goal"))
    except PermissionError:
        abort(403)
    except community.CommunityError:
        abort(400)
    return redirect(url_for("task_set_page", set_id=ts["set_id"], saved="created"), code=303)


@app.route("/groups")
def groups_page():
    _auth_only()
    return render_template("groups.html", groups=community.groups_for(PROJECT_ROOT, g.user["id"]), roles=community.GROUP_ROLES,
                           sites=catalog.list_sites(PROJECT_ROOT, page=1)["rows"], purposes=contributions.PURPOSES, error=None, form={})


@app.route("/groups/new", methods=["POST"])
def group_new():
    _auth_only()
    form = {k: request.form.get(k) or "" for k in ("name", "purpose", "starts_on", "ends_on", "condition_note")}
    try:
        gid = community.create_group(PROJECT_ROOT, g.user["id"], form["name"], form["purpose"], request.form.getlist("site_id"),
                                     form["starts_on"], form["ends_on"], request.form.getlist("data_purpose"), form["condition_note"])
    except community.CommunityError as e:
        return render_template("groups.html", groups=community.groups_for(PROJECT_ROOT, g.user["id"]), roles=community.GROUP_ROLES,
                               sites=catalog.list_sites(PROJECT_ROOT, page=1)["rows"], purposes=contributions.PURPOSES,
                               error=str(e), form=form), 400
    return redirect(url_for("group_page", group_id=gid), code=303)


@app.route("/groups/<group_id>")
def group_page(group_id, new_link=None, error=None):
    _auth_only()
    grp, role = _group_or_404(group_id)
    data = community.group_contributions(PROJECT_ROOT, group_id, g.user["id"])
    return render_template("group.html", grp=grp, role=role, roles=community.GROUP_ROLES, data=data, purposes=contributions.PURPOSES,
                           new_link=new_link, error=error)


@app.route("/groups/<group_id>/invite", methods=["POST"])
def group_invite_new(group_id):
    _auth_only()
    _group_or_404(group_id)
    try:
        token = community.create_group_invite(PROJECT_ROOT, g.user["id"], group_id, request.form.get("role") or "")
    except PermissionError:
        abort(403)
    except community.CommunityError as e:
        return group_page(group_id, error=str(e)), 400
    return group_page(group_id, new_link=url_for("group_invite_accept", token=token, _external=True))


@app.route("/group-invite/<token>", methods=["GET", "POST"])
def group_invite_accept(token):
    _auth_only()
    inv = community.group_invite(PROJECT_ROOT, token)
    grp = community.get_group(PROJECT_ROOT, inv["group_id"]) if inv else None
    error = None
    if request.method == "POST":
        try:
            gid = community.accept_group_invite(PROJECT_ROOT, token, g.user["id"])
        except community.CommunityError as e:
            error = str(e)
        else:
            return redirect(url_for("group_page", group_id=gid), code=303)
    return render_template("group_invite.html", inv=inv, grp=grp, token=token, error=error, roles=community.GROUP_ROLES), \
        (400 if error else (200 if inv else 404))


@app.route("/groups/<group_id>/leave", methods=["POST"])
def group_leave(group_id):
    _auth_only()
    _group_or_404(group_id)
    try:
        community.leave_group(PROJECT_ROOT, g.user["id"], group_id)
    except community.CommunityError as e:
        return group_page(group_id, error=str(e)), 400
    return redirect(url_for("groups_page"), code=303)


@app.route("/groups/<group_id>/close", methods=["POST"])
def group_close(group_id):
    _auth_only()
    _group_or_404(group_id)
    try:
        community.close_group(PROJECT_ROOT, g.user["id"], group_id)
    except PermissionError:
        abort(403)
    return redirect(url_for("group_page", group_id=group_id), code=303)


def _group_contribution_or_404(group_id: str, cid: str):
    grp, role = _group_or_404(group_id)
    data = community.group_contributions(PROJECT_ROOT, group_id, g.user["id"])
    c = next((x for x in data["usable"] + data["pending"] if x["id"] == cid), None)
    if not c:
        abort(404)
    return grp, role, c


@app.route("/groups/<group_id>/c/<cid>")
def group_contribution(group_id, cid, error=None):
    _auth_only()
    grp, role, c = _group_contribution_or_404(group_id, cid)
    return render_template("group_contribution.html", grp=grp, role=role, c=c, reviews=community.shared_reviews(PROJECT_ROOT, cid, group_id),
                           choices=community.REVIEW_CHOICES, error=error, purposes=contributions.PURPOSES)


@app.route("/groups/<group_id>/c/<cid>/review", methods=["POST"])
def group_contribution_review(group_id, cid):
    _auth_only()
    _group_contribution_or_404(group_id, cid)
    try:
        community.add_shared_review(PROJECT_ROOT, g.user["id"], group_id, cid, request.form.get("choice") or "", request.form.get("reason") or "")
    except PermissionError:
        abort(403)
    except community.CommunityError as e:
        return group_contribution(group_id, cid, error=str(e)), 400
    return redirect(url_for("group_contribution", group_id=group_id, cid=cid), code=303)


@app.route("/groups/<group_id>/c/<cid>/decide", methods=["POST"])
def group_contribution_decide(group_id, cid):
    _auth_only()
    _group_contribution_or_404(group_id, cid)
    try:
        community.review_group_contribution(PROJECT_ROOT, g.user["id"], group_id, cid, request.form.get("decision") or "",
                                            request.form.get("note") or "")
    except PermissionError:
        abort(403)
    except (community.CommunityError, contributions.ContributionError) as e:
        return group_contribution(group_id, cid, error=str(e)), 400
    return redirect(url_for("group_page", group_id=group_id), code=303)


# ── D-059 사용성 분석 확장: 화면 이미지 분석 · 첫 클릭 테스트 · 공유형 UX 대시보드 ──
# 새 수집 항목이 있는 기능(이미지 분석·첫 클릭)은 개인정보 처리방침 반영 전까지 운영(Vercel)에서 꺼 둔다:
# DETOUR_FEATURES=image_analysis,first_click 처럼 켠 것만 열린다. 로컬 실행은 모두 켜져 있다.
def feature_on(name: str) -> bool:
    listed = {x.strip() for x in os.environ.get("DETOUR_FEATURES", "").split(",") if x.strip()}
    return name in listed or not os.environ.get("VERCEL")


@app.context_processor
def _inject_features():
    return {"feature_on": feature_on}


def _feature_or_404(name: str) -> None:
    if not feature_on(name):
        abort(404)


# 앱 전체 요청 상한은 1MB(server_config: 폼만 받음). 화면 이미지 분석만 4MB 이미지 + 폼 여유까지 받는다.
# url_value_preprocessor는 before_request보다 먼저 돌아, 다른 전처리가 1MB 기준으로 본문을 읽기 전에 상한을 바꾼다.
IMAGE_REQUEST_LIMIT = image_ux.MAX_BYTES + 256 * 1024


@app.url_value_preprocessor
def _image_upload_limit(endpoint, values):
    if endpoint == "image_analyze":
        request.max_content_length = IMAGE_REQUEST_LIMIT
    elif endpoint == "job_upload":
        request.max_content_length = JOB_UPLOAD_LIMIT
    elif endpoint == "challenge_hf_submit":
        request.max_content_length = HF_REQUEST_LIMIT


@app.errorhandler(413)
def too_large(_e):
    """요청이 상한보다 크다. 이미지 분석이면 그 화면에 안내(최대 크기), 아니면 일반 안내."""
    if request.endpoint == "challenge_hf_submit":  # 편집기(JS)는 JSON을 읽는다
        return jsonify(error="올린 화면이 모두 합쳐 너무 큽니다. 화면 수를 줄이거나 더 작게 캡처해 주세요."), 413
    if request.endpoint == "image_analyze" and feature_on("image_analysis"):
        return render_template("image_analyze.html", error=f"이미지는 {image_ux.MAX_BYTES // (1024 * 1024)}MB 이하만 올릴 수 있습니다.",
                               mine=image_ux.mine(PROJECT_ROOT, _image_owner()), max_mb=image_ux.MAX_BYTES // (1024 * 1024),
                               daily=image_ux.DAILY_LIMIT, retention=image_ux.RETENTION_DAYS), 413
    return render_template("error.html", stage="요청이 너무 큼", message="보낸 내용이 너무 큽니다. 내용을 줄여 다시 시도해 주세요."), 413


def _image_owner() -> str | None:
    return _quota_owner() or ("local" if not access.enabled() else None)


@app.route("/analyze/image", methods=["GET", "POST"])
def image_analyze():
    """화면 이미지 한 장으로 시각적 사용성 분석. 이미지는 저장하지 않고 결과 글만 30일(본인만)."""
    _feature_or_404("image_analysis")
    owner = _image_owner()
    error, status = None, 200
    if request.method == "POST":
        f = request.files.get("image")
        data = f.read(image_ux.MAX_BYTES + 1) if f else b""
        if not data:
            error, status = "분석할 화면 이미지를 골라 주세요.", 400
        elif request.form.get("consent") != "yes":
            error, status = "이미지를 AI 분석에 보내는 데 동의해야 분석할 수 있습니다.", 400
        elif g.get("new_guest_token"):  # 쿠키 없이 온 요청: 매번 새 방문자로 보여 하루 한도를 우회할 수 있다(리뷰 H-2)
            error, status = "브라우저 쿠키를 허용한 뒤 이 화면을 새로 고쳐 다시 시도해 주세요.", 403
        else:
            try:
                out = image_ux.analyze(PROJECT_ROOT, owner, data, request.form.get("label", ""), request.form.get("device", "desktop"))
            except image_ux.ImageError as e:
                error, status = str(e), e.status
            except LLMClientError as e:
                app.logger.warning("이미지 분석 AI 오류: %s", str(e)[:200])
                error, status = "AI 분석 서비스에 연결하지 못했습니다. 잠시 뒤 다시 시도해 주세요. 하루 분석 횟수는 쓰지 않았습니다.", 502
            else:
                import base64
                preview = (f"data:{out['mime']};base64," + base64.b64encode(out["clean_bytes"]).decode("ascii")
                           if len(out["clean_bytes"]) <= image_ux.PREVIEW_MAX else None)  # 응답이 Vercel 4.5MB를 넘지 않게(리뷰 M-1)
                return render_template("image_result.html", a={"id": out["id"], "result": out["result"], "label": out["label"],
                                                               "device": out["device"], "width": out["width"], "height": out["height"],
                                                               "engine": out["engine"]}, preview=preview)
    return render_template("image_analyze.html", error=error, mine=image_ux.mine(PROJECT_ROOT, owner),
                           max_mb=image_ux.MAX_BYTES // (1024 * 1024), daily=image_ux.DAILY_LIMIT,
                           retention=image_ux.RETENTION_DAYS), status


@app.route("/analyze/image/<aid>")
def image_result(aid):
    _feature_or_404("image_analysis")
    a = image_ux.get(PROJECT_ROOT, aid, _image_owner()) or abort(404)
    return render_template("image_result.html", a=a, preview=None)


@app.route("/analyze/image/<aid>/delete", methods=["POST"])
def image_delete(aid):
    _feature_or_404("image_analysis")
    if not image_ux.delete(PROJECT_ROOT, aid, _image_owner()):
        abort(404)
    flash("분석 결과를 지웠습니다.")
    return redirect(url_for("image_analyze"), code=303)


# 첫 클릭 테스트(챌린지 테이블의 mode='first_click')
def _fc_or_404(cid: str) -> dict:
    _feature_or_404("first_click")
    return _challenge_or_404(cid, mode=first_click.MODE)


@app.route("/d/<diagnosis_id>/first-click", methods=["GET", "POST"])
def fc_new(diagnosis_id):
    _feature_or_404("first_click")
    store, _, diag = _load_diag_or_404(diagnosis_id, write=True)
    if request.method == "POST":
        try:
            tid = request.form.get("task_id", "")
            cid = first_click.create(PROJECT_ROOT, diag, tid, request.form.getlist("target"), _participant() or "local",
                                     goal=request.form.get(f"goal_{tid}"), criteria=request.form.get(f"criteria_{tid}"))
        except challenge.ChallengeError as e:
            flash(str(e))
            return redirect(url_for("fc_new", diagnosis_id=diagnosis_id), code=303)
        flash("첫 클릭 테스트를 만들었습니다. 주소를 공유하면 누구나 참여할 수 있습니다.")
        return redirect(url_for("fc_intro", cid=cid), code=303)
    s = first_click.setup(PROJECT_ROOT, diag)
    return render_template("fc_new.html", d=diag, s=s, existing=challenge.for_diagnosis(PROJECT_ROOT, diagnosis_id, first_click.MODE),
                           reason_text=first_click.REASON_TEXT,
                           shot_url=url_for("observation_screenshot", run_id=diag["observation_run_id"]) if diag.get("observation_run_id") else None)


@app.route("/fc/<cid>")
def fc_intro(cid):
    challenge.purge_if_due(PROJECT_ROOT)
    ch = _fc_or_404(cid)
    return render_template("fc_intro.html", ch=ch, personas=challenge.PERSONAS, can_play=bool(_participant()),
                           seconds=challenge.PLAY_SECONDS, retention=challenge.RETENTION_DAYS, min_people=first_click.MIN_PEOPLE)


@app.route("/fc/<cid>/start", methods=["POST"])
def fc_start(cid):
    ch = _fc_or_404(cid)
    try:
        aid = first_click.start(PROJECT_ROOT, ch, _participant(), request.form.get("persona", ""), request.form.get("consent") == "yes",
                                _client_info())
    except challenge.ChallengeError as e:
        flash(str(e))
        return redirect(url_for("fc_intro", cid=cid), code=303)
    return redirect(url_for("fc_play", cid=cid, aid=aid), code=303)


@app.route("/fc/<cid>/play/<aid>")
def fc_play(cid, aid):
    ch = _fc_or_404(cid)
    a = _my_attempt_or_404(ch, aid)
    if a["status"] != "active":
        return redirect(url_for("fc_result", cid=cid, aid=aid))
    return render_template("fc_play.html", ch=ch, a=a, seconds=challenge.PLAY_SECONDS)


@app.route("/fc/<cid>/img")
def fc_image(cid):
    """본인 시도(진행 중이거나 보존 기간 안에 끝난 것)만. 원본 관찰 화면을 복사하지 않고 내준다."""
    ch = _fc_or_404(cid)
    a = _my_attempt_or_404(ch, request.args.get("a", ""))
    if ch["status"] != "open" or a["status"] not in ("active", "finished"):
        abort(404)
    directory = PROJECT_ROOT / "data" / "runs" / ch["snapshot"]["obs_run_id"]
    if not (directory / "screenshot.png").exists():  # 이 인스턴스에 아직 없을 때만
        if cloud_store.neon_mode():
            cloud_store.ensure_observation(PROJECT_ROOT, ch["snapshot"]["obs_run_id"])
        else:
            cloud_store.pull(PROJECT_ROOT)
    if not (directory / "screenshot.png").exists():
        abort(404)
    resp = send_from_directory(directory, "screenshot.png")
    resp.headers["Cache-Control"] = "private, no-store"
    return resp


@app.route("/fc/<cid>/a/<aid>/click", methods=["POST"])
def fc_click(cid, aid):
    ch = _fc_or_404(cid)
    a = _my_attempt_or_404(ch, aid)
    body = request.get_json(silent=True) or {}
    try:
        out = first_click.record_click(PROJECT_ROOT, ch, a, body.get("x"), body.get("y"), body.get("t_ms"),
                                       give_up=body.get("give_up") is True)
    except challenge.ChallengeError as e:
        return jsonify(error=str(e), result_url=url_for("fc_result", cid=cid, aid=aid)), e.status
    return jsonify(result=out["result"], result_url=url_for("fc_result", cid=cid, aid=aid))


@app.route("/fc/<cid>/a/<aid>")
def fc_result(cid, aid):
    challenge.purge_if_due(PROJECT_ROOT)
    _feature_or_404("first_click")
    ch = challenge.get(PROJECT_ROOT, cid) or abort(404)
    if ch.get("mode") != first_click.MODE:  # 60초 챌린지 시도를 첫 클릭 결과 화면으로 열지 않는다(리뷰 I-5)
        abort(404)
    a = _my_attempt_or_404(ch, aid)
    return render_template("fc_result.html", ch=ch, a=a, mine=first_click.my_result(PROJECT_ROOT, a), result_text=first_click.RESULT_TEXT,
                           personas=challenge.PERSONAS, show_image=ch["status"] == "open" and a["status"] == "finished")


def _client_info() -> dict:
    """참여 시작 때 받는 값(화면 크기·입력 방식·익명 통계 동의). 통계 동의는 따로 고른 경우에만 true(D-059)."""
    return {"w": request.form.get("vw", "")[:6], "h": request.form.get("vh", "")[:6], "input": (request.form.get("input") or "")[:8],
            "share_stats": request.form.get("share_stats") == "yes"}


@app.route("/d/<diagnosis_id>/dashboard")
def ux_dashboard(diagnosis_id):
    """공유형 UX 대시보드: 공개한 진단(또는 소유자)만. 공개를 취소하면 다른 사람에게는 없는 주소가 된다."""
    store, worker, diag = _load_diag_or_404(diagnosis_id, write=False)
    public = community_hub.is_public(PROJECT_ROOT, diagnosis_id)
    if not public and not access.owns_diag(diag):
        abort(404)
    v = _diagnosis_view(diag, worker)
    dash = ux_dashboard_mod.build(PROJECT_ROOT, diag)
    for t in dash["tests"]:
        t["compare"] = ux_dashboard_mod.compare_rows(t)
    return render_template("ux_dashboard.html", d=diag, v=v, dash=dash, public=public, can_edit=access.owns_diag(diag),
                           q=quick_ux.for_diagnosis(PROJECT_ROOT, diag))


# ── 이 사이트에 기능 하나 더하기(LAB-01, D-063) ──
# 운영(Vercel)에서는 DETOUR_FEATURES에 lab이 있을 때만(공유·투표 처리방침 반영 전). 로컬은 켜져 있다.
def _lab_seed(token: str | None, slot: str | None) -> dict | None:
    """공유받은 아이디어를 내 사이트에 적용할 때 가져가는 것: 목적만(데이터·근거는 가져가지 않는다)."""
    lab = feature_lab.by_token(PROJECT_ROOT, token or "")
    if not lab:
        return None
    idea = next((i for i in lab["data"]["result"]["ideas"] if i["slot"] == slot), None) or \
        (lab["data"]["result"]["ideas"] or [None])[0]
    return {"title": idea["title"], "purpose": idea["one_liner"], "template": idea["template"], "from_site": lab["data"].get("site")} \
        if idea else None


def _lab_owned(sid: str) -> tuple:
    _feature_or_404("lab")
    lab = feature_lab.get(PROJECT_ROOT, sid) or abort(404)
    _, _, diag = _load_diag_or_404(lab["diagnosis_id"], write=True)
    return lab, diag


@app.route("/lab")
def lab_page():
    _feature_or_404("lab")
    token, slot = request.args.get("from"), request.args.get("slot")
    return render_template("lab.html", seed=_lab_seed(token, slot), seed_token=token if token else "", seed_slot=slot or "")


@app.route("/d/<diagnosis_id>/lab", methods=["GET", "POST"])
def lab_set(diagnosis_id):
    _feature_or_404("lab")
    store, _, diag = _load_diag_or_404(diagnosis_id, write=True)
    if request.method == "POST":
        try:
            sid = feature_lab.generate(PROJECT_ROOT, diag, _participant() or "local", (diag.get("lab") or {}).get("seed"))
        except feature_lab.LabError as e:
            flash(str(e))
            return redirect(url_for("lab_set", diagnosis_id=diagnosis_id), code=303)
        except LLMClientError as e:
            app.logger.warning("기능 제안 AI 오류: %s", str(e)[:200])
            flash("AI에 연결하지 못해 제안을 만들지 못했습니다. 잠시 뒤 다시 시도해 주세요.")
            return redirect(url_for("lab_set", diagnosis_id=diagnosis_id), code=303)
        return redirect(url_for("lab_set", diagnosis_id=diagnosis_id), code=303)
    lab = feature_lab.latest(PROJECT_ROOT, diagnosis_id)
    ev = lab["data"]["evidence"] if lab else feature_lab.evidence(PROJECT_ROOT, diag)
    prompts = {i["slot"]: {"implement": feature_lab.prompt(lab, i), "recreate": feature_lab.prompt(lab, i, "recreate")}
               for i in lab["data"]["result"]["ideas"]} if lab else {}
    return render_template("lab_set.html", d=diag, lab=lab, ev=ev, prompts=prompts, slots=feature_lab.SLOTS,
                           template_text=feature_lab.TEMPLATE_TEXT,
                           share_url=url_for("lab_try", token=lab["share_token"], _external=True) if lab and lab["share_token"] else None)


def _lab_render(lab, slot, mode, token=None):
    ideas = lab["data"]["result"]["ideas"]
    idea = next((i for i in ideas if i["slot"] == slot), None) or abort(404)
    other = next((i for i in ideas if i["slot"] != slot), None)
    ev = lab["data"]["evidence"]
    if mode == "owner":
        _, _, diag = _load_diag_or_404(lab["diagnosis_id"], write=True)
        shot = url_for("observation_screenshot", run_id=diag["observation_run_id"]) if ev.get("shot") else None
    else:
        shot = url_for("lab_try_shot", token=token) if lab["share_shot"] and ev.get("shot") else None
    return render_template("lab_demo.html", lab=lab, idea=idea, other=other, ev=ev, mode=mode, token=token, shot=shot,
                           slots=feature_lab.SLOTS, template_text=feature_lab.TEMPLATE_TEXT,
                           votes=feature_lab.votes(PROJECT_ROOT, lab["id"]) if mode == "shared" else None,
                           prompts={"implement": feature_lab.prompt(lab, idea), "recreate": feature_lab.prompt(lab, idea, "recreate")})


@app.route("/lab/<sid>/demo/<slot>")
def lab_demo(sid, slot):
    lab, _ = _lab_owned(sid)
    return _lab_render(lab, slot, "owner")


@app.route("/lab/<sid>/share", methods=["POST"])
def lab_share(sid):
    lab, _ = _lab_owned(sid)
    if request.form.get("off") == "1":
        feature_lab.unshare(PROJECT_ROOT, lab["id"])
        flash("공유를 취소했습니다. 이전 링크로는 더 이상 열 수 없습니다.")
    else:
        feature_lab.share(PROJECT_ROOT, lab["id"], request.form.get("with_shot") == "yes")
        flash("공유 링크를 만들었습니다.")
    return redirect(url_for("lab_set", diagnosis_id=lab["diagnosis_id"]), code=303)


def _lab_shared(token: str) -> dict:
    _feature_or_404("lab")
    lab = feature_lab.by_token(PROJECT_ROOT, token) or abort(404)
    if not lab["data"]["result"]["ideas"]:
        abort(404)
    return lab


@app.route("/t/<token>")
def lab_try(token):
    lab = _lab_shared(token)
    return redirect(url_for("lab_try_slot", token=token, slot=lab["data"]["result"]["ideas"][0]["slot"]))


@app.route("/t/<token>/<slot>")
def lab_try_slot(token, slot):
    return _lab_render(_lab_shared(token), slot, "shared", token)


@app.route("/t/<token>/shot.png")
def lab_try_shot(token):
    """공유할 때 '첫 화면 캡처 포함'을 고른 경우에만. 원본 관찰 화면을 복사하지 않고 내준다."""
    lab = _lab_shared(token)
    if not lab["share_shot"]:
        abort(404)
    store = diagnosis.DiagnosisStore(PROJECT_ROOT)
    diag = store.load(lab["diagnosis_id"])
    if diag is None and cloud_store.neon_mode():
        cloud_store.pull_missing(PROJECT_ROOT)  # 이 인스턴스가 아직 받지 못한 진단일 수 있다(30초에 한 번까지)
        diag = store.load(lab["diagnosis_id"])
    run_id = (diag or {}).get("observation_run_id")
    if not run_id or not _SAFE_ID_RE.fullmatch(run_id):
        abort(404)
    directory = PROJECT_ROOT / "data" / "runs" / run_id
    if not (directory / "screenshot.png").exists():  # 이 인스턴스에 아직 없을 때만
        if cloud_store.neon_mode():
            cloud_store.ensure_observation(PROJECT_ROOT, run_id)
        else:
            cloud_store.pull(PROJECT_ROOT)
    if not (directory / "screenshot.png").exists():
        abort(404)
    return send_from_directory(directory, "screenshot.png")


@app.route("/t/<token>/vote", methods=["POST"])
def lab_vote(token):
    lab = _lab_shared(token)
    voter = _participant()
    if not voter:
        return jsonify(error="쿠키를 허용해야 고를 수 있습니다."), 403
    try:
        counts = feature_lab.vote(PROJECT_ROOT, lab["id"], voter, request.form.get("choice") or (request.get_json(silent=True) or {}).get("choice"))
    except feature_lab.LabError as e:
        return jsonify(error=str(e)), 400
    return jsonify(votes=counts)


# 검색 등록(예전 Vercel 데모에서 옮김): 도메인을 이 서비스로 넘겨도 구글·네이버 서치콘솔 등록이 끊기지 않게 한다.
# 주소는 DETOUR_SITE_URL(예: https://detour.example)이 있으면 그것을, 없으면 요청 주소를 쓴다.
SITE_NAME = "Detour AI"
SITE_DESCRIPTION = ("같은 웹사이트, 같은 목표. AI가 실제로 찾아간 화면 위에서 사람과 AI의 탐색을 나란히 비교해 보세요. "
                    "내 웹사이트는 AI가 직접 탐색해 사용성 문제 후보를 찾아 드립니다.")  # D-084: 사람 vs AI가 첫 화면
NAVER_SITE_VERIFICATION = "16e03d37426813fca0c094eeda5ead55743a244e"
# 운영 정보(푸터·개인정보 처리방침·이용약관). 사업자 없는 비영리 프로젝트
SITE_OPERATOR = "DETOUR AI 팀"
SITE_CONTACT = "12wonbin1@gmail.com"
POLICY_EFFECTIVE = "2026년 11월 8일"
# 개인정보 처리방침만 따로 시행일을 둔다(D-055 챌린지 반영). 운영 배포 날짜로 PRIVACY_EFFECTIVE를 바꾸고,
# PRIVACY_PREVIOUS에 직전 시행일을 넣으면 처리방침 맨 위에 변경 안내가 보인다(None이면 안내 없음)
PRIVACY_EFFECTIVE = "2026년 11월 25일"  # D-083: 내가 찍은 화면으로 만드는 챌린지(이미지·표시 저장, 승인 뒤 공개), 챌린지 신고(사용자 승인 2026-11-25)
PRIVACY_PREVIOUS = "2026년 11월 24일"


def _site_url() -> str:
    return (os.environ.get("DETOUR_SITE_URL") or request.url_root).rstrip("/")


@app.context_processor
def _seo_context():
    # canonical_url: 검색 대표 주소(SEO-01). 검색어·쪽 번호(?q=, ?page=)는 같은 페이지로 본다
    return {"site_name": SITE_NAME, "site_description": SITE_DESCRIPTION, "site_url": _site_url(),
            "naver_site_verification": NAVER_SITE_VERIFICATION,
            "site_operator": SITE_OPERATOR, "site_contact": SITE_CONTACT,
            "canonical_url": _site_url() + request.path}


# 광고·검색 노출 규칙(D-072, 애드센스 '가치가 별로 없는 콘텐츠' 대응).
# 광고는 읽을 내용이 있는 화면에만 싣는다. 검색에는 공개 안내·글·사이트 기록만 내보내고, 로그인·내 작업 같은 앱 화면은 뺀다.
# 화면이 내용 없이 열리면(공개 기록·관련 글이 없는 사이트, 오류) 라우트가 g.thin_page를 켜서 광고를 빼고 검색에서도 뺀다.
# g.no_ads는 검색에는 두되 광고만 뺀다(공개 진단이 아직 없는 사이트 탐색 목록).
AD_ENDPOINTS = frozenset({"index", "community_page", "community_post", "explore_page", "explore_site", "about_page"})
INDEX_ENDPOINTS = AD_ENDPOINTS | {"contact_page", "privacy_page", "terms_page", "challenges_page"}


@app.context_processor
def _page_policy():
    endpoint = request.endpoint or ""
    thin = bool(g.get("thin_page"))
    indexed = endpoint in INDEX_ENDPOINTS or bool(g.get("index_ok"))  # index_ok: 운영팀 데모 챌린지 소개(D-094, 광고는 없음)
    return {"show_ads": endpoint in AD_ENDPOINTS and not thin and not g.get("no_ads"),
            "noindex": not indexed or thin,
            "titled_page": indexed}


@app.route("/about")
def about_page():
    """서비스 소개(D-072): 누가, 왜, 어떻게 만들고 기록하는지. 운영 정보는 푸터·처리방침과 같은 값을 쓴다."""
    try:
        posts = community_hub.public_posts(PROJECT_ROOT)
    except Exception:  # noqa: BLE001
        app.logger.exception("소개: 커뮤니티 글을 읽지 못함")
        posts = []
    cases = [p for p in posts if p["kind"] == "case"][:6]
    return render_template("about.html", cases=cases, post_total=len(posts))


@app.route("/privacy")
def privacy_page():
    return render_template("privacy.html", effective=PRIVACY_EFFECTIVE, previous=PRIVACY_PREVIOUS, auth_on=access.enabled())


@app.route("/contact")
def contact_page():
    """문의: mailto는 메일 앱이 없는 PC에서 아무 반응이 없어, 주소 복사·웹메일로 쓰기를 함께 둔다."""
    return render_template("contact.html")


@app.route("/terms")
def terms_page():
    return render_template("terms.html", effective=POLICY_EFFECTIVE, auth_on=access.enabled())


@app.route("/robots.txt")
def robots_txt():
    body = f"User-Agent: *\nAllow: /\n\nSitemap: {_site_url()}/sitemap.xml\n"
    return app.response_class(body, mimetype="text/plain")


@app.route("/ads.txt")
def ads_txt():
    """Google AdSense 판매자 확인(광고 게재자 ID)."""
    return app.response_class("google.com, pub-7484055882614428, DIRECT, f08c47fec0942fa0\n", mimetype="text/plain")


# 로그인 없이 열리는 고정 페이지(SEO-01). /sites는 로그인 전용이라 넣지 않는다(검색엔진은 404를 받는다)
SITEMAP_STATIC = (("/", "1.0"), ("/explore", "0.8"), ("/community", "0.8"), ("/about", "0.5"), ("/contact", "0.3"), ("/privacy", "0.2"),
                  ("/terms", "0.2"))
RSS_LIMIT = 20


@app.route("/sitemap.xml")
def sitemap_xml():
    """고정 페이지 + 공개·게시된 커뮤니티 글 + 공개 진단이 있는 사이트 기록(SEO-01, D-054).
    공개되지 않은 글·진단은 넣지 않는다. 커뮤니티 저장소를 못 읽으면 고정 페이지만 낸다(사이트맵이 통째로 실패하지 않게)."""
    from xml.sax.saxutils import escape
    base = _site_url()
    entries = [(p, None, pr) for p, pr in SITEMAP_STATIC]
    try:
        entries += [(url_for("community_post", slug=p["slug"]), p["updated_at"] or p["published_at"], "0.7")
                    for p in community_hub.public_posts(PROJECT_ROOT)]
        sites = community_hub.public_sites(PROJECT_ROOT)
        site_keys = [x["key"] for x in sites]
        entries += [(url_for("explore_site", host=x["key"]), x["latest_published"] or None, "0.6") for x in sites]
        # 공개 진단은 없어도 이 사이트를 다룬 글이 있으면 사이트 기록 화면에 읽을 내용이 있다(D-072)
        for p in community_hub.public_posts(PROJECT_ROOT):
            k = community_hub.site_key(p["related"].get("site") or "")
            if k and k not in site_keys and community_hub.explore_site(PROJECT_ROOT, k):
                site_keys.append(k)
                entries.append((url_for("explore_site", host=k), p["updated_at"] or p["published_at"], "0.6"))
        # 운영팀 정밀 진단(사람이 도착 화면을 확인한 과제)이 있는 사이트도 읽을 내용이 있다(D-077)
        from . import ops_diagnoses
        for k, rec in ops_diagnoses.load_all().items():
            if rec.get("tasks") and k not in site_keys and community_hub.explore_site(PROJECT_ROOT, k):
                site_keys.append(k)
                entries.append((url_for("explore_site", host=k), rec.get("run_date") or None, "0.6"))
    except Exception:  # noqa: BLE001
        app.logger.exception("사이트맵: 커뮤니티 저장소를 읽지 못해 고정 페이지만 냄")
    try:  # 운영팀 데모 챌린지 소개(D-094): 코드와 함께 배포된 기록이라 늘 읽을 내용이 있다
        entries += [(url_for("challenge_intro", cid="ch_demo_" + d["slug"]), None, "0.6") for d in challenge.demo_seeds()]
    except Exception:  # noqa: BLE001
        app.logger.exception("사이트맵: 데모 챌린지를 읽지 못함")
    urls = "".join(f"<url><loc>{escape(base + path)}</loc>" + (f"<lastmod>{escape(mod)}</lastmod>" if mod else "")
                   + f"<priority>{pr}</priority></url>" for path, mod, pr in entries)
    body = ('<?xml version="1.0" encoding="UTF-8"?>\n'
            f'<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">{urls}</urlset>\n')
    return app.response_class(body, mimetype="application/xml")


@app.route("/rss.xml")
def rss_xml():
    """최근 공개·게시된 커뮤니티 글(SEO-01, D-054). 네이버는 RSS로 새 글을 수집한다. 글이 없거나 못 읽으면 서비스 소개 한 건."""
    from datetime import datetime, timezone
    from email.utils import format_datetime
    from xml.sax.saxutils import escape
    base = _site_url()

    def rfc822(iso: str | None) -> str:
        try:
            return format_datetime(datetime.fromisoformat(iso).astimezone(timezone.utc), usegmt=True)
        except (TypeError, ValueError):
            return format_datetime(datetime(2026, 10, 25, 15, 0, tzinfo=timezone.utc), usegmt=True)

    items = []
    try:
        for p in community_hub.public_posts(PROJECT_ROOT, RSS_LIMIT):
            link = escape(base + url_for("community_post", slug=p["slug"]))
            items.append(f"""    <item>
      <title>{escape(p["title"])}</title>
      <link>{link}</link>
      <guid isPermaLink="true">{link}</guid>
      <category>{escape(p["kind_text"])}</category>
      <description>{escape(p["summary"] or p["body"][:200])}</description>
      <pubDate>{rfc822(p["published_at"] or p["updated_at"])}</pubDate>
    </item>""")
    except Exception:  # noqa: BLE001
        app.logger.exception("RSS: 커뮤니티 저장소를 읽지 못해 소개 항목만 냄")
    if not items:
        items.append(f"""    <item>
      <title>{escape("Detour AI - AI 기반 UX 마찰 분석")}</title>
      <link>{escape(base)}</link>
      <guid>{escape(base)}</guid>
      <description>{escape(SITE_DESCRIPTION)}</description>
      <pubDate>{rfc822(None)}</pubDate>
    </item>""")
    now = format_datetime(datetime.now(timezone.utc), usegmt=True)
    nl = "\n"
    body = f"""<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0" xmlns:atom="http://www.w3.org/2005/Atom">
  <channel>
    <title>{escape(SITE_NAME)}</title>
    <link>{escape(base)}</link>
    <description>{escape(SITE_DESCRIPTION)}</description>
    <language>ko</language>
    <lastBuildDate>{now}</lastBuildDate>
    <atom:link href="{escape(base)}/rss.xml" rel="self" type="application/rss+xml" />
{nl.join(items)}
  </channel>
</rss>
"""
    return app.response_class(body, mimetype="application/rss+xml")


@app.route("/healthz")
def healthz():
    """상태 확인(로드 밸런서·모니터링용). 데이터 내용은 돌려주지 않는다."""
    try:
        conn = platform_db.connect(PROJECT_ROOT)
        try:
            version = platform_db.schema_version(conn)
        finally:
            conn.close()
    except Exception:  # noqa: BLE001 — DB를 못 열면 503
        return jsonify({"status": "error"}), 503
    return jsonify({"status": "ok", "schema": version})


def main():
    try:
        access.ensure_secret(app)
    except RuntimeError as e:  # 로그인 모드는 서명 키 없이 시작하지 않는다(AC-10)
        raise SystemExit(str(e)) from e
    app.run(host="127.0.0.1", port=5000, debug=False)


if __name__ == "__main__":
    main()
