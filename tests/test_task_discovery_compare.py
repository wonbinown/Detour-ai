"""task_discovery_compare.py(비교 실행기)에 대한 unittest 테스트.

constrained_representative_v0.1(task_discovery.py, 미수정)과 open_v0.1
(task_discovery_open.py, 신규)을 같은 evidence로 각각 실행해 파일명이 예시대로
(constrained_v0.1.json / open_v0.1.json) 저장되는지, 한쪽이 실패해도 다른 쪽
시도를 막지 않는지, human_reference를 읽지 않는지를 확인한다.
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

from src import task_discovery_compare  # noqa: E402


def fake_constrained_good(system_prompt: str, user_prompt: str) -> dict:
    return {
        "task_candidates": [
            {
                "task_id": "T-001",
                "task": "프로그래밍을 처음 배우기 위한 학습 자료를 찾는다.",
                "confidence": "high",
                "evidence_ids": ["C-0001", "C-0002", "E-0001"],
                "rationale": "튜토리얼, 책 등 학습 자료 링크와 안내 문구가 함께 제시된다.",
            }
        ]
    }


def fake_constrained_too_many(system_prompt: str, user_prompt: str) -> dict:
    base = fake_constrained_good(system_prompt, user_prompt)["task_candidates"][0]
    candidates = []
    for i in range(6):
        c = dict(base)
        c["task_id"] = f"T-{i:03d}"
        candidates.append(c)
    return {"task_candidates": candidates}


def fake_open_good(system_prompt: str, user_prompt: str) -> dict:
    return {
        "task_candidates": [
            {
                "task_id": "T-001",
                "task": "Tutorials 링크를 눌러본다.",
                "confidence": "medium",
                "evidence_ids": ["E-0001"],
                "rationale": "링크가 눈에 띈다.",
            },
            {
                "task_id": "T-002",
                "task": "Books 링크를 눌러본다.",
                "confidence": "medium",
                "evidence_ids": ["E-0002"],
                "rationale": "링크가 눈에 띈다.",
            },
        ]
    }


class TaskDiscoveryCompareTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp_dir = Path(tempfile.mkdtemp(prefix="task_discovery_compare_test_"))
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

    def test_both_baselines_succeed_and_write_expected_filenames(self):
        outcome = task_discovery_compare.run_compare_for_run_id(
            self.tmp_dir,
            self.run_id,
            constrained_llm_call=fake_constrained_good,
            open_llm_call=fake_open_good,
        )

        self.assertTrue(outcome["constrained"]["ok"])
        self.assertTrue(outcome["open"]["ok"])

        constrained_path = outcome["constrained"]["out_path"]
        open_path = outcome["open"]["out_path"]

        self.assertEqual(constrained_path.name, "constrained_v0.1.json")
        self.assertEqual(open_path.name, "open_v0.1.json")
        self.assertEqual(constrained_path.parent, open_path.parent)
        self.assertTrue(constrained_path.exists())
        self.assertTrue(open_path.exists())

        # 원래 constrained baseline(task_discovery.py)의 method 값은 손대지 않는다.
        saved_constrained = json.loads(constrained_path.read_text(encoding="utf-8"))
        self.assertEqual(saved_constrained["method"], "llm_single_pass_v0.1")

        saved_open = json.loads(open_path.read_text(encoding="utf-8"))
        self.assertEqual(saved_open["method"], "open_v0.1")

    def test_one_baseline_failing_does_not_block_the_other(self):
        # constrained는 5개 초과로 검증 실패, open은 정상 — open은 그래도 저장돼야 한다.
        outcome = task_discovery_compare.run_compare_for_run_id(
            self.tmp_dir,
            self.run_id,
            constrained_llm_call=fake_constrained_too_many,
            open_llm_call=fake_open_good,
        )

        self.assertFalse(outcome["constrained"]["ok"])
        self.assertIn("error", outcome["constrained"])

        self.assertTrue(outcome["open"]["ok"])
        self.assertTrue(outcome["open"]["out_path"].exists())

        # 실패한 쪽 파일은 만들어지지 않아야 한다(지어낸 결과를 저장하지 않음).
        constrained_expected_path = (
            self.tmp_dir / "data" / "task_candidates" / self.run_id / "constrained_v0.1.json"
        )
        self.assertFalse(constrained_expected_path.exists())

    def test_same_evidence_dict_passed_to_both_baselines(self):
        seen_prompts = {}

        def spy_constrained(system_prompt, user_prompt):
            seen_prompts["constrained"] = user_prompt
            return fake_constrained_good(system_prompt, user_prompt)

        def spy_open(system_prompt, user_prompt):
            seen_prompts["open"] = user_prompt
            return fake_open_good(system_prompt, user_prompt)

        task_discovery_compare.run_compare_for_run_id(
            self.tmp_dir,
            self.run_id,
            constrained_llm_call=spy_constrained,
            open_llm_call=spy_open,
        )

        # 두 프롬프트 모두 evidence의 실제 텍스트(예: "Tutorials")를 포함해야 하며,
        # trim된 evidence 자체(JSON 블록)는 두 baseline에서 동일해야 한다 — prompt의
        # 설명 문장만 다르고, 실려 있는 evidence JSON 내용은 같다.
        self.assertIn("Tutorials", seen_prompts["constrained"])
        self.assertIn("Tutorials", seen_prompts["open"])

        def extract_evidence_json(prompt: str) -> str:
            return prompt[prompt.index("{") :]

        self.assertEqual(
            extract_evidence_json(seen_prompts["constrained"]),
            extract_evidence_json(seen_prompts["open"]),
        )

    def test_never_opens_human_reference_files(self):
        opened_paths: list[str] = []
        original_open = builtins.open

        def tracking_open(file, *args, **kwargs):
            opened_paths.append(str(file))
            return original_open(file, *args, **kwargs)

        with patch("builtins.open", side_effect=tracking_open):
            task_discovery_compare.run_compare_for_run_id(
                self.tmp_dir,
                self.run_id,
                constrained_llm_call=fake_constrained_good,
                open_llm_call=fake_open_good,
            )

        leaked = [p for p in opened_paths if "human_reference" in p]
        self.assertEqual(leaked, [], f"human_reference 경로가 열렸습니다: {leaked}")

    def test_missing_evidence_raises_before_either_baseline_runs(self):
        with self.assertRaises(task_discovery_compare.TaskDiscoveryError):
            task_discovery_compare.run_compare_for_run_id(
                self.tmp_dir,
                "NO-SUCH-RUN-ID",
                constrained_llm_call=fake_constrained_good,
                open_llm_call=fake_open_good,
            )


if __name__ == "__main__":
    unittest.main()
