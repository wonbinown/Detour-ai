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

## D-006 (2026-10-26) 실행 환경: prjprd 전용 `.venv` + 고정 버전
루트 `.venv`에는 flask·openai·python-dotenv가 없어 웹 앱과 테스트 37개를 실행할 수 없었다(감사). Python 3.11.9로 `prjprd/.venv`를 만들고 requirements(-dev).txt에 실제 설치 버전을 고정했다. pytest 마커 unit/browser/live 도입, live는 `DETOUR_LIVE=1`일 때만.

## D-007 (2026-10-26) 기본 모델명 제거, OPENAI_MODEL 필수 + fake provider
`gpt-6-luna`는 D-005에서 SDK 모델 목록·가격 문서로 확인됐으나 실제 API 호출로 확인된 적은 없다. 코드 기본값을 없애고 OPENAI_MODEL이 없으면 호출 전에 오류를 낸다. 키 없이 전체 흐름을 자동 검증하기 위해 `DETOUR_LLM_PROVIDER=fake`(결정적 규칙, model=fake-deterministic, 화면 MOCK 배너)를 추가했다. fake 결과는 분석 결과로 쓰지 않는다.

## D-008 (2026-10-26) 안전은 코드로: browser_safety
SSRF 정책(DNS 해석 주소 전수 검사), 모든 요청 가드(쓰기 메서드 차단, 리다이렉트 체인 사전 검증), Action Gateway(클릭 전 차단, 결과를 다음 Step에 전달). Playwright route가 리다이렉트 홉을 다시 가로채지 않음을 실험으로 확인해 체인 검증 방식을 택했다. DNS rebinding은 남은 위험으로 문서화(SECURITY.md).

## D-009 (2026-10-26) Friction v0.2: 실패 실행에는 종합 점수 없음
실제 데이터에서 실패 실행 friction(20)이 성공 실행보다 낮게 나오고, 실패 실행 요약에 "완료 지점에 도달"이 들어가는 결함을 확인. 종합 점수는 과업 완료(독립 판정 우선) 시에만, 요약은 실행 결과를 반영, backtracking은 "다른 페이지를 거쳐 이전 URL로 복귀"만. 지표마다 kind·가중치 근거를 결과에 기록. 화면에서는 휴리스틱을 접어 두고 판정·행동 기록을 먼저 보인다.

## D-010 (2026-10-26) Task Validator와 Outcome Judge 분리
성공 기준은 Validator가 만들어 `data/task_specs/`에만 저장(Executor는 goal·start_url만). Judge는 goal+기준+최종 화면 상태만 보고, LLM이 낸 인용문이 화면 텍스트에 없으면 unclear로 강등한다. Executor의 reason·자기 판정은 판정에 쓰지 않는다. 실패 원인은 규칙 기반 분류이며 UX는 낮은 확신의 '후보'로만 둔다.

## D-011 (2026-10-26) 로컬 Git 도입
저장소가 없어 변경 추적이 불가능했다. `prjprd`에 로컬 git을 만들고 기준선 커밋 후 단계별로 커밋한다. data/ 실행 산출물, .env, .venv는 제외. remote push 없음.

---
# 2026-10-29 — 서비스 화면 통합과 판정 신뢰성 (Chief Orchestrator 결정)

배경: 사용자가 실제 서비스(stock.naver.com)를 돌려 본 결과 화면이 v3 시안과 무관하고 내부 용어·중복 점수·조사 오류가 노출됐으며,
클릭 0회 SUCCESS에 Navigation Effort 100점이 붙었다. v3 시안은 `Downloads\DETOUR_AI_FIRST_IMPRESSION_v3`에만 있었고
서비스(`templates/`)에는 옮겨진 적이 없었다. 디자인 방향 A/B 질문(2026-10-26)은 답을 받지 못한 채 방치됐다.
결정 기준: 마스터 지시의 가중치(사용자 가치 25·정확성 25·안정성/보안 20·유지보수 15·비용 10·시각 5).

## D-012 v3 시안을 서비스에 이식하되 복제하지 않는다
- **결정**: v3의 색·서체 토큰(tokens.css), 확정 문구(H1 A, 답 문장 C, 대상 한 줄 1번)를 `static/style.css`·`templates/`에 그대로 쓴다.
  v3의 자동 재생 데모·예시 사이트·읽는 법 범례는 옮기지 않는다(실제 분석 결과가 그 역할을 하므로).
