"""C1 단계 직전·직후 화면 — 화면 값과 서빙. 저장된 기록 형식의 fixture만 쓴다(LLM·브라우저 실행 없음)."""

import json
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from src import result_view, web_app
from tests.test_diagnosis_flow import write_run


def add_after(root: Path, pid: str, step_no: int = 1):
    """새 형식(evidence_version 2) 기록으로 바꾼다: 첫 클릭 단계에 직후 화면 파일과 경로를 붙인다."""
    p = root / "data" / "path_runs" / pid / "path_result.json"
    pr = json.loads(p.read_text(encoding="utf-8"))
    pr["evidence_version"] = 2
    for s in pr["steps"]:
        if s["step_no"] == step_no:
            s["after_screenshot_path"] = f"data/path_runs/{pid}/step_{step_no:03d}_after.png"
            s["after_missing_reason"] = None
        else:
            s["after_screenshot_path"] = None
            s["after_missing_reason"] = "이 단계에서는 화면을 바꾸는 행동을 하지 않았습니다"
    p.write_text(json.dumps(pr), encoding="utf-8")
    (root / "data" / "path_runs" / pid / f"step_{step_no:03d}_after.png").write_bytes(b"\x89PNG\r\n\x1a\nfake")


class StepEvidenceViewTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="c1_"))
        self.addCleanup(shutil.rmtree, self.root, True)
        p = patch("src.web_app.PROJECT_ROOT", self.root)
        p.start()
        self.addCleanup(p.stop)
        self.client = web_app.app.test_client()

    def journey(self, pid):
        run = result_view.load_run(self.root, pid)
        return result_view.build_journey(run["path_result"], lambda f: f"/screenshots/{pid}/{f}")[0]

    def test_old_records_say_they_predate_after_screenshots(self):
        write_run(self.root, "OLD1", clicks=1)
        steps = self.journey("OLD1")
        self.assertTrue(all(s["after_screenshot"] is None for s in steps))
        self.assertIn("저장하기 전 버전", steps[0]["after_missing"])
        body = self.client.get("/runs/OLD1").data.decode("utf-8")
        self.assertIn('data-testid="after-missing"', body)
        self.assertNotIn("_after.png", body)  # 없는 화면을 다른 이미지로 대신하지 않는다

    def test_new_records_show_the_saved_after_screenshot(self):
        write_run(self.root, "NEW1", clicks=1)
        add_after(self.root, "NEW1")
        steps = self.journey("NEW1")
        self.assertEqual(steps[0]["after_screenshot"], "/screenshots/NEW1/step_001_after.png")
        self.assertIsNone(steps[0]["after_missing"])
        self.assertIn("화면을 바꾸는 행동을 하지 않았습니다", steps[1]["after_missing"])
        body = self.client.get("/runs/NEW1").data.decode("utf-8")
        self.assertIn('src="/screenshots/NEW1/step_001_after.png"', body)
        self.assertEqual(self.client.get("/screenshots/NEW1/step_001_after.png").status_code, 200)
        self.assertEqual(self.client.get("/screenshots/NEW1/step_001_before.png").status_code, 404)
        self.assertEqual(self.client.get("/screenshots/NEW1/..%2Fpath_result.json").status_code, 404)

    def test_start_discloses_masking(self):  # D-042: '방법과 한계' 대신 시작하는 자리에
        body = self.client.get("/").data.decode("utf-8")
        self.assertIn("입력칸", body)
        self.assertIn("회색으로 가립니다", body)


if __name__ == "__main__":
    unittest.main()
