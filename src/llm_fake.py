"""결정적(deterministic) 가짜 LLM provider — DETOUR_LLM_PROVIDER=fake.

목적: API 키 없이 전체 파이프라인(관찰 -> Task -> 검증 -> 실행 -> 판정 -> 마찰 분석 -> 화면)을
끝까지 자동 실행·테스트하기 위한 Mock이다. 출력은 규칙으로 만들어지며, 모든 결과의 model 필드에
"fake-deterministic"이 기록돼 실제 LLM 결과와 구분된다. **이 provider의 결과를 Task 품질,
에이전트 성능, UX 판단의 근거로 쓰면 안 된다.**

규칙 요약:
- Task Discovery: 첫 화면의 일반 링크 라벨 L(최대 2개)로 "'L' 관련 정보를 찾아 확인한다"를 만든다.
- Success criteria: "'L' 관련 페이지가 열려 있다"(단서 L).
- Step 결정: 현재 제목·주요 제목에 L이 있으면 finish_success, 아니면 라벨이 L인 요소를 click
  (이미 누른 요소면 finish_failure).
- Judge: 단서 L이 최종 화면 텍스트에 있으면 yes(인용 = 화면의 실제 문자열), 없으면 no(인용 = 화면 제목).
- Friction: goal 후보 = 라벨 L 요소(없으면 첫 요소), 점수 = 60.
"""

from __future__ import annotations

import json
import re

FAKE_MODEL_NAME = "fake-deterministic"

_GENERIC_LABELS = {"home", "홈", "skip to content", "본문 바로가기", "menu", "메뉴", "search", "검색", "more", "더보기"}
_QUOTED_RE = re.compile(r"'([^']{1,60})'")


def _json_blocks(text: str) -> list:
    """프롬프트 안의 JSON 값(객체/배열)을 모두 찾는다."""
    dec = json.JSONDecoder()
    out = []
    i = 0
    while i < len(text):
        if text[i] in "[{":
            try:
                value, end = dec.raw_decode(text, i)
                out.append(value)
                i = end
                continue
            except ValueError:
                pass
        i += 1
    return out


def _goal(text: str) -> str:
    m = re.search(r"(?:목표 Task|사용자 목표\(Task\)|사용자 목표):\s*(.+)", text)
    return m.group(1).strip() if m else ""


def _label(goal: str) -> str:
    m = _QUOTED_RE.search(goal)
    return m.group(1) if m else goal[:12]


def _elements(text: str) -> list:
    for block in reversed(_json_blocks(text)):
        if isinstance(block, list) and block and isinstance(block[0], dict) and "element_id" in block[0]:
            return block
        if isinstance(block, dict) and isinstance(block.get("elements"), list):
            return block["elements"]
    return []


def _discover_tasks(user: str) -> dict:
    from .browser_safety import check_action

    evidence = next((b for b in _json_blocks(user) if isinstance(b, dict) and "elements" in b), {"elements": []})
    tasks = []
    for e in evidence.get("elements", []):
        text = (e.get("text") or "").strip()
        if e.get("tag") != "a" or not e.get("in_viewport") or not (2 <= len(text) <= 30):
            continue
        if text.lower() in _GENERIC_LABELS or not check_action("click", e).allowed:
            continue
        tasks.append({
            "task_id": f"T-{len(tasks) + 1:03d}",
            "task": f"'{text}' 관련 정보를 찾아 확인한다",
            "confidence": "medium",
            "evidence_ids": [e["element_id"]],
            "rationale": "[FAKE] 첫 화면 링크 라벨에서 규칙으로 만든 Task",
        })
        if len(tasks) == 2:
            break
    return {"task_candidates": tasks}


def _decide_step(user: str) -> dict:
    label = _label(_goal(user)).lower()
    page_lines = []
    for line in user.splitlines():
        if line.startswith("현재 페이지 제목:") or line.startswith("현재 페이지의 주요 제목"):
            page_lines.append(line.lower())
    if label and any(label in line for line in page_lines):
        return {"action": "finish_success", "element_id": None, "reason": "[FAKE] 제목에 목표 라벨이 보인다"}
    clicked = set(re.findall(r"action=click element_text='([^']*)'", user))
    for e in _elements(user):
        text = (e.get("text") or e.get("aria_label") or "").strip()
        if text and text.lower() == label and text not in clicked:
            return {"action": "click", "element_id": e["element_id"], "reason": "[FAKE] 목표 라벨과 같은 요소"}
    return {"action": "finish_failure", "element_id": None, "reason": "[FAKE] 목표 라벨 요소를 찾지 못함"}