- **답 문장 C에 한 문장을 덧붙였다**: "고른 과제는 에이전트가 실제 브라우저로 수행하고, 도달했는지를 따로 판정합니다."
  이유: v3는 과제 발견만 하는 시안이었고 서비스는 수행·판정까지 한다. 원 문장은 바꾸지 않았다(덧붙임만).
- **사용자 미확정 사항**: v3 디자인이 별로였다는 지적 이후 A(입력창을 데모 위로)/B(다듬기)는 답을 받지 못했다.
  서비스에는 데모가 없으므로 A의 취지(입력이 첫 화면 중심)를 따랐다. 이것을 "사용자 합의"로 기록하지 않는다.
- **IBM Plex Sans KR은 넣지 않았다**: 파일당 2.8MB. 서브셋 도구 없이 넣으면 첫 화면이 느려진다(시스템 서체로 대체, 남은 작업).
- 대안: (a) 서비스 화면을 v3 정적 페이지로 교체 — 실제 흐름(입력→과제→수행→결과)과 맞지 않아 기각. (b) React frontend_preview 갱신 — Jinja가 실제 운영 경로이고 E2E가 있으므로 후순위.
- 검증: `tests/test_ui_e2e.py`(흐름·375px), `tools/qa_service.py`(실제 서버·실제 기록 21건), 스크린샷 `docs/test_artifacts/service/`.

## D-013 시작 화면에서 이미 목표인 실행(클릭 0회 성공)은 '이동 불필요'로 분리한다
- **결정**: 독립 판정 SUCCESS + 클릭 0회 → `task_outcome.navigation_required=false`, 종합 점수 `withheld_no_navigation_required`,
  결과 화면에 별도 표시와 '평가 방법' 항목. 과제를 지우거나 실패로 바꾸지 않는다(시작 화면에서 목표를 이룰 수 있다는 것도 사실이므로).
- 원인 조사: 사용자가 첫 화면이 아니라 목표 페이지(`/market/stock/kr/dividend/revenue`)를 시작 주소로 넣었고, Discovery가 그 화면의 과제를 냈다.
- 예방: 시작 주소가 사이트 첫 화면이 아니면 과제 선택 화면에 경고(`deep-link-notice`).
- 대안: (a) Validator가 실행 전에 '이미 충족' 여부를 LLM으로 판정 — 호출 비용과 오판 위험이 있고 실행 후 측정으로 확실히 알 수 있어 기각.
  (b) 이런 과제를 rejected 처리 — 오류를 숨기는 방식이라 기각.
- 수정 전 저장본에도 같은 규칙을 화면에서 적용한다(원본 파일은 수정하지 않음).

## D-014 행동 기록은 저장 집계가 아니라 실행 기록에서 다시 센다
heuristic_v0.1 저장본에는 같은 URL 체류를 되돌아감으로 센 결함 값이 남아 있다(D-009, 실측 K-MOOC 1회).
결과 화면·발견 항목의 측정값은 `path_result.steps`에서 현재 규칙(`compute_navigation_effort`, LLM 없음)으로 계산한다.

## D-015 결과 화면 정보 순서와 표현
순서: ① 무엇을 분석했고 결과는(독립 판정) ② 근거(성공 기준·도착 화면 인용문) ③ 지나간 길(단계별 화면·행동)·행동 기록(측정)
④ 발견한 점과 왜 중요한가 ⑤ 개선 방향. 휴리스틱 점수와 실행 기록은 접어 둔다.
발견 항목은 규칙으로만 만들고 근거 종류를 `측정`/`추정`/`평가 방법`으로 표시한다(새 점수 없음, `src/result_view.build_findings`).
내부 코드(SUCCESS, finished_failure, potential_ux_friction)는 지우지 않고 보조 표기(code)로 남긴다 — 원 데이터와 대조 가능해야 한다.

## D-016 Label leakage에서 사이트 이름 제외
로고·홈 링크 라벨과 페이지 제목 안의 라벨(python.org의 'Python')은 경로 단서가 아니다. 실측에서 과제 5개가 전부 needs_review가 됐다.

