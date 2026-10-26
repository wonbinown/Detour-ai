# PROGRESS

이 문서는 실제로 완료·검증된 작업만 기록한다. 계획/예정 항목은 `NEXT_STEPS.md`에 있다.

## 1. DETOUR 웹 파이프라인 (Observer → Task Discovery → Path Executor → Step Friction Analyzer → Web UI)

- 핵심 모듈(`src/observer.py`, `src/task_discovery.py`, `src/path_executor.py`, `src/step_friction_analyzer.py`) 구현 완료.
- `src/web_app.py`: 레거시 Jinja2 라우트(`GET /`, `POST /analyze`, `POST /run-task`)와 신규 JSON API(`POST /api/analyze`, `POST /api/run-task`, `GET /screenshots/<path_run_id>/<filename>`)가 함께 존재.
- `frontend_preview/`(React + Vite)가 신규 JSON API에 연결되어 실제로 동작. 2026-09-22 세션 중 실제 Gemini API Key로 python.org에 대해 URL 입력 → Task 4개 생성 → Task 선택 → Path Executor 2-step 실행 → 실제 스크린숏 표시 → UX 지표(5개) 표시까지 브라우저에서 직접 확인함(이 검증은 아래 LLM Provider 교체 이전 시점 기록).
- `.env` 자동 로딩: `src/llm_client.py`에서 `load_dotenv(override=False)`로 프로젝트 루트 `.env`를 읽음(OS 환경변수가 있으면 그것을 우선). 이 로딩 자체는 OS 환경변수 없는 프로세스에서 `.env` 값이 채워지는 것으로 검증됨.

### LLM Provider 교체: Gemini → OpenAI (2026-09-30)

`src/llm_client.py`를 OpenAI(`openai` SDK, Responses API)로 교체 완료. 상세 이유/검증 과정은 `docs/DECISIONS.md`의 D-005 참고. 공개 인터페이스(`call_llm_json`/`call_llm_structured_json`/`call_llm_multimodal_json`)가 그대로라 `task_discovery.py`/`task_discovery_open.py`/`path_executor.py`/`step_friction_analyzer.py`/`web_app.py`는 전혀 수정하지 않았다(환경변수 이름 참조 3곳만 `OPENAI_MODEL`로 변경).

- 실제로 확인한 것: 더미 API Key로 OpenAI 서버에 텍스트 전용/멀티모달 요청을 둘 다 보내 "401 인증 오류"(스키마 오류 아님)를 받아 요청 형태가 서버에 받아들여짐을 확인함.
- 테스트: `python -m unittest discover -s tests` 실행 결과 **139/139 통과**(회귀 없음). `tests/test_llm_client_gemini.py`는 `tests/test_llm_client_openai.py`로 교체하고 이전 파일은 삭제함. 이전에 있던 `.env`의 `GEMINI_MODEL` 값과 충돌해 실패하던 테스트 1건은 환경변수 이름이 더 이상 겹치지 않아 자연히 해소됨.
- **아직 확인하지 못한 것(실제 OpenAI 키로 직접 호출)**: 이 세션에는 사용자의 실제 `OPENAI_API_KEY` 값이 없어(코드·문서 어디에도 실제 키를 넣지 않음), Task Discovery/Path Executor/Step Friction Analyzer가 **실제 OpenAI 응답**으로 끝까지 성공하는 것은 직접 실행해 확인하지 못했다. `.env`의 `OPENAI_API_KEY`를 사용자가 채운 뒤 실제로 한 번 돌려보는 것이 필요하다(`NEXT_STEPS.md` 참고).

아직 구현하지 않은 항목: 위 "실제 OpenAI 키로 전체 파이프라인 실행 확인" 한 가지 — `NEXT_STEPS.md` 참고.

## 2. UX Knowledge RAG corpus + retrieval baseline

### corpus 현황 (`data/DETOUR_UX_Knowledge_RAG_v01_minimum_corpus.zip`)