def _success_criteria(user: str) -> dict:
    label = _label(_goal(user))
    title_m = re.search(r'"title":\s*"([^"]*)"', user.split("<<<PAGE_DATA", 1)[-1])
    start_title = title_m.group(1) if title_m else ""
    return {"success_criteria": [{
        "criterion": f"'{label}' 관련 페이지가 열려 있다",
        "observable_signal": label,
        "evidence_ids": [],
    }], "already_met_on_start_page": bool(label) and label.lower() in start_title.lower()}


def _judge(user: str) -> dict:
    page = user.split("<<<PAGE_DATA", 1)[-1]
    title_m = re.search(r"제목:\s*(.+)", page)
    title = title_m.group(1).strip() if title_m else ""
    results = []
    for cid, signal in re.findall(r"- (SC-\d+): .*?\(단서: (.*?)\)", user):
        idx = page.lower().find(signal.lower()) if signal and signal != "없음" else -1
        if idx >= 0:
            results.append({"criterion_id": cid, "met": "yes", "evidence_quote": page[idx: idx + len(signal)],
                            "reason": "[FAKE] 단서가 최종 화면에 있다"})
        else:
            results.append({"criterion_id": cid, "met": "no", "evidence_quote": title,
                            "reason": "[FAKE] 단서가 최종 화면에 없다"})
    return {"criteria": results}


def _goal_target(user: str) -> dict:
    label = _label(_goal(user)).lower()
    elements = _elements(user)
    pick = next((e for e in elements if (e.get("text") or "").strip().lower() == label), elements[0] if elements else None)
    if pick is None:
        return {"goal_candidates": [], "primary_target_element_id": "", "primary_target_reason": ""}
    return {"goal_candidates": [{"element_id": pick["element_id"], "reason": "[FAKE] 규칙 선택"}],
            "primary_target_element_id": pick["element_id"], "primary_target_reason": "[FAKE] 규칙 선택"}


def _lab_ideas(user: str) -> dict:
    import json as _json
    m = re.search(r"<<FACTS_JSON>>\n(.*?)\n<</FACTS_JSON>>", user, re.S)
    facts = (_json.loads(m.group(1)) if m else {}).get("facts") or []
    els = [f for f in facts if f.get("kind") not in ("제목", "제목글")]
    if not els:
        return {"ideas": []}
    names = [f["text"] for f in els[:8]]
    ev = [els[0]["id"]]
    return {"ideas": [
        {"slot": "practical", "title": "[FAKE] 조건으로 고르기", "one_liner": "[FAKE] 고정 응답", "user_can": ["[FAKE] 조건 선택"],
         "attach_screen": "첫 화면", "attach_evidence": ev, "why": [{"text": "[FAKE] 첫 화면에 메뉴가 있다", "evidence": ev}],
         "hypotheses": ["[FAKE] 가설"], "template": "filter",
         "demo": {"filter": {"facets": [{"name": "종류", "options": ["가", "나"]}],
                             "items": [{"name": n, "desc": "[FAKE]", "tags": ["가" if i % 2 else "나"]} for i, n in enumerate(names[:6])]},
                  "mission": None, "booking": None}},
        {"slot": "playful", "title": "[FAKE] AI보다 먼저 찾기", "one_liner": "[FAKE] 고정 응답", "user_can": ["[FAKE] 찾기"],
         "attach_screen": "첫 화면", "attach_evidence": ev, "why": [{"text": "[FAKE] 찾을 곳이 있다", "evidence": ev}],
         "hypotheses": [], "template": "mission",
         "demo": {"mission": {"prompt": f"[FAKE] ‘{names[0]}’을 찾아 누르세요", "target_text": names[0]}, "filter": None, "booking": None}}]}


