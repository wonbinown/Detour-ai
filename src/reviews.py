"""사람 검수와 최종 판단(F2, docs/platform/DATA_MODEL.md).

저장: data/reviews/<path_run_id>.jsonl — 한 줄이 한 사건(검수 1건 또는 최종 판단 1건). 덧붙이기만 하고 고치거나 지우지 않는다.
- AI 판정(data/judgements)은 읽기만 한다. 사람 기록이 판정을 덮지 않는다.
- 예전 검수 파일(data/human_reviews/<id>.json, 실행당 1건)은 그대로 두고 첫 검수 기록으로 읽는다.
- 로그인이 없으므로 검수자는 '입력한 이름'이다. 인증된 사용자처럼 다루지 않는다(화면에도 그렇게 쓴다).

집계 규칙
- 검수자별로 가장 최근 검수만 의견으로 센다(이전 검수는 이력으로 남는다). 이름이 없으면 각각 다른 사람으로 본다.
- 최종 판단이 있으면 그것이 사람 쪽 결론이다. 없으면 검수 의견이 모두 같을 때만 그 의견, 다르면 '이견'.
"""

from __future__ import annotations

import json
import re
import secrets
import threading
from datetime import datetime, timezone
from pathlib import Path

REVIEW_CHOICES = {"agree": "판정이 맞음", "disagree": "판정이 틀림", "unsure": "판단 보류"}
FINAL_DECISIONS = {
    "confirm": "AI 판정 확정",
    "reached": "목표 도달로 정정",
    "not_reached": "도달하지 못함으로 정정",
    "undetermined": "판정 불가로 둠",
}
# 최종 판단 → 판정 정확도 집계용 의견(확정 = 맞음, 정정 = 틀림, 판정 불가 = 보류)
FINAL_AS_CHOICE = {"confirm": "agree", "reached": "disagree", "not_reached": "disagree", "undetermined": "unsure"}
EVIDENCE_RE = re.compile(r"^(step-\d{1,3}|step-arrival|criterion-\d{1,2}|verdict)$")
ID_RE = re.compile(r"^[A-Za-z0-9_\-]{1,80}$")
MAX_TEXT = 300
_lock = threading.Lock()


class ReviewError(ValueError):
    pass


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _clean(text: str | None, limit: int = MAX_TEXT) -> str:
    return " ".join((text or "").split())[:limit]


def log_path(project_root: Path, path_run_id: str) -> Path:
    if not ID_RE.match(path_run_id or ""):
        raise ReviewError("실행 ID가 올바르지 않습니다.")
    return Path(project_root) / "data" / "reviews" / f"{path_run_id}.jsonl"


