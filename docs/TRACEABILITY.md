# TRACEABILITY — 요구사항 → 구현 → 검증 → 승인

승인 기준(D-018): 자동 테스트 통과 + 실제 서버 QA(`tools/qa_service.py`, 실제 저장 기록) + 독립 검토에서 미해결 항목 없음.
상태: 승인 / 조건부 승인(알려진 한계 명시) / 진행 중 / 반려.

## 2026-10-29 작업 (요청: 디자인·서비스 통합, 분석 엔진 신뢰성, 결과 화면 재구성, 자율 검증)

| ID | 요구사항(출처) | 구현 | 검증 | 상태 |
|---|---|---|---|---|
| Q-01 | v3 시안과 실제 서비스의 디자인 일관성, 확정 문구 보존(사용자 2026-10-29) | `static/style.css`(v3 토큰·서체), `templates/index.html`(H1 A·답 C·대상 1번), D-012 | `test_web_app::test_index_page_get`, `test_ui_e2e`(H1), 스크린샷 `docs/test_artifacts/ui`·`service` | 승인 |
| Q-02 | 첫 화면→입력→과제 선택→진행→결과의 일관된 흐름 | `base.html` 단계 표시, `app.js` 진행 단계 이동, `tasks.html`, `/runs` 기록 | `test_ui_e2e`(실패·성공 경로, 기록 목록→상세, 금지 주소 거절) | 승인 |
| Q-03 | 시작 화면에서 완료된 과제와 실제 탐색 완료 구분 | `step_friction_analyzer`(navigation_required, 점수 보류), `result_view.build_verdict`(측정값 규칙, 판정 유무별 문구), `tasks.html` deep-link 경고, D-013 | `test_friction_regressions::test_zero_click…`, `test_review_regressions::ZeroClickVerdictTest`, `test_web_app::test_analyze_warns…`, qa_service(실제 6건) | 승인 |
| Q-04 | 과제 검증·성공 조건·근거·점수 논리 일관성 | Validator leakage 수정(D-016, 검토 R-03), 측정값 재계산(D-014), 종합 점수 노출 규칙(SUCCESS+이동), 인용문 대조 | `test_task_validator_judge`, `test_review_regressions`, qa_service(점수↔판정 규칙, '충족' 인용문↔도착 화면 기록 대조) | 승인 |
| Q-05 | 내부 용어·중복 정보 정리, 한국어 오류 수정 | `result_view` 문구 표, 코드는 '실행 기록'에만, 검증 사유 번역, 오류 화면 단계명, 요약 문장 조사 수정 | `test_review_regressions::ReportCopyTest`, `test_result_view::…particles`, qa_service(내부 용어·조사·제목 이상 검사) | 승인 |
| Q-06 | 결과 순서 ①결과 ②근거 ③경로 ④문제·중요성 ⑤개선 | `templates/result.html`, `result_view.build_findings`(측정/추정/평가 방법 구분), D-015 | `test_result_view::FindingsTest`, `test_ui_e2e`, 스크린샷 | 승인 |
| Q-07 | 사용자를 수동 테스터로 쓰지 않음 | `tools/qa_service.py`(실행 중 서버, 1280/375px, JS 오류, 이미지, 화면↔데이터 대조) | 실행 결과 `docs/test_artifacts/service/qa_result.json` | 승인 |
| Q-08 | LLM 호출이 끝없이 멈추지 않음(실측 2,194초) | `llm_client` 전체 시간 상한, daemon 스레드, 늦은 응답 사용량 기록, 상한 초과는 재시도 안 함, D-017 | `test_llm_client_live_ready::test_hard_deadline…`, `test_review_regressions::DeadlineTest` | 조건부 승인 — 버려진 요청은 OpenAI 쪽에서 끝까지 처리·과금될 수 있음 |
| Q-09 | 접근성 | 초점 표시 대비 5.9:1(검토 R-26), 이미지 alt, 단계 표시 aria-current | `test_ui_e2e`(Tab 초점 색), qa_service(375px 넘침) | 조건부 승인 — 스크린리더 실사용 점검은 하지 않음 |
| Q-10 | Decision Log·추적 체계 | `docs/DECISIONS.md` D-012~D-018, 이 문서, CLAUDE.md 규칙 9~11 | 문서 | 승인 |
| Q-11 | 행동 기록 숫자에서 해당 단계로, 단계 화면에 클릭 요소 위치(외부 UI 조사, D-020) | `step_friction_analyzer.navigation_signal_steps`, `result_view.load_click_targets`, `result.html` 단계 앵커·신호 정의, `runs.html` 종료 상태 | `test_result_view::SignalStepsTest`·`ClickTargetTest`, 전체 테스트 269, qa_service(실제 기록 23건, 문제 0), 독립 검토(차단 0, 지적 8건 모두 반영) | 승인 |

