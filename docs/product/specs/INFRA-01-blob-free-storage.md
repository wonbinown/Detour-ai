# INFRA-01 — Vercel Blob 없는 저장 구조 (설계, 승인 대기)

상태: 구현(D-061) · Preview 검증 중 · 2026-11-16
표기: [확인] 코드·응답·문서에서 직접 확인 / [추정] 로컬 기록·코드로 계산 / [미확인] 확인하지 못함

## 0. 결론
- **Blob 없이 진단 생성 → 실행 → 결과 저장 → 조회까지 모두 동작하게 만들 수 있다.** Blob 입출력은 `src/cloud_store.py` 한 곳(그리고 이를 부르는 `cloud_runner`·`cloud_job`·`web_app`의 동기화 훅)에만 있고, 진단 엔진(observer·task_discovery·path_executor·outcome_judge 등)은 로컬 파일만 쓴다. 엔진은 고치지 않는다.
- 정형 데이터(JSON)는 **Neon Postgres**, 스크린샷(PNG)은 **Neon Object Storage**에 둔다(새 업체 가입 없음, DB 브랜치와 함께 격리). 둘 다 S3 호환이라 PNG는 설정만 바꿔 Cloudflare R2로 옮길 수 있다(전송량이 한도에 가까워질 때의 대안).
- 이 구조로 가면 Blob이 정지된 동안(약 12월 16일까지)에도 **새 진단을 다시 받을 수 있다.** 기존 기록은 Blob 접근이 돌아온 뒤 옮긴다.

## 1. 지금 Blob에 있는 것 [확인: 코드] [추정: 용량]
| 종류 | 경로(data/ 아래) | 진단 1건(과제 5개) 추정 | 비고 |
|---|---|---|---|
| 진단 상태 | `diagnoses/<id>/diagnosis.json` | 3.5KB | 목록·권한 판단에 매번 쓰임 |
| 첫 화면 관찰 | `runs/<obs>/evidence.json`, `screenshot.png` | 46KB + 262KB | |
| 과제 후보·성공 기준 | `task_candidates/`, `task_specs/` | 수 KB | 성공 기준은 판정 전용(Executor가 읽지 않음) |
| 과제 실행 | `path_runs/<run>/path_result.json`, `steps/step_*.json`, `step_*.png`, `final.png` | 실행당 JSON 162KB + PNG 699KB | 단계 JSON이 큼(요소 목록) |
| 판정·마찰 분석 | `judgements/`, `friction_analysis/` | 실행당 약 9KB | |
| 과제 세트·검수 | `task_sets/`, `reviews/*.jsonl` | 작음 | |
| 대기열 잠금 | `queue/<env>/slot-*`, `claim/*`, `day/*`, `month/*` | 작음 | Blob을 잠금 서비스로 사용 |

- 진단 1건 ≈ **PNG 3.8MB + JSON 0.9MB** [추정: 로컬 실행 38건 평균].
- 운영 저장소 실제 크기: **8.72MB, 파일 90개** [확인: `vercel blob get-store`]. 이 파일들은 data/ 전체를 묶은 tar.gz 압축본·증분 묶음과 대기열 파일이다. 종류별 내역은 목록 조회(고급 작업)·내려받기가 필요하고 저장소가 정지 중이라 보지 않았다 [미확인].
- 구조상 문제: Blob을 **DB처럼** 쓴다. 새 인스턴스는 압축본(data/ 전체) + 모든 증분 묶음을 내려받아 펼치고, 바뀐 파일은 요청마다 묶음으로 올리며, 압축할 때는 data/ 전체를 다시 올린다.

