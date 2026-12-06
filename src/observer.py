"""Site Observer: 공개 웹페이지 하나를 열어 상호작용 요소 후보를 관찰하고
JSON과 스크린숏으로 저장한다.

이 모듈은 관찰(observation)만 한다. 자동 클릭/스크롤/입력, Task·Persona 생성,
검색, LLM 호출은 하지 않는다.
"""

import argparse
import json
import os
import re
import sys
import uuid
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlparse

from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import TimeoutError as PlaywrightTimeoutError
from playwright.sync_api import sync_playwright

from . import browser_safety, screen_privacy, ui_audit

# ---------------------------------------------------------------------------
# 상수
# ---------------------------------------------------------------------------

VIEWPORT_WIDTH = 1280
VIEWPORT_HEIGHT = 800

NAVIGATION_TIMEOUT_MS = 30_000
RENDER_SETTLE_MS = 1_000
HEADED_EXIT_WAIT_MS = 2_000

TARGET_TAGS = ("a", "button", "input", "select", "textarea")

DEFAULT_ROLE_BY_TAG = {
    "a": "link",
    "button": "button",
    "select": "combobox",
    "textarea": "textbox",
}

INPUT_TYPE_ROLE = {
    "button": "button",
    "submit": "button",
    "reset": "button",
    "image": "button",
    "checkbox": "checkbox",
    "radio": "radio",
    "range": "slider",
    "search": "searchbox",
    "number": "spinbutton",
}

# 명세에 명시된 민감 autocomplete 토큰만 사용한다(추측 기반 확장 없음).
SENSITIVE_AUTOCOMPLETE_EXACT = {
    "username",
    "current-password",
    "new-password",
    "one-time-code",
    "name",
    "given-name",
    "additional-name",
    "family-name",
    "street-address",
    "postal-code",
    "country",
    "country-name",
}

# 이 토큰들은 그 자체로는 민감하지 않은 접두 성격의 토큰이라 건너뛴다.
AUTOCOMPLETE_PREFIX_TO_IGNORE = {"shipping", "billing"}

# 여러 제외 사유가 겹칠 때 대표 사유를 고르는 우선순위(민감정보 > 일반 숨김/빈 이름).
EXCLUSION_PRIORITY = [
    "password_input",
    "sensitive_autocomplete",
    "hidden_input",
    "disabled",
    "not_visible",
    "outside_viewport",
    "empty_name",
]

_WHITESPACE_RE = re.compile(r"\s+")

# --- content_blocks(본문 근거) 관련 상수 ---
# elements(초기 viewport 상호작용 요소)와는 별개의 수집 범위다.
CONTENT_TARGET_TAGS = ("h1", "h2", "h3", "h4", "h5", "h6", "p", "li", "dt", "dd")
_HEADING_TAG_RE = re.compile(r"^h[1-6]$")


class ObserverError(Exception):
    """사용자에게 그대로 보여줄, 예상된 실행 실패."""


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def parse_args(argv=None):
    parser = argparse.ArgumentParser(
        prog="observer",
        description="공개 웹페이지 하나를 열어 상호작용 요소 후보를 수집한다.",
    )
    parser.add_argument("url", help="관찰할 공개 웹페이지 URL (http:// 또는 https://)")
    parser.add_argument(
        "--headless",
        action="store_true",
        help="브라우저 창을 띄우지 않고 실행한다(기본값은 창을 띄움).",
    )
    return parser.parse_args(argv)


_BARE_HOST_LABEL = re.compile(r"[\w-]+")


def _is_bare_host_url(s: str) -> bool:
    """`naver.com`, `www.naver.com/path`, `localhost:8000`처럼 스킴만 빠진 주소인가.
    `javascript:alert(1)`·`mailto:a@b.c`·`data:...`처럼 다른 스킴이거나, 공백·사용자 정보(@)가 있거나,
    점이 없는 한 단어(`abc`)면 아니다 — 그런 입력은 지금처럼 거부한다."""
    if not s or "://" in s or any(c.isspace() for c in s):
        return False
    host, _, port = re.split(r"[/?#]", s, maxsplit=1)[0].partition(":")
    if port and not port.isdigit():
        return False
    if not host or "@" in host:
        return False
    labels = host.rstrip(".").split(".")
    return (len(labels) > 1 or host.lower() == "localhost") and all(_BARE_HOST_LABEL.fullmatch(p) for p in labels)


