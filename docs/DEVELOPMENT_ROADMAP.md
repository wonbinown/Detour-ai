# DEVELOPMENT_ROADMAP

> 2026-10-29부터 기능 우선순위는 `docs/product/BACKLOG.md`가 정한다(D-019). 이 표는 기술 단계의 이력으로 남긴다.

기준: Full System Development Master Prompt v1.0, 감사 보고서(2026-10-26). 상태는 `IMPLEMENTATION_STATUS.md`.
원칙: 독립 성공 판정·실패 분류를 RAG·프런트 고도화보다 먼저. 실행된다 ≠ 연구 가설이 검증됐다.

| 순서 | 단계 | 목표 | 상태 | 완료 기준 |
|---|---|---|---|---|
| 1 | P0 | 환경·테스트 복구 | 완료(Locally Tested) | 전체 테스트 재현 |
| 2 | P0 | 브라우저 보안·위험 행동 차단 | 완료(Locally Tested) | SSRF·리다이렉트·쓰기·위험 클릭 실제 브라우저 테스트 |
| 3 | P0 | 결과·점수·요약 오류 수정 | 완료(Locally Tested + 실데이터 재계산) | 실패 실행 '도달' 0건, 종합 점수 미산출 |
| 4 | P0 | Task Validator·Outcome Judge·실패 분류 | 완료(Mock E2E) / Live 미검증 | 정보 분리 검증, 사람 검수 내보내기 |
| 5 | P1 | Observer 다중 상태 + State Graph(SQLite/JSON) | Not Started | 스크롤·hover·모달·탭 상태 별도 Observation ID, 관찰 예산 |
| 6 | P1 | Capability(Advertised/Reachable/Verified/Blocked/Unobserved) / Persona Discovery | Not Started | 서로 다른 유형 사이트 3곳 이상, 미확인 기능은 Unobserved |
| 7 | P1 | Task Discovery 일반화(사이트 중립 프롬프트, 다중 페이지, 반복 안정성) | Not Started | python.org 예시 제거, 3회 반복 일치율 보고 |
| 8 | P1 | Executor 행동 확장(hover/scroll/back/forward/tab/modal/안전 입력) | Not Started | 행동마다 Gateway 적용, fixture 테스트 |
| 9 | P1 | 관찰 모드 통합(viewport-only text / A11y / Full Vision / Progressive / Action-conditioned) | Not Started | 같은 행동 도구·정책에서 관찰만 교체, 화면 밖 정보 누출 테스트 |
| 10 | P2 | 공통 Journey Schema + Human Logger | Not Started | 사람·에이전트 같은 필드, 동의 기반, 입력값 미저장 |
| 11 | P2 | UX Finding(관찰·행동·추론·대안 설명·검증 상태) 재설계 | Not Started | Agent Error와 Finding 분리 객체 |
| 12 | P2 | RAG 통합(BM25 재사용, 출처 유형 구분, 적용성 판단) | Not Started | Finding→쿼리→지침→적용 판단→근거 없음 처리 |
| 13 | P2 | 근거 기반 Recommendation | Not Started | Evidence ID·지침 출처 필수 |
| 13b | P2 | 관련 연구·서비스 비교(GTA, Mind2Web, Auto-Intent, WebVoyager, VisualWebArena, UXAgent, AgentA/B 등) | Not Started | **원문 확인 후** 작성(미확인 내용 기재 금지) |
| 14 | P3 | Human-Agent 실험 프레임워크(조건 통제, 반복·무작위화, 통계) | Not Started | EXPERIMENT_PROTOCOL 실행 가능 |
| 15 | P3 | 통합 결과 UI·보고서(React 포함) | 부분(Jinja) | 문제→Step·화면 영역 이동 |
| 16 | Final | 통합 E2E·결함 수정·최종 평가 | Not Started | Live E2E 포함 |

## 외부 조건으로 막힌 것
- 실제 LLM 실행: OPENAI_API_KEY·OPENAI_MODEL(사용자 계정) + 비용 승인
- RQ4/RQ5 연구 검증: 실제 참가자 데이터
