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
import contextlib
import json
import os
import threading
import time
from datetime import datetime, timezone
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


# ---------------------------------------------------------------------------
# 실제 API 호출 공통 처리: 타임아웃·재시도·호출 상한·오류 메시지·사용량 기록
# ---------------------------------------------------------------------------

PROJECT_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_TIMEOUT_SECONDS = 120.0  # 추론형 모델은 응답이 느릴 수 있다. DETOUR_LLM_TIMEOUT으로 조정
DEFAULT_SDK_MAX_RETRIES = 2
# 프로세스 하나에서 허용하는 실제 API 호출 수. 실행 1회(Discovery+Validator+Executor 8 Step+Judge+Friction)는
# 대략 15~35회다. 버그로 인한 폭주 과금을 막는 안전장치이며 DETOUR_MAX_LLM_CALLS로 조정한다.
DEFAULT_MAX_CALLS_PER_PROCESS = 300

_call_lock = threading.Lock()
_call_count = 0
_scope = threading.local()
DEFAULT_MAX_CALLS_PER_HOUR = 600   # 진단 호출까지 포함한 프로세스 안전망(DETOUR_MAX_LLM_CALLS_PER_HOUR)
_recent_calls: list = []           # 최근 1시간 호출 시각(monotonic)


class LLMBudgetError(LLMClientError):
    """작업 범위(진단 1회)의 호출 상한 도달. 프로세스 누적 상한과 별개다(R1 독립 검토)."""


@contextlib.contextmanager
def call_budget(limit: int):
    """이 스레드에서 이 블록 안의 실제 API 호출을 limit회로 제한하고 센다. 상한을 넘으면 호출 전에 LLMBudgetError.
    진단 작업 스레드가 진단마다 쓴다 — 오래 켜 둔 웹 서버에서 프로세스 누적 상한(300회)에 걸려
    모든 진단이 실패하던 문제와, 다른 요청의 호출이 진단 호출 수에 섞이던 문제를 없앤다."""
    prev = getattr(_scope, "state", None)
    state = {"limit": max(0, int(limit)), "used": 0}
    _scope.state = state
    try:
        yield state
    finally:
        _scope.state = prev


def scoped_calls() -> int | None:
    """현재 스레드의 작업 범위에서 쓴 호출 수(범위 밖이면 None)."""
    state = getattr(_scope, "state", None)
    return state["used"] if state is not None else None


def _usage_log_path() -> Path:
    return Path(os.environ.get("DETOUR_LLM_USAGE_LOG") or (PROJECT_ROOT / "data" / "llm_usage.jsonl"))


def _purpose_of(schema: dict) -> str:
    keys = sorted((schema or {}).get("properties", {}).keys())
    return ",".join(keys)[:80] or "unknown"


def _env_int(name: str, default: int) -> int:
    try:
        return int(os.environ.get(name) or default)
    except ValueError:
        return default


def _reserve_hourly() -> None:
    """모든 실제 호출(진단 범위 안팎)을 최근 1시간 창으로 센다. 진단마다 상한을 새로 주는 구조라
    프로세스 전체의 폭주를 막는 장치가 따로 있어야 한다(R1 재검증)."""
    limit = _env_int("DETOUR_MAX_LLM_CALLS_PER_HOUR", DEFAULT_MAX_CALLS_PER_HOUR)
    now = time.monotonic()
    with _call_lock:
        while _recent_calls and now - _recent_calls[0] > 3600:
            _recent_calls.pop(0)
        if len(_recent_calls) >= limit:
            raise LLMBudgetError(f"최근 1시간의 LLM 호출이 안전 상한({limit}회)에 도달했습니다. 잠시 뒤 다시 시도해 주세요.")
        _recent_calls.append(now)


def _reserve_call() -> int:
    global _call_count
    state = getattr(_scope, "state", None)
    if state is not None and state["used"] >= state["limit"]:
        raise LLMBudgetError(f"이 진단의 LLM 호출 상한({state['limit']}회)에 도달해 더 수행하지 않았습니다.")
    if state is None:
        limit = _env_int("DETOUR_MAX_LLM_CALLS", DEFAULT_MAX_CALLS_PER_PROCESS)
        with _call_lock:
            if _call_count >= limit:
                raise LLMBudgetError(
                    f"이 프로세스의 LLM 호출 상한({limit}회)에 도달했습니다. 과금 폭주 방지 장치입니다. "
                    "필요하면 DETOUR_MAX_LLM_CALLS를 늘리세요."
                )
    _reserve_hourly()
    if state is not None:
        if state["used"] >= state["limit"]:
            raise LLMBudgetError(f"이 진단의 LLM 호출 상한({state['limit']}회)에 도달해 더 수행하지 않았습니다.")
        state["used"] += 1
        return state["used"]
    with _call_lock:  # 프로세스 상한은 위에서 시간당 예약보다 먼저 확인했다
        _call_count += 1
        return _call_count