def validate_url(raw_url: str) -> str:
    """형식 검사(스킴·호스트)만 한다. 실제로 열어도 되는 주소인지(SSRF)는
    browser_safety.NetworkPolicy가 run_observer 안에서 따로 검사한다.
    사람들이 흔히 넣는 `naver.com`·`www.naver.com`·`//naver.com`은 https://를 붙여 돌려준다(gstack 감사 2026-11-16:
    예전에는 입력란이 type=url이라 브라우저가 "URL을 입력하세요."로만 막았다). 호출하는 쪽은 돌려준 값을 써야 한다."""
    raw_url = (raw_url or "").strip()
    if raw_url.startswith("//"):
        raw_url = "https:" + raw_url
    elif _is_bare_host_url(raw_url):
        raw_url = "https://" + raw_url
    parsed = urlparse(raw_url)
    if parsed.scheme not in ("http", "https"):
        raise ObserverError(
            f"URL은 http:// 또는 https://로 시작해야 합니다: {raw_url!r}"
        )
    if not parsed.netloc:
        raise ObserverError(f"URL에 호스트가 없습니다: {raw_url!r}")
    return raw_url


# ---------------------------------------------------------------------------
# 브라우저 관찰
# ---------------------------------------------------------------------------

# querySelectorAll의 DOM 순서를 그대로 따라 요소별 원본 사실(fact)만 뽑는다.
# 역할 추정, 제외 판정, 중복 제거는 의도적으로 Python 쪽에서 한다(짧은 함수로
# 나눠 테스트하기 쉽게 하기 위함).
_EXTRACTION_JS = r"""
() => {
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

  // 가장 가까운 section/nav/main/header 컨테이너의 aria-label,
  // 없으면 그 컨테이너 안에서 el보다 앞서 나오는 가장 가까운 heading 텍스트.
  // 영역 전체 본문은 절대 반환하지 않는다.
  function findSectionHeading(el) {
    const container = el.closest('section, nav, main, header');
    if (!container) return null;

    const ariaLabel = container.getAttribute('aria-label');
    if (ariaLabel && ariaLabel.trim()) return ariaLabel.trim().slice(0, 120);

    const headings = Array.from(container.querySelectorAll('h1, h2, h3, h4, h5, h6'));
    let candidate = null;
    for (const h of headings) {
      const rel = h.compareDocumentPosition(el);
      const hPrecedesEl = !!(rel & Node.DOCUMENT_POSITION_FOLLOWING);
      if (hPrecedesEl) {
        candidate = h;
      }
    }
    if (!candidate) return null;
    const text = collapseText(candidate.innerText);
    return text ? text.slice(0, 120) : null;
  }

  const nodes = Array.from(document.querySelectorAll('a, button, input, select, textarea'));

  return nodes.map((el) => {
    const tag = el.tagName.toLowerCase();
    const rect = el.getBoundingClientRect();
    const visible = isVisible(el) && reachable(el, rect);  // 숨은 메뉴 안 링크는 '보이지 않음'(D-081)
    const viewportHit = inViewport(rect);

    let hrefRaw = null;
    let href = null;
    let linkBehaviorHint = null;
    if (tag === 'a') {
      hrefRaw = el.getAttribute('href');
      if (hrefRaw !== null) {
        href = el.href || null;
        if (hrefRaw === '#' || hrefRaw === '#none' || hrefRaw === 'javascript:void(0)') {
          linkBehaviorHint = 'possible_toggle';
        }
      }
    }

    let inputType = null;
    if (tag === 'input') {
      const t = el.getAttribute('type');
      inputType = (t ? t : 'text').toLowerCase();
    }

    // input/textarea의 값(value)은 절대 읽지 않는다. text는 a/button/select에만 채운다.
    let text = '';
    if (tag === 'a' || tag === 'button' || tag === 'select') {
      text = collapseText(el.innerText);
    }

    const disabled = !!el.disabled || el.getAttribute('aria-disabled') === 'true';

    return {
      tag: tag,
      explicit_role: el.getAttribute('role'),
      aria_label: el.getAttribute('aria-label'),
      href: href,
      link_behavior_hint: linkBehaviorHint,
      input_type: inputType,
      placeholder: el.getAttribute('placeholder'),
      autocomplete_raw: el.getAttribute('autocomplete'),
      text: text,
      disabled: disabled,
      visible: visible,
      in_viewport: viewportHit,
      bounding_box: {
        x: rect.x,
        y: rect.y,
        width: rect.width,
        height: rect.height,
      },
      section_heading: findSectionHeading(el),
      // D-107: 글자·aria-label이 없을 때 이름의 다른 출처(안의 이미지 alt, title, svg 제목)와 머리말·주 메뉴 안인지
      name_hint: (!text && !el.getAttribute('aria-label') && (tag === 'a' || tag === 'button')) ? (function () {
        const img = el.querySelector('img[alt]'), st = el.querySelector('svg title');
        return collapseText((img && img.getAttribute('alt')) || el.getAttribute('title') || (st && st.textContent) || '') || null;
      })() : null,
      in_nav: !!el.closest('nav, header, [role=navigation], [role=menubar], [role=menu]'),
    };
  });
}
"""


