# CLAUDE.md — DETOUR AI 개발 지침 (간결판)

## 정체성
DETOUR AI는 웹사이트에서 사용자가 목표를 달성하는 과정의 어려움을 이해하려는 AI UX Intelligence 시스템이다.
AI 에이전트는 탐색을 실험하는 **도구**이며 사람을 대변하지 않는다. 가치는 그럴듯한 문장이 아니라
**재현 가능한 탐색 기록과 검증 가능한 발견**에 있다. 상세: `docs/PRODUCT_IDENTITY.md`.

## 반드시 지킬 원칙
1. Observation(관찰 사실)과 Inference(추론)를 섞지 않는다. 모든 주장은 Evidence ID/Step/스크린샷으로 추적 가능해야 한다.
2. Discovery와 Executor는 정보적으로 분리한다. Executor는 Task goal + start_url만 받는다
   (성공 기준 `data/task_specs/`는 Judge 전용, Executor 코드에서 읽지 않는다).
3. 성공은 독립 Outcome Judge가 정한다. Executor 자기 판정(`finish_success`)을 성공으로 쓰지 않는다.
4. 에이전트 실패 ≠ UX 문제. 실패 원인 분류를 거치고, UX는 '후보'와 대안 설명으로만 표현한다.
5. 사람 데이터 없이 인간 UX 대변성을 주장하지 않는다. Synthetic/Mock 데이터를 연구 검증이라 부르지 않는다.
6. 검증되지 않은 점수를 객관 점수처럼 보이게 하지 않는다(`validated_human_metric: false`, 화면에서 접어 둠).
7. 안전은 코드로 강제한다(`src/browser_safety.py`): SSRF 정책, 네트워크 가드(쓰기 요청 차단·리다이렉트 체인 검사),
   Action Gateway. 프롬프트 금지 문구만으로 안전하다고 주장하지 않는다.
8. Mock(`DETOUR_LLM_PROVIDER=fake`, model=`fake-deterministic`) 결과를 실제 결과로 표시하지 않는다.
9. 큰 변경 전 `docs/DECISIONS.md`에서 충돌하는 결정을 확인하고, 바꾸면 새 D-번호로 이유를 남긴다. 요구사항 진행은 `docs/TRACEABILITY.md`.
10. 디자인 시안을 만들면 같은 작업에서 서비스(`templates/`, `static/`)에 반영한다. 시안만 따로 남기지 않는다(D-012, D-018).
11. 새 기능은 `docs/product/BACKLOG.md`에 있고 `docs/product/specs/`에 수용 기준이 있는 것만 만든다(절차: `docs/product/PROCESS.md`, D-019).
12. 화면 변경은 `tools/qa_service.py`(실행 중인 서버 + 실제 저장 기록, 화면↔데이터 대조)로 확인한다. 서버는 코드 변경 후 재시작해야 반영된다.

## 아키텍처 경계 (현재 코드)
`observer` → `task_discovery` → `task_validator` → (사용자 선택) → `path_executor` → `outcome_judge`(판정+실패 분류)
→ `step_friction_analyzer` → `web_app`(Flask: Jinja + `/api/*`). 모듈 간 연결은 `data/` 아래 JSON 파일로만 한다.
상세: `docs/ARCHITECTURE.md`. 공식 지침: 행동 발견은 `src/guidelines.py`의 BM25(카드 v0.1, D-043), 화면·접근성 규칙 검사
(`src/ui_audit.py`, 플래그 `DETOUR_DIAGNOSIS_UI_AUDIT`)는 카드 v0.2에 기준 번호로 직접 연결(D-099). `../web_attention_mvp/`는 아직 미통합.

## 명령
```
python -m venv .venv && .venv\Scripts\pip install -r requirements-dev.txt && .venv\Scripts\python -m playwright install chromium
.venv\Scripts\python -m pytest -q                      # unit + browser(로컬 fixture) + mock E2E + UI E2E
.venv\Scripts\python -m pytest -q -m unit              # 빠른 단위 테스트
set DETOUR_LIVE=1 && .venv\Scripts\python -m pytest -m live   # 실제 사이트/LLM (기본 skip, 비용·외부 접속 주의)
set DETOUR_LLM_PROVIDER=fake && .venv\Scripts\python -m src.web_app   # 키 없이 화면 확인(MOCK 표시)
.venv\Scripts\python tools/qa_service.py                # 실행 중인 서버를 Playwright로 점검(LLM 호출 없음)
```

## 금지
- API 키·.env 값 출력/커밋, 실제 결제·가입·제출·로그인 자동화, 유료 API를 승인 없이 대량 호출
- 테스트 실패를 성공으로 보고, Mock/fixture 결과를 Live 결과로 표기
- 원본 실행 기록(`data/path_runs` 등) 수정 — 재분석 결과는 새 파일로
- 원격 push·배포

## 유효한 문서
제품: `docs/product/PRODUCT_STRATEGY.md`(사용자·일·지표) · `SERVICE_MAP.md` · `BACKLOG.md` · `PROCESS.md` · `specs/`.
`docs/IMPLEMENTATION_STATUS.md`(현재 상태, 다음 작업) · `docs/TEST_REPORT.md` · `docs/SECURITY.md` · `docs/LIMITATIONS.md`
· `docs/DEVELOPMENT_ROADMAP.md` · `docs/RESEARCH_QUESTIONS.md` · `docs/DECISIONS.md`.
`README.md`의 모듈별 상세 설명은 v0.1 기준 내용이 섞여 있다 — 상태는 IMPLEMENTATION_STATUS를 우선한다.
