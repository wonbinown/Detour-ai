# DETOUR AI 개발 문서 (예전 README)

> 사이트 소개는 저장소 첫 화면의 README.md에 있다. 이 문서는 로컬 실행·모듈 설명을 그대로 옮긴 것이다(2026-11-30).

# DETOUR AI (prjprd)

> **현재 상태(2026-10-26, P0 완료)**: 상태·다음 작업은 `docs/IMPLEMENTATION_STATUS.md`, 개발 원칙은 `CLAUDE.md`, 보안은 `docs/SECURITY.md`,
> 한계는 `docs/LIMITATIONS.md`. 아래 "Site Observer (1단계)" 이하 모듈 설명은 v0.1 시점 기록이 섞여 있다.

## 빠른 시작 (Windows)
```
python -m venv .venv
.venv\Scripts\pip install -r requirements-dev.txt
.venv\Scripts\python -m playwright install chromium
copy .env.example .env            :: OPENAI_API_KEY, OPENAI_MODEL을 채우거나 DETOUR_LLM_PROVIDER=fake
.venv\Scripts\python -m pytest -q   :: 전체 테스트(외부 네트워크·API 키 불필요)
.venv\Scripts\python -m src.web_app :: http://127.0.0.1:5000
```
- `DETOUR_LLM_PROVIDER=fake`: API 키 없이 전체 흐름을 볼 수 있다. 결과는 규칙으로 만든 Mock이며 화면에 MOCK 배너가 뜬다.
- 흐름: URL → 관찰 → Task 후보 + 검증 → Task 선택 → 독립 에이전트 실행 → **독립 판정 + 실패 원인 분류** → 행동 기록·휴리스틱 지표.
- 판정 사람 검수용 내보내기: `.venv\Scripts\python -m src.outcome_judge --export review.csv`

## OpenAI 키를 넣고 실제로 실행하기
1. `prjprd/.env`에 `OPENAI_API_KEY=...`를 넣는다(채팅·코드·커밋에 붙여 넣지 않는다).
2. `.venv\Scripts\python -m src.llm_client --check` → 키 유효성, **이 계정에서 쓸 수 있는 모델 목록**(과금 없음).
3. 목록 중 하나를 `.env`의 `OPENAI_MODEL=`에 넣고 다시 `--check --probe --probe-vision`(아주 짧은 실제 호출 2회).
4. `.venv\Scripts\python -m src.run_pipeline https://www.python.org/` → 관찰→Task→검증→실행→독립 판정→마찰 분석, `data/reports/<run_id>.json`.
   (`--task T-002`, `--max-tasks 3`, `--headed`로 브라우저 보기)
5. 화면으로 보기: `.venv\Scripts\python -m src.web_app` → http://127.0.0.1:5000
6. 자동 Live 테스트: `set DETOUR_LIVE=1 && .venv\Scripts\python -m pytest -m live -s`

비용 안전장치: 호출마다 토큰 사용량이 `data/llm_usage.jsonl`에 기록되고(프롬프트·키는 기록 안 함), 상한은 세 겹이다(D-024).
사이트 진단 1회 120회(`DETOUR_DIAGNOSIS_MAX_CALLS`, 호출 직전에 막음), 모든 호출을 합친 최근 1시간 600회(`DETOUR_MAX_LLM_CALLS_PER_HOUR`),
진단 밖 호출(CLI·과제 1개 흐름)은 프로세스당 300회(`DETOUR_MAX_LLM_CALLS`). 타임아웃 120초(`DETOUR_LLM_TIMEOUT`), 실행 예산 300초(`DETOUR_MAX_RUN_SECONDS`).
오류는 원인별로 안내한다(401 키 오류, 404 모델 없음, 429 한도/잔액 부족).

---

## prjprd · Site Observer (1단계)

## 프로젝트 목적

공개 웹페이지 URL 하나를 입력받아 두 가지 서로 다른 범위의 근거를 JSON과
스크린숏으로 저장한다.

- **`elements`**: 현재 화면(initial viewport)에서 사용자가 상호작용할 수
  있는 요소 후보(`a`, `button`, `input`, `select`, `textarea`)
