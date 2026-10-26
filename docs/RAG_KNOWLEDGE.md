# RAG_KNOWLEDGE — 현재 상태 (미통합)

- 코드: `knowledge_rag/retrieval_baseline.py`(rank_bm25 BM25Okapi, 정규식 토크나이저), `retrieval_analysis.py`
- Corpus: `data/DETOUR_UX_Knowledge_RAG_v01_minimum_corpus.zip` — child 154 / parent 89. 출처: WCAG 2.2, Understanding WCAG 2.2,
  W3C COGA, GOV.UK Button, GOV.UK Error summary, KRDS 버튼. **수집 스크립트는 저장소에 없음**(결과물만 존재).
- 평가: synthetic query 10개(EXP-001/002) — R@5 0.560, R@10 0.785, MRR@10 0.900. 기능 검증 자료로만 보존.
- 파이프라인 연결: 없음. RAG는 Finding을 설명하는 Knowledge Layer로만 통합한다(P2) — 발견 엔진이 아니다.
- 통합 시 필수: 출처 유형 구분(Normative Standard / Accessibility Guidance / Design Recommendation / Research Evidence /
  DETOUR Rule Candidate), 적용 가능성 판단, 근거 없으면 "관련 지침 없음" 반환, 원문 버전·출처 보존.
- 2026-10-26 기준 corpus zip 무결성 재확인은 하지 않았다(다음 RAG 작업 시작 시 확인).
