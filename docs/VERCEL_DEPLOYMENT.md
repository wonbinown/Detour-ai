# Vercel 배포

조건: 호스팅은 Vercel만 쓴다(Hobby, 추가 과금 없음). 저장소 `wonbinown/Detour-ai`.
- 운영: Production Branch `prjprd-import` → `www.detourai.co.kr`
- 검증: 브랜치 `cloud-runner` → Preview 주소(Vercel 로그인 보호)

## 구조

| 역할 | Vercel 기능 | 코드 |
|---|---|---|
| 화면·API | Flask on Vercel Functions(`app.py` → `src.web_app`) | `vercel.json`(`framework: flask`) |
| 진단 실행(Chromium) | **Vercel Sandbox**: 준비·수행 단계마다 VM 하나. 기존 `Worker._prepare/_run`을 그대로 실행 | `src/cloud_runner.py`, `src/cloud_job.py` |
| 영구 저장 | **Vercel Blob**(Private, `detour-ai-blob`): `data/` 변경분을 묶음(tar.gz)으로 추가만 하고, 인스턴스가 받아 펼침 | `src/cloud_store.py` |

- 클라우드 모드는 `BLOB_STORE_ID`(또는 `BLOB_READ_WRITE_TOKEN`)가 있을 때만 켜진다. 로컬 실행은 그대로다.
- Blob 인증은 OIDC다. 함수는 요청 헤더의 토큰을 쓰고, Sandbox에는 그 토큰을 `job.env`(0600)로 넘긴다.
- 기록은 `sync/<VERCEL_ENV>/`에 따로 쌓는다. Preview와 Production이 같은 저장소를 써도 섞이지 않는다.
- 같은 파일이 여러 묶음에 있으면 수정 시각이 늦은 쪽이 남는다. 지운 파일은 전파하지 않는다. `detour.db`는 올리지 않는다(파일에서 다시 만드는 색인).
- 진행 상황: 진단 화면이 폴링할 때 Sandbox 안의 `diagnosis.json`을 읽는다. 끝난 상태는 결과가 Blob에 올라간 뒤 Blob에서 받는다.
- 멈추기: Sandbox 안에 `cancel` 파일을 쓴다(과제 사이에서 멈춤).
- Sandbox가 결과 없이 사라지면 시작 4분 뒤 실패·중단으로 표시한다.

## 상한(비용)

| 항목 | 기본값 | 환경 변수 |
|---|---|---|
| 한 달 새 진단(무료 Sandbox 예산, D-045) | Production 100 · Preview 20 | `DETOUR_MONTHLY_LIMIT` |
| 하루 전체 새 진단(한 달 몫 보호) | Production 10 · Preview 20 | `DETOUR_DAILY_LIMIT` (0이면 없음) |
| 동시 실행 | 1건(넘는 요청은 대기열, D-044) | `DETOUR_MAX_ACTIVE` |
| 방문자별 하루 새 진단 | 3건(Preview 없음) | `DETOUR_USER_DAILY_LIMIT` |
| 대기열 길이 | 10건 | `DETOUR_MAX_WAITING` |
| 같은 방문자 연속 생성 간격 | 60초(Preview 없음) | `DETOUR_CREATE_INTERVAL` |
| 준비 단계 Sandbox 제한 시간 | 900초 | `DETOUR_SANDBOX_TIMEOUT_PREPARE` |
| 진단 1건 LLM 호출 | 120회 | `DETOUR_DIAGNOSIS_MAX_CALLS` |
| Sandbox 제한 시간 | 2400초 | `DETOUR_SANDBOX_TIMEOUT` |

막히면 진단을 만들지 않고 입력 화면에 이유를 보인다(429).
여러 인스턴스가 같은 순간에 시작하면 1건 정도 넘을 수 있다(조건부 쓰기가 없는 Blob의 한계).

## 환경 변수

| 이름 | 환경 | 비고 |
|---|---|---|
| `BLOB_STORE_ID` | Production, Preview | 저장소 연결 시 자동 |
| `OPENAI_API_KEY`, `OPENAI_MODEL`(`gpt-6-luna`) | Production | Sensitive. 모델 기본값은 코드에 없다 |
| `DETOUR_LLM_PROVIDER=fake` | Preview(`cloud-runner`) | 비용 없는 E2E용 Mock |

Sandbox로 넘기는 것: `OPENAI_*`, `DETOUR_LLM_PROVIDER`, `DETOUR_DIAGNOSIS_*`, `BLOB_STORE_ID`, `VERCEL_ENV`, OIDC 토큰. 로그인 비밀키는 넘기지 않는다.

## 검증

- 로컬: `pytest tests/test_cloud.py` — 로컬 폴더를 Blob 대신(`DETOUR_BLOB_DIR`), 가짜 Sandbox가 별도 프로세스로 `src.cloud_job` 실행(실제 Chromium + fixture + Mock LLM).
- Preview: `MSYS_NO_PATHCONV=1 npx vercel curl <경로> --deployment <Preview 주소>`로 보호를 통과해 진단 생성 → 준비 → 시작 → 완료 → 리포트·스크린샷 확인.

## 남은 제약

- 로그인 모드의 계정은 영구 저장하지 않는다(DB는 인스턴스마다 다시 만드는 색인). 운영은 로그인 없는 모드로 쓴다.
- 진단마다 Sandbox에서 Chromium 설치에 약 35초. Sandbox 스냅샷(`DETOUR_SANDBOX_SNAPSHOT`)으로 줄일 수 있다.
- Hobby Sandbox 사용량(월 Active CPU 5시간)을 넘으면 다음 주기까지 진단이 시작되지 않는다(과금 없음).