`ingestion_report.md`(zip 내부)에 기록된 수치를 그대로 옮긴 것이다.

- Source 6개(S01 WCAG 2.2, S02 Understanding WCAG 2.2, S07 COGA usable patterns, S12 GOV.UK Button, S13 GOV.UK Error summary, S19 KRDS 버튼)
- Parent 89개
- Retrieval child(`knowledge_chunks.jsonl`) 154개
- WCAG 정의(context-only parent, child 인덱스에는 미포함) 41개
- 무결성·출처 검증 6,885건 통과
- corpus zip은 이번 작업(retrieval baseline 구현·실행) 전후로 MD5 해시 동일 — 수정 없음 확인됨.

### BM25 retrieval baseline 구현 완료 (`knowledge_rag/retrieval_baseline.py`)

- `retrieval_test_cases.json`의 기존 Query 10개를 원본 그대로 실행.
- 검색 방식: BM25Okapi(`rank_bm25`), 인덱싱 필드는 `section_title`+`derived_tags`+`topics`+`raw_text`, 토크나이저는 소문자 라틴/숫자 연속 구간 + 한글 음절 연속 구간(형태소 분석 없음).
- 결과(`knowledge_rag/results/retrieval_baseline_results.json`, `.md`):

  | 지표 | 값 |
  |---|---|
  | mean Recall@5 | 0.560 |
  | mean Recall@10 | 0.785 |

  | Query | relevant 개수 | Recall@5 | Recall@10 |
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

- child → parent → related_parent_ids 확장이 결과 JSON에서 실제로 동작함을 확인(각 Top-5/Top-10 항목마다 `parent`, `related_parent_ids`, `related_parents` 필드가 채워져 있음).

### BM25 baseline 추가 평가(EXP-002) 완료

`knowledge_rag/retrieval_analysis.py`가 `knowledge_rag/retrieval_baseline.py`, corpus, Query, expected relevance를 전혀 수정하지 않고(zip MD5 해시 동일 확인: `a36020fb8047e2e6807d2c885194846a`), 기존 `retrieval_baseline_results.json`을 입력으로 추가 평가 지표를 계산 완료.

- 생성된 결과 파일: `knowledge_rag/results/retrieval_analysis.json`, `knowledge_rag/results/retrieval_analysis.md`
- 계산 완료된 지표: relevant retrieved count@5/10, Precision@5/10, Hit@5/10, MRR@10, maximum achievable Recall@5/10, normalized Recall@5/10
- 핵심 결과: mean Precision@5=0.780, mean Precision@10=0.600, mean Hit@5=mean Hit@10=1.000(10개 Query 전부 Top-10 안에 relevant 1개 이상 있음), MRR@10=0.900, mean normalized Recall@5=0.835, mean normalized Recall@10=0.850(원래 raw mean Recall@5=0.560/@10=0.785보다 높음 — K 대비 relevant 개수가 많아 raw Recall이 낮게 보이던 Q05/Q09/Q10은 실제로는 Top-5가 전부 relevant였음을 확인)
- Q06 failure analysis 완료: 근거 있는 실패 원인으로 `korean_english_mismatch`(relevant 12개 중 12개 모두 영어 전용 source인데 질의 핵심어 "대비"가 한글이라 원문과 직접 매칭 안 됨)와 `ranking_issue`(고빈도 공유 토큰 "버튼" 때문에 무관한 S19 chunk가 BM25 점수에서 relevant보다 높게 나옴)를 확인. `lexical_mismatch`/`terminology_mismatch`/`metadata_tag_mismatch`는 근거를 찾지 못해 분류하지 않음. 상세는 `DOCS/EXPERIMENTS.md`의 EXP-002, `knowledge_rag/results/retrieval_analysis.md` 참고.

아직 구현하지 않음: Recommendation 생성, LangGraph, dense embedding(intfloat/multilingual-e5-small), hybrid retrieval(계획은 `NEXT_STEPS.md` 참고).
