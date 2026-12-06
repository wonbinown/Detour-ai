"""화면·접근성 규칙 검사(UXA-01). 관찰 단계에서 이미 연 첫 화면에서 LLM 없이 측정만 한다.

두 부분으로 나뉜다.
- collect(page): 관찰기(observer)가 연 Playwright 페이지에서 원자료를 모은다. 페이지를 새로 열지 않는다.
  1) axe-core(고정 버전, src/vendor/axe_core)로 WCAG 2.x A·AA 규칙을 돌린다. 2) DOM·계산된 스타일로 axe가 다루지 않는
  것(글자 잘림·겹침·긴 줄·작은 글자·없는 앵커·가로 넘침·모바일 설정)을 잰다. 3) 창 폭만 320px(WCAG 1.4.10 기준 폭)과
  390px(휴대폰 크기)로 줄여 다시 잰다. 휴대폰 브라우저를 흉내 내지는 않는다(화면에 그렇게 밝힌다).
  어떤 단계가 실패해도 관찰은 멈추지 않는다. 실패한 단계는 '검사하지 못함'으로 남는다(통과로 보지 않는다).
- analyze(raw): 원자료 → 평가 항목별 결과(순수 함수, 테스트 대상). 원자료를 저장하고 화면을 그릴 때 해석하므로
  해석 규칙을 고쳐도 예전 기록을 다시 그릴 수 있다.

원칙(CLAUDE.md 1·4·6, D-064): 측정한 사실과 판단을 나눈다. 점수·등급을 만들지 않는다. axe의 '위반'도 화면에는
'문제 후보'로만 쓴다(예외·맥락을 사람이 확인해야 한다). 'needs review'(incomplete)는 확인 필요로, 검사하지 못한 것은
검사하지 못함으로 둔다. 입력칸의 값은 읽지 않고, 요소 글자에 전자우편·전화번호 모양이 있으면 가린다.
"""
from __future__ import annotations

import hashlib
import os
import re
import time
from functools import lru_cache
from pathlib import Path

from . import screen_privacy

