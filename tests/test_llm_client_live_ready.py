"""실제 OpenAI 키를 넣었을 때의 동작을 가짜 SDK로 검증한다(실제 네트워크·과금 없음).

- SDK 예외 -> 원인이 보이는 LLMClientError(401/404/429 quota)
- 프로세스당 호출 상한(과금 폭주 방지)
- 사용량 기록(토큰 수만, 프롬프트 내용·키 없음)
- 연결 점검(--check): 키 없음 / 모델 미설정 / 계정에 없는 모델 / 정상 + probe
"""

import json
import os
import sys
import tempfile
import types
import unittest
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import patch

from src import llm_client

SECRET = "sk-test-SECRET-should-never-print"


class _Usage:
    input_tokens, output_tokens, total_tokens = 120, 30, 150


@contextmanager
def fake_sdk(output_text='{"ok": true, "word": "detour"}', raise_exc=None, models=("gpt-test-model", "other")):
    calls = {"create": 0, "init": []}

    class _Resp:
        def __init__(self):
            self.output_text = output_text
            self.usage = _Usage()

    class _Responses:
        def create(self, **kwargs):
            calls["create"] += 1
            calls["last"] = kwargs
            if raise_exc:
                raise raise_exc
            return _Resp()

    class _Models:
        def list(self):
            return [types.SimpleNamespace(id=m) for m in models]

    class _Client:
        def __init__(self, **kwargs):
            calls["init"].append(kwargs)
            self.responses = _Responses()
            self.models = _Models()

    module = types.ModuleType("openai")
    module.OpenAI = _Client
    with patch.dict(sys.modules, {"openai": module}):
        yield calls


def sdk_error(name, status, message="err"):
    cls = type(name, (Exception,), {})
    e = cls(message)
    e.status_code = status
    return e


SCHEMA = {"type": "object", "properties": {"ok": {"type": "boolean"}, "word": {"type": "string"}}}


class LiveReadyTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        env = {"OPENAI_API_KEY": SECRET, "OPENAI_MODEL": "gpt-test-model", "DETOUR_LLM_PROVIDER": "openai",
               "DETOUR_LLM_USAGE_LOG": str(self.tmp / "usage.jsonl")}
        p = patch.dict(os.environ, env)
        p.start()
        self.addCleanup(p.stop)
        llm_client._call_count = 0

    def test_success_records_usage_without_prompt_or_key(self):
        with fake_sdk() as calls:
            out = llm_client.call_llm_structured_json("SYSTEM-PROMPT-TEXT", "USER-PROMPT-TEXT", SCHEMA)
        self.assertEqual(out, {"ok": True, "word": "detour"})
        self.assertEqual(calls["init"][0]["max_retries"], llm_client.DEFAULT_SDK_MAX_RETRIES)
        self.assertEqual(calls["init"][0]["timeout"], llm_client.DEFAULT_TIMEOUT_SECONDS)
        line = (self.tmp / "usage.jsonl").read_text(encoding="utf-8").strip()
        entry = json.loads(line)
        self.assertEqual((entry["input_tokens"], entry["output_tokens"], entry["ok"]), (120, 30, True))
        self.assertEqual(entry["purpose"], "ok,word")
        for forbidden in (SECRET, "SYSTEM-PROMPT-TEXT", "USER-PROMPT-TEXT"):
            self.assertNotIn(forbidden, line)

    def test_sdk_errors_become_clear_llm_client_errors(self):
        cases = [
            (sdk_error("AuthenticationError", 401), "OPENAI_API_KEY"),
            (sdk_error("NotFoundError", 404), "--check"),
            (sdk_error("RateLimitError", 429, "insufficient_quota"), "잔액"),
            (sdk_error("RateLimitError", 429, "slow down"), "속도 제한"),
        ]
        for exc, expected in cases:
            with self.subTest(exc=type(exc).__name__), fake_sdk(raise_exc=exc):
                with self.assertRaises(llm_client.LLMClientError) as ctx:
                    llm_client.call_llm_structured_json("s", "u", SCHEMA)
                self.assertIn(expected, str(ctx.exception))
                self.assertNotIn(SECRET, str(ctx.exception))
        failures = [json.loads(x) for x in (self.tmp / "usage.jsonl").read_text(encoding="utf-8").splitlines()]
        self.assertTrue(all(not f["ok"] for f in failures))

    def test_hard_deadline_stops_a_hanging_call(self):
        """실측 결함 재현: SDK timeout이 있어도 호출 하나가 2,194초 걸렸다. 전체 시간 상한으로 끊는다."""
        import threading
        import time

        release = threading.Event()

        class _Hang(Exception):
            pass

        def hang(**kwargs):
            release.wait(10)
            raise _Hang()

        with fake_sdk(), patch.dict(os.environ, {"DETOUR_LLM_HARD_DEADLINE": "0.5"}):
            import openai  # fake_sdk가 넣은 가짜 모듈

            class _HangClient(openai.OpenAI):
                def __init__(self, **kw):
                    super().__init__(**kw)
                    self.responses.create = hang

            openai.OpenAI = _HangClient
            t0 = time.perf_counter()
            with self.assertRaises(llm_client.LLMClientError) as ctx:
                llm_client.call_llm_structured_json("s", "u", SCHEMA)
            elapsed = time.perf_counter() - t0
        release.set()
        self.assertLess(elapsed, 3.0)
        self.assertIn("전체 시간 상한", str(ctx.exception))
        entry = json.loads((self.tmp / "usage.jsonl").read_text(encoding="utf-8").strip().splitlines()[-1])
        self.assertFalse(entry["ok"])

    def test_hard_deadline_default_covers_sdk_retries(self):
        self.assertGreater(llm_client.hard_deadline_seconds(120.0), 120.0 * (llm_client.DEFAULT_SDK_MAX_RETRIES + 1))

    def test_call_budget_stops_runaway_costs(self):
        with patch.dict(os.environ, {"DETOUR_MAX_LLM_CALLS": "2"}), fake_sdk() as calls:
            llm_client.call_llm_structured_json("s", "u", SCHEMA)
            llm_client.call_llm_structured_json("s", "u", SCHEMA)
            with self.assertRaises(llm_client.LLMClientError) as ctx:
                llm_client.call_llm_structured_json("s", "u", SCHEMA)
        self.assertEqual(calls["create"], 2, "상한 도달 후에는 API를 호출하지 않는다")
        self.assertIn("상한", str(ctx.exception))

    def test_empty_output_is_clear_error(self):
        with fake_sdk(output_text=""):
            with self.assertRaises(llm_client.LLMClientError) as ctx:
                llm_client.call_llm_structured_json("s", "u", SCHEMA)
        self.assertIn("비어 있습니다", str(ctx.exception))

    def test_multimodal_goes_through_same_guard(self):
        with fake_sdk() as calls:
            llm_client.call_llm_multimodal_json("s", "u", llm_client._tiny_png(), SCHEMA)
        content = calls["last"]["input"][0]["content"]
        self.assertEqual(content[1]["type"], "input_image")
        self.assertIn("+image", (self.tmp / "usage.jsonl").read_text(encoding="utf-8"))


