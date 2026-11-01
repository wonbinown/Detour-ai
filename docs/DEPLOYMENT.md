# DEPLOYMENT — 배포 절차와 운영 점검 (D-039)

> 상태: 배포 준비 문서다. **실제 외부 공개(배포)는 하지 않았다.** 공개 전 아래 ‘공개 전 남은 차단 조건’을 모두 닫고, 사용자 승인을 받는다.

## 1. 구성
- **앱**: Flask(Jinja) 하나의 프로세스다. `src/serve.py`가 waitress(다중 스레드)로 띄운다. 진단 작업 스레드가 같은 프로세스에 있으므로 **프로세스를 여러 개 띄우지 않는다**(gunicorn 다중 워커·서버 여러 대 금지).
- **앞단**: HTTPS를 끝내는 리버스 프록시(nginx, Caddy, IIS ARR 등) → `127.0.0.1:8000`.
- **저장소**:
  - `data/detour.db`(SQLite, WAL): 계정·작업 공간·초대·감사 기록·분류·사이트 카탈로그·제공·동의·사용 이력·연구 그룹·검수. **원본 사용자 데이터**다.
  - `data/` 아래 JSON·PNG: 진단·실행·판정 원본.
- **외부 호출**: 실제 진단은 대상 사이트 접속(Playwright Chromium)과 LLM API 호출을 한다. 키와 비용 상한은 `.env`·`DETOUR_DIAGNOSIS_MAX_CALLS`(진단당 AI 호출 상한)로 정한다.

## 2. 처음 설치
```
python -m venv .venv
.venv\Scripts\pip install -r requirements.txt
.venv\Scripts\python -m playwright install chromium
```

## 3. 환경 변수(운영)
| 이름 | 값 | 뜻 |
|---|---|---|
| `DETOUR_ENV` | `production` | 시작 전 점검이 하나라도 실패하면 서버를 띄우지 않는다 |
| `DETOUR_AUTH` | `on` | 로그인 모드(운영 필수). 이 컴퓨터에서 로그인 모드로 켜기: `start_service.ps1 [-Owner 이메일]`(D-041) |
| `DETOUR_SECRET_KEY` | 32자 이상 임의 문자열 | 세션 서명 키. 바꾸면 모든 로그인이 풀린다. 저장소·로그에 남기지 않는다 |
| `DETOUR_PLATFORM_ADMINS` | `a@x.com,b@x.com` | 사이트 심사·제공 검토 관리자 |
| `DETOUR_LOCAL_OPERATORS` | 이메일 | 이 컴퓨터의 기존 기록을 연결할 수 있는 사람(없으면 비워 둠) |
| `DETOUR_COOKIE_SECURE` | `1`(운영 기본) | HTTPS에서만 쿠키 전송. HSTS 헤더도 이때만 |
| `DETOUR_TRUST_PROXY` | `1` | 프록시가 넘기는 X-Forwarded-Proto/Host를 믿는다(프록시 뒤에서만) |
| `DETOUR_HOST` / `DETOUR_PORT` / `DETOUR_THREADS` | `127.0.0.1` / `8000` / `8` | waitress 바인딩 |
| `DETOUR_LLM_PROVIDER` | `openai` 등 | `fake`면 운영 점검에서 거절 |

## 4. 시작·확인
```
.venv\Scripts\python -m src.serve
curl http://127.0.0.1:8000/healthz      → {"status":"ok","schema":6}
```
- 시작할 때 `server_config.check()`가 데이터 폴더 쓰기, DB 무결성, 운영 필수 설정을 검사한다.
- DB 마이그레이션은 시작할 때 자동으로 적용된다(번호 순서로 한 번씩).
- 리버스 프록시 예(nginx): `proxy_set_header X-Forwarded-Proto $scheme; proxy_set_header X-Forwarded-Host $host;` + `DETOUR_TRUST_PROXY=1`.

## 5. 첫 관리자
1. `DETOUR_PLATFORM_ADMINS`에 관리자 이메일을 넣고 시작한다.
2. 그 이메일로 가입하면 사이드바에 ‘사이트 심사’·‘제공 검토’가 보인다.
3. 이 컴퓨터에 기존 기록이 있으면 `DETOUR_LOCAL_OPERATORS` 계정으로 ‘이 컴퓨터의 기록’에서 미리보기 뒤 연결한다(첫 가입자에게 자동으로 넘어가지 않는다).

## 6. 백업·복원
```
.venv\Scripts\python tools\db_backup.py backup               # 서버가 켜져 있어도 일관된 사본(data/backups/)
.venv\Scripts\python tools\db_backup.py verify <파일>
.venv\Scripts\python tools\db_backup.py restore <파일> --yes  # 서버를 끈 뒤에만. 현재 DB는 detour.db.before-restore로 보관
```
- 매일 1회 이상 `backup`을 예약한다(작업 스케줄러/cron). 백업 파일에는 비밀번호 해시·이메일이 있으므로 접근 권한을 제한한다.
- `data/` 폴더(진단·실행 원본 JSON·PNG)는 파일 백업으로 따로 보관한다.
- 복원 연습을 정기적으로 한다(T71).

## 7. 보안 설정 요약
- **세션**: 서명 쿠키, HttpOnly, SameSite=Lax, 12시간 만료, 운영에서 Secure.
- **쓰기 요청**: Origin(없으면 Referer)이 서비스 주소와 같아야 한다(CSRF).
- **로그인 잠금**: 같은 이메일로 15분 안에 5번 실패하면 15분 잠금.
- **응답 헤더**: CSP(외부 출처 없음, 인라인 스크립트는 템플릿의 작은 조각 때문에 허용), X-Frame-Options DENY, nosniff, Referrer-Policy same-origin, Permissions-Policy, HSTS(Secure일 때).
- **권한**: 다른 작업 공간 자원은 404, 쓰기 권한 없음은 403. 예전 단일 과제 흐름과 `/api/*`는 로그인 모드에서 닫힌다.
- **감사 기록**: 가입·로그인 성공/실패/잠금·로그아웃·공간 전환·초대·역할·내보내기·사이트 제안/심사·제공 생성/승인/검토/철회.

## 8. 공개 전 남은 차단 조건(이 문서 시점)
- [ ] HTTPS 앞단과 도메인 준비, `DETOUR_TRUST_PROXY` 설정 확인.
- [ ] 이메일 확인·비밀번호 재설정: 메일 발송 수단이 필요하다. 지금은 관리자가 DB에서 직접 처리해야 한다.
- [ ] 개인정보 처리방침·이용약관 화면과 동의(공개 서비스 법적 요건).
- [ ] 진단 비용: 사용자별 LLM 호출 상한·예산(T17·T18). 지금은 진단당 상한(`max_calls`)만 있다.
- [ ] 대상 사이트 정책(robots·이용약관) 확인 절차(B-09).
- [ ] 브라우저 격리(컨테이너·별도 계정)와 리소스 제한.
- [ ] 독립 보안 검토(인증·권한·데이터 제공 경로).
- [ ] 백업 예약과 복원 연습.
