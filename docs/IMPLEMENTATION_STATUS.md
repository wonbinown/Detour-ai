# IMPLEMENTATION_STATUS — 2026-10-29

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
| UX Finding / Recommendation | 부분: 발견마다 증거 단계·관련 지침·적용 근거·부족한 증거·개선 제안 표시(D-043). LLM 권고 생성 없음 | P2 |
| RAG 통합 | Locally Tested — 최소 통합(카드 10개, BM25, 적용 범위·증거 대조, 억지 연결 금지, D-043). 카드 사람 검토 전 | P2 |
| Human Journey Logger / Human-Agent 비교 | Not Started(본체) | P2. 사람 데이터 없음 |
| 실험 프레임워크(RQ3~5) | Not Started | P3 |
| 결과 UI(Jinja) | **E2E Verified** — v3 디자인 통합, 결과→근거→경로→발견→개선 순서, 분석 기록(/runs) | UI E2E + `tools/qa_service.py`(실제 서버·실제 기록 23건) + 독립 검토 2회(D-012~D-015) |
| React frontend_preview | Implemented(v0.1 필드만) | P3 |
| 실제 OpenAI 연결 준비(점검 CLI, 오류 안내, 호출 상한, 사용량 기록, run_pipeline CLI, live 테스트) | Locally Tested(가짜 SDK) | test_llm_client_live_ready, test_run_pipeline |
| 실제 OpenAI 경로 E2E | **E2E Verified (Live), 4회** | gpt-6-luna. python.org(2클릭 SUCCESS), news.naver.com(SUCCESS), stock.naver.com 2회(시작 화면에서 이미 목표 → '이동 불필요'). 누적 LLM 호출 48회(실패 3), 토큰 입력 22.4만·출력 0.95만(약 $0.03). 판정 정확도는 사람 검수 전 |

## 2026-10-29 변경 (요구사항 추적: `docs/TRACEABILITY.md`)
| 항목 | 상태 | 근거 |
|---|---|---|
| 시작 화면에서 이미 목표인 실행 구분(D-013) | E2E Verified | 실제 stock.naver.com 2건, 회귀 테스트 |
| 행동 기록 재계산·종합 점수 노출 규칙(D-014, D-015) | E2E Verified | qa_service 점수↔판정 대조, 예전 v0.1 실행 15건 포함 |
| Label leakage 사이트 이름 예외(D-016) | Locally Tested | 실제 python.org 과제 5건 재검사 needs_review→없음, 독립 검토 회귀 수정 |
| LLM 호출 전체 시간 상한(D-017) | Locally Tested | 가짜 SDK. 버려진 요청의 OpenAI 측 과금은 남은 한계 |
| 독립 검토 체계 | 1차 32건 확인→수정, 2차 28건 해결·9건 재수정 | 워크플로 2회 + 3차 단일 검증 |

## 다음 세션 시작점
1. 사람 검수: `python -m src.outcome_judge --export review.csv`로 실제 실행 판정 4건부터 사람 판정과 대조(판정 정확도 측정 시작).
2. Task Discovery가 시작 화면에서 이미 달성된 과제를 덜 내도록 프롬프트 보완(지금은 실행 후 '이동 불필요'로 구분만 함).
3. P1: Executor viewport-only 관찰 모드 + scroll/back 행동 → `web_attention_mvp`의 Progressive 이미지 처리 이식.
4. P1: Observer 다중 상태 + Task Discovery 프롬프트 사이트 중립화.
5. IBM Plex Sans KR 서브셋(fonttools) 후 서비스에 적용, React frontend_preview를 새 결과 구조로 갱신.

## 2026-10-31 R1 사이트 진단
| 항목 | 상태 | 근거 |
|---|---|---|
| 사이트 진단(과제 검토 → 백그라운드 수행 → 실시간 진행 → 리포트 → 판정 검수) | **E2E Verified (Live)** | 실제 진단 2건(python.org 과제 2개 모두 도달, dongyang.ac.kr 과제 1개 도달), 사용자가 직접 돌린 2건(aws.amazon.com, dongyang.ac.kr) |
| 디자인(노선도 중심, AI 기본값 제거) | E2E Verified | 실제 진단 화면 스크린샷 `docs/test_artifacts/live*`, qa_service |
| 비용 상한 세 겹(D-024) | Locally Tested | 가짜 SDK·실제 llm_client로 강제 확인. 실제 상한 도달은 일부러 일으키지 않음 |
| 판정 정확도 | **미측정** | 사람 검수 0건(검수 화면은 있음). 일치율은 검수가 쌓여야 나온다 |

다음 시작점: (1) 판정 검수를 실제로 해서 일치율을 재기 시작 (2) R2: 사이트별 기록·지난 진단과 비교(B-04), 관찰 확장(B-10), 행동 확장(B-08)
(3) Plex Sans KR 서브셋(B-14), React 미리보기 정리 또는 제거 결정.

