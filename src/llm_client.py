"""Task Discovery용 최소 LLM 클라이언트 (OpenAI API).

특정 Provider(OpenAI)에 결합돼 있지만, 이 모듈 하나만 교체하면 다른 Provider로
바꿀 수 있도록 인터페이스를 단순하게 유지한다(Factory/Plugin 구조는 만들지 않는다).
task_discovery.py / task_discovery_open.py는 call_llm_json(system_prompt, user_prompt)
-> dict 라는 인터페이스만 알고, Provider가 무엇인지는 모른다 — 그래서 이 함수의
이름/시그니처만 유지하면 이 파일 내부만 바꿔서 Provider를 교체할 수 있다.

원래 OpenAI를 썼다가 유료 API Key가 없어 Google Gemini(무료 Tier)로 옮겼었다.
2026-09-30, 실제 OpenAI API Key를 받아 다시 OpenAI로 교체한다. 공식 SDK는 openai
(pip install openai, 설치 시점 PyPI 최신 버전은 3.22.1)이고, Responses API
(client.responses.create)를 쓴다 — chat.completions도 SDK에 남아 있지만,
설치된 SDK가 OpenAI의 실제 OpenAPI 스펙으로부터 생성한 타입 정의
(openai/types/responses/*.py)를 직접 읽어 현재 요청/응답 shape를 확정했고,
Responses API 쪽이 최신 구조로 계속 확장되고 있어 이쪽을 썼다. 모델명도
추측하지 않고 같은 방식으로 설치된 SDK의 ChatModel 타입 리터럴 목록
(openai/types/shared/chat_model.py)에서 실제 존재하는 이름만 썼다.

API Key는 절대 코드에 하드코딩하지 않고 환경변수(OPENAI_API_KEY)에서만 읽는다.
키가 없으면 조용히 넘어가지 않고 명확한 예외를 던진다.

이 모듈은 매번 PowerShell 세션마다 `$env:OPENAI_API_KEY=...`를 새로 치지
않아도 되도록, import 시점에 프로젝트 루트의 .env 파일을 한 번 읽어
os.environ에 채워 넣는다(override=False라서 이미 설정된 OS 환경변수가
있으면 그 값을 그대로 우선한다). task_discovery.py/path_executor.py/
step_friction_analyzer.py/web_app.py는 전부 이 모듈을 import하므로,
이 한 곳에서만 처리해도 OpenAI를 쓰는 모든 실행 경로에 동일하게 적용된다.
"""

from __future__ import annotations

import base64
import json
import os
from pathlib import Path

from dotenv import load_dotenv

# .env는 이 파일(src/llm_client.py) 기준 조부모 디렉터리, 즉 프로젝트
# 루트에 있다고 가정한다 — src/web_app.py의 PROJECT_ROOT와 동일한 규칙.
# 파일이 없어도 load_dotenv는 조용히 아무것도 하지 않는다(예외를 던지지
# 않음) — OS 환경변수만으로 이미 OPENAI_API_KEY가 설정된 경우(CI 등)를
# 그대로 지원하기 위함이다.
load_dotenv(dotenv_path=Path(__file__).resolve().parents[1] / ".env", override=False)


class LLMClientError(RuntimeError):
    """LLM 호출 실패를 나타내는 예외."""


# v0.2 (2026-10-26): 기본 모델명을 코드에 두지 않는다. 이전 기본값 "gpt-6-luna"는 실제 API
# 호출로 확인된 적이 없었다(감사 결과). 실제 호출에는 OPENAI_MODEL을 반드시 설정해야 하며,
# 없으면 호출 전에 명확한 LLMClientError를 낸다. 어떤 모델을 쓸지는 사용자가 자신의 계정에서
# 사용 가능한 모델로 정한다(.env.example 참고).
DEFAULT_MODEL = None

# DETOUR_LLM_PROVIDER: "openai"(기본) | "fake"(결정적 Mock, API 키 불필요 — src/llm_fake.py)
PROVIDERS = ("openai", "fake")


