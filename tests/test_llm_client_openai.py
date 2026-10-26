"""llm_client.py(OpenAI Provider 계층)에 대한 unittest 테스트.

실제 openai 패키지가 설치되어 있어도 실제 네트워크 호출은 하지 않는다 — `openai`를
가짜 모듈로 sys.modules에 주입해서 client.responses.create() 호출을 가로챈다.

여기서 확인하는 것(Gemini -> OpenAI Provider 교체 이후에도 동일하게 지켜야 하는 것):
1. OPENAI_API_KEY가 없으면 명확히 실패
2. OPENAI_API_KEY를 코드에 하드코딩하지 않음
3. OpenAI 응답이 기존 Task Candidate schema로 변환됨
4. evidence_ids 검증 로직 유지(가짜 OpenAI 응답을 실제 generate_task_candidates에 통과시켜 확인)
5. Human Reference 파일을 절대로 읽지 않음
6. Task 후보 5개 제한 등 기존 검증 유지(가짜 OpenAI 응답 기준으로 재확인)
"""

from __future__ import annotations

import builtins
import json
import re
import sys
import types
import unittest
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import patch

PROJECT_ROOT = Path(__file__).resolve().parents[1]
LLM_CLIENT_SOURCE_PATH = PROJECT_ROOT / "src" / "llm_client.py"

sys.path.insert(0, str(PROJECT_ROOT))

from src import llm_client  # noqa: E402
from src import task_discovery  # noqa: E402


@contextmanager
def fake_openai_sdk(output_text: str, captured: dict | None = None):
    """openai를 흉내 내는 가짜 모듈을 일시적으로 sys.modules에 주입한다.

    client.responses.create(**kwargs)가 호출되면 kwargs를 captured에 기록하고,
    output_text를 담은 가짜 response 객체를 돌려준다. with 블록이 끝나면
    sys.modules는 원래 상태로 복구된다(patch.dict가 보장). llm_client.py가
    `from openai import OpenAI`를 함수 호출 시점에 실행하므로(lazy import),
    실제 openai 패키지가 설치되어 있어도 이 패치가 우선 적용된다.
    """
    if captured is None:
        captured = {}

    class _FakeResponse:
        def __init__(self, text):
            self.output_text = text

    class _FakeResponses:
        def create(self_inner, **kwargs):
            captured["create_kwargs"] = kwargs
            return _FakeResponse(output_text)

    class _FakeClient:
        def __init__(self_inner, **kwargs):
            captured["client_init_kwargs"] = kwargs
            self_inner.responses = _FakeResponses()

    fake_openai_module = types.ModuleType("openai")
    fake_openai_module.OpenAI = _FakeClient

    with patch.dict(sys.modules, {"openai": fake_openai_module}):
        yield captured


def _good_openai_output(n: int = 1) -> str:
    candidates = [
        {
            "task_id": f"T-{i:03d}",
            "task": f"임의의 목적 문장 {i}",
            "confidence": "high",
            "evidence_ids": ["C-0001"],
            "rationale": "fake rationale",
        }
        for i in range(1, n + 1)
    ]
    return json.dumps({"task_candidates": candidates}, ensure_ascii=False)


