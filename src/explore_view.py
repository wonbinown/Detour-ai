"""사이트 탐색 화면 구성(D-087): 기록을 나열하지 않고 '발견할 거리'로 묶는다.

- 사이트 대표 화면: 실제 저장 화면만 쓴다(운영팀 정밀 진단의 도착 화면 → 관찰 글 그림 → 챌린지 시작 화면). 없으면 그림 없이 분야 표시.
- 탐색 이야기: 운영팀 정밀 진단에서 사람이 도착 화면을 확인한 과제만. 'AI도 헤맨 순간'은 실제 기록(같은 버튼 반복·화면 변화 없음·
  도달 못 함·판정 불가)에서만 고른다. 접속 차단·탐색 시작 실패는 UX 이야기로 쓰지 않는다.
- 목적별 찾기: 실제 과제 문장·챌린지·글 제목에서 낱말로 묶는다(가짜 분류 없음).
- 접근 상태: '자동 탐색이 막힘'(차단·403)과 '탐색을 시작하지 못함'(팝업·행사 화면 등)을 나눈다. 원문은 자세히 보기에만.
숫자는 모두 실제 기록에서 센다. 참여자 수·인기 순위를 만들지 않는다.
"""
from __future__ import annotations

import re
from datetime import date

CAT_STYLE = {  # 분야 → (보조 색 이름, 아이콘 경로). 카드 전체를 칠하지 않고 작은 표시에만 쓴다
    "education": ("edu", "M3 8l9-4 9 4-9 4-9-4zM7 10v5c3 2 7 2 10 0v-5"),
    "shopping": ("shop", "M5 8h14l-1 12H6L5 8zM9 8V6a3 3 0 0 1 6 0v2"),
    "public": ("pub", "M4 10h16M6 10v8M10 10v8M14 10v8M18 10v8M3 20h18M12 3l9 5H3l9-5z"),
    "finance": ("fin", "M4 7h16v10H4zM4 11h16M8 15h3"),
    "devtools": ("dev", "M8 8l-4 4 4 4M16 8l4 4-4 4M13 6l-2 12"),
    "community": ("com", "M4 5h16v10H9l-5 4z"),
    "other": ("etc", "M12 4a8 8 0 1 0 0 16 8 8 0 0 0 0-16z"),
}

# 목적(사람이 하려는 일) → 과제 문장에 나오는 낱말. 실제 문장에 걸리는 것만 화면에 보인다
PURPOSES = [
    ("support", "고객센터·문의", ("고객센터", "문의", "상담", "연락처", "전화번호", "자주 묻는", "질문")),
    ("return", "배송·반품", ("반품", "배송", "교환", "환불", "택배")),
    ("learn", "강의·수강", ("강의", "강좌", "수강", "이수", "학점", "입문")),
    ("money", "금리·상품", ("금리", "예금", "적금", "대출", "이율", "송금", "상품")),
    ("docs", "사용 안내·문서", ("시작", "가이드", "문서", "설정", "사용법", "요금제", "한도", "SSH", "배포")),
    ("apply", "신청·자격·서류", ("신청", "자격", "서류", "대상", "검진", "지원")),
    ("place", "매장·위치·시간", ("매장", "지점", "위치", "영업시간", "운영시간", "유실물")),
    ("board", "게시판·규칙", ("게시판", "규칙", "공지", "게시글", "커뮤니티")),
    ("rank", "순위·새 소식", ("순위", "인기", "많이 팔린", "새로", "최근", "베스트")),
]
PURPOSE_LABEL = {k: v for k, v, _ in PURPOSES}

_BLOCKED = re.compile(r"차단|거부|403|막(았|힘|혀)|접속할 수 없")
_PAREN = re.compile(r"\s*\([^)]*\)\s*$")


def purposes_of(text: str) -> list:
    t = text or ""
    return [k for k, _, words in PURPOSES if any(w in t for w in words)]


def access_state(ops: dict | None) -> dict | None:
    """운영팀 진단이 건너뛴 사이트의 상태(사람용 문장). 차단과 시작 실패를 섞지 않는다. 기록이 있으면 None."""
    if not ops or ops.get("tasks") or not ops.get("skipped"):
        return None
    raw = ops["skipped"]
    if _BLOCKED.search(raw):
        return {"kind": "blocked", "label": "자동 탐색이 막힌 사이트",
                "text": "이 사이트는 자동 브라우저의 접속을 막아 AI가 둘러볼 수 없었습니다. 사이트의 보안 설정이며 사용성 평가가 아닙니다.",
                "detail": raw}
    return {"kind": "start_failed", "label": "AI가 탐색을 시작하지 못한 사이트",
            "text": "첫 화면에서 " + _PAREN.sub("", raw).rstrip(".") + ". 그래서 이번에는 AI 탐색 기록이 없습니다.", "detail": raw}


