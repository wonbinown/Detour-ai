"""Mock E2E: 웹 API 전체 흐름을 실제 Chromium + 로컬 fixture 사이트 + 결정적 가짜 LLM으로 실행한다.

/api/analyze  -> Observer(실제 브라우저) -> Task Discovery(fake) -> Task Validator(fake 기준)
/api/run-task -> Path Executor(실제 브라우저, fake 결정) -> Outcome Judge(fake + 코드 인용 검증)
              -> Failure Classification -> Step Friction Analyzer(fake 점수) -> JSON

검증하는 것은 '배선과 정보 분리와 정합성'이다. fake 결과의 품질은 의미가 없다(model=fake-deterministic).
- 성공 경로(Docs): 독립 판정 SUCCESS, 종합 점수는 '검증되지 않은 휴리스틱'으로만 산출
- 실패 경로(Pricing -> 'Plans' 페이지): 판정 FAILURE, 종합 점수 미산출, 요약에 '도달' 없음,
  실패 분류는 낮은 확신의 UX 후보 + 대안 설명
- 정보 분리: Executor 프롬프트에 성공 기준이 없고, Judge 프롬프트에 Executor 추론이 없다
- 산출물: final.png, task_specs.json(성공 기준), judgement.json. task_candidates.json에는 성공 기준 없음
"""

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

from src import llm_fake, web_app

FIXTURES = Path(__file__).resolve().parent / "fixtures_e2e"


class E2EMockPipelineTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=str(FIXTURES))
        handler.log_message = lambda *a: None
        cls.httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
        cls.base = f"http://127.0.0.1:{cls.httpd.server_address[1]}"
        threading.Thread(target=cls.httpd.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="e2e_mock_"))
        self.calls = []
        original = llm_fake.respond

        def recording(system_prompt, user_prompt, schema):
            out = original(system_prompt, user_prompt, schema)
            self.calls.append({"keys": sorted((schema or {}).get("properties", {})), "user": user_prompt, "out": out})
            return out

        for p in (
            patch.dict(os.environ, {"DETOUR_LLM_PROVIDER": "fake"}),
            patch("src.web_app.PROJECT_ROOT", self.tmp),
            patch("src.llm_fake.respond", side_effect=recording),
        ):
            p.start()
            self.addCleanup(p.stop)
        self.client = web_app.app.test_client()

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def analyze(self):
        resp = self.client.post("/api/analyze", json={"url": f"{self.base}/index.html"})
        self.assertEqual(resp.status_code, 200, resp.get_data(as_text=True))
        return resp.get_json()

    def run_task(self, run_id, task_id):
        resp = self.client.post("/api/run-task", json={"run_id": run_id, "task_id": task_id})
        self.assertEqual(resp.status_code, 200, resp.get_data(as_text=True))
        return resp.get_json()

    def test_full_pipeline_success_and_failure_paths(self):
        body = self.analyze()
        tasks = {t["task_id"]: t for t in body["task_candidates"]}
        self.assertEqual([t["task"] for t in tasks.values()],
                         ["'Docs' 관련 정보를 찾아 확인한다", "'Pricing' 관련 정보를 찾아 확인한다"])
        # 목표 문장에 화면 라벨이 그대로 있으므로 유출 위험 경고 -> needs_review(선택은 가능)
        self.assertTrue(all(t["validation"]["status"] == "needs_review" for t in tasks.values()))
        self.assertTrue(all(t["selectable"] for t in tasks.values()))
        self.assertNotIn("로그인", json.dumps(body, ensure_ascii=False), "위험 라벨은 Task로 만들지 않는다")
        run_id = body["run_id"]

        # --- 성공 경로 ---
        ok = self.run_task(run_id, "T-001")
        self.assertEqual(ok["executor"]["status"], "success")
        self.assertEqual(ok["judgement"]["judgement"]["verdict"], "SUCCESS")
        self.assertTrue(all(c["quote_verified"] for c in ok["judgement"]["judgement"]["criteria_results"]))
        self.assertEqual(ok["friction"]["task_outcome"]["completion_basis"], "independent_judge")
        self.assertEqual(ok["friction"]["overall"]["composite_status"], "computed_heuristic_unvalidated")
        self.assertTrue((self.tmp / "data" / "path_runs" / ok["path_run_id"] / "final.png").exists())

        # --- 실패 경로: Pricing 링크는 'Plans' 페이지로 가고 그 페이지에는 'Pricing'이 없다 ---
        bad = self.run_task(run_id, "T-002")
        self.assertEqual(bad["executor"]["status"], "finished_failure")
        self.assertEqual(bad["judgement"]["judgement"]["verdict"], "FAILURE")
        fc = bad["judgement"]["failure_classification"]
        self.assertEqual(fc["category"], "unknown_ambiguous")  # D-064: 사이트 쪽 근거 없는 실패를 UX 후보로 올리지 않는다
        self.assertEqual(fc["confidence"], "low")
        self.assertGreaterEqual(len(fc["alternative_explanations"]), 2)
        self.assertTrue(any("potential_ux_friction" in a for a in fc["alternative_explanations"]))
        self.assertIsNone(bad["friction"]["overall"]["estimated_ux_friction"])
        self.assertNotIn("도달했다", bad["friction"]["summary"])

        # --- 정보 분리 ---
        executor_prompts = [c["user"] for c in self.calls if "action" in c["keys"]]
        judge_prompts = [c["user"] for c in self.calls if "criteria" in c["keys"]]
        self.assertTrue(executor_prompts and judge_prompts)
        for prompt in executor_prompts:
            self.assertNotIn("관련 페이지가 열려 있다", prompt, "Executor가 성공 기준을 보면 안 된다")
            self.assertNotIn("단서:", prompt)
        for prompt in judge_prompts:
            self.assertNotIn("[FAKE] 목표 라벨과 같은 요소", prompt, "Judge가 Executor 추론을 보면 안 된다")

        # --- 산출물 ---
        specs = json.loads((self.tmp / "data" / "task_specs" / run_id / "task_specs.json").read_text(encoding="utf-8"))
        self.assertTrue(specs["task_specs"][0]["success_criteria"])
        candidates = (self.tmp / "data" / "task_candidates" / run_id / "task_candidates.json").read_text(encoding="utf-8")
        self.assertNotIn("success_criteria", candidates)
        self.assertEqual(json.loads(candidates)["model"], "fake-deterministic")
        for pr in (ok, bad):
            self.assertTrue((self.tmp / "data" / "judgements" / pr["path_run_id"] / "judgement.json").exists())

    def test_rejected_task_cannot_be_run(self):
        body = self.analyze()
        run_id = body["run_id"]
        spec_path = self.tmp / "data" / "task_specs" / run_id / "task_specs.json"
        specs = json.loads(spec_path.read_text(encoding="utf-8"))
        specs["task_specs"][0]["status"] = "rejected"
        spec_path.write_text(json.dumps(specs, ensure_ascii=False), encoding="utf-8")
        resp = self.client.post("/api/run-task", json={"run_id": run_id, "task_id": "T-001"})
        self.assertEqual(resp.status_code, 400)
        self.assertEqual(resp.get_json()["error_type"], "task_rejected")


if __name__ == "__main__":
    unittest.main()
