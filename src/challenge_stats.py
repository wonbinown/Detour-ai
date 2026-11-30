"""사람 vs AI 챌린지의 여러 사람 비교와 단계별 비교(CHALLENGE-02 §5·§6).

원칙(CHALLENGE-01·D-059 그대로)
- 모으는 기록: '익명 통계에 포함'에 동의한(client.share_stats) 서로 다른 참여자의 **첫 끝난 시도**만. 무효(voided) 시도는 빼고,
  서로 다른 참여자가 MIN_PEOPLE명 미만이면 참여자 수만 돌려준다(도달 비율·중앙값·갈림길은 숨김).
- 평균이 아니라 중앙값·분포. 도달 비율은 'n/분모'로만 쓰고 '사람 성공률'이라 부르지 않는다. 순위는 만들지 않는다.
- 개인 결과(내 기록)는 본인 결과 화면에서만 쓴다. 여기서는 집계 숫자와 요소 이름(저장 화면에 이미 있는 글자)만 내보낸다.
"""
from __future__ import annotations

import json
from collections import Counter
from pathlib import Path

from . import challenge, first_click

MIN_PEOPLE = first_click.MIN_PEOPLE


def median(xs):
    xs = sorted(x for x in xs if x is not None)
    if not xs:
        return None
    n = len(xs)
    return xs[n // 2] if n % 2 else round((xs[n // 2 - 1] + xs[n // 2]) / 2)


def consented_firsts(root: Path, cid: str) -> list:
    """동의한 서로 다른 참여자의 첫 끝난 시도(시작 순). 각 행: id, participant, result, metrics(dict)."""
    with challenge._db(root) as conn:
        rows = conn.execute("SELECT a.id, a.participant, a.client, a.result, a.started_at, m.data FROM challenge_attempts a "
                            "LEFT JOIN challenge_metrics m ON m.attempt_id = a.id WHERE a.challenge_id = ? AND a.actor_kind = 'human' "
                            "AND a.status IN ('finished', 'expired') ORDER BY a.started_at", (cid,)).fetchall()
    firsts: dict = {}
    for r in rows:
        try:
            ok = json.loads(r["client"] or "{}").get("share_stats") is True
        except ValueError:
            ok = False
        if ok and r["participant"] not in firsts:
            firsts[r["participant"]] = {"id": r["id"], "participant": r["participant"], "result": r["result"],
                                        "metrics": json.loads(r["data"] or "{}")}
    return list(firsts.values())


def replay(events: list) -> dict:
    """이벤트를 서버 규칙(challenge.record_events)대로 다시 걸어, 가장 멀리 간 화면과 처음 AI 경로 밖을 누른 화면을 찾는다.
    화면 번호는 저장 화면 순번(0부터). 시간은 화면에 들어온 뒤 걸린 시간(ms)."""
    page, far, first_off = 0, 0, None
    for e in events:
        if e["kind"] == "click":
            if e.get("path_relation") == "on_ai_path":
                page += 1
                far = max(far, page)
            elif first_off is None:
                first_off = {"page": page, "element": e.get("element_ref"), "relation": e.get("path_relation")}
        elif e["kind"] == "back" and page > 0:
            page -= 1
    return {"far": far, "first_off": first_off}


def _events_for(root: Path, ids: list) -> dict:
    if not ids:
        return {}
    out: dict = {i: [] for i in ids}
    with challenge._db(root) as conn:
        for r in conn.execute("SELECT * FROM challenge_events WHERE attempt_id IN (%s) ORDER BY attempt_id, seq" % ",".join("?" * len(ids)),
                              ids).fetchall():
            out[r["attempt_id"]].append(dict(r))
    return out


def _element_text(page: dict, element_id) -> str | None:
    if element_id is None:
        return None
    for e in page.get("elements") or []:
        if str(e.get("id")) == str(element_id):
            return (e.get("text") or "").strip() or None
    go = page.get("go") or {}
    if str(go.get("id")) == str(element_id):
        return (go.get("text") or "").strip() or None
    return None


def crowd(root: Path, ch: dict) -> dict:
    """한 챌린지의 여러 사람 비교. enough=False면 people(참여자 수)만 믿을 수 있는 값이다."""
    firsts = consented_firsts(root, ch["id"])
    pages = (ch.get("snapshot") or {}).get("pages") or []
    out = {"people": len(firsts), "min": MIN_PEOPLE, "enough": len(firsts) >= MIN_PEOPLE}
    if not out["enough"] or not pages:
        return out
    evs = _events_for(root, [f["id"] for f in firsts])
    walks = [replay(evs.get(f["id"], [])) for f in firsts]
    n = len(firsts)
    reached = [f for f in firsts if f["result"] == "reached"]
    # 단계별 통과: i번째 저장 화면(0 = 시작 화면)까지 온 시도 수. 마지막 칸이 목적지.
    funnel = [{"page": i, "count": sum(1 for w in walks if w["far"] >= i), "dest": i == len(pages) - 1} for i in range(len(pages))]
    offs = Counter(w["first_off"]["page"] for w in walks if w["first_off"])
    split = None
    if offs:
        idx, cnt = offs.most_common(1)[0]
        els = Counter(w["first_off"]["element"] for w in walks if w["first_off"] and w["first_off"]["page"] == idx and w["first_off"]["element"])
        top = [{"text": _element_text(pages[idx], e), "count": c} for e, c in els.most_common(3)]
        split = {"page": idx, "count": cnt, "ai_text": ((pages[idx].get("go") or {}).get("text") or "").strip() or None,
                 "top": [t for t in top if t["text"]]}
    out.update({
        "attempts": n, "reached": len(reached),
        "median_time_ms": median([f["metrics"].get("human_interaction_time") for f in reached]),
        "median_clicks": median([f["metrics"].get("human_click_count") for f in firsts]),
        "median_first_click_ms": median([f["metrics"].get("human_first_click_time") for f in firsts]),
        "funnel": funnel, "split": split,
    })
    return out


def people_counts(root: Path, ids: list) -> dict:
    """목록 카드용: 챌린지별 서로 다른 참여자 수(끝난 사람 시도). 숫자 하나라 동의와 무관하게 센다(개인 기록을 드러내지 않는다)."""
    if not ids:
        return {}
    with challenge._db(root) as conn:
        rows = conn.execute("SELECT challenge_id, COUNT(DISTINCT participant) AS n FROM challenge_attempts WHERE actor_kind = 'human' "
                            "AND status IN ('finished', 'expired') AND challenge_id IN (%s) GROUP BY challenge_id" % ",".join("?" * len(ids)),
                            ids).fetchall()
    return {r["challenge_id"]: r["n"] for r in rows}


def agent_times(root: Path, ids: list) -> dict:
    """목록 카드용: AI 1회 실행의 걸린 시간(ms)."""
    if not ids:
        return {}
    with challenge._db(root) as conn:
        rows = conn.execute("SELECT a.challenge_id, m.data FROM challenge_attempts a JOIN challenge_metrics m ON m.attempt_id = a.id "
                            "WHERE a.actor_kind = 'agent' AND a.challenge_id IN (%s)" % ",".join("?" * len(ids)), ids).fetchall()
    out = {}
    for r in rows:
        try:
            out[r["challenge_id"]] = json.loads(r["data"] or "{}").get("agent_execution_time")
        except ValueError:
            pass
    return out


def overview(root: Path) -> dict:
    """목록 머리말의 실제 수치: 열린 경로형 챌린지 수, 끝난 사람 시도 수, 서로 다른 참여자 수."""
    with challenge._db(root) as conn:
        open_n = conn.execute("SELECT COUNT(*) FROM challenges WHERE status = 'open' AND mode = 'agent_first'").fetchone()[0]
        row = conn.execute("SELECT COUNT(*) AS plays, COUNT(DISTINCT a.participant) AS people FROM challenge_attempts a "
                           "JOIN challenges c ON c.id = a.challenge_id WHERE a.actor_kind = 'human' AND c.mode = 'agent_first' "
                           "AND a.status IN ('finished', 'expired')").fetchone()
    return {"open": open_n, "plays": row["plays"] or 0, "people": row["people"] or 0}


def step_compare(ch: dict, events: list) -> list:
    """결과 화면의 단계별 비교(본인 기록). 저장 화면마다: AI가 누른 곳, 내가 처음 누른 곳(관계), 그 화면에서 쓴 시간, 뒤로 간 횟수.
    목적지 화면(마지막)은 누를 곳이 없으므로 넣지 않는다. 내가 오지 못한 화면은 reached=False."""
    pages = (ch.get("snapshot") or {}).get("pages") or []
    rows = [{"no": i + 1, "ai_text": ((p.get("go") or {}).get("text") or "").strip() or "(글자 없는 요소)",
             "mine": None, "mine_text": None, "ms": None, "backs": 0, "reached": i == 0}
            for i, p in enumerate(pages[:-1])]
    page, entered = 0, 0
    for e in events:
        if page >= len(rows):
            break
        row = rows[page]
        if e["kind"] == "click":
            if row["mine"] is None:
                row["mine"] = e.get("path_relation")
                row["mine_text"] = _element_text(pages[page], e.get("element_ref"))
            if e.get("path_relation") == "on_ai_path":
                row["ms"] = (row["ms"] or 0) + max(0, e["t_ms"] - entered)
                page, entered = page + 1, e["t_ms"]
                if page < len(rows):
                    rows[page]["reached"] = True
        elif e["kind"] == "back" and page > 0:
            row["ms"] = (row["ms"] or 0) + max(0, e["t_ms"] - entered)
            row["backs"] += 1  # 이 화면에서 뒤로 갔다
            page, entered = page - 1, e["t_ms"]
        elif e["kind"] in ("give_up", "timeout"):
            row["ms"] = (row["ms"] or 0) + max(0, e["t_ms"] - entered)
            break
    return rows


def screens(ch: dict, events: list, far: int) -> list:
    """결과 화면의 화면별 겹쳐 보기(D-092). 내가 실제로 온 저장 화면(목적지 제외)마다 AI가 누른 곳(◆)과
    내가 누른 곳(●, 시도 전체 클릭 순번)을 저장 화면 대비 %로 준다. 오지 않은 화면은 넣지 않는다(정답 화면을 미리 보여 주지 않음)."""
    snap = ch.get("snapshot") or {}
    pages = snap.get("pages") or []
    vp = snap.get("viewport") or {}
    w, h = vp.get("width") or challenge.VIEW_W, vp.get("height") or challenge.VIEW_H

    def pct(v, d):
        return max(0.0, min(100.0, round(100 * v / d, 2)))

    order = {}
    n = 0
    for e in events:
        if e["kind"] == "click" and e.get("x") is not None and e.get("y") is not None:
            n += 1
            pin = {"n": str(n), "left": pct(e["x"], w), "top": pct(e["y"], h), "relation": e.get("path_relation")}
            pins = order.setdefault(str(e.get("page_ref")), [])
            near = next((q for q in pins if abs(q["left"] - pin["left"]) < 1.5 and abs(q["top"] - pin["top"]) < 2.4), None)
            if near:  # 같은 자리를 다시 누르면 숫자를 겹치지 않고 '2·3'처럼 하나로
                near["n"] += "·" + pin["n"]
            else:
                pins.append(pin)
    out = []
    for i, p in enumerate(pages[:-1]):
        if i > far:
            break
        go = p.get("go") or {}
        box = go.get("box")
        ai = None
        if box and len(box) == 4:
            x, y, bw, bh = box
            ai = {"left": pct(x + bw / 2, w), "top": pct(y + bh / 2, h), "text": (go.get("text") or "").strip() or None}
        out.append({"page": i, "no": i + 1, "ai": ai, "mine": order.get(str(p.get("step_no")), []), "ratio": round(100 * h / w, 3)})
    return out


def insights(steps: list, metrics: dict, result: str | None) -> list:
    """결과 화면 맨 위의 한두 줄 요약(D-092). 규칙만 쓴다(AI 호출 없음). 본인 기록에 실제로 있는 값만 말한다."""
    out = []
    seen = [r for r in steps if r["reached"]]
    clicked = [r for r in seen if r["mine"]]
    if steps and len(clicked) == len(steps) and all(r["mine"] == "on_ai_path" for r in steps):
        out.append("모든 화면에서 처음 누른 곳이 AI와 같았습니다.")
    else:
        d = next((r for r in seen if r["mine"] not in (None, "on_ai_path")), None)
        if d:
            mine = f"‘{d['mine_text']}’" if d.get("mine_text") else {"non_interactive": "누를 수 없는 곳", "unobserved": "저장 화면이 없는 길"}.get(d["mine"], "다른 곳")
            out.append(f"{d['no']}번째 화면에서 처음 갈렸습니다. AI는 ‘{d['ai_text']}’, 나는 {mine}부터 눌렀습니다.")
        elif seen and not clicked:
            out.append("첫 화면에서 아무 곳도 누르지 않았습니다.")
    timed = [r for r in seen if r["ms"] is not None]
    if len(timed) >= 2:
        slow = max(timed, key=lambda r: r["ms"])
        out.append(f"가장 오래 머문 화면은 {slow['no']}번째({slow['ms'] / 1000:.1f}초)입니다.")
    backs = sum(r["backs"] for r in steps)
    if backs:
        out.append(f"이전 화면으로 {backs}번 돌아갔습니다.")
    if result == "reached_overtime" and (metrics.get("overtime") or {}).get("extra_ms") is not None:
        out.append(f"제한 시간을 {metrics['overtime']['extra_ms'] / 1000:.1f}초 넘겨 연장전에서 도착했습니다.")
    return out[:3]