## 2. 저장·조회 코드 위치 [확인]
| 위치 | Blob 작업 |
|---|---|
| `cloud_store.pull / _listing / _get` | list + 묶음 내려받기(요청 전 동기화) |
| `cloud_store.push / compact` | put(묶음, 압축본), list(압축 점검), delete |
| `cloud_store.create_exclusive / read_entry / delete_if` | 대기열 잠금(put·get·조건부 delete) |
| `cloud_runner` | 하루·월 한도표, 작업표, 실행 자리, 작업 끝 `pull(force)`, Sandbox에 `BLOB_*`·OIDC 토큰 전달(`_env_file`) |
| `cloud_job.main` | Sandbox 작업 끝에 `push`(Sandbox가 Blob에 직접 씀) |
| `web_app._cloud_sync_in/_out`, `diagnosis_api`, `challenge_image` | 요청 전후 동기화 |
| `access.py`, `diagnosis.py` | `cloud_store.enabled()`를 '클라우드 모드' 표시로만 사용 |

## 3. 목표 구조
```
[Vercel 함수(웹)] ──SQL──> Neon Postgres
      │  └─S3 API──> Neon Object Storage (PNG)
      │ 작업 입력: Sandbox 파일 API로 data.tar 전달(지금과 같음)
      ▼
[Vercel Sandbox(엔진, 로컬 파일)] ──작업별 1회용 토큰으로 결과 전송──> 웹 /internal/jobs/<id>/files
```
- **진단 상태**: `NeonDiagnosisStore`(지금의 `DiagnosisStore`·`CloudStore`를 대신하는 같은 모양의 클래스). `diagnoses(id, workspace_id, status, revision, created_at, updated_at, body jsonb)`. load·list·update는 SQL로 처리한다(update는 revision을 비교해 갱신). 페이지 조회 때 전체를 받아 오는 동기화가 없어진다.
- **실행 산출물(JSON)**: `data_files(rel_path PK, run_id, kind, body bytea(gzip), sha256, size, created_at)`. 결과 화면·스크린샷·챌린지 이미지를 열 때 그 실행의 파일만 `/tmp`로 받는다(`ensure_run(run_id)`). 받은 뒤에는 지금처럼 파일로 읽으므로 `result_view` 등은 그대로 둔다.
- **스크린샷(PNG)**: Object Storage `screens/<rel_path>`. 메타는 `data_files`(kind=png, 본문 없음). 응답에는 `Cache-Control: private, max-age=31536000, immutable`(경로가 바뀌지 않는 파일)을 붙여 같은 사람이 다시 볼 때 전송을 줄인다.
- **대기열**: `queue_kv`(INSERT … ON CONFLICT DO NOTHING, 조건부 DELETE). detourai-28이 구현 중인 것을 그대로 쓴다.
- **Sandbox 결과 전송**: 작업 끝에 바뀐 파일을 웹 엔드포인트로 보낸다(JSON은 gzip 묶음 한 번, PNG는 파일마다. Vercel 요청 본문 한도 4.5MB, 관찰된 최대 PNG는 1.6MB).
  - 인증: 작업마다 무작위 토큰을 만들어 해시만 진단 기록에 둔다.
  - 경로 검사: 그 진단이 만든 관찰·실행 ID 아래만 받는다. 크기 상한을 둔다.
  - **보안 개선**: Sandbox(외부 사이트를 여는 브라우저가 도는 곳)에 지금 넘기는 Blob 쓰기용 OIDC 토큰을 더는 넘기지 않는다. DB 자격 증명도 넘기지 않는다.
  - 웹이 결과를 받지 못하면 지금처럼 '작업 환경이 결과를 남기지 못함(job_lost)'으로 표시한다.
- **압축(compaction)**: 필요 없어진다(묶음이 없음).