## 독립 검토 기록
- 1차(워크플로 `detour-independent-review`, 5개 관점 검토자 + 관점별 반박 검증자, 읽기 전용): 제기 40건 → 확인 32건, 반려 8건.
  확인 항목은 `tests/test_review_regressions.py`의 R-번호와 대응한다. 수정 커밋 `e13d2a8`.
- 2차(워크플로 `detour-fix-verification`, 관점별 재검증자 5명): 28건 해결, 4건 일부 해결, 수정이 만든 회귀 5건(사이트 이름 예외가 'News' 같은 메뉴까지 면제, 사용량 이중 기록 경쟁, 판정 불가에 '도달 못 함' 문구, 코드 번역 중복, 클릭 실패 무시) → 재수정.
- 3차(단일 검증자): 9건 중 7건 해결 확인, 대문자 'Label' 노출 1건과 새 문제 3건(로그인 화면 BLOCKED에서 발견 항목·원인 카드 모순 등) → 재수정, `ThirdRoundTest`로 고정.
- 최종: 전체 테스트 266 passed / 1 skipped(live), 실제 서버 QA 25페이지 문제 0건.

## 미해결·후속
- IBM Plex Sans KR 서브셋 미적용(시스템 서체 대체).
- React `frontend_preview`는 이번 화면 구조를 반영하지 않음(Jinja가 운영 경로).
- 판정 정확도(사람 판정 대비)는 사람 검수 데이터가 없어 미측정.

## 2026-10-31 R1 사이트 진단 (`docs/product/specs/R1-site-diagnosis.md`)
| ID | 요구사항 | 구현 | 검증 | 상태 |
|---|---|---|---|---|
| R1-AC1~5 | 진단 시작 즉시 응답, 진행 화면(새로고침 유지·실제 단계 화면), 리포트(성공 수 규칙·먼저 볼 문제) | `src/diagnosis.py`, `src/diagnosis_view.py`, `templates/_diagnosis_body.html`, `static/diagnosis.js` | `test_diagnosis_flow`, `test_diagnosis_e2e`(느린 fixture로 수행 중 상태를 매번 확인), 실제 진단 2건 | 승인 |
| R1-AC6~8 | 과제 끄기·고치기·추가(다시 검증), 과제 하나 실패해도 계속, 서버 재시작 뒤 중단·이어서 수행 | 같은 파일, `task_validator`(직접 쓴 과제) | `test_diagnosis_flow`, `test_r1_review_regressions`(실제 Validator 경로 포함) | 승인 |
| R1-AC9 | 판정 검수 맞음/틀림/보류, 원본 판정 불변 | `data/human_reviews/`, `diagnosis_task.html` | `ReportTest::test_human_review…`, e2e | 승인 |
| R1-AC10 | 진단 1회 호출 상한 | D-024 세 겹 상한 | `BudgetScopeTest`, `SecondRoundTest` | 승인 |
| R1-AC11 | 시작 화면에서 이미 끝날 과제 예측·기본 끔 | Validator `already_met_on_start_page` | `ValidatorRealPathTest`, 실제 진단(python.org·동양미래대 각 1건 꺼짐) | 승인 |
| R1-AC12 | 넘침·JS 오류·내부 용어 없음 | CSS, qa_service | e2e 375px, qa_service 38페이지 문제 0 | 승인 |
| D-023 | AI 기본값 같지 않은 디자인(frontend-design 스킬) | `static/style.css`, `static/diagnosis.css`, `_route.html` | 스크린샷 자체 비평 2회, qa_service 표현 검사 | 승인 |
| D-025 | 실사용 결함(기록 유실, 인용 강등 오판) | `path_executor`, `outcome_judge` | `test_path_executor::test_browser_error_after_click…`(실제 Chromium), `QuoteCheckTest`, 실제 기록으로 확인 | 승인 |

