# EXPERIMENT_PROTOCOL — 초안(아직 실행 불가, P3)

## 통제할 조건 (실행마다 기록)
Task(goal·success_criteria 버전), start_url, 브라우저·viewport(1280×800), 모델 ID·provider, 실행 예산(MAX_STEPS 8, 240초),
판정 기준(judge_version), 네트워크 정책, 실행 일시(사이트 상태 변화 대비), 반복 번호. 조건 순서는 무작위화한다.

## 현재 자동 기록되는 것
path_result.json(model, steps, timing, safety, final_state), judgement.json(verdict, criteria, classification, human_review),
friction_result.json(scoring_version, metric_definitions, task_outcome).

## 아직 없는 것
관찰 모드 변수, 반복·무작위화 러너, 사람 세션 수집, 조건별 집계·통계 스크립트.

## 사람 데이터 원칙
동의 받은 참가자만, 입력값·개인정보 미저장, Synthetic/Mock 데이터는 파이프라인 테스트용으로만 쓰고 결과에 그렇게 표시한다.
사람 데이터가 없으면 RQ4/RQ5 결론은 보류한다.

## 판정 검수
`python -m src.outcome_judge --export review.csv` → 사람이 human_verdict 칸을 채운다(Judge 정확도 측정용).
