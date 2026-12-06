"""D-108: 동양미래대 진단 녹화 검토 2번 그룹(화면 버그) 회귀 테스트."""
import shutil
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

import pytest

from src import diagnosis, diagnosis_view, quick_ux, ui_audit, web_app

URLS = {"screenshot": lambda pid, f: f"/s/{pid}/{f}", "observation": lambda r: f"/o/{r}", "task": lambda d, t: f"/d/{d}/t/{t}"}


def _diag(**kw):
    d = {"diagnosis_id": "D1", "url": "https://s.example/", "site": "s.example", "status": "preparing", "stage": None, "tasks": [],
         "created_at": datetime.now(timezone.utc).isoformat(), "observation_run_id": None}
    d.update(kw)
    return d


@pytest.mark.parametrize("stage", ["waiting", "setup", None])
def test_prep_stages_before_observe_are_not_done(stage, tmp_path):
    """클라우드 준비의 첫 단계(차례 대기·작업 환경 준비)에 점 3개가 '완료'로 그려지던 문제."""
    v = diagnosis_view.build(tmp_path, _diag(stage=stage), URLS)
    assert [s["state"] for s in v["stages"]] == ["todo", "todo", "todo"]
    v = diagnosis_view.build(tmp_path, _diag(stage="discover"), URLS)
    assert [s["state"] for s in v["stages"]] == ["done", "now", "todo"]


def test_queue_text_and_ticking_values(tmp_path):
    now = datetime.now(timezone.utc)
    v = diagnosis_view.build(tmp_path, _diag(status="queued", job={"state": "assigned"}, updated_at=now.isoformat()), URLS)
    assert "작업 환경을 준비하는 중" in v["queue_text"] and v["last_update_iso"]
    v = diagnosis_view.build(tmp_path, _diag(status="queued", job={"state": "waiting"}), URLS)
    assert "실행 차례를 기다리는 중" in v["queue_text"]
    v = diagnosis_view.build(tmp_path, _diag(status="running", run_started_at=(now - timedelta(seconds=75)).isoformat()), URLS)
    assert 74 <= v["duration_seconds"] <= 80


def test_quick_check_marks_are_clipped_to_the_shot():
    f = {"key": "k", "title": "t", "evidence": [{"text": "아래", "box": [10, 780, 100, 60]}, {"text": "밖", "box": [10, 900, 50, 20]},
                                               {"text": "   ", "box": [0, 0, 20, 20]}]}
    item = quick_ux._view_item(f, 1280, 800)
    m = item["evidence"][0]["mark"]
    assert round(m["top"] + m["height"], 2) <= 100.0, "사진 아래 설명 글을 덮지 않는다"
    assert item["evidence"][1]["mark"] is None and item["marked"] == 2
    assert item["evidence"][2]["text"] == "(이름 없음)"


def test_audit_marks_use_shot_size_and_skip_hidden():
    assert ui_audit._mark([0, 0, 1, 1], {"width": 1280, "height": 800}) is None, "1px로 숨긴 요소는 칸을 그리지 않는다"
    assert ui_audit._ev({"text": " ", "tag": "table"})["text"] == "(글자 없는 표 요소)"
    raw = {"viewports": {"desktop": {"width": 1280, "height": 900}}}
    with patch.object(ui_audit, "analyze", return_value={"items": [{"guides": [], "evidence": [{"box": [0, 700, 100, 100]}],
                                                                    "status": "candidate", "area": "a11y", "title": "x"}]}), \
            patch.object(ui_audit, "priority", return_value=[]):
        v = ui_audit.report_view(raw, shot_size=(1280, 800))
    m = v["items"][0]["evidence"][0]["mark"]
    assert m["top"] == 87.5 and m["top"] + m["height"] == 100.0, "실제 사진 크기(800)로 계산하고 사진 안으로 자른다"


def test_review_page_long_goal_autogrow_and_no_autocomplete():
    root = Path(tempfile.mkdtemp())
    try:
        store = diagnosis.DiagnosisStore(root)
        d = store.create("https://s.example/")
        goal = "2027학년도 신입학 수시모집 요강에서 학과별 모집 인원과 원서 접수 기간, 전형 일정을 확인한다"
        store.update(d["diagnosis_id"], lambda x: x.update(status="ready", stage=None, tasks=[
            {"task_id": "T-001", "goal": goal, "original_goal": goal, "status": "pending", "enabled": True, "source": "discovery",
             "validation": {"issues": [], "warnings": []}}]))
        with patch("src.web_app.PROJECT_ROOT", root):
            html = web_app.app.test_client().get(f"/d/{d['diagnosis_id']}").get_data(as_text=True)
        assert f'name="goal_T-001" maxlength="120" autocomplete="off" data-autogrow' in html and f">{goal}</textarea>" in html
        assert html.count('name="new_goal" maxlength="120" autocomplete="off"') == 2
    finally:
        shutil.rmtree(root, True)