## 2026-10-31 모션(D-026)
| 항목 | 상태 | 근거 |
|---|---|---|
| 첫 화면 노선 재생, 노선 그리기, 수행 중 변화, 화면 전환, 움직임 줄이기 | E2E Verified (Chromium) | `tests/test_motion.py`, 가짜 LLM 진단을 끝까지 돌린 프레임, `docs/test_artifacts/motion` |
| Safari·Firefox, 저사양 휴대폰 | 미검증 | 교차 문서 화면 전환은 Chromium 계열만. 나머지는 전환 없이 이동 |
## 2026-11-01 Phase 1 사용성 + F1 사이트별 프로젝트 (D-027, D-028, 브랜치 `phase1-usability`)
| 항목 | 상태 | 근거 |
|---|---|---|
| 기록 검색·필터·정렬·페이지, 결과 요약(세 축·원인 주체), 단계 탐색기, 외부 전송 고지 | E2E Verified (Chromium) | `tests/test_phase1.py`, `docs/test_artifacts/phase1` |
| 사이트별 프로젝트(SQLite 색인, 기존 기록 자동 연결, 다시 진단) | E2E Verified (Chromium) + 실데이터 대조 | `tests/test_platform_db.py`, qa_service 프로젝트·리포트 대조, `docs/test_artifacts/f1` |
| 계정·권한·공유·문제 관리·비교·코파일럿 | 설계만(미구현) | `docs/platform/` |

## 2026-11-01 디자인 AC 적용 1차 + 플랫폼 설계 수용 (D-032, 브랜치 `ui-ac-design`)
| 항목 | 상태 | 근거 |
|---|---|---|
| AC 공통 표현 층(`static/ac.css`: Pretendard, 흰 지면, 알약 버튼, 판정 색) | Locally Tested | 전체 pytest, `tools/qa_service.py` 59화면 문제 0, AC 검사(`docs/test_artifacts/ac_d032/ac_check.json`) |
| 홈: 확정 문구 유지 + 대화형 주소 입력 + ‘DETOUR AI 실행 기록 · 진단한 사이트’ 창 | Locally Tested | 같은 검사, 전후 캡처 `docs/test_artifacts/ac_d032/` |
| 진단 리포트 4층(결론·비율·막대 → 먼저 볼 문제 → 과제별 길) | Locally Tested | 같은 검사 |
| 앱 사이드바(PLAT-02 1단계, 구현된 메뉴만, 1080px 미만 메뉴 서랍) | Locally Tested | 같은 검사 |
| PLAT-01 계정·작업 공간·역할·로컬 기록 연결(`DETOUR_AUTH=on`), PLAT-02 공간 전환 | Locally Tested | `tests/test_auth.py` AC-1~10, D-034 |
| 구성원·초대·팀 공간·로그인 잠금(D-035), 분류·사이트 카탈로그·연결(D-036), 데이터 제공·동의·철회·사용 이력(D-037), 공동 연구·공동 검수·사이트 공동 결과·과제 가져오기(D-038) | Locally Tested | test_members·test_catalog·test_contributions·test_community, 전체 405 통과 |
| PLAT-11 평가셋·전략 평가, PLAT-12 파일럿 | 설계만(미구현) | `docs/platform/COMMUNITY_DATA_PLATFORM.md`, BACKLOG 4절 |
| AC 2차(D-033): 과제 결과 세 축, 과제 근거 상자·실행 전 확인, 단계 재생, 검토 필요 기록 | Locally Tested | 전체 pytest 379 통과, qa_service 59화면 문제 0, AC 검사 12화면 0 |
| AC U7(실행 중단)·U8(소개 장면 탭) | U7 완료(D-040), U8 보류 | D-033, D-040 |
| 작업 공간 안의 ‘진단’(`/diagnoses`), 과제 기록 재배치(알림 띠·한 줄 검색·간결한 줄), ‘방법과 한계’ 제거·고지는 시작 자리로(D-042) | Locally Tested | `tests/test_guest_access.py` 외, 캡처 `docs/test_artifacts/ac_d040/d042_*` |
| 로그인 모드 기본 실행(`start_service.ps1`), 비회원 소개·공개 사이트 정보, 로그인하면 내 기록만, 공동 연구·데이터 제공은 로그인 뒤(D-041) | Locally Tested | `tests/test_guest_access.py`, `tests/test_auth.py`, 비회원 화면 캡처 `docs/test_artifacts/ac_d040/guest_*` |
| AC 마감(D-040): 겹침·끊김 정리(리포트 첫 문단, 과제 기록 필터, 세 축 색, 홈 실행 기록 창·프로젝트 머리 390), 같은 화면 다시 읽기 전환 생략, U7 마지막 기록·수행 멈추기 | Locally Tested | 전체 pytest, `tests/test_run_stop.py`·`test_run_stop_e2e.py`, `tools/qa_service.py` 59화면 문제 0, `tools/service_audit.py` 24화면×2폭 넘침·대비·콘솔 오류 0(`docs/test_artifacts/ac_d040/`) |

알려진 차이: 홈 첫 화면 글자 수가 1440px에서 714자(MOCK 띠·메뉴·실행 기록 창 글자 포함)로, AC 규칙 160자를 넘는다. 확정 문구(D-012)와 실제 기록 캡션을 유지했기 때문이다. 줄일지는 사용자 결정 사항이다.
