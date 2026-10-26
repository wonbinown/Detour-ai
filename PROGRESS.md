# PROGRESS

## 상태: 단계 1(요소 관찰) 완료 + content_blocks(본문 근거) 확장 완료 + Human Reference Set v0.1(python.org) 작성 완료 + Task Discovery baseline v0.1(constrained/open, Gemini로 전환해 python.org 6페이지 실제 실행 및 평가까지 완료) + Path Executor v0.1(Task Candidate → 실제 브라우저 Path 실행, 코드/테스트 완료, 이 환경엔 API 키 없어 실제 성공 실행은 아직 미검증)

## Human Reference Set v0.1 (2026-09-21)

- `docs/human_reference_python_org_v0.1.md`, `data/human_reference/python_org_v0.1.json` 생성
- 사용자가 python.org 6개 페이지를 직접 관찰하며 남긴 내용을 그대로 구조화함(코드 확장 없음, observer.py 미수정)
- 6개 중 4개 페이지(Home/Documentation/Jobs/Getting Started)에 대표 Task 1개씩, 2개 페이지(Help/Community)는 사용자가 목적 문장을 직접 말하지 않아 `human_reference_tasks: []`로 비워두고 이유를 기록
- direct(사용자가 직접 말함) vs interpretation(정리자가 구성) 구분을 모든 Task 항목에 명시
- **[갱신] 사용자 재검토 반영**: `human_reference_status: confirmed | tentative | unlabeled`를 페이지/Task 단위 주 필드로 추가(Home·Getting Started=confirmed, Documentation·Jobs=tentative, Help·Community=unlabeled). `unlabeled`을 자동 채점에서 true negative/false positive 근거로 쓰면 안 된다는 규칙을 `scoring_guidance`로 명시함
- 상세 요약은 아래 대화 보고 참고

## 검증
- Windows PowerShell에서 unittest 9개 통과 (요소 관찰, 사용자 최종 확인)
- https://example.com 관찰 CLI 실행 성공, evidence.json/screenshot.png 확인 (사용자 최종 확인)
- **[신규] content_blocks 확장 이후 unittest 18개 전부 통과**(기존 9개 + 본문 근거 9개) — 구현 환경에서 실행
- **[신규] 실제 공개 사이트(`https://playwright.dev/docs/intro`) 대상 CLI 실행 성공** — 구현 환경에서 실행, screenshot.png와 evidence.json을 직접 대조해 확인:
  - `content_blocks`의 제목(`h2`/`h3`)·문단(`p`)·목록(`li`) 11개가 실제 화면 상단 내용과 순서·텍스트 정확히 일치
  - `li`의 `heading` 필드가 바로 위 제목과 정확히 연결됨
  - 스크롤해야 보이는 문단도 `in_viewport: false`로 정상 포함(viewport 안/밖 모두 저장 확인)
  - `elements`에 상단 네비게이션 링크·검색 버튼 등 47개 정상 수집(제외 113개: `outside_viewport` 76, `not_visible` 37)

## 남은 사용자 확인
- **[신규] content_blocks 실제 사이트 검증 결과를 사용자가 직접 재실행해서 동일하게 확인** (Windows PowerShell에서: `python -m src.observer "https://playwright.dev/docs/intro" --headless` 후 evidence.json의 `content_blocks`와 screenshot.png 대조)
- **[신규] 아래 python.org 6개 페이지 관찰 결과도 사용자 환경에서 재실행 확인은 아직 없음**(구현 환경에서만 실행)
- (기존 항목은 이미 사용자 확인 완료됨)

## python.org 6개 페이지 관찰 (2026-09-21, 구현 환경에서 실행)

의도: 서로 다른 목적을 가진 페이지에서 Observer를 검증하고, 실패 사례를 모은다.
Human Reference Task는 사용자가 이 관찰 결과를 보고 직접 작성할 예정이라 여기서는 쓰지 않는다.