AXE_DIR = Path(__file__).resolve().parent / "vendor" / "axe_core"
AXE_VERSION = "4.14.1"
AXE_SHA256 = "29348999450cdf2849a8e70b7912fc2da85a849da39c0d0d5394f51d4a9ed95c"
AXE_TAGS = ["wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "wcag22aa"]
AXE_TIMEOUT_MS = 25_000
STAGE_BUDGET_S = 45          # 이 시간을 넘으면 남은 단계(모바일)를 건너뛴다(관찰 전체 시간을 지킨다)
REFLOW_WIDTH = 320           # WCAG 2.2 1.4.10 Reflow: 세로 스크롤 콘텐츠는 320 CSS px 폭에서 가로 스크롤 없이
MOBILE = {"width": 390, "height": 844}
MAX_NODES = 8                # 규칙 하나에 남기는 요소 수(전체 수는 따로 센다)
SCHEMA = "ui_audit_v1"
# 기본·상세 진단(D-100, 실측 2026-12-05): axe 70개 규칙 중 이 두 규칙만 사이트의 CSS 파일·동영상을 더 받아 오며 최대 10초씩 기다린다
# (KRDS 실측 10.0초씩). 나머지 68개는 다섯 사이트에서 0.2~0.6초. 그래서 기본 진단은 이 둘을 빼고 추가 내려받기(preload) 없이 돌리고,
# 상세 진단에서만 3초 상한으로 따로 돌린다. 320px·390px 모바일 검사(약 1초 + 화면 저장)도 상세 진단에서만 한다.
PRELOAD_RULES = ["css-orientation-lock", "no-autoplay-audio"]
PRELOAD_TIMEOUT_MS = 3_000
MODES = ("basic", "detailed")


def _flag(name: str) -> bool:
    return screen_privacy.flag_on(name)


def enabled() -> bool:
    """기능 플래그(기본 진단의 규칙 검사). D-103부터 기본 켜짐, 환경 변수 0으로 끈다. Sandbox에는 DETOUR_DIAGNOSIS_* 변수가 그대로 넘어간다."""
    return _flag("DETOUR_DIAGNOSIS_UI_AUDIT")


def detailed_available() -> bool:
    """상세 진단을 고를 수 있는지(규칙 검사가 켜져 있고 DETOUR_DIAGNOSIS_DETAILED도 켜져 있을 때). D-103부터 기본 켜짐."""
    return enabled() and _flag("DETOUR_DIAGNOSIS_DETAILED")


def mode_of(diag: dict | None) -> str:
    """진단의 모드. 기록이 없으면 basic."""
    m = (diag or {}).get("mode")
    return m if m in MODES else "basic"


@lru_cache(maxsize=1)
def axe_source() -> str | None:
    """고정한 axe.min.js. 파일이 없거나 해시가 다르면 None(검사하지 않는다)."""
    try:
        data = (AXE_DIR / "axe.min.js").read_bytes()
    except OSError:
        return None
    if hashlib.sha256(data).hexdigest() != AXE_SHA256:
        return None
    return data.decode("utf-8")


# ── 브라우저 안에서 도는 코드 ─────────────────────────────────────────────

# 요소 하나를 화면 표시용으로: 짧은 선택자, 보이는 이름(가림 처리), 창 기준 위치, 첫 화면 안인지.
_HELPERS_JS = r"""
const __dx = (() => {
  // 전화번호: 국내 번호 모양(0으로 시작, 2~3묶음)과 국제 번호(+국가번호)만. 연도 범위(2001-2026) 같은 숫자는 가리지 않는다
  const MAIL = /[\w.+-]+@[\w-]+\.[\w.]+/g, PHONE = /(?:\+\d{1,3}[\s-]?\d{1,4}[\s-]?\d{3,4}[\s-]?\d{4}|\b0\d{1,2}[\s.-]?\d{3,4}[\s.-]?\d{4}\b|\b1[5-9]\d{2}-\d{4}\b)/g;
  const clean = (s) => String(s || '').replace(/\s+/g, ' ').trim().replace(MAIL, '(가림)').replace(PHONE, '(가림)').slice(0, 60);
  const name = (el) => {
    if (!el || el.nodeType !== 1) return '';
    const t = (el.tagName || '').toLowerCase();
    if (t === 'input' || t === 'textarea' || t === 'select') return clean(el.getAttribute('aria-label') || el.getAttribute('placeholder') || el.getAttribute('title') || '');
    if (t === 'img') return clean(el.getAttribute('alt') || '');
    return clean(el.innerText || el.textContent || el.getAttribute('aria-label') || el.getAttribute('title') || '');
  };
  const sel = (el) => {
    const parts = [];
    for (let n = el, d = 0; n && n.nodeType === 1 && d < 4; n = n.parentElement, d++) {
      let p = n.tagName.toLowerCase();
      if (n.id && /^[A-Za-z][\w-]{0,40}$/.test(n.id)) { parts.unshift(p + '#' + n.id); break; }
      const cls = Array.from(n.classList || []).filter((c) => /^[A-Za-z][\w-]{0,30}$/.test(c)).slice(0, 2);
      if (cls.length) p += '.' + cls.join('.');
      parts.unshift(p);
    }
    return parts.join(' > ');
  };
  const box = (el) => {
    const r = el.getBoundingClientRect();
    return [Math.round(r.left * 10) / 10, Math.round(r.top * 10) / 10, Math.round(r.width * 10) / 10, Math.round(r.height * 10) / 10];
  };
  const inView = (b) => b[2] > 0 && b[3] > 0 && b[0] < innerWidth && b[1] < innerHeight && b[0] + b[2] > 0 && b[1] + b[3] > 0;
  const shown = (el) => {
    for (let n = el; n && n.nodeType === 1; n = n.parentElement) {
      const s = getComputedStyle(n);
      if (s.display === 'none' || s.visibility === 'hidden' || parseFloat(s.opacity) === 0) return false;
      if (n.getAttribute('aria-hidden') === 'true') return false;
    }
    const r = el.getBoundingClientRect();
    return r.width > 0 && r.height > 0;
  };
  // 화면 낭독기 전용으로 일부러 숨긴 글자(sr-only 류): 1~2px 상자, clip rect, clip-path inset(50%)
  const srOnly = (el) => {
    const r = el.getBoundingClientRect(), s = getComputedStyle(el);
    if (r.width <= 2 || r.height <= 2) return true;
    if (/rect\(\s*0/.test(s.clip) || /inset\(\s*50%/.test(s.clipPath)) return true;
    return false;
  };
  const info = (el, extra) => { const b = box(el); return Object.assign({sel: sel(el), tag: el.tagName.toLowerCase(), text: name(el), box: b, in_view: inView(b)}, extra || {}); };
  return {clean, name, sel, box, inView, shown, srOnly, info};
})();
"""

_AXE_RUN_JS = r"""
async ([tags, onlyRules, maxNodes, timeoutMs, disableRules, preload]) => {
  if (!window.axe) return {status: 'error', error: 'axe_not_loaded'};
  const opts = {resultTypes: ['violations', 'incomplete'], iframes: false, selectors: true, ancestry: false, xpath: false, preload: preload};
  if (onlyRules) opts.runOnly = {type: 'rule', values: onlyRules}; else opts.runOnly = {type: 'tag', values: tags};
  if (disableRules && disableRules.length) opts.rules = Object.fromEntries(disableRules.map((r) => [r, {enabled: false}]));
  const timer = new Promise((res) => setTimeout(() => res({status: 'error', error: 'timeout'}), timeoutMs));
  const run = window.axe.run(document, opts).then((r) => {
    const keep = (rule) => ({
      id: rule.id, impact: rule.impact, tags: rule.tags, help: rule.help, count: rule.nodes.length,
      nodes: rule.nodes.slice(0, maxNodes).map((n) => {
        let el = null;
        try { el = typeof n.target[0] === 'string' ? document.querySelector(n.target[0]) : null; } catch (e) { el = null; }
        const base = el ? __dx.info(el) : {sel: String(n.target[0] || '').slice(0, 120), tag: '', text: '', box: null, in_view: false};
        const data = (n.any || []).concat(n.all || [], n.none || []).map((c) => c.data).filter((d) => d && typeof d === 'object')[0] || null;
        const pick = data ? {fg: data.fgColor, bg: data.bgColor, ratio: data.contrastRatio, expected: data.expectedContrastRatio,
                             font_size: data.fontSize, font_weight: data.fontWeight, message_key: data.messageKey,
                             min_offset: data.minOffset, closest_offset: data.closestOffset, width: data.width, height: data.height} : null;
        if (pick) Object.keys(pick).forEach((k) => pick[k] === undefined && delete pick[k]);
        return Object.assign(base, {impact: n.impact, data: pick});
      }),
    });
    return {status: 'ok', version: window.axe.version, violations: r.violations.map(keep), incomplete: r.incomplete.map(keep),
            passes: r.passes.map((x) => x.id), inapplicable: r.inapplicable.map((x) => x.id)};
  }).catch((e) => ({status: 'error', error: String(e && e.message || e).slice(0, 200)}));
  return Promise.race([run, timer]);
}
"""

# axe가 다루지 않는 화면 측정. 첫 화면을 중심으로, 개수는 모두 세고 표시용 요소는 몇 개만 남긴다.
_MEASURE_JS = r"""
(maxItems) => {
  const H = __dx, out = {};
  const de = document.documentElement, body = document.body || de;
  const mv = document.querySelector('meta[name="viewport" i]');
  out.doc = {inner_width: innerWidth, inner_height: innerHeight, scroll_width: Math.max(de.scrollWidth, body.scrollWidth),
             scroll_height: Math.max(de.scrollHeight, body.scrollHeight), lang: de.getAttribute('lang'),
             meta_viewport: mv ? String(mv.getAttribute('content') || '').slice(0, 200) : null,
             overflow_x: getComputedStyle(de).overflowX + '/' + getComputedStyle(body).overflowX};
  const all = Array.from(document.querySelectorAll('body *')).slice(0, 6000);
  out.element_count = all.length;

  // 1) 글자 잘림: 직접 글자를 가진 요소가 overflow hidden/clip으로 자기 내용보다 작다
  const clipped = []; let clippedTotal = 0;
  for (const el of all) {
    const own = Array.from(el.childNodes).some((n) => n.nodeType === 3 && n.textContent.trim().length > 1);
    if (!own) continue;
    const s = getComputedStyle(el);
    const hx = /hidden|clip/.test(s.overflowX), hy = /hidden|clip/.test(s.overflowY);
    if (!hx && !hy) continue;
    if (!H.shown(el) || H.srOnly(el)) continue;
    const overX = hx && el.scrollWidth > el.clientWidth + 1, overY = hy && el.scrollHeight > el.clientHeight + 2;
    if (!overX && !overY) continue;
    // 글자를 일부러 화면 밖으로 밀어 숨긴 기법(이미지 대체: 아이콘 버튼의 화면 낭독기용 이름)은 잘림이 아니다(gov.uk 검색 버튼, 2026-12-05)
    if (Math.abs(parseFloat(s.textIndent) || 0) >= 100) continue;
    if (overX && /^(button|a)$/i.test(el.tagName) && el.scrollWidth > el.clientWidth * 4) continue;
    const clamp = s.webkitLineClamp && s.webkitLineClamp !== 'none';
    const kind = s.textOverflow === 'ellipsis' ? 'ellipsis' : (clamp ? 'line_clamp' : 'hidden');
    clippedTotal++;
    if (clipped.length < maxItems * 3) clipped.push(H.info(el, {kind, axis: overX ? 'x' : 'y',
      hidden_px: Math.round(overX ? el.scrollWidth - el.clientWidth : el.scrollHeight - el.clientHeight)}));
  }
  out.clipped = {total: clippedTotal, items: clipped};

  // 2) 글자 크기 분포(보이는 글자 수 기준)와 작은 글자 요소
  const sizes = {}; const small = []; let smallChars = 0, chars = 0;
  const walker = document.createTreeWalker(body, NodeFilter.SHOW_TEXT);
  const seen = new Set();
  for (let n = walker.nextNode(), k = 0; n && k < 20000; n = walker.nextNode(), k++) {
    const t = n.textContent.replace(/\s+/g, '');
    if (t.length < 2) continue;
    const el = n.parentElement;
    if (!el || seen.has(el)) continue;
    const tag = el.tagName.toLowerCase();
    if (tag === 'script' || tag === 'style' || tag === 'noscript') continue;
    seen.add(el);
    if (!H.shown(el) || H.srOnly(el)) continue;
    const px = Math.round(parseFloat(getComputedStyle(el).fontSize) * 10) / 10;
    sizes[px] = (sizes[px] || 0) + t.length; chars += t.length;
    if (px < 12) { smallChars += t.length; if (small.length < maxItems * 3) small.push(H.info(el, {font_px: px, chars: t.length})); }
  }
  out.text = {chars, sizes, small_chars: smallChars, small: small};

  // 3) 긴 줄·줄 간격(문단): 글자 수 ÷ 줄 수. 한글·한자·가나가 절반 넘으면 CJK로 센다(WCAG 1.4.8의 40자 기준)
  const lines = [];
  for (const el of document.querySelectorAll('p, li, dd, blockquote')) {
    const t = (el.innerText || '').replace(/\s+/g, ' ').trim();
    if (t.length < 120 || !H.shown(el)) continue;
    const s = getComputedStyle(el), fs = parseFloat(s.fontSize);
    const lh = s.lineHeight === 'normal' ? fs * 1.2 : parseFloat(s.lineHeight);
    const r = el.getBoundingClientRect();
    const n = Math.max(1, Math.round((r.height - parseFloat(s.paddingTop) - parseFloat(s.paddingBottom)) / lh));
    const cjk = (t.match(/[ㄱ-ㆎ가-힣぀-ヿ一-鿿]/g) || []).length / t.length > 0.5;
    if (lines.length < 60) lines.push(H.info(el, {chars: t.length, line_count: n, chars_per_line: Math.round(t.length / n),
      cjk, line_height_ratio: Math.round(lh / fs * 100) / 100, font_px: fs}));
  }
  out.paragraphs = lines;

  // 4) 글자 겹침: 첫 화면의 글자 요소끼리 상자가 크게 겹치고, 겹친 곳 가운데에서 실제로 둘 중 하나가 보인다
  const opaque = (s) => {
    const m = s.backgroundColor.match(/rgba?\(([^)]+)\)/);
    const alpha = m ? (m[1].split(',')[3] === undefined ? 1 : parseFloat(m[1].split(',')[3])) : 0;
    return alpha > 0.1 || s.backgroundImage !== 'none';
  };
  const covered = (el, x, y) => {
    for (const s of document.elementsFromPoint(x, y)) {
      if (s === el || el.contains(s) || s.contains(el)) return false;
      if (/^(img|video|canvas|svg|iframe|picture|object|embed)$/i.test(s.tagName) || opaque(getComputedStyle(s))) return true;
    }
    return true;  // 그 지점에서 자기를 찾지 못했다(화면 밖·숨김)
  };
  const leaves = [];
  for (const el of seen) {
    if (leaves.length >= 300) break;
    if (!H.shown(el) || H.srOnly(el)) continue;
    // 자기 글자(직접 자식 글자 노드)만 잰다: 자식 요소의 숨긴 글자(투명·마우스 올릴 때만 보임)를 부모 상자에 섞지 않는다
    let L = Infinity, T = Infinity, R = -Infinity, B = -Infinity;
    for (const n of el.childNodes) {
      if (n.nodeType !== 3 || !n.textContent.trim()) continue;
      const range = document.createRange(); range.selectNodeContents(n);
      const g = range.getBoundingClientRect();
      if (!g.width || !g.height) continue;
      L = Math.min(L, g.left); T = Math.min(T, g.top); R = Math.max(R, g.right); B = Math.max(B, g.bottom);
    }
    if (!isFinite(L)) continue;
    // 넘침을 가리는 상자(자기 자신·조상) 밖의 글자는 보이지 않으므로 그 상자 안으로 자른다(잘린 글자를 겹침으로 세지 않게)
    for (let p = el; p && p !== document.body; p = p.parentElement) {
      const s = getComputedStyle(p);
      if (s.overflowX === 'visible' && s.overflowY === 'visible') continue;
      const c = p.getBoundingClientRect();
      L = Math.max(L, c.left); T = Math.max(T, c.top); R = Math.min(R, c.right); B = Math.min(B, c.bottom);
    }
    const r = {left: L, top: T, right: R, bottom: B, width: R - L, height: B - T};
    if (r.width < 4 || r.height < 4 || r.bottom < 0 || r.top > innerHeight || r.right < 0 || r.left > innerWidth) continue;
    const cs = getComputedStyle(el);
    if (/rgba\([^)]*,\s*0\)$/.test(cs.color) || parseFloat(cs.fontSize) < 2) continue;  // 투명 글자·0 크기 글자
    // 자기 상자 가운데에서 다른 요소에 덮여 안 보이는 글자는 뺀다. 위에 쌓인 요소가 배경이 투명하면(글자끼리 겹침) 보이는 것으로 본다
    if (covered(el, Math.min(innerWidth - 1, Math.max(0, L + r.width / 2)), Math.min(innerHeight - 1, Math.max(0, T + r.height / 2)))) continue;
    leaves.push({el, r});
  }
  const overlaps = [];
  for (let i = 0; i < leaves.length && overlaps.length < maxItems * 2; i++) {
    for (let j = i + 1; j < leaves.length; j++) {
      const a = leaves[i], b = leaves[j];
      if (a.el.contains(b.el) || b.el.contains(a.el)) continue;
      const w = Math.min(a.r.right, b.r.right) - Math.max(a.r.left, b.r.left);
      const h = Math.min(a.r.bottom, b.r.bottom) - Math.max(a.r.top, b.r.top);
      if (w <= 3 || h <= 3) continue;
      const minArea = Math.min(a.r.width * a.r.height, b.r.width * b.r.height);
      if (w * h < 0.25 * minArea) continue;
      const cx = Math.max(a.r.left, b.r.left) + w / 2, cy = Math.max(a.r.top, b.r.top) + h / 2;
      const top = document.elementFromPoint(cx, cy);
      if (!top || !(a.el.contains(top) || b.el.contains(top) || top.contains(a.el) || top.contains(b.el))) continue;
      overlaps.push({a: H.info(a.el), b: H.info(b.el), box: [Math.round(cx - w / 2), Math.round(cy - h / 2), Math.round(w), Math.round(h)]});
      if (overlaps.length >= maxItems * 2) break;
    }
  }
  out.overlaps = overlaps;

  // 5) 같은 문서 안 앵커 링크(#id)가 가리키는 곳이 없다. #, #!, #/ 는 스크립트·주소 라우터가 쓰므로 따로 센다
  const missing = [], scripted = [];
  for (const a of document.querySelectorAll('a[href]')) {
    const h = a.getAttribute('href').trim();
    if (!H.shown(a)) continue;
    // 스크립트가 처리하는 링크: href="#", javascript:, 또는 onclick 속성이 있는 #이름 링크(국내 사이트의 href="#this" 방식)
    if (h === '#' || /^javascript:/i.test(h) || (h.startsWith('#') && a.hasAttribute('onclick'))) { if (scripted.length < 200) scripted.push(H.info(a, {href: h.slice(0, 40)})); continue; }
    if (!h.startsWith('#') || h.startsWith('#!') || h.startsWith('#/')) continue;
    let id = h.slice(1); try { id = decodeURIComponent(id); } catch (e) { /* 그대로 */ }
    if (id === 'top') continue;  // 브라우저가 문서 맨 위로 보내는 예약 이름(HTML 표준)
    if (document.getElementById(id) || document.getElementsByName(id).length) continue;
    if (missing.length < maxItems * 3) missing.push(H.info(a, {href: h.slice(0, 80)}));
  }
  out.anchors = {missing, scripted_count: scripted.length};
  return out;
}
"""

# 창 폭에서 넘치는 요소: 오른쪽 끝이 창보다 넓다. 가로 스크롤 상자 안·고정 위치(서랍 메뉴)·회전 목록(넘침을 가리는 부모)은 뺀다.
_OVERFLOW_JS = r"""
(maxItems) => {
  const H = __dx, de = document.documentElement, body = document.body || de;
  const vw = innerWidth, scrollW = Math.max(de.scrollWidth, body.scrollWidth);
  const EX = /^(table|img|video|canvas|svg|iframe|pre|code|picture|object|embed|map)$/;
  const offenders = [];
  let total = 0;
  for (const el of Array.from(document.querySelectorAll('body *')).slice(0, 6000)) {
    const r = el.getBoundingClientRect();
    if (r.right <= vw + 1 || r.width === 0 || r.height === 0) continue;
    if (!H.shown(el)) continue;
    let skip = false, exempt = EX.test(el.tagName.toLowerCase()) ? el.tagName.toLowerCase() : null;
    for (let p = el.parentElement; p && p !== body && p !== de; p = p.parentElement) {
      const s = getComputedStyle(p);
      if (/auto|scroll|hidden|clip/.test(s.overflowX)) { skip = true; break; }   // 그 상자가 넘침을 맡는다(가로 스크롤 상자·회전 목록)
      if (!exempt && EX.test(p.tagName.toLowerCase())) exempt = p.tagName.toLowerCase();
    }
    if (skip) continue;
    const pos = getComputedStyle(el).position;
    if (pos === 'fixed') continue;
    // 넘치는 조상이 이미 있으면 그 조상만 센다
    let parentOver = false;
    for (let p = el.parentElement; p && p !== body; p = p.parentElement) {
      if (p.getBoundingClientRect().right > vw + 1 && H.shown(p)) { parentOver = true; break; }
    }
    if (parentOver) continue;
    total++;
    if (offenders.length < maxItems) offenders.push(H.info(el, {right: Math.round(r.right), exempt}));
  }
  return {inner_width: vw, scroll_width: scrollW, overflow_px: Math.max(0, scrollW - vw), offenders, total,
          page_clips_x: /hidden|clip/.test(getComputedStyle(de).overflowX + getComputedStyle(body).overflowX)};
}
"""


# 모바일 화면 저장도 관찰·실행 화면과 같은 가림 정책(src/screen_privacy.py, D-100)
MASK_SELECTOR = screen_privacy.MASK_SELECTOR
MASK_COLOR = screen_privacy.MASK_COLOR
masked_jpeg = screen_privacy.masked_jpeg


def _with_helpers(js: str) -> str:
    """함수 식 앞에 도우미를 붙인다(페이지 전역을 건드리지 않게 함수 안에서 정의)."""
    body = js.strip()
    # (args) => { ... } 를 감싸서 도우미를 같은 범위에 둔다
    return f"(arg) => {{ {_HELPERS_JS} return ({body})(arg); }}"


def _load_axe(page) -> str | None:
    """axe를 페이지에 싣는다. <script> 태그를 넣지 않고 평가로 싣는다(사이트의 CSP가 막지 않게). 실패 사유를 돌려준다."""
    src = axe_source()
    if not src:
        return "axe_missing_or_hash_mismatch"
    try:
        page.evaluate("(src) => { (0, eval)(src); return !!window.axe; }", src)
    except Exception as e:  # noqa: BLE001
        return f"axe_load_failed: {str(e)[:120]}"
    return None


def _run_axe(page, only_rules=None, disable=None, preload=False) -> dict:
    """preload=False: 사이트의 CSS·동영상을 더 받아 오지 않는다(기본). 상세 진단의 두 규칙만 timeout 3초로 받는다."""
    err = _load_axe(page) if not _has_axe(page) else None
    if err:
        return {"status": "error", "error": err}
    js = _with_helpers(_AXE_RUN_JS)
    try:
        return page.evaluate(js, [AXE_TAGS, only_rules, MAX_NODES, AXE_TIMEOUT_MS, disable or [], preload])
    except Exception as e:  # noqa: BLE001
        return {"status": "error", "error": str(e)[:200]}


def _has_axe(page) -> bool:
    try:
        return bool(page.evaluate("() => !!window.axe"))
    except Exception:  # noqa: BLE001
        return False


def _stage(out: dict, name: str, fn):
    t0 = time.monotonic()
    try:
        out[name] = fn()
    except Exception as e:  # noqa: BLE001 — 한 단계가 실패해도 관찰은 계속한다
        out[name] = {"status": "error", "error": str(e)[:200]}
    out.setdefault("timings_ms", {})[name] = int((time.monotonic() - t0) * 1000)


def collect(page, mobile_screenshot=None, mode: str = "basic") -> dict:
    """관찰기가 연 페이지에서 원자료를 모은다. 페이지의 창 크기는 끝나면 원래대로 돌려 둔다.
    mode='basic': axe 68개 규칙(추가 내려받기 없음) + DOM 측정 + PC 가로 넘침. 'detailed': 여기에 느린 두 규칙(3초 상한)과
    320px·390px 모바일 검사를 더한다(같은 검사를 다시 돌리지 않고 덧붙이기만). mobile_screenshot(page) -> bytes 를 주면
    상세 진단에서 390px 화면을 찍어 raw['_mobile_png']에 담는다(저장은 부르는 쪽)."""
    mode = mode if mode in MODES else "basic"
    started = time.monotonic()
    vp = page.viewport_size or {"width": 1280, "height": 800}
    raw: dict = {"schema": SCHEMA, "mode": mode, "axe_version": AXE_VERSION, "axe_tags": AXE_TAGS,
                 "viewports": {"desktop": vp}, "mobile_method": "same_page_resized"}
    _stage(raw, "axe", lambda: _run_axe(page, disable=PRELOAD_RULES, preload=False))
    _stage(raw, "measure", lambda: page.evaluate(_with_helpers(_MEASURE_JS), MAX_NODES))
    _stage(raw, "overflow_desktop", lambda: page.evaluate(_with_helpers(_OVERFLOW_JS), MAX_NODES))
    if mode == "basic":
        raw["duration_ms"] = int((time.monotonic() - started) * 1000)
        return raw
    raw["viewports"].update({"reflow": {"width": REFLOW_WIDTH, "height": vp["height"]}, "mobile": MOBILE})
    _stage(raw, "axe_preload", lambda: _run_axe(page, only_rules=PRELOAD_RULES,
                                                preload={"assets": ["cssom", "media"], "timeout": PRELOAD_TIMEOUT_MS}))
    if time.monotonic() - started > STAGE_BUDGET_S:
        raw["skipped"] = ["reflow", "mobile"]
    else:
        try:
            page.set_viewport_size({"width": REFLOW_WIDTH, "height": vp["height"]})
            page.wait_for_timeout(400)
            _stage(raw, "overflow_reflow", lambda: page.evaluate(_with_helpers(_OVERFLOW_JS), MAX_NODES))
            page.set_viewport_size(MOBILE)
            page.wait_for_timeout(400)
            _stage(raw, "mobile_axe", lambda: _run_axe(page, ["target-size"]))
            _stage(raw, "mobile_measure", lambda: page.evaluate(_with_helpers(_MEASURE_JS), MAX_NODES))
            if mobile_screenshot is not None:
                try:
                    raw["_mobile_png"] = mobile_screenshot(page)
                except Exception:  # noqa: BLE001
                    pass
        finally:
            try:
                page.set_viewport_size(vp)
            except Exception:  # noqa: BLE001
                pass
    raw["duration_ms"] = int((time.monotonic() - started) * 1000)
    return raw


# ── 원자료 → 평가 항목 ─────────────────────────────────────────────────────

# 평가 항목. guides는 공식 지침 카드 ID(src/knowledge/ux_cards_*.json). 기준 번호로 바로 잇는다(검색하지 않는다).
# nature: norm(접근성 규범 기준 A·AA) · norm_aaa(규범이지만 AAA, 권장) · design(디자인 권고) · fact(측정 사실, 공식 기준 없음)
ITEMS = {
    "A11Y-CONTRAST": {"area": "readability", "title": "글자와 배경의 명도 대비", "criteria": ["1.4.3"], "nature": "norm",
                      "guides": ["WCAG22-1.4.3-CONTRAST"],
                      "why": "대비가 낮은 글자는 저시력 사용자, 햇빛 아래 휴대폰 화면, 오래된 모니터에서 읽기 어렵습니다.",
                      "fix": "글자색이나 배경색을 바꿔 대비를 4.5:1(큰 글자는 3:1) 이상으로 맞춥니다.",
                      "exceptions": "큰 글자(24px 이상, 굵은 글씨 약 18.7px 이상)는 3:1이면 됩니다. 로고, 비활성 요소, 장식용 글자, "
                                    "보이지 않는 글자는 기준에서 빠집니다. 배경이 이미지·그라데이션이면 자동 계산이 안 되어 '확인 필요'로 둡니다."},
    "A11Y-IMG-ALT": {"area": "a11y", "title": "이미지 대체 텍스트", "criteria": ["1.1.1"], "nature": "norm",
                     "guides": ["WCAG22-1.1.1-NON-TEXT"],
                     "why": "화면 낭독기 사용자는 대체 텍스트가 없는 이미지의 내용을 알 수 없습니다.",
                     "fix": "뜻이 있는 이미지에는 내용을 설명하는 alt를, 꾸밈용 이미지에는 alt=\"\"를 넣습니다.",
                     "exceptions": "꾸밈용 이미지는 빈 alt(alt=\"\")가 맞습니다. alt가 있어도 내용이 맞는지는 사람이 확인해야 합니다."},
    "A11Y-NAME": {"area": "interaction", "title": "버튼·링크의 접근 가능한 이름", "criteria": ["4.1.2", "2.4.4"], "nature": "norm",
                  "guides": ["WCAG22-4.1.2-NAME-ROLE-VALUE", "WCAG22-2.4.4-LINK-PURPOSE"],
                  "why": "이름이 없는 버튼·링크는 화면 낭독기에서 '버튼'이라고만 읽혀 무엇을 하는지 알 수 없습니다.",
                  "fix": "아이콘만 있는 버튼·링크에 aria-label을 넣거나, 안의 이미지에 뜻을 담은 alt를 넣습니다.",
                  "exceptions": "이름이 있어도 그 이름이 목적을 잘 설명하는지는 자동으로 알 수 없습니다."},
    "A11Y-LABEL": {"area": "a11y", "title": "입력칸 레이블", "criteria": ["1.3.1", "3.3.2", "4.1.2"], "nature": "norm",
                   "guides": ["WCAG22-3.3.2-LABELS", "WCAG22-1.3.1-INFO-RELATIONSHIPS"],
                   "why": "이름이 연결되지 않은 입력칸은 화면 낭독기 사용자가 무엇을 입력해야 하는지 알기 어렵습니다.",
                   "fix": "입력칸마다 <label for>로 이름을 연결하거나, 보이는 이름이 없다면 aria-label을 넣습니다.",
                   "exceptions": "placeholder만 있는 입력칸은 이름으로 인정되지 않는 경우가 많습니다. 검색창 하나뿐인 화면은 버튼 이름으로 뜻이 전해질 수 있습니다."},
    "A11Y-TITLE": {"area": "a11y", "title": "페이지 제목", "criteria": ["2.4.2"], "nature": "norm",
                   "guides": ["WCAG22-2.4.2-PAGE-TITLED"], "why": "브라우저 탭·검색 결과·화면 낭독기에서 어떤 페이지인지 구분하기 어렵습니다.",
                                                           "fix": "이 페이지가 하는 일과 사이트 이름을 함께 적은 <title>을 넣습니다.",
                   "exceptions": "제목이 있어도 내용을 잘 설명하는지는 사람이 확인해야 합니다."},
    "A11Y-LANG": {"area": "a11y", "title": "페이지 언어 지정", "criteria": ["3.1.1"], "nature": "norm",
                  "guides": ["WCAG22-3.1.1-LANGUAGE"], "why": "언어가 지정되지 않으면 화면 낭독기가 한국어를 다른 언어 발음으로 읽을 수 있습니다.",
                                                       "fix": "<html lang=\"ko\">처럼 본문 언어를 지정합니다.",
                  "exceptions": "lang 값이 실제 본문 언어와 맞는지는 사람이 확인해야 합니다."},
    "A11Y-TARGET": {"area": "interaction", "title": "누를 곳의 크기", "criteria": ["2.5.8"], "nature": "norm",
                    "guides": ["WCAG22-2.5.8-TARGET-SIZE"],
                    "why": "작고 붙어 있는 누를 곳은 손이 떨리거나 손가락이 굵은 사용자가 잘못 누르기 쉽습니다.",
                    "fix": "누를 수 있는 영역을 24×24px 이상으로 넓히거나, 이웃한 누를 곳과 간격을 둡니다.",
                    "exceptions": "주변 간격이 충분함, 같은 기능의 큰 요소가 따로 있음, 문장 속 링크, 브라우저 기본 컨트롤, "
                                  "크기가 꼭 필요한 경우는 기준에서 빠집니다. axe는 간격 예외를 계산하고, 나머지는 사람이 확인합니다."},
    "A11Y-ZOOM": {"area": "mobile", "title": "화면 확대 막힘", "criteria": ["1.4.4"], "nature": "norm",
                  "guides": ["WCAG22-1.4.4-RESIZE-TEXT"],
                  "why": "확대를 막으면 저시력 사용자가 휴대폰에서 글자를 키워 읽을 수 없습니다.",
                  "fix": "meta viewport에서 user-scalable=no와 maximum-scale 제한을 뺍니다.",
                  "exceptions": "일부 브라우저는 이 설정을 무시하고 확대를 허용하지만, 다른 브라우저 사용자는 확대할 수 없습니다."},
    "A11Y-ARIA": {"area": "a11y", "title": "ARIA 속성과 요소 역할", "criteria": ["4.1.2"], "nature": "norm",
                  "guides": ["WCAG22-4.1.2-NAME-ROLE-VALUE"], "why": "잘못된 ARIA는 화면 낭독기에 엉뚱한 역할·상태를 알려 오히려 혼란을 줍니다.",
                                                              "fix": "잘못된 ARIA 속성·역할을 고치거나, 같은 일을 하는 기본 HTML 요소를 씁니다.",
                  "exceptions": "화면 낭독기로 실제로 어떻게 들리는지는 사람이 확인해야 합니다."},
    "A11Y-STRUCTURE": {"area": "a11y", "title": "목록·표·틀의 구조", "criteria": ["1.3.1"], "nature": "norm",
                       "guides": ["WCAG22-1.3.1-INFO-RELATIONSHIPS"], "why": "구조가 코드에 없으면 화면 낭독기 사용자는 목록·표의 관계를 알 수 없습니다.",
                                                                      "fix": "목록은 ul/ol 안에 li로, 표 제목은 th로, iframe에는 title을 둡니다.",
                       "exceptions": "구조가 맞아도 읽는 순서가 자연스러운지는 사람이 확인해야 합니다."},
    "A11Y-BYPASS": {"area": "navigation", "title": "반복 영역 건너뛰기", "criteria": ["2.4.1"], "nature": "norm",
                    "guides": ["WCAG22-2.4.1-BYPASS"], "why": "키보드 사용자는 페이지마다 같은 메뉴를 하나하나 지나야 본문에 닿습니다.",
                                                       "fix": "본문 바로가기 링크를 맨 앞에 두거나, main·nav 같은 구역 요소를 씁니다.",
                    "exceptions": "구역 요소(main 등)가 있으면 충족으로 볼 수 있습니다."},
    "A11Y-LINK-DISTINCT": {"area": "interaction", "title": "문장 속 링크를 색으로만 구분", "criteria": ["1.4.1"], "nature": "norm",
                           "guides": ["WCAG22-1.4.1-USE-OF-COLOR"], "why": "색을 구분하기 어려운 사용자는 문장 속 링크를 알아보지 못할 수 있습니다.",
                                                                    "fix": "문장 속 링크에 밑줄을 두거나, 주변 글자와 3:1 이상 대비를 줍니다.",
                           "exceptions": "마우스를 올렸을 때·초점이 갔을 때 밑줄이 생기면 충족으로 보는 경우가 있습니다."},
    "A11Y-KEYBOARD": {"area": "a11y", "title": "키보드로 닿지 않는 스크롤 영역", "criteria": ["2.1.1"], "nature": "norm",
                      "guides": ["WCAG22-2.1.1-KEYBOARD"], "why": "마우스를 쓰지 못하는 사용자는 그 상자 안의 내용을 볼 수 없습니다.",
                                                           "fix": "스크롤되는 상자에 tabindex=\"0\"을 주거나 안에 초점이 갈 수 있는 요소를 둡니다.",
                      "exceptions": "키보드 조작 전체를 검사한 것이 아닙니다. 초점 이동 순서·초점 표시는 사람이 확인해야 합니다."},
    "A11Y-OTHER": {"area": "a11y", "title": "그 밖의 접근성 규칙", "criteria": [], "nature": "norm", "guides": [],
                   "why": "자동 검사 규칙이 접근성 문제 가능성을 알렸습니다.",
                   "fix": "규칙 설명(axe)을 보고 해당 요소를 고칩니다.", "exceptions": "규칙별 예외는 axe 규칙 설명을 확인합니다."},
    "RESP-REFLOW": {"area": "mobile", "title": "좁은 화면(320px)에서 가로 스크롤", "criteria": ["1.4.10"], "nature": "norm",
                    "guides": ["WCAG22-1.4.10-REFLOW", "KRDS-RESIZE-RESPONSIVE"],
                    "why": "화면을 크게 확대하거나 좁은 화면으로 보는 사용자는 글을 읽으려고 좌우로 계속 밀어야 합니다.",
                    "fix": "고정 너비(width: 1000px 등)를 max-width: 100%와 유연한 배치로 바꿔 320px 폭에서도 한 줄로 흐르게 합니다.",
                    "exceptions": "표·지도·도표·동영상·게임·도구 막대처럼 2차원 배치가 꼭 필요한 부분은 가로 스크롤이 허용됩니다. "
                                  "이 검사는 같은 페이지의 창 폭만 줄였습니다(휴대폰 브라우저 흉내 아님). 휴대폰에서는 모바일 전용 주소로 "
                                  "보내는 사이트라도, PC 화면을 400%로 확대한 사용자에게는 이 결과가 그대로 해당합니다."},
    "RESP-DESKTOP-SCROLL": {"area": "layout", "title": "PC 화면(1280px)에서 가로 스크롤", "criteria": [], "nature": "fact", "guides": [],
                            "why": "일반 PC 화면에서도 내용 일부가 오른쪽 밖으로 밀려 보이지 않을 수 있습니다.",
                            "fix": "창보다 넓은 요소의 너비를 줄이거나 넘침을 상자 안에서 처리합니다.",
                            "exceptions": "가로로 넓은 표·도표를 일부러 넓게 둔 경우일 수 있습니다."},
    "RESP-META-VIEWPORT": {"area": "mobile", "title": "모바일 화면 설정(meta viewport) 없음", "criteria": [], "nature": "design",
                           "guides": ["KRDS-RESIZE-RESPONSIVE"],
                           "why": "휴대폰에서 PC 화면이 통째로 작게 보여 확대·이동해야 읽을 수 있습니다.",
                           "fix": "<meta name=\"viewport\" content=\"width=device-width, initial-scale=1\">을 head에 넣고 좁은 화면 배치를 확인합니다.",
                           "exceptions": "모바일 전용 주소(m.사이트)로 따로 보내는 사이트라면 이 페이지에는 필요 없을 수 있습니다."},
    "READ-CLIPPED": {"area": "readability", "title": "상자에 잘려 안 보이는 글자", "criteria": [], "nature": "fact", "guides": [],
                     "why": "잘린 부분에 중요한 안내가 있으면 사용자가 그 정보를 놓칩니다.",
                     "fix": "고정 높이·너비를 풀거나, 줄임표로 줄인다면 전체 글자를 볼 방법(툴팁·상세 화면)을 둡니다.",
                     "exceptions": "말줄임표(…)나 몇 줄 제한은 의도한 디자인일 수 있습니다. 잘린 부분이 중요한 정보인지는 사람이 확인해야 합니다."},
    "READ-OVERLAP": {"area": "readability", "title": "서로 겹친 글자", "criteria": [], "nature": "fact", "guides": [],
                     "why": "글자가 겹치면 두 문장 모두 읽기 어려워집니다.",
                     "fix": "겹친 요소의 위치(position·margin 음수 값)를 고쳐 글자가 겹치지 않게 합니다.",
                     "exceptions": "배지·말풍선처럼 일부러 겹친 장식일 수 있습니다. 스크린샷의 표시 위치를 보고 사람이 확인합니다."},
    "READ-SMALL-TEXT": {"area": "readability", "title": "작은 글자", "criteria": [], "nature": "design", "guides": ["KRDS-TYPO-BODY-SIZE"],
                        "why": "작은 글자는 노안·저시력 사용자와 휴대폰 사용자가 읽기 어렵습니다.",
                        "fix": "본문 글자는 16px 이상으로 두고, 12px보다 작은 글자는 날짜·주석처럼 덜 중요한 정보에만 씁니다.",
                        "exceptions": "WCAG에는 최소 글자 크기 기준이 없습니다. 16px은 한국 공공 서비스용 KRDS의 권고라 민간 사이트에는 참고 기준입니다. "
                                      "저작권 표기·주석처럼 덜 중요한 글자는 작아도 될 수 있습니다."},
    "READ-LINE-LENGTH": {"area": "readability", "title": "한 줄이 너무 긴 문단", "criteria": ["1.4.8"], "nature": "norm_aaa",
                         "guides": ["WCAG22-1.4.8-VISUAL-PRESENTATION"],
                         "why": "한 줄이 너무 길면 다음 줄 시작을 찾기 어려워 읽는 속도가 떨어집니다.",
                         "fix": "문단 상자에 max-width를 두어 한 줄 글자 수를 줄입니다(한글 40자, 영문 80자 이내 권장).",
                         "exceptions": "WCAG 1.4.8은 AAA(가장 높은 수준) 기준이라 대부분의 사이트에 요구되지 않습니다. 참고로만 봅니다."},
    "READ-LINE-HEIGHT": {"area": "readability", "title": "문단 줄 간격이 좁음", "criteria": ["1.4.8"], "nature": "norm_aaa",
                         "guides": ["WCAG22-1.4.8-VISUAL-PRESENTATION", "KRDS-TYPO-LINE-HEIGHT"],
                         "why": "줄 간격이 좁으면 줄을 건너뛰거나 같은 줄을 다시 읽기 쉽습니다(난독증 사용자에게 특히).",
                         "fix": "문단의 line-height를 글자 크기의 1.5배 이상으로 둡니다.",
                         "exceptions": "WCAG 1.4.8은 AAA 기준이라 참고로만 봅니다. 제목·한 줄짜리 글자는 대상이 아닙니다."},
    "NAV-ANCHOR-MISSING": {"area": "navigation", "title": "가리키는 곳이 없는 페이지 안 링크(#)", "criteria": [], "nature": "fact", "guides": [],
                           "why": "누른 링크가 아무 데도 가지 않으면 사용자는 고장 난 것으로 생각할 수 있습니다.",
                           "fix": "링크의 #이름과 같은 id를 가진 요소를 두거나, 링크 주소를 고칩니다.",
                           "exceptions": "스크립트가 눌렀을 때 처리하는 링크일 수 있습니다. 직접 눌러 보고 확인합니다."},
}

AREA_TEXT = {"readability": "가독성", "layout": "화면 구성", "interaction": "버튼·링크", "navigation": "메뉴·이동",
             "a11y": "접근성", "mobile": "모바일"}
NATURE_TEXT = {"norm": "접근성 규범 기준(WCAG 2.2)", "norm_aaa": "접근성 규범 기준 중 AAA(권장 수준)",
               "design": "디자인 권고", "fact": "화면 측정 사실(직접 대응하는 공식 기준 없음)"}
STATUS_TEXT = {"candidate": "문제 후보", "needs_review": "사람 확인 필요", "pass": "검사한 범위에서 문제 없음",
               "not_applicable": "해당 요소 없음", "not_checked": "검사하지 못함"}
STATUS_ORDER = {"candidate": 0, "needs_review": 1, "not_checked": 2, "pass": 3, "not_applicable": 4}

# axe 규칙 → 평가 항목. 없는 규칙은 A11Y-OTHER로 모은다.
AXE_RULE_ITEM = {
    "color-contrast": "A11Y-CONTRAST",
    **{r: "A11Y-IMG-ALT" for r in ("image-alt", "input-image-alt", "role-img-alt", "svg-img-alt", "area-alt", "object-alt",
                                   "image-redundant-alt", "server-side-image-map")},
    **{r: "A11Y-NAME" for r in ("button-name", "link-name", "input-button-name", "aria-command-name", "summary-name",
                                "frame-focusable-content")},
    **{r: "A11Y-LABEL" for r in ("label", "select-name", "aria-input-field-name", "aria-toggle-field-name", "form-field-multiple-labels",
                                 "label-title-only", "autocomplete-valid")},
    "document-title": "A11Y-TITLE",
    **{r: "A11Y-LANG" for r in ("html-has-lang", "html-lang-valid", "html-xml-lang-mismatch", "valid-lang")},
    "target-size": "A11Y-TARGET",
    **{r: "A11Y-ZOOM" for r in ("meta-viewport", "meta-viewport-large")},
    **{r: "A11Y-STRUCTURE" for r in ("list", "listitem", "definition-list", "dlitem", "th-has-data-cells", "td-headers-attr",
                                     "frame-title", "frame-title-unique", "table-fake-caption", "td-has-header")},
    "bypass": "A11Y-BYPASS",
    "link-in-text-block": "A11Y-LINK-DISTINCT",
    "scrollable-region-focusable": "A11Y-KEYBOARD",
}
# 이 항목은 axe 규칙으로 정한다(규칙이 하나도 돌지 않았으면 검사하지 못함)
AXE_ITEMS = sorted(set(AXE_RULE_ITEM.values()) | {"A11Y-ARIA", "A11Y-OTHER"})


def _axe_item(rule_id: str) -> str:
    if rule_id in AXE_RULE_ITEM:
        return AXE_RULE_ITEM[rule_id]
    if rule_id.startswith("aria-") or rule_id in ("nested-interactive", "duplicate-id-aria", "presentation-role-conflict"):
        return "A11Y-ARIA"
    return "A11Y-OTHER"


def _criteria_from_tags(tags) -> list:
    """axe 태그(wcag143 등) → '1.4.3'. 태그가 기준 번호를 정확히 말해 줄 때만 쓴다."""
    out = []
    for t in tags or []:
        m = re.fullmatch(r"wcag(\d)(\d)(\d{1,2})", t)
        if m:
            out.append(".".join(m.groups()))
    return out


def _level_from_tags(tags) -> str | None:
    tags = set(tags or [])
    if tags & {"wcag2a", "wcag21a", "wcag22a"}:
        return "A"
    if tags & {"wcag2aa", "wcag21aa", "wcag22aa"}:
        return "AA"
    return None


# axe가 대비를 계산하지 못한 이유(incomplete의 messageKey) → 한국어. 없는 키는 그대로 두지 않고 일반 문장으로
CONTRAST_REVIEW = {
    "bgImage": "배경이 이미지라 대비를 계산하지 못했습니다", "bgGradient": "배경이 그라데이션이라 대비를 계산하지 못했습니다",
    "imgNode": "글자 뒤에 이미지가 있어 대비를 계산하지 못했습니다", "bgOverlap": "다른 요소와 겹쳐 배경색을 알 수 없습니다",
    "fgAlpha": "글자색이 반투명이라 대비를 계산하지 못했습니다", "elmPartiallyObscured": "요소 일부가 가려져 있습니다",
    "elmPartiallyObscuring": "요소가 다른 요소를 일부 가립니다", "outsideViewport": "화면 밖에 있어 계산하지 못했습니다",
    "equalRatio": "글자색과 배경색이 같습니다(보이지 않는 글자일 수 있음)", "shortTextContent": "글자가 너무 짧아 글자인지 판단하지 못했습니다",
    "nonBmp": "아이콘 글꼴 문자라 판단하지 못했습니다", "pseudoContent": "가상 요소(::before 등)의 배경을 판단하지 못했습니다",
}


def _node_detail(rule_id: str, n: dict) -> str:
    d = n.get("data") or {}
    if rule_id == "color-contrast" and not d.get("ratio") and d.get("message_key"):
        return CONTRAST_REVIEW.get(d["message_key"], "자동으로 대비를 계산하지 못했습니다")
    if rule_id == "color-contrast" and d.get("ratio"):
        size = f", 글자 {d['font_size']}" if d.get("font_size") else ""
        return f"명도 대비 {d['ratio']}:1 (기준 {d.get('expected') or '4.5:1'}), 글자색 {d.get('fg')}, 배경색 {d.get('bg')}{size}"
    if rule_id == "target-size" and (d.get("width") or d.get("min_offset") or d.get("closest_offset")):
        parts = []
        if d.get("width") and d.get("height"):
            parts.append(f"크기 {round(d['width'], 1)}×{round(d['height'], 1)}px")
        if d.get("closest_offset") is not None:
            parts.append(f"가장 가까운 누를 곳까지 {round(d['closest_offset'], 1)}px")
        return ", ".join(parts)
    return ""


TAG_TEXT = {"table": "표", "ul": "목록", "ol": "목록", "li": "목록 항목", "dl": "정의 목록", "iframe": "틀(iframe)",
            "img": "이미지", "a": "링크", "button": "버튼", "input": "입력칸", "select": "선택 상자", "nav": "메뉴 영역"}


def _ev(n: dict, detail: str = "", viewport: str = "desktop") -> dict:
    tag = (n.get("tag") or "").lower()
    from . import text_tidy

    kind = TAG_TEXT.get(tag) or tag
    return {"text": text_tidy.label(n.get("text")) or (f"(글자 없는 {kind} 요소)" if kind else "(글자 없는 요소)"), "tag": n.get("tag") or "", "sel": n.get("sel") or "",
            "box": n.get("box") if n.get("in_view") else None, "detail": detail, "viewport": viewport}


def _item(item_id: str, status: str, fact: str, evidence=None, count: int = 0, *, method: str, basis: str = "measured",
          criteria=None, level=None, rules=None) -> dict:
    d = ITEMS[item_id]
    nature = d["nature"]
    return {"id": item_id, "area": d["area"], "area_text": AREA_TEXT[d["area"]], "title": d["title"], "status": status,
            "status_text": STATUS_TEXT[status], "basis": basis, "method": method, "fact": fact,
            "evidence": evidence or [], "count": count, "criteria": criteria if criteria is not None else d["criteria"],
            "level": level or ("AAA" if nature == "norm_aaa" else None), "nature": nature, "nature_text": NATURE_TEXT[nature],
            "exceptions": d["exceptions"], "why": d.get("why") or "", "fix": d["fix"], "guides": list(d["guides"]), "rules": rules or []}


def _merge_axe(axe: dict | None, extra: dict | None) -> dict | None:
    """상세 진단의 느린 두 규칙 결과를 기본 axe 결과에 합친다(규칙이 겹치지 않으므로 그대로 이어 붙임)."""
    if not axe or axe.get("status") != "ok" or not extra or extra.get("status") != "ok":
        return axe
    out = dict(axe)
    for k in ("violations", "incomplete", "passes", "inapplicable"):
        out[k] = list(axe.get(k) or []) + list(extra.get(k) or [])
    return out


def _axe_items(axe: dict | None, mobile_axe: dict | None) -> list:
    if not axe or axe.get("status") != "ok":
        reason = (axe or {}).get("error") or "검사를 실행하지 않았습니다"
        return [_item(i, "not_checked", f"자동 접근성 검사(axe-core)를 실행하지 못했습니다({reason}).", method="axe-core",
                      basis="axe") for i in AXE_ITEMS if i != "A11Y-OTHER"]
    groups: dict = {}

    def add(kind, rule, viewport):
        item = _axe_item(rule["id"])
        g = groups.setdefault(item, {"violations": [], "incomplete": [], "viewports": set()})
        g[kind].append((rule, viewport))
        g["viewports"].add(viewport)

    for r in axe.get("violations") or []:
        add("violations", r, "desktop")
    for r in axe.get("incomplete") or []:
        add("incomplete", r, "desktop")
    if mobile_axe and mobile_axe.get("status") == "ok":
        for r in mobile_axe.get("violations") or []:
            add("violations", r, "mobile")
        for r in mobile_axe.get("incomplete") or []:
            add("incomplete", r, "mobile")
    ran = set(axe.get("passes") or []) | {r["id"] for r in (axe.get("violations") or []) + (axe.get("incomplete") or [])}
    applicable_items = {_axe_item(r) for r in ran}
    inapplicable_items = {_axe_item(r) for r in axe.get("inapplicable") or []}
    out = []
    for item_id in AXE_ITEMS:
        g = groups.get(item_id)
        if g and (g["violations"] or g["incomplete"]):
            kind = "violations" if g["violations"] else "incomplete"
            rules = g[kind]
            # 같은 규칙이 PC·휴대폰 폭 양쪽에서 나오면 PC 결과로 센다(같은 요소를 두 번 세지 않게). 휴대폰 폭에만 있으면 그것을 쓴다
            desktop_ids = {r["id"] for r, vp in rules if vp == "desktop"}
            counted = [(r, vp) for r, vp in rules if vp == "desktop" or r["id"] not in desktop_ids]
            evidence, count, tags = [], 0, []
            for rule, vp in counted:
                count += rule.get("count") or 0
                tags += rule.get("tags") or []
                for n in rule.get("nodes") or []:
                    if len(evidence) < 8:
                        evidence.append(_ev(n, _node_detail(rule["id"], n), vp))
            vps = {vp for _, vp in counted}
            where = " (휴대폰 폭 390px)" if vps == {"mobile"} else ""
            also = sorted({r["id"] for r, vp in rules if vp == "mobile" and r["id"] in desktop_ids})
            if also:
                where += ". 휴대폰 폭 390px에서도 같은 결과가 나왔습니다"
            if kind == "violations":
                fact = f"자동 검사에서 요소 {count}개가 기준을 충족하지 않는 것으로 나왔습니다{where}."
                status = "candidate"
            else:
                fact = f"자동 검사로 판단할 수 없어 사람이 확인해야 하는 요소가 {count}개 있습니다{where}."
                status = "needs_review"
            crit = sorted(set(_criteria_from_tags(tags))) or ITEMS[item_id]["criteria"]
            out.append(_item(item_id, status, fact, evidence, count, method=f"axe-core {axe.get('version') or AXE_VERSION}",
                             basis="axe", criteria=crit, level=_level_from_tags(tags),
                             rules=[{"id": r["id"], "help": r.get("help") or "", "count": r.get("count") or 0, "viewport": vp}
                                    for r, vp in rules]))
        elif item_id in applicable_items:
            out.append(_item(item_id, "pass", "자동 검사한 요소에서 기준에 어긋나는 것을 찾지 못했습니다.",
                             method=f"axe-core {axe.get('version') or AXE_VERSION}", basis="axe"))
        elif item_id in inapplicable_items:
            out.append(_item(item_id, "not_applicable", "이 화면에는 이 규칙을 적용할 요소가 없었습니다.",
                             method=f"axe-core {axe.get('version') or AXE_VERSION}", basis="axe"))
    return out


def body_font_px(paras: list) -> float | None:
    """본문 문단(120자 이상)의 글자 수 가중 중앙값 글자 크기. 문단이 없으면 None."""
    sized = sorted((p["font_px"], p["chars"]) for p in paras if p.get("font_px"))
    if not sized:
        return None
    half, acc = sum(c for _, c in sized) / 2, 0
    for px, c in sized:
        acc += c
        if acc >= half:
            return round(px, 1)
    return round(sized[-1][0], 1)


def _ok(stage) -> bool:
    return isinstance(stage, dict) and stage.get("status") != "error"


def _measure_items(raw: dict) -> list:
    m, out = raw.get("measure"), []
    if not _ok(m):
        why = (m or {}).get("error") or "실행하지 않음"
        for i in ("READ-CLIPPED", "READ-OVERLAP", "READ-SMALL-TEXT", "READ-LINE-LENGTH", "NAV-ANCHOR-MISSING", "RESP-META-VIEWPORT"):
            out.append(_item(i, "not_checked", f"화면 측정을 실행하지 못했습니다({why}).", method="페이지 코드 측정"))
        return out
    meth = "페이지 코드·스타일 측정(PC 1280px)"
    # 잘린 글자: 말줄임·줄 수 제한은 의도한 디자인일 수 있어 확인 필요, 표시 없이 잘린 것만 문제 후보
    clipped = (m.get("clipped") or {}).get("items") or []
    hard = [c for c in clipped if c.get("kind") == "hidden"]
    soft = [c for c in clipped if c.get("kind") != "hidden"]
    if hard:
        out.append(_item("READ-CLIPPED", "candidate",
                         f"글자가 상자보다 길어 말줄임 표시 없이 잘린 요소 {len(hard)}개를 찾았습니다(가려진 길이 최대 {max(c['hidden_px'] for c in hard)}px).",
                         [_ev(c, f"{'가로' if c['axis'] == 'x' else '세로'}로 {c['hidden_px']}px 가려짐") for c in hard[:8]], len(hard), method=meth))
    elif soft:
        out.append(_item("READ-CLIPPED", "needs_review", f"말줄임표(…)나 줄 수 제한으로 글자를 줄인 요소 {len(soft)}개가 있습니다. 의도한 디자인인지 확인이 필요합니다.",
                         [_ev(c, "말줄임" if c["kind"] == "ellipsis" else "줄 수 제한") for c in soft[:8]], len(soft), method=meth))
    else:
        out.append(_item("READ-CLIPPED", "pass", "상자에 잘린 글자를 찾지 못했습니다.", method=meth))

    ov = m.get("overlaps") or []
    if ov:
        out.append(_item("READ-OVERLAP", "needs_review", f"첫 화면에서 글자 상자가 크게 겹친 곳 {len(ov)}군데를 찾았습니다.",
                         [{"text": f"‘{o['a']['text'] or '(글자)'}’ ↔ ‘{o['b']['text'] or '(글자)'}’", "tag": o["a"].get("tag", ""),
                           "sel": o["a"].get("sel", ""), "box": o.get("box"), "detail": "겹친 영역", "viewport": "desktop"} for o in ov[:8]],
                         len(ov), method=meth + ", 첫 화면 글자 요소끼리 비교"))
    else:
        out.append(_item("READ-OVERLAP", "pass", "첫 화면에서 서로 겹친 글자를 찾지 못했습니다.", method=meth + ", 첫 화면 글자 요소끼리 비교"))

    t = m.get("text") or {}
    chars, small_chars = t.get("chars") or 0, t.get("small_chars") or 0
    paras = m.get("paragraphs") or []
    body = body_font_px(paras)
    body_note = (f" 본문 문단(120자 이상 {len(paras)}개)의 대표 글자 크기는 {body}px입니다(KRDS 권고 16px 이상)." if body else "")
    if not chars:
        out.append(_item("READ-SMALL-TEXT", "not_applicable", "보이는 글자를 찾지 못했습니다.", method=meth))
    elif small_chars or (body and body < 16):
        share = round(small_chars / chars * 100, 1)
        smallest = min(s["font_px"] for s in t.get("small") or [{"font_px": body or 0}])
        head = (f"보이는 글자 {chars:,}자 중 {small_chars:,}자({share}%)가 12px보다 작습니다(가장 작은 글자 {smallest}px)."
                if small_chars else "12px보다 작은 글자는 없습니다.")
        ev = [_ev(s, f"{s['font_px']}px, {s['chars']}자") for s in sorted(t.get("small") or [], key=lambda s: s["font_px"])[:8]]
        if not ev and body:
            ev = [_ev(p, f"{p['font_px']}px 문단") for p in paras if p.get("font_px") and p["font_px"] < 16][:4]
        out.append(_item("READ-SMALL-TEXT", "needs_review", head + body_note, ev, len(t.get("small") or []) or len(ev), method=meth))
    else:
        out.append(_item("READ-SMALL-TEXT", "pass", f"보이는 글자 {chars:,}자가 모두 12px 이상입니다.{body_note}", method=meth))

    longp = [p for p in paras if p["chars_per_line"] > (40 if p.get("cjk") else 80) and p["line_count"] >= 2]
    tight = [p for p in paras if p["line_count"] >= 2 and p["line_height_ratio"] < 1.5]
    if not paras:
        out.append(_item("READ-LINE-LENGTH", "not_applicable", "120자 이상인 문단이 없었습니다.", method=meth))
    else:
        if longp:
            out.append(_item("READ-LINE-LENGTH", "needs_review",
                             f"120자 이상 문단 {len(paras)}개 중 {len(longp)}개가 한 줄 권장 글자 수(한글 40자·영문 80자)를 넘습니다.",
                             [_ev(p, f"한 줄 약 {p['chars_per_line']}자, {p['line_count']}줄") for p in longp[:8]], len(longp), method=meth))
        else:
            out.append(_item("READ-LINE-LENGTH", "pass", f"120자 이상 문단 {len(paras)}개의 한 줄 글자 수가 권장 범위 안입니다.", method=meth))
        if tight:
            out.append(_item("READ-LINE-HEIGHT", "needs_review",
                             f"여러 줄 문단 중 {len(tight)}개의 줄 간격이 글자 크기의 1.5배보다 좁습니다.",
                             [_ev(p, f"줄 간격 {p['line_height_ratio']}배") for p in tight[:8]], len(tight), method=meth))

    a = m.get("anchors") or {}
    if a.get("missing"):
        # 가리키는 요소가 없다는 것은 측정 사실이지만, 스크립트가 눌림을 처리하는지는 코드만으로 알 수 없다(국내 사이트의 href="#this"
        # 방식은 대개 스크립트로 동작한다). 그래서 문제 후보가 아니라 '사람 확인 필요'로 둔다(실사이트 확인 2026-12-05)
        out.append(_item("NAV-ANCHOR-MISSING", "needs_review", f"#이름으로 페이지 안을 가리키지만 그 이름의 요소가 없는 링크 {len(a['missing'])}개를 찾았습니다. "
                         "스크립트가 처리하는 링크인지 직접 눌러 확인이 필요합니다.",
                         [_ev(x, f"주소 {x['href']}") for x in a["missing"][:8]], len(a["missing"]), method="페이지 코드 측정(링크 주소와 문서 안 id 대조)"))
    else:
        out.append(_item("NAV-ANCHOR-MISSING", "pass", "페이지 안 링크(#이름)가 가리키는 요소가 모두 있습니다.", method="페이지 코드 측정(링크 주소와 문서 안 id 대조)"))

    doc = m.get("doc") or {}
    if doc.get("meta_viewport") is None:
        out.append(_item("RESP-META-VIEWPORT", "candidate",
                         "head에 meta viewport 설정이 없습니다. 휴대폰 브라우저는 이 경우 PC 폭으로 그린 뒤 축소해 보여 줍니다.",
                         method="페이지 코드 측정(meta 요소 확인)"))
    elif "width=device-width" not in doc["meta_viewport"].replace(" ", "").lower():
        out.append(_item("RESP-META-VIEWPORT", "needs_review", f"meta viewport가 ‘{doc['meta_viewport']}’입니다(width=device-width가 없음).",
                         method="페이지 코드 측정(meta 요소 확인)"))
    else:
        out.append(_item("RESP-META-VIEWPORT", "pass", f"meta viewport가 있습니다: ‘{doc['meta_viewport']}’", method="페이지 코드 측정(meta 요소 확인)"))
    return out


def _overflow_items(raw: dict) -> list:
    out = []
    d = raw.get("overflow_desktop")
    if _ok(d) and d:
        if d["overflow_px"] > 1:
            out.append(_item("RESP-DESKTOP-SCROLL", "candidate", f"PC 폭 {d['inner_width']}px에서 문서가 {d['overflow_px']}px 더 넓어 가로 스크롤이 생깁니다.",
                             [_ev(o, f"오른쪽 끝 {o['right']}px") for o in d.get("offenders") or []], d.get("total") or 0,
                             method="창 폭과 문서 너비 비교"))
        else:
            out.append(_item("RESP-DESKTOP-SCROLL", "pass", f"PC 폭 {d['inner_width']}px에서 가로 스크롤이 없습니다.", method="창 폭과 문서 너비 비교"))
    r = raw.get("overflow_reflow")
    if raw.get("mode") == "basic":
        return out  # 기본 진단은 좁은 화면을 재지 않는다(상세 진단 몫). 범위 안내에 한 번만 적는다
    if "reflow" in (raw.get("skipped") or []) or r is None:
        out.append(_item("RESP-REFLOW", "not_checked", "시간 한도 때문에 좁은 화면 검사를 하지 못했습니다." if raw.get("skipped") else "좁은 화면 검사를 하지 못했습니다.",
                         method="창 폭 320px로 줄여 측정"))
    elif not _ok(r):
        out.append(_item("RESP-REFLOW", "not_checked", f"좁은 화면 검사를 하지 못했습니다({r.get('error')}).", method="창 폭 320px로 줄여 측정"))
    else:
        offenders = r.get("offenders") or []
        exempt = [o for o in offenders if o.get("exempt")]
        plain = [o for o in offenders if not o.get("exempt")]
        meth = "같은 페이지의 창 폭을 320px로 줄여 측정(휴대폰 브라우저 흉내 아님)"
        if r["overflow_px"] > 1:
            status = "candidate" if plain or not exempt else "needs_review"
            note = " 넘치는 요소가 표·이미지·도표 같은 예외 대상이라 확인이 필요합니다." if status == "needs_review" else ""
            out.append(_item("RESP-REFLOW", status, f"폭 320px에서 문서가 {r['overflow_px']}px 더 넓어 가로 스크롤이 생깁니다.{note}",
                             [_ev(o, f"오른쪽 끝 {o['right']}px" + (f" (예외 대상 후보: {o['exempt']})" if o.get("exempt") else ""), "reflow")
                              for o in offenders], r.get("total") or 0, method=meth))
        elif r.get("page_clips_x") and plain:
            out.append(_item("RESP-REFLOW", "needs_review",
                             f"폭 320px에서 가로 스크롤은 없지만, 페이지가 넘침을 숨겨 화면 밖으로 잘린 요소 {r.get('total') or len(plain)}개가 있습니다.",
                             [_ev(o, f"오른쪽 끝 {o['right']}px", "reflow") for o in plain], r.get("total") or 0, method=meth))
        else:
            out.append(_item("RESP-REFLOW", "pass", "폭 320px에서 가로 스크롤이 생기지 않았습니다.", method=meth))
    return out


def analyze(raw: dict | None) -> dict | None:
    """원자료 → {items, summary, not_checked, meta}. 원자료가 없으면 None(예전 진단: 화면에 아무것도 그리지 않는다)."""
    if not raw or raw.get("schema") != SCHEMA:
        return None
    items = (_axe_items(_merge_axe(raw.get("axe"), raw.get("axe_preload")), raw.get("mobile_axe"))
             + _measure_items(raw) + _overflow_items(raw))
    # 모바일 글자 크기: 390px에서 12px 미만 글자 비율이 PC보다 늘었으면 같은 항목에 덧붙인다(새 항목을 만들지 않는다)
    mm = raw.get("mobile_measure")
    if _ok(mm) and mm:
        t = mm.get("text") or {}
        for it in items:
            if it["id"] == "READ-SMALL-TEXT" and t.get("chars"):
                share = round((t.get("small_chars") or 0) / t["chars"] * 100, 1)
                it["fact"] += f" 휴대폰 폭 390px에서는 {share}%입니다."
    items.sort(key=lambda i: (STATUS_ORDER[i["status"]], 0 if i["nature"] == "norm" else 1, -i["count"]))
    counts = {k: sum(1 for i in items if i["status"] == k) for k in STATUS_TEXT}
    not_checked = ["키보드만으로 모든 기능 조작(초점 이동 순서·초점 표시)", "화면 낭독기로 실제로 들리는 내용",
                   "링크가 가는 주소의 실제 응답(404 등): 요청을 보내지 않음", "로그인 뒤 화면·입력 뒤 오류 메시지",
                   "첫 화면 밖(스크롤 아래)의 위치 표시: 개수는 문서 전체에서 셈", "실제 휴대폰 브라우저(창 폭만 줄여 확인)"]
    if raw.get("mode") == "basic":
        not_checked.insert(0, "상세 진단에서만 확인하는 것: 좁은 화면(320px)과 휴대폰 화면(390px)의 배치와 누를 곳, "
                              "화면 방향 고정과 자동 재생 소리 규칙(사이트 파일을 더 받아야 함), AI 화면 분석")
    not_checked += [f"{i['title']}: {i['fact']}" for i in items if i["status"] == "not_checked"]
    return {"items": items, "counts": counts, "not_checked": not_checked, "mode": raw.get("mode") or "detailed",
            "meta": {"axe_version": raw.get("axe_version"), "duration_ms": raw.get("duration_ms"),
                     "viewports": raw.get("viewports"), "timings_ms": raw.get("timings_ms") or {},
                     "mobile_method": raw.get("mobile_method")}}


def load(root: Path, run_id: str | None) -> dict | None:
    """저장된 원자료(data/runs/<run>/ui_audit.json). 없으면 None — 플래그를 켜기 전 진단·예전 진단은 화면에 아무것도 그리지 않는다."""
    if not run_id or not re.fullmatch(r"[0-9A-Za-z_]+", run_id):
        return None
    from . import cloud_store

    path = Path(root) / "data" / "runs" / run_id / "ui_audit.json"
    if not path.exists():
        cloud_store.ensure_observation(root, run_id)
    try:
        import json

        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _mark(box, vp: dict) -> dict | None:
    if not box or len(box) != 4 or not vp:
        return None
    w, h = vp.get("width") or 0, vp.get("height") or 0
    if not w or not h:
        return None
    if box[2] < 2 or box[3] < 2:  # 1px로 숨긴 요소(화면 낭독기 전용 글 등)는 화면에 칸을 그릴 수 없다(D-108)
        return None
    # 화면보다 큰 요소는 찍힌 화면 안으로 잘라 그린다(칸이 이미지 밖으로 넘치지 않게)
    x0, y0 = max(0.0, box[0]), max(0.0, box[1])
    x1, y1 = min(float(w), box[0] + max(box[2], 6)), min(float(h), box[1] + max(box[3], 6))
    if x1 <= x0 or y1 <= y0:
        return None
    return {"left": round(x0 / w * 100, 2), "top": round(y0 / h * 100, 2),
            "width": round((x1 - x0) / w * 100, 2), "height": round((y1 - y0) / h * 100, 2)}


def report_view(raw: dict | None, cards_fn=None, shot_url: str | None = None, mobile_url: str | None = None,
                shot_size: tuple | None = None) -> dict | None:
    """화면용: 해석 결과 + 항목별 공식 지침 카드 + 스크린샷 표시 위치. cards_fn(card_ids) -> [카드 화면값].
    shot_size: 실제로 보여 주는 첫 화면 사진의 (폭, 높이). 있으면 표시 위치를 그 크기로 계산한다(D-108: 검사 화면 크기와 사진 크기가
    다르면 칸이 사진 밖으로 밀려 안 보이던 문제)."""
    view = analyze(raw)
    if not view:
        return None
    vps = dict(raw.get("viewports") or {})
    if shot_size and all(shot_size):
        vps["desktop"] = {**(vps.get("desktop") or {}), "width": shot_size[0], "height": shot_size[1]}
    for it in view["items"]:
        it["cards"] = cards_fn(it["guides"]) if cards_fn else []
        for e in it["evidence"]:
            vp_name = e.get("viewport") or "desktop"
            # 320px 폭 측정은 그 화면을 찍지 않았으므로 위치를 표시하지 않는다(다른 화면에 엉뚱한 칸을 그리지 않게)
            e["mark"] = _mark(e.get("box"), vps.get(vp_name)) if vp_name in ("desktop", "mobile") else None
            e["shot"] = vp_name if e["mark"] else None
        it["marks"] = sum(1 for e in it["evidence"] if e["mark"])
    view["priority"] = priority(view)
    order = ["readability", "layout", "interaction", "navigation", "mobile", "a11y"]
    view["groups"] = [{"area": a, "title": AREA_TEXT[a], "items": [i for i in view["items"] if i["area"] == a]} for a in order]
    view["groups"] = [g for g in view["groups"] if g["items"]]
    seen, cards_all = set(), []  # 이 리포트가 참고한 지침(중복 없이, 문제 후보·확인 필요 항목에 붙은 것만)
    for it in view["items"]:
        if it["status"] in ("candidate", "needs_review"):
            for c in it["cards"]:
                if c["card_id"] not in seen:
                    seen.add(c["card_id"])
                    cards_all.append({**c, "for_items": [x["title"] for x in view["items"]
                                                         if c["card_id"] in x["guides"] and x["status"] in ("candidate", "needs_review")]})
    view["cards_all"] = cards_all
    view["shots"] = {"desktop": shot_url, "mobile": mobile_url if raw.get("mobile_screenshot_path") else None}
    view["viewports"] = vps
    return view


def priority(view: dict | None, limit: int = 5) -> list:
    """우선 검토할 문제 후보(점수 없이): 문제 후보 → 규범 기준(A·AA) → 첫 화면에 보이는 근거 → 요소 수 순."""
    if not view:
        return []
    cands = [i for i in view["items"] if i["status"] == "candidate"]
    cands.sort(key=lambda i: (0 if i["nature"] == "norm" else 1, 0 if any(e.get("box") for e in i["evidence"]) else 1, -i["count"]))
    return cands[:limit]
