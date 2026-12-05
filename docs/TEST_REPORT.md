# TEST_REPORT

## 2026-12-05 UI/UX 진단 업그레이드(D-099~D-102, 브랜치 `ux-diag-preview`, 운영 미반영)

환경: Windows 11, Python 3.11, `prjprd/.venv`, Playwright 1.63.0, axe-core 4.14.1(고정).
명령: `.venv\Scripts\python -m pytest -q` → **766 passed, 34 skipped, 55 subtests passed (13분 55초, 커밋 `f6cbfd8`)**. 건너뜀은 이 컴퓨터에 실제 실행 기록이 없는 테스트와 `live`.

| 새 테스트 파일 | 확인하는 것 |
|---|---|
| test_ui_audit.py | 시험 페이지 11곳 예상 결과 대 실제 결과, 측정하지 못한 것은 통과 아님, 기본·상세 진단 범위와 중복 실행 없음, 관찰기 연결·플래그 기본 꺼짐, 리포트 표시 |
| test_ux_cards_rules.py | 카드 인용이 저장된 공식 원문(WCAG·KRDS·COGA·USWDS)에 글자 그대로 있음, 항목·AI 분류 ↔ 카드 연결이 양쪽에서 같음, 정부 권고를 규범으로 쓰지 않음 |
| test_screen_privacy.py | 관찰 첫 화면·휴대폰 화면의 입력칸 가림(픽셀 확인), 전자우편·전화 가림, 입력값 미저장 |
| test_visual_review.py | AI 화면 분석 검증: 없는 요소·다른 문구·측정 항목 재판단·수치 날조 거절, 위치 교체, 지침 적용 범위, 페이지 글자 격리, 가짜 LLM 전체 흐름, 상세 진단에서만 실행 |
| test_executor_nav.py | 스크롤·뒤로 가기, 시작 전으로 돌아가지 않음, 끝 스크롤·왕복·반복 감지, 단계 계산(shared·separate), 시간 예산, Sandbox 플래그 전달 |

소프트웨어 기능 검증입니다. 실제 UI/UX 분석 정확도는 사람 검수표(`docs/uxdiag/review_sheet.csv`)로 따로 잰다(아직 안 함).

---

## TEST_REPORT — 2026-10-26 (P0 완료 시점)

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

---
# 2026-10-29 — 서비스 화면 통합·판정 신뢰성·독립 검토

명령: `.venv\Scripts\python -m pytest -q` → **263 passed, 1 skipped(live), 19 subtests passed (약 3분)**.

| 파일 | 개수 | 내용 |
|---|---|---|
| test_result_view.py | 13 | 결과 view model, /runs·/runs/<id>, 이름 정규화, 발견 항목 규칙 |
| test_review_regressions.py | 25 | 독립 검토 확인 항목(R-00~R-31)과 2차 검증 회귀의 재현·고정 |
| test_web_app.py | +3 | 판정 없을 때 종합 점수 보류, 첫 화면이 아닌 시작 주소 경고, 문구 변경 |
| test_friction_regressions.py | +1 | 클릭 0회 성공 = 이동 불필요 |
| test_llm_client_live_ready.py | +2 | 전체 시간 상한 |
| test_task_validator_judge.py | +1 | 사이트 이름 라벨 유출 예외 |
| test_ui_e2e.py | 확장 | 기록 목록→상세, 375px 가로 넘침 없음, Tab 초점 표시 색, 검증 사유 한국어 |

## 실제 서비스 점검 (`tools/qa_service.py`, LLM 호출 없음)
실행 중인 서버에서 첫 화면·기록 목록·저장된 실제 실행 23건(gpt-6-luna 4건, 이전 Gemini 실행 19건)을 1280px·375px로 열어 검사:
HTTP 200, JS 오류 0, 가로 넘침 0, 이미지 깨짐 0, 내부 용어·조사 오류·이전 표현 노출 0, 화면의 판정·발견 항목·이동 불필요 표시·종합 점수 표시가
저장 데이터로 계산한 값과 일치, '충족' 근거 인용문이 도착 화면 기록에 실제로 있음. 결과: **25페이지, 문제 0건** (`docs/test_artifacts/service/qa_result.json`, 스크린샷 같은 폴더).
이 스크립트는 작업 중 실제로 결함을 잡았다: 재시작 전 서버가 이전 규칙으로 그린 화면(화면↔데이터 대조 추가 후 검출), 예전 실행의 되돌아감 오계산, 빈 이름·수백 자 이름.

## 독립 검토
- 1차: 5개 관점(엔진·보고서 무결성·UX/한국어·프론트엔드/접근성·보안/QA) 검토자 + 관점별 반박 검증자. 제기 40 → 확인 32(높음 1·중간 17·낮음 14), 반려 8.
- 2차(수정 확인): 28 해결, 4 일부 해결, 수정이 만든 회귀 5 → 모두 재수정·테스트 고정.
- 3차: 2차 잔여 9건 단일 검증자 재확인(결과는 TRACEABILITY.md).

