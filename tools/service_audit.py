"""실제 서비스 화면 점검(D-040) — 겹침·잘림·가로 넘침·대비·콘솔 오류·작은 누름 영역(GET만, 쓰기 없음).

실행: .venv\\Scripts\\python.exe tools\\service_audit.py [--base http://127.0.0.1:5000] [--out docs/test_artifacts/service_audit]
알려진 오탐: 화면 낭독기용으로 숨긴 표 머리줄(1px)의 '잘림', 여러 줄로 꺾인 문장 속 글자 조각끼리의 '겹침'.
- 홈에서 시작해 같은 서버의 링크를 따라가며(쿼리 없는 화면 경로 위주, 최대 --max개) 1440×900·390×844로 연다.
- 화면별 전체 캡처와 report.json을 남긴다.
"""
from __future__ import annotations

import argparse
import json
import re
from pathlib import Path
from urllib.parse import urljoin, urlparse

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[1]
SKIP = re.compile(r"/(logout|static|screenshots|observations|api)/|\.(png|jpg|json|zip)$|/healthz")

PROBE = r"""() => {
  const vw = document.documentElement.clientWidth, vh = innerHeight;
  const vis = e => { const r = e.getBoundingClientRect(); if (!r.width || !r.height) return null; const cs = getComputedStyle(e);
    if (cs.visibility === 'hidden' || cs.display === 'none' || +cs.opacity === 0) return null; if (e.closest('[hidden], details:not([open]) > :not(summary), .sr-only, .sr, dialog:not([open])')) return null; return r; };
  // 1) 겹침: 글자를 가진 잎 요소·조작 요소끼리 서로 덮는지
  const items = [];
  document.querySelectorAll('main *, header *, nav *, aside *').forEach(e => {
    const interactive = e.matches('a, button, input, select, textarea, [role=button]');
    const leafText = !interactive && [...e.childNodes].some(n => n.nodeType === 3 && n.textContent.trim()) && !e.closest('a, button');
    if (!interactive && !leafText) return;
    if (e.closest('svg, .route, .stage, .shot, figure img')) return;
    const r = vis(e); if (!r) return;
    items.push({ e, r });
  });
  const overlaps = [];
  for (let i = 0; i < items.length && overlaps.length < 12; i++) for (let j = i + 1; j < items.length; j++) {
    const a = items[i], b = items[j];
    if (a.e.contains(b.e) || b.e.contains(a.e)) continue;
    const x = Math.max(0, Math.min(a.r.right, b.r.right) - Math.max(a.r.left, b.r.left));
    const y = Math.max(0, Math.min(a.r.bottom, b.r.bottom) - Math.max(a.r.top, b.r.top));
    const area = x * y, small = Math.min(a.r.width * a.r.height, b.r.width * b.r.height);
    if (area > 24 && area / small > 0.25) {
      const d = el => el.tagName.toLowerCase() + (el.className && typeof el.className === 'string' ? '.' + el.className.split(' ')[0] : '') + ' "' + (el.innerText || el.value || el.getAttribute('aria-label') || '').trim().slice(0, 24) + '"';
      overlaps.push(d(a.e) + ' ⟂ ' + d(b.e));
      if (overlaps.length >= 12) break;
    }
  }
  // 2) 잘림: 글자가 상자를 넘치는데 잘려서 안 보이는 경우(말줄임 의도는 제외)
  const clipped = [];
  document.querySelectorAll('main *, header *, aside *').forEach(e => {
    if (clipped.length >= 10) return;
    const cs = getComputedStyle(e); const r = vis(e); if (!r) return;
    if (!/(hidden|clip)/.test(cs.overflowX + cs.overflowY)) return;
    if (cs.textOverflow === 'ellipsis' || e.matches('.sr, .sr-only, dialog, img')) return;
    if (e.scrollWidth > e.clientWidth + 2 || e.scrollHeight > e.clientHeight + 4) {
      const t = (e.innerText || '').trim(); if (t) clipped.push(e.tagName.toLowerCase() + '.' + String(e.className).split(' ')[0] + ' "' + t.slice(0, 30) + '" ' + e.scrollWidth + '/' + e.clientWidth + 'x' + e.scrollHeight + '/' + e.clientHeight);
    }
  });
  // 3) 대비
  const lum = c => { const m = c.match(/[\d.]+/g); if (!m) return null; const unit = /^color\(/.test(c) ? 1 : 255; const [r,g,b] = m.slice(0,3).map(v => { v = v/unit; return v <= .03928 ? v/12.92 : Math.pow((v+.055)/1.055, 2.4); }); return { L: .2126*r + .7152*g + .0722*b, a: m.length > 3 ? +m[3] : 1 }; };
  const bgOf = el => { for (let e = el; e; e = e.parentElement) { const cs = getComputedStyle(e); const l = lum(cs.backgroundColor); if (l && l.a > .9) return l.L; if (cs.backgroundImage !== 'none' && e !== el) return null; } return 1; };
  const low = []; let checked = 0;
  items.forEach(({ e }) => {
    if (e.closest('img, picture')) return;
    const cs = getComputedStyle(e), fg = lum(cs.color), bg = bgOf(e); if (!fg || bg === null || fg.a < .9) return;
    checked++;
    const hi = Math.max(fg.L, bg), lo = Math.min(fg.L, bg), ratio = (hi + .05) / (lo + .05);
    const large = parseFloat(cs.fontSize) >= 24 || (parseFloat(cs.fontSize) >= 18.66 && +cs.fontWeight >= 600);
    if (ratio < (large ? 3 : 4.5) && low.length < 8) low.push((e.innerText || e.value || '').trim().slice(0, 20) + ' ' + ratio.toFixed(2));
  });
  // 4) 작은 누름 영역(버튼·입력·아이콘 링크, 글 속 링크 제외)
  const small = [];
  document.querySelectorAll('button, input:not([type=hidden]), select, a.btn, [role=button]').forEach(e => {
    const r = vis(e); if (!r) return; if (Math.min(r.width, r.height) < 28 && small.length < 8 && !e.matches('input[type=checkbox], input[type=radio]')) small.push(((e.innerText || e.value || e.getAttribute('aria-label') || '').trim().slice(0, 18)) + ' ' + Math.round(r.width) + 'x' + Math.round(r.height));
  });
  return {
    overflowX: document.documentElement.scrollWidth - vw,
    overlaps, clipped, contrastLow: low, contrastChecked: checked, smallTargets: small,
    h1: document.querySelectorAll('h1').length, height: document.documentElement.scrollHeight,
    links: [...document.querySelectorAll('a[href]')].map(a => a.href),
  };
}"""


