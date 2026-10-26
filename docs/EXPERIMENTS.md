# EXPERIMENTS

실제로 실행한 실험과 그 결과만 기록한다. EXP 번호는 계속 누적하고, 기존 항목은 덮어쓰지 않는다.

---

## EXP-001 — BM25 Retrieval Baseline

**목적**: `knowledge_chunks.jsonl`(154개 child)을 대상으로 dense embedding 없이 어휘 기반(BM25) retrieval baseline을 구현하고, 기존 synthetic Query 10개로 Recall@5/Recall@10을 측정한다.

**사용한 입력 파일**
- `data/DETOUR_UX_Knowledge_RAG_v01_minimum_corpus.zip` 내부:
  - `knowledge_chunks.jsonl` (154개)
  - `knowledge_parents.jsonl` (89개, child→parent→related_parent_ids 확장용)
  - `retrieval_test_cases.json` (Query 10개, `expected_relevant_sections`를 ground truth로 사용)

**방법**
- `rank_bm25.BM25Okapi`로 색인.
- 검색 대상 텍스트 = `section_title` + `derived_tags` + `topics` + `raw_text` 이어붙인 것.
- 토크나이저: 소문자 라틴/숫자 연속 구간(`[a-z0-9]+`) + 한글 음절 연속 구간(`[가-힣]+`). 형태소 분석 없음.
- Query 텍스트는 각 case의 `retrieval_query` 필드(한국어+영어 병기 문자열)를 그대로 사용.
- Ground truth = 각 Query의 `expected_relevant_sections[].relevant_chunk_ids` 전체 합집합.

**실행 조건**
- corpus는 zipfile로 읽기만 하고 디스크에 영구 추출하지 않음. corpus/Query/expected relevance 수정 없음(zip MD5 해시 실행 전후 동일: `a36020fb8047e2e6807d2c885194846a`).
- 이 환경의 디스크 여유공간이 8.7GB(457GB 중 449GB 사용 중)로 확인되어, corpus가 이미 준비해 둔 `intfloat/multilingual-e5-small` tokenizer 기반 dense embedding 대신 추가 설치 용량이 거의 없는 BM25(`rank_bm25`, 약 12MB)를 선택함(상세 이유는 `DECISIONS.md` 참고).

**계산한 지표**: Recall@5, Recall@10 (일반 정의: 검색된 상위 K개 중 relevant 개수 / 전체 relevant 개수).

**Query별 결과**

| Query | retrieval_query(요약) | relevant 개수 | Recall@5 | Recall@10 |
|---|---|---:|---:|---:|
| Q01 | 문의 링크 주행동 강조 / primary action prominence | 7 | 0.571 | 1.000 |
| Q02 | 반복되는 링크 텍스트 목적 / repeated generic link text purpose | 6 | 0.833 | 1.000 |
| Q03 | 동등해 보이는 주요 버튼 행동위계 / multiple primary buttons | 4 | 0.750 | 1.000 |
| Q04 | 중요 요소 최초 화면 아래 배치 / important task below viewport | 5 | 0.800 | 1.000 |
| Q05 | 포인터 타겟 크기 최소 간격 / pointer target size minimum spacing | 14 | 0.357 | 0.714 |
| Q06 | 활성 버튼 레이블 텍스트 배경 대비 / text contrast minimum normal text active button | 12 | 0.083 | 0.250 |
| Q07 | 키보드 포커스 가시성 버튼 / keyboard focus visible button | 3 | 1.000 | 1.000 |
| Q08 | 폼 오류 위치 안내 요약 필드 연결 / error identification suggestion summary | 12 | 0.333 | 0.750 |
| Q09 | 처리중 완료 되돌림 반복 클릭 / action feedback waiting progress status | 12 | 0.417 | 0.500 |
| Q10 | 불필요 단계 반복 메뉴 재방문 되돌아가기 / repeated navigation backtracking | 11 | 0.455 | 0.636 |

**전체 평균 결과**: mean Recall@5 = **0.560**, mean Recall@10 = **0.785**.

**관찰된 실패 사례**
- Q06이 가장 낮음(Recall@5=0.083, Recall@10=0.250). ground truth 12개 중 11개가 영어 전용 source(S02 "Understanding SC 1.4.3 Contrast (Minimum)")인데, 실제 Top-10은 한국어 KRDS(S19) 버튼 레이블/위계 관련 chunk가 다수를 차지함 — 상세 원인 분석은 아직 하지 않았고(정성적 관찰만), `NEXT_STEPS.md`에 다음 작업으로 등록함.
- Recall@5가 낮은 Q05/Q09/Q10은 ground truth 개수(14/12/11)가 K=5보다 훨씬 많아서 생기는 구조적 한계일 가능성이 있음 — 이것이 실제 검색 실패인지, 아니면 K 대비 relevant가 많아서 생기는 정상적 한계인지는 이번 실험에서 구분하지 않았다(Precision/normalized Recall 등 보강 지표 계산 필요, `NEXT_STEPS.md` 참고).

**다음 실험**: Precision@K/Hit@K/MRR/maximum achievable Recall@K/normalized Recall@K를 추가 계산하고, Q06을 실패 원인별로 분류하는 정밀 분석이 필요함 → EXP-002로 진행 예정(작업 시작 전 상태는 `NEXT_STEPS.md`에 기록).

---

## EXP-002 — BM25 Retrieval Evaluation & Q06 Failure Analysis

