"""실행 중인 서비스로 사이트 진단 1회를 사람처럼 끝까지 진행한다(Playwright). 실제 LLM을 쓰므로 비용이 든다.

    python -m src.web_app                                   # 다른 창에서
    python tools/live_diagnosis.py https://www.python.org/ [--max-tasks 3] [--shots docs/test_artifacts/live]

홈에서 주소 입력 → 준비 대기 → 과제 검토(기본으로 켜진 과제 중 앞에서 --max-tasks개만 켬) → 진단 시작
→ 진행 화면(수행 중 화면 캡처) → 리포트 → 첫 과제 상세. 화면을 그대로 캡처하고 요약을 JSON으로 출력한다.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[1]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("url")
    ap.add_argument("--base", default="http://127.0.0.1:5000")
    ap.add_argument("--max-tasks", type=int, default=3)
    ap.add_argument("--shots", default=str(ROOT / "docs" / "test_artifacts" / "live"))
    ap.add_argument("--timeout-min", type=float, default=20)
    args = ap.parse_args()
    shots = Path(args.shots)
    shots.mkdir(parents=True, exist_ok=True)
    started = time.time()
    summary = {"url": args.url, "errors": []}

    with sync_playwright() as p:
        browser = p.chromium.launch()
        # 움직임 줄이기로 찍어 애니메이션 중간 상태가 기록에 남지 않게 한다
        page = browser.new_page(viewport={"width": 1280, "height": 900}, reduced_motion="reduce")
        page.on("pageerror", lambda e: summary["errors"].append(str(e)))
        page.goto(args.base + "/")
        page.fill("#url", args.url)
        page.click("#new button[type=submit]")
        page.wait_for_url("**/d/D*", timeout=10000)
        summary["diagnosis_url"] = page.url
        page.wait_for_timeout(1500)
        page.screenshot(path=str(shots / "01_preparing.png"), full_page=True)

        page.wait_for_selector("#task-review, .error-panel", timeout=300000)
        page.screenshot(path=str(shots / "02_review.png"), full_page=True)
        if page.locator(".error-panel").count():
            summary["failed"] = page.inner_text(".error-panel")
            print(json.dumps(summary, ensure_ascii=False, indent=1))
            return 1
        summary["candidates"] = page.eval_on_selector_all(
            ".task-edit", "els => els.map(e => ({goal: e.querySelector('.task-goal').value, "
            "on: e.querySelector('input[name=enabled]').checked, reasons: e.innerText.split('\\n').slice(1)}))")
        boxes = page.locator("input[name=enabled]:checked")
        for i in range(boxes.count() - 1, args.max_tasks - 1, -1):
            boxes.nth(i).uncheck()
        page.click("#task-review button[type=submit]")

        deadline = time.time() + args.timeout_min * 60
        captured = False
        while time.time() < deadline:
            if page.locator("[data-testid=report]").count():
                break
            if not captured and page.locator(".run-task.tone-active .run-live").count():
                page.screenshot(path=str(shots / "03_progress.png"), full_page=True)
                captured = True
            page.wait_for_timeout(2000)
        page.wait_for_selector("[data-testid=report]", timeout=10000)
        page.screenshot(path=str(shots / "04_report.png"), full_page=True)
        summary["headline"] = page.inner_text(".report-headline")
        summary["top_issues"] = page.eval_on_selector_all("[data-testid=top-issues] .issue-title", "els => els.map(e => e.innerText)")
        summary["tasks"] = page.eval_on_selector_all(
            "[data-testid=task-results] .result-row", "els => els.map(e => e.innerText.replace(/\\s+/g, ' ').trim())")
        first = page.locator("[data-testid=task-results] a.result-goal-link").first
        if first.count():
            first.click()
            page.wait_for_selector("[data-testid=verdict]")
            page.screenshot(path=str(shots / "05_task.png"), full_page=True)
        page.set_viewport_size({"width": 375, "height": 800})
        page.goto(summary["diagnosis_url"])
        page.screenshot(path=str(shots / "06_report_375.png"), full_page=True)
        browser.close()

    summary["elapsed_s"] = round(time.time() - started)
    print(json.dumps(summary, ensure_ascii=False, indent=1))
    return 0 if not summary["errors"] else 1


if __name__ == "__main__":
    sys.exit(main())