def crawl_and_check(base: str, out: Path, max_pages: int):
    out.mkdir(parents=True, exist_ok=True)
    origin = urlparse(base).netloc
    queue, seen, report = [base + "/"], set(), {}
    pattern_count: dict = {}
    with sync_playwright() as p:
        b = p.chromium.launch()
        ctx = b.new_context()
        page = ctx.new_page()
        while queue and len(report) < max_pages:
            url = queue.pop(0)
            u = urlparse(url)
            key = u.path + (("?" + u.query) if u.query else "")
            if key in seen or SKIP.search(u.path):
                continue
            # 같은 모양의 경로(예: /runs/<id>)는 4개까지만
            shape = re.sub(r"/[A-Za-z0-9_\-]{12,}", "/:id", u.path)
            if u.query:
                shape += "?q"
            pattern_count[shape] = pattern_count.get(shape, 0) + 1
            if pattern_count[shape] > (2 if u.query else 4):
                continue
            seen.add(key)
            entry = {}
            for label, size in (("1440", (1440, 900)), ("390", (390, 844))):
                errs = []
                page.on("pageerror", lambda e: errs.append(str(e)))
                page.on("console", lambda m: errs.append(m.text) if m.type == "error" and "favicon" not in m.text else None)
                page.set_viewport_size({"width": size[0], "height": size[1]})
                resp = page.goto(url, wait_until="load")
                page.wait_for_timeout(3600 if u.path == "/" else 900)   # 홈은 실행 기록 재생이 끝난 뒤 찍는다
                info = page.evaluate(PROBE)
                info["status"] = resp.status if resp else None
                info["consoleErrors"] = errs
                name = re.sub(r"[^A-Za-z0-9]+", "_", key).strip("_") or "home"
                page.screenshot(path=str(out / f"{name[:80]}_{label}.png"), full_page=True)
                links = info.pop("links")
                entry[label] = info
                page.remove_listener("pageerror", page.listeners("pageerror")[-1]) if hasattr(page, "listeners") else None
            report[key] = entry
            for l in links:
                lu = urlparse(l)
                if lu.netloc == origin and lu.scheme.startswith("http"):
                    k = lu.path + (("?" + lu.query) if lu.query else "")
                    if k not in seen:
                        queue.append(urljoin(base, k))
        b.close()
    (out / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    return report


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default="http://127.0.0.1:5000")
    ap.add_argument("--out", default=str(ROOT / "docs" / "test_artifacts" / "service_audit"))
    ap.add_argument("--max", type=int, default=40)
    a = ap.parse_args()
    rep = crawl_and_check(a.base.rstrip("/"), Path(a.out), a.max)
    total = {"pages": len(rep), "overflow": 0, "overlaps": 0, "clipped": 0, "contrast": 0, "small": 0, "errors": 0, "h1bad": 0}
    for key, e in rep.items():
        for size, i in e.items():
            flags = []
            if i["overflowX"] > 0: flags.append(f"overflow={i['overflowX']}"); total["overflow"] += 1
            if i["overlaps"]: flags.append(f"overlaps={i['overlaps'][:3]}"); total["overlaps"] += len(i["overlaps"])
            if i["clipped"]: flags.append(f"clipped={i['clipped'][:2]}"); total["clipped"] += len(i["clipped"])
            if i["contrastLow"]: flags.append(f"contrast={i['contrastLow'][:3]}"); total["contrast"] += len(i["contrastLow"])
            if i["smallTargets"] and size == "390": flags.append(f"small={i['smallTargets'][:3]}"); total["small"] += len(i["smallTargets"])
            if i["consoleErrors"]: flags.append(f"err={i['consoleErrors'][:2]}"); total["errors"] += 1
            if i["h1"] != 1: flags.append(f"h1={i['h1']}"); total["h1bad"] += 1
            if i["status"] != 200: flags.append(f"status={i['status']}")
            if flags:
                print(f"{key} @{size}: " + " | ".join(flags))
    print(json.dumps(total, ensure_ascii=False))


if __name__ == "__main__":
    main()
