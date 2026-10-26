# Frontend/Backend 개발 가이드

새로 이 프로젝트를 받은 개발자가 "서버가 왜 두 개인지", "어느 주소로 들어가야 하는지",
"Gemini API Key는 어디서 읽는지", "Task Discovery가 실패하면 뭐부터 봐야 하는지"를
빠르게 파악하기 위한 문서다. 실제 장애를 겪으며 확인한 내용만 적었다.

## 1. 개발 중에는 서버가 두 개 떠 있다

```
User
 ↓
React/Vite frontend   http://localhost:5173  (Vite가 포트를 자동으로 잡아줌)
 ↓  fetch("/api/analyze"), fetch("/api/run-task")
Flask JSON API         http://127.0.0.1:5000
 ↓
Observer  →  Task Discovery  →  Gemini
 ↓
Task Candidates 반환
 ↓
(사용자가 Task 하나 선택)
 ↓
Path Executor  →  Step Friction Analyzer
 ↓
Flask JSON response
 ↓
React 결과 화면 (Screenshot + UX 지표)
```

개발 단계에서 두 서버로 나눠 놓은 이유는 역할이 다르기 때문이다.

| | 담당 |
|---|---|
| **Frontend** (`frontend_preview/`, React + Vite) | 화면 표시, 사용자 입력, 결과 렌더링 |
| **Backend** (프로젝트 루트, Flask) | 브라우저 자동화(Observer/Path Executor), Gemini 호출, 분석, 결과 파일 저장, `/api/*` 제공 |

Frontend는 Observer나 Gemini를 직접 실행하지 않는다. `frontend_preview/src/api.js`가
Flask의 JSON API(`POST /api/analyze`, `POST /api/run-task`)를 호출할 뿐이다.

## 2. 실행 방법 (터미널 2개 필요)

### 터미널 1 — Backend (Flask)

```powershell
cd C:\DetourAI\prjprd
.\.venv\Scripts\Activate.ps1
python -m src.web_app
```

기본 주소: `http://127.0.0.1:5000` (`src/web_app.py`의 `main()`에 포트 5000이 고정돼 있다).
이 터미널은 작업하는 동안 계속 켜둔다.

시작 로그에 다음 줄이 뜨는지 확인한다 — Gemini 호출이 되는지 여부를 가장 먼저 알려준다.

```
INFO in web_app: GEMINI_API_KEY loaded: True
```

`False`가 뜨면 Gemini를 쓰는 모든 요청(`Task Discovery`, `Path Executor`, `Step Friction Analyzer`)이
바로 실패한다. Observer 단계(순수 페이지 관찰)는 API Key 없이도 동작한다.

### 터미널 2 — Frontend (Vite)

```powershell
cd C:\DetourAI\prjprd\frontend_preview
npm run dev
```

Vite가 출력하는 주소를 쓴다. 기본값은 `http://localhost:5173`이지만, 그 포트가 이미
사용 중이면 Vite가 5174, 5175... 순서로 알아서 다른 포트를 골라 쓴다(직접 여러 번
확인함 — 매번 5173이 나온다고 가정하지 말고 터미널에 실제로 찍힌 주소를 봐야 한다).

**개발 중 새 UI를 보려면 반드시 이 Vite 주소로 접속해야 한다.**

## 3. localhost:5000에서 옛날 화면이 보이는 이유

`http://127.0.0.1:5000/`을 브라우저로 직접 열면, `templates/index.html` 기반의
예전 Jinja2 UI가 그대로 뜬다. 이건 버그도 아니고 frontend_preview가 삭제되거나
롤백된 것도 아니다 — `src/web_app.py`에 예전 HTML 라우트(`GET /`, `POST /analyze`,
`POST /run-task`)와 새 JSON API 라우트(`POST /api/analyze`, `POST /api/run-task`)가
**둘 다** 남아 있기 때문이다. 새 frontend_preview를 만들 때 기존 E2E를 깨지 않으려고
일부러 예전 라우트를 그대로 두고 새 라우트를 추가하는 방식으로 작업했다.

정리하면:

- `localhost:5000/` 을 직접 열면 → 예전 Jinja2 UI (레거시, 유지 목적)
- `localhost:5000/api/analyze`, `/api/run-task` → 새 frontend_preview가 호출하는 JSON API
- `localhost:5173`(또는 Vite가 잡은 다른 포트) → 새 React UI, **개발 중 실제로 써야 하는 주소**

5000번에서 옛날 화면이 보인다고 새 프론트를 되돌리거나 삭제하지 않는다.

## 4. Gemini API Key는 어디서 읽는가

