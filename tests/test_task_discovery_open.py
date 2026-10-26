"""task_discovery_open.py(Open baseline)에 대한 unittest 테스트.

실제 LLM API를 호출하지 않는다 — 전부 fake_llm 함수를 주입한다. observer.py,
기존 Observer 테스트, task_discovery.py(constrained baseline)는 여기서 건드리지
않는다(constrained 쪽의 evidence 유틸만 import해서 재사용).

constrained baseline 테스트(test_task_discovery.py)와 가장 다른 지점: Open
baseline은 5개를 넘는 후보도 그대로 통과해야 한다 — 이게 두 baseline의 핵심
차이이므로 반드시 직접 검증한다.
"""

from __future__ import annotations

import builtins
import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

PROJECT_ROOT = Path(__file__).resolve().parents[1]
FIXTURE_EVIDENCE_PATH = Path(__file__).resolve().parent / "fixtures_task_discovery" / "sample_evidence.json"

sys.path.insert(0, str(PROJECT_ROOT))

from src import task_discovery_open  # noqa: E402


def load_fixture_evidence() -> dict:
    with open(FIXTURE_EVIDENCE_PATH, "r", encoding="utf-8") as f:
        return json.load(f)


def _candidate(task_id: str, evidence_ids: list) -> dict:
    return {
        "task_id": task_id,
        "task": f"임의의 목적 문장 ({task_id})",
        "confidence": "medium",
        "evidence_ids": evidence_ids,
        "rationale": "fake rationale",
    }


def fake_llm_good(system_prompt: str, user_prompt: str) -> dict:
    return {
        "task_candidates": [
            _candidate("T-001", ["E-0001"]),
            _candidate("T-002", ["E-0002"]),
        ]
    }


def fake_llm_zero(system_prompt: str, user_prompt: str) -> dict:
    return {"task_candidates": []}


def fake_llm_many(system_prompt: str, user_prompt: str) -> dict:
    # constrained baseline이라면 거부될 8개 — Open baseline은 개수 상한이 없으므로
    # 그대로 통과해야 한다.
    return {"task_candidates": [_candidate(f"T-{i:03d}", ["E-0001"]) for i in range(8)]}


def fake_llm_unknown_evidence_id(system_prompt: str, user_prompt: str) -> dict:
    return {"task_candidates": [_candidate("T-001", ["E-9999"])]}


def fake_llm_missing_field(system_prompt: str, user_prompt: str) -> dict:
    c = _candidate("T-001", ["E-0001"])
    del c["rationale"]
    return {"task_candidates": [c]}


def fake_llm_bad_confidence(system_prompt: str, user_prompt: str) -> dict:
    c = _candidate("T-001", ["E-0001"])
    c["confidence"] = "very_high"
    return {"task_candidates": [c]}


class TaskDiscoveryOpenTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp_dir = Path(tempfile.mkdtemp(prefix="task_discovery_open_test_"))
        self.run_id = "TESTRUN-0001"
        run_dir = self.tmp_dir / "data" / "runs" / self.run_id
        run_dir.mkdir(parents=True, exist_ok=True)
        shutil.copy(FIXTURE_EVIDENCE_PATH, run_dir / "evidence.json")

        hr_dir = self.tmp_dir / "data" / "human_reference"
        hr_dir.mkdir(parents=True, exist_ok=True)
        with open(hr_dir / "python_org_v0.1.json", "w", encoding="utf-8") as f:
            json.dump({"pages": []}, f, ensure_ascii=False)

    def tearDown(self):
        shutil.rmtree(self.tmp_dir, ignore_errors=True)

    # ---- 기본 schema 통과 ----

    def test_generate_with_valid_fake_llm_passes_schema(self):
        evidence = load_fixture_evidence()
        result = task_discovery_open.generate_open_task_candidates(
            evidence, run_id=self.run_id, llm_call=fake_llm_good
        )
        self.assertEqual(result["run_id"], self.run_id)
        self.assertEqual(result["method"], "open_v0.1")
        self.assertEqual(len(result["task_candidates"]), 2)

    def test_zero_candidates_is_valid(self):
        evidence = load_fixture_evidence()
        result = task_discovery_open.generate_open_task_candidates(
            evidence, run_id=self.run_id, llm_call=fake_llm_zero
        )
        self.assertEqual(result["task_candidates"], [])

    # ---- 핵심 차이: 개수 상한이 없다 ----

    def test_more_than_five_candidates_is_accepted(self):
        evidence = load_fixture_evidence()
        result = task_discovery_open.generate_open_task_candidates(
            evidence, run_id=self.run_id, llm_call=fake_llm_many
        )
        self.assertEqual(len(result["task_candidates"]), 8)

    def test_no_max_tasks_constant_defined(self):
        # constrained baseline(MAX_TASKS=5)과 달리, 이 모듈에는 개수 상한 상수가
        # 아예 없어야 한다 — 실수로 상한을 넣지 않았는지 모듈 수준에서 확인.
        self.assertFalse(hasattr(task_discovery_open, "MAX_TASKS"))

    # ---- 스키마/근거 검증은 constrained와 동일하게 적용 ----

    def test_missing_required_field_is_rejected(self):
        evidence = load_fixture_evidence()
        with self.assertRaises(task_discovery_open.OpenTaskDiscoveryError):
            task_discovery_open.generate_open_task_candidates(
                evidence, run_id=self.run_id, llm_call=fake_llm_missing_field
            )

    def test_invalid_confidence_is_rejected(self):
        evidence = load_fixture_evidence()
        with self.assertRaises(task_discovery_open.OpenTaskDiscoveryError):
            task_discovery_open.generate_open_task_candidates(
                evidence, run_id=self.run_id, llm_call=fake_llm_bad_confidence
            )

    def test_unknown_evidence_id_is_rejected(self):
        evidence = load_fixture_evidence()
        with self.assertRaises(task_discovery_open.OpenTaskDiscoveryError):
            task_discovery_open.generate_open_task_candidates(
                evidence, run_id=self.run_id, llm_call=fake_llm_unknown_evidence_id
            )

    # ---- human_reference 비접근 ----

    def test_pipeline_never_opens_human_reference_files(self):
        opened_paths: list[str] = []
        original_open = builtins.open

        def tracking_open(file, *args, **kwargs):
            opened_paths.append(str(file))
            return original_open(file, *args, **kwargs)

        with patch("builtins.open", side_effect=tracking_open):
            outcome = task_discovery_open.run_for_run_id(
                self.tmp_dir, self.run_id, llm_call=fake_llm_good
            )

        self.assertTrue(outcome["out_path"].exists())
        leaked = [p for p in opened_paths if "human_reference" in p]
        self.assertEqual(leaked, [], f"human_reference 경로가 열렸습니다: {leaked}")

    # ---- 저장 경로 ----

    def test_save_writes_open_v0_1_json(self):
        evidence = load_fixture_evidence()
        result = task_discovery_open.generate_open_task_candidates(
            evidence, run_id=self.run_id, llm_call=fake_llm_good
        )
        out_path = task_discovery_open.save_open_task_candidates(self.tmp_dir, self.run_id, result)
        expected = self.tmp_dir / "data" / "task_candidates" / self.run_id / "open_v0.1.json"
        self.assertEqual(out_path, expected)
        self.assertTrue(out_path.exists())

    def test_run_for_run_id_full_pipeline_with_fake_llm(self):
        outcome = task_discovery_open.run_for_run_id(self.tmp_dir, self.run_id, llm_call=fake_llm_good)
        self.assertTrue(outcome["out_path"].exists())
        self.assertEqual(outcome["out_path"].name, "open_v0.1.json")
        self.assertEqual(outcome["result"]["run_id"], self.run_id)


if __name__ == "__main__":
    unittest.main()