- **`content_blocks`**: 이후 검색(BM25/RAG)에 쓸 렌더링된 문서 본문 근거
  (`h1`~`h6`, `p`, `li`, `dt`, `dd`)

이 둘은 **범위가 다르다.** `elements`는 "지금 화면에서 무엇을 조작할 수
있는가"이고, `content_blocks`는 "이 문서에 어떤 설명 문장이 있는가"다.
`content_blocks`에 들어있다고 해서 사용자가 현재 화면에서 그 문장을
실제로 보았다는 뜻은 아니다 — 스크롤해야 보이는 부분도 포함한다.

Site Observer(`src/observer.py`) 자체는 **관찰과 저장까지만** 한다. 자동
클릭·스크롤·폼 제출, 검색(BM25/RAG), Ollama, LangChain, LangGraph는 이
코드에 없다.

별도 모듈로 `src/task_discovery.py`(Task Discovery baseline v0.1)가
추가되어, Observer가 만든 `evidence.json`을 입력받아 LLM 한 번 호출로
Representative Task 후보를 만든다. Observer와는 완전히 분리된 모듈이며
서로 import하지 않는다 — 자세한 내용은 아래 "Task Discovery baseline
(v0.1)" 절 참고.

## 요구 사항

- Python 3.11 이상
- Windows PowerShell에서 실행 가능하도록 작성됨(다른 OS도 대부분 동작하지만 검증 대상은 아님)

## 설치

```powershell
cd prjprd
py -3.11 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
python -m playwright install chromium
```

가상환경 활성화가 보안 정책으로 막히면(`실행할 수 없습니다` 오류), 보안 설정을
일괄 변경하지 말고 아래처럼 `.venv` 안의 python.exe를 직접 호출한다.

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m playwright install chromium
.\.venv\Scripts\python.exe -m src.observer "https://example.com"
```

## 실행

기본 실행(브라우저 창이 보임, `headless=False`가 기본값):

```powershell
python -m src.observer "https://example.com"
```

창을 띄우지 않고 실행:

```powershell
python -m src.observer "https://example.com" --headless
```

URL은 `http://` 또는 `https://`만 허용한다. 실행 성공 시 종료 코드는 0, 실패 시
0이 아니다.

## 테스트

```powershell
python -m unittest discover -s tests -v
```

테스트는 `tests/fixtures/observer_test.html`을 로컬 HTTP 서버(파이썬 표준
`http.server`)로 띄워서 검증하며, 외부 네트워크나 실제 공개 사이트에 의존하지
않는다. 매 테스트마다 임시 디렉터리를 사용하므로 실제 `data/evidence.json`을
건드리지 않는다.

**이 저장소에서 실제로 실행해 18개 테스트가 모두 통과했다**(`python -m
unittest discover -s tests -v` → `OK`, 기존 요소 관련 9개 + 본문 근거 관련
9개). 다만 이건 fixture(로컬 HTML) 기준 검증이며, 실제 화면과 결과를
대조하는 사용자 검증은 별도다 (`PROGRESS.md` 참고).

## 실제 공개 사이트 검증 절차 (fixture 테스트와 별개)

fixture 테스트는 통제된 로컬 HTML만 보므로, **반드시 실제 공개 사이트
1곳 이상에서 CLI를 직접 실행해 결과를 눈으로 대조**한다. 로그인·결제·
CAPTCHA가 없는 사이트를 고른다.

```powershell
python -m src.observer "<실제 공개 URL>" --headless
```

확인할 것:
1. 콘솔에 출력된 `요소 수`/`본문 블록 수`가 0이 아닌지(페이지에 내용이 있다면)
2. `data\runs\<run_id>\screenshot.png`를 열어 실제 화면과 비교
3. `data\evidence.json`을 열어 `elements`의 링크/버튼 텍스트가 화면과 일치하는지
4. `content_blocks`의 제목·문단·목록 텍스트가 화면의 본문과 일치하는지, `heading` 필드가 실제로 그 문단이 속한 제목과 맞는지

**이 저장소에서 실제로 실행한 결과** (`https://playwright.dev/docs/intro`,
문서 페이지라 본문 콘텐츠가 풍부해서 검증에 적합했다):