# 본문 근거(content_blocks) 추출. elements 추출(_EXTRACTION_JS)과는 완전히
# 별개의 JS 함수다 — 기존 로직을 건드리지 않기 위해 헬퍼 함수를 일부러
# 다시 정의한다(isVisible/inViewport/collapseText가 작아서 중복 비용이 낮다).
#
# 루트 우선순위: main -> article -> [role="main"] -> body(위가 하나도 없을 때만).
# 가장 먼저 매칭되는 단계만 쓰고, 그 단계에 여러 개가 있으면(예: article 여러 개)
# 전부 별도 루트로 처리한다(root_index로 구분, heading 추적은 Python에서
# root_index별로 독립적으로 한다).
#
# 중첩된 target 태그(예: <li>바깥 <p>안쪽</p></li>)는 ownText()가 하위의
# target 태그로 내려가지 않고 멈춰서, 같은 문장이 두 블록에 중복 수집되지
# 않게 한다 — 안쪽은 별도 블록으로 따로 수집된다.
_CONTENT_EXTRACTION_JS = r"""
() => {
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

  const targetTags = ['h1', 'h2', 'h3', 'h4', 'h5', 'h6', 'p', 'li', 'dt', 'dd'];
  const targetTagSet = new Set(targetTags);
  const excludedAncestorSelector = 'nav, header, footer, aside, script, style, noscript';

  function ownText(el) {
    let result = '';
    (function walk(node) {
      for (const child of node.childNodes) {
        if (child.nodeType === Node.TEXT_NODE) {
          result += child.textContent;
        } else if (child.nodeType === Node.ELEMENT_NODE) {
          const childTag = child.tagName.toLowerCase();
          if (targetTagSet.has(childTag)) {
            continue; // 중첩된 target 태그는 별도 블록으로 수집되므로 건너뛴다
          }
          walk(child);
        }
      }
    })(el);
    return result;
  }

  function findRoots() {
    const trySelectors = ['main', 'article', '[role="main"]'];
    for (const sel of trySelectors) {
      const found = Array.from(document.querySelectorAll(sel));
      if (found.length > 0) return found;
    }
    return [document.body];
  }

  const roots = findRoots();
  const out = [];

  roots.forEach((root, rootIndex) => {
    const candidates = Array.from(root.querySelectorAll(targetTags.join(',')));
    for (const el of candidates) {
      if (el.closest(excludedAncestorSelector)) {
        continue;
      }
      const rect = el.getBoundingClientRect();
      out.push({
        root_index: rootIndex,
        tag: el.tagName.toLowerCase(),
        text: collapseText(ownText(el)),
        visible: isVisible(el),
        in_viewport: inViewport(rect),
        bounding_box: {
          x: rect.x,
          y: rect.y,
          width: rect.width,
          height: rect.height,
        },
      });
    }
  });

  return out;
}
"""


_INTERACTIVE_COUNT_JS = """() => [...document.querySelectorAll('a[href],button,input,select,textarea,[role=button],[role=link],[role=tab],[role=menuitem]')]
  .filter(e => { const r = e.getBoundingClientRect(); return r.width > 0 && r.height > 0; }).length"""