def _record_usage(model: str, purpose: str, response, elapsed_ms: float, ok: bool, error: str | None = None) -> None:
    """토큰 사용량을 data/llm_usage.jsonl에 한 줄씩 남긴다(프롬프트·응답 내용은 남기지 않는다)."""
    usage = getattr(response, "usage", None) if response is not None else None
    entry = {
        "at": datetime.now(timezone.utc).isoformat(),
        "model": model,
        "purpose": purpose,
        "ok": ok,
        "elapsed_ms": round(elapsed_ms, 1),
        "input_tokens": getattr(usage, "input_tokens", None),
        "output_tokens": getattr(usage, "output_tokens", None),
        "total_tokens": getattr(usage, "total_tokens", None),
        "error": error,
    }
    try:
        path = _usage_log_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, "a", encoding="utf-8") as f:
            f.write(json.dumps(entry, ensure_ascii=False) + "\n")
    except OSError:
        pass  # 사용량 기록 실패가 분석을 막지 않게 한다


def _explain_openai_error(e: Exception, model: str) -> str:
    name = type(e).__name__
    status = getattr(e, "status_code", None)
    body = str(e)
    if name == "AuthenticationError" or status == 401:
        return "OpenAI 인증 실패(401): OPENAI_API_KEY가 올바른지 확인하세요."
    if name == "PermissionDeniedError" or status == 403:
        return f"OpenAI 권한 없음(403): 이 키로 모델 {model!r}을 쓸 수 없습니다."
    if name == "NotFoundError" or status == 404:
        return (f"모델을 찾을 수 없습니다(404): {model!r}. `python -m src.llm_client --check`로 "
                "계정에서 쓸 수 있는 모델 목록을 확인해 OPENAI_MODEL을 고치세요.")
    if name == "RateLimitError" or status == 429:
        if "insufficient_quota" in body or "quota" in body.lower():
            return "OpenAI 사용 한도/잔액 부족(429 insufficient_quota): 결제·사용 한도를 확인하세요."
        return "OpenAI 요청 속도 제한(429): 잠시 후 다시 시도하세요."
    if name == "BadRequestError" or status == 400:
        return f"OpenAI 요청 형식 오류(400): {body[:300]}"
    if name == "LLMDeadlineExceeded":
        return f"OpenAI 호출 전체 시간 상한 초과: {body}. DETOUR_LLM_HARD_DEADLINE으로 조정할 수 있습니다."
    if name in ("APITimeoutError", "APIConnectionError"):
        return f"OpenAI 연결 실패/시간 초과({name}): 네트워크 상태를 확인하세요."
    return f"OpenAI 호출 실패({name}): {body[:300]}"


class LLMDeadlineExceeded(Exception):
    pass


class LLMDeadlineError(LLMClientError):
    """전체 시간 상한 초과. 호출자는 이 오류를 재시도하지 않는다 — 버려진 호출이 아직 돌고 있어
    재시도하면 같은 요청이 겹친다(독립 검토 2026-10-29)."""


def hard_deadline_seconds(timeout: float) -> float:
    """호출 하나에 허용하는 전체 시간. SDK timeout은 응답 바이트 사이의 대기 한도라서, 응답이 조금씩
    흘러오거나 재시도가 겹치면 전체 시간은 끝없이 길어질 수 있다(실측: 2,194초 걸린 호출 1건,
    2026-10-26). DETOUR_LLM_HARD_DEADLINE으로 조정한다."""
    env = os.environ.get("DETOUR_LLM_HARD_DEADLINE")
    if env:
        return float(env)
    return timeout * (DEFAULT_SDK_MAX_RETRIES + 1) + 15.0