class LLMClientOpenAITestCase(unittest.TestCase):
    def setUp(self):
        self._env_patch = patch.dict("os.environ", {}, clear=False)
        self._env_patch.start()
        import os

        os.environ.pop("OPENAI_API_KEY", None)
        os.environ.pop("DETOUR_LLM_PROVIDER", None)
        # v0.2: 코드 기본 모델명이 없어졌다(실제 호출로 확인되지 않은 "gpt-6-luna" 제거).
        # 이 테스트들은 SDK 호출 형태를 검증하므로 테스트용 모델명을 명시한다.
        os.environ["OPENAI_MODEL"] = "test-model"

    def tearDown(self):
        self._env_patch.stop()

    def test_missing_model_raises_clear_error_before_any_api_call(self):
        import os

        os.environ["OPENAI_API_KEY"] = "test-only-fake-key"
        os.environ.pop("OPENAI_MODEL", None)
        with fake_openai_sdk(_good_openai_output()) as captured:
            with self.assertRaises(llm_client.LLMClientError) as ctx:
                llm_client.call_llm_json("system", "user")
        self.assertIn("OPENAI_MODEL", str(ctx.exception))
        self.assertNotIn("create_kwargs", captured)

    def test_fake_provider_needs_no_key_and_is_labeled(self):
        import os

        os.environ["DETOUR_LLM_PROVIDER"] = "fake"
        os.environ.pop("OPENAI_MODEL", None)
        out = llm_client.call_llm_structured_json("s", "목표 Task: 'Docs' 관련 정보를 찾아 확인한다", {
            "type": "object", "properties": {"score": {}, "reason": {}}})
        self.assertEqual(out["score"], 60)
        self.assertEqual(llm_client.current_model_name(), "fake-deterministic")

    def test_unknown_provider_rejected(self):
        import os

        os.environ["DETOUR_LLM_PROVIDER"] = "something"
        with self.assertRaises(llm_client.LLMClientError):
            llm_client.call_llm_json("s", "u")

    # ---- 1. OPENAI_API_KEY가 없으면 명확히 실패 ----

    def test_missing_api_key_raises_clear_error(self):
        with self.assertRaises(llm_client.LLMClientError) as ctx:
            llm_client.call_llm_json("system", "user")
        self.assertIn("OPENAI_API_KEY", str(ctx.exception))

    def test_missing_api_key_fails_before_importing_openai(self):
        # openai가 sys.modules에 아직 없는 상태를 가정할 순 없지만(실제로 설치돼
        # 있어 다른 테스트가 이미 import했을 수 있음), 적어도 키 검사가 openai
        # import보다 먼저 일어난다는 것은 fake 모듈 주입 없이도 확인할 수 있다 —
        # 키가 없으면 client.responses.create가 절대 호출되지 않아야 한다.
        with fake_openai_sdk(_good_openai_output()) as captured:
            with self.assertRaises(llm_client.LLMClientError):
                llm_client.call_llm_json("system", "user")
        self.assertNotIn("create_kwargs", captured)

    # ---- 2. OPENAI_API_KEY를 코드에 하드코딩하지 않음 ----

    def test_api_key_read_from_env_not_hardcoded(self):
        source = LLM_CLIENT_SOURCE_PATH.read_text(encoding="utf-8")
        self.assertIn('os.environ.get("OPENAI_API_KEY")', source)

        # 실제 OpenAI API 키 형식(sk-로 시작하는 긴 토큰)이 소스에 리터럴로
        # 박혀있지 않은지 확인한다.
        self.assertIsNone(re.search(r"sk-[A-Za-z0-9_\-]{20,}", source))

    def test_api_key_actually_comes_from_environment(self):
        # 하드코딩이 아니라 실제로 환경변수 값을 그대로 client에 전달하는지,
        # 가짜 SDK로 왕복시켜 기능적으로 확인한다.
        import os

        os.environ["OPENAI_API_KEY"] = "test-only-fake-key-12345"
        with fake_openai_sdk(_good_openai_output()) as captured:
            llm_client.call_llm_json("system", "user")

        self.assertEqual(captured["client_init_kwargs"]["api_key"], "test-only-fake-key-12345")

    # ---- 3. OpenAI 응답이 기존 Task Candidate schema로 변환됨 ----

    def test_openai_response_converts_to_task_candidate_schema(self):
        import os

        os.environ["OPENAI_API_KEY"] = "test-only-fake-key"
        with fake_openai_sdk(_good_openai_output(n=2)) as captured:
            result = llm_client.call_llm_json("system prompt here", "user prompt here")

        self.assertEqual(len(result["task_candidates"]), 2)
        self.assertEqual(
            set(result["task_candidates"][0].keys()),
            {"task_id", "task", "confidence", "evidence_ids", "rationale"},
        )

        create_kwargs = captured["create_kwargs"]
        self.assertEqual(create_kwargs["instructions"], "system prompt here")
        self.assertEqual(create_kwargs["input"], "user prompt here")
        self.assertEqual(create_kwargs["model"], "test-model")
        self.assertEqual(create_kwargs["text"]["format"]["type"], "json_schema")
        self.assertEqual(create_kwargs["text"]["format"]["schema"], llm_client._TASK_CANDIDATES_JSON_SCHEMA)

    def test_openai_model_override_via_env_var(self):
        import os

        os.environ["OPENAI_API_KEY"] = "test-only-fake-key"
        os.environ["OPENAI_MODEL"] = "gpt-5.4-mini"
        with fake_openai_sdk(_good_openai_output()) as captured:
            llm_client.call_llm_json("system", "user")

        self.assertEqual(captured["create_kwargs"]["model"], "gpt-5.4-mini")

    def test_invalid_json_output_raises_llm_client_error(self):
        import os

        os.environ["OPENAI_API_KEY"] = "test-only-fake-key"
        with fake_openai_sdk("이것은 JSON이 아닙니다"):
            with self.assertRaises(llm_client.LLMClientError):
                llm_client.call_llm_json("system", "user")

    # ---- 멀티모달(Visual Clarity) 호출 shape ----

    def test_multimodal_call_sends_text_and_image_content_parts(self):
        import os

        os.environ["OPENAI_API_KEY"] = "test-only-fake-key"
        schema = {"type": "object", "properties": {"score": {"type": "integer"}}, "required": ["score"]}
        with fake_openai_sdk(json.dumps({"score": 80})) as captured:
            result = llm_client.call_llm_multimodal_json(
                "system", "user", b"fake-png-bytes", schema, image_mime_type="image/png"
            )

        self.assertEqual(result, {"score": 80})
        create_kwargs = captured["create_kwargs"]
        self.assertEqual(create_kwargs["instructions"], "system")
        message = create_kwargs["input"][0]
        self.assertEqual(message["role"], "user")
        content = message["content"]
        self.assertEqual(content[0], {"type": "input_text", "text": "user"})
        self.assertEqual(content[1]["type"], "input_image")
        self.assertTrue(content[1]["image_url"].startswith("data:image/png;base64,"))

    # ---- 4. evidence_ids 검증 로직 유지 (가짜 OpenAI 응답을 실제 파이프라인에 통과) ----

    def test_end_to_end_unknown_evidence_id_still_rejected_via_openai(self):
        import os

        fixture_path = (
            PROJECT_ROOT / "tests" / "fixtures_task_discovery" / "sample_evidence.json"
        )
        evidence = json.loads(fixture_path.read_text(encoding="utf-8"))

        bad_output = json.dumps(
            {
                "task_candidates": [
                    {
                        "task_id": "T-001",
                        "task": "존재하지 않는 근거를 쓴 Task",
                        "confidence": "high",
                        "evidence_ids": ["E-9999"],
                        "rationale": "가짜 OpenAI가 지어낸 evidence_id",
                    }
                ]
            }
        )

        os.environ["OPENAI_API_KEY"] = "test-only-fake-key"
        with fake_openai_sdk(bad_output):
            with self.assertRaises(task_discovery.TaskDiscoveryError):
                task_discovery.generate_task_candidates(
                    evidence, run_id="TESTRUN-0001", llm_call=llm_client.call_llm_json
                )

    # ---- 6. Task 후보 5개 제한 등 기존 검증 유지 (가짜 OpenAI 응답 기준) ----

    def test_end_to_end_max_five_still_enforced_via_openai(self):
        import os

        fixture_path = (
            PROJECT_ROOT / "tests" / "fixtures_task_discovery" / "sample_evidence.json"
        )
        evidence = json.loads(fixture_path.read_text(encoding="utf-8"))

        too_many_output = _good_openai_output(n=6)
        # fixture에는 C-0001만 있고 E-0001도 있으므로 evidence_id는 유효한 것으로 바꿔준다.
        payload = json.loads(too_many_output)
        for c in payload["task_candidates"]:
            c["evidence_ids"] = ["C-0001"]
        too_many_output = json.dumps(payload, ensure_ascii=False)

        os.environ["OPENAI_API_KEY"] = "test-only-fake-key"
        with fake_openai_sdk(too_many_output):
            with self.assertRaises(task_discovery.TaskDiscoveryError):
                task_discovery.generate_task_candidates(
                    evidence, run_id="TESTRUN-0001", llm_call=llm_client.call_llm_json
                )

    # ---- 5. Human Reference 파일을 절대로 읽지 않음 ----

    def test_call_llm_json_never_opens_human_reference_files(self):
        import os

        opened_paths: list[str] = []
        original_open = builtins.open

        def tracking_open(file, *args, **kwargs):
            opened_paths.append(str(file))
            return original_open(file, *args, **kwargs)

        os.environ["OPENAI_API_KEY"] = "test-only-fake-key"
        with fake_openai_sdk(_good_openai_output()):
            with patch("builtins.open", side_effect=tracking_open):
                llm_client.call_llm_json("system", "user")

        leaked = [p for p in opened_paths if "human_reference" in p]
        self.assertEqual(leaked, [], f"human_reference 경로가 열렸습니다: {leaked}")


if __name__ == "__main__":
    unittest.main()