STABLE_MAX_MS, STABLE_POLL_MS = 4_000, 300


def wait_until_stable(page, max_ms: int = STABLE_MAX_MS, poll_ms: int = STABLE_POLL_MS) -> dict:
    """누를 수 있는 요소 수가 두 번 연속 같고 0보다 클 때까지(최대 max_ms) 기다린다. 그 사이 페이지가 옮겨 가면(읽기 오류) 계속 기다린다.
    2026-11-23 gov.kr: 열린 뒤 1~2초 동안 plus.gov.kr로 네 번 옮겨 가, 1초 뒤에 읽으면 빈 화면(요소 0개)이었다(D-071). 실행기의 wait_render_stable과 같은 기준."""
    import time as _t

    t0, counts = _t.perf_counter(), []
    while True:
        try:
            counts.append(int(page.evaluate(_INTERACTIVE_COUNT_JS)))
        except PlaywrightError:
            counts.append(-1)
        stable = len(counts) >= 2 and counts[-1] == counts[-2] and counts[-1] > 0
        if stable or (_t.perf_counter() - t0) * 1000 >= max_ms:
            break
        page.wait_for_timeout(poll_ms)
    try:
        page.wait_for_load_state("load", timeout=NAVIGATION_TIMEOUT_MS)  # 마지막으로 옮겨 간 페이지의 로딩
    except PlaywrightError:
        pass
    return {"waited_ms": round((_t.perf_counter() - t0) * 1000), "counts": counts[-8:], "stable": stable}


def _navigated_away(err: Exception) -> bool:
    """읽는 도중 페이지가 다른 주소로 넘어가 실행 문맥이 사라진 오류인가(Playwright 문구)."""
    text = str(err)
    return "Execution context was destroyed" in text or "because of a navigation" in text


def extract_with_retry(page, policy=None) -> tuple:
    """첫 화면의 요소·본문·제목을 읽는다. 읽는 도중 사이트가 스스로 이동하면(2026-11-23 gov.kr 3회) 로딩을 기다렸다가
    한 번만 다시 읽는다(D-069). 두 번째도 실패하면 그 오류를 그대로 낸다. 반환: (요소, 본문 후보, 제목, 이동 전 주소 또는 None)"""
    before = page.url
    try:
        return page.evaluate(_EXTRACTION_JS), page.evaluate(_CONTENT_EXTRACTION_JS), page.title(), None
    except PlaywrightError as e:
        if not _navigated_away(e):
            raise
    try:
        page.wait_for_load_state("load", timeout=NAVIGATION_TIMEOUT_MS)
    except PlaywrightTimeoutError:
        pass
    page.wait_for_timeout(RENDER_SETTLE_MS)
    if policy is not None:  # 넘어간 주소도 안전 정책을 다시 확인한다
        decision = browser_safety.check_final_url(page, policy)
        if not decision.allowed:
            raise ObserverError(f"읽는 도중 이동한 주소가 정책상 허용되지 않습니다({decision.reason}): "
                                f"{browser_safety.redact_url(page.url)}")
    return page.evaluate(_EXTRACTION_JS), page.evaluate(_CONTENT_EXTRACTION_JS), page.title(), before