```
요소 수: 47개 (제외 113개)
본문 블록 수: 75개
```

스크린숏과 `evidence.json`을 직접 대조해 확인한 것:
- `content_blocks`의 `C-0001`(`h2`, "Introduction")부터 `C-0011`까지가
  화면 상단의 "Introduction" 제목 → 본문 문단 → "You will learn" →
  글머리 목록 4개 → "Installing Playwright" 제목 → 문단 → "Using npm,
  yarn or pnpm" 제목 → 문단 순서와 **정확히 일치**함을 육안으로 확인
- 글머리 목록(`li`)의 `heading` 필드가 바로 위 제목과 정확히 연결됨
- 스크롤해야 보이는 문단들도 `in_viewport: false`로 정상 포함됨(viewport 안/밖 둘 다 저장 확인)
- `elements`에 상단 네비게이션 링크(`Docs`, `MCP`, `CLI`, `API`)와 검색
  버튼 등이 정상 수집됨

이 과정에서 알게 된 사실 하나(아래 "알려진 한계"에도 기록): 이 사이트는
우측 "On this page" 목차를 시맨틱 `<nav>`나 `<aside>` 태그로 감싸지
않아서, 그 목차의 링크 항목 하나("Introduction")가 본문 제목과 별개로
`content_blocks`에 한 번 더 들어갔다. 우리 제외 규칙은 태그 이름
기준이라 이런 비시맨틱 마크업까지는 못 잡는다 — 실제로 관찰해서
확인한 한계다.

## evidence.json 예시와 필드 설명

```json
{
  "run_id": "20260921T064146978054Z_b9c7e032",
  "page": {
    "url": "https://example.com/",
    "title": "Example Domain",
    "captured_at": "2026-09-21T06:41:46.978054+00:00",
    "viewport": {"width": 1280, "height": 800},
    "observation_scope": "initial_viewport",
    "screenshot_path": "data/runs/20260921T064146978054Z_b9c7e032/screenshot.png"
  },
  "elements": [
    {
      "element_id": "E-0001",
      "tag": "a",
      "role": "link",
      "text": "Learn more",
      "aria_label": null,
      "href": "https://iana.org/domains/example",
      "input_type": null,
      "placeholder": null,
      "visible": true,
      "in_viewport": true,
      "bounding_box": {"x": 256, "y": 205.08, "width": 82.72, "height": 21},
      "section_heading": null,
      "is_interactive": true,
      "link_behavior_hint": null
    }
  ],
  "excluded_elements": [],
  "content_blocks": [
    {
      "content_id": "C-0001",
      "tag": "h1",
      "text": "Example Domain",
      "heading": null,
      "visible": true,
      "in_viewport": true,
      "bounding_box": {"x": 316, "y": 200, "width": 400, "height": 40}
    },
    {
      "content_id": "C-0002",
      "tag": "p",
      "text": "This domain is for use in illustrative examples in documents.",
      "heading": "Example Domain",
      "visible": true,
      "in_viewport": true,
      "bounding_box": {"x": 316, "y": 260, "width": 600, "height": 24}
    }
  ]
}
```

`page`/`elements`/`excluded_elements` 부분은 실제로 `https://example.com`을
관찰해 나온 결과다. `content_blocks` 부분은 필드 설명을 위해 형식만 보여주는
예시이며(example.com은 본문이 짧아 대표 예시로 부족해서), 실제 검증은
위 "실제 공개 사이트 검증 절차"의 playwright.dev 결과로 했다.

**page 필드**
- `url`: 리다이렉트 이후의 최종 URL
- `title`, `captured_at`(UTC ISO 8601), `viewport`
- `observation_scope`: 항상 `"initial_viewport"` — `elements`의 수집 범위. 스크롤 없이 처음 보이는 화면만 본다는 뜻
- `content_scope`: 항상 `"rendered_document_text"` — `content_blocks`의 수집 범위. 렌더링된 문서 DOM 전체에서 뽑은 텍스트라는 뜻이지, 사용자가 지금 화면에서 봤다는 뜻이 아니다
- `screenshot_path`: 프로젝트 루트 기준 상대 경로(현재 viewport만 캡처, `content_blocks` 전체를 찍은 스크린숏이 아니다)