## 4. 데이터별 이전 대상
| 데이터 | 이전처 | 이유 |
|---|---|---|
| diagnosis.json | Postgres 표 `diagnoses`(jsonb) | 목록·권한·상태 조회가 잦다. SQL로 바로 찾는다 |
| task_candidates·task_specs·judgements·friction_analysis·path_result·steps·evidence·task_sets | Postgres `data_files`(gzip bytea) | 엔진 형식(JSON 파일)을 그대로 보관하고 필요할 때 펼친다 |
| reviews/*.jsonl | Postgres `data_files`(파일 단위) | 덧붙이기 기록. 나중에 행 단위 표로 바꿀 수 있다 |
| step_*.png·final.png·screenshot.png | Object Storage | 용량의 약 80%. DB에 넣으면 1GB 한도를 금방 채운다 |
| 대기열 잠금 | Postgres `queue_kv` | 원자적 쓰기는 DB가 맞다 |

## 5. Blob 없이 완전히 동작하는가 — 예
진단 생성(웹 → Neon) → 준비 작업(Sandbox, 입력은 파일 API) → 결과 전송(웹 → Neon·Object Storage) → 과제 검토·수행 시작 → 수행 결과 전송 → 리포트·과제 결과·스크린샷 조회(Neon·Object Storage에서 필요한 것만) → 공유 링크·커뮤니티 공개·60초 챌린지(원본 실행 파일 참조). 전 과정에서 Blob이 필요한 단계는 없다. Vercel Sandbox는 계속 쓴다(Blob과 별개 제품).

## 6. 기존 Blob 기록 이전(접근 복구 후)
1. 복구 확인: `vercel blob get-store`의 상태가 Active인지 본다. 대시보드에서 파일 목록을 열지 않는다(고급 작업으로 셈).
2. 백업: 목록 1회(고급 1회) + 압축본·증분 묶음 내려받기(단순 작업, 약 90회) → 지금 `pull`과 같은 순서로 로컬 임시 폴더에 펼친다. 원본 tar 파일도 그대로 로컬과 Object Storage `backup/2026-12/`에 보관한다.
3. 검증용 목록: 파일마다 경로·크기·sha256을 기록한다.
4. 적재(dry-run 먼저): `diagnoses`·`data_files`·Object Storage에 넣는다. 이미 있는 경로는 덮어쓰지 않고 충돌로 기록한다. ID가 시각+무작위 값이라 새 진단과 겹칠 가능성은 낮다. 몇 번을 다시 실행해도 결과가 같게 만든다.
5. 검증: 폴더별 파일 수·sha256 일치, 진단별 리포트·과제 결과·스크린샷 화면 확인(`tools/qa_service.py`), 공개 진단·공유 링크·챌린지 이미지 확인.
6. **Blob 저장소는 지우지 않는다.** 이전 후 최소 30일은 읽기 전용 백업으로 두고, 삭제는 별도 승인을 받는다.
- 대안: 12월 중순에도 정지가 풀리지 않으면 Vercel에 데이터 반출용 일시 해제를 요청한다(커뮤니티에 같은 요청 사례가 있음).

## 7. 무료 한도와 예상 비용 [확인: 2026-11 공식 문서]
| 항목 | Neon Free(프로젝트당) | 이 구조의 사용 예상 |
|---|---|---|
| Postgres 저장 | 1GB | 진단당 JSON 약 0.2MB(gzip 기준 추정) → 수천 건 |
| Object Storage | 5GB, 요청 수 과금 없음 | 진단당 3.8MB → 약 1,300건(월 50건이면 약 2년) |
| 네트워크 전송 | **월 5GB(Postgres·Object Storage 합산)** | 리포트 1회 전체 보기 약 4MB → 캐시 없이 약 1,200회/월 |
| 컴퓨트 | 월 100 CU-시간(0.25 CU면 약 400시간) | 요청이 하루 종일 이어지면 넘을 수 있음 [미확인: 현재 사용량] |
| 한도 초과 시 | 과금 없음. **컴퓨트가 다음 달까지 정지(로그인·커뮤니티 포함)**, 데이터 보존 | |

- Cloudflare R2(대안): 저장 10GB, 쓰기 100만·읽기 1,000만 회/월, **전송 무료**. 새 업체 계정이 필요하고, 결제 수단 등록이 필요하다는 사용자 보고가 있다(공식 문서는 불명확).
- 예상 비용: 한도 안에서 **0원**. 가장 먼저 닿을 한도는 Neon **전송량**과 **컴퓨트**다.
  - 위험: Neon이 정지하면 로그인까지 멈춘다. 지금 Blob 정지보다 영향 범위가 넓다.
  - 대응: 스크린샷 불변 캐시, 인스턴스 `/tmp` 캐시, 월 전송량 계측(앱이 내보낸 바이트를 Neon에 기록). 월 3GB를 넘으면 새 진단을 막고 PNG를 R2로 옮기는 기준선으로 쓴다.
- 확인 필요 [미확인]: 이 Neon 프로젝트는 Vercel 연동으로 만들어졌다(`DATABASE_URL`·`POSTGRES_*` 자동 변수). Vercel이 관리하는 Neon 조직에서 Object Storage를 쓸 수 있는지, 현재 저장·컴퓨트·전송 사용량을 Neon 콘솔에서 먼저 본다.

## 8. Preview / Production 격리
- 현재 [확인]: `DATABASE_URL` 등 DB 변수가 **한 값으로 Preview와 Production을 함께 가리킨다**. Preview 시험(가짜 LLM)이 운영 DB의 계정·커뮤니티·챌린지 기록에 쓴다. Blob도 저장소 하나를 `sync/<env>/` 접두어로만 나눠 한도를 함께 쓴다.
- 목표:
  - Neon에 `preview` 브랜치를 만들고(무료 플랜 프로젝트당 10개, copy-on-write) Preview의 DB 변수를 그 브랜치로 바꾼다.
  - Neon Object Storage는 브랜치마다 저장 공간이 따로라 PNG도 함께 격리된다.
  - 코드에는 이중 안전장치로 `VERCEL_ENV`와 DB 브랜치 이름이 맞지 않으면 쓰기를 거부하는 점검을 둔다.
- 주의: 브랜치는 같은 프로젝트의 컴퓨트·전송 한도를 함께 쓴다. Preview 시험량을 작게 유지한다.

## 9. 단계와 승인 지점
| 단계 | 내용 | 승인 필요 |
|---|---|---|
| A | Neon 콘솔에서 사용량·Object Storage 사용 가능 여부 확인 | 사용자 확인(읽기만) |
| B | Neon `preview` 브랜치 생성, Preview DB 변수 변경 | **예**(새 브랜치, 환경 변수 변경) |
| C | 코드: `NeonDiagnosisStore`, `data_files`·Object Storage 어댑터, Sandbox 결과 전송 엔드포인트, `queue_kv`. 기능 플래그 `DETOUR_STORAGE=neon`(기본은 지금 방식). 로컬 시험은 SQLite·로컬 폴더로 | 코드만(배포 없음) |
| D | Preview(가짜 LLM)에서 끝까지 시험: 새 진단 → 결과 → 조회 → 공유 → 챌린지 | Preview 배포(무료, OpenAI 호출 없음) |
| E | Production에서 새 진단만 새 저장소로 전환. 기존 기록은 "12월 중순 복구 예정" 안내 | **예**(운영 배포) |
| F | Blob 접근 복구 후 §6 이전과 검증 | **예**(데이터 이전) |
| G | Blob 코드·환경 변수 제거(저장소 삭제는 별도) | **예** |

## 10. 다른 작업과의 관계
- detourai-28의 Blob 호출 절감(Neon 묶음 색인 + `queue_kv`)은 Blob이 복구된 뒤에야 효과가 있다. `queue_kv`는 이 설계에서 그대로 쓰고, '묶음 색인'은 이 설계로 가면 필요 없어진다.
- 엔진 경계 원칙(모듈 간 연결은 data/ JSON 파일)은 Sandbox 안과 웹의 `/tmp` 캐시에서 그대로 지킨다.
