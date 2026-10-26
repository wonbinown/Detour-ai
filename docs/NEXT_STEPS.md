# NEXT_STEPS

> 2026-10-26: 전체 개발 로드맵과 현재 상태는 `docs/DEVELOPMENT_ROADMAP.md`, `docs/IMPLEMENTATION_STATUS.md`가 기준이다. 이 문서는 RAG 실험 세부 항목만 관리한다.

아직 수행하지 않은 작업만 관리한다. 완료되면 이 문서에서 제거하고 `PROGRESS.md`/`EXPERIMENTS.md`로 옮긴다.

## UX Knowledge RAG — EXP-003 Dense Retrieval Baseline (실행 보류, 아직 미완료)

EXP-002(`docs/EXPERIMENTS.md`, Q06 failure analysis)에서 BM25의 구조적 한계(한국어-영어 어휘 불일치, 고빈도 공유 토큰으로 인한 ranking 문제)가 확인되어, `intfloat/multilingual-e5-small` 기반 dense retrieval로 이 문제가 개선되는지 검증하는 실험을 시도했다.

- [ ] **EXP-003 Dense Retrieval Baseline — 실행 보류됨(2026-09-23)**. `pip install --dry-run`으로 실제 설치 대상(torch 2.14.0, transformers, sentence-transformers 등 31개 패키지)을 확인한 결과, 다운로드만으로 디스크 여유공간이 8.6GB→5.5GB로 줄었다. 실제 설치+모델 가중치(약 470MB+)까지 진행하면 디스크 안정성을 위협할 것으로 판단해 설치를 진행하지 않았다(근거는 `docs/DECISIONS.md`의 D-004). 디스크 여유공간이 확보되면 재시도.
  - [ ] **[참고, 아직 결정 아님]** 2026-09-30에 LLM Provider를 OpenAI로 교체(D-005)하면서 OpenAI Embeddings API(예: `text-embedding-3-small`)도 쓸 수 있게 됐다 — 이건 로컬 모델 다운로드가 필요 없는 호스팅 API라서, `intfloat/multilingual-e5-small`을 막았던 디스크 문제가 적용되지 않는다. dense retrieval을 다시 시도할 때 로컬 모델 대신 이 방법을 쓸지는 아직 결정하지 않았다 — 실제로 시도해볼 가치가 있는 대안으로만 기록해둔다.
  - [ ] relevant retrieved count/Precision/Hit/MRR/Recall/max achievable Recall/normalized Recall @5,@10 계산 (EXP-002와 동일 지표)
  - [ ] Query별 BM25 vs Dense 비교(Top-5, Precision@5, normalized Recall@5, MRR), 특히 Q06 개선 여부
  - [ ] 결과 파일: `knowledge_rag/results/retrieval_dense_results.json`, `.md` (아직 생성 안 됨 — 실행되지 않았으므로)
- [ ] **[참고] 이 세션에서 확인된 별도 사항**: pip 캐시 정리 직후 한때 디스크 여유공간이 2.1GB(100% 사용)까지 떨어지는 것을 측정했으나, 잠시 후 다시 확인하니 9.7GB로 회복됐다 — 이 세션의 작업만으로는 설명되지 않는 변동이라(다른 프로세스가 동시에 디스크를 쓰고 있었을 가능성), 사용자가 참고삼아 디스크 상태를 한 번 확인해볼 여지는 있음(이 세션의 책임 범위 밖, `docs/DECISIONS.md`의 D-004 참고).
- [ ] BM25 자체 개선 실험(예: 질의 확장, 동의어/한영 매핑 사전 추가 등) — EXP-003 결과 확인 후 검토.
- [ ] Hybrid retrieval(BM25 + dense) 실험 — EXP-003 결과 확인 후 결정(아직 결정 아님).
- [ ] Recommendation 생성 — 아직 범위 밖. LangGraph, RRF, Qdrant, LangChain, Query translation도 아직 범위 밖.

## DETOUR 웹 파이프라인 — 작은 미해결 항목

- [x] ~~`tests/test_llm_client_gemini.py`의 `.env`/`GEMINI_MODEL` 충돌 테스트 실패~~ — 2026-09-30 LLM Provider를 OpenAI로 교체(D-005)하면서 해당 테스트 파일 자체가 `tests/test_llm_client_openai.py`로 교체돼 자연히 해소됨. 139/139 통과.
- [ ] **실제 `OPENAI_API_KEY`로 DETOUR 파이프라인 전체 실행 확인** — 이 세션에는 사용자의 실제 키가 없어, Task Discovery/Path Executor/Step Friction Analyzer가 실제 OpenAI 응답으로 끝까지 성공하는 것을 직접 확인하지 못했다(요청 shape는 더미 키로 검증함, `docs/DECISIONS.md` D-005 참고). `.env`에 실제 `OPENAI_API_KEY`를 채운 뒤 `frontend_preview`에서 URL 분석을 한 번 끝까지 돌려봐야 한다.