`src/llm_client.py` 맨 위에서 `python-dotenv`의 `load_dotenv()`를 한 번 호출해서,
프로젝트 루트의 `.env` 파일을 `os.environ`에 채워 넣는다.

```python
load_dotenv(dotenv_path=Path(__file__).resolve().parents[1] / ".env", override=False)
```

- `override=False`라서 OS 환경변수(`$env:GEMINI_API_KEY = "..."` 등)가 이미 설정돼
  있으면 그 값이 우선한다. `.env`는 "환경변수가 없을 때만" 채워주는 fallback이다.
- `task_discovery.py` / `task_discovery_open.py` / `path_executor.py` /
  `step_friction_analyzer.py` / `web_app.py`가 전부 `llm_client.py`를 import하므로,
  이 한 곳만 고쳐도 Gemini를 쓰는 모든 실행 경로(웹 UI든 CLI든)에 동일하게 적용된다.
- `.env` 파일이 없어도 예외를 던지지 않는다(조용히 넘어감) — CI 환경처럼 OS 환경변수로만
  키를 주는 경우를 그대로 지원하기 위해서다.

설정 방법:

```powershell
cd C:\DetourAI\prjprd
Copy-Item .env.example .env
notepad .env
```

```
GEMINI_API_KEY=<실제 키>
GEMINI_MODEL=gemini-3.1-flash-lite
```

`.env`는 `.gitignore`에 등록돼 있어 커밋되지 않는다. 실제 키를 `.env.example`이나
코드, 이 문서 어디에도 적지 않는다. 로그에도 키 값 자체는 절대 출력하지 않고,
`GEMINI_API_KEY loaded: True/False`처럼 존재 여부만 남긴다.

## 5. 실제로 겪었던 문제 (사례 기록)

### 증상

새 frontend에서 URL을 분석하면 다음 에러가 떴다.

```
Task 발견(Task Discovery) — 대표 Task를 찾지 못했습니다.
```

### 처음 의심했던 것들과 검증 결과

| 의심 | 검증 방법 | 결과 |
|---|---|---|
| Observer가 실패했다 | 실제 run의 `data/runs/<run_id>/evidence.json` 확인 | 정상 (예: elements 46개, content_blocks 36개, excluded_elements 117개) |
| Evidence가 부족하다 | 위와 동일 | 정상 |
| Task Discovery 알고리즘 자체 문제 | `task_discovery.run_for_run_id(project_root, run_id)`를 파이썬에서 직접 호출 | 정상 — Task 후보가 정상 생성됨 |
| Gemini가 응답을 안 준다 | 위 직접 호출 결과 확인 | 정상 |

즉 **Observer, Task Discovery 로직, Gemini 호출 자체는 전부 정상이었다.** 문제는
Web UI(Flask)를 거칠 때만 재현됐다.

### 실제 원인 (1차): 터미널마다 다른 환경변수

`$env:GEMINI_API_KEY = "..."`는 **그 PowerShell 세션에만** 적용되는 값이다. 새
터미널을 열거나 그 터미널을 닫고 Flask를 다시 실행하면, 새 Flask 프로세스는 키를
전혀 못 본다.

```
터미널 A: $env:GEMINI_API_KEY 설정 → 여기서 직접 실행하면 성공
터미널 A 종료
터미널 B(새로 열림): 환경변수 없음 → 여기서 python -m src.web_app 실행하면 실패
```

frontend/backend를 분리한 구조 자체가 원인이 아니라, **Flask 프로세스가 실행된
터미널에 API Key가 없었던 것**이 원인이었다. 프론트를 거치지 않고 `/api/analyze`를
직접 호출해도(`curl`/`Invoke-RestMethod`) 동일하게 실패하는 것으로 이를 확인했다 —
이 확인 방법 자체가 "Frontend 연결 문제 vs Backend/환경 문제"를 가르는 핵심이었다.

이 문제는 [4장]에서 설명한 `.env` 자동 로딩으로 해결했다.

### 실제 원인 (2차): .env에 잘못된 값이 들어감

`.env` 로딩 자체는 정상 동작했지만(`GEMINI_API_KEY loaded: True`), Gemini가 여전히
401 인증 오류를 반환했다.

```
google.genai._gaos.lib.compat_errors.AuthenticationError: Error code: 401
"Request had invalid authentication credentials. Expected OAuth 2 access token..."
"reason": "ACCESS_TOKEN_TYPE_UNSUPPORTED"
```