def _call_with_deadline(fn, deadline: float, on_late=None):
    """fn을 daemon 스레드에서 실행하고 deadline 초가 지나면 기다리지 않고 실패로 처리한다.
    daemon이라 버려진 호출이 프로세스 종료를 막지 않는다(ThreadPoolExecutor는 종료 시 join했다).
    늦게 끝난 응답은 버리되, on_late(response)로 사용량은 기록한다(OpenAI는 그 호출도 과금한다)."""
    done = threading.Event()
    lock = threading.Lock()
    state = {"abandoned": False}
    box: dict = {}

    def run():
        try:
            box["value"] = fn()
        except BaseException as e:  # noqa: BLE001 - 호출 스레드로 그대로 전달
            box["error"] = e
        with lock:  # 완료와 포기 중 먼저 일어난 쪽만 유효하다(사용량 이중 기록 방지)
            done.set()
            late = state["abandoned"]
        if late and on_late and "value" in box:
            try:
                on_late(box["value"])
            except Exception:  # noqa: BLE001 - 기록 실패가 다른 실행을 방해하지 않게
                pass

    threading.Thread(target=run, name="llm-call", daemon=True).start()
    done.wait(deadline)
    with lock:
        if not done.is_set():
            state["abandoned"] = True
            raise LLMDeadlineExceeded(f"{deadline:.0f}초 안에 응답이 끝나지 않았습니다")
    if "error" in box:
        raise box["error"]
    return box["value"]


def _create_response(model_name: str, purpose: str, **kwargs):
    """OpenAI Responses API 호출 하나. 모든 실제 호출은 여기를 거친다."""
    api_key = _require_api_key()
    try:
        from openai import OpenAI
    except ImportError as e:
        raise LLMClientError("openai 패키지가 설치되어 있지 않습니다. requirements.txt를 설치하세요.") from e

    _reserve_call()
    timeout = float(os.environ.get("DETOUR_LLM_TIMEOUT") or DEFAULT_TIMEOUT_SECONDS)
    client = OpenAI(api_key=api_key, timeout=timeout, max_retries=DEFAULT_SDK_MAX_RETRIES)
    t0 = time.perf_counter()
    try:
        response = _call_with_deadline(
            lambda: client.responses.create(model=model_name, **kwargs),
            hard_deadline_seconds(timeout),
            on_late=lambda late: _record_usage(model_name, purpose + ":late_discarded", late,
                                               (time.perf_counter() - t0) * 1000, ok=False,
                                               error="시간 상한 이후 도착해 버린 응답(과금됨)"),
        )
    except Exception as e:  # noqa: BLE001 - SDK 예외를 원인이 보이는 LLMClientError로 바꾼다
        message = _explain_openai_error(e, model_name)
        _record_usage(model_name, purpose, None, (time.perf_counter() - t0) * 1000, ok=False, error=message[:200])
        if isinstance(e, LLMDeadlineExceeded):
            raise LLMDeadlineError(message) from e
        raise LLMClientError(message) from e
    _record_usage(model_name, purpose, response, (time.perf_counter() - t0) * 1000, ok=True)
    return response


