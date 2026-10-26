# IMPLEMENTATION_STATUS — 2026-10-26

상태 정의: Not Started / In Progress / Implemented / Locally Tested(로컬 fixture·Mock) / E2E Verified(실제 사이트+실제 LLM) /
Research Validated(사람 데이터로 검증) / Blocked. **Implemented·Locally Tested ≠ Research Validated.**

## P0 (이번 세션)
| Task | 상태 | 변경 파일 | 추가 테스트 | 남은 문제 | 다음 행동 |
|---|---|---|---|---|---|
| P0-1 실행 환경·테스트 복구 | Locally Tested | `.venv`, requirements(-dev).txt, pytest.ini, tests/conftest.py | 마커 unit/browser/live | live 테스트 없음 | 실제 키 확보 시 live E2E 작성 |
| P0-2 브라우저 보안 | Locally Tested (+Observer Read-only 실사이트 2곳) | src/browser_safety.py, observer.py, path_executor(_prompts).py, web_app.py | test_browser_safety.py(29) | DNS rebinding, WebSocket(SECURITY.md) | egress 프록시 검토(P2) |
| P0-3 Friction 결함 수정 | Locally Tested + 실데이터 재계산 | step_friction_analyzer.py, tools/recheck_existing_runs.py | test_friction_regressions.py(8) | 지표 가중치 근거 없음(명시만 함) | P2 Finding 재설계 |
| P0-4 Task Validator·Outcome Judge·실패 분류 | Locally Tested (Mock E2E) | task_validator.py, outcome_judge.py, path_executor(final_state), web_app.py | test_task_validator_judge.py(24), test_e2e_mock_pipeline.py(2) | 판정 정확도 미측정, 분류 규칙은 휴리스틱 | 실제 실행 후 사람 검수 CSV로 일치율 측정 |
| LLM 클라이언트 정리 | Locally Tested | llm_client.py, llm_fake.py | +3 | OpenAI 실제 호출 0회 | 키·모델 설정 후 live 확인 |
| 결과·Task 화면(Jinja) | Locally Tested (UI E2E) | templates/*.html, static/style.css | test_ui_e2e.py(1) | React 프리뷰 미반영 | P3 |

## 전체 기능 현황
| 영역 | 상태 | 근거 |
|---|---|---|
| Site Observer(첫 viewport) | Locally Tested; 과거 Gemini 시기 실사용 46회 | test_observer, data/runs |
| Observer 확장(스크롤·메뉴·모달·다중 상태), Site State Graph | Not Started | P1 |
| Capability / Persona Discovery | Not Started | Persona는 "first_time_visitor" 고정 |
| Task Discovery | Locally Tested; 과거 실사용 32회(Gemini) | 프롬프트에 python.org 예시 남아 있음(P1 일반화) |
| Task Validator | Locally Tested | 성공 기준은 Judge 전용 파일 |
| Executor(텍스트 DOM, click만) | Locally Tested; 과거 실사용 19회(Gemini) | 화면 밖 요소도 보임 → P1 viewport-only 모드 |
| Executor 행동 확장(hover/scroll/back/입력) | Not Started | P1 |
| Vision / Progressive 관찰 모드 | Not Started(본체) | web_attention_mvp에만 존재, 실험 run 2회·성공 0 |
| Action Gateway / 네트워크 가드 | Locally Tested | SECURITY.md |
| Journey Logger(에이전트) | Locally Tested | path_result + steps + final_state |
| Outcome Judge | Locally Tested(Mock) | 사람 판정 대비 정확도 미측정 |
| Failure Cause Classification | Locally Tested(규칙) | 사람 분류 대비 미검증 |
| Friction Analyzer | Locally Tested(heuristic_v0.2) | validated_human_metric=false |
| UX Finding / Recommendation | Not Started | P2 |
| RAG 통합 | Not Started(BM25 독립 실험만 존재) | P2 |
| Human Journey Logger / Human-Agent 비교 | Not Started(본체) | P2. 사람 데이터 없음 |
| 실험 프레임워크(RQ3~5) | Not Started | P3 |
| 결과 UI(Jinja) | Locally Tested(UI E2E) | MOCK 배너 |
| React frontend_preview | Implemented(v0.1 필드만) | P3 |
| 실제 OpenAI 연결 준비(점검 CLI, 오류 안내, 호출 상한, 사용량 기록, run_pipeline CLI, live 테스트) | Locally Tested(가짜 SDK) | test_llm_client_live_ready, test_run_pipeline |
| 실제 OpenAI 경로 E2E | **Blocked → 키만 넣으면 실행 가능** | 사용자가 API 구매 완료(2026-10-26). `.env`에 키·모델 입력 후 `--check` → live 테스트 |

## 다음 세션 시작점
1. `.env`에 `OPENAI_API_KEY` 입력 → `python -m src.llm_client --check`로 모델 선택 → `OPENAI_MODEL` 입력 →
   `python -m src.run_pipeline https://www.python.org/` 또는 `DETOUR_LIVE=1 pytest -m live -s`. 결과를 TEST_REPORT에 Live Verified로 기록.
2. P1: Executor viewport-only 관찰 모드 + scroll/back 행동(관찰 조건 통제의 출발점) → `web_attention_mvp`의 Progressive 이미지 처리 이식.
3. P1: Observer 다중 상태(스크롤·메뉴 hover) + Task Discovery 프롬프트 사이트 중립화.
4. P2: 공통 Journey 스키마(사람·에이전트) — 사람 데이터 없이 구현·테스트까지, 연구 검증은 대기.
