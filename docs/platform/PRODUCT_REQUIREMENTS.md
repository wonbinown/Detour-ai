# PRODUCT_REQUIREMENTS — 제품 요구사항 (2026-11-01)

표기는 [PRODUCT_VISION](PRODUCT_VISION.md)과 같다. 요구사항 ID는 도메인 번호(D1~D12, [FEATURE_CATALOG](FEATURE_CATALOG.md))를 따른다.

## 1. 원칙 (모든 요구사항에 우선)
- P-1 **근거 우선**: 화면의 모든 판정·문제·숫자는 저장된 기록으로 거슬러 올라갈 수 있어야 한다(단계·스크린샷·인용문·규칙 이름).
- P-2 **세 축 분리**: 실행이 끝났다 ≠ 판정 근거가 있다 ≠ 목표에 도달했다. 화면 문구에서도 섞지 않는다([구현됨] Phase 1).
- P-3 **원인 주체 분리**: 사이트의 사용성 문제 후보 / 에이전트 능력의 한계 / 브라우저·관찰 실패 / 판정 근거 부족 / 안전 정책([구현됨] Phase 1 요약의 추정 원인 묶음).
- P-4 **원본 불변**: 실행 기록·판정은 덮어쓰지 않는다. 검수·이견·재판정은 별도 기록으로 덧붙인다.
- P-5 **실데이터·데모 구분**: MOCK·설명 그림·샘플은 화면에 이름을 붙인다.
- P-6 **비용·안전 경계**: 유료 LLM 호출 상한, 안전 정책, 외부 전송 고지는 모든 실행 경로에 같다.
- P-7 **초보자 단순, 고급자 깊게**: 기본 흐름은 "URL 입력 → 결과". 필터·비교·평가는 들어가 볼 때만 보인다.

## 2. 참고 제품 비교 — 근거 수준을 구분한다
| 제품 | 확인 수준 | 확인된 것 | DETOUR에 가져올 구조([제안]) |
|---|---|---|---|
| Maze | 실조작(공개 홈 탭) + 문서(보고서 도움말) | 조사 단계 탭, Path Analysis 설명 | 과제 결과·경로·권고를 한 보고 흐름으로. 사람 지표를 AI 점수로 복제하지 않음 |
| Fullstory | 홍보·투어 경계(로그인 전 중단) | 실제 replay·대시보드는 미확인 | 행동 데이터에 맥락을 붙여 설명하는 가치 전달만 참고 |
| Microsoft Clarity | 실조작(공개 라이브 데모) | 대시보드 카드 → 필터 dialog → 레코딩 목록 → 히트맵 탭 | 요약 신호 → 필터 → 원본 증거로 내려가는 구조 |
| Contentsquare | 홍보(공개 랜딩 탭·영상) | agent journeys, Find Opportunities 소개 | 발견 → 기회 → 변경 결정 연결. 실제 실행 품질은 미검증 |
| UXtweak | 문서(help.uxtweak.com) | 팀 소유 스터디, Owner/Admin/Editor/Watcher 역할, 스터디 목록 상태·유형 필터, Insight는 한 스터디에 속함 | 워크스페이스 역할 4단계, 프로젝트 목록의 상태 필터, Finding은 한 진단(또는 프로젝트)에 속함 |
| LangSmith | 문서(docs.langchain.com/langsmith) | Run=span, Trace=run 묶음, Dataset/Example 버전, Experiment=앱 버전×데이터셋, Feedback(key·score·comment·source type·user), Annotation queue(검수자 수, 서로의 피드백 비공개, 예약) | 판정·검수를 출처 유형별 별도 기록으로. 검수 큐, 다중 검수자 맹검. 과제 세트를 버전 있는 데이터셋으로. 단계 단위 피드백 |
| Linear | 실조작(랜딩·메가메뉴), 문서(dashboards) | 실제 워크스페이스 CRUD 미확인 | 문제를 이슈처럼 상태·담당·우선순위로 관리. 목록·선택 상세의 영역 분리 |
| Notion | 문서(notion.com/help) | Workspace → Teamspace → Page, 접근 수준 6단계, 가장 넓은 권한 우선, 웹 게시는 하위 페이지까지 게시, 링크 만료 | 프로젝트 단위 권한 상속, 공개 링크를 별도 단계로(만료·검색 비노출), 게시 범위 경고 |
| Playwright Trace Viewer | 실조작(공개 샘플) | 액션 선택 → Before/After → Log, Play | 단계 탐색기([구현됨] Phase 1), 전후 비교·재생(Phase 3) |