def _observe_page(browser, url: str, headless: bool, policy=None, guard_log=None, audit_mode: str = "basic") -> dict:
    # 실행마다 새 컨텍스트(쿠키·저장소 격리), 다운로드 금지, 모든 요청에 네트워크 가드.
    context = browser.new_context(
        viewport={"width": VIEWPORT_WIDTH, "height": VIEWPORT_HEIGHT},
        accept_downloads=False,
    )
    if policy is not None:
        browser_safety.install_network_guard(context, policy, guard_log)
    page = context.new_page()

    try:
        response = page.goto(
            url, wait_until="domcontentloaded", timeout=NAVIGATION_TIMEOUT_MS
        )
    except PlaywrightTimeoutError as e:
        raise ObserverError(
            f"페이지 접속이 {NAVIGATION_TIMEOUT_MS // 1000}초 안에 끝나지 않았습니다"
            f"(navigation timeout): {url}"
        ) from e
    except PlaywrightError as e:
        raise ObserverError(f"페이지에 접속할 수 없습니다: {url}\n원본 오류: {e}") from e

    if response is not None and response.status >= 400:
        raise ObserverError(
            f"페이지가 오류 상태를 반환했습니다: HTTP {response.status} {url}"
        )

    # load 상태까지 짧게 더 기다리되, 안 되더라도 치명적으로 보지 않는다.
    # networkidle은 쓰지 않는다 — 계속 폴링하는 사이트에서는 끝나지 않을 수 있다.
    try:
        page.wait_for_load_state("load", timeout=NAVIGATION_TIMEOUT_MS)
    except PlaywrightTimeoutError:
        pass

    # 짧고 제한된 렌더링 대기. 모든 동적 콘텐츠 로딩 완료를 보장하지 않는다.
    page.wait_for_timeout(RENDER_SETTLE_MS)

    render = wait_until_stable(page)

    if policy is not None:
        final_decision = browser_safety.check_final_url(page, policy)
        if not final_decision.allowed:
            raise ObserverError(
                f"리다이렉트 후 최종 주소가 정책상 허용되지 않습니다({final_decision.reason}): "
                f"{browser_safety.redact_url(page.url)}"
            )

    raw_elements, raw_content_candidates, title, moved_from = extract_with_retry(page, policy)
    final_url = page.url
    # D-071: 첫 화면이 자동화 차단 화면이면 관찰을 멈춘다(실행기와 같은 판정). 차단 화면을 과제 찾기에 넘기지 않는다
    try:
        text_head = page.evaluate("() => (document.body && document.body.innerText || '').slice(0, 2000)")
    except PlaywrightError:
        text_head = ""
    blocked = browser_safety.detect_automation_block(title, text_head, len(raw_elements or []))
    if blocked:
        raise ObserverError(f"사이트가 자동 접속을 막는 화면을 보였습니다(자동화 차단: {blocked}): "
                            f"{browser_safety.redact_url(final_url)}")
    # D-100: 관찰 첫 화면도 실행 단계 화면과 같은 가림 정책(입력칸 회색). 예전에는 가리지 않았다
    screenshot_bytes = screen_privacy.masked_png(page)

    # UXA-01: 화면·접근성 규칙 검사(기능 플래그, 기본 꺼짐). 같은 페이지에서 재기만 하고, 실패해도 관찰은 계속한다
    ui_audit_raw = None
    if ui_audit.enabled():
        try:
            ui_audit_raw = ui_audit.collect(page, ui_audit.masked_jpeg, mode=audit_mode)
        except Exception as e:  # noqa: BLE001
            ui_audit_raw = {"schema": ui_audit.SCHEMA, "axe": {"status": "error", "error": f"collect_failed: {str(e)[:160]}"}}

    if not headless:
        page.wait_for_timeout(HEADED_EXIT_WAIT_MS)

    return {
        "raw_elements": raw_elements,
        "raw_content_candidates": raw_content_candidates,
        "final_url": final_url,
        "moved_during_observe_from": moved_from,  # D-069: 읽는 도중 이동했으면 이동 전 주소(아니면 None)
        "render_wait": render,  # D-071: 첫 화면이 안정될 때까지 기다린 시간·요소 수
        "title": title,
        "screenshot_bytes": screenshot_bytes,
        "ui_audit": ui_audit_raw,
    }


def _browser_launch_error_message(e: Exception) -> str:
    return (
        "Chromium 실행에 실패했습니다. 브라우저가 설치되지 않았을 수 있습니다.\n"
        "다음 명령으로 설치하세요: python -m playwright install chromium\n"
        f"원본 오류: {e}"
    )


# ---------------------------------------------------------------------------
# 요소 가공: 역할 추정 / 제외 판정 / 중복 제거
# ---------------------------------------------------------------------------


def clean_text(raw: str) -> str:
    return _WHITESPACE_RE.sub(" ", raw or "").strip()


def estimate_role(tag: str, input_type, explicit_role) -> str:
    """태그와 input type만으로 기본 role을 추정하는 짧은 함수.

    명시된 ARIA role이 있으면 그것을 그대로 쓰고, 없으면 태그/타입 기반
    기본값을 쓴다. 이 값은 추정이며 사이트가 명시한 사실이 아니다.
    """
    if explicit_role:
        return explicit_role
    if tag == "input":
        return INPUT_TYPE_ROLE.get(input_type or "text", "textbox")
    return DEFAULT_ROLE_BY_TAG.get(tag, tag)