## D-017 LLM 호출 전체 시간 상한
SDK timeout은 바이트 사이 대기 한도라 전체 시간을 막지 못했다(실측 2,194초). 호출마다 `timeout×(재시도+1)+15초` 상한(`DETOUR_LLM_HARD_DEADLINE`).
늦게 끝난 응답은 버리며, 그 호출은 OpenAI 쪽에서 과금될 수 있다(알려진 한계).

## D-018 결정·추적 체계
- 큰 변경 전에 이 파일에서 충돌하는 결정을 찾고, 바꾸면 새 D-번호로 이유를 남긴다.
- 요구사항→구현→검증→승인은 `docs/TRACEABILITY.md`에서 관리한다. 승인은 자동 테스트 + 실제 서버 QA + 독립 검토를 통과한 항목만.
- 별도 시안을 만들면 같은 작업 안에서 서비스 반영 여부와 반영 범위를 기록한다(시안만 남기지 않는다).

## D-019 (2026-10-29) 제품 계획 체계 도입
- **문제**: 기능이 "다음에 뭘 고칠까"에 대한 반응으로 정해졌다. 사용자·과업·지표 계층이 없어 "기능 하나, 이동 없는 구조"가 나왔다(사용자 지적).
- **결정**: `docs/product/`에 제품 전략(사용자·일·지표), 서비스 구조, 점수화 백로그(사용자가 정한 가중치), 기능 개발 절차, 기능 정의서를 둔다.
  기능은 백로그 → 정의서(수용 기준) → 설계 → 구현 → 검증 → 승인 순서로만 진행한다.
  기존 `DEVELOPMENT_ROADMAP.md`의 기술 단계는 백로그 항목에 흡수한다.
- **사용자 미확정**: 사용자·일은 모두 가설이다(인터뷰 0건). 대상 사용자 검증(사람 모집)은 사용자 승인이 필요하다.
- **다음**: R1 사이트 진단 MVP(`docs/product/specs/R1-site-diagnosis.md`).

## D-020 (2026-10-29) 외부 UI 패턴 조사 반영: 행동 신호 ↔ 단계 연결, 클릭 요소 영역, 신호 이름
- **입력**: GPT Astra 공개 UI 패턴 조사(Maze·Clarity·Fullstory·Contentsquare·Playwright·Cypress·LangSmith·Braintrust·axe·Optimal Workshop·UXAgent 등 28개 패턴 카드).
  보고서의 주장은 코드와 대조한 뒤 채택했다. 보고서가 "없다"고 한 데이터 중 두 가지는 이미 있었다.
  ① 단계 스크린숏 시점: `path_executor`가 관찰 직후·행동 결정 전에 찍는다(코드로 확정). ② 클릭 요소 좌표: `steps/step_NNN.json`의 `bounding_box`·`in_viewport`가 같은 관찰 시점에 저장된다.
- **결정(구현함)**:
  1. 행동 기록 숫자마다 해당 단계 링크(`#step-N`). 숫자와 링크는 같은 함수(`navigation_signal_steps`)에서 나온다. 신호는 합산하지 않는다.
  2. 단계 화면에 클릭한 요소의 영역 테두리. 실제 클릭 지점이 아니라 요소 영역이라고 화면에 쓴다. 좌표·이미지 크기가 없으면 그리지 않는다(추정 금지).
     요소가 화면 밖이면 "화면 밖 요소였음"을 적는다(에이전트가 화면 밖 요소 목록도 받는 현재 한계가 드러난다, B-10).
  3. 신호 이름을 관측한 사실로 바꾼다: 반응 없는 클릭 → **변화 미관측**, 되돌아감 → **이전 주소 재방문**, 같은 행동 반복 → **같은 선택 반복**. 각 값의 정의와 "알 수 없는 것"을 접힌 설명으로 둔다.
  4. 분석 기록 목록에 에이전트 종료 상태를 판정과 따로 표시. 첫 화면에 "실제 사용자 시험을 대신하지 않는다" 한 문장.
- **기각**: '바로 도달 / 돌아서 도달' 구분(2026-10-29 총괄 제안). 예상 경로 없이 재방문·반복만으로 불필요한 우회를 입증할 수 없다(보고서 지적 수용).
  종합 좌절 점수·감정 라벨(rage), 좌표 없는 클릭 표시, 인접 이미지로 만든 전/후 화면.