**elements 필드**
- `element_id`: 필터링·중복 제거 후 DOM 순서대로 `E-0001`부터 연속 부여
- `role`: 명시된 ARIA role이 있으면 그것, 없으면 태그/input type 기반 **추정값**
- `text`: 화면에 보이는 텍스트(공백 정리). `input`/`textarea`는 값을 읽지 않으므로 항상 빈 문자열이고, 이름 판단에는 `aria_label`/`placeholder`를 쓴다
- `href`: 상대 링크는 절대 URL로 변환. 없으면 `null`
- `visible`과 `in_viewport`는 다르다 — 화면에서 안 보이게 처리된 것과, 스크롤해야 보이는 것은 다른 개념이다. 일반 결과(`elements`)에는 둘 다 `true`인 요소만 들어간다
- `bounding_box`: viewport 기준 `{x, y, width, height}`
- `section_heading`: 주변 영역 제목의 **추정값**(아래 "한계" 참고)이며 사이트가 명시한 사실이 아니다
- `is_interactive: true`는 "상호작용 요소 후보"라는 뜻이지, 실제로 클릭했을 때 기능이 동작한다고 검증한 것이 아니다
- `link_behavior_hint`: 원래 `href`가 `#`, `#none`, `javascript:void(0)`이면 `"possible_toggle"`. 클릭해서 검증한 결과가 아니라 힌트일 뿐이다. JavaScript 링크는 실행하지 않는다

**excluded_elements**: `{"tag": ..., "excluded_reason": ...}`만 남긴다. 원문
텍스트·href·입력값·개인정보는 저장하지 않는다. 가능한 사유:
`not_visible`, `outside_viewport`, `empty_name`, `hidden_input`,
`password_input`, `disabled`, `sensitive_autocomplete`. 여러 사유가 겹치면
민감정보 관련 사유(`password_input`, `sensitive_autocomplete`)를 일반적인
숨김·빈 이름 사유보다 우선해서 하나만 기록한다.

**content_blocks 필드**
- `content_id`: 필터링·중복 제거 후 DOM 순서대로 `C-0001`부터 연속 부여(`elements`의 `element_id`와는 별도 채번)
- `tag`: `h1`~`h6`, `p`, `li`, `dt`, `dd` 중 하나
- `text`: 이 블록 "자신"의 텍스트만 담는다. 예를 들어 `<li>바깥 텍스트 <p>안쪽 텍스트</p></li>`처럼 안에 또 다른 대상 태그(`p`)가 중첩돼 있으면, 바깥 `li`의 `text`에는 안쪽 `p`의 텍스트가 섞이지 않는다 — 안쪽은 별도 블록으로 따로 수집된다(같은 문장이 두 번 들어가는 것을 막기 위함)
- `heading`: 이 블록보다 앞서 나온, 같은 본문 루트 안의 가장 가까운 `h1`~`h6` 텍스트 **추정값**. 계층(`h2` 다음 `h3`처럼) 을 따지지 않고 "그냥 가장 가까운 이전 제목"이므로, 안전하게 추정한 값이지 문서 구조를 완전히 이해한 결과가 아니다. 실패하면 `null`
- `visible`은 `elements`와 같은 기준. **`in_viewport`는 포함 여부를 가르지 않는다** — `elements`와 달리 본문 근거는 스크롤해야 보이는 곳이어도 저장한다(값 자체는 기록해서 나중에 참고할 수 있게 한다)
- 본문 탐색 루트는 `main` → `article` → `[role="main"]` → (위가 전혀 없을 때만) `body` 순으로 가장 먼저 매칭되는 단계만 쓴다. `nav`/`header`/`footer`/`aside`/`script`/`style`/`noscript` 내부는 제외한다(태그 이름 기준 — 아래 "알려진 한계" 참고)
- `input`/`textarea`의 값(value)은 이 수집에서도 읽거나 저장하지 않는다
- 같은 `(tag, text, heading)`이 반복되면 첫 번째만 남긴다

## 저장 위치와 보존 방식

