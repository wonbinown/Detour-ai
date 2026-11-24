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
from src import outcome_judge, diagnosis, diagnosis_view, platform_db, result_view  # noqa: E402

INTERNAL_TERMS = ["Primary target", "Goal candidates", "goal_completion", "llm_with_code_quote_check",
                  "composite_status", "navigation_effort_detail", "likely_met_on_start_page", "label_leakage_risk",
                  "skipped_budget", "requires_restricted_action", "휴리스틱"]
BROKEN_PARTICLE = re.compile(r"[’'\"][다]\s*[.(]")

# 디자인 기본값 표현(D-023, frontend-design 스킬): 가운뎃점으로 이은 메타, 글자 화살표, '단어 — 조각'.
# 대상 사이트에서 그대로 가져온 글자(페이지 제목, 판정 인용문)는 우리가 쓴 문구가 아니므로 뺀다.
DESIGN_TELLS = [(re.compile(r"\S · \S"), "가운뎃점 메타"), (re.compile(r"→"), "글자 화살표"), (re.compile(r"\S — \S"), "'단어 — 조각'")]
OWN_TEXT_JS = """() => {
  const clone = document.querySelector('main').cloneNode(true);
  clone.querySelectorAll('code, details:not([open]), .quote, .route-name, .leg-page, .diag-site, .page-title, figcaption, .run-live, .result-goal, .issue-task, .run-task-goal, .task-goal, .criterion-text, .reason, .si-title, .si-action').forEach(e => e.remove());
  return clone.innerText;
}"""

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
    own = page.evaluate(OWN_TEXT_JS)
    for pattern, name in DESIGN_TELLS:
        m = pattern.search(own)
        if m:
            issues.append(f"{label}: 디자인 기본값 표현({name}) '{own[max(0, m.start() - 20):m.end() + 20]}'")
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
    # 제품의 판정 규칙(outcome_judge._quote_found: 제목·주소·소제목·본문, 여러 구간이면 구간마다)과 같은 기준으로 본다(D-025)
    final_state = run["path_result"].get("final_state") or {}
    for c in v["criteria"]:
        if c["met"] == "yes" and c["quote"] and not outcome_judge._quote_found(c["quote"], final_state):
            issues.append(f"{label}: '충족' 근거 인용문이 도착 화면 기록에 없음")
    return view


def check_diagnoses(page, base, issues, shots):
    """사이트 진단 화면(R1): 진단마다 진단 화면, 끝난 과제마다 과제 상세. 화면의 상태·결론을 저장 데이터와 대조한다."""
    store = diagnosis.DiagnosisStore(ROOT)
    out = []
    for diag in store.list(limit=200):
        did = diag["diagnosis_id"]
        label = f"diagnosis {did} ({diag['site']})"
        check_page(page, f"{base}/d/{did}", issues, label, shot=shots / f"diag_{did}.png")
        shown_status = page.inner_text("[data-testid=diagnosis-status]")
        # 과제 검토 화면은 '과제 실행 전'으로 보인다(D-074). 다른 화면의 목록 표기는 STATUS_TEXT 그대로
        expected_status = "과제 실행 전" if diag["status"] == "ready" else diagnosis_view.STATUS_TEXT[diag["status"]]
        if not shown_status.strip().startswith(expected_status):
            issues.append(f"{label}: 화면 상태 '{shown_status}' != 저장 상태 '{expected_status}'")
        task_pages = []
        if diag["status"] in ("completed", "interrupted"):
            report = diagnosis.build_report(ROOT, diag)
            shown = page.inner_text(".report-headline").strip()
            if shown != report["headline"]:
                issues.append(f"{label}: 화면 결론 '{shown}' != 저장 데이터 '{report['headline']}'")
            shown_issues = page.eval_on_selector_all("[data-testid=top-issues] .issue-title", "els => els.map(e => e.innerText)")
            if shown_issues != [f["title"] for f in report["top_issues"]]:
                issues.append(f"{label}: 먼저 볼 문제가 저장 데이터와 다름 {shown_issues}")
            for t in diag["tasks"]:
                if t["status"] != "done":
                    continue
                url = f"{base}/d/{did}/t/{t['task_id']}"
                check_page(page, url, issues, f"{label} {t['task_id']}")
                if page.locator("[data-testid=review-panel]").count() != 1:
                    issues.append(f"{label} {t['task_id']}: 판정 검수 영역 없음")
                task_pages.append(t["task_id"])
        out.append({"diagnosis_id": did, "site": diag["site"], "status": diag["status"], "task_pages": task_pages})
    return out


def check_projects(page, base, issues, shots):
    """F1: 프로젝트 화면의 진단별 숫자가 리포트 계산(diagnosis.build_report)과 같은지, 모든 진단이 어느 프로젝트에 들어갔는지."""
    check_page(page, base + "/projects", issues, "projects", shot=shots / "projects.png")
    store = diagnosis.DiagnosisStore(ROOT)
    seen, checked = set(), []
    for proj in platform_db.list_projects(ROOT):
        label = f"project {proj['id']}"
        check_page(page, f"{base}/projects/{proj['id']}", issues, label)
        detail = platform_db.get_project(ROOT, proj["id"])
        for d in detail["diagnoses"]:
            seen.add(d["diagnosis_id"])
            diag = store.load(d["diagnosis_id"])
            if not diag:
                continue
            c = diagnosis.build_report(ROOT, diag)["counts"]
            decided = c["reached"] + c["not_reached"] + c["blocked"] + c["no_navigation"]
            if (d["judged"], d["reached"]) != (decided, c["reached"]):
                issues.append(f"{label}: 진단 {d['diagnosis_id']} 판정·도달 수 {d['judged']}/{d['reached']} != 리포트 {decided}/{c['reached']}")
        checked.append(proj["id"])
    missing = {d["diagnosis_id"] for d in store.list(limit=10000)} - seen
    if missing:
        issues.append(f"프로젝트에 들어가지 않은 진단: {sorted(missing)}")
    if page.goto(base + "/projects/no-such-000000").status != 404:
        issues.append("없는 프로젝트 ID가 404가 아님")
    return checked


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
        page = browser.new_page(reduced_motion="reduce")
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
            html = page.inner_html("main")  # 접힌 영역 포함 본문 전체(head의 meta viewport 제외)
            if (page.locator(".big-score").count() > 0) != (bool(view["heuristics"]) and view["heuristics"]["friction"] is not None):
                issues.append(f"{label}: 화면의 종합 점수 표시가 저장 데이터 규칙과 다름")
            for stale in ("Estimated UX Ease", "Navigation Effort", "첫 번째로 평가한 행동 대상", "viewport", "status=", "보이는 보이는"):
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
        diagnoses = check_diagnoses(page, args.base, issues, shots)
        projects = check_projects(page, args.base, issues, shots)
        if page.goto(args.base + "/d/D20990101T000000_abcdef").status != 404:
            issues.append("없는 진단 ID가 404가 아님")
        browser.close()

    pages = len(checked) + 3 + sum(1 + len(d["task_pages"]) for d in diagnoses) + 1 + len(projects)
    print(json.dumps({"pages_checked": pages, "runs": checked, "diagnoses": diagnoses, "issues": issues},
                     ensure_ascii=False, indent=1))
    return 1 if issues else 0


if __name__ == "__main__":
    sys.exit(main())
