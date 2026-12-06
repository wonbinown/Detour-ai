"""빠른 UX 점검(QUX-01, D-059): 이미 저장된 첫 화면 관찰 기록(data/runs/<run>/evidence.json)만으로 규칙 기반 점검.
AI를 새로 부르지 않고 Sandbox도 띄우지 않는다. 관찰 기록에서 확인한 사실만 쓰며, 확인할 수 없는 것은 '확인 필요'로 둔다.
점수는 만들지 않는다(근거 없는 종합 점수 금지). WCAG 2.2 기준과 직접 연결되는 항목만 기준 번호를 붙인다."""
from __future__ import annotations

import json
import re
from pathlib import Path

GENERIC_TEXTS = {"더보기", "더 보기", "more", "read more", "learn more", "click here", "here", "여기", "여기를 클릭", "클릭", "바로가기",
                 "확인", "자세히", "자세히 보기", "detail", "details", "go", "보기", "link", "+", ">", "›", "→", "view more", "more info"}
MIN_TARGET = 24          # WCAG 2.2 2.5.8 Target Size (Minimum): 24×24 CSS px(예외 있음)
MAX_EVIDENCE = 6
DENSE_FIRST_SCREEN = 60  # 첫 화면에 누를 곳이 이보다 많으면 '선택지가 많음'(참고)