```text
data/
  evidence.json          <- 가장 최근 성공한 실행 결과
  runs/
    <run_id>/
      evidence.json
      screenshot.png
```

- 실행마다 `run_id`(타임스탬프+임의값)가 새로 생기고, 실행별 결과는 계속 보존된다.
- 스크린숏 저장 → 실행별 JSON 저장이 **모두 성공한 뒤에만** 최상위
  `data/evidence.json`을 갱신한다. 접속 실패, HTTP 오류, 저장 오류가 나면
  최상위 `evidence.json`은 이전 성공 결과 그대로 남고, 이번 실행 결과는
  저장되지 않는다.
- 최신 JSON은 임시 파일(`.tmp`)에 먼저 쓰고 교체하는 방식으로 저장해, 쓰다가
  중단돼도 기존 파일이 반쪽짜리로 남을 가능성을 줄인다.
- 저장 경로는 실행한 터미널 위치가 아니라 이 프로젝트 루트(`observer.py`
  기준 상위 폴더) 기준으로 계산한다.

## 현재 하지 않는 기능 (Site Observer 자체)

- 자동 클릭·스크롤·폼 입력·제출
- Persona 자동 생성
- 검색(BM25/RAG), Embedding/Vector DB/Clustering, Ollama/LangChain/LangGraph
- iframe 내부 콘텐츠 관찰(메인 프레임만 대상)
- 스크롤해야 보이는 영역 관찰(초기 화면만)
- 페이지 로딩이 100% 끝났음을 보장하는 기능(아래 한계 참고)

Task 자동 생성은 Observer 자체 기능이 아니라 아래 별도 모듈(Task
Discovery baseline)에서 다룬다.

## 알려진 한계

- **로딩 대기**: `domcontentloaded`와 `load` 상태, 그리고 짧고 제한된 렌더링
  대기(약 1초)만 사용한다. `networkidle`을 무조건 기다리지 않기 때문에,
  이 대기 이후에도 계속 무언가를 불러오는 동적 페이지는 일부 요소가 아직
  안 보이는 상태로 관찰될 수 있다. 이게 "모든 동적 콘텐츠가 로딩 완료됐다"는
  보장이 아니다.
- **표시 상태 판정**: `display`/`visibility`/`opacity`/박스 크기를 기준으로
  판단하며, 다른 요소에 완전히 가려졌는지(occlusion)까지는 판별하지 않는다.
- **viewport 판정**: 요소의 bounding box가 뷰포트와 조금이라도 겹치면
  `in_viewport: true`다. 1픽셀만 걸쳐 있어도 true가 된다.
- **section_heading 추정**: 가장 가까운 `section`/`nav`/`main`/`header`
  조상의 `aria-label`이나, 그 안에서 해당 요소보다 앞서 나오는 가장 가까운
  heading(`h1`~`h6`) 텍스트를 추정치로 쓴다. 실패하면 `null`이다. 이 구조가
  없거나 heading이 없으면 놓칠 수 있다.
- **중복 제거**: `(tag, text, href, aria_label, placeholder)`가 모두 같으면
  같은 요소로 보고 DOM 순서상 첫 번째만 남긴다. 서로 다른 위치에 있는,
  우연히 이름이 같은 요소가 하나로 합쳐질 수 있다. 이후 위치 기반 UX
  분석에서는 이 기준을 다시 검토해야 한다.
- **개인정보 필터**: 명시된 autocomplete 토큰 목록과 `input[type]`(email,
  tel, password, hidden)만 검사한다. 이 필터가 모든 민감 요소를 탐지한다고
  보장하지 않으며, 필터를 우회하는 기능도 제공하지 않는다.
- **스크린숏**: 저장만 한다. 화면에 보이는 모든 정보(민감한 내용이 화면에
  떠 있었다면 그것까지)가 이미지 그대로 저장된다는 뜻이다 — AI가 이미지를
  이해했다는 뜻이 아니다.
- **content_blocks의 heading 추정**: `section_heading`과 마찬가지로 안전한
  추정값이다. 계층을 따지지 않고 "가장 가까운 이전 제목"만 보므로, 문서
  구조가 복잡하면(예: 제목 없이 바로 본문이 시작하는 경우) `null`이거나
  기대와 다른 제목이 붙을 수 있다.
