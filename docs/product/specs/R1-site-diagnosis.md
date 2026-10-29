# R1 — 사이트 진단 MVP (B-01, B-02, B-03, B-06, B-07)

## 문제
- 주 사용자는 "우리 사이트에서 사용자가 핵심 목적을 이룰 수 있는지"(J1)를 알고 싶다. [가설]
- 지금 서비스는 과제 1개만 수행하고, 그동안 화면이 1~2분 멈춘다. 결과를 사이트 단위로 모아 주지 않는다. [확인: 2026-10-29 사용자 피드백 "기능 딱 한 개", "페이지 이동도 없다"]
- 판정을 사람이 확인할 방법이 없어 품질 지표(판정 일치율)를 잴 수 없다. [확인]

## 범위
하는 것
- 새 진단: 주소 → 과제 후보 검토(켜기/끄기, 문장 수정, 직접 추가) → 진단 시작
- 백그라운드 실행: 켠 과제를 차례로 수행한다(동시에 1개, 최대 5개). 진행 화면은 주기적으로 상태를 받아 갱신한다.
- 사이트 리포트: 결론 한 줄, 과제 성공 n/m(이동 불필요는 따로 셈), 먼저 볼 문제 3개, 과제 목록 → 과제 상세(기존 결과 화면)
- 홈: 최근 진단 목록. 기존 "분석 기록"은 과제 단위 기록으로 남긴다.
- 사람 검수: 과제 상세에서 판정 "맞음/틀림/판단 보류"(틀림·보류는 이유 한 줄, 선택) → `judgement.json`의 `human_review`에 저장 → 리포트에 검수 수 표시. 검수자 동의를 "사용자 검증"으로 표시하지 않는다(D-020)
- 과제 발견 개선: 시작 화면에서 이미 달성되는 과제는 후보에서 표시(이동 불필요 예상)하고 기본으로 끈다

하지 않는 것
- 동시 여러 진단, 사용자 계정, 공유 링크, 지난 진단과의 비교(R2), 배포(R3)

## 사용자 흐름
`SERVICE_MAP.md` 3절 "첫 진단", "문제 확인", "판정 검수".

