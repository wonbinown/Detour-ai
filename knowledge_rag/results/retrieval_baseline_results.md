# Retrieval Baseline 결과 (BM25)

- corpus: child 154개, parent 89개
- 실행한 Query: 10개 (retrieval_test_cases.json 원본 그대로)
- 검색 방식: BM25Okapi (rank_bm25), lexical tokenizer (no morphological analysis)
- 인덱싱한 필드: section_title, derived_tags, topics, raw_text

| 지표 | 값 |
|---|---|
| mean Recall@5 | 0.560 |
| mean Recall@10 | 0.785 |

## Query별 결과

| query_id | relevant 개수 | Recall@5 | Recall@10 |
|---|---:|---:|---:|
| Q01 | 7 | 0.571 | 1.000 |
| Q02 | 6 | 0.833 | 1.000 |
| Q03 | 4 | 0.750 | 1.000 |
| Q04 | 5 | 0.800 | 1.000 |
| Q05 | 14 | 0.357 | 0.714 |
| Q06 | 12 | 0.083 | 0.250 |
| Q07 | 3 | 1.000 | 1.000 |
| Q08 | 12 | 0.333 | 0.750 |
| Q09 | 12 | 0.417 | 0.500 |
| Q10 | 11 | 0.455 | 0.636 |

각 Query의 Top-5/Top-10 chunk_id, 그 parent, related_parent_ids 전체 목록은
`retrieval_baseline_results.json`에 있다.