- **후속 항목에 넘긴 입력**: 사람 검수(B-06)는 맞음/틀림에 '판단 보류'와 이유를 더하고 원 판정을 보존한다(R1 정의서 반영).
  두 실행 비교(B-04)는 과제·성공 기준 버전 고정과 실행 설정 기록이 선행 조건이며, 단계 번호로 자동 정렬하지 않는다.
  판정 근거 ID(evidence refs)·판정 실행 기록 분리·경로 그래프(pietree)·첫 클릭 지도는 보류(데이터 수집 변경 필요).
- **검증**: 독립 검토 지적 반영 — 에이전트는 이미지를 받지 않으므로 '본 화면'이 아니라 '저장한 화면', 클릭이 실행되지 않은 단계(반복·차단)에는 테두리 없음, 스크린숏이 viewport 크기와 다르면(배율) 그리지 않음, '변화 미관측'은 클릭할 수 있는 요소 목록 비교임을 명시. 실제 기록 24클릭 중 5클릭(21%)이 저장 화면 밖 요소였다(B-10 근거).
- **이력**: 구현 일부(result_view·step_friction_analyzer·web_app·style.css·result.html)는 동시 세션의 커밋 5ec1a47에 함께 들어갔다. 나머지는 D-020 커밋.

## D-022 (2026-10-29) 진단 도구를 넘어서: 콘텐츠·참여·팀 기능을 계획에 넣는다
- **문제**: R1~R3 계획이 진단 기능뿐이라 "데모 사이트"에 머문다(사용자 지적). 다시 찾아올 이유와 사람 데이터를 모을 경로가 계획에 없었다.
- **결정**: 백로그에 B-16~B-21을 올리고 릴리스를 R2(콘텐츠 생성)·R4(공개 참여·연구)·R5(팀 사용)로 나눈다. 핵심 판단은 아래와 같다.
  1. 커뮤니티는 연구와 한 기능으로 묶는다. "직접 해 보기"(B-18)와 검수 참여(B-19)는 방문자에게는 콘텐츠, 우리에게는 사람 데이터다(원칙 5의 병목).
  2. 첫 공개 콘텐츠는 대학 홈페이지 벤치마크(B-16). 순위표가 아니라 과제별 실행 기록과 한계로 보인다(원칙 3).
  3. 공개 화면은 배포(R3) 뒤에만 연다. 그래서 벤치마크는 R2에서 만들어 두고 R4에서 공개한다.
- **기술 제약(B-18)**: 남의 사이트에는 우리 기록 스크립트를 넣을 수 없다. 서버 브라우저가 사이트를 열고, 참여자는 그 화면 이미지에서 클릭하며, 서버가 그 좌표를 안전 정책을 거쳐 클릭하는 방식이 유력하다.
  에이전트와 같은 관찰 형식이라 비교가 쉽지만, 실제 브라우징과 다르다(지연, 스크롤·마우스 올리기 제약). 이 차이는 비교 결과의 한계로 적는다.
- **사용자 결정 필요(점수와 별개)**: 사람 데이터 수집과 동의·개인정보 처리 방침, 다른 기관 사이트 결과 공개 범위(권고: 우리 학교부터), 외부 알림 서비스 연결.
  사용자는 방향을 승인했다(2026-10-29 "좋은데 그거 해줘"). 위 세 가지는 아직 승인 전이다.
- **점수**: BACKLOG 가중치로 매겼다. 모두 R1(B-01~B-07)보다 낮아 R1 순서는 바뀌지 않는다.

## D-021 (2026-10-29) 사이트 진단 실행 방식과 검수 저장 위치 (R1)
- **실행**: 웹 앱 프로세스 안의 daemon 작업 스레드 1개가 대기열(준비·수행)을 차례로 처리한다. 동시에 브라우저 1개.
  상태는 `data/diagnoses/<id>/diagnosis.json`에 변화마다 원자적으로 저장하고, 화면은 2초마다 revision만 확인해 바뀌었을 때 본문을 서버에서 다시 그린다.
  대안: 외부 작업 큐(Celery·RQ) — 단일 사용자 로컬 서비스에 운영 부담이 커서 R3(배포)로 미룸. 요청 안에서 동기 실행 — 기존 결함(1~2분 멈춤)이라 기각.
  위험: 프로세스가 죽으면 진행 중 작업이 사라진다 → 시작 시 '중단됨'으로 바꾸고 "남은 과제 이어서 수행"을 제공(AC-8).
