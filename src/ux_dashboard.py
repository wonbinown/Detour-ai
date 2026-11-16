"""공유형 UX 대시보드(DASH-01, D-059): 공개한 진단 하나의 AI 분석 결과와 사람 참여(60초 챌린지·첫 클릭 테스트) 집계를 한 화면에.

- 실제 저장된 기록만 쓴다. AI 값은 '1회 실행'으로 표시하고 여러 번 잰 것처럼 만들지 않는다. 점수·순위는 만들지 않는다.
- 참여자 집계: '익명 통계에 포함'에 동의한(client.share_stats) 서로 다른 참여자의 첫 끝난 시도만, MIN_PEOPLE명 이상일 때만 공개.
  개인 결과·클릭 기록은 여기서 내보내지 않는다(본인만 보는 결과 화면 그대로).
- 사람과 AI는 측정 방식이 다르다(사람: 화면을 본 뒤 누르기까지, 화면 불러오는 시간 제외 / AI: 페이지 로딩·AI 판단 포함). 화면에 함께 적는다.
"""
from __future__ import annotations

import json
from pathlib import Path

from . import challenge, first_click

MIN_PEOPLE = first_click.MIN_PEOPLE


def _median(xs: list):
    xs = sorted(x for x in xs if x is not None)
    if not xs:
        return None
    n = len(xs)
    return xs[n // 2] if n % 2 else round((xs[n // 2 - 1] + xs[n // 2]) / 2)


def path_stats(root: Path, ch: dict) -> dict:
    """60초 챌린지: 동의한 참여자의 첫 끝난 시도 집계 + AI 1회 실행 지표."""
    with challenge._db(root) as conn:
        rows = conn.execute("SELECT a.participant, a.client, a.result, a.started_at, m.data FROM challenge_attempts a "
                            "LEFT JOIN challenge_metrics m ON m.attempt_id = a.id WHERE a.challenge_id = ? AND a.actor_kind = 'human' "
                            "AND a.status = 'finished' ORDER BY a.started_at", (ch["id"],)).fetchall()
        agent = conn.execute("SELECT m.data FROM challenge_attempts a JOIN challenge_metrics m ON m.attempt_id = a.id "
                             "WHERE a.challenge_id = ? AND a.actor_kind = 'agent'", (ch["id"],)).fetchone()
    firsts = {}
    for r in rows:
        try:
            ok = json.loads(r["client"] or "{}").get("share_stats") is True
        except ValueError:
            ok = False
        if ok and r["participant"] not in firsts:
            firsts[r["participant"]] = r
    ai = json.loads(agent["data"]) if agent else None
    out = {"people": len(firsts), "min": MIN_PEOPLE, "enough": len(firsts) >= MIN_PEOPLE, "ai": ai}
    if not out["enough"]:
        return out
    ms = [json.loads(r["data"] or "{}") for r in firsts.values()]
    clicks = sum(m.get("human_click_count") or 0 for m in ms)
    out.update({"reach_rate": round(sum(1 for r in firsts.values() if r["result"] == "reached") / len(firsts) * 100),
                "median_first_click_ms": _median([m.get("human_first_click_time") for m in ms]),
                "median_time_ms": _median([m.get("human_interaction_time") for m in ms]),
                "median_clicks": _median([m.get("human_click_count") for m in ms]),
                "unobserved_rate": round(sum(m.get("unobserved_clicks") or 0 for m in ms) / clicks * 100) if clicks else None})
    return out


def build(root: Path, diag: dict) -> dict:
    """대시보드에 필요한 참여형 테스트 목록과 집계(이 진단의 열린 챌린지만)."""
    tests = []
    for mode, ids in (("agent_first", challenge.for_diagnosis(root, diag["diagnosis_id"])),
                      (first_click.MODE, challenge.for_diagnosis(root, diag["diagnosis_id"], first_click.MODE))):
        for task_id, cid in ids.items():
            ch = challenge.get(root, cid)
            if not ch or ch["status"] != "open":
                continue
            st = path_stats(root, ch) if mode == "agent_first" else first_click.stats(root, ch)
            if mode == first_click.MODE:
                st["ai"] = ch["snapshot"].get("ai_first")
            tests.append({"ch": ch, "mode": mode, "task_id": task_id, "stats": st})
    tests.sort(key=lambda t: (t["mode"] != "agent_first", t["task_id"]))
    return {"tests": tests, "min_people": MIN_PEOPLE}


def compare_rows(t: dict) -> list:
    """사람 vs AI 막대 비교(같은 단위끼리만, 한 지표에 한 축). 사람 값이 공개 기준 미만이면 비운다."""
    st, ai = t["stats"], t["stats"].get("ai") or {}
    rows = []
    if t["mode"] == "agent_first" and st.get("enough"):
        for label, h, a, unit in (("첫 반응까지", st.get("median_first_click_ms"), ai.get("agent_first_decision_time"), "초"),
                                  ("목적지까지(또는 끝날 때까지)", st.get("median_time_ms"), ai.get("agent_execution_time"), "초")):
            if h is not None and a is not None:
                rows.append({"label": label, "human": round(h / 1000, 1), "ai": round(a / 1000, 1), "unit": unit})
    if t["mode"] == first_click.MODE and st.get("enough") and st.get("median_first_click_ms") is not None and ai.get("first_decision_ms"):
        rows.append({"label": "첫 클릭까지", "human": round(st["median_first_click_ms"] / 1000, 1),
                     "ai": round(ai["first_decision_ms"] / 1000, 1), "unit": "초"})
    for r in rows:
        top = max(r["human"], r["ai"]) or 1
        r["human_pct"], r["ai_pct"] = round(r["human"] / top * 100, 1), round(r["ai"] / top * 100, 1)
    return rows
