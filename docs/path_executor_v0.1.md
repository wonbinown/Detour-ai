# Path Executor v0.1

`src/path_executor.py`. Task Discovery가 찾은 Task Candidate 하나를 목표로,
Gemini가 실제 브라우저를 한 Step씩 조작하며 목표 지점까지 이동하고, 그 과정을
재현 가능한 로그로 저장한다.

## 목적

Task Discovery 연구를 더 진행하는 대신, "사용자가 선택한 Task를 AI Browser
Agent가 실제로 수행하고 그 Path를 재현 가능한 로그로 남기는" 최소 동작 제품
단계로 넘어가기 위한 첫 구현이다. UX Friction Score 계산, Persona, ML 학습,
DB, UI, Observer v0.2 개선은 이번 범위에 없다.

## 전체 흐름

```
URL 입력 -> Observer -> Task Discovery -> Task 선택 -> Path Executor(여기) -> 행동 로그
```

Path Executor 내부 흐름:

```
data/task_candidates/<run_id>/{constrained,open}_v0.1.json에서 Task 로드
  -> task.page.url로 브라우저 실행
  -> [반복, 최대 MAX_STEPS(8)회]
       현재 페이지 관찰(clickable elements + 최소 heading)
       -> Gemini에게 다음 행동 요청(click / finish_success / finish_failure)
       -> element_id 검증
       -> click 수행 (또는 종료)
       -> 새 페이지 관찰로 되돌아감
  -> data/path_runs/<path_run_id>/에 전체 Path 저장
```

`src/observer.py`, `src/task_discovery.py`, `src/task_discovery_open.py`,
`src/task_discovery_prompts*.py`, `data/human_reference/`는 이 모듈에서 import도,
읽기도 하지 않는다. 두 모듈은 `task_candidates/*.json` 파일을 통해서만 연결된다.

## CLI 사용법

```powershell
python -m src.path_executor <run_id> --method constrained --task-id T-001 --headless
```

- `run_id`: `data/task_candidates/<run_id>/`의 run_id (Observer/Task Discovery
  실행 시 생성된 것)
- `--method`: `constrained` 또는 `open` — 각각
  `constrained_v0.1.json`/`open_v0.1.json`에서 Task를 읽는다
- `--task-id`: 예) `T-001`
- `--headless`: 브라우저 창을 띄우지 않고 실행(생략하면 창이 보임)
- `--max-steps`: 기본값 8. 테스트/디버깅 시에만 줄여서 쓴다

예:

```powershell
python -m src.path_executor 20260921T072013122017Z_4c1e4e43 --method constrained --task-id T-001 --headless
```

## Live DOM ↔ element_id 매핑 (핵심 설계)

Observer의 `evidence.json` element_id(`E-xxxx`)는 **그 관찰 시점의 정적 JSON
ID**이지, 지금 이 브라우저 세션의 실제 DOM 노드를 가리키는 핸들이 아니다.
Path Executor는 그 ID를 재사용하지 않는다.

대신 매 Step마다:

1. 현재 페이지의 live DOM에서 `a/button/input/select/textarea`를 다시 조회한다
   (`observe_step()`, 내부적으로 `_STEP_OBSERVE_JS`).
2. 조건(보임, 비활성 아님, 로그인/개인정보 입력 아님, 이름 있음)을 통과한
   요소마다 이번 Step에서만 유효한 `E-000N`을 새로 부여하고, **같은 값을 그
   DOM 노드의 임시 속성(`data-pe-step-id`)에 직접 써넣는다.** 이 속성은 서버
   데이터나 HTML 원본을 바꾸는 것이 아니라, 이 Playwright 페이지 세션의
   메모리상 DOM에만 존재한다(다음 Step 관찰 시작 시 지우고 새로 부여).
3. Gemini가 어떤 `element_id`를 고르면, Python은 텍스트 기반 추측이 아니라
   `page.locator('[data-pe-step-id="E-0003"]')`로 그 속성을 가진 실제 DOM
   노드를 직접 찾아 클릭한다(`click_by_element_id()`).

이 방식으로 "Gemini가 고른 ID → 실제로 클릭되는 요소"가 항상 1:1로
정확히 일치함을 구조적으로 보장한다. Gemini가 이번 Step에 존재하지 않는
`element_id`를 반환하면 검증에서 걸러지고, 비슷한 요소를 임의로 찾아
클릭하지 않는다(`validate_step_decision()`).

## Gemini에게 실제로 보내는 정보

- 목표 Task 문장
- 현재 URL, 현재 page title
- 현재 페이지의 clickable_elements(위 매핑으로 만든 목록): `element_id, tag,
  role, text, aria_label, href, visible, in_viewport, bounding_box`
- 최소 content evidence: 화면에 보이는 `h1~h3` 텍스트 최대 8개(본문 전체가
  아니라 "지금 어떤 페이지에 있는지" 가늠하기 위한 참고용)
- 이전 Step 기록(이번 실행 안에서 지금까지 어떤 action/element_text/reason을
  선택했는지)

## Action schema

```json
{"action": "click", "element_id": "E-0014", "reason": "Downloads 링크가 목표와 가장 직접적으로 연결된다."}
{"action": "finish_success", "element_id": null, "reason": "Python 다운로드를 선택할 수 있는 목표 페이지에 도달했다."}
{"action": "finish_failure", "element_id": null, "reason": "현재 페이지에서 목표로 이어지는 근거 있는 경로를 찾을 수 없다."}
```