def _visual_review(user_prompt: str) -> dict:
    """[FAKE] 받은 첫 화면 요소에서 고른 결정적 제안. 검증 흐름을 시험하려고 화면에 없는 요소를 가리키는 제안 하나를 일부러 섞는다."""
    import re as _re

    m = _re.search(r"<page_data>\n(.*?)\n</page_data>", user_prompt, _re.S)
    data = json.loads(m.group(1)) if m else {"elements": []}
    els = [e for e in data.get("elements") or [] if e.get("text")]
    links = [e for e in els if e.get("role") == "link"]
    out = []
    if links:
        e = links[0]
        out.append({"category": "label_wording", "title": "[FAKE] 링크 이름에 목적지를 더 적기", "location": "[FAKE] 첫 화면 위쪽",
                    "element_ids": [e["id"]], "region": None, "why": "[FAKE] 고정 문장", "evidence": f"[FAKE] '{e['text']}' 링크",
                    "current_text": e["text"], "proposal": "[FAKE] 목적지를 이름에 넣는다", "example_after": f"[FAKE] {e['text']} 바로 보기",
                    "assumption": f"[FAKE] 주소 {e.get('href_path') or ''}로 추정", "human_check": "[FAKE] 목적지 확인",
                    "guide_ids": ["WCAG22-2.4.4-LINK-PURPOSE", "KRDS-BUTTON-LABEL-VERB"]})
    out.append({"category": "primary_action", "title": "[FAKE] 주요 행동을 첫 화면 가운데에", "location": "[FAKE] 첫 화면 가운데",
                "element_ids": [], "region": {"x": 0.3, "y": 0.3, "w": 0.4, "h": 0.2}, "why": "[FAKE] 고정 문장",
                "evidence": "[FAKE] 고정 문장", "current_text": "", "proposal": "[FAKE] 고정 문장", "example_after": "[FAKE] 고정 문장",
                "assumption": "", "human_check": "[FAKE] 고정 문장", "guide_ids": ["COGA-4.3.4-KEY-ACTIONS-STAND-OUT"]})
    out.append({"category": "navigation", "title": "[FAKE] 화면에 없는 메뉴", "location": "[FAKE]", "element_ids": ["E-9999"],
                "region": None, "why": "[FAKE] 고정 문장", "evidence": "[FAKE] 고정 문장", "current_text": "", "proposal": "[FAKE] 고정 문장",
                "example_after": "[FAKE] 고정 문장", "assumption": "", "human_check": "", "guide_ids": []})
    return {"summary": "[FAKE] 고정 응답입니다. 실제 화면을 분석하지 않았습니다.", "suggestions": out, "cannot_judge": ["[FAKE] 클릭 결과"]}


def respond(system_prompt: str, user_prompt: str, schema: dict) -> dict:
    props = set((schema or {}).get("properties", {}).keys())
    if "task_candidates" in props:
        return _discover_tasks(user_prompt)
    if "action" in props:
        d = _decide_step(user_prompt)
        if "evidence" in props:  # D-104: 완료할 때 화면 본문에서 가장 긴 문구를 근거로 붙인다(내용은 의미 없음)
            m = re.search(r"지금 화면에 보이는 본문 글자: (.*)", user_prompt)
            lines = sorted([t.strip() for t in (m.group(1).split(" | ") if m else []) if t.strip() and t.strip() != "없음"], key=len, reverse=True)
            d["evidence"] = ([{"target": "[FAKE] 과제 대상", "kind": "fact", "quotes": lines[:1]}]
                             if d["action"] == "finish_success" and lines else [])
        return d
    if "success_criteria" in props:
        return _success_criteria(user_prompt)
    if "criteria" in props:
        return _judge(user_prompt)
    if "goal_candidates" in props:
        return _goal_target(user_prompt)
    if "ideas" in props:  # 기능 하나 더하기(D-063): 관찰 근거로 정한 고정 제안 — 내용은 의미 없음
        return _lab_ideas(user_prompt)
    if "suggestions" in props and "cannot_judge" in props:  # AI 화면 분석(D-101): 받은 요소 목록으로 만든 고정 응답 — 내용은 의미 없음
        return _visual_review(user_prompt)
    if "screen_findings" in props:  # 화면 이미지 UX 분석(D-059): 고정 응답 — 내용은 의미 없음
        return {"screen_summary": "[FAKE] 고정 응답입니다. 실제 이미지를 분석하지 않았습니다.",
                "strengths": ["[FAKE] 제목이 화면 위쪽에 있습니다"],
                "screen_findings": [
                    {"title": "[FAKE] 주요 버튼이 눈에 덜 띕니다", "observation": "[FAKE] 화면 오른쪽 위의 버튼", "why": "[FAKE] 고정 문장",
                     "fix": "[FAKE] 고정 문장", "region": {"x": 0.6, "y": 0.05, "w": 0.3, "h": 0.1}, "confidence": "보통"},
                    {"title": "[FAKE] 글자가 작습니다", "observation": "[FAKE] 화면 아래쪽 본문", "why": "[FAKE] 고정 문장",
                     "fix": "[FAKE] 고정 문장", "region": None, "confidence": "낮음"}],
                "cannot_judge": ["[FAKE] 클릭 결과"]}
    if "industry" in props:
        return {"industry": "education", "reason": "[FAKE] 고정 분류"}
    if props == {"score", "reason"}:
        return {"score": 60, "reason": "[FAKE] 고정 점수 — 의미 없음"}
    raise ValueError(f"fake provider가 모르는 schema입니다: {sorted(props)}")
