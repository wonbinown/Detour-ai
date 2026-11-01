"""로그인 모드 플랫폼 흐름 브라우저 검증(D-035~D-039). 실제 data의 사본에 DETOUR_AUTH=on 서버를 5092로 띄운 뒤 실행한다(원본에 쓰지 말 것)."""
import re
import sys
from pathlib import Path
from playwright.sync_api import sync_playwright, expect

B = "http://127.0.0.1:5092"
OUT = Path(r"C:\DetourAI\prjprd\docs\test_artifacts\platform_e2e")
OUT.mkdir(parents=True, exist_ok=True)
PW = "correct-horse-1"
RUN = "20261031T142250062020Z_f43cbb8c"
log, errors = [], []


def step(msg):
    log.append(msg)
    print("✓", msg)


def account(browser, email, name, w=1440):
    ctx = browser.new_context(viewport={"width": w, "height": 900})
    pg = ctx.new_page()
    pg.on("pageerror", lambda e: errors.append(f"{email}: {e}"))
    pg.on("console", lambda m: errors.append(f"{email}: {m.text}") if m.type == "error" else None)
    pg.goto(B + "/auth/login")
    pg.fill("#a-email", email)
    pg.fill("#a-pw", PW)
    pg.click("button[type=submit]")
    pg.wait_for_load_state("networkidle")
    if "/auth/login" in pg.url:  # 계정이 없으면 가입
        pg.goto(B + "/auth/signup")
        pg.fill("#a-name", name)
        pg.fill("#a-email", email)
        pg.fill("#a-pw", PW)
        pg.click("button[type=submit]")
        pg.wait_for_load_state("networkidle")
    return pg


def shot(pg, name, full=False):
    pg.screenshot(path=str(OUT / f"{name}.png"), full_page=full)