| 페이지 | 의도된 목적 | 요소 | 제외 | 본문 블록 | run_id |
|---|---|---|---|---|---|
| `/` | 여러 목적이 섞인 시작점 | 27 | 209 | 40 | `20260921T072013122017Z_4c1e4e43` |
| `/about/gettingstarted/` | "시작하고 싶다" 명확한 Task | 25 | 165 | 13 | `20260921T072015674349Z_ee15095b` |
| `/doc/` | 문서 탐색 | 30 | 176 | 38 | `20260921T072018369231Z_c3377289` |
| `/about/help/` | 문제 해결·도움 찾기 | 25 | 175 | 33 | `20260921T072021174565Z_1c1919b7` |
| `/community/` | 커뮤니티·참여 | 26 | 160 | 26 | `20260921T072023898810Z_f18e4447` |
| `/jobs/` | 실제 목록형 페이지 | 36 | 274 | 54 | `20260921T072028475442Z_a025faf3` |

6개 전부 성공. 6개 `evidence.json`/`screenshot.png`가 `data/runs/`에 각각 보존됨.

### 발견한 Observer 실패 사례 (수정하지 않고 기록만 함)

**1) 목록형 카드 레이아웃에서 heading 오귀속 (`/jobs/`)**

채용 공고 카드가 `<li>[태그/날짜 텍스트]<h2>[직무명 회사 지역]</h2></li>` 순서로
구성돼 있는데, `li`가 문서 순서상 자신의 `h2`보다 먼저 나온다. 우리 heading
추정은 "가장 가까운 **앞선**" h1~h6만 보므로, 각 공고의 태그/날짜 줄이
**자기 카드가 아니라 바로 이전 카드의 제목**을 heading으로 잘못 물고 온다.

예: `C-0003`(li, "Back end, Machine Learning Posted: 15 Sept...")의 heading이
`"New Django Developer..."`(이전 공고)로 기록됨 — 실제로는 그 다음 블록인
`C-0004`("New ML Engineer Micro1...")의 태그/날짜다.

카드형·목록형 레이아웃 전반에 해당할 수 있는 구조적 한계로, "가장 가까운
앞선 heading" 전략 자체의 가정(heading이 내용보다 먼저 나온다)이 이런
레이아웃에서는 깨진다는 뜻이다. 지금은 고치지 않고 사례로만 남긴다.

**2) 이미지 전용 링크의 접근성 이름 누락 (모든 페이지 공통, 예: 로고 링크)**

모든 페이지의 `E-0008`(python.org 로고 링크, `href=https://www.python.org/`)이
`text: ""`, `aria_label: null`로 기록됨. 이 링크는 아마 `<img alt="Python">`
하나만 들어있는 이미지 링크로 추정되는데, 우리 추출은 `el.innerText`만
보고 `img`의 `alt` 속성은 읽지 않아서, 실제로는 "Python"이라는 접근성
이름이 있을 요소를 이름 없는 요소처럼 기록한다. `href`가 있어서
`empty_name`으로 제외되지는 않지만(그 판단 자체는 맞음), `text` 필드만
보면 "이름 없는 링크"로 오해할 수 있다.

**참고(버그는 아니지만 눈에 띈 것)**: `/jobs/`의 `C-0052`/`C-0053`은 텍스트가
각각 `"1"`, `"2"`뿐인 `li`인데, 페이지 하단 페이지네이션(1, 2, ...) 번호로
추정된다. 틀린 수집은 아니지만, 이후 검색 근거로 쓰기엔 의미가 거의 없는
저품질 블록의 예시다.

## Task Discovery baseline v0.1 (2026-09-21)

목적: Observer의 `evidence.json`만 보고 LLM이 Representative Task 후보를
얼마나 잘 찾아내는지 관찰하는 첫 자동화 baseline. 성능 최대화가 아니라
실패 사례 관찰이 목적이라, BM25/Embedding/Vector DB/Clustering/Visual
Salience/VLM/학습모델/Persona/Path Discovery/UX Agent/Multi-agent는
의도적으로 전부 배제하고 LLM 단일 호출(single-pass)만 사용함.