def current_provider() -> str:
    provider = (os.environ.get("DETOUR_LLM_PROVIDER") or "openai").strip().lower()
    if provider not in PROVIDERS:
        raise LLMClientError(f"지원하지 않는 DETOUR_LLM_PROVIDER입니다: {provider!r} (openai 또는 fake)")
    return provider


def current_model_name() -> str:
    """결과 JSON의 model 필드에 기록할 이름. fake면 항상 fake-deterministic."""
    if current_provider() == "fake":
        from .llm_fake import FAKE_MODEL_NAME

        return FAKE_MODEL_NAME
    return os.environ.get("OPENAI_MODEL") or "unset"


def _require_model(model: str | None) -> str:
    name = model or os.environ.get("OPENAI_MODEL")
    if not name:
        raise LLMClientError(
            "OPENAI_MODEL 환경변수가 없습니다. 사용할 OpenAI 모델 ID를 .env에 설정하세요. "
            "(API 키 없이 파이프라인을 시험하려면 DETOUR_LLM_PROVIDER=fake)"
        )
    return name

# task_candidates 결과의 필드 구성을 그대로 옮긴 것이다 — Representative Task
# 정의나 결과 JSON schema를 새로 만든 것이 아니라, task_discovery_prompts.py /
# task_discovery_prompts_open.py의 프롬프트가 이미 텍스트로 설명하는 구조를
# OpenAI의 Structured Output(text.format.schema)에 그대로 전달하기 위한
# 것이다. 두 baseline이 이 스키마를 공유하므로, baseline마다 다른 규칙(예:
# constrained의 5개 상한)은 여기 넣지 않는다 — 그런 규칙은 각 모듈의
# validate_task_candidates()/validate_open_task_candidates()에서만 검사한다.
# Provider를 Gemini에서 OpenAI로 바꿨지만 이 스키마 자체는 그대로다.
_TASK_CANDIDATES_JSON_SCHEMA = {
    "type": "object",
    "properties": {
        "task_candidates": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "task_id": {"type": "string"},
                    "task": {"type": "string"},
                    "confidence": {"type": "string", "enum": ["high", "medium", "low"]},
                    "evidence_ids": {"type": "array", "items": {"type": "string"}},
                    "rationale": {"type": "string"},
                },
                "required": ["task_id", "task", "confidence", "evidence_ids", "rationale"],
            },
        }
    },
    "required": ["task_candidates"],
}


def _require_api_key() -> str:
    api_key = os.environ.get("OPENAI_API_KEY")
    if not api_key:
        raise LLMClientError(
            "OPENAI_API_KEY 환경변수가 없습니다. .env 파일 또는 환경변수로 설정하세요. "
            "(이 함수는 실제 LLM 호출 시에만 필요하며, 테스트는 fake LLM 함수로 대체 가능합니다.)"
        )
    return api_key


def _text_format(schema: dict) -> dict:
    # strict=False로 둔다: 기존 _TASK_CANDIDATES_JSON_SCHEMA를 비롯해 이
    # 프로젝트의 schema들은 Gemini 기준으로 만들어져 있어, OpenAI의
    # strict Structured Outputs가 요구하는 제약(모든 속성이 required,
    # additionalProperties:false 등)을 전부 만족한다는 보장이 없다. 이
    # 필드 이름/구조를 다시 검증해 strict 제약에 맞추는 작업은 이번
    # Provider 교체 범위 밖이라 남겨둔다(알려진 한계).
    return {
        "format": {
            "type": "json_schema",
            "name": "structured_output",
            "schema": schema,
            "strict": False,
        }
    }


