# DECISIONS

실제로 확정된 기술적 선택과 그 이유만 기록한다. 결정이 나중에 바뀌면 기존 항목을 지우지 않고 후속 결정을 추가한다.

---

## D-001 — Gemini API Key는 `.env` 파일에서 자동 로딩한다 (2026-09-22)

**결정**: `src/llm_client.py` 최상단에서 `python-dotenv`의 `load_dotenv(dotenv_path=<프로젝트 루트>/.env, override=False)`를 호출해, 프로젝트 루트의 `.env`를 `os.environ`에 채운다. `task_discovery.py`/`path_executor.py`/`step_friction_analyzer.py`/`web_app.py`가 전부 `llm_client.py`를 import하므로 이 한 곳만 고치면 Gemini를 쓰는 모든 실행 경로에 적용된다.

**이유**: `$env:GEMINI_API_KEY="..."`는 그 PowerShell 세션에만 적용되는 값이라, 새 터미널에서 Flask를 실행하면 키가 사라져 Task Discovery가 실패하는 문제가 실제로 발생했다(`DOCS/PROGRESS.md`의 137/138 테스트 통과 기록에 남은 1건의 실패와는 별개의, 이미 해결된 과거 이슈).

**override=False로 정한 이유**: OS 환경변수가 이미 설정된 환경(CI 등)에서는 그 값을 그대로 우선해야 하므로, `.env`는 "환경변수가 없을 때만 채우는" fallback으로 한정했다.

**알려진 부작용**: 이 자동 로딩 때문에 `.env`에 실제로 들어있는 `GEMINI_MODEL` 값이 테스트 실행에도 그대로 반영되어, 기본 모델명을 가정하는 테스트 1건이 실패한다(`tests/test_llm_client_gemini.py::test_gemini_response_converts_to_task_candidate_schema`). 이 결정을 되돌리지는 않았고, 아직 수정하지 않았다(`NEXT_STEPS.md` 참고).

---

## D-002 — UX Knowledge RAG retrieval baseline은 dense embedding 대신 BM25로 먼저 만든다 (2026-09-22)

**결정**: `knowledge_rag/retrieval_baseline.py`의 첫 baseline을 `intfloat/multilingual-e5-small` 기반 dense embedding이 아니라 `rank_bm25`(BM25Okapi) 어휘 기반 검색으로 구현한다.

**이유**: corpus의 모든 child/parent 레코드는 `tokenizer_id: "intfloat/multilingual-e5-small"`로 이미 토큰 길이를 측정해 두어, dense embedding이 원래 의도된 방식으로 보였다. 그러나 실행 환경을 확인한 결과 디스크 여유공간이 8.7GB(457GB 중 449GB 사용)뿐이었다. `torch`+`transformers`+`sentence-transformers`+모델 가중치(약 470MB 이상)를 설치하는 것은 이 여유공간 대비 위험 부담이 컸다. 반면 `rank_bm25`는 추가 설치 용량이 약 12MB(numpy 포함)로 사실상 무시할 수준이다. "baseline"이라는 요청 범위에도 BM25는 표준적이고 흔히 쓰이는 비교 기준이라 적절하다고 판단했다.

**이 결정이 의미하는 것**: 이 결정은 "dense embedding을 하지 않기로 확정"이 아니라 "디스크 여유공간 문제가 해결되기 전까지, 또는 별도로 필요성이 확인되기 전까지는 BM25를 비교 기준으로 동결한다"는 의미다. dense retrieval이나 hybrid retrieval을 실제로 시도할지는 아직 결정되지 않았다 — `NEXT_STEPS.md`에 계획 후보로만 있다.

---

## D-003 — `docs/`를 프로젝트의 공식(canonical) 문서 디렉터리로 쓴다 (2026-09-22)

