# UXA-01·02 화면·접근성 규칙 검사와 공식 지침 직접 연결

- 백로그: B-28
- 결정: D-099
- 상태: 로컬 구현·테스트 완료, 기능 플래그 기본 꺼짐, 배포 전

## 문제

DETOUR의 판단은 AI 탐색 기록에 크게 기대고 있었습니다. 그런데 탐색 기록만으로는 화면 품질(명도 대비, 글자 크기, 잘림, 모바일 배치, 접근성 속성)을 볼 수 없습니다. 실제 실행을 재분석했을 때 사이트 UX 근거가 있는 실패는 0건이었습니다(D-064). 사이트를 만든 사람은 "무엇을 고치면 되는가"를 알기 어려웠습니다.

## 범위

**포함:**
- 관찰 단계에서 이미 연 공개 첫 화면에서 LLM 없이 다음을 측정합니다.
  - axe-core 4.14.1 WCAG 2.x A·AA 규칙
  - DOM·계산된 스타일 측정: 잘림, 겹침, 작은 글자, 긴 줄·줄 간격, 없는 앵커, PC 가로 넘침, meta viewport
  - 창 폭 320px(1.4.10)·390px(휴대폰) 재측정
- 평가 항목 23개를 공식 지침 카드 17장(WCAG 14, KRDS 3)에 기준 번호로 직접 연결합니다.
- 진단 리포트에 결과 영역을 추가합니다.

**제외(별도 승인):**
- GPT 화면 분석(Phase 4)
- 리포트 전체 개편(Phase 5)
- 탐색 행동 확장(Phase 6)
- 링크 대상 주소 요청(404 확인)
- 로그인 뒤 화면, 입력·제출

## 사용자 흐름

진단을 만들면(플래그가 켜진 환경) 관찰 단계에서 검사가 함께 돕니다. 진단 리포트의 '화면·접근성 규칙 검사' 영역에서 다음을 볼 수 있습니다.
- 우선 검토할 문제 후보(최대 5개)
- 고른 항목의 근거 위치(PC·휴대폰 화면)
- 측정값, 왜 검토해야 하는지, 개선 방법, 사람이 확인할 것
- 관련 공식 지침(펼쳐 보기)
- 전체 항목과 검사하지 못한 것

## 수용 기준

| ID | 기준 | 테스트 |
|---|---|---|
| AC-1 | 플래그를 끄면(기본) 관찰 결과·저장 파일·화면이 지금과 같다 | `test_ui_audit.py::test_observer_saves_audit_only_when_flag_on`, `test_flag_default_off` |
| AC-2 | 의도적으로 문제를 넣은 시험 페이지 10곳에서 미리 정한 항목을 문제 후보 또는 확인 필요로 찾는다 | `test_expected_vs_actual[...]` |
| AC-3 | 정상 페이지와 예외에 해당하는 정상 UI 페이지에는 문제 후보가 0개다 | `test_expected_vs_actual[good]`, `[exceptions]` |
| AC-4 | 측정하지 못한 항목을 통과로 표시하지 않는다. axe의 incomplete는 '사람 확인 필요'다 | `test_unmeasured_is_never_pass`, `test_axe_incomplete_is_review_not_candidate` |
| AC-5 | 문제 후보에는 실제 측정값(대비값·색·크기·위치)이 붙는다 | `test_measured_values_are_real` |
| AC-6 | 요소 글자의 전자우편·전화번호는 가리고, 입력칸 값은 읽지 않는다. 휴대폰 화면은 입력칸을 가려 저장한다 | `test_personal_info_masked_but_years_kept`, `test_no_input_values_read`, `test_mask_selector_matches_executor_policy` |
| AC-7 | 카드 인용은 저장된 공식 원문에 글자 그대로 있고, 항목 ↔ 카드 연결이 양쪽에서 같다 | `test_ux_cards_rules.py` |
| AC-8 | 기존 카드 10장·BM25 결과는 바뀌지 않는다 | `test_v01_cards_and_bm25_untouched`, 기존 `test_guidelines.py` |
| AC-9 | 검사 단계가 실패해도 관찰은 끝나고, 실패한 항목은 '검사하지 못함'이다 | `test_observer_survives_audit_crash` |
| AC-10 | 리포트는 검사 기록이 있는 진단에만 영역을 그리고, 점수를 만들지 않는다 | `test_report_shows_audit_only_when_record_exists` |
| AC-11 | axe 파일은 고정 버전·해시를 대조하고, Sandbox 코드 묶음에 포함된다 | `test_axe_file_pinned_and_hash_checked`, `test_sandbox_bundle_and_lazy_sync` |

## 실패·빈 상태

| 상황 | 표시 |
|---|---|
| axe 로드 실패·시간 초과 | A11Y 항목 전부 '검사하지 못함'과 사유 |
| 단계 예산(45초) 초과 | 좁은 화면·휴대폰 단계를 건너뛰고 '검사하지 못함' |
| 기록 없음(예전 진단) | 영역을 그리지 않음 |

## 데이터·API

| 파일·주소 | 내용 |
|---|---|
| `data/runs/<run>/ui_audit.json` | 원자료(schema `ui_audit_v1`). 해석은 화면을 그릴 때 `ui_audit.analyze`가 함 |
| `data/runs/<run>/screenshot_mobile.jpg` | 휴대폰 폭 화면(입력칸 가림) |
| `/observations/<run>/screenshot_mobile.jpg` | 휴대폰 화면 주소. 권한은 첫 화면 스크린샷과 같음 |
| `src/knowledge/ux_cards_rules_v02.json` | 카드. `tools/build_ux_cards_rules.py --fetch`로 다시 만듦 |

## 지표

- 실제 사이트 문제 후보의 사람 확인 일치율. 아직 없습니다. 운영팀 검수(B-06 방식)로 쌓아야 합니다.
- 관찰 단계 시간 증가: Preview Sandbox에서 측정합니다.

## 위험

- 규칙 오탐: 실제 사이트 4곳 확인 뒤 3종을 고쳤습니다. 더 많은 사이트에서 사람 확인이 필요합니다.
- 무거운 페이지에서 axe 시간: 최대 10.4초를 실측했습니다.
- 휴대폰 폭은 창 크기만 줄인 근사입니다.

## 결정

D-099
