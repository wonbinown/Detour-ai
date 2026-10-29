"""실제로 떠 있는 웹 서비스를 Playwright로 점검한다(LLM 호출 없음, 저장된 실제 실행 기록만 연다).

    python -m src.web_app            # 다른 창에서
    python tools/qa_service.py [--base http://127.0.0.1:5000] [--shots docs/test_artifacts/service]

검사: 모든 페이지 HTTP 200·JS 오류 0, 1280/375px 가로 넘침 없음, 스크린샷 로드, 본문 한국어 조사 오류,
내부 용어 노출(접힌 '실행 기록'·code 표기 밖), 판정과 점수의 일관성(실패·이동 불필요 실행에 종합 점수 없음),
판정 근거 인용문이 도착 화면 기록(final_state)에 실제로 있는지.
결과는 JSON으로 출력하고 실패가 하나라도 있으면 종료 코드 1.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from src import result_view  # noqa: E402

INTERNAL_TERMS = ["Primary target", "Goal candidates", "goal_completion", "llm_with_code_quote_check",
                  "composite_status", "navigation_effort_detail"]
BROKEN_PARTICLE = re.compile(r"[’'\"][다]\s*[.(]")

VISIBLE_TEXT_JS = """() => {
  const clone = document.querySelector('main').cloneNode(true);
  clone.querySelectorAll('code, details:not([open])').forEach(e => e.remove());
  return clone.innerText;
}"""


def check_page(page, url, issues, label, widths=(1280, 375), shot=None):
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    for w in widths:
        page.set_viewport_size({"width": w, "height": 900})
        resp = page.goto(url)
        if not resp or resp.status != 200:
            issues.append(f"{label}: HTTP {resp.status if resp else 'none'}")
            return None
        overflow = page.evaluate("document.documentElement.scrollWidth - document.documentElement.clientWidth")
        if overflow > 0:
            issues.append(f"{label}: {w}px 가로 넘침 {overflow}px")
        broken = page.eval_on_selector_all("main img", "els => els.filter(e => e.complete && e.naturalWidth === 0).map(e => e.src)")
        if broken:
            issues.append(f"{label}: 깨진 이미지 {broken}")
        if shot:
            page.screenshot(path=str(shot.with_name(f"{shot.stem}_{w}.png")), full_page=True)
    text = page.evaluate(VISIBLE_TEXT_JS)
    for term in INTERNAL_TERMS:
        if term in text:
            issues.append(f"{label}: 내부 용어 노출 '{term}'")
    if BROKEN_PARTICLE.search(text):
        issues.append(f"{label}: 조사 오류 의심 '{BROKEN_PARTICLE.search(text).group(0)}'")
    if errors:
        issues.append(f"{label}: JS 오류 {errors}")
    return text


def check_consistency(run, issues, label):
    """화면 view model이 판정과 모순되지 않는지(저장 파일 기준)."""
    view = result_view.build_result_view(run, lambda f: f)
    v, h = view["verdict"], view["heuristics"]
    if h and h["friction"] is not None and (v["code"] != "SUCCESS" or not v["navigation_required"]):
        issues.append(f"{label}: 판정 {v['code']}·이동 필요 {v['navigation_required']} 실행에 종합 점수 표시")
    if h and not v["navigation_required"] and (h["navigation_effort"] is not None or h["per_step"]):
        issues.append(f"{label}: 이동 불필요 실행에 마찰 지표 표시")
    if not view["findings"]:
        issues.append(f"{label}: 발견 항목이 비어 있음")
    final_text = ((run["path_result"].get("final_state") or {}).get("visible_text_excerpt") or "")
    norm = lambda t: re.sub(r"\s+", " ", t or "").strip()  # noqa: E731
    for c in v["criteria"]:
        if c["met"] == "yes" and c["quote"] and norm(c["quote"]) not in norm(final_text):
            issues.append(f"{label}: '충족' 근거 인용문이 도착 화면 기록에 없음")
    return view


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default="http://127.0.0.1:5000")
    ap.add_argument("--shots", default=str(ROOT / "docs" / "test_artifacts" / "service"))
    ap.add_argument("--shot-runs", nargs="*", default=[], help="스크린샷을 남길 path_run_id")
    args = ap.parse_args()
    shots = Path(args.shots)
    shots.mkdir(parents=True, exist_ok=True)

    runs = result_view.list_runs(ROOT)
    issues, checked = [], []
    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page()
        check_page(page, args.base + "/", issues, "index", shot=shots / "index.png")
        check_page(page, args.base + "/runs", issues, "runs", shot=shots / "runs.png")
        for row in runs:
            pid = row["path_run_id"]
            label = f"run {pid} ({row['site']})"
            run = result_view.load_run(ROOT, pid)
            view = check_consistency(run, issues, label)
            shot = shots / f"run_{pid}.png" if pid in args.shot_runs else None
            check_page(page, f"{args.base}/runs/{pid}", issues, label, shot=shot)
            # 화면과 저장 데이터의 연결: 서버가 실제로 그린 판정·발견 항목이 저장 파일로 계산한 것과 같은지
            # (2026-10-29: 오래된 서버 프로세스가 이전 규칙으로 그린 화면을 이 대조 없이 통과시킨 적이 있다)
            shown_verdict = page.inner_text(".verdict-title")
            shown_findings = page.eval_on_selector_all(".finding-title", "els => els.map(e => e.innerText)")
            expected = [f["basis_text"] + f["title"] for f in view["findings"]]
            if shown_verdict.strip() != view["verdict"]["title"]:
                issues.append(f"{label}: 화면 판정 '{shown_verdict}' != 저장 데이터 '{view['verdict']['title']}'")
            if [re.sub(r"\s+", "", x) for x in shown_findings] != [re.sub(r"\s+", "", x) for x in expected]:
                issues.append(f"{label}: 화면의 발견 항목이 저장 데이터와 다름 {shown_findings} != {expected}")
            html = page.content()
            if (page.locator(".big-score").count() > 0) != (bool(view["heuristics"]) and view["heuristics"]["friction"] is not None):
                issues.append(f"{label}: 화면의 종합 점수 표시가 저장 데이터 규칙과 다름")
            for stale in ("Estimated UX Ease", "Navigation Effort", "첫 번째로 평가한 행동 대상"):
                if stale in html:  # 접힌 영역까지 포함한 전체 HTML
                    issues.append(f"{label}: 이전 표현/저장 요약 노출 '{stale}'")
            for t in shown_findings:
                if "‘’" in t or len(t) > 80:
                    issues.append(f"{label}: 발견 항목 제목 이상(빈 이름 또는 {len(t)}자) '{t[:60]}'")
            if (page.locator("[data-testid=no-navigation]").count() == 1) == view["verdict"]["navigation_required"]:
                issues.append(f"{label}: '이동 불필요' 표시가 저장 데이터와 다름")
            checked.append({"path_run_id": pid, "site": row["site"], "model": row["model"], "mock": row["mock"],
                            "verdict": view["verdict"]["code"], "navigation_required": view["verdict"]["navigation_required"],
                            "findings": [f["basis_text"] + ": " + f["title"] for f in view["findings"]]})
        resp = page.goto(args.base + "/runs/does_not_exist")
        if resp.status != 404:
            issues.append(f"없는 실행 ID가 {resp.status}")
        browser.close()

    print(json.dumps({"pages_checked": len(checked) + 2, "runs": checked, "issues": issues}, ensure_ascii=False, indent=1))
    return 1 if issues else 0


if __name__ == "__main__":
    sys.exit(main())