## 수용 기준
| ID | 기준 | 자동 테스트 |
|---|---|---|
| AC-1 | 진단 시작 직후 진행 화면으로 이동하고, 요청은 1초 안에 응답한다 | `test_diagnosis_flow::test_start_is_queued_and_returns_before_work`, `test_diagnosis_e2e`(5초 안에 진단 화면) |
| AC-2 | 진행 화면에서 과제마다 대기/수행 중/완료/실패가 보이고, 새로고침해도 이어서 보인다 | `test_diagnosis_e2e`(진행 중 새로고침) |
| AC-3 | 수행 중인 과제의 최근 단계 화면이 진행 화면에 보인다(실제 저장된 스크린샷) | `test_diagnosis_flow::test_live_progress_and_phase_are_saved`, `test_diagnosis_e2e`, 실제 진단 `docs/test_artifacts/live/03_progress.png` |
| AC-4 | 모든 과제가 끝나면 같은 주소가 사이트 리포트가 되고, 과제 성공 수는 독립 판정 SUCCESS + 이동 필요만 센다 | `test_diagnosis_flow::ReportTest::test_success_count_rules` |
| AC-5 | 리포트의 "먼저 볼 문제"는 과제들의 발견 항목에서 측정 > 추정 > 평가 방법 순으로 고르고, 누르면 해당 과제 상세로 간다 | `test_diagnosis_flow::ReportTest::test_top_issues_order_measured_first`, `test_diagnosis_e2e`(문제 → 과제 상세 #findings) |
| AC-6 | 과제 후보를 끄면 실행하지 않고, 문장을 고치면 고친 문장으로 실행·판정한다(성공 기준은 고친 문장으로 다시 만든다) | `test_diagnosis_flow::test_off_tasks_not_run_and_edited_goal_is_revalidated`, `test_user_task_rejected_by_validator_is_not_run` |
| AC-7 | 과제 하나가 실패·오류여도 나머지 과제는 계속 수행하고, 리포트에 그 과제의 상태가 보인다 | `test_diagnosis_flow::test_one_task_error_does_not_stop_others` |
| AC-8 | 서버가 진단 중에 재시작되면 그 진단은 "중단됨"으로 보이고, 완료된 과제 결과는 남는다 | `test_diagnosis_flow::test_interrupted_on_restart_keeps_finished_results`(이어서 수행 포함) |
| AC-9 | 판정 맞음/틀림/판단 보류를 누르면 저장되고, 리포트에 "검수 n/m"이 보인다. 원본 판정은 바뀌지 않는다 | `test_diagnosis_flow::ReportTest::test_human_review_is_separate_and_counted`, `test_diagnosis_e2e` |
| AC-10 | 진단 1회의 LLM 호출 수에 상한이 있고(기본 120회), 넘으면 남은 과제를 "비용 상한으로 건너뜀"으로 표시한다 | `test_diagnosis_flow::test_budget_skips_remaining_tasks` |
| AC-11 | 시작 화면에서 이미 달성될 것으로 보이는 후보는 표시되고 기본으로 꺼진다 | `test_diagnosis_flow::test_prepare_defaults_rejected_and_met_on_start_off`, 실제 진단(python.org T-001 기본 꺼짐) |
| AC-12 | 1280px·375px에서 가로 넘침 없음, JS 오류 없음, 내부 용어 노출 없음 | `test_diagnosis_e2e`(375px), `tools/qa_service.py`(진단·과제 상세 대조) |

## 실패·빈 상태
| 상태 | 사용자가 보는 것 | 다음 행동 |
|---|---|---|
| 금지 주소 | 공개 주소만 가능하다는 안내 | 주소 수정 |
| 사이트 접속 실패 | 접속하지 못했다, 사이트가 자동 접속을 막았을 수 있다 | 다른 주소 |
| 과제 후보 0개 | 첫 화면에서 과제를 찾지 못했다 | 직접 과제 추가 또는 다른 시작 주소 |
| 모든 과제 꺼짐 | 진단 시작 버튼 비활성 + 이유 | 과제 켜기 |
| LLM 오류(키·잔액·속도 제한) | 무엇이 문제인지(기존 오류 안내 문구) | 설정 확인 후 재시도 |

## 데이터·API
- 새 파일: `data/diagnoses/<diagnosis_id>/diagnosis.json` — 주소, 관찰 run_id, 과제 목록(켜짐/문장/상태/path_run_id), 상태, 시각, LLM 호출 수.
- 기존 파일은 그대로 쓴다: `data/runs`, `task_candidates`, `task_specs`, `path_runs`, `judgements`, `friction_analysis`. 원본 수정 금지(검수는 `human_review` 필드만 갱신).
- 실행: 웹 앱 프로세스 안의 작업 스레드 1개가 대기열을 처리한다(R1). 다중 프로세스·외부 큐는 R3.
- 경로: `GET /` 홈, `GET /new`, `POST /diagnoses`, `GET /d/<id>`(진행/리포트), `GET /api/diagnoses/<id>`(상태 JSON), `GET /d/<id>/t/<task_id>`(과제 상세), `POST /d/<id>/t/<task_id>/review`.

## 지표
첫 진단 완료율, 진단 1회 소요·비용, 판정 불가율, 판정 일치율(검수 데이터가 쌓이면).

## 위험
| 위험 | 대응 |
|---|---|
| 과제 5개 순차 수행이 5~10분 걸림 | 진행 화면에서 과제별로 결과를 먼저 보여 줌. 소요 시간 실측 후 동시 수행 검토(R2) |
| 비용 증가 | 진단당 호출 상한(AC-10), 사용량 기록은 기존 장부 사용 |
| 사용자가 고친 과제 문장이 정답 경로를 유출 | 고친 문장에도 Validator 규칙 적용(유출 경고) |
| 스레드 실행 중 서버 종료 | AC-8 |

## 결정
D-019(제품 계획 체계), 신규 D-020(진단 실행 방식: 프로세스 내 단일 작업 스레드)은 구현 시작 전에 기록한다.

## 구현 결과 (2026-10-29)
- 코드: `src/diagnosis.py`(저장소·작업 스레드·과제 검토 반영·검수·리포트 집계), `src/diagnosis_view.py`(화면 값),
  `templates/home.html`·`diagnosis.html`·`_diagnosis_body.html`·`diagnosis_task.html`·`about.html`, `static/diagnosis.css`·`diagnosis.js`,
  `src/path_executor.py`(`on_step` 알림), `src/task_validator.py`(직접 쓴 과제, 시작 화면 충족 예측), `src/task_discovery_prompts.py`(사이트 중립·규칙 5·6).
- 사람 검수는 정의서의 `judgement.json human_review` 대신 `data/human_reviews/<path_run_id>.json`에 저장한다(원본 판정 파일 불변, D-021).
- 실제 진단 1회(python.org, gpt-6-luna): 후보 3개 중 1개를 시작 화면 충족 예상으로 기본 끔, 2개 수행 → 2개 도달. LLM 20회, 입력 23.5만·출력 0.4만 토큰, 소요 1분 3초(수행).
