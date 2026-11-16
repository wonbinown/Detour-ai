"""운영 사이트 읽기 전용 점검(QA-01). 사용: python scripts/qa_prod_smoke.py [기본 주소] [결과 폴더]
GET만 한다(폼 제출·진단 시작·로그인 없음 → 비용·운영 데이터 변경 없음). 페이지마다 상태·제목·콘솔 오류·실패 요청·가로 넘침을 모으고
스크린샷(데스크톱/모바일)을 남긴다. 마지막에 방문한 페이지의 내부 링크를 한 번씩 GET해 깨진 링크를 찾는다(최대 80개)."""
import json
import tempfile
import sys
from pathlib import Path
from urllib.parse import urljoin, urlparse

from playwright.sync_api import sync_playwright

BASE = sys.argv[1] if len(sys.argv) > 1 else "https://www.detourai.co.kr"
OUT = Path(sys.argv[2]) if len(sys.argv) > 2 else Path(tempfile.gettempdir()) / "detour_prod_smoke"
OUT.mkdir(exist_ok=True)
PAGES = ["/", "/diagnoses", "/explore", "/community", "/challenges", "/challenges/mine", "/runs", "/projects",
         "/privacy", "/terms", "/contact", "/auth/login", "/auth/signup", "/auth/forgot",
         "/this-page-does-not-exist", "/d/D20990101T000000_abcdef", "/c/ch_doesnotexist", "/s/badtoken"]
MOBILE = ["/", "/explore", "/community", "/challenges", "/privacy", "/diagnoses"]

report, links = [], set()
with sync_playwright() as p:
    b = p.chromium.launch()
    for label, vp in (("desk", {"width": 1366, "height": 900}), ("mob", {"width": 390, "height": 844})):
        ctx = b.new_context(viewport=vp, is_mobile=label == "mob", has_touch=label == "mob")
        page = ctx.new_page()
        errs, bad = [], []
        page.on("console", lambda m: errs.append(m.text[:160]) if m.type == "error" else None)
        page.on("pageerror", lambda e: errs.append("pageerror: " + str(e)[:160]))
        page.on("response", lambda r: bad.append(f"{r.status} {r.url[:120]}") if r.status >= 400 and urlparse(r.url).netloc == urlparse(BASE).netloc else None)
        for path in (PAGES if label == "desk" else MOBILE):
            errs.clear(); bad.clear()
            try:
                r = page.goto(BASE + path, wait_until="load", timeout=30000)
                page.wait_for_timeout(600)
                info = page.evaluate("""() => ({title: document.title, h1: (document.querySelector('h1')||{}).innerText||'',
                    url: location.pathname + location.search,
                    overflow: document.documentElement.scrollWidth - document.documentElement.clientWidth,
                    og: (document.querySelector('meta[property="og:title"]')||{}).content||'',
                    text: document.body.innerText.slice(0, 260).replace(/\\s+/g,' '),
                    hrefs: [...document.querySelectorAll('a[href]')].map(a => a.getAttribute('href'))})""")
                shot = OUT / f"{label}_{path.strip('/').replace('/', '_') or 'home'}.png"
                page.screenshot(path=str(shot), full_page=True)
                for h in info.pop("hrefs"):
                    u = urljoin(BASE + path, h)
                    if urlparse(u).netloc == urlparse(BASE).netloc and not h.startswith("#") and "logout" not in h:
                        links.add(u.split("#")[0])
                report.append({"vp": label, "path": path, "status": r.status if r else None, **info,
                               "console": list(errs), "bad": [x for x in bad if "favicon" not in x][:5]})
            except Exception as e:  # noqa: BLE001
                report.append({"vp": label, "path": path, "error": str(e)[:200]})
        ctx.close()
    ctx = b.new_context()
    broken = []
    for u in sorted(links)[:80]:
        try:
            r = ctx.request.get(u, max_redirects=5, timeout=20000)
            if r.status >= 400:
                broken.append(f"{r.status} {u}")
        except Exception as e:  # noqa: BLE001
            broken.append(f"ERR {u} {str(e)[:80]}")
    b.close()

(OUT / "report.json").write_text(json.dumps({"pages": report, "links_checked": min(len(links), 80), "links_total": len(links),
                                              "broken": broken}, ensure_ascii=False, indent=1), encoding="utf-8")
for r in report:
    print(r["vp"], r["path"], r.get("status"),
          "| ovf:", r.get("overflow"), "| con:", len(r.get("console", [])), "| bad:", r.get("bad"), r.get("error", ""))
print("links", min(len(links), 80), "/", len(links), "broken:", broken)