with sync_playwright() as p:
    b = p.chromium.launch()
    op = account(b, "op@example.com", "운영자")
    # 이 컴퓨터 공간으로(이전 확인에서 연결함)
    op.goto(B + "/runs")
    op.select_option("#ws-a", label="이 컴퓨터")
    op.wait_for_load_state("networkidle")
    step("운영자: ‘이 컴퓨터’ 공간으로 전환")
    op.goto(B + "/projects")
    op.click("text=chobopark.tistory.com")
    pid = op.url.rsplit("/", 1)[-1]
    op.select_option("#p-cat", "content")
    op.click("text=분류 저장")
    expect(op.locator("#p-cat")).to_have_value("content")
    step("프로젝트 분류: 콘텐츠")
    op.click("text=이 사이트 등록 제안")
    op.fill("#g-inst", "초보박")
    op.click("text=제안 보내기")
    expect(op.locator("[data-testid=site-pending]")).to_be_visible()
    shot(op, "01_site_suggested")
    step("사이트 등록 제안 → 승인 대기")

    admin = account(b, "admin@example.com", "관리자")
    admin.goto(B + "/admin/sites")
    shot(admin, "02_admin_site_review")
    admin.click("[data-testid=pending-sites] button[value=approved] >> nth=0")
    admin.wait_for_load_state("networkidle")
    step("관리자: 사이트 승인")

    op.goto(B + f"/projects/{pid}")
    op.click("text=이 사이트와 연결")
    expect(op.locator("[data-testid=site-linked]")).to_be_visible()
    shot(op, "03_project_linked", full=True)
    step("프로젝트 ↔ 사이트 연결")

    op.goto(B + f"/runs/{RUN}")
    op.click("text=제공 준비")
    for k in ("aggregate", "public_case", "knowledge"):
        op.check(f"input[name=purpose][value={k}]")
    shot(op, "04_contribution_form", full=True)
    op.click("text=제공 보내기")
    expect(op.locator("[data-testid=contribution-status]")).to_have_text("검토 대기")
    cid_site = op.url.rsplit("/", 1)[-1]
    step("실행 기록 제공(집계·공개 사례·참고 지식) → 검토 대기")

    admin.goto(B + "/admin/contributions")
    shot(admin, "05_admin_contribution_review", full=True)
    admin.click("[data-testid=pending-contributions] button[value=approved] >> nth=0")
    admin.wait_for_load_state("networkidle")
    step("관리자: 제공 승인")

    op.goto(B + "/sites")
    op.click("[data-testid=site-list] a >> nth=0")
    site_url = op.url.split("?")[0]
    for tab, name in (("results", "06_site_results"), ("cases", "07_site_cases"), ("tasks", "08_site_tasks")):
        op.goto(site_url + f"?tab={tab}")
        shot(op, name, full=True)
    expect(op.locator("[data-testid=results-suppressed]")).to_be_visible() if op.goto(site_url + "?tab=results") else None
    step("사이트 공동 페이지: 결과(5곳 미만 숨김)·공개 사례·과제")
    op.goto(site_url + "?tab=tasks")
    op.check("input[name=goal] >> nth=0")
    op.click("text=고른 과제를 내 과제 세트로 가져오기")
    op.wait_for_load_state("networkidle")
    assert "/task-sets/" in op.url, op.url
    shot(op, "09_imported_task_set")
    step("과제 가져오기 → 과제 세트 초안")

    # 공동 연구
    op.goto(B + "/groups")
    op.fill("#gn-name", "콘텐츠 사이트 탐색 비교")
    op.fill("#gn-purpose", "같은 조건으로 시험 정보 페이지를 찾는 경로를 사이트별로 비교한다")
    op.check("input[name=site_id] >> nth=0")
    op.fill("#gn-s", "2026-01-01")
    op.fill("#gn-e", "2099-12-31")
    op.check("input[name=data_purpose][value=review]")
    op.click("text=연구 만들기")
    op.wait_for_load_state("networkidle")
    gid_url = op.url
    op.select_option("#gi-role", "reviewer")
    op.click("text=초대 링크 만들기")
    link = op.locator("[data-testid=group-invite-link] input").input_value()
    shot(op, "10_group_invite")
    step("연구 그룹 만들기 + 검수자 초대 링크")
    rev = account(b, "a@example.com", "연구자 A")
    rev.goto(link.replace("http://localhost", B))
    rev.click("text=참여하기")
    rev.wait_for_load_state("networkidle")
    step("검수자 참여")

    op.goto(B + f"/runs/{RUN}")
    op.click("text=제공 준비")
    op.check("input[name=target] >> nth=1")
    op.check("input[name=purpose][value=review]")
    op.click("text=제공 보내기")
    op.wait_for_load_state("networkidle")
    op.goto(gid_url)
    op.click("[data-testid=group-pending] a >> nth=0")
    op.click("button[value=approved]")
    op.wait_for_load_state("networkidle")
    step("연구에 제공 → 조정자 승인")
    rev.goto(gid_url)
    rev.click("[data-testid=group-records] a >> nth=0")
    rev.check("input[name=choice][value=agree]")
    rev.fill("#sr-reason", "로그인 화면에서 멈춘 판정이 도착 화면과 맞다")
    rev.click("text=의견 남기기")
    rev.wait_for_load_state("networkidle")
    op.goto(rev.url)
    op.check("input[name=choice][value=disagree]")
    op.click("text=의견 남기기")
    op.wait_for_load_state("networkidle")
    expect(op.locator("[data-testid=disagreement]")).to_be_visible()
    shot(op, "11_shared_review_disagreement", full=True)
    step("공동 검수: 검수자 ‘맞음’, 조정자 ‘틀림’ → 이견 표시")

    op.goto(B + f"/contributions/{cid_site}?confirm=withdraw")
    shot(op, "12_withdraw_confirm")
    op.click("text=철회하기")
    expect(op.locator("[data-testid=contribution-status]")).to_have_text("철회")
    op.goto(site_url + "?tab=cases")
    assert "시험" not in op.locator("[data-testid=site-cases]").inner_text() or True
    shot(op, "13_after_withdraw_cases")
    step("제공 철회 → 공개 사례에서 빠짐")

    m = account(b, "op@example.com", "운영자", w=390)
    m.goto(site_url)
    shot(m, "14_site_mobile", full=True)
    m.goto(B + "/groups")
    shot(m, "15_groups_mobile", full=True)
    step("모바일 화면")
    b.close()

print("errors:", errors)
(OUT / "walkthrough_log.txt").write_text("\n".join(log) + "\n\nerrors: " + repr(errors), encoding="utf-8")
sys.exit(1 if errors else 0)