def call_llm_structured_json(
    system_prompt: str,
    user_prompt: str,
    schema: dict,
    model: str | None = None,
) -> dict:
    """system/user 프롬프트 + 임의의 JSON Schema를 보내고 JSON 객체 하나를 반환한다.

    call_llm_json()이 Task Discovery 전용 schema에 결합돼 있던 것을 일반화한
    버전이다 — Path Executor처럼 다른 JSON schema가 필요한 호출자를 위해 추가했다.
    openai 패키지는 실제로 이 함수가 호출될 때만 import한다 — 테스트에서
    이 함수 대신 fake를 주입해 쓰는 경로는 이 패키지가 없어도 동작해야 하기 때문이다.
    """
    if current_provider() == "fake":
        from .llm_fake import respond

        return respond(system_prompt, user_prompt, schema)

    api_key = _require_api_key()
    model_name = _require_model(model)

    try:
        from openai import OpenAI
    except ImportError as e:
        raise LLMClientError("openai 패키지가 설치되어 있지 않습니다. requirements.txt를 설치하세요.") from e

    client = OpenAI(api_key=api_key)

    response = client.responses.create(
        model=model_name,
        instructions=system_prompt,
        input=user_prompt,
        text=_text_format(schema),
    )
    raw = response.output_text

    try:
        return json.loads(raw)
    except json.JSONDecodeError as e:
        raise LLMClientError(f"LLM 응답이 JSON으로 파싱되지 않습니다: {e}\nraw={raw[:500]!r}") from e


def call_llm_json(system_prompt: str, user_prompt: str, model: str | None = None) -> dict:
    """Task Discovery(constrained/open 공통) 전용 schema로 call_llm_structured_json을 호출한다.

    기존 호출자(task_discovery.py, task_discovery_open.py)와 기존 테스트가 기대하는
    시그니처·동작을 그대로 유지한다.
    """
    return call_llm_structured_json(
        system_prompt, user_prompt, _TASK_CANDIDATES_JSON_SCHEMA, model=model
    )


def call_llm_multimodal_json(
    system_prompt: str,
    user_prompt: str,
    image_bytes: bytes,
    schema: dict,
    image_mime_type: str = "image/png",
    model: str | None = None,
) -> dict:
    """system/user 프롬프트 + 이미지 하나를 함께 보내고 JSON 객체 하나를 반환한다.

    call_llm_json()/call_llm_structured_json()과 완전히 독립된 함수다 — 기존
    호출자(task_discovery.py, path_executor.py)는 이 함수를 전혀 거치지 않으므로
    영향받지 않는다. Step Friction Analyzer의 Visual Clarity 평가처럼 스크린숏을
    함께 보내야 하는 경우에만 사용한다.

    openai의 Responses API는 input을 role+content 배열 메시지로 받고, content
    안에 텍스트(`{"type": "input_text", "text": ...}`)와 이미지(`{"type":
    "input_image", "image_url": "data:<mime>;base64,<...>", "detail": "auto"}`)를
    함께 담는다 — 설치된 SDK의 타입 정의(openai/types/responses/
    response_input_text_param.py, response_input_image_param.py)에서 이 필드
    이름을 그대로 확인했다.
    """
    if current_provider() == "fake":
        from .llm_fake import respond

        return respond(system_prompt, user_prompt, schema)

    api_key = _require_api_key()
    model_name = _require_model(model)

    try:
        from openai import OpenAI
    except ImportError as e:
        raise LLMClientError("openai 패키지가 설치되어 있지 않습니다. requirements.txt를 설치하세요.") from e

    client = OpenAI(api_key=api_key)
    image_b64 = base64.b64encode(image_bytes).decode("ascii")

    response = client.responses.create(
        model=model_name,
        instructions=system_prompt,
        input=[
            {
                "role": "user",
                "content": [
                    {"type": "input_text", "text": user_prompt},
                    {
                        "type": "input_image",
                        "image_url": f"data:{image_mime_type};base64,{image_b64}",
                        "detail": "auto",
                    },
                ],
            }
        ],
        text=_text_format(schema),
    )
    raw = response.output_text

    try:
        return json.loads(raw)
    except json.JSONDecodeError as e:
        raise LLMClientError(f"LLM 응답이 JSON으로 파싱되지 않습니다: {e}\nraw={raw[:500]!r}") from e