출처 URL은 Codex 감사 `COMPETITOR_LIVE_RESEARCH.md`와 이 문서 §6. 미관찰 기능을 경쟁사가 갖고 있다거나 없다고 단정하지 않는다.

## 3. 기능 요구사항 (요약 — 도메인별 상세는 FEATURE_CATALOG)
| ID | 요구사항 | 단계 |
|---|---|---|
| D1-R1 | 로컬 단계: 단일 사용자 + 기본 워크스페이스를 데이터 모델에 둔다. 화면에는 계정 기능을 만들지 않는다 | Foundation |
| D1-R2 | 다중 사용자 단계: 이메일 로그인(또는 SSO), 워크스페이스 초대, 역할(소유자·관리자·편집자·보기 전용) | Foundation-SaaS |
| D2-R1 | 사이트(origin)마다 프로젝트가 있고, 진단·실행이 프로젝트에 묶인다. 기존 기록은 도메인으로 자동 연결한다 | Foundation |
| D2-R2 | 프로젝트 화면에서 그 사이트의 진단 이력·과제 기록·도달 추이를 본다 | Foundation |
| D3-R1 | AI 분석 스튜디오 = 지금의 진단 흐름(과제 검토 → 수행 → 리포트). 프로젝트 안에서 시작하면 지난 과제 세트를 다시 쓸 수 있다 | Core |
| D4-R1 | 과제 세트(TaskSet)를 저장·버전 관리하고, 같은 세트로 재측정한다 | Core/Intelligence |
| D5-R1 | 실행 기록 검색·필터·정렬·페이지([구현됨] Phase 1), 단계 탐색기([구현됨]), 전후 비교·재생(Phase 3) | Core |
| D6-R1 | 프로젝트 대시보드: 과제별 도달 추이, 판정 불가 비율, 원인 종류 분포. 표본 수를 함께 보여 주고 사람 행동 지표처럼 표현하지 않는다 | Intelligence |
| D7-R1 | 코파일럿은 그 프로젝트 기록만 읽고, 답마다 단계·인용 근거를 단다. 근거가 없으면 모른다고 한다. 실행·삭제 권한 없음 | Intelligence |
| D8-R1 | Finding → Improvement(작업) → 재측정 Comparison으로 이어지는 상태 관리 | Intelligence |
| D9-R1 | 리포트 내보내기(HTML/PDF/Markdown), 다중 검수·이견 기록, 공유 링크(권한·만료) | Collaboration |
| D10-R1 | 공개 프로젝트는 소유자가 고른 리포트만, 검증 상태와 표본 수를 함께. 점수 순위 없음 | Ecosystem |
| D11-R1 | 진단 완료·재측정 결과 알림, 정기 재측정 스케줄(비용 상한 포함) | Collaboration |
| D12-R1 | 사용량·비용·LLM 호출 기록, 데이터 보존 기간, 감사 로그 | Foundation-SaaS |

## 4. 비기능 요구사항
- 성능: 기록 목록 1,000개에서 필터 응답 300ms 이내(로컬). 대시보드 집계는 DB 인덱스로.
- 안정성: 서버 재시작 시 진행 중 진단은 '중단됨'으로 복구(현재 구현), SaaS 단계에서는 내구 작업 큐.
- 접근성: 키보드 조작, 초점 표시, 움직임 줄이기, 색만으로 의미 전달 금지.
- 국제화: 한국어 우선. 문구는 템플릿·뷰 모델에 모은다.
- 이식성: 로컬은 Python 표준 라이브러리 SQLite. SaaS는 PostgreSQL로 옮길 수 있게 SQL을 표준 범위로 쓴다.

## 5. 범위 밖
React 전면 전환, 디자인 시스템 교체, 커뮤니티 우선 개발, AI 자동 코드 수정, 실제 사용자 세션 녹화(우리는 에이전트 실행만 기록한다).

## 6. 문서 근거 URL (이번 조사, 2026-11-01)
- UXtweak: https://www.uxtweak.com/help/team-management/ · https://www.uxtweak.com/help/study-list/ · https://www.uxtweak.com/help/repository-system-overview/
- LangSmith: https://docs.langchain.com/langsmith/observability-concepts · https://docs.langchain.com/langsmith/evaluation-concepts · https://docs.langchain.com/langsmith/feedback-data-format · https://docs.langchain.com/langsmith/annotation-queues · https://docs.langchain.com/langsmith/manage-datasets
- Notion: https://www.notion.com/help/sharing-and-permissions · https://www.notion.com/help/add-members-admins-guests-and-groups · https://www.notion.com/help/public-pages-and-web-publishing