- 신규 파일: `src/llm_client.py`(OpenAI 최소 클라이언트, API 키는
  `OPENAI_API_KEY` 환경변수에서만 읽음), `src/task_discovery_prompts.py`
  (SYSTEM_PROMPT + user prompt 빌더, 실행 코드와 분리해 내용 확인 가능),
  `src/task_discovery.py`(evidence 로드 → trim → LLM 호출 → 검증 → 저장
  전체 흐름 + CLI), `tests/test_task_discovery.py`,
  `tests/fixtures_task_discovery/sample_evidence.json`
- `observer.py`와 기존 Observer 테스트는 이번 작업에서 전혀 수정하지
  않음(import도 하지 않음, 두 모듈은 evidence.json 파일로만 연결됨)
- 결과는 `data/task_candidates/<run_id>/task_candidates.json`에
  Human Reference(`data/human_reference/`)와 물리적으로 분리해서 저장
- **Human Reference 비접근 보장**: Task 생성 함수(`generate_task_candidates`)는
  파일 경로가 아니라 메모리상의 evidence dict만 받도록 만들어 구조적으로
  Human Reference 파일에 접근할 수 없게 했고, `builtins.open`을 가로채
  실행 중 실제로 열린 모든 파일 경로를 기록하는 테스트
  (`test_pipeline_never_opens_human_reference_files`)로 human_reference
  문자열이 포함된 경로가 단 하나도 열리지 않음을 확인함
- 검증(evidence_ids가 실제 evidence에 존재하는지, schema 완전성, 5개
  초과 금지 등)에서 하나라도 걸리면 조용히 고치거나 잘라내지 않고
  `TaskDiscoveryError`로 전체 결과를 실패 처리함

### 테스트 결과
- `python -m unittest tests.test_task_discovery -v` → **14개 전부 통과**
  (evidence 로딩 1, trim 필드 검증 1, human_reference 미접근 구조 검증
  1, 함수 시그니처 검증 1, 정상 schema 통과 1, 0개 후보 허용 1, 필수
  필드 누락 거부 1, confidence 값 오류 거부 1, 존재하지 않는
  evidence_id 거부 2, validate 함수 직접 검증 1, 5개 초과 거부 1, 저장
  경로 검증 1, 전체 파이프라인 fake LLM 통합 1)
- `python -m unittest discover -s tests -v` → 기존 Observer 18개 +
  신규 14개 = **32개 전부 통과**, 회귀 없음 확인(구현 환경에서 실행)

### 실제 python.org 6개 페이지 실행 — 미실행 (정확한 사유)
- 이 구현 환경에 `OPENAI_API_KEY` 환경변수도 `.env` 파일도 없음(직접
  확인함: `env | grep -i OPENAI`, `.env` 파일 존재 여부 모두 확인)
- `python -m src.task_discovery <run_id>`를 6개 run_id 전부에 실제로
  실행해 봤고, 6개 모두 `[실패] OPENAI_API_KEY 환경변수가 없습니다...`로
  즉시 실패함을 직접 확인함(코드 경로 자체는 동작하되 LLM 호출 직전에
  멈춤). `data/task_candidates/`는 생성되지 않았음(성공한 실행이 없으므로)
- 따라서 6개 페이지의 실제 Task 후보 생성 결과는 **없음** — 이 결과를
  지어내지 않음. API 키가 있는 환경에서 동일 명령으로 바로 실행 가능

## Path Executor v0.1 (2026-09-22)

Task Discovery 연구를 더 확장하는 대신, 선택된 Task Candidate를 실제 브라우저로
수행하고 그 Path를 로그로 남기는 제품 MVP 단계로 넘어감(`src/path_executor.py`
+ `src/path_executor_prompts.py`). observer.py/task_discovery.py/
task_discovery_open.py/human_reference는 전혀 수정하지 않았고, 이 모듈에서
import도 하지 않는다 — `data/task_candidates/*.json` 파일로만 연결됨.

