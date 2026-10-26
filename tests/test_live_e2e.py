"""Live E2E: 실제 OpenAI + 실제 공개 사이트(읽기 전용). 비용이 발생한다.

실행 조건: DETOUR_LIVE=1, OPENAI_API_KEY, OPENAI_MODEL이 모두 있을 때만(아니면 skip).
  set DETOUR_LIVE=1 && .venv\\Scripts\\python -m pytest -m live -s
대상: https://www.python.org/ (공개, 로그인 없음). Task 1개, 최대 8 Step. 예상 호출 약 15~35회.
검증: '결과가 좋은가'가 아니라 실제 API로 파이프라인이 끝까지 돌고, 산출물·정합성 규칙이 지켜지는가.
결과 파일은 임시 폴더가 아니라 프로젝트 data/에 남긴다(실제 실행 기록으로 보존).
"""

import json
import os
import unittest
from pathlib import Path

import pytest

from src import outcome_judge, run_pipeline

LIVE_URL = os.environ.get("DETOUR_LIVE_URL", "https://www.python.org/")
PROJECT_ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.live
class LiveE2ETest(unittest.TestCase):
    def setUp(self):
        missing = [k for k in ("OPENAI_API_KEY", "OPENAI_MODEL") if not os.environ.get(k)]
        if missing or (os.environ.get("DETOUR_LLM_PROVIDER") or "openai") != "openai":
            self.skipTest(f"live 조건 불충족: {missing or 'provider가 openai가 아님'}")

    def test_live_pipeline_on_public_site(self):
        report = run_pipeline.run(LIVE_URL, max_tasks=1, project_root=PROJECT_ROOT)
        self.assertFalse(report["mock"])
        self.assertEqual(report["model"], os.environ["OPENAI_MODEL"])
        self.assertGreater(report["llm_usage"]["calls"], 0)
        self.assertEqual(len(report["executions"]), 1)
        e = report["executions"][0]
        self.assertIn(e["verdict"], outcome_judge.VERDICTS)
        for rel in e["files"].values():
            self.assertTrue((PROJECT_ROOT / rel).exists(), rel)
        judgement = json.loads((PROJECT_ROOT / e["files"]["judgement"]).read_text(encoding="utf-8"))
        # 정합성: 판정에 쓴 인용문은 화면 검증을 거쳤거나 unclear로 강등됐다
        for c in judgement["judgement"]["criteria_results"]:
            self.assertTrue(c["met"] == "unclear" or c["quote_verified"], c)
        friction = json.loads((PROJECT_ROOT / e["files"]["friction"]).read_text(encoding="utf-8"))
        if e["verdict"] != "SUCCESS":
            self.assertIsNone(friction["overall"]["estimated_ux_friction"])
            self.assertNotIn("도달했다", friction["summary"])
        print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    unittest.main()