**목적**: EXP-001의 raw Recall@K만으로는 "relevant 개수가 K보다 많아서 낮아 보이는 Recall"과 "실제 retrieval 실패"를 구분할 수 없었다. 기존 BM25 baseline 결과를 재계산하지 않고, 거기서 추가 지표(Precision/Hit/MRR/최대 가능 Recall/normalized Recall)를 계산하고 Q06을 실패 원인별로 분석한다.

**사용한 입력 파일**
- `knowledge_rag/results/retrieval_baseline_results.json` (EXP-001 산출물, 그대로 사용 — 이 안의 `top_5`/`top_10`/`relevant_chunk_ids`/`recall_at_5`/`recall_at_10` 값을 재계산 없이 그대로 씀)
- `data/DETOUR_UX_Knowledge_RAG_v01_minimum_corpus.zip`(읽기 전용) — Q06의 "누락된 expected 항목"의 parent/source 이름을 보여주기 위한 조회 용도로만 사용

**기존 baseline을 수정했는지 여부**: 수정하지 않음.
- `knowledge_rag/retrieval_baseline.py` 무수정.
- corpus zip MD5 해시가 이번 작업 전후로 동일: `a36020fb8047e2e6807d2c885194846a`.
- `retrieval_test_cases.json`의 Query/expected relevance도 재사용만 하고 수정하지 않음.
- 새 스크립트 `knowledge_rag/retrieval_analysis.py`를 별도로 추가해서 처리함(기존 스크립트는 손대지 않음).

**계산한 평가 지표** (Query별, K=5/10 각각)
- `relevant_retrieved_at_K`(Top-K 중 실제 relevant 개수)
- `precision_at_K` = relevant_retrieved_at_K / K
- `hit_at_K` = Top-K 안에 relevant가 1개라도 있으면 1, 없으면 0
- `max_achievable_recall_at_K` = min(K, relevant 총개수) / relevant 총개수
- `normalized_recall_at_K` = relevant_retrieved_at_K / min(K, relevant 총개수)
- `mrr_at_10` = Top-10 안에서 처음 나온 relevant의 순위(1-based)의 역수. (이번 10개 Query는 전부 Top-10 안에 relevant가 있어 이 값이 진짜 MRR과 동일함 — 상세는 `knowledge_rag/retrieval_analysis.py` docstring 참고)
- 기존 `recall_at_5`/`recall_at_10`은 그대로 보존(재계산하지 않음).

**Query별 결과**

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

**전체 평균 결과**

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

Hit@5=Hit@10=1.000: 10개 Query 전부 Top-5(따라서 Top-10에도) 안에 relevant가 최소 1개는 있었다. Q05/Q09/Q10은 normalized Recall@5=1.000, Precision@5=1.000으로, Top-5가 전부 relevant인데도 relevant 총개수(14/12/11개)가 K=5보다 훨씬 많아 raw Recall@5가 낮게 보였을 뿐이다 — **retrieval 실패로 해석하지 않는다.**

**Q06 Failure Analysis**

Query: "활성 버튼 레이블 텍스트 배경 대비 / text contrast minimum normal text active button" (relevant 12개, Recall@5=0.083, Recall@10=0.250 — 전체 Query 중 최저).

- relevant 12개 중 11개가 S02("Understanding SC 1.4.3 Contrast (Minimum)"), 1개가 S01(WCAG 1.4.3 원문) — 전부 영어 전용 source.
- 실제 Top-10은 S19(KRDS 한국어 버튼 가이드, 레이블/위계/아이콘 관련) chunk가 1~5위 중 4개를 차지했고, relevant chunk는 2위/6위/7위에만 등장(3개). 나머지 9개 relevant chunk(S02의 다른 단락들)는 Top-10 밖으로 밀려남 — 상세 비교표는 `knowledge_rag/results/retrieval_analysis.md`.

**확인된 실패 원인** (근거 있는 것만)
- **korean_english_mismatch**: retrieval_query의 핵심 개념어 "대비"(한글)가 relevant 문서(S01/S02, 영어 원문)의 raw_text에 그대로 나타나지 않는다. 병기된 영어 구절("contrast", "minimum")과 `derived_tags`/`topics`(예: `text_contrast`)로만 연결될 수 있다.
- **ranking_issue**: relevant chunk가 Top-10 안에 3개 있었지만(즉 완전히 못 찾은 게 아니라 순위가 밀림), "버튼"이라는 고빈도 공유 토큰 때문에 relevant와 무관한 S19 chunk들이 BM25 점수에서 더 높게 나왔다.
- **검토했지만 근거 없어 제외**: `lexical_mismatch`(위 두 원인으로 이미 설명됨), `terminology_mismatch`(비교 대상이 애초에 한국어가 아닌 영어 원문이라 적용 근거 없음), `metadata_tag_mismatch`(관련 chunk에 `text_contrast` 태그가 실제로 있고 색인에도 반영돼 있어, 태그 부재가 원인이 아님).

**해석**: BM25는 순수 어휘 매칭이라 (1) 질의 언어와 문서 언어가 다르면 핵심 개념어가 아예 매칭되지 않고, (2) 도메인 공통 고빈도 단어("버튼")가 있으면 그 단어를 포함한 무관한 문서가 진짜 relevant 문서보다 높은 점수를 받을 수 있다. 이 두 가지는 EXP-001에서 세운 baseline의 구조적 한계이지, 구현 버그가 아니다.

**다음 실험 후보** (아직 실행하지 않음, 계획만)
- Dense embedding(예: `intfloat/multilingual-e5-small`) 기반 retrieval과 BM25 비교 실험 — 디스크 여유공간 확보 후 진행.
- BM25 자체 개선(예: 질의 확장, 동의어 사전 추가 등) 실험.
- Hybrid retrieval(BM25 + dense) 실험.