def load_evidence(root: Path, run_id: str | None) -> dict | None:
    if not run_id or not re.fullmatch(r"[0-9A-Za-z_]+", run_id):
        return None
    from . import cloud_store

    cloud_store.ensure_observation(root, run_id)  # neon 모드: 관찰 원본은 필요할 때만 받는다(INFRA-01)
    try:
        return json.loads((root / "data" / "runs" / run_id / "evidence.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _name(e: dict) -> str:
    from . import text_tidy

    return text_tidy.label(e.get("text") or e.get("aria_label") or e.get("name_hint") or "")  # D-109: 보여 줄 이름 다듬기


def _box(e: dict) -> list | None:
    b = e.get("bounding_box") or {}
    if not (e.get("visible") and e.get("in_viewport") and b.get("width", 0) > 0 and b.get("height", 0) > 0):
        return None
    return [round(b["x"], 1), round(b["y"], 1), round(b["width"], 1), round(b["height"], 1)]


def _ev(e: dict) -> dict:
    return {"id": e.get("element_id"), "text": _name(e)[:40] or "(이름 없음)", "role": e.get("role") or e.get("tag"), "box": _box(e)}


def _dest(href: str | None) -> str:
    """목적지 비교용 주소: 쿼리·조각을 뗀 scheme://host/path(추적 매개변수만 다른 링크를 같은 곳으로 본다)."""
    m = re.match(r"^([a-z]+://[^/?#]+)([^?#]*)", href or "", re.I)
    return (m.group(1).lower() + (m.group(2).rstrip("/") or "")) if m else (href or "").split("#")[0]


def _f(key, level, title, evidence, fact, impact, basis, exceptions, fix, verify, code=""):
    """한 항목 = 확인한 사실(관찰 기록) · 예상 영향(추정) · 관련 지침 · 예외/추가 확인 · 맥락에 맞는 개선 · 확인 방식(D-064).
    code는 이 페이지의 실제 요소 정보로 만들 수 있을 때만 넣는다(사이트와 무관한 예시 코드는 만들지 않는다)."""
    return {"key": key, "level": level, "title": title, "evidence": evidence, "fact": fact, "impact": impact,
            "basis": basis, "exceptions": exceptions, "fix": fix, "verify": verify, "code": code,
            "certainty": verify}


def check(evidence: dict) -> dict:
    """관찰 기록 하나 → {summary, strengths[≤3], findings[≤5], checked[], not_checked[], viewport, page}."""
    page = evidence.get("page") or {}
    vp = page.get("viewport") or {"width": 1280, "height": 800}
    els = [e for e in evidence.get("elements") or [] if e.get("visible") and e.get("is_interactive", True)]
    first = [e for e in els if e.get("in_viewport")]
    blocks = evidence.get("content_blocks") or []
    findings, strengths = [], []

    title = " ".join(str(page.get("title") or "").split())
    host = re.sub(r"^www\.", "", (re.match(r"https?://([^/]+)", page.get("url") or "") or [None, ""])[1] or "")
    if not title:
        findings.append(_f("title", "높음", "페이지 제목(<title>)이 비어 있습니다", [],
                           "관찰 기록의 페이지 제목이 비어 있습니다.",
                           "브라우저 탭·검색 결과·화면 낭독기에서 어떤 페이지인지 알기 어렵습니다.",
                           "WCAG 2.2 2.4.2 페이지 제목(A)", "관찰 시점에 제목이 늦게 채워지는 페이지라면 다시 확인이 필요합니다.",
                           "이 페이지가 하는 일과 사이트 이름을 함께 적은 제목을 넣습니다.", "자동 확인됨",
                           f"<title>(이 페이지가 하는 일) - {host}</title>" if host else ""))
    elif title.lower() in {"home", "홈", "index", "main", "메인", host.lower()}:
        findings.append(_f("title", "보통", f"페이지 제목 ‘{title}’이 목적을 설명하지 않습니다", [],
                           f"페이지 제목이 ‘{title}’입니다.", "여러 탭을 열었을 때 구분이 어려울 수 있습니다.",
                           "WCAG 2.2 2.4.2 페이지 제목(A)", "사이트 첫 화면은 사이트 이름만으로도 충분하다고 볼 수 있습니다.",
                           "사이트 이름과 이 페이지의 목적을 함께 적습니다.", "사람 확인 필요"))
    else:
        strengths.append(f"페이지 제목이 있습니다: ‘{title[:50]}’")

    nameless = [e for e in els if not _name(e) and (e.get("role") in ("link", "button") or e.get("tag") in ("a", "button"))]
    if nameless:
        e0 = next((e for e in nameless if e.get("href")), nameless[0])
        code = (f'<a href="{e0["href"]}" aria-label="(이 링크가 가는 곳)">…</a>' if e0.get("href")
                else '<button type="button" aria-label="(이 버튼이 하는 일)">…</button>')
        findings.append(_f("nameless", "참고", f"글자·aria-label을 찾지 못한 링크·버튼 {len(nameless)}개", [_ev(e) for e in nameless[:MAX_EVIDENCE]],
                           "관찰 기록에서 이 요소들의 보이는 글자와 aria-label이 비어 있습니다.",
                           "이름이 정말 없다면 화면 낭독기 사용자는 이 링크·버튼이 무엇을 하는지 들을 수 없습니다.",
                           "WCAG 2.2 4.1.2 이름·역할·값(A), 2.4.4 링크 목적(A)",
                           ("안의 이미지 대체 텍스트(alt)와 title도 비어 있었습니다. aria-labelledby로 이름을 붙였는지는 확인하지 못했습니다."
                            if any("name_hint" in e for e in nameless) else
                            "안의 이미지 대체 텍스트(alt)·aria-labelledby·title은 관찰 기록에 없어 확인하지 못했습니다. 그중 하나로 이름이 있으면 문제가 아닙니다."),
                           "이름이 없다면 아이콘 버튼에 aria-label을 넣거나, 안의 이미지에 의미 있는 alt를 넣습니다.",
                           "사람 확인 필요", code))
    elif els:
        strengths.append("관찰한 링크·버튼에 모두 글자나 aria-label이 있습니다")

    generic = [e for e in els if _name(e).lower() in GENERIC_TEXTS]
    if generic:
        texts = sorted({_name(e) for e in generic})
        g0 = next((e for e in generic if e.get("section_heading")), None)
        code = ""
        if g0:  # 이 페이지의 실제 영역 제목으로만 예시를 만든다
            sec = " ".join(str(g0["section_heading"]).split())[:30]
            from . import text_tidy

            better = text_tidy.dedupe_words(f"{sec} {_name(g0)}")  # D-109: ‘DMU 공지 공지사항 더보기’ → ‘DMU 공지사항 더보기’
            code = (f'<!-- 지금 -->\n<a href="{g0.get("href") or "..."}">{_name(g0)}</a>\n\n'
                    f'<!-- 바꾼다면: 어느 영역의 무엇인지 글자로(‘{sec}’ 영역) -->\n<a href="{g0.get("href") or "..."}">{better}</a>\n'
                    f'<!-- 글자를 바꿀 수 없다면 -->\n<a href="{g0.get("href") or "..."}" aria-label="{better}">{_name(g0)}</a>')
        findings.append(_f("generic", "보통", f"‘{'’, ‘'.join(texts[:3])}’처럼 목적이 드러나지 않는 이름 {len(generic)}개",
                           [_ev(e) for e in generic[:MAX_EVIDENCE]],
                           f"링크·버튼 {len(generic)}개의 이름이 일반적인 말({', '.join(texts[:5])})입니다.",
                           "링크 목록만 훑는 사용자나 화면 낭독기 사용자는 어디로 가는지 알기 어려울 수 있습니다.",
                           "WCAG 2.2 2.4.4 링크 목적(맥락 안에서)(A)",
                           "같은 문단·목록 항목·제목 같은 주변 맥락으로 목적을 알 수 있으면 기준을 충족합니다(맥락은 자동 확인 안 함).",
                           "‘무엇’을 함께 적거나(예: 영역 이름 + 더 보기), 디자인상 줄일 수 없다면 aria-label로 보충합니다.",
                           "사람 확인 필요", code))

    same_name = {}
    for e in els:
        n = _name(e)
        if n and e.get("href"):
            same_name.setdefault(n, set()).add(_dest(e["href"]))
    dup = {n: h for n, h in same_name.items() if len(h) > 1 and n.lower() not in GENERIC_TEXTS}
    if dup:
        n0 = next(iter(dup))
        findings.append(_f("dup", "참고", f"같은 이름으로 다른 곳에 가는 링크 {len(dup)}종",
                           [_ev(e) for e in els if _name(e) in dup][:MAX_EVIDENCE],
                           f"예: ‘{n0}’이라는 링크가 서로 다른 주소 {len(dup[n0])}곳으로 갑니다(쿼리만 다른 주소는 같은 곳으로 셈).",
                           "사용자가 같은 곳이라 생각하고 잘못 고를 수 있습니다.",
                           "관찰 기록 자동 확인(설계 권고, WCAG 2.2 3.2.4 일관된 식별과 관련)",
                           "같은 내용을 다른 경로로 여는 링크(언어·지역별 주소 등)라면 문제가 아닐 수 있습니다.",
                           "목적지가 정말 다르면 링크 이름에 어디로 가는지(영역·대상)를 덧붙여 구분합니다.",
                           "사람 확인 필요"))

    small = [e for e in first if _box(e) and (_box(e)[2] < MIN_TARGET or _box(e)[3] < MIN_TARGET)]
    if small:
        findings.append(_f("small", "보통" if len(small) >= 5 else "참고", f"첫 화면에서 24px보다 작은 누를 곳 {len(small)}개",
                           [_ev(e) for e in sorted(small, key=lambda e: _box(e)[2] * _box(e)[3])[:MAX_EVIDENCE]],
                           f"첫 화면(가로 {vp.get('width')}px)에 보이는 누를 수 있는 요소 {len(first)}개 중 {len(small)}개가 가로나 세로 24px보다 작습니다.",
                           "손가락·떨리는 손으로 정확히 누르기 어려울 수 있습니다.",
                           "WCAG 2.2 2.5.8 타깃 크기(최소)(AA)",
                           "예외: 주변에 24px 간격이 있음, 같은 기능의 큰 요소가 따로 있음, 문장 속 링크, 브라우저 기본 컨트롤, "
                           "크기가 꼭 필요한 경우. 간격 예외는 자동으로 확인하지 않았습니다.",
                           "누를 수 있는 영역을 최소 24×24px(권장 44×44px)로 넓히거나 주변 간격을 둡니다.",
                           "사람 확인 필요"))
    elif first:
        strengths.append("첫 화면의 누를 수 있는 요소가 모두 24px 이상입니다")

    if len(first) > DENSE_FIRST_SCREEN:
        findings.append(_f("dense", "참고", f"첫 화면에 누를 수 있는 곳이 {len(first)}개입니다", [],
                           f"첫 화면(스크롤 전)에 보이는 링크·버튼·입력이 {len(first)}개입니다.",
                           "처음 온 사용자가 무엇부터 해야 할지 고르기 어려울 수 있습니다(선택지가 많을수록 결정 시간이 늘어남).",
                           "관찰 기록 자동 확인(설계 권고, 공식 기준 아님)",
                           "포털·뉴스처럼 많은 선택지가 목적인 첫 화면은 정상일 수 있습니다.",
                           "이 화면의 주요 행동이 눈에 띄는지 사람이 확인하고, 필요하면 나머지를 메뉴로 묶습니다.",
                           "사람 확인 필요"))

    # h1은 문제로 올리지 않는다(D-064): 관찰 기록은 화면에 보이는 글자만 담아, 화면 낭독기용으로 숨긴 h1을 확인할 수 없다
    # (실사용 네이버: 관찰 기록엔 제목 요소가 0개였지만 같은 페이지 실행 기록에는 제목이 있었다).
    headings = [b for b in blocks if str(b.get("tag") or "").lower() == "h1"]
    if headings:
        strengths.append(f"h1 제목이 있습니다: ‘{' '.join(str(headings[0].get('text') or '').split())[:40]}’")

    order = {"높음": 0, "보통": 1, "참고": 2}
    findings.sort(key=lambda f: order[f["level"]])
    findings = findings[:5]
    for f in findings:
        f["shown"] = [e for e in f["evidence"] if e["box"]]
    if findings:
        summary = (f"첫 화면 관찰 기록(누를 수 있는 요소 {len(els)}개)에서 자동으로 확인할 수 있는 항목 중 "
                   f"{len(findings)}가지에서 개선할 점을 찾았습니다.")
    else:
        summary = f"첫 화면 관찰 기록(누를 수 있는 요소 {len(els)}개)에서 자동으로 확인한 항목에서는 문제를 찾지 못했습니다."
    return {"summary": summary, "strengths": strengths[:3], "findings": findings, "viewport": vp,
            "counts": {"interactive": len(els), "first_screen": len(first)},  # 화면 표시용(D-074 추가 관찰). 판정에는 쓰지 않는다
            "page": {"url": page.get("url"), "title": title, "captured_at": page.get("captured_at")},
            "checked": ["페이지 제목", "링크·버튼 이름(글자·aria-label)", "목적이 드러나지 않는 이름", "같은 이름 다른 목적지",
                        "첫 화면 누를 곳 크기(24px)", "첫 화면 선택지 수"],
            "not_checked": ["이미지 대체 텍스트(alt)", "h1 등 제목 구조(숨긴 제목은 관찰 기록에 없음)", "입력칸 레이블 연결", "명도 대비",
                            "키보드 조작·초점 표시", "모바일 화면"]}


EXTRA_KEYS = ("dup", "dense")  # 문제 수에 세지 않고 '추가 관찰'로 보여 주는 항목(D-074)


def _view_item(f: dict, vw: float, vh: float) -> dict:
    """한 항목을 화면용으로: 위치가 기록된 근거에만 1부터 번호를 붙인다(스크린샷 표시와 설명이 같은 번호)."""
    ev, n = [], 0
    for e in f.get("evidence") or []:
        b = e.get("box")
        mark = None
        if b and len(b) == 4 and vw and vh:
            # 사진 안으로 잘라 그린다(아래쪽 요소의 칸이 사진 밖 설명 글을 덮지 않게, D-108)
            x0, y0 = max(0.0, b[0]), max(0.0, b[1])
            x1, y1 = min(float(vw), b[0] + max(b[2], 6)), min(float(vh), b[1] + max(b[3], 6))
            if x1 > x0 and y1 > y0:
                n += 1
                mark = {"left": round(x0 / vw * 100, 2), "top": round(y0 / vh * 100, 2),
                        "width": round((x1 - x0) / vw * 100, 2), "height": round((y1 - y0) / vh * 100, 2)}
        ev.append({"no": n if mark else None, "text": (e.get("text") or "").strip() or "(이름 없음)", "mark": mark})
    verify = f.get("verify") or f.get("certainty") or ""
    return {"key": f.get("key"), "level": f.get("level"), "title": f.get("title") or "", "verify": verify,
            "human": verify == "사람 확인 필요", "fact": f.get("fact") or "", "evidence": ev,
            "marked": sum(1 for e in ev if e["mark"]), "check": f.get("exceptions") or "",
            "impact": f.get("impact") or "", "basis": f.get("basis") or "", "fix": f.get("fix") or "", "code": f.get("code") or ""}


def review_view(q: dict | None) -> dict | None:
    """과제 검토 화면의 '첫 화면 점검' 표시값(D-074). check() 결과를 나누기만 하고 새 판단을 만들지 않는다.
    같은 글자·다른 주소(dup)와 첫 화면 선택지 수(dense)는 '추가 관찰'로 옮겨 사람이 확인할 항목 수에서 뺀다.
    예전 형식의 결과(counts·verify 없음)도 그릴 수 있게 빠진 값은 비워 둔다."""
    if not q:
        return None
    vp = q.get("viewport") or {}
    vw, vh = vp.get("width") or 1280, vp.get("height") or 800
    items = [_view_item(f, vw, vh) for f in q.get("findings") or []]
    counts = q.get("counts") or {}
    return {"found": [i for i in items if i["key"] not in EXTRA_KEYS],
            "dup": next((i for i in items if i["key"] == "dup"), None),
            "dense": next((i for i in items if i["key"] == "dense"), None),
            "interactive": counts.get("interactive"), "first_screen": counts.get("first_screen"),
            "strengths": q.get("strengths") or [], "checked": q.get("checked") or [], "not_checked": q.get("not_checked") or [],
            "viewport": {"width": vw, "height": vh}}


def for_diagnosis(root: Path, diag: dict) -> dict | None:
    ev = load_evidence(root, diag.get("observation_run_id"))
    return check(ev) if ev else None