## 실제 LLM 실행(Live)
python.org 1건(2클릭, 독립 판정 SUCCESS), 사용자가 웹 화면에서 실행한 stock.naver.com 2건(시작 화면에서 이미 목표 → 이동 불필요로 구분), news.naver.com 1건(SUCCESS).
누적 호출 48회(실패 3: 모두 PC 절전 중 연결 오류), 입력 224,432·출력 9,526 토큰(gpt-6-luna 표준가 기준 약 $0.03).

## 검증하지 못한 것
- 판정 정확도(사람 판정 대비) — 사람 검수 데이터 없음.
- 스크린리더 실사용, 실제 휴대폰 기기(브라우저 375px 에뮬레이션만).
- 다크 모드는 토큰 정의와 대비만 확인, 다크 모드 스크린샷 비교는 하지 않음.

---
# 2026-10-31 — R1 사이트 진단 + 디자인 + 독립 검토 3회

명령: `.venv\Scripts\python -m pytest -q` → **318 passed, 1 skipped(live), 19 subtests passed (약 3분 30초)**. 진단 E2E의 간헐 실패 1건(전체 실행 중 첫 화면 로드 5초 초과, 한글 글꼴 5.6MB)을 찾아 응답 시점 기준으로 고쳤다.

| 파일 | 개수 | 내용 |
|---|---|---|
| test_diagnosis_flow.py | 14 | 작업 스레드·상태 저장·과제 검토·비용 상한·중단 복구·리포트 집계(AC-1~11) |
| test_diagnosis_e2e.py | 1 | 실제 서버 + Chromium + 느린 fixture: 홈→검토(수정·추가)→수행(실제 단계 화면, 새로고침 유지)→리포트→과제 상세→검수→홈, 375px, 404 |
| test_r1_review_regressions.py | 23 | 1차·2차 독립 검토 확인 항목의 재현·고정 |
| test_path_executor.py | +1 | 클릭 뒤 브라우저 오류에도 기록 보존(실제 Chromium) |
| test_task_validator_judge.py | +2 | 여러 구간 인용 확인 |

실제 서버 점검(`tools/qa_service.py`): 첫 화면·과제 기록·방법과 한계·저장된 실제 실행 전부·진단 4건과 그 과제 상세. 1280/375px 넘침, JS 오류, 이미지,
내부 용어, 우리 문구의 AI 기본값 표현(가운뎃점 메타·글자 화살표·'단어 — 조각'), 화면↔저장 데이터(판정·발견·결론·먼저 볼 문제) 대조 → 문제 0건.

실제 LLM 진단(사람이 화면에서 하는 것과 같은 흐름, `tools/live_diagnosis.py`): python.org 20회 호출, dongyang.ac.kr 17회 호출.
사용자가 직접 돌린 진단 2건에서 결함 2개를 찾아 고쳤다(D-025).

검증하지 못한 것: 판정 정확도(사람 검수 데이터 없음), 스크린리더 실사용, 실제 휴대폰 기기, 다크 모드 화면 비교, 실제 비용 상한 도달(가짜 SDK로만).

---
# 2026-10-31 — 모션(D-026)

명령: `.venv\Scripts\python -m pytest -q` → 330 passed, 1 skipped(실서버 live). 실서버 점검 `tools/qa_service.py` → 문제 0건.

| 파일 | 개수 | 내용 |
|---|---|---|
| test_motion.py | 12 | 히어로 데이터 고르기(실제 기록, 도착 우선, MOCK 제외, 설명 그림) 4개 + 실제 Chromium 8개 |

실제 Chromium 8개가 보는 것:
- 첫 화면 재생이 실제 기록의 역 이름을 쓰는지, 4.6초 이하로 끝나는지, 끝나면 최종 상태(투명·이동·크기 변화 없음)인지(1280·375px)
- 리포트·과제 노선이 그려진 뒤 최종 상태인지
- 화면 밖 요소가 숨겨져 있지 않은지(전체 화면 캡처)
- 움직임 줄이기면 애니메이션 0개인지
- 리포트 줄 → 과제 결과 전환 이름이 붙는지, 옮겨 온 노선을 다시 그리지 않는지
- POST 이동 뒤 오류가 없는지
- 첫 그리기가 스크립트보다 먼저 끝난 경우, 화면 안의 첫 움직임을 건너뛰는지(깜빡임 방지)
- 수행 중 바뀐 곳만 움직이는지(새 역·그 구간 선·바뀐 상태·진행 막대 0.5 → 1)

가짜 LLM과 로컬 fixture로 진단을 끝까지 돌리며 움직임 허용 상태의 프레임을 찍었다. 수행 중 변화, 끝날 때 리포트로 넘어가는 전환, 리포트 → 과제 전환을 봤다. 오류 0건이다.

스크린샷은 `docs/test_artifacts/motion/`에 있다. m은 움직임 허용, r은 움직임 줄이기이고, 1150ms 등은 중간 프레임이다.

검증하지 못한 것:
- Safari·Firefox 실기기. 교차 문서 화면 전환은 Chromium 계열만 지원하고, 나머지는 전환 없이 이동한다.
- 저사양 휴대폰의 프레임 유지
- 스크린리더로 재생 영역을 들어 본 것(장식 요소는 `aria-hidden`, 그림은 `figure` + 설명 문장)
