# Retrieval 평가 보강 결과 (EXP-002)

입력: `knowledge_rag/results/retrieval_baseline_results.json` (재계산/수정 없이 그대로 사용)

## 전체 평균 지표

| 지표 | 값 |
|---|---|
| mean Recall@5 (기존, 보존) | 0.560 |
| mean Recall@10 (기존, 보존) | 0.785 |
| mean Precision@5 | 0.780 |
| mean Precision@10 | 0.600 |
| mean Hit@5 | 1.000 |
| mean Hit@10 | 1.000 |
| MRR@10 | 0.900 |
| mean max achievable Recall@5 | 0.661 |
| mean max achievable Recall@10 | 0.912 |
| mean normalized Recall@5 | 0.835 |
| mean normalized Recall@10 | 0.850 |

## Query별 상세

| Query | relevant | Recall@5 | norm.Recall@5 | Precision@5 | Hit@5 | Recall@10 | norm.Recall@10 | Precision@10 | Hit@10 | MRR@10 |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| Q01 | 7 | 0.571 | 0.800 | 0.800 | 1 | 1.000 | 1.000 | 0.700 | 1 | 1.000 |
| Q02 | 6 | 0.833 | 1.000 | 1.000 | 1 | 1.000 | 1.000 | 0.600 | 1 | 1.000 |
| Q03 | 4 | 0.750 | 0.750 | 0.600 | 1 | 1.000 | 1.000 | 0.400 | 1 | 1.000 |
| Q04 | 5 | 0.800 | 0.800 | 0.800 | 1 | 1.000 | 1.000 | 0.500 | 1 | 1.000 |
| Q05 | 14 | 0.357 | 1.000 | 1.000 | 1 | 0.714 | 1.000 | 1.000 | 1 | 1.000 |
| Q06 | 12 | 0.083 | 0.200 | 0.200 | 1 | 0.250 | 0.300 | 0.300 | 1 | 0.500 |
| Q07 | 3 | 1.000 | 1.000 | 0.600 | 1 | 1.000 | 1.000 | 0.300 | 1 | 0.500 |
| Q08 | 12 | 0.333 | 0.800 | 0.800 | 1 | 0.750 | 0.900 | 0.900 | 1 | 1.000 |
| Q09 | 12 | 0.417 | 1.000 | 1.000 | 1 | 0.500 | 0.600 | 0.600 | 1 | 1.000 |
| Q10 | 11 | 0.455 | 1.000 | 1.000 | 1 | 0.636 | 0.700 | 0.700 | 1 | 1.000 |

## 일반 Recall@5가 낮아도 retrieval 실패로 보지 않는 사례

- **Q05**: Recall@5=0.357, Precision@5=1.000, normalized Recall@5=1.000 (relevant 총 14개) — Top-5가 전부 relevant(precision_at_5=1.0)인데 relevant 총개수가 K=5보다 훨씬 많아 일반 Recall@5가 낮게 보인다. normalized_recall_at_5가 1.0이면 이는 retrieval 실패가 아니라 K 대비 relevant 개수가 많아 생기는 구조적 한계다.
- **Q09**: Recall@5=0.417, Precision@5=1.000, normalized Recall@5=1.000 (relevant 총 12개) — Top-5가 전부 relevant(precision_at_5=1.0)인데 relevant 총개수가 K=5보다 훨씬 많아 일반 Recall@5가 낮게 보인다. normalized_recall_at_5가 1.0이면 이는 retrieval 실패가 아니라 K 대비 relevant 개수가 많아 생기는 구조적 한계다.
- **Q10**: Recall@5=0.455, Precision@5=1.000, normalized Recall@5=1.000 (relevant 총 11개) — Top-5가 전부 relevant(precision_at_5=1.0)인데 relevant 총개수가 K=5보다 훨씬 많아 일반 Recall@5가 낮게 보인다. normalized_recall_at_5가 1.0이면 이는 retrieval 실패가 아니라 K 대비 relevant 개수가 많아 생기는 구조적 한계다.