**결정**: 별도의 `DOCS/` 폴더를 만들지 않고, 기존 `docs/`(소문자)를 `PROGRESS.md`/`EXPERIMENTS.md`/`DECISIONS.md`/`NEXT_STEPS.md`를 포함한 프로젝트 진행 상태 문서의 공식 위치로 쓴다.

**이유**: 이 프로젝트가 실행되는 Windows 파일시스템은 대소문자를 구분하지 않는다. `docs/`가 이미 존재하는 상태에서 `DOCS/`를 새로 만들려고 하면 같은 물리적 폴더로 취급되어, 실제로는 두 개의 분리된 폴더가 생기지 않는다(직접 확인함: `mkdir DOCS` 이후 기존 `docs/` 안의 `human_reference_python_org_v0.1.md` 등과 새로 만든 파일들이 한 폴더에 같이 존재했다). 따라서 "별도 폴더"라는 착각을 없애기 위해 `docs/`(소문자) 하나만 공식 경로로 쓰기로 한다.

---

## D-004 — EXP-003(Dense Retrieval) 실행 보류: 설치가 디스크 안정성을 위협함을 실제로 확인 (2026-09-23)

**결정**: `intfloat/multilingual-e5-small` 기반 dense retrieval(EXP-003)을 이번 세션에서 실행하지 않는다. torch/transformers/sentence-transformers를 실제로 설치하지 않았다.

**이유(실제로 확인한 수치)**: 설치 전 디스크 여유공간은 8.6GB였다. `pip install --dry-run --report`로 실제 설치될 패키지 목록(torch 2.14.0, transformers 5.17.0, sentence-transformers 6.1.0, scipy, scikit-learn 등 31개)과 다운로드만 먼저 확인했는데, 이 dry-run(다운로드만 하고 설치는 안 함) 한 번만으로 여유공간이 8.6GB → 5.5GB로 줄었다(패키지 캐시 다운로드만으로 약 3.1GB 소비). 여기에 실제 설치(unpack) 용량과 `intfloat/multilingual-e5-small` 모델 가중치(약 470MB 이상) 다운로드가 추가로 필요하므로, 실제 설치를 진행하면 여유공간이 위험 수준까지 떨어질 것으로 판단했다. 이후 pip 캐시를 정리(`pip cache purge`, 약 1.2GB 회수)했지만, 확인 시점의 여유공간은 2.1GB(100% 사용)로 측정됐다 — 이는 이 작업만으로 설명되지 않는 수치이며, 이 PC에서 다른 프로세스가 동시에 디스크를 소비하고 있을 가능성이 있다(별도 확인 필요, 이 세션의 책임 범위 밖).

**이 결정이 의미하는 것**: EXP-003은 "실행해서 실패한 것"이 아니라 "환경 확인 결과 실행 자체를 보류한 것"이다. `PROGRESS.md`/`EXPERIMENTS.md`에는 완료로 기록하지 않았다. 디스크 여유공간이 확보되면 재시도할 수 있다 — `NEXT_STEPS.md` 참고.

---

## D-005 — LLM Provider를 Gemini에서 OpenAI로 교체한다 (2026-09-30)

**결정**: `src/llm_client.py`를 Google Gemini(google-genai SDK, Interactions API)에서 OpenAI(openai SDK, Responses API)로 교체한다. `call_llm_json`/`call_llm_structured_json`/`call_llm_multimodal_json`/`LLMClientError`/`DEFAULT_MODEL`이라는 공개 인터페이스는 그대로 유지해서, 이 모듈을 import하는 `task_discovery.py`/`task_discovery_open.py`/`path_executor.py`/`step_friction_analyzer.py`/`web_app.py`는 전혀 수정할 필요가 없었다(모듈 자체의 "이 파일만 갈아끼우면 Provider 교체 가능" 설계가 실제로 성립함을 확인).