def is_sensitive_autocomplete(autocomplete_raw: str) -> bool:
    """명세에 나열된 토큰만으로 민감한 autocomplete인지 검사하는 짧은 함수.

    모든 민감 요소를 탐지한다고 보장하지 않으며, 추측 기반의 복잡한 분류는
    하지 않는다 — section-*, shipping, billing 접두 토큰만 건너뛴다.
    """
    tokens = (autocomplete_raw or "").lower().split()
    for t in tokens:
        if t.startswith("section-"):
            continue
        if t in AUTOCOMPLETE_PREFIX_TO_IGNORE:
            continue
        if t in SENSITIVE_AUTOCOMPLETE_EXACT:
            return True
        if t.startswith("cc-"):
            return True
        if t.startswith("tel"):
            return True
        if t == "email":
            return True
        if t.startswith("address-line") or t.startswith("address-level"):
            return True
        if t.startswith("bday"):
            return True
    return False


def determine_exclusion_reasons(raw: dict, clean_text_value: str) -> list:
    """해당될 수 있는 모든 제외 사유를 모아서 반환한다(대표 사유 선택은 별도 함수)."""
    reasons = []
    tag = raw["tag"]
    input_type = raw.get("input_type")

    if tag == "input" and input_type == "password":
        reasons.append("password_input")

    pii_input_type = tag == "input" and input_type in ("email", "tel")
    if pii_input_type or is_sensitive_autocomplete(raw.get("autocomplete_raw") or ""):
        reasons.append("sensitive_autocomplete")

    if tag == "input" and input_type == "hidden":
        reasons.append("hidden_input")

    if raw.get("disabled"):
        reasons.append("disabled")

    if not raw.get("visible"):
        reasons.append("not_visible")

    if not raw.get("in_viewport"):
        reasons.append("outside_viewport")

    name_fields = (
        clean_text_value,
        raw.get("aria_label"),
        raw.get("placeholder"),
        raw.get("href"),
    )
    if not any(name_fields):
        reasons.append("empty_name")

    return reasons


def pick_representative_reason(reasons: list) -> str:
    for r in EXCLUSION_PRIORITY:
        if r in reasons:
            return r
    return reasons[0]


def dedup_elements(candidates: list) -> list:
    """(tag, text, href, aria_label, placeholder)가 모두 같으면 DOM 순서상
    첫 번째만 남긴다. 서로 다른 위치의 동일 요소가 합쳐질 수 있다."""
    seen = set()
    result = []
    for el in candidates:
        key = (el["tag"], el["text"], el["href"], el["aria_label"], el["placeholder"])
        if key in seen:
            continue
        seen.add(key)
        result.append(el)
    return result


def process_raw_elements(raw_elements: list) -> tuple:
    candidates = []
    excluded = []

    for raw in raw_elements:
        clean = clean_text(raw.get("text") or "")
        reasons = determine_exclusion_reasons(raw, clean)
        if reasons:
            excluded.append(
                {"tag": raw["tag"], "excluded_reason": pick_representative_reason(reasons)}
            )
            continue

        candidates.append(
            {
                "tag": raw["tag"],
                "role": estimate_role(
                    raw["tag"], raw.get("input_type"), raw.get("explicit_role")
                ),
                "text": clean,
                "aria_label": raw.get("aria_label"),
                "href": raw.get("href"),
                "input_type": raw.get("input_type"),
                "placeholder": raw.get("placeholder"),
                "visible": raw["visible"],
                "in_viewport": raw["in_viewport"],
                "bounding_box": raw.get("bounding_box"),
                "section_heading": raw.get("section_heading"),
                "name_hint": raw.get("name_hint"),
                "in_nav": bool(raw.get("in_nav")),
                "is_interactive": True,
                "link_behavior_hint": raw.get("link_behavior_hint"),
            }
        )

    deduped = dedup_elements(candidates)

    elements = []
    for i, el in enumerate(deduped, start=1):
        elements.append({"element_id": f"E-{i:04d}", **el})

    return elements, excluded


