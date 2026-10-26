# TEST_REPORT — 2026-10-26 (P0 완료 시점)

환경: Windows 11, Python 3.11.9, `prjprd/.venv`, Playwright 1.63.0(Chromium 1243), Flask 3.1.3, openai 3.22.1, pytest 9.1.1.
명령: `.venv\Scripts\python -m pytest -q` → **220 passed, 1 skipped(live), 19 subtests passed (약 2분 50초)**. live 테스트 1개는 DETOUR_LIVE=1 + 키·모델이 있을 때만 실행.

## 분류별
| 분류 | 개수 | 내용 |
|---|---|---|
| unit (`-m unit`) | 134 | 순수 로직, fake LLM 주입, 임시 디렉터리 |
| browser (`-m browser`) | 72 | 로컬 fixture를 실제 Chromium으로 연다(외부 네트워크 없음). Mock E2E·UI E2E 포함 |
| live (`-m live`) | 1 | test_live_e2e.py — 실제 OpenAI + python.org. 키 입력 후 실행 예정 |

## 파일별
| 파일 | 개수 | 검증 대상 | 상태 |
|---|---|---|---|
| test_observer.py | 18 | 관찰·민감 요소 제외·저장 | 기존, 통과 |
| test_path_executor.py | 22 | 실행 루프·반복·팝업·SPA·순환 | 기존, 통과 |
| test_step_friction_analyzer.py | 22 | 지표 계산 | 기존. 기대값 1건 변경(아래) |
| test_task_discovery*.py | 29 | Discovery·비교 실험 | 기존, 통과 |
| test_llm_client_openai.py | 14 | SDK 호출 형태, 키·모델 필수, fake provider | 기존 11 + 신규 3 |
| test_web_app.py | 37 | 라우팅·렌더링·API 형태 | 기존(flask 설치로 처음 재현). 기대값 1건 변경 |
| **test_browser_safety.py** | 29 | SSRF 정책, Gateway, 리다이렉트·서브리소스·POST·로그인 클릭 실제 브라우저 재현, 웹 앱 사전 거절 | 신규 |
| **test_friction_regressions.py** | 8 | 감사에서 발견한 실제 결함 재현(실패 실행 '도달' 요약, 실패 실행 종합 점수, 같은 URL 되돌아감, 정책 차단 감점) | 신규 |
| **test_task_validator_judge.py** | 24 | Validator 규칙, Judge(인용 검증·강등·BLOCKED·Executor 추론 배제), 실패 분류, 사람 검수 CSV | 신규 |
| **test_e2e_mock_pipeline.py** | 2 | **Mock E2E**: 실제 Chromium + fixture 사이트 + fake LLM으로 `/api/analyze`→`/api/run-task` 전체. 성공·실패 경로, 정보 분리, 산출물, rejected 실행 차단 | 신규 |
| **test_ui_e2e.py** | 1 | **UI E2E**: Flask 서버 + Chromium이 첫 화면→URL 입력→Task 선택→결과(실패·성공)→금지 URL 거절까지 클릭으로 진행, 스크린샷 저장 | 신규 |

## 바꾼 기존 테스트와 이유
| 테스트 | 변경 | 이유 |
|---|---|---|
| navigation effort messy 경로 | backtracking 2→1, score 54→66 | v0.1은 같은 URL 체류를 되돌아감으로 이중 계산(결함). 새 정의: 다른 페이지를 거쳐 이전 URL로 돌아온 경우만 |
| scoring_version | heuristic_v0.1→v0.2 | 지표 정의 변경 |
| compute_overall 직접 호출 2곳 | `task_completed=True` 인자 추가 | 완료되지 않은 실행의 종합 점수 산출 금지 규칙 |
| LLM client 기본 모델 | `DEFAULT_MODEL` → 명시 모델 "test-model" | 실제로 확인된 적 없는 기본 모델명 제거, OPENAI_MODEL 필수 |
| API 응답 필드 형태 | Discovery 필드 보존 + `validation`/`selectable` 추가 허용, success_criteria 비노출 확인 | Task Validator 결과 추가 |
| test_web_app setUp | Validator·Judge 헬퍼를 가짜로 대체 | 라우팅 테스트를 실제 LLM 없이 유지(실제 연결은 Mock E2E에서 검증) |
| 브라우저 테스트(observer/executor) | conftest가 loopback 허용 정책 주입 | 운영 기본 정책은 127.0.0.1을 거부하므로. 운영 기본값은 바꾸지 않음 |

## 자동 실행 중 발견·수정한 결함
| 결함 | 발견 경로 | 수정 |
|---|---|---|
| 리다이렉트 홉이 route 가드를 우회 | 실험 스크립트(Playwright 동작 확인) | 체인 사전 검증 |
| 최종 화면 수집 JS의 정규식 이스케이프 오류(실패 시 Judge가 INDETERMINATE) | Mock E2E | 수정 + E2E로 회귀 고정 |
| 네트워크 실패가 '보안 차단'으로 집계 | 실제 사이트 확인 | fetch_failures로 분리 |
| `0.0.0.0` 차단 사유 오기재 | 단위 테스트 | 판정 순서 수정 |

## 실제 데이터 재계산 (LLM 없음)
`docs/test_artifacts/real_data_recheck.md`: 9월 실제 실행 15건. 실패 3건 중 2건의 '완료 지점에 도달' 요약 → 0건,
실패 실행 종합 friction [36, 44, 20] → 산출 안 함, 되돌아감 오계산 4건 → 0건.

## 자동 저장 산출물
- UI 화면: `docs/test_artifacts/ui/01_index.png` ~ `05_unsafe_url_rejected.png` (MOCK 배너 포함 — fake LLM 결과)

## 검증하지 못한 것
- **실제 LLM(OpenAI)로 전체 파이프라인 실행: 0회.** 이 PC에 OPENAI_API_KEY·OPENAI_MODEL 없음(`.env`에는 GEMINI 키만 존재).
- 실제 사이트 Executor 실행(LLM 필요) — Observer만 python.org·naver.com에서 Read-only로 확인.
- React `frontend_preview`(node 빌드 미실행, v0.2 필드 미반영).
- Judge 판정의 정확도(사람 판정과의 일치율) — 사람 검수 데이터 없음.

## 추가(키 연결 준비)
| 파일 | 개수 | 내용 |
|---|---|---|
| test_llm_client_live_ready.py | 10 | 가짜 SDK: 401/404/429 오류 안내, 호출 상한, 사용량 기록(키·프롬프트 미기록), --check 경로, 멀티모달 |
| test_run_pipeline.py | 4 | run_pipeline CLI를 fake+fixture로 끝까지, Task 지정·거절, preflight, 금지 URL |
| test_live_e2e.py | 1 | Live(기본 skip) |
