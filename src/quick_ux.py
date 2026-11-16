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
    return " ".join(str(e.get("text") or e.get("aria_label") or "").split())


def _box(e: dict) -> list | None:
    b = e.get("bounding_box") or {}
    if not (e.get("visible") and e.get("in_viewport") and b.get("width", 0) > 0 and b.get("height", 0) > 0):
        return None
    return [round(b["x"], 1), round(b["y"], 1), round(b["width"], 1), round(b["height"], 1)]


def _ev(e: dict) -> dict:
    return {"id": e.get("element_id"), "text": _name(e)[:40] or "(이름 없음)", "role": e.get("role") or e.get("tag"), "box": _box(e)}


def _code_link(text: str) -> str:
    return (f'<!-- 지금 -->\n<a href="...">{text}</a>\n\n<!-- 바꾼다면: 무엇으로 가는지 글자로 -->\n'
            f'<a href="...">공지사항 더 보기</a>\n<!-- 글자를 바꿀 수 없다면 -->\n<a href="..." aria-label="공지사항 더 보기">{text}</a>')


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
        findings.append({"key": "title", "level": "높음", "title": "페이지 제목(<title>)이 비어 있습니다",
                         "evidence": [], "fact": "관찰 기록의 페이지 제목이 비어 있습니다.",
                         "impact": "브라우저 탭·검색 결과·화면 낭독기에서 어떤 페이지인지 알 수 없습니다.",
                         "fix": "페이지마다 '페이지 이름 - 사이트 이름' 형식의 제목을 넣습니다.",
                         "code": "<title>공지사항 - 예시대학교</title>", "basis": "WCAG 2.2 2.4.2 페이지 제목(A)", "certainty": "확정"})
    elif title.lower() in {"home", "홈", "index", "main", "메인", host.lower()}:
        findings.append({"key": "title", "level": "보통", "title": f"페이지 제목 ‘{title}’이 목적을 설명하지 않습니다",
                         "evidence": [], "fact": f"페이지 제목이 ‘{title}’입니다.", "impact": "여러 탭을 열었을 때 구분이 어렵습니다.",
                         "fix": "사이트 이름과 이 페이지의 목적을 함께 적습니다.", "code": f"<title>{host or '사이트'} - 무엇을 하는 곳인지 한 줄</title>",
                         "basis": "WCAG 2.2 2.4.2 페이지 제목(A)", "certainty": "검토 필요"})
    else:
        strengths.append(f"페이지 제목이 있습니다: ‘{title[:50]}’")

    nameless = [e for e in els if not _name(e) and (e.get("role") in ("link", "button") or e.get("tag") in ("a", "button"))]
    if nameless:
        findings.append({"key": "nameless", "level": "높음", "title": f"글자도 aria-label도 없는 링크·버튼 {len(nameless)}개",
                         "evidence": [_ev(e) for e in nameless[:MAX_EVIDENCE]],
                         "fact": "관찰 기록에서 이 요소들의 글자와 aria-label이 모두 비어 있습니다. 이미지의 대체 텍스트(alt)는 관찰 기록에 없어 확인하지 못했습니다.",
                         "impact": "화면 낭독기 사용자는 이 링크·버튼이 무엇을 하는지 들을 수 없습니다.",
                         "fix": "아이콘만 있는 버튼에 aria-label을 넣거나, 안의 이미지에 의미 있는 alt를 넣습니다.",
                         "code": '<button type="button" aria-label="검색 열기"><svg aria-hidden="true">…</svg></button>',
                         "basis": "WCAG 2.2 4.1.2 이름·역할·값(A), 2.4.4 링크 목적(A)", "certainty": "검토 필요"})
    elif els:
        strengths.append("관찰한 링크·버튼에 모두 글자나 aria-label이 있습니다")

    generic = [e for e in els if _name(e).lower() in GENERIC_TEXTS]
    if generic:
        texts = sorted({_name(e) for e in generic})
        findings.append({"key": "generic", "level": "보통", "title": f"‘{'’, ‘'.join(texts[:3])}’처럼 목적이 드러나지 않는 이름 {len(generic)}개",
                         "evidence": [_ev(e) for e in generic[:MAX_EVIDENCE]],
                         "fact": f"링크·버튼 {len(generic)}개의 이름이 일반적인 말({', '.join(texts[:5])})입니다.",
                         "impact": "링크 목록만 훑는 사용자나 화면 낭독기 사용자는 어디로 가는지 알 수 없습니다. 주변 문맥으로 알 수 있는지는 사람이 확인해야 합니다.",
                         "fix": "‘무엇’을 함께 적습니다(예: ‘공지사항 더 보기’). 디자인상 줄일 수 없다면 aria-label로 보충합니다.",
                         "code": _code_link(texts[0]), "basis": "WCAG 2.2 2.4.4 링크 목적(맥락 안에서)(A)", "certainty": "검토 필요"})

    same_name = {}
    for e in els:
        n = _name(e)
        if n and e.get("href"):
            same_name.setdefault(n, set()).add(e["href"].split("#")[0])
    dup = {n: h for n, h in same_name.items() if len(h) > 1 and n.lower() not in GENERIC_TEXTS}
    if dup:
        n0 = next(iter(dup))
        findings.append({"key": "dup", "level": "참고", "title": f"같은 이름으로 다른 곳에 가는 링크 {len(dup)}종",
                         "evidence": [_ev(e) for e in els if _name(e) in dup][:MAX_EVIDENCE],
                         "fact": f"예: ‘{n0}’이라는 링크가 서로 다른 주소 {len(dup[n0])}곳으로 갑니다.",
                         "impact": "사용자가 같은 곳이라 생각하고 잘못 고를 수 있습니다.",
                         "fix": "목적지가 다르면 이름도 구분합니다.", "code": f'<a href="/a">{n0} (학부)</a>\n<a href="/b">{n0} (대학원)</a>',
                         "basis": "관찰 기록 자동 확인(설계 권고)", "certainty": "검토 필요"})

    small = [e for e in first if _box(e) and (_box(e)[2] < MIN_TARGET or _box(e)[3] < MIN_TARGET)]
    if small:
        findings.append({"key": "small", "level": "보통" if len(small) >= 5 else "참고",
                         "title": f"첫 화면에서 24px보다 작은 누를 곳 {len(small)}개",
                         "evidence": [_ev(e) for e in sorted(small, key=lambda e: _box(e)[2] * _box(e)[3])[:MAX_EVIDENCE]],
                         "fact": f"첫 화면(가로 {vp.get('width')}px)에 보이는 누를 수 있는 요소 {len(first)}개 중 {len(small)}개가 가로나 세로 24px보다 작습니다.",
                         "impact": "손가락·떨리는 손으로 정확히 누르기 어렵습니다. 문장 속 링크나 충분한 간격이 있으면 기준의 예외일 수 있습니다.",
                         "fix": "누를 수 있는 영역을 최소 24×24px(권장 44×44px)로 넓히거나 주변 간격을 둡니다.",
                         "code": "a.icon-link, button.icon {\n  min-width: 24px;\n  min-height: 24px;\n  padding: 8px; /* 글자는 그대로, 누를 영역만 넓힘 */\n}",
                         "basis": "WCAG 2.2 2.5.8 타깃 크기(최소)(AA)", "certainty": "검토 필요"})
    elif first:
        strengths.append("첫 화면의 누를 수 있는 요소가 모두 24px 이상입니다")

    if len(first) > DENSE_FIRST_SCREEN:
        findings.append({"key": "dense", "level": "참고", "title": f"첫 화면에 누를 수 있는 곳이 {len(first)}개입니다",
                         "evidence": [], "fact": f"첫 화면(스크롤 전)에 보이는 링크·버튼·입력이 {len(first)}개입니다.",
                         "impact": "처음 온 사용자가 무엇부터 해야 할지 고르기 어려울 수 있습니다(선택지가 많을수록 결정 시간이 늘어남).",
                         "fix": "주요 행동 2~3개를 눈에 띄게 하고, 나머지는 메뉴 안으로 묶습니다.", "code": "",
                         "basis": "관찰 기록 자동 확인(설계 권고)", "certainty": "참고"})

    headings = [b for b in blocks if str(b.get("tag") or "").lower() == "h1"]
    if blocks and not headings:
        findings.append({"key": "h1", "level": "참고", "title": "문서에 h1 제목이 없습니다", "evidence": [],
                         "fact": "관찰한 문서 글자에서 h1 요소를 찾지 못했습니다.",
                         "impact": "화면 낭독기 사용자가 이 페이지의 주제로 바로 이동하기 어렵습니다.",
                         "fix": "페이지의 주제를 h1 하나로 표시합니다(시각 디자인은 그대로 둘 수 있음).",
                         "code": '<h1 class="visually-hidden">공지사항</h1>', "basis": "제목 구조 권고(WCAG 2.2 1.3.1·2.4.6 관련)",
                         "certainty": "검토 필요"})
    elif headings:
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
            "page": {"url": page.get("url"), "title": title, "captured_at": page.get("captured_at")},
            "checked": ["페이지 제목", "링크·버튼 이름(글자·aria-label)", "목적이 드러나지 않는 이름", "같은 이름 다른 목적지",
                        "첫 화면 누를 곳 크기(24px)", "첫 화면 선택지 수", "h1 제목"],
            "not_checked": ["이미지 대체 텍스트(alt)", "입력칸 레이블 연결", "명도 대비", "키보드 조작·초점 표시", "모바일 화면"]}


def for_diagnosis(root: Path, diag: dict) -> dict | None:
    ev = load_evidence(root, diag.get("observation_run_id"))
    return check(ev) if ev else None
