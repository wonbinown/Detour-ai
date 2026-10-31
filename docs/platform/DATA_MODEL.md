# DATA_MODEL — 데이터 모델 (2026-11-01)

## 1. [현재] 저장 구조 (파일, `data/` 아래, 읽어서 확인한 필드)
| 경로 | 내용 | 주요 필드 |
|---|---|---|
| `data/diagnoses/<id>/diagnosis.json` | 진단 1회(원자적 저장, revision) | diagnosis_id, url, site, status, stage, tasks[], llm_calls, max_calls, created/started/finished_at, active_seconds, observation_run_id |
| ↳ `tasks[]` | 진단 안의 과제 | task_id, goal, original_goal, source, enabled, status, validation, path_run_id, verdict, executor_status, trail, live |
| `data/diagnoses/<id>/task_specs.json` | 성공 기준(판정자 전용) | task_id, goal, success_criteria, persona, validation |
| `data/runs/<run_id>/` | 첫 화면 관찰 | evidence.json, screenshot.png |
| `data/task_candidates/<run_id>/` | 과제 후보(레거시 흐름 포함) | |
| `data/path_runs/<path_run_id>/` | 과제 1개 실행 | path_result.json(task, start_url, status, success, steps[], final_state, model, safety, timing), step_NNN.png, final.png |
| ↳ `steps[]` | 단계 | step_no, url, title, action, element_id, element_text, reason, outcome(action_effect, before/after url·title, dom_changed), screenshot_path, timing |
| `data/judgements/<path_run_id>/judgement.json` | 독립 판정 | judgement(verdict, criteria_results, verification_level, notes), failure_classification, inputs_used/excluded, judge_version |
| `data/friction_analysis/<path_run_id>/friction_result.json` | 마찰 추정(검증 안 된 값) | steps, overall, metric_definitions, scoring_version |
| `data/human_reviews/<path_run_id>.json` | 사람 검수 1건(덮어쓰기) | choice, reason, verdict_at_review, reviewed_at |
| `data/llm_usage.jsonl` | LLM 호출 기록 | |

특징: 실행 1건 = 폴더 1개, ID는 시각+난수. 사용자·프로젝트 개념이 없다. 검수는 실행당 1건이다. 진단과 실행은 `tasks[].path_run_id`로만 이어진다.

## 2. [제안] 목표 개념 모델
```
User ─< Membership >─ Workspace ─< Project ─< SiteVersion
                                     │ ├─< TaskSet ─< TaskSetVersion ─< Task(goal, success_criteria)
                                     │ ├─< Diagnosis(조건: task_set_version, site_version, viewport, model)
                                     │ │      └─< Run(task_id) ─< Step ─< Evidence(screenshot, text, element)
                                     │ │             ├─< Judgement(source=llm_judge, version)        ┐ 출처별 별도 기록,
                                     │ │             └─< HumanReview(source=human, reviewer, blind) ┘ 원본 불변
                                     │ ├─< Finding ─< FindingEvidence(run/step) ; Finding ─< Improvement(status, assignee)
                                     │ └─< Comparison(diagnosis_a, diagnosis_b, same task_set_version)
                                     └─< ShareLink(scope, expires_at) ; AuditLog ; UsageEvent
```
| 개념 | 정의 | 원본 위치(로컬) |
|---|---|---|
| User / Workspace / Membership | 사람, 팀, 역할(owner·admin·editor·viewer) | DB |
| Project | 사이트 하나(origin) | DB |
| Site / SiteVersion | 측정 시점의 사이트(날짜, 선택적 배포 태그) | DB [제안] |
| TaskSet / Task | 재사용 과제 묶음, 버전 고정 | DB [제안] (지금은 진단 안 tasks·task_specs) |
| Diagnosis | 과제 세트 × 사이트 버전 × 조건의 1회 측정 | JSON(원본) + DB 색인 |
| Run / Step / Evidence | 실행, 단계, 스크린샷·글자 기록 | JSON·PNG(원본) + DB 색인 |
| Judgement | 독립 판정(LLM) | JSON(원본) |
| HumanReview | 사람 검수(여러 건, 맹검) | JSON 1건(현재) → DB 다건 [제안] |
| Finding / Improvement / Comparison | 문제, 개선 작업, 전후 비교 | DB [제안] |

원칙: **실행이 만든 증거(JSON·PNG)는 원본으로 남는다. 사람·팀이 만드는 데이터(프로젝트·검수·작업)는 DB에 있다.** 증거는 다시 색인할 수 있다. 사람 데이터는 백업 대상이다.