def _append(project_root: Path, path_run_id: str, event: dict) -> dict:
    path = log_path(project_root, path_run_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    line = json.dumps(event, ensure_ascii=False)
    with _lock, open(path, "a", encoding="utf-8") as f:
        f.write(line + "\n")
        f.flush()
    return event


def _evidence(refs) -> list:
    out = []
    for r in refs or []:
        r = (r or "").strip()
        if EVIDENCE_RE.match(r) and r not in out:
            out.append(r)
    return out[:20]


def add_review(project_root: Path, path_run_id: str, choice: str, reason: str = "", reviewer: str = "",
               evidence: list | None = None, judge_verdict: str | None = None, judge_version: str | None = None) -> dict:
    """검수 1건을 덧붙인다. 같은 사람이 다시 남기면 새 기록이 생기고, 집계에는 그 사람의 가장 최근 것만 쓴다."""
    if choice not in REVIEW_CHOICES:
        raise ReviewError("검수 선택지가 올바르지 않습니다.")
    return _append(project_root, path_run_id, {
        "id": "rv_" + secrets.token_hex(6), "type": "review", "path_run_id": path_run_id,
        "reviewer": _clean(reviewer, 40), "identity": "self_reported",  # 로그인 없음: 입력한 이름일 뿐
        "choice": choice, "reason": _clean(reason), "evidence": _evidence(evidence),
        "judge_verdict_at_review": judge_verdict, "judge_version": judge_version, "created_at": _now(), "source": "web_form",
    })


def add_final(project_root: Path, path_run_id: str, decision: str, reason: str, decider: str = "",
              review_ids: list | None = None, judge_verdict: str | None = None) -> dict:
    """사람 쪽 최종 판단. AI 판정을 바꾸지 않고 별도 기록으로 남긴다. 이유는 반드시 적는다."""
    if decision not in FINAL_DECISIONS:
        raise ReviewError("최종 판단 선택지가 올바르지 않습니다.")
    reason = _clean(reason)
    if not reason:
        raise ReviewError("최종 판단에는 이유를 적어 주세요.")
    return _append(project_root, path_run_id, {
        "id": "fd_" + secrets.token_hex(6), "type": "final", "path_run_id": path_run_id,
        "decider": _clean(decider, 40), "identity": "self_reported", "decision": decision, "reason": reason,
        "based_on": [i for i in (review_ids or []) if ID_RE.match(i or "")][:50],
        "judge_verdict_at_decision": judge_verdict, "created_at": _now(), "source": "web_form",
    })


def _legacy(project_root: Path, path_run_id: str) -> dict | None:
    """예전 검수 파일(실행당 1건). 고치지 않고 첫 기록으로만 읽는다."""
    p = Path(project_root) / "data" / "human_reviews" / f"{path_run_id}.json"
    try:
        old = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(old, dict) or old.get("choice") not in REVIEW_CHOICES:
        return None
    return {"id": "legacy", "type": "review", "path_run_id": path_run_id, "reviewer": "", "identity": "unknown",
            "choice": old["choice"], "reason": _clean(old.get("reason")), "evidence": [],
            "judge_verdict_at_review": old.get("judge_verdict_at_review"), "judge_version": None,
            "created_at": old.get("reviewed_at") or "", "source": "legacy_file"}


def events(project_root: Path, path_run_id: str) -> list:
    """시간 순 사건 목록(예전 파일 → 새 기록). 깨진 줄은 건너뛴다(덧붙이던 중 멈춘 마지막 줄 등)."""
    out = []
    legacy = _legacy(project_root, path_run_id)
    if legacy:
        out.append(legacy)
    try:
        lines = log_path(project_root, path_run_id).read_text(encoding="utf-8").splitlines()
    except (OSError, ReviewError):
        lines = []
    for line in lines:
        try:
            e = json.loads(line)
        except ValueError:
            continue
        if isinstance(e, dict) and e.get("type") in ("review", "final"):
            out.append(e)
    return out


def summary(project_root: Path, path_run_id: str) -> dict:
    """화면·리포트·집계가 함께 쓰는 요약."""
    evs = events(project_root, path_run_id)
    reviews = [e for e in evs if e["type"] == "review"]
    finals = [e for e in evs if e["type"] == "final"]
    latest, anon = {}, 0
    for r in reviews:
        key = r["reviewer"] or f"__anon{anon}"
        if not r["reviewer"]:
            anon += 1
        latest[key] = r  # 같은 이름이면 뒤의 것이 이긴다
    opinions = list(latest.values())
    choices = {r["choice"] for r in opinions}
    final = finals[-1] if finals else None
    if final:
        status, effective = "final", FINAL_AS_CHOICE[final["decision"]]
    elif not opinions:
        status, effective = "none", None
    elif len(choices) == 1:
        status, effective = ("single" if len(opinions) == 1 else "agreed"), next(iter(choices))
    else:
        status, effective = "split", None
    return {"reviews": reviews, "finals": finals, "opinions": opinions, "final": final, "status": status,
            "effective_choice": effective, "disagreement": len(choices) > 1,
            "counts": {c: sum(1 for r in opinions if r["choice"] == c) for c in REVIEW_CHOICES}}


STATUS_TEXT = {"none": "아직 안 함", "single": "검수 1건", "agreed": "검수자 의견 일치", "split": "검수자 의견이 갈림",
               "final": "최종 판단 있음"}


def summary_text(s: dict) -> str:
    """한 줄 표시: '판정이 맞음: 이유' / '검수자 의견이 갈림(맞음 1, 틀림 1)' / '최종 판단: AI 판정 확정'."""
    if s["status"] == "final":
        return f"최종 판단: {FINAL_DECISIONS[s['final']['decision']]}"
    if s["status"] == "none":
        return STATUS_TEXT["none"]
    if s["status"] == "split":
        parts = [f"{REVIEW_CHOICES[c].replace('판정이 ', '')} {n}" for c, n in s["counts"].items() if n]
        return f"검수자 의견이 갈림({', '.join(parts)})"
    last = s["opinions"][-1]
    text = REVIEW_CHOICES[s["effective_choice"]] + (f": {last['reason']}" if last["reason"] else "")
    return text if s["status"] == "single" else f"{text} (검수 {len(s['opinions'])}명 일치)"


def all_run_ids(project_root: Path) -> set:
    root = Path(project_root) / "data"
    ids = {p.stem for p in (root / "reviews").glob("*.jsonl")} | {p.stem for p in (root / "human_reviews").glob("*.json")}
    return {i for i in ids if ID_RE.match(i)}