- **nav/header/footer/aside 제외는 태그 이름 기준**: 실제로 `https://playwright.dev/docs/intro`를
  관찰했을 때, 그 사이트의 우측 "On this page" 목차가 시맨틱 `<nav>`나
  `<aside>` 태그를 쓰지 않아서 목차의 링크 항목(`li`) 하나가
  `content_blocks`에 본문 제목과 별개로 한 번 더 들어간 것을 확인했다.
  이 필터는 시맨틱 태그를 실제로 쓰는 사이트에서만 제대로 동작하며,
  `<div class="nav">`처럼 클래스명만 nav인 비시맨틱 마크업까지는 못 거른다.

## 사용 시 주의

- **공개 페이지에서만** 실행한다. 로그인, 개인정보 입력, 결제, CAPTCHA가
  있는 페이지는 피한다.
- 이 도구는 기존 브라우저 프로필·쿠키·로그인 세션을 사용하지 않는
  새 브라우저 컨텍스트로 매번 실행된다.
- 자동 클릭·스크롤·폼 제출을 하지 않으므로, 로그인/개인정보 페이지를
  실수로 "관찰"해도 값을 입력하거나 제출하지는 않는다. 다만 그 페이지에
  존재하는 입력창 자체가 관찰 대상에 포함될 수는 있으므로(민감 필터는
  보장이 아니라 완화 장치), 애초에 그런 페이지에서 실행하지 않는 것이 안전하다.

## Task Discovery baseline (v0.1) — 별도 모듈

Observer가 만든 `evidence.json` 하나만 보고, AI가 "사람이 이 페이지에서
달성하려는 대표적인 상위 목적(Representative Task)"을 얼마나 잘 찾아내는지
관찰하기 위한 최소 baseline이다. **성능을 최대화하는 것이 목적이 아니라
실패 사례를 찾는 것이 목적**이며, 그래서 의도적으로 다음을 쓰지 않는다:
BM25, Embedding, Vector DB, Clustering(계층형 포함), Visual Salience Score,
VLM/스크린숏 분석, 학습 모델, Persona 시스템, Path Discovery, UX Test
Agent, Multi-agent 구조. 여러 단계로 나눈 파이프라인 대신 LLM 단일 호출
(single-pass)만 쓴다.

**Observer와의 관계**: `src/task_discovery.py`, `src/llm_client.py`,
`src/task_discovery_prompts.py`는 `src/observer.py`를 import하지 않고,
`observer.py`나 `tests/test_observer.py`는 이 작업에서 전혀 수정하지
않았다. 두 모듈은 `evidence.json` 파일을 통해서만 연결된다.

### 입력/출력

입력: `data/runs/<run_id>/evidence.json`(Observer가 만든 그대로). 이 중
Task 추론에 실제로 쓰는 필드만 골라 LLM에 넘긴다(`excluded_elements`,
`bounding_box` 등은 제외) — 무엇을 넣고 뺐는지는 판단이 아니라 필드
단위 선택이며, `trim_evidence()`가 값 자체는 하나도 바꾸지 않는다
(`src/task_discovery.py`).

출력: `data/task_candidates/<run_id>/task_candidates.json` (Human
Reference와 물리적으로 다른 디렉터리).

```json
{
  "run_id": "20260921T072013122017Z_4c1e4e43",
  "page": {"url": "...", "title": "..."},
  "method": "llm_single_pass_v0.1",
  "generated_at": "2026-09-21T12:00:00+00:00",
  "model": "gpt-4o-mini",
  "task_candidates": [
    {
      "task_id": "T-001",
      "task": "Python을 처음 배우기 위한 학습 자료를 찾는다.",
      "confidence": "high",
      "evidence_ids": ["C-0012", "C-0018", "E-0005"],
      "rationale": "초보자용 학습 자료, 튜토리얼, 강좌가 반복적으로 제시된다."
    }
  ]
}
```