## 3. [구현됨] F1 스키마 — `data/detour.db` (SQLite, Python 표준 라이브러리)
```sql
schema_migrations(version INTEGER PRIMARY KEY, name TEXT, applied_at TEXT)
workspaces(id TEXT PRIMARY KEY, name TEXT, created_at TEXT)
users(id TEXT PRIMARY KEY, display_name TEXT, email TEXT, created_at TEXT)
memberships(workspace_id TEXT, user_id TEXT, role TEXT CHECK(role IN ('owner','admin','editor','viewer')), PRIMARY KEY(workspace_id, user_id))
projects(id TEXT PRIMARY KEY, workspace_id TEXT REFERENCES workspaces(id), origin TEXT, name TEXT, created_at TEXT,
         UNIQUE(workspace_id, origin))
diagnosis_index(diagnosis_id TEXT PRIMARY KEY, project_id TEXT REFERENCES projects(id), url TEXT, status TEXT,
                created_at TEXT, finished_at TEXT, task_count INTEGER, source_mtime REAL, indexed_at TEXT)
run_index(path_run_id TEXT PRIMARY KEY, project_id TEXT REFERENCES projects(id), diagnosis_id TEXT, task_id TEXT,
          goal TEXT, start_url TEXT, started_at TEXT, executor_status TEXT, verdict_code TEXT, result_kind TEXT,
          mock INTEGER, model TEXT, steps INTEGER, source_mtime REAL, indexed_at TEXT)
```
- **기본 행**: 워크스페이스 `ws_local`("이 컴퓨터"), 사용자 `user_local`(owner). 로컬 단계에서는 화면에 내지 않는다. 다중 사용자 단계에서 실제 계정으로 옮긴다.
- **origin 규칙**: `scheme://host[:port]`를 소문자로 쓴다. `www.`는 지우지 않는다(다른 사이트일 수 있다).
- **프로젝트 ID**: origin에서 결정한다. `<host 슬러그>-<sha1(origin) 앞 6자리>` 형식이다(예: `www-python-org-1a2b3c`). DB를 지우고 다시 만들어도 같은 URL이 유지된다.
- **동기화(sync)**: `data/diagnoses`와 `data/path_runs`를 훑어 파일 수정 시각이 바뀐 것만 다시 색인한다.
  - 원본 JSON은 읽기만 한다. 실행은 진단의 `tasks[].path_run_id`로 진단·과제와 이어진다.
  - 결과 종류(`result_kind`)는 Phase 1의 `run_result_kind`와 같은 함수로 계산한다. 화면과 DB가 같은 규칙을 쓴다.
- **마이그레이션**: 번호 순서로 한 번씩 적용하고, 적용 기록을 남긴다. 실패하면 롤백한다(트랜잭션). 이미 적용된 번호는 건너뛴다.
- **동시성**: 요청마다 연결을 열고 닫는다. WAL 모드, busy timeout 5초. 진단 작업 스레드는 DB에 쓰지 않는다. 색인은 화면을 열 때 sync로 맞춘다.

## 4. 마이그레이션 계획 (기존 기록 삭제 없음)
| 단계 | 내용 | 되돌리기 |
|---|---|---|
| F1 [구현됨] | DB 생성, 기본 워크스페이스·사용자, 기존 JSON 색인 → 프로젝트 자동 생성 | DB 파일 삭제(원본 영향 없음) |
| F2 [제안] | 검수를 DB 다건 테이블로. 기존 `human_reviews/*.json`은 첫 검수 기록으로 가져오고 파일은 남긴다 | 테이블 삭제 |
| F3 [제안] | TaskSet: 진단의 과제·성공 기준을 버전 1로 가져온다 | 테이블 삭제 |
| SaaS [제안] | PostgreSQL로 이전. 같은 스키마 + 행 수준 workspace_id 필터. 증거 파일은 객체 저장소로 | 이전 전 스냅샷 |

## 5. 개인 이력과 권한
- 모든 사람 데이터 행에 `workspace_id`와 작성자(`user_id`)를 둔다. 개인 분석 이력은 작성자 기준으로 거른다.
- 권한은 프로젝트 단위로 상속한다(Notion 문서의 상속·덮어쓰기 구조). 공개 링크는 별도 테이블(ShareLink)로 두고 기본값은 없음이다.
- 개인정보(email)는 users 테이블에만 둔다. 실행 기록에는 사람의 개인정보를 넣지 않는다.