## Q06 Failure Case 상세 분석

**Query**: 활성 버튼 레이블 텍스트 배경 대비 / text contrast minimum normal text active button

- relevant 총 12개, Recall@5=0.083, Recall@10=0.250

### Expected relevant (전체)

| chunk_id | source | parent_id | parent_title | Top-10 포함 |
|---|---|---|---|---|
| S01-C-sc-1.4.3-001 | S01 | S01-P-sc-1.4.3 | Success Criterion 1.4.3 Contrast (Minimum) | O |
| S02-C-sc-1.4.3-001 | S02 | S02-P-sc-1.4.3 | Understanding SC 1.4.3 Contrast (Minimum) (Level AA) | X |
| S02-C-sc-1.4.3-002 | S02 | S02-P-sc-1.4.3 | Understanding SC 1.4.3 Contrast (Minimum) (Level AA) | X |
| S02-C-sc-1.4.3-003 | S02 | S02-P-sc-1.4.3 | Understanding SC 1.4.3 Contrast (Minimum) (Level AA) | X |
| S02-C-sc-1.4.3-004 | S02 | S02-P-sc-1.4.3 | Understanding SC 1.4.3 Contrast (Minimum) (Level AA) | X |
| S02-C-sc-1.4.3-005 | S02 | S02-P-sc-1.4.3 | Understanding SC 1.4.3 Contrast (Minimum) (Level AA) | X |
| S02-C-sc-1.4.3-006 | S02 | S02-P-sc-1.4.3 | Understanding SC 1.4.3 Contrast (Minimum) (Level AA) | X |
| S02-C-sc-1.4.3-007 | S02 | S02-P-sc-1.4.3 | Understanding SC 1.4.3 Contrast (Minimum) (Level AA) | O |
| S02-C-sc-1.4.3-008 | S02 | S02-P-sc-1.4.3 | Understanding SC 1.4.3 Contrast (Minimum) (Level AA) | X |
| S02-C-sc-1.4.3-009 | S02 | S02-P-sc-1.4.3 | Understanding SC 1.4.3 Contrast (Minimum) (Level AA) | X |
| S02-C-sc-1.4.3-010 | S02 | S02-P-sc-1.4.3 | Understanding SC 1.4.3 Contrast (Minimum) (Level AA) | X |
| S02-C-sc-1.4.3-011 | S02 | S02-P-sc-1.4.3 | Understanding SC 1.4.3 Contrast (Minimum) (Level AA) | O |

### 실제 Top-10

| rank | chunk_id | source | section_title | relevant? |
|---:|---|---|---|---|
| 1 | S19-C-accessibility-002 | S19 | 버튼의 기능을 설명할 수 있는 텍스트 레이블이 있는 아이콘 버튼에 대체 텍스트를 제공하지 않는다. | X |
| 2 | S02-C-sc-1.4.3-007 | S02 | Understanding SC 1.4.3 Contrast (Minimum) (Level AA) | O |
| 3 | S19-C-usability-005 | S19 | 버튼의 텍스트 레이블은 버튼을 통해 실행되는 기능을 예측할 수 있는 명확한 내용을 동사형으로 제공한다. | X |
| 4 | S19-C-usability-002 | S19 | 버튼과 관련된 사용자 과업, 플로우의 중요도에 따라 버튼 간 위계를 명확하게 구분한다. | X |
| 5 | S19-C-usability-006 | S19 | 아이콘은 중요한 작업에 그리고 반드시 필요한 경우에 사용한다. | X |
| 6 | S01-C-sc-1.4.3-001 | S01 | Success Criterion 1.4.3 Contrast (Minimum) | O |
| 7 | S02-C-sc-1.4.3-011 | S02 | Understanding SC 1.4.3 Contrast (Minimum) (Level AA) | O |
| 8 | S19-C-usability-004 | S19 | 버튼 그룹을 수직으로 배열할 때 최상위 수준의 강조 버튼을 첫 번째로 배치한다. | X |
| 9 | S02-C-sc-1.4.11-011 | S02 | Understanding SC 1.4.11 Non-text Contrast (Level AA) | X |
| 10 | S02-C-sc-1.4.11-022 | S02 | Understanding SC 1.4.11 Non-text Contrast (Level AA) | X |

