"""D-111: 진단이 도는 중에 끝난 과제의 '과제 결과 보기'를 누르면 '찾을 수 없음'이 뜨던 문제(클라우드는 결과 파일을 진단이 끝난 뒤 올린다)."""
import shutil
import tempfile
from pathlib import Path
from unittest.mock import patch

from src import diagnosis, web_app
from tests.test_diagnosis_flow import write_run


def _running(root, with_files):
    store = diagnosis.DiagnosisStore(root)
    d = store.create("https://s.example/")
    if with_files:
        write_run(root, "PDONE", "SUCCESS", 1)
    store.update(d["diagnosis_id"], lambda x: x.update(status="running", tasks=[
        {"task_id": "T-001", "goal": "요금을 비교한다", "original_goal": "요금을 비교한다", "status": "done", "enabled": True,
         "path_run_id": "PDONE", "source": "discovery"},
        {"task_id": "T-002", "goal": "환불 규정을 확인한다", "original_goal": "환불 규정을 확인한다", "status": "running", "enabled": True,
         "path_run_id": "PRUN", "source": "discovery"}]))
    return d["diagnosis_id"]


def test_result_link_waits_until_files_exist_and_task_page_says_pending():
    root = Path(tempfile.mkdtemp())
    try:
        did = _running(root, with_files=False)
        with patch("src.web_app.PROJECT_ROOT", root), patch.object(diagnosis.DiagnosisStore, "recover_interrupted", lambda self: 0):
            c = web_app.app.test_client()
            page = c.get(f"/d/{did}").get_data(as_text=True)
            assert 'id="go-T-001"' not in page and 'data-testid="result-pending"' in page
            res = c.get(f"/d/{did}/t/T-001")
            assert res.status_code == 200 and 'data-testid="task-pending"' in res.get_data(as_text=True)
            assert c.get(f"/d/{did}/t/T-002").status_code == 404  # 아직 수행 중인 과제는 그대로 없음
    finally:
        shutil.rmtree(root, True)


def test_result_link_shows_when_files_are_there():
    root = Path(tempfile.mkdtemp())
    try:
        did = _running(root, with_files=True)
        with patch("src.web_app.PROJECT_ROOT", root), patch.object(diagnosis.DiagnosisStore, "recover_interrupted", lambda self: 0):
            c = web_app.app.test_client()
            assert 'id="go-T-001"' in c.get(f"/d/{did}").get_data(as_text=True)
            assert c.get(f"/d/{did}/t/T-001").status_code == 200
    finally:
        shutil.rmtree(root, True)