- **비용 상한**: 진단 1회 LLM 호출 120회(`DETOUR_DIAGNOSIS_MAX_CALLS`). 과제 시작 전에 남은 호출이 과제 1개 최대치(35회)보다 적으면 건너뛰고 표시한다.
  **→ D-024로 바뀜**(추정만으로 막던 방식을 호출 직전 강제 + 시간당 안전망으로).
- **사람 검수 저장**: 정의서는 `judgement.json`의 `human_review`를 갱신한다고 했지만, 원본 실행 기록 수정 금지(CLAUDE.md) 원칙에 맞춰
  `data/human_reviews/<path_run_id>.json`에 따로 둔다. 선택지는 맞음/틀림/판단 보류(D-020 반영), 일치율은 보류를 분모에서 뺀다.
- **고친·추가한 과제**: 다시 검증해 성공 기준을 새로 만들고 `data/diagnoses/<id>/task_specs.json`(Judge 전용)에 둔다. 직접 쓴 과제는 화면 근거 ID 없이도 허용하되
  다른 규칙(로그인·결제 요구, 클릭 지시문, 메뉴 이름 유출)은 그대로 적용한다.
- **시작 화면 충족 예측(B-07)**: 성공 기준을 만드는 같은 LLM 호출에 `already_met_on_start_page`를 추가했다(호출 수 증가 없음). 참이면 '검토 필요'로 두고 기본으로 끈다.
  실행 후 확인 규칙(D-013, 클릭 0회)은 그대로 둔다 — 예측이 틀려도 결과는 정확히 표시된다.
- **기존 과제 1개 흐름**: 첫 화면 진입점을 없앴다(흐름을 하나로). `/analyze`·`/run-task` 경로와 `tasks.html`은 React 미리보기 API·보안 테스트 호환을 위해 남기고 R2에서 제거를 검토한다.

## D-023 (2026-10-31) 서비스 화면 디자인: frontend-design 스킬 절차 적용, 대표 요소는 노선도
- **입력**: 사용자가 "AI 느낌이 나지 않게" 디자인하는 Anthropic frontend-design 스킬 설치를 요청했다. `npx` 설치는 권한 정책에 막혀
  원문(SKILL.md)만 받아 `.claude/skills/frontend-design/`에 두었다(출처·라이선스 메모: SOURCE.md).
- **절차**: 스킬의 순서대로 ① 지금 화면 점검 ② 계획 ③ 계획을 브리프에 대 보고 수정 ④ 구현 ⑤ 스크린샷으로 자체 비평. 계획과 수정 내역은 `docs/product/DESIGN_DIRECTION.md`.
- **점검 결과(스킬이 꼽는 기본값)**: 제목마다 작은 라벨, 가운뎃점 메타 문자열, 작은 데이터에 고정폭, 글자 화살표, 모서리 0·가는 선으로 모든 것을 상자로(신문형), 흩어진 반복 모션.
- **결정**: 대담한 요소는 **노선도** 한 곳(역 = 지나간 화면, 구간 = 클릭, 종점 모양 = 결과). 리포트·수행 화면·과제 화면이 같은 부품을 쓴다.
  나머지는 상자를 걷고 여백과 글자 위계로 구분. 모서리는 위계별(표지 4px, 조작 6px, 카드 10px). 본문 글꼴 IBM Plex Sans KR, 숫자·로고 Barlow Condensed,
  고정폭은 판정 인용문(화면에서 옮긴 글자)에만. 반복 모션은 화면마다 하나(준비: 지금 단계, 수행: 지금 역). 리포트 노선을 처음 한 번 그리는 효과는 넣었다가 뺐다 — transform 애니메이션이 일부 렌더링 환경에서 끝나지 않아 선이 토막으로 남았다(실제 진단 화면에서 확인).
- **유지한 것**: 확정 문구(H1 A·답 문장 C·대상 한 줄 1번), 호박색 마름모 표지, 실제 순서인 단계 번호(01~04, 과제 단계).
- **비평 후 고친 것**: 사이트 이름이 결론보다 컸음(위계 역전) → 결론을 가장 크게. 판정 검수가 근거보다 앞에 있었음 → 발견한 점 뒤로.
  같은 측정값이 화면마다 다른 이름 → D-020 이름으로 통일. 노선 아래 여백.