키 값은 노출하지 않고 형태만 확인한 결과, `.env`에 저장된 값이 일반적인 Gemini API
키 형식(`AIzaSy...`로 시작, 39자)과 달랐다. `.env`를 수정하는 과정에서 원래 성공했던
키가 아닌 다른 값이 들어간 것으로 보였다. `.env`에 올바른 키를 다시 넣은 뒤 문제가
해결됐다 — 이후 `/api/analyze`, `/api/run-task`를 직접 호출해 실제 Task 후보와
Path/Friction 결과가 정상 반환되는 것을 확인했고, 실제 브라우저(Vite 화면)에서도
URL 입력부터 결과 화면(스크린숏 포함)까지 끝까지 성공하는 것을 확인했다.

## 6. Task Discovery(또는 다른 단계)가 다시 실패하면: 진단 순서

코드를 먼저 고치지 말고 아래 순서로 좁혀 나간다.

```
1. URL이 올바른가
        ↓
2. data/runs/<run_id>/ 가 생성됐는가 (Observer 성공 여부)
        ↓
3. evidence.json의 elements/content_blocks 개수가 0이 아닌가
        ↓
4. Task Discovery를 파이썬에서 직접 호출해본다
   python -c "from pathlib import Path; from src import task_discovery;
   print(task_discovery.run_for_run_id(Path(r'C:\DetourAI\prjprd'), '<run_id>'))"
        ↓
5. data/task_candidates/<run_id>/task_candidates.json 이 생성됐는가
        ↓
6. Flask 시작 로그의 "GEMINI_API_KEY loaded: True/False" 확인
        ↓
7. Flask를 거치지 않고 curl/Invoke-RestMethod로 /api/analyze 직접 호출
        ↓
8. 그래도 안 되면 Frontend(Network 탭)에서 실제 요청/응답 확인
```

**4번(직접 호출)이 성공하는데 6~7번(Flask 경유)이 실패한다면, Task Discovery 핵심
로직 문제가 아니라 Flask가 실행된 환경/프로세스 문제다.** 이 경우 `task_discovery.py`
내부를 고치러 가면 안 된다.

Flask의 `/api/analyze` 응답에는 실패 시 `error_type` 필드가 들어 있어(예:
`llm_client_error`, `task_discovery_failed`, `unexpected_error`), 브라우저 Network
탭의 응답 본문만 봐도 어느 종류의 실패인지 바로 구분할 수 있다.

## 7. 절대 하지 말아야 할 것

- 에러가 난다고 frontend를 예전 버전(Jinja/구버전 frontend_preview)으로 되돌리지 않는다.
- `git restore` / `git reset` / `git checkout`을 첫 번째 해결책으로 쓰지 않는다.
- Observer 성공 여부(`evidence.json`)를 먼저 확인하기 전에 Observer 코드를 고치지 않는다.
- Task Discovery를 직접 호출해서 성공했다면, Task Discovery 로직은 건드리지 않는다.
- API Key를 코드나 문서에 하드코딩하지 않는다.
- API Key 값을 로그·에러 메시지에 출력하지 않는다. 확인은 항상 "있음/없음"(bool)까지만.
- `localhost:5000`(레거시 Jinja UI + API)과 `localhost:5173`(새 React UI)을 혼동하지 않는다 —
  새 화면을 확인할 땐 항상 Vite가 출력한 주소를 쓴다.

## 8. 현재 확인된 상태 (2026-09-22 기준)

아래는 이 문서를 작성하며 직접 재현/확인한 내용이다. 이후 코드가 바뀌면 이 표보다
실제 실행 결과를 우선한다.

| 항목 | 상태 | 확인 방법 |
|---|---|---|
| `.env` 자동 로딩 | 정상 | OS 환경변수 없는 프로세스에서 `.env` 값이 `os.environ`에 채워지는 것 확인 |
| Gemini API Key | 정상 | `/api/analyze`, `/api/run-task` 실제 호출이 200으로 성공 |
| Observer | 정상 | 실제 URL(`python.org`)에 대해 evidence 생성 확인 |
| Task Discovery | 정상 | 실제 Task 후보 4개 생성 확인 |
| Path Executor | 정상 | 실제 2-step 이동, 실제 스크린숏 파일 생성 확인 |
| Step Friction Analyzer | 정상 | 실제 5개 지표 점수 산출 확인 |
| Flask Backend (`/api/analyze`, `/api/run-task`) | 정상 | HTTP 200 + 올바른 JSON 구조 확인 |
| frontend_preview (Vite, React) | 정상 | 실제 브라우저에서 URL 입력 → Task 선택 → 결과 화면(스크린숏 포함) 렌더링까지 확인 |