class CheckConnectionTest(unittest.TestCase):
    def setUp(self):
        llm_client._call_count = 0
        self.tmp = Path(tempfile.mkdtemp())

    def run_check(self, env, **kw):
        base = {"DETOUR_LLM_PROVIDER": "openai", "DETOUR_LLM_USAGE_LOG": str(self.tmp / "u.jsonl")}
        with patch.dict(os.environ, {**base, **env}, clear=False):
            for k in ("OPENAI_API_KEY", "OPENAI_MODEL"):
                if k not in env:
                    os.environ.pop(k, None)
            with fake_sdk() as calls:
                return llm_client.check_connection(**kw), calls

    def test_missing_key(self):
        r, calls = self.run_check({})
        self.assertIn("OPENAI_API_KEY", r["steps"][-1])
        self.assertEqual(calls["init"], [])

    def test_missing_model_lists_available(self):
        r, _ = self.run_check({"OPENAI_API_KEY": SECRET})
        self.assertTrue(r["steps"][-1].startswith("FAIL: OPENAI_MODEL이 없습니다"))
        self.assertIn("gpt-test-model", r["available_models_sample"])

    def test_model_not_in_account(self):
        r, _ = self.run_check({"OPENAI_API_KEY": SECRET, "OPENAI_MODEL": "gpt-6-luna"})
        self.assertIn("모델 목록에 없습니다", r["steps"][-1])

    def test_ok_with_probe_and_vision(self):
        r, calls = self.run_check({"OPENAI_API_KEY": SECRET, "OPENAI_MODEL": "gpt-test-model"}, probe=True, probe_vision=True)
        self.assertFalse(any(s.startswith("FAIL") for s in r["steps"]), r["steps"])
        self.assertEqual(calls["create"], 2)
        self.assertNotIn(SECRET, json.dumps(r, ensure_ascii=False))

    def test_check_without_probe_makes_no_paid_call(self):
        _, calls = self.run_check({"OPENAI_API_KEY": SECRET, "OPENAI_MODEL": "gpt-test-model"})
        self.assertEqual(calls["create"], 0)


if __name__ == "__main__":
    unittest.main()
