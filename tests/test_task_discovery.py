"""task_discovery.py에 대한 unittest 테스트.

실제 LLM API를 호출하지 않는다 — 전부 fake_llm 함수를 주입해서 검증 로직만
확인한다. observer.py나 기존 Observer 테스트는 여기서 건드리지 않는다.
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

from src import task_discovery  # noqa: E402


def load_fixture_evidence() -> dict:
    with open(FIXTURE_EVIDENCE_PATH, "r", encoding="utf-8") as f:
        return json.load(f)


# ---------------------------------------------------------------------------
# fake LLM 함수들 (실제 API 호출 없음)
# ---------------------------------------------------------------------------


def fake_llm_good(system_prompt: str, user_prompt: str) -> dict:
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


def fake_llm_zero(system_prompt: str, user_prompt: str) -> dict:
    return {"task_candidates": []}


def fake_llm_unknown_evidence_id(system_prompt: str, user_prompt: str) -> dict:
    result = fake_llm_good(system_prompt, user_prompt)
    result["task_candidates"][0]["evidence_ids"] = ["E-9999"]
    return result


def fake_llm_too_many(system_prompt: str, user_prompt: str) -> dict:
    base = fake_llm_good(system_prompt, user_prompt)["task_candidates"][0]
    candidates = []
    for i in range(6):
        c = dict(base)
        c["task_id"] = f"T-{i:03d}"
        candidates.append(c)
    return {"task_candidates": candidates}


def fake_llm_missing_field(system_prompt: str, user_prompt: str) -> dict:
    result = fake_llm_good(system_prompt, user_prompt)
    del result["task_candidates"][0]["rationale"]
    return result


def fake_llm_bad_confidence(system_prompt: str, user_prompt: str) -> dict:
    result = fake_llm_good(system_prompt, user_prompt)
    result["task_candidates"][0]["confidence"] = "very_high"
    return result


def fake_llm_leaks_human_reference_string(system_prompt: str, user_prompt: str) -> dict:
    # human_reference에만 있을 법한 문자열을 그대로 흉내 내 반환해도,
    # evidence_id 검증에서 걸러지는지 확인하기 위한 fake.
    return {
        "task_candidates": [
            {
                "task_id": "T-001",
                "task": "Python을 다운로드한다",
                "confidence": "high",
                "evidence_ids": ["HR-HOME-01"],
                "rationale": "human_reference 문서에 있던 task_id를 그대로 가져다 씀(잘못된 사용 예시).",
            }
        ]
    }


class TaskDiscoveryTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp_dir = Path(tempfile.mkdtemp(prefix="task_discovery_test_"))
        self.run_id = "TESTRUN-0001"
        run_dir = self.tmp_dir / "data" / "runs" / self.run_id
        run_dir.mkdir(parents=True, exist_ok=True)
        shutil.copy(FIXTURE_EVIDENCE_PATH, run_dir / "evidence.json")

        # human_reference 디렉터리도 만들어서, 실제로 안 읽는지 검증할 수 있게 한다.
        hr_dir = self.tmp_dir / "data" / "human_reference"
        hr_dir.mkdir(parents=True, exist_ok=True)
        with open(hr_dir / "python_org_v0.1.json", "w", encoding="utf-8") as f:
            json.dump({"pages": [{"page": "Home", "human_reference_tasks": [
                {"task_id": "HR-HOME-01", "task": "Python을 다운로드한다"}
            ]}]}, f, ensure_ascii=False)

    def tearDown(self):
        shutil.rmtree(self.tmp_dir, ignore_errors=True)

    # ---- 1. evidence.json을 정상적으로 읽을 수 있음 ----

    def test_load_evidence_reads_real_schema(self):
        evidence = task_discovery.load_evidence(FIXTURE_EVIDENCE_PATH)
        self.assertEqual(evidence["run_id"], "TESTRUN-0001")
        self.assertEqual(len(evidence["elements"]), 2)
        self.assertEqual(len(evidence["content_blocks"]), 2)

    def test_trim_evidence_keeps_only_expected_fields(self):
        evidence = load_fixture_evidence()
        trimmed = task_discovery.trim_evidence(evidence)

        self.assertEqual(set(trimmed["page"].keys()), {"url", "title"})
        self.assertEqual(
            set(trimmed["elements"][0].keys()),
            {"element_id", "tag", "role", "text", "aria_label", "href",
             "section_heading", "in_viewport", "link_behavior_hint", "name_hint", "in_nav"},  # D-107
        )
        self.assertEqual(
            set(trimmed["content_blocks"][0].keys()),
            {"content_id", "tag", "text", "heading", "in_viewport"},
        )
        # excluded_elements, bounding_box는 이번 baseline 입력에 포함하지 않는다.
        self.assertNotIn("excluded_elements", trimmed)
        for e in trimmed["elements"]:
            self.assertNotIn("bounding_box", e)

    # ---- 2. LLM에 넘기는 입력에 human_reference 데이터가 포함되지 않음 ----

    def test_pipeline_never_opens_human_reference_files(self):
        opened_paths: list[str] = []
        original_open = builtins.open

        def tracking_open(file, *args, **kwargs):
            opened_paths.append(str(file))
            return original_open(file, *args, **kwargs)

        with patch("builtins.open", side_effect=tracking_open):
            outcome = task_discovery.run_for_run_id(
                self.tmp_dir, self.run_id, llm_call=fake_llm_good
            )

        self.assertTrue(outcome["out_path"].exists())
        leaked = [p for p in opened_paths if "human_reference" in p]
        self.assertEqual(leaked, [], f"human_reference 경로가 열렸습니다: {leaked}")

    def test_generate_task_candidates_only_takes_evidence_dict(self):
        # generate_task_candidates는 파일 경로를 전혀 받지 않는다 — 디스크 접근
        # 자체가 구조적으로 불가능하다는 것을 함수 시그니처 수준에서도 확인한다.
        import inspect

        sig = inspect.signature(task_discovery.generate_task_candidates)
        param_names = list(sig.parameters.keys())
        self.assertEqual(param_names, ["evidence", "run_id", "llm_call"])

    # ---- 3. 반환된 task candidate가 정의된 JSON schema를 만족함 ----

    def test_generate_with_valid_fake_llm_passes_schema(self):
        evidence = load_fixture_evidence()
        result = task_discovery.generate_task_candidates(
            evidence, run_id=self.run_id, llm_call=fake_llm_good
        )
        self.assertEqual(result["run_id"], self.run_id)
        self.assertEqual(result["method"], "llm_single_pass_v0.1")
        self.assertIn("generated_at", result)
        self.assertEqual(len(result["task_candidates"]), 1)

        task = result["task_candidates"][0]
        self.assertEqual(
            set(task.keys()), {"task_id", "task", "confidence", "evidence_ids", "rationale"}
        )
        self.assertIn(task["confidence"], {"high", "medium", "low"})

    def test_zero_candidates_is_valid(self):
        evidence = load_fixture_evidence()
        result = task_discovery.generate_task_candidates(
            evidence, run_id=self.run_id, llm_call=fake_llm_zero
        )
        self.assertEqual(result["task_candidates"], [])

    def test_missing_required_field_is_rejected(self):
        evidence = load_fixture_evidence()
        with self.assertRaises(task_discovery.TaskDiscoveryError):
            task_discovery.generate_task_candidates(
                evidence, run_id=self.run_id, llm_call=fake_llm_missing_field
            )

    def test_invalid_confidence_is_rejected(self):
        evidence = load_fixture_evidence()
        with self.assertRaises(task_discovery.TaskDiscoveryError):
            task_discovery.generate_task_candidates(
                evidence, run_id=self.run_id, llm_call=fake_llm_bad_confidence
            )

    # ---- 4. evidence_ids가 실제 입력 evidence에 존재하는 ID인지 검증 ----

    def test_unknown_evidence_id_is_rejected(self):
        evidence = load_fixture_evidence()
        with self.assertRaises(task_discovery.TaskDiscoveryError):
            task_discovery.generate_task_candidates(
                evidence, run_id=self.run_id, llm_call=fake_llm_unknown_evidence_id
            )

    def test_human_reference_task_id_used_as_evidence_id_is_rejected(self):
        # human_reference의 task_id(HR-HOME-01)를 evidence_id로 잘못 써도
        # 이 evidence에는 존재하지 않는 ID이므로 그대로 거부돼야 한다.
        evidence = load_fixture_evidence()
        with self.assertRaises(task_discovery.TaskDiscoveryError):
            task_discovery.generate_task_candidates(
                evidence,
                run_id=self.run_id,
                llm_call=fake_llm_leaks_human_reference_string,
            )

    def test_validate_task_candidates_directly(self):
        evidence = load_fixture_evidence()
        trimmed = task_discovery.trim_evidence(evidence)
        valid_ids = task_discovery.collect_valid_evidence_ids(trimmed)

        good = fake_llm_good("", "")
        self.assertEqual(task_discovery.validate_task_candidates(good, valid_ids), [])

        bad = fake_llm_unknown_evidence_id("", "")
        errors = task_discovery.validate_task_candidates(bad, valid_ids)
        self.assertTrue(any("존재하지 않는" in e for e in errors))

    # ---- 5. task_candidates가 5개를 초과하지 않음 ----

    def test_too_many_candidates_is_rejected(self):
        evidence = load_fixture_evidence()
        with self.assertRaises(task_discovery.TaskDiscoveryError):
            task_discovery.generate_task_candidates(
                evidence, run_id=self.run_id, llm_call=fake_llm_too_many
            )

    # ---- 저장 ----

    def test_save_task_candidates_writes_expected_path(self):
        evidence = load_fixture_evidence()
        result = task_discovery.generate_task_candidates(
            evidence, run_id=self.run_id, llm_call=fake_llm_good
        )
        out_path = task_discovery.save_task_candidates(self.tmp_dir, self.run_id, result)
        expected = self.tmp_dir / "data" / "task_candidates" / self.run_id / "task_candidates.json"
        self.assertEqual(out_path, expected)
        self.assertTrue(out_path.exists())

        saved = json.loads(out_path.read_text(encoding="utf-8"))
        self.assertEqual(saved["run_id"], self.run_id)

    def test_run_for_run_id_full_pipeline_with_fake_llm(self):
        outcome = task_discovery.run_for_run_id(self.tmp_dir, self.run_id, llm_call=fake_llm_good)
        self.assertTrue(outcome["out_path"].exists())
        self.assertEqual(outcome["result"]["run_id"], self.run_id)

        # 기존 evidence.json은 건드리지 않았어야 한다.
        evidence_path = self.tmp_dir / "data" / "runs" / self.run_id / "evidence.json"
        original = load_fixture_evidence()
        current = json.loads(evidence_path.read_text(encoding="utf-8"))
        self.assertEqual(original, current)


if __name__ == "__main__":
    unittest.main()