**이유**: 원래 이 프로젝트는 OpenAI로 시작했다가(D-002 이전 배경) 유료 키가 없어 Gemini 무료 tier로 옮겼었다. 실제 OpenAI API Key를 받아, 원래 의도했던 Provider로 되돌린다.

**실제로 확인하고 반영한 것**:
- 설치된 SDK 버전은 `openai==3.22.1`(2026-09-30 기준 최신) — `chat.completions`와 `responses` 두 경로가 다 있었으나, 설치된 SDK가 실제 OpenAPI 스펙으로부터 생성한 타입 정의(`openai/types/responses/*.py`)를 직접 읽어 `client.responses.create(model=, instructions=, input=, text={"format": {"type":"json_schema","name":,"schema":,"strict":}})` 형태와 멀티모달 입력(`{"type":"input_text","text":}`, `{"type":"input_image","image_url":"data:<mime>;base64,<...>","detail":}`) 형태를 확정했다. 그 후 더미 API 키로 실제 OpenAI 서버에 두 요청(텍스트 전용/멀티모달)을 다 보내 "401 인증 오류"(스키마 오류가 아님)가 오는 것을 확인해 요청 shape 자체가 서버에 받아들여짐을 검증했다.
- `DEFAULT_MODEL = "gpt-6-luna"` — 설치된 SDK의 모델 리터럴 타입 목록(`openai/types/shared/chat_model.py`)에 실제로 존재하는 이름 중에서, 공식 pricing 문서를 조회해 "flagship" 계열이면서 short-context 기준 gpt-5-nano보다도 저렴한 모델로 확인해서 골랐다. 공식 모델 문서에서 "최신 OpenAI 모델은 전부 vision(이미지 입력)을 지원한다"는 것도 확인했다(Step Friction Analyzer의 멀티모달 호출에 필요).
- 환경변수 이름을 `GEMINI_API_KEY`/`GEMINI_MODEL` → `OPENAI_API_KEY`/`OPENAI_MODEL`로 바꿨다. `llm_client.py`의 `.env` 자동 로딩(D-001)과 `web_app.py`의 시작 로그(`OPENAI_API_KEY loaded: true/false`)도 새 이름으로 맞췄다. `task_discovery.py`/`task_discovery_open.py`/`path_executor.py`의 `_current_model_name()`(출력 JSON의 `"model"` 필드 기록용)도 `OPENAI_MODEL`을 읽도록 바꿨다 — 안 바꿨다면 실제로는 OpenAI를 쓰면서 결과 파일에는 옛 Gemini 모델명이 잘못 기록되는 문제가 생겼을 것이다.
- **알려진 한계로 남긴 것**: JSON Schema를 `strict: false`로 보낸다. 기존 `_TASK_CANDIDATES_JSON_SCHEMA` 등은 Gemini 기준으로 만들어져 있어 OpenAI strict Structured Outputs의 제약(모든 속성이 required, `additionalProperties: false` 등)을 만족한다는 보장이 없다. 스키마를 OpenAI strict 모드에 맞게 다시 감사하는 일은 이번 교체 범위 밖으로 남겨뒀다.
- `tests/test_llm_client_gemini.py`를 `tests/test_llm_client_openai.py`로 교체했다(같은 6개 확인 항목 + 모델 override + 멀티모달 shape 테스트 추가). 이전 파일은 삭제했다. 전체 테스트 스위트 139개 전부 통과(회귀 없음) — 이전에 `.env`의 실제 `GEMINI_MODEL` 값과 충돌해 실패하던 테스트 1건도 이번 교체로 자연히 해소됐다(더 이상 그 환경변수 이름을 읽지 않으므로).

**이 결정이 의미하는 것**: 앞으로 이 프로젝트의 Task Discovery/Path Executor/Step Friction Analyzer는 전부 OpenAI를 통해 호출된다. `.env`의 `OPENAI_API_KEY`는 사용자가 직접 채워야 한다(실제 키 값은 이 문서나 코드 어디에도 남기지 않았다).
