# ARCHITECTURE — 현재 코드 기준 (2026-12-06, 운영 커밋 30f8659)

README의 [AI 에이전트 구성](../README.md#ai-에이전트-구성), [판정과 리포트 집계](../README.md#판정과-리포트-집계),
[공식 지침 연결](../README.md#공식-지침-연결bm25와-기준-번호)이 사용자 시점 설명이다. 이 문서는 모듈 계약과 데이터 흐름만 적는다.

## 흐름
```mermaid
flowchart TD
  U[URL 입력] --> WA[web_app.py Flask<br/>Jinja 화면 + /api/*]
  WA -->|SSRF 사전 검사| BS[browser_safety<br/>NetworkPolicy / 네트워크 가드 / Action Gateway]
  WA --> OB[observer.run_observer<br/>첫 viewport 요소(+in_nav, name_hint) + 문서 본문]
  OB --> UA[ui_audit<br/>axe-core + 화면 측정, 플래그 UI_AUDIT·DETAILED]
  OB -->|data/runs/id/evidence.json, screenshot.png, ui_audit.json| TD[task_discovery<br/>LLM 1회, 0~5 Task, evidence_id 검증, 메뉴 근거 우선 정렬]
  TD -->|data/task_candidates/id/task_candidates.json| TV[task_validator<br/>규칙 검사 + 성공 기준 생성]
  TV -->|data/task_specs/id/task_specs.json  Judge 전용| SEL[Task 선택<br/>rejected는 선택 불가]
  SEL -->|goal + start_url만| PE[path_executor<br/>매 Step 재관찰(요소·본문·팝업) → LLM 행동 선택<br/>click / scroll / go_back / close_popup / finish(근거 확인)]
  PE -->|data/path_runs/pid: step_NNN.png/json, step_NNN_after.png, final.png, path_result.json| OJ[outcome_judge<br/>판정: 기준 + 도착 화면 글자(마지막 화면 먼저), 인용문 코드 검증<br/>실패 원인 규칙 분류]
  OJ -->|data/judgements/pid/judgement.json| FA[step_friction_analyzer<br/>판정 반영, 종합 점수는 완료 시만]
  FA -->|data/friction_analysis/pid/friction_result.json| RV[result_view · diagnosis.build_report<br/>발견 항목, 상단 집계(report_summary)]
  RV --> GL[guidelines<br/>BM25(카드 v0.1) + 기준 번호(카드 v0.2)]
  OB -.상세 진단.-> VR[visual_review<br/>GPT 1회, 코드 검증 통과 의견만]
  GL & VR --> UI[result.html / _diagnosis_body.html / API JSON]
  LLM[(llm_client<br/>openai: OPENAI_MODEL 필수<br/>fake: llm_fake 결정적 Mock)] -.-> TD & TV & PE & OJ & FA & VR
  BS -.-> OB & PE
```

운영에서는 관찰·수행·판정이 Vercel Sandbox 안에서 같은 코드로 돌고, 결과 파일을 1회용 토큰으로 웹에 올린다(`cloud_runner`).
모듈끼리는 `data/` 아래 JSON 파일로만 연결된다.

## 모듈 계약
| 모듈 | 입력 | 출력 | 실패 조건 |
|---|---|---|---|
| `browser_safety` | URL, 브라우저 컨텍스트, 클릭 대상 요소 | 허용/차단 결정, GuardLog | 사설·loopback·link-local·메타데이터·비허용 포트·DNS 실패 → 차단. 위험 라벨은 text·aria_label·name_hint로 검사 |
| `observer` | 공개 URL | `evidence.json`(elements E-xxxx: in_nav·name_hint 포함, content_blocks C-xxxx, network_guard), screenshot | 정책 위반, 접속 실패/타임아웃, HTTP ≥400, 리다이렉트 목적지 위반 |
| `ui_audit` | 관찰 중인 페이지 | `ui_audit.json`(항목·근거 요소·위치), 휴대폰 화면(상세) | 측정 실패는 항목을 not_checked로 남기고 진단은 계속 |
| `task_discovery` | evidence | `task_candidates.json`(task, evidence_ids, rationale, model), `rank_candidates`로 메뉴 근거 앞·날짜 배너 뒤 | 스키마·근거 ID 위반 → `TaskDiscoveryError` |
| `task_validator` | task_candidates + trimmed evidence | `task_specs.json`(goal, success_criteria, validation, status) | LLM 오류 시 화면에 unvalidated 표시 |
| `path_executor` | goal, start_url (+정책) | `path_result.json`(steps: action·outcome·popup·opened_layer·finish_evidence, status, safety, final_state), Step 증거 | 시작 URL 정책 위반·접속 실패 → `PathExecutorError`; 그 외는 status로 기록 |
| `outcome_judge` | task_spec, path_result(final_state, 사실 신호) | `judgement.json`(verdict, criteria_results, failure_classification, human_review) | 기준·최종 상태 없음/응답 오류 → INDETERMINATE |
| `step_friction_analyzer` | path run + judge_verdict | `friction_result.json`(task_outcome, metric_definitions, overall.composite_status) | Step 증거 누락 → 오류 |
| `guidelines` | 발견(code·단계·요소) / 규칙 검사 항목 | 지침 카드 화면값(맞는 카드가 없으면 None) | 카드 파일 없음 → 지침 칸을 그리지 않음 |
| `visual_review` | 첫 화면 이미지(입력칸 가림) + 요소 목록 | 검증 통과 의견 / 탈락 의견과 이유 | 응답 오류 → 분석하지 못함으로 표시 |
| `llm_client` | system/user prompt + schema | dict | 키·모델 미설정, JSON 파싱 실패 → `LLMClientError` |

## 정보 분리 (검증됨: `tests/test_e2e_mock_pipeline.py`)
- Executor 프롬프트에는 성공 기준이 들어가지 않는다.
- Judge 프롬프트에는 Executor의 reason(추론)이 들어가지 않는다. Executor status/success는 판정에 쓰지 않는다
  (실패 원인 분류에서 '사실 신호'로만 사용).
- Executor의 완료 근거(finish_evidence)는 완료를 보류할지 정하는 데만 쓰고, Judge에는 넘기지 않는다.

## 기능 플래그
`DETOUR_DIAGNOSIS_UI_AUDIT`, `_DETAILED`, `_VISUAL`, `_NAV`는 환경 변수가 없으면 켜짐(`screen_privacy.flag_on`), `0`·`false`·`off`·`no`로 끈다.
`DETOUR_DIAGNOSIS_STEP_MODE`는 `shared`(기본) | `separate`. 테스트 세션은 예전 동작 기준이라 `tests/conftest.py`에서 네 플래그를 끈다.

## 아직 통합되지 않은 자산
- `knowledge_rag/`: BM25 검색 실험 폴더(WCAG·COGA·GOV.UK·KRDS corpus). 서비스는 같은 토크나이저·식을 `src/guidelines.py`에 옮겨 쓰며, 이 폴더 자체는 파이프라인에서 부르지 않는다.
- `../web_attention_mvp/`: Full/Progressive Vision 에이전트, Human Logger, 공통 JSONL 스키마. 본체와 연결 없음.
- `frontend_preview/`(React/Vite): `/api/*`를 호출하는 프리뷰. 운영 화면은 Jinja 템플릿이다.