`task_candidates`는 0~5개까지 허용하며, 근거가 뚜렷하지 않으면 빈 배열도
정상 결과다(억지로 채우지 않음). 각 후보의 `evidence_ids`는 실행 시점에
그 페이지의 실제 `element_id`/`content_id`와 대조 검증하며, 존재하지
않는 ID를 쓰면 그 결과 전체를 실패로 처리한다(`TaskDiscoveryError`) —
조용히 잘라내거나 고쳐서 저장하지 않는다.

### Human Reference와의 분리 (중요)

`data/human_reference/` 아래 파일은 `src/task_discovery.py`,
`src/llm_client.py`, `src/task_discovery_prompts.py` 어디에서도 읽지
않는다. `generate_task_candidates()`는 애초에 파일 경로가 아니라
메모리상의 evidence `dict`만 인자로 받으므로, 호출하는 쪽이 일부러
Human Reference 파일 내용을 섞어 넣지 않는 한 구조적으로 섞일 수 없다.
`tests/test_task_discovery.py`의
`test_pipeline_never_opens_human_reference_files`가 `builtins.open`을
가로채 실제로 열린 모든 파일 경로를 기록하는 방식으로 이를 확인한다
(문자열 비교가 아니라 실행 중 파일 접근을 직접 추적).

이 baseline은 Human Reference와 자동으로 비교/채점하지 않는다. 지금
단계는 "AI가 무엇을 만들어내는가"만 관찰하는 단계다.

### 실행

```powershell
$env:OPENAI_API_KEY = "sk-..."
python -m src.task_discovery <run_id>
```

`OPENAI_API_KEY`가 없으면 실행 초입에서 `LLMClientError`로 명확히
실패한다(조용히 넘어가거나 거짓 성공을 보고하지 않는다). `openai`
패키지는 실제 LLM 호출 시점에만 import하므로, 테스트에서 fake
`llm_call`을 주입하는 경로는 이 패키지 없이도 동작한다.

### 테스트

```powershell
python -m unittest tests.test_task_discovery -v
```

LLM 호출은 fake 함수로 대체해서 검증한다(실제 API 호출 없음). 확인하는
것: evidence.json 로딩, human_reference 미접근(구조적 검증),
schema/개수/evidence_id 검증, 저장 경로. 이 저장소에서 실제로 실행해
14개 전부 통과했고, 기존 Observer 테스트(18개)와 합쳐 `python -m
unittest discover -s tests -v` 기준 32개 전부 통과함을 확인했다(회귀
없음).

### 현재 한계 (baseline v0.1)

- 이 환경에는 `OPENAI_API_KEY`가 없어 python.org 6개 페이지에 대한 실제
  LLM 실행 결과가 아직 없다(코드 경로와 검증 로직은 fake LLM으로 전부
  확인됨). API 키가 있는 환경에서 `python -m src.task_discovery
  <run_id>`로 바로 실행 가능하다.
- Observer가 이미 알려진 한계로 갖고 있는 오류(예: 목록형 카드 heading
  오귀속, img alt 미수집 — 위 "발견한 Observer 실패 사례" 참고)를 이번
  작업에서 고치지 않았으므로, 그 오류가 담긴 evidence를 그대로 LLM에
  넘긴다. 즉 이 baseline의 결과 품질은 Observer의 현재 한계를 그대로
  물려받는다.
- 여러 페이지/여러 실행 간 Task 후보의 일관성(같은 페이지를 다시
  실행하면 비슷한 Task가 나오는지)은 검증하지 않았다.
- confidence(`high`/`medium`/`low`)는 LLM이 자체적으로 부여한 값이며,
  실제 정확도와 상관관계가 있는지는 검증되지 않았다.

## Path Executor (v0.1) — 별도 모듈

Task Discovery가 찾은 Task Candidate 하나를 목표로, Gemini가 실제 브라우저를
한 Step씩 조작하며 목표 지점까지 이동하고 그 과정을 로그로 저장하는 모듈이다
(`src/path_executor.py`). Observer/Task Discovery와는 완전히 분리돼 있고
`data/task_candidates/*.json` 파일로만 연결된다. 실행 방법, Action schema,
저장 결과, 안전 제한은 [`docs/path_executor_v0.1.md`](docs/path_executor_v0.1.md)
참고.

```powershell
python -m src.path_executor <run_id> --method constrained --task-id T-001 --headless
```