def _parse_json_output(response) -> dict:
    raw = getattr(response, "output_text", None) or ""
    if not raw.strip():
        raise LLMClientError("LLM 응답이 비어 있습니다(출력 텍스트 없음). 모델이 구조화 출력을 지원하는지 확인하세요.")
    try:
        return json.loads(raw)
    except json.JSONDecodeError as e:
        raise LLMClientError(f"LLM 응답이 JSON으로 파싱되지 않습니다: {e}\nraw={raw[:500]!r}") from e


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

    _require_api_key()
    model_name = _require_model(model)
    response = _create_response(
        model_name,
        _purpose_of(schema),
        instructions=system_prompt,
        input=user_prompt,
        text=_text_format(schema),
    )
    return _parse_json_output(response)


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
    store: bool | None = None,
) -> dict:
    """system/user 프롬프트 + 이미지 하나를 함께 보내고 JSON 객체 하나를 반환한다.
    store=False면 OpenAI가 응답을 애플리케이션 상태로 저장하지 않게 요청한다(이용자가 올린 화면 이미지, D-059).
    기본(None)은 예전과 같다(인자를 보내지 않음).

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

    _require_api_key()
    model_name = _require_model(model)
    image_b64 = base64.b64encode(image_bytes).decode("ascii")

    response = _create_response(
        model_name,
        _purpose_of(schema) + "+image",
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
        **({"store": store} if store is not None else {}),
    )
    return _parse_json_output(response)


# ---------------------------------------------------------------------------
# 연결 점검 CLI: python -m src.llm_client --check [--probe] [--probe-vision]
# ---------------------------------------------------------------------------


def _tiny_png() -> bytes:
    """8x8 흰색 PNG를 표준 라이브러리로 만든다(멀티모달 점검용)."""
    import struct
    import zlib

    def chunk(tag: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)

    w = h = 8
    raw = b"".join(b"\x00" + b"\xff\xff\xff" * w for _ in range(h))
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b""))


def check_connection(probe: bool = False, probe_vision: bool = False) -> dict:
    """키·모델 설정을 확인한다. 모델 목록 조회는 과금되지 않는다. probe는 아주 짧은 실제 호출 1회(소액 과금)."""
    report = {"provider": current_provider(), "api_key_set": bool(os.environ.get("OPENAI_API_KEY")),
              "model": os.environ.get("OPENAI_MODEL") or None, "steps": []}
    if report["provider"] == "fake":
        report["steps"].append("DETOUR_LLM_PROVIDER=fake — 실제 API를 쓰지 않습니다(Mock).")
        return report
    if not report["api_key_set"]:
        report["steps"].append("FAIL: OPENAI_API_KEY가 없습니다. prjprd/.env에 OPENAI_API_KEY=... 를 넣으세요.")
        return report
    try:
        from openai import OpenAI
    except ImportError:
        report["steps"].append("FAIL: openai 패키지가 없습니다(pip install -r requirements.txt).")
        return report
    client = OpenAI(api_key=os.environ["OPENAI_API_KEY"], timeout=30.0, max_retries=1)
    try:
        ids = sorted(m.id for m in client.models.list())
    except Exception as e:  # noqa: BLE001
        report["steps"].append("FAIL: " + _explain_openai_error(e, report["model"] or "-"))
        return report
    report["available_models_sample"] = [m for m in ids if m.startswith(("gpt-", "o"))][:40]
    report["steps"].append(f"OK: 키가 유효합니다. 계정에서 조회되는 모델 {len(ids)}개.")
    if not report["model"]:
        report["steps"].append("FAIL: OPENAI_MODEL이 없습니다. available_models_sample 중 하나를 .env에 넣으세요.")
        return report
    if report["model"] not in ids:
        report["steps"].append(f"FAIL: OPENAI_MODEL={report['model']!r}이 이 계정의 모델 목록에 없습니다.")
        return report
    report["steps"].append(f"OK: OPENAI_MODEL={report['model']!r}을 이 계정에서 쓸 수 있습니다.")
    schema = {"type": "object", "properties": {"ok": {"type": "boolean"}, "word": {"type": "string"}},
              "required": ["ok", "word"]}
    if probe:
        try:
            out = call_llm_structured_json("JSON으로만 답한다.", '{"ok": true, "word": "detour"}를 그대로 돌려줘.', schema)
            report["steps"].append(f"OK: 구조화 출력 호출 성공 → {out}")
        except LLMClientError as e:
            report["steps"].append(f"FAIL: 구조화 출력 호출 실패 → {e}")
    if probe_vision:
        png_1x1 = _tiny_png()
        try:
            out = call_llm_multimodal_json("JSON으로만 답한다.", '이미지를 받았으면 {"ok": true, "word": "image"}.', png_1x1, schema)
            report["steps"].append(f"OK: 이미지 입력 호출 성공 → {out}")
        except LLMClientError as e:
            report["steps"].append(f"FAIL: 이미지 입력 호출 실패 → {e}")
    return report


def main(argv=None) -> int:
    import argparse
    import sys

    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")
        except (AttributeError, ValueError):
            pass
    parser = argparse.ArgumentParser(description="OpenAI 연결 점검(키 값은 출력하지 않는다).")
    parser.add_argument("--check", action="store_true", required=True)
    parser.add_argument("--probe", action="store_true", help="아주 짧은 실제 호출 1회(소액 과금)")
    parser.add_argument("--probe-vision", action="store_true", help="1x1 이미지로 멀티모달 호출 1회(소액 과금)")
    args = parser.parse_args(argv)
    report = check_connection(probe=args.probe, probe_vision=args.probe_vision)
    print(f"provider={report['provider']} api_key_set={report['api_key_set']} model={report['model']}")
    for line in report["steps"]:
        print(" -", line)
    if report.get("available_models_sample"):
        print(" - 사용 가능한 모델(일부):", ", ".join(report["available_models_sample"]))
    return 0 if report["steps"] and not any(s.startswith("FAIL") for s in report["steps"]) else 1


if __name__ == "__main__":
    raise SystemExit(main())