# ---------------------------------------------------------------------------
# 본문 근거(content_blocks) 가공
#
# elements와 완전히 다른 수집 범위다: 초기 viewport 상호작용 요소가 아니라
# 렌더링된 문서 전체에서 검색용으로 쓸 본문 문장을 모은다(rendered_document_text).
# ---------------------------------------------------------------------------


def dedup_content_blocks(candidates: list) -> list:
    """(tag, text, heading)이 모두 같으면 첫 번째만 남긴다."""
    seen = set()
    result = []
    for b in candidates:
        key = (b["tag"], b["text"], b["heading"])
        if key in seen:
            continue
        seen.add(key)
        result.append(b)
    return result


def process_raw_content_blocks(raw_candidates: list) -> list:
    """root_index별로 독립적으로 '가장 최근에 본 heading'을 추적하면서
    본문 블록을 만든다. heading 추적에는 실제로 결과에 남는(보이고, 텍스트가
    있는) heading만 사용한다 — 숨겨진 heading이 다음 문단의 제목으로
    잘못 붙는 일을 막기 위함이다.
    """
    candidates = []
    last_heading_by_root: dict = {}

    for raw in raw_candidates:
        root_index = raw["root_index"]
        text = clean_text(raw.get("text") or "")
        visible = raw["visible"]
        tag = raw["tag"]

        heading = last_heading_by_root.get(root_index)

        if visible and text and _HEADING_TAG_RE.match(tag):
            last_heading_by_root[root_index] = text

        if not visible or not text:
            continue

        candidates.append(
            {
                "tag": tag,
                "text": text,
                "heading": heading,
                "visible": visible,
                "in_viewport": raw["in_viewport"],
                "bounding_box": raw.get("bounding_box"),
            }
        )

    deduped = dedup_content_blocks(candidates)

    blocks = []
    for i, b in enumerate(deduped, start=1):
        blocks.append({"content_id": f"C-{i:04d}", **b})

    return blocks


# ---------------------------------------------------------------------------
# 저장
# ---------------------------------------------------------------------------


def make_run_id() -> str:
    ts = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%f") + "Z"
    suffix = uuid.uuid4().hex[:8]
    return f"{ts}_{suffix}"