- **재발 방지**: `tools/qa_service.py`가 우리 문구(대상 사이트 글자 제외)에서 가운뎃점 메타·글자 화살표·'단어 — 조각'을 찾으면 실패로 보고한다.
- **남은 것**: Plex Sans KR 파일이 굵기당 2.8MB(로컬 서비스라 허용, 배포 전 서브셋 B-14). 다크 모드 스크린샷 비교는 하지 않았다.

## D-024 (2026-10-31) LLM 비용 상한을 세 겹으로 (R1 독립 검토·재검증 반영)
- **문제**: (1) 진단 호출 수를 프로세스 전역 카운터의 앞뒤 차이로 셌다 — 오래 켠 서버에서 누적 300회에 닿으면 모든 진단이 실패했고,
  다른 요청의 호출이 진단 호출 수에 섞였다. (2) 진단 상한은 과제 시작 전 추정으로만 막아 실제로는 넘을 수 있었다.
  (3) 첫 수정에서 진단 호출을 프로세스 상한에서 빼자, 프로세스 전체를 막는 안전망이 사라졌다(재검증 지적).
- **결정**:
  1. 진단 1회 상한: 작업 스레드의 범위(`llm_client.call_budget`) 안에서 호출 직전에 센다. 넘으면 호출 전에 `LLMBudgetError`.
     과제 수행·직접 과제 검증 중 상한에 닿으면 그 과제는 '비용 상한으로 건너뜀'. 호출 수는 단계마다 기록한다(서버가 꺼져도 실제 지출에 가깝게).
  2. 시간당 안전망: 범위 안팎 모든 호출을 최근 1시간 창으로 센다(기본 600회, `DETOUR_MAX_LLM_CALLS_PER_HOUR`). 오래 켠 서버를 죽이지 않으면서 폭주를 막는다.
  3. 진단 밖 호출(CLI, 과제 1개 흐름)은 기존 프로세스 상한(300회)을 그대로 쓴다.
  4. 상한 도달은 일시 오류가 아니므로 재시도 루프(Executor 결정, 마찰 분석)는 쉬며 반복하지 않는다.
  5. 사용자가 리포트에서 '다시 수행'을 고르면 그 수행에 진단 상한만큼을 한 번 더 허용하고, 다시 수행 횟수를 기록한다.
- **알려진 한계**: SDK 재시도(max_retries=2) 때문에 상한에서 1회로 센 호출이 네트워크 요청으로는 최대 3번 나갈 수 있다. 사용량 장부(`llm_usage.jsonl`)는 성공한 응답의 토큰만 기록한다.
- **검증**: `tests/test_r1_review_regressions.py`(BudgetScopeTest, SecondRoundTest), 실제 진단 2건의 호출 수가 장부와 일치(20회, 17회).

## D-025 (2026-10-31) 실제 사용에서 나온 결함 두 가지
사용자가 화면에서 직접 진단을 돌린 기록(aws.amazon.com, dongyang.ac.kr)에서 찾았다.
- **실행 기록 유실**: 클릭 뒤 관찰이 페이지 이동과 겹쳐 PlaywrightError("Execution context was destroyed")가 나자 Executor가 기록 없이 중단됐다.
  → 클릭 뒤 관찰은 로딩을 기다려 한 번 더 시도하고, 그래도 실패하면 상태 'error'로 끝내되 지난 단계·도착 화면·path_result를 남긴다.
  진단 작업 스레드는 예상하지 못한 오류의 종류를 내부 기록(error_detail)과 로그에 남긴다(화면에는 내지 않음).
- **판정 강등 오판**: 판정자가 화면의 두 구간을 ';'로 이어 인용하자 인용문 대조(원문 그대로 포함)가 실패해 '판정 불가'로 강등됐다(실제로는 목표 화면에 도달).
  → 인용을 ';'·'…' 등으로 나눠 구간마다 화면에 있는지 확인한다. 화면에 없는 구간이 하나라도 있으면 여전히 강등한다. 판정 프롬프트에 여러 구간은 " … "로 잇도록 적었다.
  이미 저장된 판정은 고치지 않는다(원본 보존). 같은 기록으로 새 규칙을 확인하면 그 인용은 통과한다.
