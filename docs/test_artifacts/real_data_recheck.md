# 기존 실제 실행 데이터 재계산 (v0.1 → v0.2)

생성: `python tools/recheck_existing_runs.py` · 원본: `data/path_runs`, `data/friction_analysis`(2026-09, Gemini 실행) · LLM 호출 없음(저장된 Step 지표 재사용). 과거 실행에는 final_state와 성공 기준이 없어 **독립 판정은 적용하지 못했다** (완료 여부는 Executor 자기 판정 기준).

| run | host | status | steps | F v0.1 | F v0.2 | Nav v0.1 | Nav v0.2 | 되돌아감 v0.1→v0.2 | 같은 URL | '도달' 주장 v0.1→v0.2 | composite |
|---|---|---|---|---|---|---|---|---|---|---|---|
| 20260922T031401108421Z_1 | www.python.org | success | 2 | 25 | 25 | 100 | 100 | 0→0 | 0 | True→False | computed_heuristic_unvalidated |
| 20260922T052455524579Z_7 | chobopark.tistory.com | success | 2 | 43 | 43 | 100 | 100 | 0→0 | 0 | True→False | computed_heuristic_unvalidated |
| 20260922T052809966565Z_2 | stock.naver.com | success | 1 | 30 | 30 | 100 | 100 | 0→0 | 0 | False→False | computed_heuristic_unvalidated |
| 20260922T053608674720Z_9 | stock.naver.com | success | 1 | 39 | 39 | 100 | 100 | 0→0 | 0 | False→False | computed_heuristic_unvalidated |
| 20260922T083105019903Z_a | material-fair.com | success | 2 | 21 | 21 | 100 | 100 | 0→0 | 0 | True→False | computed_heuristic_unvalidated |
| 20260922T083352902576Z_e | material-fair.com | success | 2 | 22 | 22 | 100 | 100 | 0→0 | 0 | True→False | computed_heuristic_unvalidated |
| 20260922T084104626073Z_0 | react.dev | success | 1 | 46 | 46 | 100 | 100 | 0→0 | 0 | False→False | computed_heuristic_unvalidated |
| 20260922T084134628485Z_8 | www.python.org | success | 2 | 24 | 24 | 100 | 100 | 0→0 | 0 | True→False | computed_heuristic_unvalidated |
| 20260922T084358726212Z_5 | www.jobkorea.co.kr | repeated_action_detected | 2 | 36 | None | 77 | 89 | 1→0 | 1 | True→False | withheld_task_not_completed |
| 20260923T071503675742Z_3 | stock.naver.com | success | 4 | 40 | 38 | 82 | 94 | 1→0 | 1 | True→False | computed_heuristic_unvalidated |
| 20260923T071842909912Z_3 | www.rebodis.com | finished_failure | 3 | 44 | None | 65 | 89 | 2→0 | 2 | True→False | withheld_task_not_completed |
| 20260923T072924055245Z_2 | www.upsdata.co.kr | success | 3 | 29 | 29 | 97 | 97 | 0→0 | 0 | True→False | computed_heuristic_unvalidated |
| 20260923T073233898695Z_7 | www.naver.com | success | 2 | 18 | 18 | 100 | 100 | 0→0 | 0 | True→False | computed_heuristic_unvalidated |
| 20260928T102106005846Z_1 | www.kmooc.kr | finished_failure | 2 | 20 | None | 88 | 100 | 1→0 | 1 | False→False | withheld_task_not_completed |
| 20260928T102936171608Z_1 | www.naver.com | success | 2 | 18 | 18 | 100 | 100 | 0→0 | 0 | True→False | computed_heuristic_unvalidated |

- 실행 15건 중 실패 3건: v0.1은 그중 2건에 '완료 지점에 도달'을 썼고, v0.2는 0건.
- 실패 실행의 종합 friction: v0.1 [36, 44, 20] → v0.2 [None, None, None](산출 안 함).
- 되돌아감 횟수가 바뀐 실행: 4건.
