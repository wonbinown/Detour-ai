# RAG_KNOWLEDGE — 현재 상태 (최소 통합, D-043)

- 코드: `knowledge_rag/retrieval_baseline.py`(rank_bm25 BM25Okapi, 정규식 토크나이저), `retrieval_analysis.py` — 실험용, 그대로 보존.
- Corpus: `data/DETOUR_UX_Knowledge_RAG_v01_minimum_corpus.zip` — child 154 / parent 89. 출처: WCAG 2.2, Understanding WCAG 2.2,
  W3C COGA, GOV.UK Button, GOV.UK Error summary, KRDS 버튼. **수집 스크립트는 저장소에 없음**(결과물만 존재). USWDS·GOV.UK 다른 컴포넌트는 없다.
- 2026-11-04 corpus zip 무결성 재확인: `checksums.sha256` 126/126 일치, zip MD5 `a36020fb8047e2e6807d2c885194846a`(EXP-001 기록과 동일).
- 평가: synthetic query 10개(EXP-001/002) — R@5 0.560, R@10 0.785, MRR@10 0.900. 기능 검증 자료로만 보존.

## 서비스 연결 (2026-11-04, D-043)
- 카드: `tools/build_ux_cards.py`가 corpus에서 원문을 글자 그대로 옮겨 `src/knowledge/ux_cards_v01.json`(카드 10개, 색인 chunk 21개)을 만든다.
  `.vercelignore`가 `data/`·`knowledge_rag/`를 빼므로 서비스는 이 파일만 읽는다. 카드를 바꾸면 이 도구를 다시 실행한다.
- 검색: `src/guidelines.py` — baseline과 같은 토크나이저·색인 필드, rank_bm25 0.2.2와 같은 BM25Okapi 식(점수 일치 테스트). 승인 카드만 색인한다.
- 연결: 발견(code) → BM25 상위 5 → 카드 적용 범위·요소 종류 → 필요 증거 대조 → 최대 2장. 맞는 카드가 없으면 '관련 지침 없음'과 이유.
- RAG는 발견을 설명하는 근거층이다 — 발견을 만들지 않고, 위반을 판정하지 않으며, LLM 생성 권고도 아직 없다(권고는 카드의 DETOUR 문장).
- 출처 유형 구분: 규범 기준(WCAG SC) / 접근성 지침(W3C 노트) / 디자인 시스템 권고. 법적 의무는 판단하지 않는다.

## 다음
- 카드 사람 전문가 검토, 정답 없음 질의를 포함한 연결 정확도 측정(무근거 연결률).
- corpus v02: 현재 '관련 지침 없음'인 발견에 필요한 출처(WCAG 2.4.11·3.2.5, GOV.UK Links)부터 좁게 추가 — 수집 스크립트 재구축 필요.
- 증거 확장: 링크 문맥·버튼 모양·현재 위치 표시를 관찰에서 모으면 '증거 부족'이 줄어든다.
