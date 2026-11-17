"""run_pipeline CLI: fake provider + 로컬 fixture로 끝까지 실행(실제 Chromium, 외부 네트워크·API 없음)."""

import functools
import http.server
import json
import os
import shutil
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from src import run_pipeline

FIXTURES = Path(__file__).resolve().parent / "fixtures_e2e"


class RunPipelineTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=str(FIXTURES))
        handler.log_message = lambda *a: None
        cls.httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
        cls.url = f"http://127.0.0.1:{cls.httpd.server_address[1]}/index.html"
        threading.Thread(target=cls.httpd.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="run_pipeline_"))

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_mock_run_end_to_end_writes_report(self):
        logs = []
        with patch.dict(os.environ, {"DETOUR_LLM_PROVIDER": "fake"}):
            report = run_pipeline.run(self.url, max_tasks=2, project_root=self.tmp, log=logs.append)
        self.assertTrue(report["mock"])
        self.assertEqual(report["model"], "fake-deterministic")
        self.assertEqual([e["verdict"] for e in report["executions"]], ["SUCCESS", "FAILURE"])
        saved = json.loads((self.tmp / "data" / "reports" / f"{report['run_id']}.json").read_text(encoding="utf-8"))
        self.assertEqual(saved["executions"][1]["failure_category"], "unknown_ambiguous")  # D-064
        for e in report["executions"]:
            for rel in e["files"].values():
                self.assertTrue((self.tmp / rel).exists(), rel)
        self.assertTrue(any("독립 판정" in line for line in logs))

    def test_explicit_task_and_rejected_task(self):
        with patch.dict(os.environ, {"DETOUR_LLM_PROVIDER": "fake"}):
            report = run_pipeline.run(self.url, task_id="T-002", project_root=self.tmp, log=lambda *_: None)
            self.assertEqual([e["task_id"] for e in report["executions"]], ["T-002"])
            with self.assertRaises(run_pipeline.PipelineError):
                run_pipeline.run(self.url, task_id="T-404", project_root=self.tmp, log=lambda *_: None)

    def test_preflight_requires_key_and_model_for_openai(self):
        with patch.dict(os.environ, {"DETOUR_LLM_PROVIDER": "openai"}):
            os.environ.pop("OPENAI_API_KEY", None)
            with self.assertRaises(run_pipeline.PipelineError) as ctx:
                run_pipeline.preflight()
            self.assertIn("OPENAI_API_KEY", str(ctx.exception))
            os.environ["OPENAI_API_KEY"] = "sk-test"
            os.environ.pop("OPENAI_MODEL", None)
            with self.assertRaises(run_pipeline.PipelineError) as ctx:
                run_pipeline.preflight()
            self.assertIn("--check", str(ctx.exception))

    def test_unsafe_url_rejected_before_browser(self):
        with patch.dict(os.environ, {"DETOUR_LLM_PROVIDER": "fake"}), \
             patch("src.observer.run_observer") as run_obs:
            with self.assertRaises(run_pipeline.PipelineError):
                run_pipeline.run("http://169.254.169.254/", project_root=self.tmp, log=lambda *_: None)
            run_obs.assert_not_called()


if __name__ == "__main__":
    unittest.main()