def _write_json_atomic(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_name(path.name + ".tmp")
    with open(tmp_path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    os.replace(tmp_path, path)


def save_run_result(
    project_root: Path, run_id: str, result: dict, screenshot_bytes: bytes
) -> Path:
    """스크린숏 -> 실행별 JSON -> 최신 JSON 순서로 저장한다.

    이 순서가 중요하다: 앞의 두 단계가 성공한 뒤에만 최상위
    data/evidence.json을 갱신해서, 실패했을 때 이전 성공 결과가
    그대로 남아 있게 한다.
    """
    run_dir = project_root / "data" / "runs" / run_id
    run_dir.mkdir(parents=True, exist_ok=True)

    screenshot_path = run_dir / "screenshot.png"
    screenshot_path.write_bytes(screenshot_bytes)

    run_json_path = run_dir / "evidence.json"
    _write_json_atomic(run_json_path, result)

    latest_path = project_root / "data" / "evidence.json"
    _write_json_atomic(latest_path, result)

    return run_dir


# ---------------------------------------------------------------------------
# 오케스트레이션
# ---------------------------------------------------------------------------


def run_observer(raw_url: str, headless: bool, project_root: Path, policy=None, audit_mode: str = "basic") -> dict:
    """audit_mode: 규칙 검사 범위(basic|detailed, D-100). 규칙 검사 플래그가 꺼져 있으면 쓰지 않는다."""
    url = validate_url(raw_url)
    policy = policy or browser_safety.default_policy()
    try:
        policy.require(url)
    except browser_safety.UnsafeUrlError as e:
        raise ObserverError(str(e)) from e
    guard_log = browser_safety.GuardLog()

    with sync_playwright() as p:
        try:
            browser = p.chromium.launch(headless=headless)
        except Exception as e:
            raise ObserverError(_browser_launch_error_message(e)) from e

        try:
            # 첫 화면이 열린 직후 스스로 다른 주소로 한 번 더 넘어가는 사이트(예: 정부24)는 읽는 도중
            # 문서가 바뀌어 실패할 수 있다. 그 경우만 한 번 다시 연다(다른 오류는 그대로 실패)
            for attempt in (1, 2):
                try:
                    page_data = _observe_page(browser, url, headless, policy, guard_log, audit_mode)
                    break
                except Exception as e:  # noqa: BLE001
                    if attempt == 2 or "Execution context was destroyed" not in str(e):
                        raise
        finally:
            # 관찰 도중 오류가 나도 브라우저는 항상 정리한다.
            browser.close()

    elements, excluded = process_raw_elements(page_data["raw_elements"])
    content_blocks = process_raw_content_blocks(page_data["raw_content_candidates"])
    run_id = make_run_id()

    result = {
        "run_id": run_id,
        "page": {
            "url": page_data["final_url"],
            "title": page_data["title"],
            "captured_at": datetime.now(timezone.utc).isoformat(),
            "viewport": {"width": VIEWPORT_WIDTH, "height": VIEWPORT_HEIGHT},
            "observation_scope": "initial_viewport",
            "content_scope": "rendered_document_text",
            "screenshot_path": f"data/runs/{run_id}/screenshot.png",
            "screenshot_policy": screen_privacy.POLICY,
            **({"moved_during_observe_from": page_data["moved_during_observe_from"]}
               if page_data.get("moved_during_observe_from") else {}),
            "render_wait": page_data.get("render_wait"),
        },
        "network_guard": guard_log.summary(),
        "elements": elements,
        "excluded_elements": excluded,
        "content_blocks": content_blocks,
    }

    try:
        run_dir = save_run_result(project_root, run_id, result, page_data["screenshot_bytes"])
        audit = page_data.get("ui_audit")
        if audit:  # UXA-01: 규칙 검사 원자료(해석은 화면을 그릴 때 ui_audit.analyze가 한다)
            mobile = audit.pop("_mobile_png", None)
            if mobile:
                (run_dir / "screenshot_mobile.jpg").write_bytes(mobile)
                audit["mobile_screenshot_path"] = f"data/runs/{run_id}/screenshot_mobile.jpg"
            audit["page"] = {"url": page_data["final_url"], "title": page_data["title"], "captured_at": result["page"]["captured_at"]}
            _write_json_atomic(run_dir / "ui_audit.json", audit)
    except OSError as e:
        raise ObserverError(
            f"결과 저장에 실패했습니다(저장 권한/디스크 문제일 수 있음): {e}"
        ) from e

    return {
        "run_id": run_id,
        "run_dir": run_dir,
        "element_count": len(elements),
        "excluded_count": len(excluded),
        "content_block_count": len(content_blocks),
    }


# ---------------------------------------------------------------------------
# CLI 진입점
# ---------------------------------------------------------------------------


def main(argv=None) -> int:
    # Windows 콘솔이 UTF-8이 아닌 코드페이지를 쓰면 한글 출력이 깨질 수 있어 방어적으로 맞춘다.
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")
        except (AttributeError, ValueError):
            pass

    args = parse_args(argv)
    project_root = Path(__file__).resolve().parents[1]

    try:
        outcome = run_observer(args.url, headless=args.headless, project_root=project_root)
    except ObserverError as e:
        print(f"[실패] {e}", file=sys.stderr)
        print(
            "이번 실행의 새 결과는 저장되지 않았으며 기존 evidence.json은 "
            "이전 성공 결과입니다.",
            file=sys.stderr,
        )
        return 1
    except Exception as e:  # noqa: BLE001 - 예상 못한 오류도 실패로 보고하고 종료한다
        print(f"[실패] 예상하지 못한 오류: {e}", file=sys.stderr)
        print(
            "이번 실행의 새 결과는 저장되지 않았으며 기존 evidence.json은 "
            "이전 성공 결과입니다.",
            file=sys.stderr,
        )
        return 1

    print("[성공] 관찰 완료")
    print(f"  run_id: {outcome['run_id']}")
    print(f"  요소 수: {outcome['element_count']}개 (제외 {outcome['excluded_count']}개)")
    print(f"  본문 블록 수: {outcome['content_block_count']}개")
    print(f"  실행별 저장 위치: {outcome['run_dir']}")
    print(f"  최신 결과: {project_root / 'data' / 'evidence.json'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
