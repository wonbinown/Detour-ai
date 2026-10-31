"""개선 전후 비교(F3 → I2, D-031): 같은 과제 세트·같은 버전으로 돈 두 진단을 과제별로 맞대 본다.

- 같은 세트·같은 버전(= 같은 과제 문장·성공 기준·실행 조건)일 때만 '같은 조건'으로 비교한다. 아니면 거부하고 이유를 준다.
- AI 판정 변화와 사람 검수 결론을 따로 보여 준다. 사람 최종 판단이 있으면 그것도 비교에 쓴다(AI 판정은 그대로 둔다).
- 진단 하나는 에이전트 1회 실행이다. 차이를 개선 효과로 단정하지 않는다(화면 고정 문구).
"""

from __future__ import annotations

from pathlib import Path

from . import diagnosis, reviews

RANK = {"reached": 2, "no_navigation": 2, "blocked": 1, "not_reached": 0}  # 판정 불가·기록 없음은 비교하지 않는다
HUMAN_RANK = {"reached": 2, "not_reached": 0}
CHANGE_TEXT = {"better": "나아짐", "worse": "나빠짐", "same": "같음", "shorter": "같은 결과, 더 짧은 길",
               "longer": "같은 결과, 더 긴 길", "na": "비교할 수 없음"}


class CompareError(ValueError):
    pass


def _side(project_root: Path, diag: dict, item_id: str) -> dict:
    task = next((t for t in diag.get("tasks") or [] if t.get("item_id") == item_id), None)
    if not task:
        return {"present": False, "status_text": "이 진단에 없음"}
    out = {"present": True, "task": task, "task_id": task["task_id"], "status": task["status"], "kind": None,
           "status_text": diagnosis.TASK_STATUS_TEXT.get(task["status"], task["status"]), "same_criteria": task["source"] == "task_set"}
    if task["status"] == "done":
        o = diagnosis.task_outcome(project_root, task)
        b = o.get("behavior") or {}
        out.update(kind=o["kind"], kind_text=diagnosis.KIND_TEXT[o["kind"]], clicks=b.get("clicks"), steps=b.get("steps"),
                   signals=sum(b.get(k) or 0 for k in ("no_effect", "backtracking", "repeated", "blocked")))
        s = reviews.summary(project_root, task["path_run_id"])
        final = s["final"]
        out["review_text"] = reviews.summary_text(s)
        # 사람 쪽 결론(F2): 최종 판단(확정이면 AI 판정 그대로, 정정이면 정정한 값) > 검수 의견이 모두 '맞음'이면 AI 판정 그대로.
        # '틀림'만 있고 최종 판단이 없으면 사람이 본 실제 결과를 알 수 없으므로 비운다.
        if final and final["decision"] == "confirm":
            out["human_kind"] = o["kind"]
        elif final:
            out["human_kind"] = final["decision"] if final["decision"] in HUMAN_RANK else None
        else:
            out["human_kind"] = o["kind"] if s["effective_choice"] == "agree" else None
    return out


def _change(a: dict, b: dict, rank_key: str = "kind", ranks=RANK) -> str:
    ka, kb = a.get(rank_key), b.get(rank_key)
    if ka not in ranks or kb not in ranks:
        return "na"
    if ranks[kb] != ranks[ka]:
        return "better" if ranks[kb] > ranks[ka] else "worse"
    if rank_key == "kind" and ka == kb == "reached" and a.get("clicks") is not None and b.get("clicks") is not None:
        if b["clicks"] < a["clicks"]:
            return "shorter"
        if b["clicks"] > a["clicks"]:
            return "longer"
    return "same"


def check_comparable(diag_a: dict, diag_b: dict) -> None:
    ta, tb = diag_a.get("task_set") or {}, diag_b.get("task_set") or {}
    if not ta or not tb:
        raise CompareError("두 진단 모두 과제 세트로 돈 진단이어야 같은 조건으로 비교할 수 있습니다.")
    if ta["set_id"] != tb["set_id"]:
        raise CompareError("서로 다른 과제 세트의 진단입니다. 같은 과제 세트끼리만 비교합니다.")
    if ta["version"] != tb["version"]:
        raise CompareError(f"과제 세트 버전이 다릅니다(v{ta['version']}와 v{tb['version']}). 과제 문장·성공 기준·조건이 달라 "
                           "결과 차이를 사이트 변화로 볼 수 없습니다. 같은 버전으로 다시 진단해 비교하세요.")
    if diag_a["diagnosis_id"] == diag_b["diagnosis_id"]:
        raise CompareError("같은 진단끼리는 비교하지 않습니다.")


def compare(project_root: Path, ts: dict, diag_a: dict, diag_b: dict) -> dict:
    """a = 이전, b = 이후(시작 시각 기준으로 정렬해 넘긴다)."""
    check_comparable(diag_a, diag_b)
    from . import task_sets

    v = task_sets.version(ts, diag_a["task_set"]["version"])
    rows = []
    for it in v["items"]:
        a, b = _side(project_root, diag_a, it["item_id"]), _side(project_root, diag_b, it["item_id"])
        change = _change(a, b) if a.get("kind") and b.get("kind") else "na"
        rows.append({"item": it, "a": a, "b": b, "change": change, "change_text": CHANGE_TEXT[change],
                     "human_change": _change(a, b, "human_kind", HUMAN_RANK) if a.get("human_kind") and b.get("human_kind") else None,
                     "fair": a.get("same_criteria") and b.get("same_criteria")})
    counts = {k: sum(1 for r in rows if r["change"] == k) for k in CHANGE_TEXT}
    return {"version": v, "a": diag_a, "b": diag_b, "rows": rows, "counts": counts,
            "conditions_text": task_sets.conditions_text(v["conditions"])}