### R1 독립 검토 기록
- 1차(5개 관점 + 반박): 확인 36건(중간 7) → 수정, `test_r1_review_regressions`.
- 2차(수정 확인): 29건 해결, 7건 일부, 수정·리디자인이 만든 새 결함 약 15건(중간 2: 프로세스 안전망 상실, 노선 종점 오류) → 모두 수정, `SecondRoundTest`.
- 3차(단일 검증자, 2차 항목): 9개 묶음 중 6 해결·3 일부, 새 결함 10건(중간 3: 재시작 복구가 꺼져 있던 시간을 수행 시간에 더함, 완료 안 된 과제로의 링크 404, 클릭 뒤 관찰 실패 시 단계 누락) → 모두 수정, `ThirdRoundTest`.
- 최종: 전체 테스트 318 passed / 1 skipped(live), 실제 서버 QA 38페이지 문제 0건.

## 2026-10-31 모션 (`docs/product/MOTION_SITE_PROMPT.md`)
| ID | 요구사항 | 구현 | 검증 | 상태 |
|---|---|---|---|---|
| D-026 | 모션 사이트 방향(MotionSites 프롬프트 형식 + Motion 원칙), 첫 화면 노선 재생, 노선 그리기, 수행 중 변화, 화면 전환 | `docs/product/MOTION_SITE_PROMPT.md`, `static/motion.css`, `static/motion.js`, `templates/home.html`, `_route.html`, `diagnosis_view.hero_replay` | `tests/test_motion.py` 12개(실제 Chromium: 최종 상태 일치, 4.6초 이내, 움직임 줄이기 0개, 화면 밖 숨김 없음, 바뀐 곳만 움직임, 전환 이름, POST 이동 오류 없음, 늦은 스크립트 깜빡임 없음), 스크린샷 `docs/test_artifacts/motion` | 승인 |

## 2026-11-01 AC 서비스 마감 (D-040)
| ID | 요구사항 | 구현 | 검증 | 상태 |
|---|---|---|---|---|
| U7 | 실행 모니터: 마지막 기록 시각, 수행 멈추기(과제 사이) | `src/diagnosis.py`(Worker.request_cancel), `src/web_app.py`(`POST /d/<id>/cancel`), `templates/_diagnosis_body.html`, `docs/product/specs/U7-run-monitor-stop.md` | `tests/test_run_stop.py` AC-1~5, `tests/test_run_stop_e2e.py` | Locally Tested |
| D-040 | 화면 겹침·끊김 정리, 같은 화면 다시 읽기 전환 생략 | `static/ac.css` 마감 다듬기, `static/motion.js`, `templates/base.html` | `tools/service_audit.py` 전후(`docs/test_artifacts/ac_d040/`), `tools/qa_service.py` | Locally Tested |
| D-041 | 로그인 모드 기본 실행, 비회원 소개·공개 사이트, 로그인하면 내 기록만, 게시판은 로그인 뒤 | `src/access.py`, `src/web_app.py`, `templates/base.html`·`home.html`·`site.html`·`sites.html`, `start_service.ps1` | `tests/test_guest_access.py`, `tests/test_auth.py` AC-3 | Locally Tested |
| D-042 | 작업 공간 안의 진단 화면, 과제 기록 재배치, ‘방법과 한계’ 제거(고지는 시작 자리로) | `templates/diagnoses.html`·`_new_diagnosis.html`·`_diag_cards.html`·`runs.html`·`base.html`, `src/web_app.py`(`diagnoses_page`), `static/ac.css` | `tests/test_guest_access.py`, `test_phase1`, `test_step_evidence`, `test_auth`, `test_diagnosis_e2e` | Locally Tested |
| D-054 | 검색 노출 기본기(SEO-01): 사이트맵·RSS에 공개 글·공개 진단 사이트, 페이지별 description·canonical·og: | `src/web_app.py`(sitemap_xml·rss_xml·_seo_context), `src/community_hub.py`(public_posts·public_sites), `templates/base.html`·`community_post.html`·`community.html`·`explore.html`·`explore_site.html`, `docs/product/specs/SEO-01-search-exposure.md` | `tests/test_seo.py` AC-1~6 | Locally Tested |