- 핵심 설계: Observer의 evidence.json element_id는 이 브라우저 세션의 live DOM
  핸들이 아니므로 재사용하지 않는다. 매 Step마다 현재 live DOM을 다시 관찰해서
  이 Step에서만 유효한 element_id를 새로 부여하고, 같은 값을 DOM 노드의 임시
  속성(`data-pe-step-id`, 서버 데이터/HTML 원본은 안 바꿈)에 직접 써서 Gemini가
  고른 ID와 실제 클릭 대상을 1:1로 정확히 연결함.
- `src/llm_client.py`에 `call_llm_structured_json(system_prompt, user_prompt,
  schema, model=None)`을 새로 추가하고, 기존 `call_llm_json()`은 이 함수 위에
  Task Discovery 전용 schema를 얹은 것으로 재구성함(동작/시그니처 동일 유지,
  기존 테스트 전부 그대로 통과).
- 안전 제한: 로그인/비밀번호/개인정보 입력/결제/구매/등록/업로드는 하지
  않음(`type` action 자체가 없고, password/hidden/email/tel input은 관찰
  대상에서 제외). 새 탭이 열리면 따라가지 않고 닫음(같은 탭만 사용).
  MAX_STEPS=8, 동일 행동 연속 반복 시 조기 중단, LLM 오류/잘못된 응답은
  최대 2회까지만 재시도.
- 테스트: `python -m unittest tests.test_path_executor -v` → **14개 전부
  통과**(로컬 HTTP 서버로 fixture 페이지를 띄워 실제 Playwright로 검증, Gemini는
  fake로 대체). `python -m unittest discover -s tests -v` → 기존 57개 + 신규
  14개 = **71개 전부 통과**, 회귀 없음.
- 실제 실행: 이 환경에 `GEMINI_API_KEY`가 없어 `python -m src.path_executor
  20260921T072013122017Z_4c1e4e43 --method constrained --task-id T-001
  --headless`를 실제로 실행한 결과, 실제 python.org Home에 접속해 브라우저
  실행·페이지 관찰·live DOM element 매핑까지는 정상 동작했고 Gemini 호출
  단계에서만 `GEMINI_API_KEY 환경변수가 없습니다`로 명확히 실패함을 확인함
  (`data/path_runs/20260922T023419999442Z_b47a97d6/`에 step_001.png,
  steps/step_001.json, path_result.json 모두 보존됨 — 실패해도 그때까지의
  기록은 남도록 설계함). 결과를 지어내지 않음.
- 상세 내용: `docs/path_executor_v0.1.md`

## 다음 작업
- `GEMINI_API_KEY`가 있는 환경에서 Path Executor를 python.org Home T-001로
  실제 실행해 첫 성공/실패 사례를 확인한다(아직 안 함, 이번 작업 범위 밖).
- 위 6개 관찰 결과를 사용자가 직접 검토해 Human Reference Task를 작성한다(이 작업은 여기서 하지 않음).
- MDN처럼 문서 구조가 다른 사이트에서 재검증한다.
- 그 다음 실제 서비스형 사이트(검색/예약/구매/신청)로 확장한다.
- 위 실패 사례 2건은 지금 고치지 않고, 여러 사이트에서 더 모은 뒤 한꺼번에 우선순위를 정해 다룬다.
- 그 위에서 BM25 기반 근거 검색 설계를 시작한다(아직 시작 안 함).
- `OPENAI_API_KEY`가 있는 환경에서 Task Discovery baseline을 python.org
  6개 페이지에 실제로 실행하고, 그 결과를 Human Reference와 (자동이
  아니라 사람이) 비교해 baseline의 실제 실패 유형을 관찰한다(아직 안 함).

---

## 참고: 구현 및 검증 상세 기록

### 이번에 추가한 내용 (content_blocks)

