"""Path Executor v0.1: 선택된 Task Candidate 하나를 목표로 실제 브라우저를 한
Step씩 조작하며 이동하고, 그 과정을 재현 가능한 로그로 저장한다.

흐름: Task Candidate 로드 -> 브라우저 실행 -> (현재 페이지 관찰 -> Gemini에게
다음 행동 요청 -> click 수행) 반복 -> 목표 달성 여부 판단 -> Path 저장.

observer.py, task_discovery.py, task_discovery_open.py는 이 모듈에서 import하지
않는다(evidence.json 스키마도 읽지 않는다 — task_candidates JSON만 읽는다).
Observer의 E-xxxx element_id는 evidence.json(정적 관찰 시점)의 ID이지 지금 이
브라우저 세션의 live DOM 핸들이 아니므로, 여기서는 매 Step마다 현재 live DOM을
다시 관찰해서 이 Step에서만 유효한 element_id를 새로 부여한다(임시
data-* 속성으로 실제 DOM 노드와 1:1로 연결 — 서버 데이터나 HTML 원본은
바꾸지 않고, 이 Playwright 페이지 세션 안에서만 존재한다).

Human Reference는 이 모듈의 어떤 함수에서도 읽지 않는다.

v0.1.1 추가(기존 필드는 그대로 두고 additive로만 확장):
- SYSTEM_PROMPT가 "클릭 후보를 고르기 전에 지금 화면이 이미 목표 달성 상태인지
  먼저 판단하라"는 순서를 명시한다(별도 API 호출을 추가하지 않고 기존 단일
  structured decision 안에서 처리한다).
- click 전후 실제 브라우저 상태(URL/Title/클릭 가능 요소 fingerprint)를 비교해
  "Gemini가 click을 선택했다"는 사실과 "실제로 뭔가 바뀌었다"는 사실을 분리하고,
  그 결과(action_effect 등)를 다음 Step의 프롬프트에 그대로 넘긴다.
- 각 Step의 관찰/LLM 호출/클릭/정착 대기/스크린숏/결과확인 소요 시간을
  perf_counter()로 측정해 path_result.json에 남긴다.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import signal
import subprocess
import sys
import threading
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import TimeoutError as PlaywrightTimeoutError
from playwright.sync_api import sync_playwright

from . import browser_safety, screen_privacy
from .llm_client import DEFAULT_MODEL, LLMBudgetError, LLMClientError, LLMDeadlineError, call_llm_structured_json
from .path_executor_prompts import NAV_PROMPT, SYSTEM_PROMPT, build_step_user_prompt

# ---------------------------------------------------------------------------
# 상수
# ---------------------------------------------------------------------------

VIEWPORT_WIDTH = 1280
VIEWPORT_HEIGHT = 800

NAVIGATION_TIMEOUT_MS = 30_000
RENDER_SETTLE_MS = 1_000
# 첫 관찰·페이지 이동 뒤: 누를 수 있는 요소 수가 멈출 때까지 기다린다(D-064). 실사용 네이버(2026-11-17)에서
# domcontentloaded + 1초 뒤 첫 관찰이 검색창만 보이는 빈 화면이라 에이전트가 요소 2~3개만 보고 결정했다.
START_LOAD_WAIT_MS = 10_000
RENDER_STABLE_MAX_MS = 4_000
RENDER_STABLE_POLL_MS = 300
CLICK_TIMEOUT_MS = 10_000

MAX_STEPS = 8
# 실행 하나의 전체 시간 예산(초). 각 Step 시작 시 검사한다 — 사이트가 느리거나
# LLM 응답이 늦어도 실행이 무한정 늘어지지 않게 한다.
MAX_RUN_SECONDS = int(os.environ.get("DETOUR_MAX_RUN_SECONDS") or 300)
# 감시 타이머(D-080): 위 예산은 단계 시작 때만 검사해서, 한 단계 안에서 브라우저가 응답하지 않으면 끝없이 기다렸다
# (운영 점검 2026-11-23 NHIS: 1단계 결정 뒤 15분 동안 기록 없이 멈춤). 한 단계가 STEP_HARD_SECONDS, 실행 전체가
# 예산 + RUN_HARD_GRACE_SECONDS를 넘으면 브라우저 드라이버를 끝내 멈춘 호출을 풀고 '실행 시간 초과'로 기록한다.
STEP_HARD_SECONDS = int(os.environ.get("DETOUR_STEP_HARD_SECONDS") or 150)
RUN_HARD_GRACE_SECONDS = 60
MAX_DECISION_RETRIES = 2
RETRY_BACKOFF_SECONDS = 2

VALID_ACTIONS = ("click", "finish_success", "finish_failure")
# 탐색 행동 확장(UXA-04, Phase 6, D-102). 기능 플래그 DETOUR_DIAGNOSIS_NAV(기본 꺼짐)일 때만 쓴다. 모두 읽기 전용이다:
# 스크롤은 창 안에서 움직이기만 하고, 뒤로 가기는 브라우저 기록을 따라가며 네트워크 가드·주소 정책을 그대로 거친다.
NAV_ACTIONS = ("scroll_down", "scroll_up", "go_back", "close_popup")  # close_popup: D-106
SCROLL_FRACTION = 0.8          # 한 번에 창 높이의 80%
SCROLL_FREE = 4                # step_mode='separate'일 때 단계 수에 세지 않는 스크롤 횟수(전체 결정 수 상한 = max_steps + 4)
RECENT_WINDOW = 4              # 같은 (주소, 행동, 요소)가 이 단계 안에 다시 나오면 반복으로 본다
POPUP_FREE = 2                 # D-106: 팝업을 실제로 닫은 행동은 이만큼까지 단계 수에 세지 않는다(전체 결정 수 상한 = max_steps + 2)


def nav_enabled() -> bool:
    """D-103부터 기본 켜짐, 환경 변수 DETOUR_DIAGNOSIS_NAV=0으로 끈다."""
    return screen_privacy.flag_on("DETOUR_DIAGNOSIS_NAV")


def nav_step_mode() -> str:
    """스크롤을 단계로 세는 방식: shared(클릭과 같은 단계, 기본) | separate(스크롤 4회까지 따로)."""
    return "separate" if os.environ.get("DETOUR_DIAGNOSIS_STEP_MODE", "").strip().lower() == "separate" else "shared"


EVIDENCE_SCHEMA = {"type": "array", "items": {"type": "object", "properties": {
    "target": {"type": "string"}, "kind": {"type": "string", "enum": ["list", "fact"]},
    "quotes": {"type": "array", "items": {"type": "string"}}}, "required": ["target", "kind", "quotes"]}}
FINISH_HOLD_LIMIT = 2          # 근거 부족으로 완료를 보류한 횟수가 이만큼이면 '미충족'으로 끝낸다(기존 단계·시간 한도 안)
ZERO_FINISH_REASON = ("아직 아무것도 누르거나 넘겨 보지 않고(클릭 0번) 완료를 선언했습니다. 첫 화면 글자만으로 끝내지 말고 관련 메뉴나 "
                      "영역을 한 번 확인하세요. 시작 페이지의 문구가 정말 근거라면 다시 완료를 선언해도 됩니다")


def decision_schema(actions) -> dict:
    """탐색 확장(D-102) 결정 스키마. D-104: 완료를 선언할 때 확인한 대상별 화면 문구(evidence)를 함께 받는다."""
    return {**STEP_DECISION_SCHEMA,
            "properties": {**STEP_DECISION_SCHEMA["properties"], "action": {"type": "string", "enum": list(actions)},
                           "evidence": EVIDENCE_SCHEMA},
            "required": STEP_DECISION_SCHEMA["required"] + ["evidence"]}


def _norm_text(s) -> str:
    return re.sub(r"\s+", "", str(s or "")).lower()


def check_finish_evidence(decision: dict, observation: dict, title: str = "") -> tuple:
    """완료 선언의 근거를 화면 기록과 대조한다(D-104). 돌려주는 값: (통과 여부, 보류 이유 목록, 대상별 기록).
    - 인용은 이번 단계에 관찰한 글자(요소 이름·본문 블록·제목)에 있어야 한다. 화면 안인지 스크롤해야 보이는지도 남긴다.
    - list(목록을 찾아보는 과제): 메뉴·탭·페이지 안 이동 링크·제목이 아닌 항목 문구가 2개 이상 있어야 한다.
    - fact(정보를 확인하는 과제): 메뉴·탭 이름이나 짧은 제목이 아닌 10자 이상 구체 문구가 하나 있으면 된다.
    클릭 수·스크롤 여부는 조건이 아니다. 사이트별 문구는 쓰지 않는다."""
    elements = observation.get("elements") or []
    content = observation.get("content") or []
    headings = observation.get("headings") or []
    nav_labels = {_norm_text(e.get("text") or e.get("aria_label")) for e in elements if e.get("nav_like")}
    heading_texts = {_norm_text(h) for h in headings} | {_norm_text(c["text"]) for c in content if c.get("heading")}
    pool = []  # (정규화 글자, 화면 안 여부)
    for e in elements:
        for v in (e.get("text"), e.get("aria_label"), e.get("name_hint")):
            if v:
                pool.append((_norm_text(v), bool(e.get("in_viewport"))))
    pool += [(_norm_text(c["text"]), bool(c.get("in_viewport"))) for c in content]
    pool += [(_norm_text(h), True) for h in headings] + [(_norm_text(title), True)]
    items = [i for i in (decision.get("evidence") or []) if isinstance(i, dict)]
    problems, record = [], []
    if not items:
        return False, ["완료 근거(확인한 대상과 화면 문구)를 적지 않았습니다"], []
    for it in items:
        target, kind = str(it.get("target") or "").strip()[:60] or "대상", it.get("kind")
        quotes = [str(q).strip() for q in it.get("quotes") or [] if str(q).strip()]
        found = []
        for q in dict.fromkeys(quotes):
            nq = _norm_text(q)
            hits = [vis for txt, vis in pool if nq and len(nq) >= 2 and nq in txt]
            if not hits:
                problems.append(f"'{q[:40]}'는 이번 화면 기록에 없습니다")
                continue
            label = nq in nav_labels or (nq in heading_texts and (kind == "list" or len(nq) <= 15))
            found.append({"quote": q[:100], "visible_now": any(hits), "label_only": label})
        content_q = [f for f in found if not f["label_only"]]
        if kind == "list":
            ok = len({_norm_text(f["quote"]) for f in content_q}) >= 2
            if not ok:
                problems.append(f"'{target}': 메뉴·탭·제목 이름이 아닌 실제 항목 문구(예: 항목 이름) 2개 이상이 필요합니다")
        else:
            ok = any(len(_norm_text(f["quote"])) >= 10 for f in content_q)
            if not ok:
                problems.append(f"'{target}': 메뉴·제목 이름이 아닌 구체적인 내용 문구가 필요합니다")
        record.append({"target": target, "kind": kind if kind in ("list", "fact") else "fact", "ok": ok, "quotes": found})
    return not problems and all(r["ok"] for r in record), problems, record

# 실제 DOM 요소와 이번 Step의 element_id를 1:1로 연결하기 위한 임시 속성 이름.
# 매 Step 관찰 시작 시 이전 값은 지우고 새로 부여한다 — 서버로 전송되지 않고
# 이 브라우저 세션의 메모리상 DOM에만 존재한다.
PE_ID_ATTR = "data-pe-step-id"

STEP_DECISION_SCHEMA = {
    "type": "object",
    "properties": {
        "action": {"type": "string", "enum": list(VALID_ACTIONS)},
        "element_id": {"type": ["string", "null"]},
        "reason": {"type": "string"},
    },
    "required": ["action", "element_id", "reason"],
}


class PathExecutorError(Exception):
    """사용자에게 그대로 보여줄, 예상된 실행 실패."""


# ---------------------------------------------------------------------------
# Task Candidate 로드
# ---------------------------------------------------------------------------


def load_task_candidate(project_root: Path, run_id: str, method: str, task_id: str) -> dict:
    """data/task_candidates/<run_id>/{constrained,open}_v0.1.json에서 task_id
    하나를 찾아 Path Executor가 필요로 하는 최소 정보만 반환한다."""
    if method not in ("constrained", "open"):
        raise PathExecutorError(
            f"지원하지 않는 method입니다: {method!r} (constrained 또는 open만 허용)"
        )

    filename = "constrained_v0.1.json" if method == "constrained" else "open_v0.1.json"
    path = project_root / "data" / "task_candidates" / run_id / filename
    if not path.exists():
        raise PathExecutorError(f"Task Candidate 파일을 찾을 수 없습니다: {path}")

    with open(path, "r", encoding="utf-8") as f:
        data = json.load(f)

    candidates = data.get("task_candidates", [])
    match = next((c for c in candidates if c.get("task_id") == task_id), None)
    if match is None:
        available = [c.get("task_id") for c in candidates]
        raise PathExecutorError(
            f"task_id {task_id!r}를 {path}에서 찾을 수 없습니다. "
            f"이 파일에 존재하는 task_id: {available}"
        )

    start_url = data.get("page", {}).get("url")
    if not start_url:
        raise PathExecutorError(f"{path}에 page.url이 없습니다.")

    return {
        "task_method": method,
        "task_id": task_id,
        "task": match["task"],
        "start_url": start_url,
        "source_observation_run_id": data.get("run_id", run_id),
    }


# ---------------------------------------------------------------------------
# Step 단위 live DOM 관찰 (+ 임시 element_id 부여)
# ---------------------------------------------------------------------------

_STEP_OBSERVE_JS = r"""
() => {
  const ATTR = "__PE_ID_ATTR__";

  function collapseText(s) {
    return (s || '').replace(/\s+/g, ' ').trim();
  }

  function isVisible(el) {
    const style = window.getComputedStyle(el);
    if (style.display === 'none') return false;
    if (style.visibility === 'hidden' || style.visibility === 'collapse') return false;
    if (parseFloat(style.opacity) === 0) return false;
    const rect = el.getBoundingClientRect();
    if (rect.width <= 0 || rect.height <= 0) return false;
    return true;
  }

  function inViewport(rect) {
    if (rect.width <= 0 || rect.height <= 0) return false;
    return rect.right > 0 && rect.bottom > 0 &&
           rect.left < window.innerWidth && rect.top < window.innerHeight;
  }

  // 닿을 수 있는 요소인가(D-081): 마우스를 올려야 펼쳐지는 메뉴는 보통 문서 밖 좌표(예: y=-29798)로 밀어 두거나
  // 높이 0인 상자(overflow:hidden) 안에 접어 둔다. 스타일로는 '보임'이지만 누를 수 없어 클릭이 시간 초과로 끝난다.
  // 스크롤로 닿지 않는 위치(문서 위·왼쪽 밖, 문서 오른쪽 끝 밖)와, overflow가 hidden·clip인 조상 상자 밖으로 잘린 요소는 뺀다.
  // overflow:auto·scroll 상자는 스크롤해서 닿을 수 있으므로 빼지 않는다.
  function reachable(el, rect) {
    const de = document.documentElement;
    const top = rect.top + window.scrollY, left = rect.left + window.scrollX;
    if (top + rect.height <= 0 || left + rect.width <= 0) return false;
    if (left >= Math.max(de.scrollWidth, window.innerWidth)) return false;
    for (let p = el.parentElement; p && p !== document.body && p !== de; p = p.parentElement) {
      const s = window.getComputedStyle(p);
      const clipX = s.overflowX === 'hidden' || s.overflowX === 'clip';
      const clipY = s.overflowY === 'hidden' || s.overflowY === 'clip';
      if (!clipX && !clipY) continue;
      const r = p.getBoundingClientRect();
      if (clipY && (rect.bottom <= r.top + 1 || rect.top >= r.bottom - 1)) return false;
      if (clipX && (rect.right <= r.left + 1 || rect.left >= r.right - 1)) return false;
    }
    return true;
  }

  function estimateRole(tag, inputType, explicitRole) {
    if (explicitRole) return explicitRole;
    if (tag === 'a') return 'link';
    if (tag === 'button') return 'button';
    if (tag === 'select') return 'combobox';
    if (tag === 'textarea') return 'textbox';
    if (tag === 'input') {
      const map = {
        button: 'button', submit: 'button', reset: 'button', image: 'button',
        checkbox: 'checkbox', radio: 'radio', range: 'slider',
        search: 'searchbox', number: 'spinbutton',
      };
      return map[inputType || 'text'] || 'textbox';
    }
    return tag;
  }

  // D-106: 아이콘만 있는 닫기 버튼의 이름 후보(클래스 이름·svg 제목). '×' 한 글자도 닫기로 읽는다.
  const CLOSE_CLASS_RE = /(^|[\s_-])(close|closer|btn[-_]?close|ico[-_]?close|icon[-_]?close|dismiss|x[-_]?btn|btn[-_]?x)([\s_-]|$)|닫기/i;
  const X_TEXT_RE = /^[×✕✖╳xX]$/;
  function classOf(n) {
    return (n && n.getAttribute && n.getAttribute('class')) || '';
  }
  function closeHint(el) {
    const t = el.querySelector && el.querySelector('svg title');
    if (t && collapseText(t.textContent)) return collapseText(t.textContent).slice(0, 40);
    if (CLOSE_CLASS_RE.test(classOf(el) + ' ' + classOf(el.firstElementChild))) return '닫기(아이콘)';
    return null;
  }
  function controlLabel(el) {
    const l = (el.labels && el.labels[0]) || el.closest('label');
    return l ? (collapseText(l.innerText).slice(0, 80) || null) : null;
  }

  // 이전 Step에서 남아있을 수 있는 임시 속성을 지운다(같은 페이지를 다시
  // 관찰할 때 element_id가 이전 Step과 겹치지 않게 하기 위함).
  document.querySelectorAll('[' + ATTR + ']').forEach((el) => el.removeAttribute(ATTR));

  const nodes = Array.from(document.querySelectorAll('a, button, input, select, textarea'));
  const elements = [];
  const elNodes = [];  // elements와 같은 순서의 실제 노드(팝업 안·가려짐 판단용)
  const nameless = []; // D-106: 이름 없는 링크·버튼(팝업 안에 있으면 아이콘 닫기 버튼일 수 있어 따로 둔다)
  let counter = 0;

  for (const el of nodes) {
    const tag = el.tagName.toLowerCase();
    const inputType = tag === 'input' ? (el.getAttribute('type') || 'text').toLowerCase() : null;

    // v0.1 안전 범위: 로그인/개인정보 입력으로 이어질 수 있는 입력 요소는
    // 애초에 관찰 대상(클릭 후보)에서 제외한다.
    if (tag === 'input' && ['password', 'hidden', 'email', 'tel'].includes(inputType)) {
      continue;
    }

    const disabled = !!el.disabled || el.getAttribute('aria-disabled') === 'true';
    if (disabled) continue;
    if (!isVisible(el)) continue;
    if (!reachable(el, el.getBoundingClientRect())) continue;  // 숨은 메뉴 안 링크(D-081)

    let text = '';
    if (tag === 'a' || tag === 'button' || tag === 'select') {
      text = collapseText(el.innerText);
    }
    const ariaLabel = el.getAttribute('aria-label');
    // 보이는 글자가 없을 때 이름의 다른 출처(D-064): 안의 이미지 alt, title 속성, 입력칸 placeholder.
    // '이름 없는 요소'로 잘못 보고하지 않고, 에이전트도 무엇인지 알 수 있게 한다.
    let nameHint = null;
    if (!text && !ariaLabel) {
      const img = (tag === 'a' || tag === 'button') ? el.querySelector('img[alt]') : null;
      nameHint = collapseText((img && img.getAttribute('alt')) || el.getAttribute('title') || '') || null;
      if (!nameHint && (tag === 'a' || tag === 'button')) nameHint = closeHint(el);  // D-106
      if (!nameHint && tag === 'input' && ['checkbox', 'radio'].includes(inputType)) nameHint = controlLabel(el);
    } else if (text && !ariaLabel && X_TEXT_RE.test(text)) {
      nameHint = '닫기(× 표시)';
    }
    const placeholder = (tag === 'input' || tag === 'textarea') ? (collapseText(el.getAttribute('placeholder') || '') || null) : null;

    if ((tag === 'a' || tag === 'button') && !text && !ariaLabel && !nameHint) {
      nameless.push(el);
      continue; // 이름 없는 링크/버튼은 판단할 근거가 없다(팝업 안이면 아래에서 아이콘 버튼으로 다시 본다)
    }

    const rect = el.getBoundingClientRect();
    let href = null;
    if (tag === 'a') {
      href = el.href || null;
    }

    // Action Gateway용 사실: 이 요소를 누르면 폼이 제출되는가, 그 폼의 method는 무엇인가.
    const form = el.form || el.closest('form');
    let isSubmit = false;
    if (tag === 'button') {
      isSubmit = !!form && (el.getAttribute('type') || 'submit').toLowerCase() === 'submit';
    } else if (tag === 'input') {
      isSubmit = !!form && ['submit', 'image'].includes(inputType);
    }
    const formMethod = form ? (form.getAttribute('method') || 'get').toLowerCase() : null;

    counter += 1;
    const elementId = 'E-' + String(counter).padStart(4, '0');
    el.setAttribute(ATTR, elementId);

    // D-104: 메뉴·탭·페이지 안 이동 링크인지(완료 근거로 이름만 인용하는 것을 막을 때 쓴다)
    const roleAttr = (el.getAttribute('role') || '').toLowerCase();
    const hrefAttr = tag === 'a' ? (el.getAttribute('href') || '').trim().toLowerCase() : '';
    const navLike = !!el.closest('nav, header, [role=navigation], [role=tablist], [role=menubar], [role=menu]')
      || ['tab', 'menuitem'].includes(roleAttr) || hrefAttr.startsWith('javascript:') || (hrefAttr.startsWith('#') && hrefAttr.length <= 40);

    elNodes.push(el);
    elements.push({
      element_id: elementId,
      tag: tag,
      nav_like: navLike,
      role: estimateRole(tag, inputType, el.getAttribute('role')),
      text: text,
      aria_label: ariaLabel,
      name_hint: nameHint,
      placeholder: placeholder,
      href: href,
      visible: true,
      in_viewport: inViewport(rect),
      bounding_box: { x: rect.x, y: rect.y, width: rect.width, height: rect.height },
      is_submit: isSubmit,
      form_method: formMethod,
    });
  }

  // D-106: a·button이 아닌데 누를 수 있는 요소(역할 지정·onclick·손가락 커서인 div·span·img 등). 기존 요소 번호가 바뀌지 않게 뒤에 붙인다.
  // 링크·버튼 안의 조각, 링크·버튼을 담은 큰 틀, 화면 절반 이상인 틀, 긴 글 묶음은 빼고, 최대 80개.
  const NATIVE_SEL = 'a, button, input, select, textarea';
  const taken = new Set(elNodes);
  const extraNodes = [];
  const queued = new Set();
  const consider = (el) => { if (!queued.has(el) && !taken.has(el)) { queued.add(el); extraNodes.push(el); } };
  document.querySelectorAll('[role=button], [role=tab], [role=menuitem], [role=link], [role=checkbox], [role=switch], [role=option], [onclick], summary').forEach(consider);
  const pointerScan = document.querySelectorAll('div, span, li, img, i, svg, em, strong, p, dt, dd, figure');
  for (let i = 0; i < pointerScan.length && i < 6000; i++) {
    const el = pointerScan[i];
    if (queued.has(el) || taken.has(el)) continue;
    let cs;
    try { cs = window.getComputedStyle(el); } catch (e) { continue; }
    if (cs.cursor !== 'pointer') continue;
    const par = el.parentElement;
    if (par && window.getComputedStyle(par).cursor === 'pointer') continue;  // 커서는 물려받는다: 가장 바깥 요소 하나만
    consider(el);
  }
  const viewArea = window.innerWidth * window.innerHeight;
  let extraCount = 0;
  for (const el of extraNodes) {
    if (extraCount >= 80) break;
    if (el.closest(NATIVE_SEL) || el.querySelector(NATIVE_SEL)) continue;
    if (el.getAttribute('aria-disabled') === 'true' || !isVisible(el)) continue;
    const rect = el.getBoundingClientRect();
    if (rect.width * rect.height > viewArea * 0.5) continue;
    if (!reachable(el, rect)) continue;
    const tag = el.tagName.toLowerCase();
    const text = (tag === 'img' || tag === 'svg') ? '' : collapseText(el.innerText);
    if (text.length > 40 || /[\w.-]+=[\w,.-]+/.test(text)) continue;  // D-109: 버튼 이름은 짧다. 코드 조각이 든 큰 틀은 버튼이 아니다
    const ariaLabel = el.getAttribute('aria-label');
    let nameHint = null;
    if (!text && !ariaLabel) {
      const img = tag === 'img' ? el : el.querySelector('img[alt]');
      nameHint = collapseText((img && img.getAttribute('alt')) || el.getAttribute('title') || '') || closeHint(el);
    } else if (text && !ariaLabel && X_TEXT_RE.test(text)) {
      nameHint = '닫기(× 표시)';
    }
    if (!text && !ariaLabel && !nameHint) continue;
    counter += 1;
    extraCount += 1;
    const elementId = 'E-' + String(counter).padStart(4, '0');
    el.setAttribute(ATTR, elementId);
    const roleAttr = (el.getAttribute('role') || '').toLowerCase();
    elNodes.push(el);
    elements.push({
      element_id: elementId,
      tag: tag,
      nav_like: !!el.closest('nav, header, [role=navigation], [role=tablist], [role=menubar], [role=menu]') || ['tab', 'menuitem'].includes(roleAttr),
      role: roleAttr || 'button',
      text: text,
      aria_label: ariaLabel,
      name_hint: nameHint,
      placeholder: null,
      href: null,
      visible: true,
      in_viewport: inViewport(rect),
      bounding_box: { x: rect.x, y: rect.y, width: rect.width, height: rect.height },
      is_submit: false,
      form_method: null,
      scripted: true,
    });
  }

  // 최소 content evidence: 화면에 보이는 h1~h3 텍스트 몇 개만 참고용으로 수집한다
  // (본문 전체 재구축이 아니라, 지금 어떤 페이지에 있는지 가늠하기 위한 힌트).
  const headingNodes = Array.from(document.querySelectorAll('h1, h2, h3'));
  const headings = [];
  for (const h of headingNodes) {
    if (headings.length >= 8) break;
    if (!isVisible(h)) continue;
    const t = collapseText(h.innerText);
    if (t) headings.push(t.slice(0, 120));
  }

  // D-104: 본문 글자 블록. 글자를 직접 가진 요소의 글자(최대 100자), 지금 화면 안(in_viewport)인지 함께 남긴다.
  // 화면 안 블록을 먼저(최대 80개), 그다음 스크롤해야 보이는 블록(최대 60개). 입력칸 값은 읽지 않는다.
  const content = [];
  const seenText = new Set();
  const inView = [], below = [];
  const walker = document.createTreeWalker(document.body || document.documentElement, NodeFilter.SHOW_TEXT);
  for (let n = walker.nextNode(), k = 0; n && k < 20000; n = walker.nextNode(), k++) {
    if (n.textContent.replace(/\s+/g, '').length < 2) continue;
    const el = n.parentElement;
    if (!el) continue;
    const t0 = el.tagName.toLowerCase();
    if (['script', 'style', 'noscript', 'textarea', 'select', 'option', 'input'].includes(t0)) continue;
    if (!isVisible(el)) continue;
    const t = collapseText(el.innerText || n.textContent).slice(0, 100);
    if (t.length < 2 || seenText.has(t)) continue;
    seenText.add(t);
    const r = el.getBoundingClientRect();
    const item = { text: t, in_viewport: inViewport(r), heading: /^h[1-6]$/.test(t0) };
    (item.in_viewport ? inView : below).push(item);
    if (inView.length >= 80 && below.length >= 60) break;
  }
  content.push(...inView.slice(0, 80), ...below.slice(0, 60));
  // 자동화 차단 화면 감지용 본문 앞부분(D-064). 기록·프롬프트에는 넣지 않는다.
  const textHead = collapseText(document.body ? (document.body.innerText || '').slice(0, 2000) : '');

  // D-106: 화면을 덮은 팝업(레이어) 찾기. 대화상자 역할이 있거나, 고정 위치(position: fixed)로 화면의 12% 이상을 덮는 층 중
  // 누를 수 있는 요소를 가진 가장 작은 층. 고정 머리말·옆 메뉴·페이지 전체를 감싼 틀은 팝업으로 보지 않는다.
  const vw = window.innerWidth, vh = window.innerHeight;
  const visArea = (r) => Math.max(0, Math.min(r.right, vw) - Math.max(r.left, 0)) * Math.max(0, Math.min(r.bottom, vh) - Math.max(r.top, 0));
  const layerSet = new Set();
  document.querySelectorAll('dialog[open], [role=dialog], [role=alertdialog], [aria-modal=true]').forEach((el) => {
    if (isVisible(el) && visArea(el.getBoundingClientRect()) > 0) layerSet.add(el);
  });
  const allNodes = document.body ? document.body.getElementsByTagName('*') : [];
  for (let i = 0; i < allNodes.length && i < 20000; i++) {
    const el = allNodes[i];
    if (el.offsetParent !== null) continue;  // 고정 위치 요소는 offsetParent가 없다(숨은 요소도 없으므로 아래에서 다시 거른다)
    let s;
    try { s = window.getComputedStyle(el); } catch (e) { continue; }
    if (s.position !== 'fixed' || s.display === 'none' || s.visibility === 'hidden' || parseFloat(s.opacity) === 0) continue;
    if (visArea(el.getBoundingClientRect()) >= vw * vh * 0.12) layerSet.add(el);
  }
  // 펼친 메뉴·서랍(D-107): 펼침 상태(aria-expanded=true) 버튼이 연 층, 또는 메뉴 목록을 담은 층은 팝업이 아니다
  const expanded = Array.from(document.querySelectorAll('[aria-expanded="true"]'));
  const openedByToggle = (L) => expanded.some((c) => L.contains(c) || (c.getAttribute('aria-controls') || '').split(/\s+/)
    .some((id) => { const t = id && document.getElementById(id); return !!t && (t === L || L.contains(t) || t.contains(L)); }));
  const menuLike = (L) => !!L.querySelector('nav, [role=navigation], [role=menu], [role=menubar], [role=tree]') || L.matches('nav, [role=navigation], [role=menu]');
  const layers = [];
  for (const L of layerSet) {
    const r = L.getBoundingClientRect();
    if (menuLike(L) || openedByToggle(L)) continue;
    const isDialog = L.matches('dialog, [role=dialog], [role=alertdialog], [aria-modal=true]');
    const inside = elNodes.filter((n) => L.contains(n)).length + nameless.filter((n) => L.contains(n)).length;  // 이름 없는 아이콘 버튼만 있는 팝업도 센다
    if (!isDialog) {
      const tg = L.tagName.toLowerCase();
      if ((tg === 'header' || tg === 'nav' || L.querySelector('nav, [role=navigation]')) && r.top <= 1 && r.height < vh * 0.3) continue;
      if (r.height >= vh * 0.9 && r.width < vw * 0.4 && inside > 0) continue;  // 옆에 붙은 메뉴
      if (inside > Math.max(8, elNodes.length * 0.6)) continue;               // 페이지 전체를 감싼 고정 틀
    }
    layers.push({ el: L, inside: inside, area: visArea(r), dialog: isDialog });
  }
  let popup = null;
  const CLOSE_NAME_RE = /닫기|close|dismiss|×|✕|✖|오늘.{0,8}(보지|열지)|다시\s*보지|그만\s*보기|보지\s*않기|건너뛰기|skip|no thanks/i;
  const backdrop = layers.some((l) => l.inside === 0 && l.area >= vw * vh * 0.6);  // 화면을 어둡게 덮는 바탕
  const hasClose = (L) => elements.some((e, i) => L.contains(elNodes[i])
      && (CLOSE_NAME_RE.test([e.text, e.aria_label, e.name_hint].filter(Boolean).join(' ')) || X_TEXT_RE.test(e.text || '')))
    || nameless.some((n) => {
      if (!L.contains(n)) return false;
      const r = n.getBoundingClientRect(), q = L.getBoundingClientRect();
      return r.top <= q.top + q.height * 0.25 && r.left >= q.left + q.width * 0.6;
    });
  // 대화상자 역할이 없는 고정 층은 어두운 바탕이나 닫기 버튼이 있을 때만 팝업으로 본다(고정된 예약 창·위젯을 팝업으로 오해하지 않게)
  const withControls = layers.filter((l) => l.inside > 0 && (l.dialog || backdrop || hasClose(l.el))).sort((a, b) => a.area - b.area);
  if (withControls.length) {
    const P = withControls[0].el;
    const roots = withControls.map((l) => l.el);
    const inPop = (n) => roots.some((R) => R.contains(n));
    const lb = P.getAttribute('aria-labelledby');
    const lbEl = lb ? document.getElementById(lb) : null;
    let label = P.getAttribute('aria-label') || (lbEl ? collapseText(lbEl.innerText) : '');
    if (/^(dialog|modal|popup|layer|팝업|레이어)$/i.test((label || '').trim())) label = '';  // 뜻 없는 이름은 버리고 제목을 쓴다
    if (!label) {
      const h = P.querySelector('h1, h2, h3, h4, strong, b, p');
      label = collapseText(h ? h.innerText : P.innerText);
    }
    const closeIds = [], okIds = [];
    let covered = 0;
    elements.forEach((e, i) => {
      const n = elNodes[i];
      if (inPop(n)) {
        e.in_popup = true;
        const nm = [e.text, e.aria_label, e.name_hint].filter(Boolean).join(' ');
        if (CLOSE_NAME_RE.test(nm) || X_TEXT_RE.test(e.text || '')) closeIds.push(e.element_id);
        else if (/^(확인|ok|okay|got it)$/i.test((e.text || '').trim())) okIds.push(e.element_id);
      } else if (e.in_viewport) {
        const b = e.bounding_box, cx = b.x + b.width / 2, cy = b.y + b.height / 2;
        if (cx >= 0 && cy >= 0 && cx < vw && cy < vh) {
          const hit = document.elementFromPoint(cx, cy);
          if (hit && hit !== n && !n.contains(hit) && !hit.contains(n)) { e.covered = true; covered += 1; }
        }
      }
    });
    // 팝업 안의 이름 없는 아이콘 버튼: 팝업 오른쪽 위에 있으면 닫기 버튼으로 본다(가장 흔한 X 버튼 자리)
    const pr = P.getBoundingClientRect();
    for (const el of nameless) {
      if (!inPop(el)) continue;
      const r = el.getBoundingClientRect();
      const corner = r.top <= pr.top + pr.height * 0.25 && r.left >= pr.left + pr.width * 0.6;
      counter += 1;
      const elementId = 'E-' + String(counter).padStart(4, '0');
      el.setAttribute(ATTR, elementId);
      const isA = el.tagName === 'A', f = el.form || el.closest('form');
      elNodes.push(el);
      elements.push({
        element_id: elementId, tag: el.tagName.toLowerCase(), nav_like: false, role: isA ? 'link' : 'button',
        text: '', aria_label: null, name_hint: corner ? '이름 없는 아이콘 버튼(팝업 오른쪽 위, 닫기로 보임)' : '이름 없는 아이콘 버튼(팝업 안)',
        placeholder: null, href: isA ? (el.href || null) : null, visible: true, in_viewport: inViewport(r),
        bounding_box: { x: r.x, y: r.y, width: r.width, height: r.height },
        is_submit: !isA && !!f && (el.getAttribute('type') || 'submit').toLowerCase() === 'submit',
        form_method: f ? (f.getAttribute('method') || 'get').toLowerCase() : null, in_popup: true,
      });
      if (corner) closeIds.push(elementId);
    }
    popup = { label: (label || '').slice(0, 60), close_ids: closeIds.concat(okIds).slice(0, 4),
              blocks_page: backdrop || covered > 0, covered_count: covered, dialog: withControls[0].dialog };
  }
  return { elements: elements, headings: headings, content: content, text_head: textHead, popup: popup };
}
"""

_INTERACTIVE_COUNT_JS = r"""
() => {
  let n = 0;
  for (const el of document.querySelectorAll('a, button, input, select, textarea')) {
    const r = el.getBoundingClientRect();
    if (r.width > 0 && r.height > 0) n += 1;
  }
  return n;
}
"""


# 실행 종료 시점의 화면 상태. Outcome Judge의 입력이다(Executor의 추론은 담지 않는다).
FINAL_TEXT_MAX_CHARS = 8000

# 스크린샷 저장 정책(C1, D-030): 입력칸·텍스트 영역·선택 상자·편집 가능 영역은 회색으로 가린다.
# 입력값·비밀번호·자동완성 개인정보가 이미지로 남거나(로컬 기록) LLM으로 넘어가지(마찰 추정) 않게 한다.
# 버튼·체크박스처럼 값을 담지 않는 입력은 가리지 않는다. 화면 본문 글자는 가리지 않는다(about에 고지).
SCREENSHOT_MASK_SELECTOR = screen_privacy.MASK_SELECTOR  # 가림 정책은 src/screen_privacy.py 한 곳에서 정한다(D-100)
SCREENSHOT_MASK_COLOR = screen_privacy.MASK_COLOR
SCREENSHOT_POLICY = {"version": 1, "masked": "form_fields", "selector": SCREENSHOT_MASK_SELECTOR}
EVIDENCE_VERSION = 2  # 2: 클릭 단계마다 직후 화면(step_NNN_after.png)을 함께 저장


def safe_screenshot(page) -> bytes:
    """보이는 영역만, 입력 영역을 가린 스크린샷(모든 저장 경로가 이 함수를 쓴다)."""
    return screen_privacy.masked_png(page)

_FINAL_STATE_JS = r"""
() => {
  const text = (document.body ? document.body.innerText : '') || '';
  // D-104: 마지막 화면(스크롤한 위치)에 보이던 글자. 페이지 전체 글자 앞에 붙여, 아래로 스크롤해 닿은 내용도 판정자가 보게 한다
  const seen = new Set(), vis = [];
  const walker = document.createTreeWalker(document.body || document.documentElement, NodeFilter.SHOW_TEXT);
  for (let n = walker.nextNode(), k = 0; n && k < 20000; n = walker.nextNode(), k++) {
    const el = n.parentElement;
    if (!el || n.textContent.replace(/\s+/g, '').length < 2) continue;
    if (['SCRIPT', 'STYLE', 'NOSCRIPT', 'TEXTAREA', 'SELECT', 'OPTION'].includes(el.tagName)) continue;
    const r = el.getBoundingClientRect();
    if (r.width === 0 || r.height === 0 || r.bottom < 0 || r.top > innerHeight) continue;
    const t = (el.innerText || n.textContent).replace(/\s+/g, ' ').trim();
    if (t && !seen.has(t)) { seen.add(t); vis.push(t); }
  }
  const viewportText = vis.join('\n');
  const headings = Array.from(document.querySelectorAll('h1, h2, h3'))
    .map((h) => (h.innerText || '').replace(/\s+/g, ' ').trim()).filter(Boolean).slice(0, 20);
  return {
    text: text.replace(/[ \t]+/g, ' ').replace(/\n{3,}/g, '\n\n').trim(),
    viewport_text: viewportText.slice(0, 2500),
    headings: headings,
    has_password_input: !!document.querySelector('input[type="password"]'),
  };
}
"""


def capture_final_state(page, run_dir: Path, project_root: Path, viewport_first: bool = False) -> dict:
    """Judge용 최종 상태(URL·제목·보이는 본문 텍스트 일부·스크린샷). 실패해도 실행 결과를
    망치지 않도록 예외를 삼키고 captured=False로 남긴다(Judge는 이 경우 INDETERMINATE)."""
    try:
        data = page.evaluate(_FINAL_STATE_JS)
        shot = run_dir / "final.png"
        shot.write_bytes(safe_screenshot(page))
        text = data.get("text") or ""
        if viewport_first and data.get("viewport_text"):  # D-104: 마지막 화면 글자를 앞에(같은 페이지의 실제 글자만)
            text = "[마지막 화면에 보이던 글자]\n" + data["viewport_text"] + "\n[페이지 전체 글자]\n" + text
        return {
            "captured": True,
            "url": browser_safety.redact_url(page.url),
            "title": page.title(),
            "headings": data.get("headings") or [],
            "visible_text_excerpt": text[:FINAL_TEXT_MAX_CHARS],
            "visible_text_truncated": len(text) > FINAL_TEXT_MAX_CHARS,
            "has_password_input": bool(data.get("has_password_input")),
            "screenshot_path": _relative(project_root, shot),
        }
    except Exception as e:  # noqa: BLE001
        return {"captured": False, "error": f"{type(e).__name__}: {str(e)[:200]}"}


def observe_step(page) -> dict:
    js = _STEP_OBSERVE_JS.replace("__PE_ID_ATTR__", PE_ID_ATTR)
    return page.evaluate(js)


_INTERCEPT_JS = r"""
el => {
  // D-110: 클릭을 가로챈 요소(고른 요소의 가운데 점에 실제로 있는 요소)와, 그것이 같은 드롭다운 안인지
  const r = el.getBoundingClientRect(), hit = document.elementFromPoint(r.left + r.width / 2, r.top + r.height / 2);
  if (!hit) return { interceptor: null, same_dropdown: false };
  const cls = (n) => ((n.getAttribute && n.getAttribute('class')) || '').trim().split(/\s+/).filter(Boolean).slice(0, 2);
  const desc = (n) => n.tagName.toLowerCase() + (n.id ? '#' + n.id : '') + cls(n).map((c) => '.' + c).join('');
  const DD = '[role=listbox],[role=combobox],[role=menu],[role=tree],select,[class*=select],[class*=Select],[class*=dropdown],[class*=Dropdown],[class*=option],[class*=Option]';
  const box = el.closest(DD);
  let near = false;
  for (let p = el.parentElement, i = 0; p && i < 3; p = p.parentElement, i++) if (p.contains(hit)) { near = true; break; }
  return { interceptor: desc(hit), interceptor_text: (hit.innerText || '').replace(/\s+/g, ' ').trim().slice(0, 40),
           same_dropdown: (!!box && box.contains(hit)) || near, own_action: el.matches('a[href], button, [onclick]') };
}
"""
_RETRY_TARGET_JS = r"""
(el, which) => {
  const t = which === 'label' ? ((el.labels && el.labels[0]) || el.closest('label')) : el.parentElement;
  if (!t || t === document.body) return false;
  t.setAttribute('data-pe-retry', '1');
  return true;
}
"""


class InterceptedClickError(Exception):
    """다른 요소가 클릭을 가로채 다시 시도해도 누르지 못함(D-110). intercept에 가로챈 요소 기록."""

    def __init__(self, original: Exception, intercept: dict):
        super().__init__(str(original))
        self.intercept = intercept


def click_by_element_id(page, element_id: str, timeout_ms: int = CLICK_TIMEOUT_MS) -> dict | None:
    """요소를 클릭한다. 다른 요소가 덮어 마우스 클릭이 닿지 않으면(펼침 메뉴 위 메뉴줄·열린 창의 배경 등)
    D-110: 가로챈 요소를 기록한 뒤 label → 부모 요소 순서로 실제 클릭을 다시 시도하고, 그래도 안 되면 이미 안전 검사를 통과한
    바로 그 요소를 한 번 직접 실행한다(D-080). 반환: 다시 시도했을 때 기록, 아니면 None.
    보이지 않거나 화면 밖인 요소(not visible·outside of the viewport)는 대신 누르지 않는다 — 보임 판정은 관찰 규칙의 몫이다."""
    locator = page.locator(f'[{PE_ID_ATTR}="{element_id}"]').first
    try:
        locator.click(timeout=timeout_ms)
        return None
    except PlaywrightError as e:
        if click_error_kind(e) != "covered":
            raise
        try:
            info = locator.evaluate(_INTERCEPT_JS)
        except PlaywrightError:
            info = {"interceptor": None, "same_dropdown": False}
        # 링크·버튼처럼 자기 동작이 있는 요소는 그 요소를 직접 실행하는 것이 정확하다(부모를 누르면 다른 자식이 눌릴 수 있다).
        # 입력칸·사용자 정의 선택 상자처럼 겉 상자가 동작을 받는 요소만 label → 부모 순서로 다시 누른다.
        own = info.pop("own_action", False)
        for which in (() if own else ("label", "parent")):
            try:
                if not locator.evaluate(_RETRY_TARGET_JS, which):
                    continue
                retry = page.locator("[data-pe-retry]").first
                try:
                    retry.click(timeout=3_000)
                    return {"kind": f"{which}_click_when_covered", **info}
                finally:
                    page.evaluate("() => document.querySelectorAll('[data-pe-retry]').forEach((n) => n.removeAttribute('data-pe-retry'))")
            except PlaywrightError:
                continue
        try:
            locator.evaluate("el => el.click()")
        except PlaywrightError:
            raise InterceptedClickError(e, info) from None
        return {"kind": "direct_click_when_covered", **info}


def open_in_same_tab(page, element_id: str) -> bool:
    """D-106: 고른 요소가 새 탭으로 여는 링크(target=_blank 등)이면 같은 탭에서 열리게 바꾼다. 바꿨으면 True.
    주소 정책·네트워크 가드·안전 검사는 그대로 거친다(새 탭을 열지 않을 뿐)."""
    try:
        return bool(page.locator(f'[{PE_ID_ATTR}="{element_id}"]').first.evaluate(
            "el => { const a = el.closest('a[target]'); const t = a ? (a.getAttribute('target') || '').toLowerCase() : '';"
            " if (a && t && !['_self', '_top', '_parent'].includes(t)) { a.setAttribute('target', '_self'); return true; } return false; }",
            timeout=2_000))
    except PlaywrightError:
        return False


class ElementGoneError(Exception):
    """관찰 뒤 페이지가 다시 그려져 고른 요소를 찾을 수 없음(같은 이름으로 다시 찾기도 실패)."""


def element_name(e: dict | None) -> str | None:
    """기록·화면용 요소 이름: 보이는 글자 → aria-label → 이미지 alt·title → placeholder."""
    if not e:
        return None
    return e.get("text") or e.get("aria_label") or e.get("name_hint") or e.get("placeholder") or None


def click_error_kind(error: Exception) -> str:
    """클릭 실패 원인 종류(Playwright 메시지 기준). covered만 사이트 쪽 원인(겹친 요소) 후보다."""
    msg = str(error)
    if isinstance(error, ElementGoneError):
        return "element_not_found"
    if isinstance(error, InterceptedClickError):
        return "covered"
    if "intercepts pointer events" in msg:
        return "covered"
    if re.search(r"not visible|not stable|not enabled|outside of the viewport|element is detached", msg):
        return "not_actionable"
    if "waiting for locator" in msg and "locator resolved" not in msg:
        return "element_not_found"
    if "Timeout" in msg or "timeout" in msg:
        return "timeout"
    return "other"


def _reresolve_element(page, chosen: dict) -> str | None:
    """고른 요소의 표시가 사라졌을 때(동적으로 다시 그려짐), 같은 태그·이름·주소의 요소를 한 번 다시 찾는다."""
    name = element_name(chosen)
    if not name:
        return None
    for e in observe_step(page)["elements"]:
        if e["tag"] == chosen.get("tag") and element_name(e) == name and (e.get("href") or "") == (chosen.get("href") or ""):
            return e["element_id"]
    return None


def click_with_recovery(page, element_id: str, chosen: dict) -> dict | None:
    """요소가 그대로 있으면 바로 클릭. 없으면 같은 이름으로 한 번 다시 찾아 클릭한다. 반환: 복구 기록 또는 None."""
    if page.locator(f'[{PE_ID_ATTR}="{element_id}"]').count() > 0:
        return click_by_element_id(page, element_id)
    new_id = _reresolve_element(page, chosen)
    if not new_id:
        raise ElementGoneError(f"관찰 뒤 요소({element_id})가 페이지에서 사라졌고 같은 이름의 요소도 찾지 못했습니다")
    direct = click_by_element_id(page, new_id)
    return {"kind": "reresolved_by_name", "element_id": new_id, **({"direct_click": True} if direct else {})}


def _kill_process_tree(pid: int) -> None:
    """드라이버와 그 아래 브라우저 프로세스를 끝낸다(감시 타이머 전용)."""
    if os.name == "nt":
        subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], capture_output=True, timeout=20)
        return
    children: dict = {}
    for d in Path("/proc").glob("[0-9]*"):
        try:
            ppid = int((d / "stat").read_text().rsplit(")", 1)[1].split()[1])
        except (OSError, ValueError, IndexError):
            continue
        children.setdefault(ppid, []).append(int(d.name))
    todo, tree = [pid], []
    while todo:
        cur = todo.pop()
        tree.append(cur)
        todo.extend(children.get(cur, []))
    for x in reversed(tree):
        try:
            os.kill(x, signal.SIGKILL)
        except OSError:
            pass


def _driver_pid(p) -> int | None:
    """Playwright 드라이버 프로세스 번호(내부 구조라 못 읽으면 None — 그때는 감시 타이머가 기록만 남긴다)."""
    try:
        return int(p._impl_obj._connection._transport._proc.pid)
    except Exception:  # noqa: BLE001
        return None


class RunWatchdog:
    """단계·실행 전체의 벽시계 한도. 넘으면 kill()을 한 번 부르고 fired에 무엇이 넘었는지 남긴다."""

    def __init__(self, run_limit_s: float, step_limit_s: float, kill: Callable[[], None], poll_s: float = 1.0):
        self.run_limit_s, self.step_limit_s, self._kill, self._poll = run_limit_s, step_limit_s, kill, poll_s
        self._t0 = time.monotonic()
        self._step_t0 = self._t0
        self.step_no = 0
        self.fired: dict | None = None
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._loop, name="path-run-watchdog", daemon=True)

    def start(self) -> "RunWatchdog":
        self._thread.start()
        return self

    def step(self, step_no: int) -> None:
        self.step_no, self._step_t0 = step_no, time.monotonic()

    def stop(self) -> None:
        self._stop.set()

    def _loop(self) -> None:
        while not self._stop.wait(self._poll):
            now = time.monotonic()
            if now - self._t0 > self.run_limit_s:
                kind, limit = "run", self.run_limit_s
            elif now - self._step_t0 > self.step_limit_s:
                kind, limit = "step", self.step_limit_s
            else:
                continue
            self.fired = {"kind": kind, "step_no": self.step_no, "limit_s": limit,
                          "elapsed_s": round(now - self._t0, 1)}
            try:
                self._kill()
            except Exception as e:  # noqa: BLE001
                self.fired["kill_error"] = type(e).__name__
            return


def wait_render_stable(page, max_ms: int = RENDER_STABLE_MAX_MS, poll_ms: int = RENDER_STABLE_POLL_MS) -> dict:
    """누를 수 있는 요소 수가 두 번 연속 같고 0보다 클 때까지(최대 max_ms) 기다린다."""
    t0 = time.perf_counter()
    counts = []
    while True:
        try:
            counts.append(int(page.evaluate(_INTERACTIVE_COUNT_JS)))
        except PlaywrightError:
            counts.append(-1)
        stable = len(counts) >= 2 and counts[-1] == counts[-2] and counts[-1] > 0
        if stable or (time.perf_counter() - t0) * 1000 >= max_ms:
            break
        page.wait_for_timeout(poll_ms)
    return {"waited_ms": round((time.perf_counter() - t0) * 1000, 1), "counts": counts[-8:], "stable": stable}


def _observe_after_click(page) -> tuple:
    """클릭 뒤 관찰. 페이지가 아직 바뀌는 중이면 실행 문맥이 사라져 실패할 수 있으므로,
    로딩이 끝나기를 기다린 뒤 한 번 더 시도한다. 두 번째도 실패하면 예외를 그대로 낸다."""
    try:
        return observe_step(page), page.title()
    except PlaywrightError:
        try:
            page.wait_for_load_state("domcontentloaded", timeout=NAVIGATION_TIMEOUT_MS)
        except PlaywrightError:
            pass
        page.wait_for_timeout(RENDER_SETTLE_MS)
        return observe_step(page), page.title()


def _settle_after_navigation(page) -> None:
    try:
        page.wait_for_load_state("load", timeout=NAVIGATION_TIMEOUT_MS)
    except PlaywrightTimeoutError:
        pass
    page.wait_for_timeout(RENDER_SETTLE_MS)


def _make_popup_closer(main_page, popup_state: dict):
    # v0.1 안전 범위는 같은 탭 navigation만이다. 클릭으로 새 탭/팝업이 열리면
    # 따라가지 않고 바로 닫아, 항상 원래 탭 하나만 다룬다. popup_state["count"]를
    # 올려서, 방금 click이 팝업을 열려고 했는지(action_effect="popup_blocked")를
    # 호출부에서 알 수 있게 한다.
    #
    # 주의: BrowserContext의 "page" 이벤트는 context.new_page()로 만든 첫 페이지
    # 자신에 대해서도 발생한다. main_page와 동일한 페이지는 절대 닫지 않는다.
    def _close_popup(new_page) -> None:
        if new_page is main_page:
            return
        popup_state["count"] += 1
        try:
            new_page.close()
        except Exception:  # noqa: BLE001
            pass

    return _close_popup


# ---------------------------------------------------------------------------
# Action Outcome Verification (v0.1.1)
# ---------------------------------------------------------------------------


def _dom_fingerprint(elements: list) -> str:
    """클릭 가능 element 목록의 안정적인 fingerprint. 전체 HTML diff 대신
    (tag, text, aria_label, href) 순서열을 해시한다 — 요소가 추가/삭제/순서
    변경되면 값이 바뀐다."""
    parts = [
        f"{e.get('tag')}|{e.get('text')}|{e.get('aria_label')}|{e.get('href')}"
        for e in elements
    ]
    raw = "\n".join(parts)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _determine_action_effect(
    url_changed: bool,
    title_changed: bool,
    dom_changed: bool,
    popup_occurred: bool,
    click_error: bool,
    blocked_by_policy: bool = False,
) -> str:
    if blocked_by_policy:
        return "blocked_by_policy"
    if click_error:
        return "error"
    if popup_occurred:
        return "popup_blocked"
    if url_changed:
        return "navigation"
    if title_changed or dom_changed:
        return "dom_changed"
    return "no_observable_change"


def _round_timing(
    observe_ms: float,
    llm_ms: float,
    click_ms,
    settle_ms,
    screenshot_ms: float,
    outcome_check_ms,
    total_ms: float,
) -> dict:
    def _r(v):
        return round(v, 1) if v is not None else None

    return {
        "observe_ms": _r(observe_ms),
        "llm_ms": _r(llm_ms),
        "click_ms": _r(click_ms),
        "settle_ms": _r(settle_ms),
        "screenshot_ms": _r(screenshot_ms),
        "outcome_check_ms": _r(outcome_check_ms),
        "total_ms": _r(total_ms),
    }


def _build_action_outcome(
    before_url: str,
    after_url: str,
    before_title: str,
    after_title: str,
    before_fingerprint: str,
    after_fingerprint: str,
    popup_occurred: bool,
    click_error: bool,
    blocked_by_policy: bool = False,
) -> dict:
    url_changed = before_url != after_url
    title_changed = before_title != after_title
    dom_changed = before_fingerprint != after_fingerprint

    return {
        "before_url": before_url,
        "after_url": after_url,
        "before_title": before_title,
        "after_title": after_title,
        "url_changed": url_changed,
        "title_changed": title_changed,
        "dom_changed": dom_changed,
        "action_effect": _determine_action_effect(
            url_changed, title_changed, dom_changed, popup_occurred, click_error, blocked_by_policy
        ),
    }


def _close_popup_action(page, url: str, title: str, elements: list, popup: dict | None) -> dict:
    """D-106: 팝업 닫기. 팝업 안의 닫기 후보를 안전 검사를 거쳐 차례로 누르고, 누를 후보가 없으면 Esc 키를 누른다.
    팝업이 없을 때는 아무것도 하지 않는다(no_popup). 닫힘 여부는 다시 관찰해 같은 팝업이 남았는지로 정한다."""
    before_fp = _dom_fingerprint(elements)
    if not popup:
        outcome = _build_action_outcome(url, url, title, title, before_fp, before_fp, popup_occurred=False, click_error=False)
        outcome["action_effect"] = "no_popup"
        return outcome
    closed_with = None
    for eid in popup.get("close_ids") or []:
        el = next((e for e in elements if e["element_id"] == eid), None)
        if el is None or not browser_safety.check_action("click", el).allowed:
            continue
        try:
            click_by_element_id(page, eid, timeout_ms=5_000)
            closed_with = element_name(el) or eid
            break
        except PlaywrightError:
            continue
    if closed_with is None:
        page.keyboard.press("Escape")
        closed_with = "Esc 키"
    _settle_after_navigation(page)
    after = observe_step(page)
    after_url, after_title = browser_safety.redact_url(page.url), page.title()
    outcome = _build_action_outcome(url, after_url, title, after_title, before_fp, _dom_fingerprint(after["elements"]),
                                    popup_occurred=False, click_error=False)
    still = after.get("popup") and after["popup"].get("label") == popup.get("label") and after_url == url
    outcome.update(action_effect="popup_still_open" if still else "popup_closed", closed_with=closed_with)
    return outcome


def _run_nav_action(page, action: str, url: str, title: str, elements: list, run_dir: Path, step_no: int,
                    can_go_back: bool = True, popup: dict | None = None) -> tuple:
    """스크롤·뒤로 가기·팝업 닫기 실행(D-102, D-106). 돌려주는 값: (outcome, 직후 화면 경로 또는 None, 직후 화면이 없는 이유)."""
    before_fp = _dom_fingerprint(elements)
    if action == "close_popup":
        outcome = _close_popup_action(page, url, title, elements, popup)
    elif action in ("scroll_down", "scroll_up"):
        y0 = page.evaluate("() => window.scrollY")
        page.evaluate("(d) => window.scrollBy(0, d * window.innerHeight * %s)" % SCROLL_FRACTION, 1 if action == "scroll_down" else -1)
        page.wait_for_timeout(400)
        y1 = page.evaluate("() => window.scrollY")
        outcome = _build_action_outcome(url, url, title, title, before_fp, before_fp, popup_occurred=False, click_error=False)
        outcome.update(action_effect="scrolled" if abs(y1 - y0) > 2 else "scroll_end", scroll_y_before=round(y0), scroll_y_after=round(y1))
    else:
        moved = None
        if can_go_back and page.evaluate("() => window.history.length") > 1:
            try:
                moved = page.go_back(wait_until="domcontentloaded", timeout=NAVIGATION_TIMEOUT_MS)
            except PlaywrightTimeoutError:
                moved = None
            _settle_after_navigation(page)
            wait_render_stable(page)
        after_url, after_title = browser_safety.redact_url(page.url), page.title()
        after_fp = _dom_fingerprint(observe_step(page)["elements"]) if after_url != url else before_fp
        outcome = _build_action_outcome(url, after_url, title, after_title, before_fp, after_fp, popup_occurred=False, click_error=False)
        outcome["action_effect"] = "went_back" if (moved is not None or after_url != url) else "no_history"
    shot, missing = None, None
    try:
        shot = run_dir / f"step_{step_no:03d}_after.png"
        shot.write_bytes(safe_screenshot(page))
    except (PlaywrightTimeoutError, PlaywrightError) as e:
        shot, missing = None, f"직후 화면을 저장하지 못했습니다({type(e).__name__})"
    return outcome, shot, missing


def _nav_stuck(steps: list) -> str | None:
    """스크롤·뒤로 가기가 효과 없이 되풀이되는지(D-102): 끝에 닿은 스크롤 2번 연속, 뒤로 가기 3번 연속, 돌아갈 기록 없는 뒤로 가기 2번."""
    effects = [((s.get("action"), (s.get("outcome") or {}).get("action_effect"))) for s in steps[-3:]]
    if len(effects) >= 2 and all(e == ("scroll_down", "scroll_end") for e in effects[-2:]):
        return "더 내려갈 곳이 없는데 아래로 스크롤을 되풀이했습니다"
    if len(effects) >= 2 and all(e == ("scroll_up", "scroll_end") for e in effects[-2:]):
        return "더 올라갈 곳이 없는데 위로 스크롤을 되풀이했습니다"
    if len(effects) >= 3 and all(a == "go_back" for a, _ in effects[-3:]):
        return "뒤로 가기를 세 번 연속했습니다"
    if len(effects) >= 2 and all(e == ("go_back", "no_history") for e in effects[-2:]):
        return "돌아갈 기록이 없는데 뒤로 가기를 되풀이했습니다"
    if len(effects) >= 2 and all(a == "close_popup" and f in ("popup_still_open", "no_popup") for a, f in effects[-2:]):
        return "팝업이 닫히지 않거나 닫을 팝업이 없는데 닫기를 되풀이했습니다"
    return None


# ---------------------------------------------------------------------------
# 결정 검증
# ---------------------------------------------------------------------------


def validate_step_decision(raw, valid_element_ids: set, valid_actions=VALID_ACTIONS) -> list:
    """스키마 위반을 전부 모아서 반환한다. 위반이 없으면 빈 리스트."""
    if not isinstance(raw, dict):
        return ["응답이 JSON 객체가 아닙니다"]

    action = raw.get("action")
    if action not in valid_actions:
        return [f"지원하지 않는 action입니다: {action!r}"]

    errors: list[str] = []

    reason = raw.get("reason")
    if not isinstance(reason, str) or not reason.strip():
        errors.append("reason이 비어있습니다")

    element_id = raw.get("element_id")
    if action == "click":
        if not isinstance(element_id, str) or not element_id.strip():
            errors.append("action이 click이면 element_id가 필요합니다")
        elif element_id not in valid_element_ids:
            errors.append(f"현재 Step에 존재하지 않는 element_id입니다: {element_id!r}")
    else:
        if element_id not in (None, ""):
            errors.append(
                f"action={action!r}일 때는 element_id가 null이어야 합니다: {element_id!r}"
            )

    return errors


def _decide_step(
    llm_call: Callable[[str, str, dict], dict],
    system_prompt: str,
    user_prompt: str,
    schema: dict,
    valid_element_ids: set,
    valid_actions=VALID_ACTIONS,
) -> tuple:
    """최대 MAX_DECISION_RETRIES회까지 재시도하며 유효한 결정을 받아온다.

    LLM 호출 자체가 예외를 던지는 경우(예: 일시적인 API 오류)와, 호출은
    성공했지만 응답이 스키마/element_id 검증을 통과하지 못하는 경우를 모두
    같은 방식으로 제한된 횟수만 재시도한다. 끝내 유효한 결정을 못 받으면
    (None, 마지막 오류 목록)을 반환한다 — 존재하지 않는 element_id를 비슷한
    것으로 임의로 바꿔치기하지 않는다.
    """
    last_errors = ["알 수 없는 오류"]
    for attempt in range(MAX_DECISION_RETRIES + 1):
        try:
            raw = llm_call(system_prompt, user_prompt, schema)
        except (LLMDeadlineError, LLMBudgetError) as e:  # 겹치는 재시도·성공할 수 없는 재시도를 하지 않는다
            return None, [f"LLM 호출 실패: {e}"]
        except Exception as e:  # noqa: BLE001 - LLM 호출 자체 실패(예: 일시적 API 오류)
            last_errors = [f"LLM 호출 실패: {e}"]
            if attempt < MAX_DECISION_RETRIES:
                time.sleep(RETRY_BACKOFF_SECONDS)
            continue

        errors = validate_step_decision(raw, valid_element_ids, valid_actions)
        if not errors:
            return raw, None
        last_errors = errors

    return None, last_errors


# ---------------------------------------------------------------------------
# 저장
# ---------------------------------------------------------------------------


def make_path_run_id() -> str:
    ts = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%f") + "Z"
    suffix = uuid.uuid4().hex[:8]
    return f"{ts}_{suffix}"


def _notify_step(on_step, step_entry: dict) -> None:
    """진행 화면용 알림(사이트 진단의 실시간 진행). 알림 실패가 실행을 멈추지 않게 한다."""
    if on_step is None:
        return
    try:
        on_step({k: step_entry.get(k) for k in ("step_no", "url", "title", "action", "element_text")}
                | {"action_effect": (step_entry.get("outcome") or {}).get("action_effect")})
    except Exception:  # noqa: BLE001
        pass


def _write_json_atomic(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_name(path.name + ".tmp")
    with open(tmp_path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    os.replace(tmp_path, path)


def _relative(project_root: Path, path: Path) -> str:
    return str(path.relative_to(project_root)).replace("\\", "/")


def _browser_launch_error_message(e: Exception) -> str:
    return (
        "Chromium 실행에 실패했습니다. 브라우저가 설치되지 않았을 수 있습니다.\n"
        "다음 명령으로 설치하세요: python -m playwright install chromium\n"
        f"원본 오류: {e}"
    )


def _default_llm_call(system_prompt: str, user_prompt: str, schema: dict) -> dict:
    return call_llm_structured_json(system_prompt, user_prompt, schema)


def _current_model_name() -> str:
    from .llm_client import current_model_name

    return current_model_name()


def _model_name_for(llm_call: Callable) -> str:
    if llm_call is _default_llm_call:
        return _current_model_name()
    return getattr(llm_call, "__name__", "fake_llm")


# ---------------------------------------------------------------------------
# 오케스트레이션
# ---------------------------------------------------------------------------


def execute_path(
    project_root: Path,
    path_run_id: str,
    task_info: dict,
    llm_call: Callable[[str, str, dict], dict] = _default_llm_call,
    headless: bool = True,
    max_steps: int = MAX_STEPS,
    policy=None,
    max_run_seconds: float = MAX_RUN_SECONDS,
    on_step: Callable[[dict], None] | None = None,
    viewport: dict | None = None,
    step_hard_seconds: float = STEP_HARD_SECONDS,
    nav: bool | None = None,
    step_mode: str | None = None,
) -> dict:
    """브라우저를 열어 Step을 반복하며 Path를 실행하고, 매 Step 결과를 즉시
    디스크에 저장한다(중간에 중단돼도 이미 진행된 Step은 남아있게 하기 위함).
    마지막에 path_result.json도 저장하고 그 내용을 반환한다.
    """
    run_dir = project_root / "data" / "path_runs" / path_run_id
    # 실행 조건(F3): 화면 크기는 과제 세트 버전의 조건에서 온다. 없으면 기존 기본값(1280×800)
    viewport_used = {"width": int((viewport or {}).get("width") or VIEWPORT_WIDTH),
                     "height": int((viewport or {}).get("height") or VIEWPORT_HEIGHT)}
    steps_dir = run_dir / "steps"
    steps_dir.mkdir(parents=True, exist_ok=True)
    # D-102: 탐색 행동 확장(플래그). 꺼져 있으면 행동·스키마·프롬프트·단계 계산이 지금과 같다
    nav = nav_enabled() if nav is None else nav
    step_mode = (step_mode or nav_step_mode()) if nav else "shared"
    actions = VALID_ACTIONS + NAV_ACTIONS if nav else VALID_ACTIONS
    schema = decision_schema(actions) if nav else STEP_DECISION_SCHEMA
    system_prompt = SYSTEM_PROMPT + NAV_PROMPT if nav else SYSTEM_PROMPT
    extra_decisions = (SCROLL_FREE if step_mode == "separate" else 0) + (POPUP_FREE if nav else 0)
    popup_free = 0             # D-106: 단계 수에 세지 않은 팝업 닫기 수
    agent_layers: set = set()  # D-107: 이 주소에서 에이전트가 클릭으로 연 층(메뉴·서랍)의 이름
    layer_url = None
    prev_popup_label = None
    counted_steps = 0          # 단계 수에 세는 결정(separate 모드의 무료 스크롤 제외)
    free_scrolls = 0
    recent_sigs: list = []     # 최근 결정 (주소, 행동, 요소)
    step_urls: list = []       # 단계마다 관찰한 주소(왕복 감지)
    finish_holds = 0           # D-104: 근거 부족으로 완료를 보류한 횟수
    zero_finish_held = False   # D-110: 클릭 0번 완료를 이미 한 번 보류했는가
    back_stack: list = []      # 실행기가 직접 옮겨 간 주소의 이전 주소. 비어 있으면 뒤로 가지 않는다(시작 전 about:blank로 나가지 않게)

    started_at = datetime.now(timezone.utc).isoformat()
    run_start = time.perf_counter()
    steps_record: list = []
    prior_steps_for_prompt: list = []
    prev_signature = None
    popup_state = {"count": 0}
    observed_counts: list = []  # 단계마다 관찰한 누를 수 있는 요소 수(첫 관찰이 덜 그려진 화면이었는지 판단용)
    site_block = None
    start_render = None
    status = None
    success = None
    stop_reason = None

    policy = policy or browser_safety.default_policy()
    try:
        policy.require(task_info["start_url"])
    except browser_safety.UnsafeUrlError as e:
        raise PathExecutorError(str(e)) from e
    guard_log = browser_safety.GuardLog()
    gateway_blocks: list = []
    final_state = {"captured": False, "error": "browser_not_started"}

    watchdog = None
    with sync_playwright() as p:
        try:
            browser = p.chromium.launch(headless=headless)
        except Exception as e:  # noqa: BLE001
            raise PathExecutorError(_browser_launch_error_message(e)) from e

        pid = _driver_pid(p)
        watchdog = RunWatchdog(max_run_seconds + RUN_HARD_GRACE_SECONDS, step_hard_seconds,
                               (lambda: _kill_process_tree(pid)) if pid else (lambda: None)).start()
        try:
            # 실행마다 새 컨텍스트(쿠키·저장소 격리), 다운로드 금지, 모든 요청에 네트워크 가드.
            context = browser.new_context(
                viewport=viewport_used,
                accept_downloads=False,
            )
            browser_safety.install_network_guard(context, policy, guard_log)
            page = context.new_page()
            context.on("page", _make_popup_closer(page, popup_state))

            try:
                page.goto(
                    task_info["start_url"],
                    wait_until="domcontentloaded",
                    timeout=NAVIGATION_TIMEOUT_MS,
                )
            except PlaywrightTimeoutError as e:
                raise PathExecutorError(
                    f"시작 URL 접속이 타임아웃됐습니다: {task_info['start_url']}"
                ) from e
            except PlaywrightError as e:
                raise PathExecutorError(
                    f"시작 URL에 접속할 수 없습니다: {task_info['start_url']}\n원본 오류: {e}"
                ) from e

            try:
                page.wait_for_load_state("load", timeout=START_LOAD_WAIT_MS)
            except PlaywrightTimeoutError:
                pass
            page.wait_for_timeout(RENDER_SETTLE_MS)
            start_render = wait_render_stable(page)

            try:
                for step_no in range(1, max_steps + extra_decisions + 1):
                    step_start = time.perf_counter()
                    watchdog.step(step_no)

                    if step_start - run_start > max_run_seconds:
                        status, success = "time_budget_exceeded", False
                        stop_reason = f"실행 시간 예산({max_run_seconds:.0f}초)을 넘어 step {step_no} 전에 중단했습니다."
                        break

                    url_decision = browser_safety.check_final_url(page, policy)
                    if not url_decision.allowed:
                        status, success = "blocked_by_policy", False
                        stop_reason = (
                            f"step {step_no}: 현재 주소가 네트워크 정책상 허용되지 않아 중단했습니다"
                            f"({url_decision.reason}): {browser_safety.redact_url(page.url)}"
                        )
                        break

                    t0 = time.perf_counter()
                    observation = observe_step(page)
                    observe_ms = (time.perf_counter() - t0) * 1000
                    elements = observation["elements"]
                    headings = observation["headings"]
                    url = browser_safety.redact_url(page.url)
                    title = page.title()
                    valid_ids = {e["element_id"] for e in elements}
                    observed_counts.append(len(elements))
                    opened_layer = None
                    raw_popup = observation.get("popup") if nav else None
                    if url != layer_url:
                        agent_layers, layer_url = set(), url
                    if raw_popup:
                        last = steps_record[-1] if steps_record else None
                        lo = (last or {}).get("outcome") or {}
                        if raw_popup.get("label") in agent_layers or (
                                last and last.get("action") == "click" and not lo.get("url_changed")
                                and raw_popup.get("label") != prev_popup_label):
                            agent_layers.add(raw_popup.get("label"))
                            opened_layer, observation["popup"] = {"label": raw_popup.get("label")}, None
                            for e in elements:
                                e.pop("in_popup", None)
                                e.pop("covered", None)
                    prev_popup_label = raw_popup.get("label") if raw_popup else None

                    t0 = time.perf_counter()
                    screenshot_bytes = safe_screenshot(page)
                    screenshot_ms = (time.perf_counter() - t0) * 1000
                    screenshot_path = run_dir / f"step_{step_no:03d}.png"
                    screenshot_path.write_bytes(screenshot_bytes)

                    _write_json_atomic(
                        steps_dir / f"step_{step_no:03d}.json",
                        {
                            "step_no": step_no,
                            "url": url,
                            "title": title,
                            "elements": elements,
                            "headings": headings,
                            **({"content": observation.get("content") or []} if nav else {}),
                        },
                    )

                    block = browser_safety.detect_automation_block(title, observation.get("text_head"), len(elements))
                    if block:
                        status, success = "blocked_by_site", False
                        site_block = {"step_no": step_no, "matched": block, "url": url,
                                      "screenshot_path": _relative(project_root, screenshot_path)}
                        stop_reason = (f"step {step_no}: 사이트가 자동화 접속을 막는 화면을 보여 멈췄습니다(문구 ‘{block}’). "
                                       "보안 절차(캡차·제한 해제)는 시도하지 않습니다. 사이트 사용성 문제로 해석하지 않습니다.")
                        break

                    user_prompt = build_step_user_prompt(
                        task_info["task"], url, title, elements, headings, prior_steps_for_prompt, nav=nav,
                        content=observation.get("content") if nav else None,
                        popup=observation.get("popup") if nav else None,
                    )

                    t0 = time.perf_counter()
                    decision, errors = _decide_step(
                        llm_call, system_prompt, user_prompt, schema, valid_ids, actions
                    )
                    llm_ms = (time.perf_counter() - t0) * 1000

                    if decision is None:
                        stop_reason = (
                            f"step {step_no}(url={url})에서 유효한 결정을 받지 못했습니다: "
                            + "; ".join(errors)
                        )
                        total_ms = (time.perf_counter() - step_start) * 1000
                        steps_record.append(
                            {
                                "step_no": step_no,
                                "url": url,
                                "title": title,
                                "action": None,
                                "element_id": None,
                                "element_text": None,
                                "reason": stop_reason,
                                "screenshot_path": _relative(project_root, screenshot_path),
                                "repeated_action_detected": False,
                                "outcome": None,
                                "timing": _round_timing(
                                    observe_ms, llm_ms, None, None, screenshot_ms, None, total_ms
                                ),
                            }
                        )
                        status, success = "error", False
                        break

                    action = decision["action"]
                    element_id = decision.get("element_id")
                    reason = decision["reason"]

                    element_text = None
                    matched = None
                    if action == "click":
                        matched = next(e for e in elements if e["element_id"] == element_id)
                        element_text = element_name(matched)

                    signature = (url, action, element_id)
                    repeated = signature == prev_signature
                    prev_signature = signature
                    loop_reason = None
                    if nav:
                        # D-102: 클릭은 최근 4단계 안의 같은 선택도 반복으로 본다. 스크롤·뒤로 가기는 실행 뒤 효과로 판단한다
                        if action == "click" and signature in recent_sigs[-RECENT_WINDOW:]:
                            repeated = True
                        if action in NAV_ACTIONS or action == "finish_success":
                            repeated = False  # 연속 스크롤은 정상이다. 효과 없는 되풀이는 실행 뒤 _nav_stuck이 판단한다. 완료는 근거 검사로 다룬다
                        step_urls.append(url)
                        if len(step_urls) >= 4 and step_urls[-1] == step_urls[-3] and step_urls[-2] == step_urls[-4] \
                                and step_urls[-1] != step_urls[-2]:
                            loop_reason = f"두 페이지 사이를 오가기만 했습니다({step_urls[-2]!r} ↔ {step_urls[-1]!r})"
                        recent_sigs.append(signature)

                    click_ms = None
                    settle_ms = None
                    outcome_check_ms = None
                    outcome = None
                    click_error = None
                    after_shot, after_missing = None, None
                    popup_now = observation.get("popup") if nav else None
                    popup_closed = False

                    gate = browser_safety.check_action(
                        action, next((e for e in elements if e["element_id"] == element_id), None)
                    ) if action == "click" else None
                    if gate is not None and not gate.allowed:
                        gateway_blocks.append({"step_no": step_no, "element_id": element_id, "reason": gate.reason})
                        outcome = _build_action_outcome(
                            url, url, title, title, "", "", popup_occurred=False, click_error=False,
                            blocked_by_policy=True,
                        )
                        outcome["policy_reason"] = gate.reason

                    if action == "click" and not repeated and (gate is None or gate.allowed):
                        popup_before = popup_state["count"]
                        before_url, before_title = url, title
                        before_fp = _dom_fingerprint(elements)

                        t0 = time.perf_counter()
                        recovery = None
                        same_tab = open_in_same_tab(page, element_id) if nav else False
                        try:
                            recovery = click_with_recovery(page, element_id, matched)
                        except (PlaywrightTimeoutError, PlaywrightError, ElementGoneError, InterceptedClickError) as e:
                            click_error = e
                        click_ms = (time.perf_counter() - t0) * 1000

                        if click_error is None:
                            t0 = time.perf_counter()
                            _settle_after_navigation(page)
                            if browser_safety.redact_url(page.url) != before_url:
                                wait_render_stable(page)  # 새 페이지: 다 그려진 뒤 관찰한다(D-064)
                            settle_ms = (time.perf_counter() - t0) * 1000

                            t0 = time.perf_counter()
                            observe_failure = None
                            try:
                                after_observation, after_title = _observe_after_click(page)
                            except (PlaywrightTimeoutError, PlaywrightError) as e:
                                # 클릭은 실제로 실행됐으므로 이 단계를 기록에 남긴다(독립 검토 N3). 관찰만 못 했다는 사실과
                                # 주소 변화(page.url은 문맥 없이도 읽힌다)로 효과를 정하고, 다음 단계 관찰에서 실행을 끝낸다.
                                observe_failure = f"{type(e).__name__}"
                                after_observation, after_title = {"elements": []}, before_title
                            after_url = browser_safety.redact_url(page.url)
                            after_fp = _dom_fingerprint(after_observation["elements"]) if not observe_failure else before_fp
                            outcome_check_ms = (time.perf_counter() - t0) * 1000
                            # 직후 화면(C1): 클릭이 실행되고 클릭 뒤 화면을 관찰했을 때만 저장한다. 못 찍으면 이유만 남긴다
                            if observe_failure:
                                after_missing = "클릭 뒤 화면을 관찰하지 못했습니다"
                            else:
                                try:
                                    after_shot = run_dir / f"step_{step_no:03d}_after.png"
                                    after_shot.write_bytes(safe_screenshot(page))
                                except (PlaywrightTimeoutError, PlaywrightError) as e:
                                    after_shot, after_missing = None, f"직후 화면을 저장하지 못했습니다({type(e).__name__})"

                            popup_occurred = popup_state["count"] > popup_before
                            outcome = _build_action_outcome(
                                before_url,
                                after_url,
                                before_title,
                                after_title,
                                before_fp,
                                after_fp,
                                popup_occurred,
                                click_error=False,
                            )
                            if observe_failure:
                                outcome["observation_failed"] = observe_failure
                            if recovery:
                                outcome["click_recovery"] = recovery
                            if same_tab:
                                outcome["opened_in_same_tab"] = True
                            if popup_now and not observe_failure and element_id in (popup_now.get("close_ids") or []):
                                after_popup = after_observation.get("popup")
                                popup_closed = not after_popup or after_popup.get("label") != popup_now.get("label") \
                                    or after_url != before_url
                                if popup_closed:
                                    outcome["popup_closed"] = True
                            if matched and matched.get("covered"):
                                outcome["clicked_covered"] = True  # 팝업에 가린 요소를 골랐다(사용자는 바로 누를 수 없다)
                        else:
                            outcome = _build_action_outcome(
                                before_url,
                                before_url,
                                before_title,
                                before_title,
                                before_fp,
                                before_fp,
                                popup_occurred=False,
                                click_error=True,
                            )
                            outcome["click_error_kind"] = click_error_kind(click_error)
                            if isinstance(click_error, InterceptedClickError):
                                outcome["intercept"] = click_error.intercept  # D-110: 가로챈 요소·같은 드롭다운 여부
                            outcome["click_error_text"] = (str(click_error).splitlines() or [""])[0][:200]

                    finish_record, held = None, False
                    if nav and action == "finish_success":
                        ok, hold_reasons, finish_record = check_finish_evidence(decision, observation, title)
                        counts_hold = True
                        # D-110: 아무것도 확인하지 않고(클릭·스크롤 0번) 완료를 선언하면 한 번 보류하고 탐색을 이어 가게 한다.
                        # 다시 완료를 선언하면 근거 검사만 한다(시작 페이지의 문구가 정말 근거인 경우). 이 보류는 보류 한도에 세지 않는다.
                        if not zero_finish_held and not any(s.get("action") in ("click",) + NAV_ACTIONS for s in steps_record):
                            zero_finish_held, ok, counts_hold = True, False, False
                            hold_reasons = [ZERO_FINISH_REASON] + list(hold_reasons)
                        if not ok:  # D-104: 근거가 부족하면 완료를 보류하고 이어서 확인하게 한다(이 단계는 한 단계로 센다)
                            held, finish_holds = True, finish_holds + (1 if counts_hold else 0)
                            action = "finish_held"
                            fp = _dom_fingerprint(elements)
                            outcome = _build_action_outcome(url, url, title, title, fp, fp, popup_occurred=False, click_error=False)
                            outcome.update(action_effect="finish_held", held_reasons=hold_reasons[:4])
                    if action in NAV_ACTIONS and loop_reason is None:
                        t0 = time.perf_counter()
                        outcome, after_shot, after_missing = _run_nav_action(page, action, url, title, elements, run_dir, step_no,
                                                                             can_go_back=bool(back_stack), popup=popup_now)
                        if action == "close_popup" and outcome["action_effect"] == "popup_closed":
                            popup_closed = True
                        click_ms = (time.perf_counter() - t0) * 1000
                        if action == "go_back" and outcome["action_effect"] == "went_back" and back_stack:
                            back_stack.pop()
                    if nav and action == "click" and outcome and outcome.get("url_changed"):
                        back_stack.append(url)

                    total_ms = (time.perf_counter() - step_start) * 1000
                    if action == "click" and click_error is not None:
                        after_missing = "클릭이 실행되지 않았습니다"
                    elif (action != "click" and action not in NAV_ACTIONS) or repeated or not (gate is None or gate.allowed):  # 보류도 화면을 바꾸지 않는다
                        after_missing = after_missing or "이 단계에서는 화면을 바꾸는 행동을 하지 않았습니다"

                    step_entry = {
                        "step_no": step_no,
                        "url": url,
                        "title": title,
                        "action": action,
                        "element_id": element_id,
                        "element_text": element_text,
                        "reason": reason,
                        "screenshot_path": _relative(project_root, screenshot_path),
                        "after_screenshot_path": _relative(project_root, after_shot) if after_shot else None,
                        "after_missing_reason": None if after_shot else after_missing,
                        "repeated_action_detected": repeated,
                        "outcome": outcome,
                        **({"finish_evidence": finish_record} if finish_record is not None else {}),
                        **({"popup": {"label": popup_now.get("label"), "blocks_page": bool(popup_now.get("blocks_page")),
                                      "covered_count": popup_now.get("covered_count") or 0,
                                      "close_candidates": len(popup_now.get("close_ids") or []),
                                      "dialog": bool(popup_now.get("dialog"))}} if popup_now else {}),
                        **({"opened_layer": opened_layer} if opened_layer else {}),
                        "timing": _round_timing(
                            observe_ms, llm_ms, click_ms, settle_ms, screenshot_ms,
                            outcome_check_ms, total_ms,
                        ),
                    }
                    steps_record.append(step_entry)
                    prior_steps_for_prompt.append(step_entry)
                    _notify_step(on_step, step_entry)

                    if action == "finish_success":
                        status, success, stop_reason = "success", True, reason
                        break
                    if held and finish_holds >= FINISH_HOLD_LIMIT:
                        status, success = "finished_failure", False
                        stop_reason = ("완료를 선언했지만 확인한 근거가 부족해 두 번 보류했고, 더 확인하지 못해 멈췄습니다: "
                                       + "; ".join((outcome or {}).get("held_reasons") or []))
                        break
                    if action == "finish_failure":
                        status, success, stop_reason = "finished_failure", False, reason
                        break

                    if repeated:
                        status, success = "repeated_action_detected", False
                        stop_reason = (
                            f"step {step_no}에서 직전 Step과 동일한 행동이 반복돼 중단했습니다: "
                            f"url={signature[0]!r} action={signature[1]!r} element_id={signature[2]!r}"
                        )
                        break
                    if nav:
                        nav_stop = loop_reason or _nav_stuck(steps_record)
                        if nav_stop:
                            status, success = "repeated_action_detected", False
                            stop_reason = f"step {step_no}: {nav_stop}. 같은 행동을 되풀이하지 않도록 멈췄습니다."
                            break
                        if action in ("scroll_down", "scroll_up") and step_mode == "separate" and free_scrolls < SCROLL_FREE:  # 보류는 한 단계로 센다
                            free_scrolls += 1
                        elif popup_closed and popup_free < POPUP_FREE:  # D-106: 팝업을 실제로 닫은 행동은 단계로 세지 않는다
                            popup_free += 1
                        else:
                            counted_steps += 1
                        if counted_steps >= max_steps and step_no < max_steps + extra_decisions:
                            status, success = "max_steps_exceeded", False
                            stop_reason = f"최대 Step 수({max_steps})에 도달해 중단했습니다(스크롤 {free_scrolls}회는 따로 셈)."
                            break

                    if click_error is not None:
                        status, success = "error", False
                        stop_reason = (
                            f"step {step_no}에서 element_id={element_id!r} 클릭에 실패했습니다: {click_error}"
                        )
                        break
                else:
                    status, success = "max_steps_exceeded", False
                    stop_reason = f"최대 Step 수({max_steps})에 도달해 중단했습니다."
                    if free_scrolls:
                        stop_reason += f" 스크롤 {free_scrolls}회는 따로 셈."
                    if popup_free:
                        stop_reason += f" 팝업 닫기 {popup_free}회는 따로 셈."
            except (PlaywrightTimeoutError, PlaywrightError) as e:
                # 페이지 이동과 겹친 관찰·제목 읽기 등 브라우저 오류: 실행을 '오류'로 끝내되 지금까지의 단계와
                # 도착 화면은 남긴다(판정이 가능하도록). 실사용 aws.amazon.com에서 기록 없이 중단된 적이 있다(2026-10-31).
                status, success = "error", False
                stop_reason = f"브라우저 오류로 중단했습니다({type(e).__name__}): {str(e).splitlines()[0][:200] if str(e) else ''}"
            if watchdog.fired:
                final_state = {"captured": False, "error": "감시 타이머가 멈춘 브라우저를 끝내 도착 화면을 저장하지 못했습니다"}
            else:
                final_state = capture_final_state(page, run_dir, project_root, viewport_first=nav)
        except Exception:
            if not watchdog.fired:
                raise
            # 드라이버를 끝낸 뒤 Playwright가 다른 종류의 오류를 낼 수 있다. 감시 타이머가 원인이면 아래에서 기록으로 남긴다
            final_state = {"captured": False, "error": "감시 타이머가 멈춘 브라우저를 끝내 도착 화면을 저장하지 못했습니다"}
        finally:
            watchdog.stop()
            try:
                browser.close()
            except Exception:  # noqa: BLE001
                if not watchdog.fired:
                    raise

    hard_timeout = watchdog.fired if watchdog else None
    if hard_timeout:
        status, success = "time_budget_exceeded", False
        where = (f"step {hard_timeout['step_no']}이 {hard_timeout['limit_s']:.0f}초 넘게 끝나지 않아"
                 if hard_timeout["kind"] == "step" and hard_timeout["step_no"] else
                 f"실행 전체가 {hard_timeout['limit_s']:.0f}초를 넘어")
        stop_reason = f"{where} 감시 타이머가 브라우저를 강제로 끝냈습니다. 어느 동작에서 멈췄는지는 기록되지 않았습니다."

    finished_at = datetime.now(timezone.utc).isoformat()
    total_duration_ms = round((time.perf_counter() - run_start) * 1000, 1)
    total_llm_ms = round(sum(s["timing"]["llm_ms"] for s in steps_record), 1)
    total_browser_ms = round(
        sum(
            (s["timing"]["observe_ms"] or 0)
            + (s["timing"]["click_ms"] or 0)
            + (s["timing"]["settle_ms"] or 0)
            + (s["timing"]["screenshot_ms"] or 0)
            + (s["timing"]["outcome_check_ms"] or 0)
            for s in steps_record
        ),
        1,
    )

    result = {
        "path_run_id": path_run_id,
        "source_observation_run_id": task_info["source_observation_run_id"],
        "task_method": task_info["task_method"],
        "task_id": task_info["task_id"],
        "task": task_info["task"],
        "model": _model_name_for(llm_call),
        "start_url": task_info["start_url"],
        "status": status,
        "success": success,
        "stop_reason": stop_reason,
        "total_steps": len(steps_record),
        "started_at": started_at,
        "finished_at": finished_at,
        "total_duration_ms": total_duration_ms,
        "total_llm_ms": total_llm_ms,
        "total_browser_ms": total_browser_ms,
        "final_state": final_state,
        "evidence_version": EVIDENCE_VERSION,
        "conditions": {"viewport": viewport_used, "max_steps": max_steps, "max_run_seconds": max_run_seconds,
                       "start_render": start_render, "observed_element_counts": observed_counts},
        "site_block": site_block,
        "hard_timeout": hard_timeout,
        "screenshot_policy": SCREENSHOT_POLICY,
        "safety": {
            "network_guard": guard_log.summary(),
            "action_gateway_blocks": gateway_blocks,
            "max_run_seconds": max_run_seconds,
        },
        "steps": steps_record,
    }

    _write_json_atomic(run_dir / "path_result.json", result)
    return result


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def main(argv=None) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")
        except (AttributeError, ValueError):
            pass

    parser = argparse.ArgumentParser(
        description="Task Candidate 하나를 목표로 실제 브라우저를 조작해 Path를 실행한다."
    )
    parser.add_argument("run_id", help="data/task_candidates/<run_id>/의 run_id")
    parser.add_argument("--method", choices=["constrained", "open"], required=True)
    parser.add_argument("--task-id", required=True, help="예: T-001")
    parser.add_argument("--headless", action="store_true", help="브라우저 창을 띄우지 않고 실행")
    parser.add_argument("--max-steps", type=int, default=MAX_STEPS)
    args = parser.parse_args(argv)

    project_root = Path(__file__).resolve().parents[1]

    try:
        task_info = load_task_candidate(project_root, args.run_id, args.method, args.task_id)
    except PathExecutorError as e:
        print(f"[실패] {e}", file=sys.stderr)
        return 1

    path_run_id = make_path_run_id()
    print(f"[시작] path_run_id={path_run_id}")
    print(f"  task: {task_info['task']}")
    print(f"  start_url: {task_info['start_url']}")

    try:
        result = execute_path(
            project_root,
            path_run_id,
            task_info,
            headless=args.headless,
            max_steps=args.max_steps,
        )
    except (PathExecutorError, LLMClientError) as e:
        print(f"[실패] {e}", file=sys.stderr)
        return 1
    except Exception as e:  # noqa: BLE001
        print(f"[실패] 예상하지 못한 오류: {e}", file=sys.stderr)
        return 1

    label = "[성공]" if result["success"] else "[종료]"
    print(f"{label} status={result['status']}")
    print(f"  총 Step 수: {result['total_steps']}")
    print(f"  종료 사유: {result['stop_reason']}")
    print(f"  저장 위치: {project_root / 'data' / 'path_runs' / path_run_id}")
    return 0 if result["success"] else 1


if __name__ == "__main__":
    sys.exit(main())
