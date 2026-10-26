# PRODUCT_IDENTITY — DETOUR AI가 무엇이고 무엇이 아닌가

## 한 문장
DETOUR AI는 웹사이트에서 사용자가 달성하려는 목표를 발견하고, 독립 AI 에이전트로 그 목표 수행을 실험해,
실제 사용자가 겪을 수 있는 어려움의 **후보**를 근거와 함께 찾는 AI UX Intelligence 시스템이다.

## 핵심 질문
"AI가 웹사이트에서 어려움을 겪었다는 사실을 실제 UX 문제의 근거로 사용할 수 있는가?"
초기 실험에서 사람과 AI는 같은 목표에서 다른 경로를 보였다(사람은 시각 배치·습관, A11y 기반 에이전트는 구조화 텍스트).
그래서 DETOUR AI는 "AI에게 쉬운 사이트 = 사람에게 쉬운 사이트"를 가정하지 않는다.

## 네 기둥
| 기둥 | 의미 | 현재 코드 |
|---|---|---|
| Site Understanding | 사이트 목적·기능·사용자 역할 파악 | 첫 화면 관찰(`observer`)만. Capability/Persona Discovery는 미구현(P1) |
| Goal-oriented Exploration | 대표 과제 발견 + 독립 에이전트가 실제 UI로 수행 | `task_discovery`, `task_validator`, `path_executor` |
| Evidence-based UX Analysis | 어려움을 원본 행동 기록·화면에 연결 | Step 로그·스크린샷, `outcome_judge`(판정·원인 분류), `step_friction_analyzer`(휴리스틱) |
| Human-aligned Evaluation | AI 결과가 사람의 어려움을 얼마나 반영하는지 검증 | 미구현(P2). 사람 데이터 없음 |

## 지키는 것
- 관찰과 추론 분리, Discovery·Executor 정보 분리, 원본 Evidence 보존
- 에이전트 자기평가와 독립 판정 분리, 에이전트 오류와 UX 후보 분리
- 사람 데이터 없이 인간 대변성 주장 금지, 검증 안 된 점수를 객관 점수처럼 쓰지 않기
- 여러 사이트에 같은 파이프라인, 근거 없는 개선안 금지

## DETOUR AI가 아닌 것
- 스크린샷을 LLM에 보내 개선안을 받는 서비스
- "에이전트가 성공했으니 사람도 쉽다"고 말하는 도구
- 검증되지 않은 UX 점수 계산기
