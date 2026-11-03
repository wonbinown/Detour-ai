# Vercel 배포 (2026-11-03)

조건: 호스팅은 Vercel만 쓴다. 저장소 `wonbinown/Detour-ai`, 배포 브랜치 `prjprd-import`, 최종 도메인 `detourai.co.kr`.
운영(Production)은 `main`의 Next.js 데모가 계속 맡고, 새 버전이 검증될 때까지 건드리지 않는다.

## 지금 된 것

| 항목 | 상태 | 근거 |
|---|---|---|
| Next.js 빌드 오류(`Couldn't find any pages or app directory`) | 해결 | `vercel.json`의 `"framework": "flask"`가 이 브랜치에서만 프로젝트의 Next.js 설정을 덮는다 |
| Flask 진입점 | `app.py` → `src.web_app.app` | Vercel Flask 지원은 최상위 `app.py`의 `app`을 찾는다 |
| Python | 3.12(`.python-version`) | 로컬 3.11에서 전체 테스트 통과 |
| 함수 번들 | 약 200MB(Playwright 140MB 포함) / 한도 500MB | `.vercelignore`로 docs·tests·data 제외 |
| 쓰기 경로 | Vercel에서는 `/tmp/detour/data` | 코드 폴더는 읽기 전용, `/tmp`만 쓸 수 있다 |
| Preview 빌드 | 성공(`fd6b930`) | GitHub 배포 상태 `Preview: success` |

## Vercel 함수 안에서 그대로는 안 되는 것과 Vercel 안의 해결책

1. **Chromium(관찰·과제 수행)**: 번들에는 Playwright 파이썬 패키지만 있고 브라우저 실행 파일과 시스템 라이브러리가 없다.
   → **Vercel Sandbox**(마이크로 VM, 파이썬 SDK `vercel`)에서 `playwright install --with-deps chromium` 후 `observer`·`path_executor`를 실행하고, 결과 파일을 돌려받는다.
   함수는 Vercel이 넣어주는 OIDC 토큰으로 Sandbox를 만든다.
2. **진단 작업 스레드(`diagnosis.Worker`)**: 응답 뒤 함수 인스턴스는 멈추거나 사라질 수 있다. 진단 하나는 과제 수 × 수 분이 걸린다.
   → **Vercel Queues** 또는 **Workflow**: 단계(관찰 → Task Discovery → 과제별 수행 → 판정 → 보고서)를 메시지로 나눠, 한 번 호출이 최대 실행 시간 안에 끝나게 한다.
   실행 시간 한도: Hobby 300초, Pro 800초(베타 1800초).
3. **SQLite·JSON·스크린샷(`data/`)**: `/tmp`는 인스턴스마다 따로이고 사라진다. 그래서 가입한 계정이 다음 요청에서 없을 수 있다.
   → DB는 **Vercel Marketplace Postgres(Neon)**, 실행 기록·스크린샷은 **Vercel Blob**에 둔다.
   `platform_db`(SQLite)와 `data/` 파일 읽기·쓰기를 저장소 계층 하나로 모으는 작업이 필요하다.
4. **환경변수**: `DETOUR_AUTH=on`, `DETOUR_SECRET_KEY`(32자 이상), `DETOUR_PLATFORM_ADMINS`, `DETOUR_LLM_PROVIDER=openai`, `OPENAI_API_KEY`, `OPENAI_MODEL`, `DETOUR_SITE_URL=https://www.detourai.co.kr`, `DETOUR_REDIRECT_HOSTS=detourai.co.kr`, `DETOUR_ENV=production`, `DETOUR_TRUST_PROXY=1`, `DETOUR_COOKIE_SECURE=1`.
   Preview와 Production을 나눠서 넣는다.

## 자동 검증에 필요한 접근 권한

Preview 주소는 Vercel Authentication으로 보호되어 있어 자동 요청이 Vercel 로그인으로 302 이동한다.
아래 둘 중 하나가 있으면 사람 손 없이 검증할 수 있다.
- Vercel 프로젝트 → Settings → Deployment Protection → **Protection Bypass for Automation** 비밀값(요청 헤더 `x-vercel-protection-bypass`)
- Vercel 액세스 토큰(환경변수 설정·로그 확인·Sandbox·Blob·Postgres 연결까지 가능)

## 도메인 전환(승인 후에만)

1. 위 1~3을 구현하고 Preview에서 전 과정(URL → Task Discovery → 수행 → 판정 → 보고서) 자동 검증
2. Vercel 프로젝트 Settings → Environments → Production Branch를 `main` → `prjprd-import`로 변경
   (도메인이 이 프로젝트 `k-959c/detour-ai`에 연결돼 있다면 DNS 변경은 없다. 미확인: Vercel 접근 권한 필요)
3. 서치콘솔에 `https://www.detourai.co.kr/sitemap.xml` 다시 제출. 네이버 인증 메타 태그는 `templates/base.html`에 옮겨 두었다
4. 문제가 생기면 Production Branch를 `main`으로 되돌리거나, 직전 운영 배포를 Instant Rollback한다
