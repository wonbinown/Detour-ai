# ARCHITECTURE — 현재 코드 기준 (2026-10-26, P0 완료 시점)

## 흐름
```mermaid
flowchart TD
  U[URL 입력] --> WA[web_app.py Flask<br/>Jinja 화면 + /api/*]
  WA -->|SSRF 사전 검사| BS[browser_safety<br/>NetworkPolicy / 네트워크 가드 / Action Gateway]
  WA --> OB[observer.run_observer<br/>Chromium, 첫 viewport 요소 + 문서 본문]
  OB -->|data/runs/id/evidence.json, screenshot.png| TD[task_discovery<br/>LLM 1회, 0~5 Task, evidence_id 검증]
  TD -->|data/task_candidates/id/task_candidates.json| TV[task_validator<br/>규칙 검사 + 성공 기준 생성]
  TV -->|data/task_specs/id/task_specs.json  Judge 전용| SEL[Task 선택<br/>rejected는 선택 불가]
  SEL -->|goal + start_url만| PE[path_executor<br/>매 Step DOM 재관찰 → LLM click/finish<br/>Gateway, 최종 URL 검사, 시간 예산, final_state]
  PE -->|data/path_runs/pid: step_NNN.png/json, final.png, path_result.json| OJ[outcome_judge<br/>판정: goal+기준+최종 화면, 인용문 코드 검증<br/>실패 원인 규칙 분류]
  OJ -->|data/judgements/pid/judgement.json| FA[step_friction_analyzer v0.2<br/>판정 반영, 종합 점수는 완료 시만]
  FA -->|data/friction_analysis/pid/friction_result.json| UI[result.html / API JSON]
  LLM[(llm_client<br/>openai: OPENAI_MODEL 필수<br/>fake: llm_fake 결정적 Mock)] -.-> TD & TV & PE & OJ & FA
  BS -.-> OB & PE
```

## 모듈 계약
| 모듈 | 입력 | 출력 | 실패 조건 |
|---|---|---|---|
| `browser_safety` | URL, 브라우저 컨텍스트, 클릭 대상 요소 | 허용/차단 결정, GuardLog | 사설·loopback·link-local·메타데이터·비허용 포트·DNS 실패 → 차단 |
| `observer` | 공개 URL | `evidence.json`(elements E-xxxx, content_blocks C-xxxx, network_guard), screenshot | 정책 위반, 접속 실패/타임아웃, HTTP ≥400, 리다이렉트 목적지 위반 → `ObserverError` |
| `task_discovery` | evidence | `task_candidates.json`(task, evidence_ids, rationale, model) | 스키마·근거 ID 위반 → `TaskDiscoveryError` |
| `task_validator` | task_candidates + trimmed evidence | `task_specs.json`(goal, success_criteria, validation, status) | LLM 오류 시 화면에 unvalidated 표시 |
| `path_executor` | goal, start_url (+정책) | `path_result.json`(steps, status, safety, final_state), Step 증거 | 시작 URL 정책 위반·접속 실패 → `PathExecutorError`; 그 외는 status로 기록 |
| `outcome_judge` | task_spec, path_result(final_state, 사실 신호) | `judgement.json`(verdict, criteria_results, failure_classification, human_review) | 기준·최종 상태 없음/응답 오류 → INDETERMINATE |
| `step_friction_analyzer` | path run + judge_verdict | `friction_result.json`(task_outcome, metric_definitions, overall.composite_status) | Step 증거 누락 → 오류 |
| `llm_client` | system/user prompt + schema | dict | 키·모델 미설정, JSON 파싱 실패 → `LLMClientError` |

## 정보 분리 (검증됨: `tests/test_e2e_mock_pipeline.py`)
- Executor 프롬프트에는 성공 기준이 들어가지 않는다.
- Judge 프롬프트에는 Executor의 reason(추론)이 들어가지 않는다. Executor status/success는 판정에 쓰지 않는다
  (실패 원인 분류에서 '사실 신호'로만 사용).

## 아직 통합되지 않은 자산
- `knowledge_rag/`: BM25 검색 실험(WCAG·COGA·GOV.UK·KRDS corpus zip). 파이프라인과 연결 없음.
- `../web_attention_mvp/`: Full/Progressive Vision 에이전트, Human Logger, 공통 JSONL 스키마. 본체와 연결 없음.
- `frontend_preview/`(React/Vite): `/api/*`를 호출하는 프리뷰. v0.2 응답 필드(judgement 등)는 아직 화면에 반영 안 됨.