- `src/observer.py`: 기존 `_EXTRACTION_JS`(요소 추출)는 그대로 두고, 완전히 독립된 `_CONTENT_EXTRACTION_JS`를 추가. `main → article → [role="main"] → body`(마지막은 위가 전혀 없을 때만) 순으로 가장 먼저 매칭되는 루트만 사용, `nav/header/footer/aside/script/style/noscript` 내부는 `closest()`로 제외. 중첩된 target 태그(`<li><p>...</p></li>`)는 `ownText()`가 하위 target 태그로 내려가지 않아 같은 문장이 두 블록에 중복 수집되지 않음. Python 쪽에서 `root_index`별로 독립적으로 "가장 최근 본 heading"을 추적해 `heading` 필드를 채움(보이고 텍스트 있는 heading만 추적에 반영). `(tag, text, heading)` 동일 시 중복 제거, `C-0001`부터 연속 채번.
- `page.content_scope: "rendered_document_text"` 필드 추가, 기존 `page.observation_scope: "initial_viewport"`는 그대로 유지(요소 관찰 범위임을 계속 명시).
- 기존 `elements`/`excluded_elements`/저장 방식/CLI 출력 형식은 변경하지 않고, 본문 블록 수 출력만 한 줄 추가.
- `tests/fixtures/observer_test.html`: `<nav>`(페이지 상단), 본문 안에 중첩된 `<footer>`, 제목·문단·목록·정의목록·중첩 li/p·숨김 문단·화면 밖 문단·중복 문단 케이스 추가. 기존 요소 테스트용 마크업은 손대지 않음.
- `tests/test_observer.py`: content_blocks 관련 테스트 9개 추가(기본 수집, page 필드, heading 연결, 화면 밖 포함, 숨김 제외, nav/footer 제외, UTF-8, 중복 제거, 중첩 구조 비중복).

### 실행 이력

**요소 관찰(1단계) — 이전에 이미 사용자 Windows PowerShell에서 최종 확인 완료**:
- `python -m unittest discover -s tests -v` → `Ran 9 tests` / `OK`
- `python -m src.observer "https://example.com"` → 성공, evidence.json/screenshot.png 육안 대조 완료

**content_blocks 확장 — 구현 환경(Linux 기반 셸, Python 3.12)에서 1차 확인**:
- `python -m unittest discover -s tests -v` → `Ran 18 tests in 34.6s` / `OK`
- `python -m src.observer "https://playwright.dev/docs/intro" --headless` → 성공
  - 콘솔 출력: 요소 수 47개(제외 113개), 본문 블록 수 75개
  - `evidence.json`의 `content_blocks` 처음 11개를 스크린숏과 직접 대조 → 제목/문단/목록 순서와 텍스트 정확히 일치 확인
  - 알게 된 사실: 이 사이트의 우측 "On this page" 목차가 시맨틱 `nav`/`aside` 태그를 쓰지 않아, 목차 링크 항목 하나("Introduction")가 본문 제목과 별개로 `content_blocks`에 한 번 더 포함됨 — 태그 이름 기준 제외 규칙의 실제 한계로 README에 기록함

### 실행하지 못한 항목 / 확인 안 된 것

- **content_blocks 확장에 대한 Windows PowerShell 사용자 실행** — 아직 없음. 구현 환경(Linux 기반 셸)에서만 확인함.
- **`https://playwright.dev/docs/intro`의 스크린숏을 사용자가 직접 육안 대조** — 이번엔 제가 직접 스크린숏을 열어 대조했지만, 사용자 본인 환경에서의 재확인은 아직 없음.

### 남아있는 세부 한계(README와 동일)

- 콘솔 출력 한글 깨짐 방지를 위해 `sys.stdout.reconfigure(encoding="utf-8")`를 방어적으로 추가함 — Windows PowerShell에서는 정상 실행 결과로 미루어 문제없는 것으로 보임.
- content_blocks의 `heading` 추정은 계층을 따지지 않는 "가장 가까운 이전 제목"이며, nav/header/footer/aside 제외는 태그 이름 기준이라 비시맨틱 마크업(클래스명만 nav인 `div` 등)까지는 못 거른다(실제 사이트에서 확인된 사례 있음, 위 참고).
