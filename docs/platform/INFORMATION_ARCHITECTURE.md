# INFORMATION_ARCHITECTURE — 정보 구조 (2026-11-01)

## 1. 두 영역
| 영역 | [현재] | [제안] |
|---|---|---|
| 공개 영역 | 없음. 홈(`/`)이 곧 앱 첫 화면 | Landing, Product/Features, How It Works, Demo(MOCK 표시된 샘플 리포트), Pricing, Sign In/Up. SaaS 단계에서만 만든다 |
| 서비스 영역 | 진단(`/`, `/d/<id>`), 과제 기록(`/runs`), 방법과 한계(`/about`) | Overview, Projects, AI Studio, Runs, Analytics, Insights, Reports, Workspace Settings |

**로컬 단계 결정**: 로그인 없는 로컬 도구에 공개 랜딩·요금 페이지를 만들면 동작하지 않는 화면이 된다. 그래서 공개 영역은 SaaS 단계(로드맵 F-SaaS)에서 만든다. 지금 홈의 히어로는 "공개 랜딩 + 앱 첫 화면" 역할을 겸한다.

## 2. 메뉴 — 늘리지 않고 단계적으로
초보자에게는 3개, 기능이 생기는 만큼만 추가한다. 화면이 없는 메뉴는 만들지 않는다.

| 단계 | 주 메뉴 | 비고 |
|---|---|---|
| 지금(Phase 1 후) | 진단 · 과제 기록 · 방법과 한계 · [새 진단] | |
| Foundation F1 [구현됨] | **프로젝트** · 진단 · 과제 기록 · 방법과 한계 · [새 진단] | 프로젝트 = 사이트별 묶음 |
| Core 이후 [제안] | 프로젝트 · 실행 기록 · 문제 · 리포트 · 설정 | "진단"은 프로젝트 안의 동작(AI Studio)으로 들어간다 |
| SaaS [제안] | (워크스페이스 전환) 개요 · 프로젝트 · 실행 기록 · 분석 · 문제 · 리포트 · 설정 | 공개 영역과 분리 |

지시서의 메뉴 이름과 대응: Overview = 개요, Projects = 프로젝트, AI Studio = 프로젝트 안 "새 진단", Runs/Sessions = 실행 기록, Analytics = 분석, Insights = 문제(Findings), Reports = 리포트, Workspace Settings = 설정.
"세션"은 실제 사용자 세션 녹화로 오해될 수 있어 쓰지 않는다. 우리는 에이전트 실행만 기록한다.

## 3. 객체 계층 (Notion·UXtweak·LangSmith 구조를 DETOUR 개념으로)
```
Workspace (팀)                     ← UXtweak Team, Notion Workspace
 └ Project (사이트 하나 = origin)   ← Notion Teamspace에 해당하는 권한 단위
    ├ SiteVersion (측정 시점의 사이트 상태 표시: 날짜·배포 태그)
    ├ TaskSet (과제 묶음, 버전)      ← LangSmith Dataset(versioned)
    ├ Diagnosis (한 번의 진단 = TaskSet × SiteVersion × 조건)  ← LangSmith Experiment
    │   └ Run (과제 1개 실행)        ← LangSmith Trace
    │       └ Step (행동 1개)        ← LangSmith Run(span)
    │           └ Evidence (스크린샷·글자 기록·인용)
    ├ Judgement (판정, 출처: llm_judge)  ┐ LangSmith Feedback(source type)
    ├ HumanReview (검수, 출처: human)     ┘ 원본을 덮지 않는 덧붙임 기록
    ├ Finding (문제, 여러 Run의 증거를 묶음)   ← UXtweak Insight(한 프로젝트에 속함)
    ├ Improvement (개선 작업: 상태·담당)      ← Linear Issue
    └ Comparison (전후 비교: Diagnosis A vs B, 같은 TaskSet)
```

## 4. 탐색 경로 (초보자 기본 흐름)
1. 홈: 주소 입력 → 진단 화면(과제 검토) → 수행 → 리포트.
2. 리포트 → 과제 결과(요약 6칸 → 단계 탐색기 → 판정 근거 → 검수).
3. [구현됨 F1] 리포트·진단 화면 머리의 사이트 이름 → 프로젝트 화면(이 사이트의 진단 이력, 과제 기록, 도달 추이).
4. 프로젝트 → "이 사이트 다시 진단"(주소 미리 채움).

고급 경로: 과제 기록 필터([구현됨] Phase 1) → 단계 화면, [제안] 문제 목록 → 관련 실행 → 개선 작업 → 재측정 비교.

## 5. 상태 설계 원칙 (모든 화면 공통)
| 상태 | 규칙 |
|---|---|
| 빈 상태 | 무엇이 비었는지 + 첫 행동 하나(버튼). 예: "아직 프로젝트가 없습니다. 첫 진단을 하면 사이트별로 자동으로 생깁니다." |
| 로딩·진행 | 서버가 저장한 진행만 보여 준다(가짜 진행률 없음). 2초 확인, 실패 시 재시도 간격을 늘린다 |
| 오류 | 무엇이 실패했는지(관찰·과제 찾기·수행·판정), 끝난 결과는 보존됨, 다시 할 수 있는지와 비용 |
| 완료 | 세 축(수행 끝남·판정 근거·도달)을 따로 |
| 권한 부족 | [SaaS] "이 프로젝트는 보기 전용입니다" + 요청 경로. 버튼은 숨기지 않고 비활성 + 이유 |
| 미구현 | 메뉴·버튼을 만들지 않는다. 문서에만 둔다 |
