# TECHNICAL_ARCHITECTURE — 기술 구조 (2026-11-01)

## 1. [현재]
- Flask 3 + Jinja 서버 렌더링, 순수 CSS·JS(빌드 없음), Python Playwright(Chromium), OpenAI SDK(Responses API), fake provider.
- 작업: 프로세스 안 단일 데몬 스레드 + 큐(`diagnosis.Worker`). 서버를 재시작하면 진행 중 진단은 '중단됨'으로 복구된다.
- 저장: 파일 JSON(원자적 저장), PNG.
- 진행 표시: 2초 상태 API 폴링 + 부분 HTML 교체.
- 레거시 경로 `/analyze`, `/run-task`, `/api/*`가 함께 있다(06 T08). 별도 React 미리보기 `frontend_preview`는 서비스 진입점이 아니다.

## 2. 단계별 목표 구조
| 단계 | 구성 | 바뀌는 것 |
|---|---|---|
| 로컬(지금~Core) | Flask 단일 프로세스, SQLite(`data/detour.db`) 메타데이터 + JSON/PNG 증거, 데몬 작업 스레드 | F1에서 SQLite 추가[구현됨] |
| 팀 로컬/사내 | 같은 구조 + 인증(세션 쿠키·CSRF), 역할 검사, 백업 | 계정 테이블 사용 시작 |
| SaaS | 웹(Flask/Gunicorn) ↔ 작업자(별도 프로세스, 내구 큐: Postgres 기반 또는 Redis) ↔ 브라우저 샌드박스(컨테이너, 이그레스 제한). PostgreSQL + 객체 저장소(증거). 공개 영역은 같은 앱의 별도 블루프린트 | 작업 내구성, 사용자 격리, 감사 로그 |

## 3. 모듈 경계 ([제안], 기존 모듈 유지)
```
web (routes, templates)          → 화면·폼·권한 검사
application services             → diagnosis(진단 흐름), platform_db(프로젝트·색인)[구현됨], reviews, findings...
agents                           → observer, task_discovery, task_validator, path_executor, outcome_judge, step_friction_analyzer
infrastructure                   → llm_client(상한), browser_safety, storage(JSON·SQLite)
```
레거시 경로는 회귀 테스트를 유지한 채 공통 서비스 호출로 정리한다. 기능을 지우지 않는다.

## 4. 결정 기록
- **SQLite 도입(F1)**:
  - 근거:
    - 표준 라이브러리라 의존성이 늘지 않는다.
    - 트랜잭션·스키마 버전을 쓸 수 있다.
    - 프로젝트별 집계·필터 쿼리를 할 수 있다.
    - 파일 하나라 백업이 쉽다.
  - 한계: 동시 쓰기가 많은 다중 사용자 서비스에는 맞지 않는다. 이 단계에서 PostgreSQL로 옮긴다. SQL은 표준 범위만 쓴다(UPSERT `ON CONFLICT`는 양쪽에서 동작).
  - 증거 JSON은 옮기지 않는다. 지금 코드(결과 화면·판정)가 그대로 읽고, DB는 색인과 소유 관계만 가진다.
- **색인 방식**: 쓰기 경로(진단 작업 스레드)를 건드리지 않는다. 화면을 열 때 수정 시각을 보고 바뀐 기록만 다시 색인한다. 기존 코드와 충돌하지 않고, DB를 다시 만들 수 있다.
- **프런트엔드**: React 전환 없이 Jinja + 점진적 향상(Phase 1 단계 탐색기와 같은 방식)으로 간다. 복잡한 상호작용(코파일럿 패널 등)만 작은 JS 모듈로 만든다.

## 5. 관측성 [제안]
- 요청 로그(경로·상태·시간, 개인정보 제외), LLM 사용량(`llm_usage.jsonl` → DB UsageEvent), 작업 지연·실패율, 판정기 버전별 판정 불가 비율.