v0.1이 허용하는 action은 이 세 가지뿐이다(`type` 등 다른 action 없음). Gemini
응답은 Structured Output(JSON Schema, `STEP_DECISION_SCHEMA`)으로 요청하고,
받은 뒤에도 Python 쪽에서 다시 한 번 스키마와 `element_id` 실존 여부를
검증한다(`llm_client.call_llm_structured_json` — 기존 `call_llm_json`은 이
함수 위에 Task Discovery 전용 schema를 얹은 것으로 재구성했고, 동작은
그대로다).

## 안전 제한 (v0.1)

허용: 일반 링크 클릭, 버튼 클릭, 페이지 이동, 같은 탭 navigation.

아직 하지 않음: 로그인, 비밀번호/개인정보 입력, 결제, 구매, 게시글 등록,
계정 생성, 파일 업로드, 실제 form 제출, CAPTCHA 우회.

구체적으로:

- `type` action 자체가 없다 — Gemini가 `input`/`textarea`를 보더라도 값을
  입력하게 만들지 않는다.
- `password`/`hidden`/`email`/`tel` 타입의 `input`은 애초에 관찰 대상(클릭
  후보) 목록에서 제외한다.
- 클릭으로 새 탭/팝업이 열리면 따라가지 않고 즉시 닫아, 항상 원래 탭 하나만
  다룬다(같은 탭 navigation 원칙).
- 다운로드 Task는 실제 바이너리를 받을 필요가 없다 — 다운로드를 시작할 수
  있는 지점에 도달하면 `finish_success`로 인정할 수 있다(실제로 클릭해서
  다운로드를 트리거하지 않는다).

## 무한 루프 방지

- `MAX_STEPS = 8`. 도달하면 `status = "max_steps_exceeded"`, `success = false`.
- 같은 (URL, action, element_id)가 바로 직전 Step과 동일하면
  `status = "repeated_action_detected"`로 즉시 중단한다(로그에도 각 Step마다
  `repeated_action_detected` 플래그를 남긴다).
- Gemini 호출 자체의 오류(예: 일시적 API 오류)나 스키마/`element_id` 검증
  실패는 최대 `MAX_DECISION_RETRIES = 2`회(총 3회 시도)까지만 재시도한다.
  API 오류 재시도 사이에는 `RETRY_BACKOFF_SECONDS = 2`초 대기한다. 끝내
  유효한 결정을 못 받으면 `status = "error"`로 그 Step, 그 URL, 원본 오류를
  그대로 기록하고 중단한다 — 비슷한 요소를 임의로 골라 계속 진행하지 않는다.

## 저장 결과

```text
data/path_runs/<path_run_id>/
  path_result.json
  step_001.png
  step_002.png
  ...
  steps/
    step_001.json
    step_002.json
    ...
```

`path_result.json`(핵심 필드):

```json
{
  "path_run_id": "...",
  "source_observation_run_id": "...",
  "task_method": "constrained",
  "task_id": "T-001",
  "task": "Python 최신 버전을 다운로드한다.",
  "model": "gemini-3.1-flash-lite",
  "start_url": "https://www.python.org/",
  "status": "success",
  "success": true,
  "stop_reason": "...",
  "total_steps": 2,
  "started_at": "...",
  "finished_at": "...",
  "steps": [
    {
      "step_no": 1,
      "url": "...",
      "title": "...",
      "action": "click",
      "element_id": "E-0014",
      "element_text": "Downloads",
      "reason": "...",
      "screenshot_path": "...",
      "repeated_action_detected": false
    }
  ]
}
```

`status`는 `success | finished_failure | max_steps_exceeded |
repeated_action_detected | error` 중 하나다. `steps/step_NNN.json`에는 그
Step에서 Gemini에게 실제로 보여준 `elements`/`headings` 전체가 남는다(감사·
디버깅용, path_result.json에는 요약만 남긴다).

Friction Score는 이번 버전에 넣지 않는다 — 이후 계산할 수 있도록 raw
navigation/action 로그를 정확히 남기는 것이 v0.1의 목표다.

## 현재 한계

- 이 환경에는 `GEMINI_API_KEY`가 없어 실제 Gemini 결정을 받는 전체 성공
  경로는 검증하지 못했다. 다만 실제 python.org Home에 대해 CLI를 그대로
  실행해, 브라우저 실행·실제 페이지 관찰·live DOM element 매핑까지는 정상
  동작하고 Gemini 호출 단계에서만 명확하게 실패함을 직접 확인했다(아래
  "실제 실행 결과" 참고).
- iframe 내부는 다루지 않는다(Observer와 동일하게 메인 프레임만).
- `section_heading` 같은 세밀한 위치 추정은 하지 않는다 — v0.1의 clickable
  element 정보는 사용자 요청의 최소 필드 집합으로 의도적으로 제한했다.
- 페이지가 Step 중간에 `href="#"`류 앵커로 이동해 URL에 `#`만 붙는
  경우처럼, "같은 페이지인데 URL 문자열만 살짝 달라지는" 경계 상황은
  repeated-action 판정이 한두 Step 늦게 걸릴 수 있다(완전한 cycle 탐지는
  하지 않는다 — MAX_STEPS가 최종 안전판).
- 재현성(같은 Task를 여러 번 실행했을 때 같은 Path가 나오는지)은 확인하지
  않았다.
- Playwright/Gemini 양쪽 모두 실제 사이트마다 다른 실패 방식(느린 로딩,
  동적 콘텐츠, 예상 못한 팝업 등)을 보일 수 있는데, 이번엔 python.org
  Home 1건만 시도했다.