def _stuck(t: dict) -> bool:
    path = " ".join(t.get("path") or [])
    # 실제로 헤맨 흔적만: 도달 못 함, 화면 변화 없는 클릭, 같은 행동 반복. '판정 불가'는 판정자가 확정하지 못한 것이라 헤맨 것이 아니다
    return t.get("kind") == "not_reached" or "변화 미관측" in path or "반복" in (t.get("line") or "")


def task_tag(t: dict) -> str:
    if _stuck(t):
        return "AI도 헤맨 순간"
    if t.get("kind") == "reached" and (t.get("clicks") or 0) <= 2:
        return "한 번에 찾은 길"
    return "AI가 찾아간 길"


def story_title(goal: str) -> str:
    """과제 문장 그대로(끝의 마침표만 뗀다). 실제 과제를 바꿔 쓰지 않는다."""
    return (goal or "").strip().rstrip(".")


def stories(sites: list, limit: int = 3, today: date | None = None) -> list:
    """운영팀이 확인한 과제에서 이야기 고르기: 헤맨 순간 1, 한 번에 찾은 길 1, 그 밖 1. 날마다 다른 것을 앞에 둔다(다시 볼 이유).
    그림(도착 화면)이 있는 과제만."""
    pool = []
    for s in sites:
        for i, t in enumerate(((s.get("ops") or {}).get("tasks")) or []):
            if t.get("final_img"):
                pool.append({"site": s, "task": t, "idx": i, "tag": task_tag(t), "route": route(t)})
    if not pool:
        return []
    shift = (today or date.today()).toordinal()
    out = []
    for tag in ("AI도 헤맨 순간", "한 번에 찾은 길", "AI가 찾아간 길"):
        group = [p for p in pool if p["tag"] == tag]
        if group:
            out.append(group[shift % len(group)])
    rest = [p for p in pool if p not in out]
    while len(out) < limit and rest:
        out.append(rest.pop(shift % len(rest)))
    return out[:limit]


_CLICK = re.compile(r"^‘(.+?)’\s*클릭(?:\s*\((.+)\))?")
END_LABEL = {"reached": "도착", "undetermined": "판단 보류", "not_reached": "도착 못 함", "blocked": "로그인에서 멈춤"}


def route(t: dict, max_clicks: int = 5) -> list:
    """실제 클릭 기록 → 노선도 정거장. 첫 화면 → 누른 메뉴들 → 끝(도착·판단 보류·도착 못 함).
    '(변화 미관측)'은 화면이 그대로인 정거장, '(안전 정책이 차단)'은 DETOUR가 안전을 위해 누르지 않은 정거장(사이트 문제가 아님),
    바로 앞과 같은 메뉴를 다시 누르면 '다시'. 판단 문장(여기서 목표를…)은 끝 정거장이 대신한다. 길면 가운데를 '+n곳'으로 접는다."""
    stops, prev = [], None
    for step in t.get("path") or []:
        m = _CLICK.match(step.strip())
        if not m:
            continue
        label, note = m.group(1).rstrip("…").strip(), m.group(2) or ""
        kind = "same" if "변화" in note else ("guard" if "안전" in note else ("again" if label == prev else "click"))
        stops.append({"k": kind, "label": label})
        prev = label
    if len(stops) > max_clicks:
        hidden = len(stops) - (max_clicks - 1)
        stops = stops[:2] + [{"k": "more", "label": f"+{hidden}곳"}] + stops[-(max_clicks - 3):]
    end = {"k": "end-" + (t.get("kind") or "undetermined"), "label": END_LABEL.get(t.get("kind"), "끝")}
    return [{"k": "start", "label": "첫 화면"}, *stops, end]


def first_post_image(body: str) -> str | None:
    m = re.search(r"^!\[[^\]]*\]\((/static/posts/[^)]+)\)$", body or "", re.M)
    return m.group(1) if m else None


def pick_image(site: dict, ops_img, post_imgs: dict, challenge_imgs: dict) -> dict | None:
    """대표 화면: 운영팀 도착 화면(도달한 과제 먼저) → 관찰 글 그림 → 챌린지 시작 화면. ops_img(name) → 주소."""
    tasks = ((site.get("ops") or {}).get("tasks")) or []
    for t in sorted(tasks, key=lambda t: t.get("kind") != "reached"):
        if t.get("final_img"):
            return {"src": ops_img(t["final_img"]), "from": "AI 탐색 화면", "date": (site.get("ops") or {}).get("run_date")}
    if post_imgs.get(site["key"]):
        return {"src": post_imgs[site["key"]], "from": "관찰 글 화면", "date": None}
    if challenge_imgs.get(site["key"]):
        return {"src": challenge_imgs[site["key"]], "from": "챌린지 화면", "date": None}
    return None