### 누락된 expected 항목(Top-10에 없음)

| chunk_id | source | parent_id | parent_title |
|---|---|---|---|
| S02-C-sc-1.4.3-001 | S02 | S02-P-sc-1.4.3 | Understanding SC 1.4.3 Contrast (Minimum) (Level AA) |
| S02-C-sc-1.4.3-002 | S02 | S02-P-sc-1.4.3 | Understanding SC 1.4.3 Contrast (Minimum) (Level AA) |
| S02-C-sc-1.4.3-003 | S02 | S02-P-sc-1.4.3 | Understanding SC 1.4.3 Contrast (Minimum) (Level AA) |
| S02-C-sc-1.4.3-004 | S02 | S02-P-sc-1.4.3 | Understanding SC 1.4.3 Contrast (Minimum) (Level AA) |
| S02-C-sc-1.4.3-005 | S02 | S02-P-sc-1.4.3 | Understanding SC 1.4.3 Contrast (Minimum) (Level AA) |
| S02-C-sc-1.4.3-006 | S02 | S02-P-sc-1.4.3 | Understanding SC 1.4.3 Contrast (Minimum) (Level AA) |
| S02-C-sc-1.4.3-008 | S02 | S02-P-sc-1.4.3 | Understanding SC 1.4.3 Contrast (Minimum) (Level AA) |
| S02-C-sc-1.4.3-009 | S02 | S02-P-sc-1.4.3 | Understanding SC 1.4.3 Contrast (Minimum) (Level AA) |
| S02-C-sc-1.4.3-010 | S02 | S02-P-sc-1.4.3 | Understanding SC 1.4.3 Contrast (Minimum) (Level AA) |

### 근거가 있는 실패 원인

- **korean_english_mismatch**: expected relevant chunk 12개 중 11개가 S02(영어 전용 W3C 'Understanding' 문서), 1개가 S01(영어 전용 WCAG 원문)이다. retrieval_query의 핵심 개념어인 '대비'(한글)는 영어 원문 raw_text에 그대로 나타나지 않고, 병기된 영어 구절('contrast', 'minimum')과 derived_tags/topics로만 연결될 수 있다.
- **ranking_issue**: relevant chunk가 top-10 안에 3개 있지만 최상위 순위는 2위다. 그보다 높은 순위는 ['S19'] source의 non-relevant chunk가 차지하고 있다 — BM25가 relevant 문서의 희소 매칭 토큰보다 non-relevant 문서의 고빈도 공유 토큰(예: 질의에 포함된 '버튼')에 더 높은 점수를 준 것으로 보인다.

### 검토했지만 근거를 찾지 못해 분류하지 않은 원인

- **lexical_mismatch**: 질의에 실제로 등장하는 표면 토큰(버튼/텍스트/레이블 등)이 관련 없는 문서에도 그대로 있어 오히려 과매칭을 일으켰다 — 이는 korean_english_mismatch/ranking_issue로 이미 설명되므로 별도 원인으로 추가 분류하지 않았다.
- **terminology_mismatch**: 질의 용어와 relevant 문서 용어가 서로 다른 한국어 동의어/이형태를 쓰는 사례는 확인되지 않았다(비교 대상 relevant 문서가 애초에 한국어가 아닌 영어 원문이라, 이 범주가 적용되는 근거를 찾지 못했다).
- **metadata_tag_mismatch**: S01/S02의 1.4.3 관련 chunk에는 derived_tags/topics에 'text_contrast'가 실제로 포함돼 있어(색인에도 반영됨), 태그 자체가 없거나 잘못된 것은 아니다. top-10에 일부 relevant chunk(3개)가 포함된 것도 이 태그 덕분일 가능성이 있다 — 따라서 metadata/tag mismatch로 분류할 근거가 없다.