# LIMITATIONS — 지금 말할 수 없는 것 (2026-10-26)

1. **실제 LLM으로 실행된 v0.2 결과가 없다.** 모든 v0.2 검증은 로컬 fixture + 결정적 fake LLM이다(model=fake-deterministic).
2. Executor는 텍스트 DOM만 보고(스크린샷 미사용), 화면 밖 요소도 본다 → 사람의 관찰 조건과 다르다. 클릭만 가능하다.
3. 관찰은 시작 페이지 첫 viewport 기준이다(스크롤·메뉴·모달 상태 미수집).
4. Outcome Judge는 LLM 판단 + 인용문 문자열 검증이다. 사람 판정 대비 정확도는 측정하지 않았다. 최종 화면 텍스트는 8,000자까지만 본다.
5. 실패 원인 분류는 규칙 기반이며, potential_ux_friction은 낮은 확신의 후보다. perception_error와 UX 문제를 구분할 근거는 아직 없다.
6. Friction 지표 가중치는 임의다(heuristic_v0.2, validated_human_metric=false).
7. Task Validator의 위험 행동·유출 판정은 키워드·문자열 일치 휴리스틱이다.
8. 과거(9월) 실행에는 final_state·성공 기준이 없어 독립 판정을 소급 적용할 수 없다.
9. 사람 행동 데이터가 없다 → Human-Agent 비교, RQ4/RQ5는 불가.
10. 보안 한계는 SECURITY.md(DNS rebinding, WebSocket, GET 쓰기).
11. React frontend_preview는 v0.2 응답(판정·실패 분류)을 표시하지 않는다.
