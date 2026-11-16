# QA 보고서: DETOUR AI (gstack /qa-only, 개선 전)

| 항목 | 값 |
|---|---|
| **일시** | 2026-11-16 20:23~20:45 KST |
| **대상 URL** | https://www.detourai.co.kr/ (운영) + http://127.0.0.1:5317 (로컬, 미배포 D-058/D-059 검증용) |
| **운영 배포** | `prjprd-import` 65c87cc (Vercel `detour-9jypee0ty`, Ready) — D-057 + Blob 장애 503 핫픽스. **D-058·D-059는 운영 미배포** |
| **로컬 검증 커밋** | `ui-ac-design` 600bcae (D-059), `DETOUR_LLM_PROVIDER=fake`, OpenAI 키 미로드 확인, 로컬 기록 사본(진단 7건·실행 38건) |
| **방식** | gstack v1.99.5.0 `/qa-only` 절차(차터 → 브라우저 프로브 → 증거 → `qa-report-template`)와 Health Score Rubric 적용, 보고만 함(제품 코드 수정 없음) |
| **브라우저** | gstack browse(`browse.exe`, 헤드리스) + 시스템 Chrome 157.0.8103.52(`GSTACK_CHROMIUM_PATH`). gstack setup의 Playwright Chromium 다운로드가 네트워크 시간 초과로 실패해 대체함 |
| **범위** | 운영: 주요 메뉴 14개, 예외 경로 6개, 모바일 6개 화면, 폼 검증, 내부 링크 61개, 콘솔. 로컬: 진단 리포트·과제 상세(행동 시각화)·UX 대시보드·첫 클릭·이미지 분석·챌린지 만들기 |
| **방문 페이지** | 운영 27개 URL(+링크 상태 61개) / 로컬 7개 |
| **스크린샷** | 운영 30장(`screenshots/before/`) / 로컬 12장(`screenshots/local/`) |
| **프레임워크** | Flask + Jinja 서버 렌더링(Vercel Python), Google AdSense 스크립트 |
| **휴대폰** | 375×812 뷰포트, iPhone 13 에뮬레이션(390×664, CLS 측정). 실기기 확인 필요: iOS Safari 입력 확대(ISSUE-009) |

## 운영 안전 조건 (이번 실행에서 지킨 것)
- 운영 사이트에는 **GET만** 보냈다. 진단 시작·로그인·가입·댓글·공유 등 POST는 보내지 않았다. 이유: 실제 사용자 데이터 변경 금지, 새 진단의 Sandbox·OpenAI 비용, 그리고 지금 운영 코드는 POST마다 Blob 목록 조회를 강제한다(`_cloud_sync_in`의 `force=request.method == "POST"`). Blob 저장소는 Hobby 고급 작업 한도(월 2,000회) 초과로 정지 상태다(다른 세션 확인, 65c87cc 커밋 메시지).
- 폼 검증은 제출 없이 `form.checkValidity()`로 확인했다.
- 로컬 서버는 fake LLM 모드이고 `OPENAI_API_KEY loaded: False`를 로그로 확인했다.

## 차터 (프로브 전 기록)
| # | 계약(기대 결과) | 위험 | 진입점 | 격리 | 종료 조건 |
|---|---|---|---|---|---|
| C1 | 홈·주요 메뉴가 200으로 열리고 콘솔 오류가 없다 | 핵심 동선 장애 | `/`, 상단·사이드 메뉴 | 비로그인 새 브라우저 | 14개 메뉴 확인 |
| C2 | 주소 입력 → 진단 시작이 흔한 입력 형식을 받는다 | 첫 전환 실패 | 홈·`/diagnoses`·`/challenges` 폼 | 제출하지 않고 검증만 | 6개 입력 사례 |
| C3 | 없는 주소·권한 없는 주소가 404/로그인으로 안전하게 끝난다 | 정보 노출·500 | `/d/x`, `/s/x`, `/c/x`, `/me`, `/admin/flags` 등 | 비로그인 | 6개 예외 + 2개 권한 |
| C4 | 375px에서 가로 넘침 없이 쓸 수 있다 | 모바일 이탈 | 홈·커뮤니티·탐색·로그인·챌린지·진단 | 뷰포트 375 | 6개 화면 |
| C5 | 내부 링크가 깨지지 않는다 | 404 | 홈·커뮤니티·탐색·챌린지·처리방침의 링크 | GET | 61개 상태 |
| C6 | 진단 결과·행동 시각화·D-059 기능이 기록과 맞게 보인다 | 핵심 가치 미전달 | 로컬 `/d/<id>`, `/t/<task>`, `/dashboard`, `/first-click`, `/analyze/image` | 로컬 사본·fake | 7개 화면 |

## Health Score: 87/100 (운영, 개선 전)

| 분류 | 점수 | 근거 |
|---|---|---|
| Console | 100 | JS 오류 0. 404 페이지의 `Failed to load resource: 404`는 의도한 404 요청이라 제외 |
| Links | 100 | 내부 링크 61개 모두 200 |
| Visual | 100 | 깨진 레이아웃·가로 넘침 없음(375px 6개 화면) |
| Functional | 67 | Critical 1(ISSUE-001), Medium 1(ISSUE-003) |
| UX | 78 | Medium 2(ISSUE-002, 007), Low 2(ISSUE-009, 010) |
| Performance | 92 | Medium 1(ISSUE-005) |
| Content | 89 | Medium 1(ISSUE-004), Low 1(ISSUE-008) |
| Accessibility | 89 | Medium 1(ISSUE-006), Low 1(ISSUE-011) |

계산: 0.15×100 + 0.10×100 + 0.10×100 + 0.20×67 + 0.15×78 + 0.10×92 + 0.05×89 + 0.15×89 = 87.1 → **87**.
로그인 후 화면과 POST 흐름은 시험하지 않았으므로 Functional·UX 점수는 **잠정(provisional)**이다.

## Top 3 (먼저 고칠 것)
1. **ISSUE-001: 새 진단을 시작할 수 없음(저장소 정지)** — 모든 페이지에 "새 진단과 과제 수행을 잠시 받지 않습니다" 공지. 다른 세션이 원인(Blob 고급 작업 한도 초과) 대응 중.
2. **ISSUE-003: `www.naver.com`처럼 https:// 없이 넣은 주소를 받지 않음** — 브라우저가 "URL을 입력하세요."로 막고, 서버도 스킴이 없으면 거부.
3. **ISSUE-005: 모바일 첫 화면이 느리고 흔들림** — 모든 페이지가 2.0MB 폰트·332KB 파비콘을 캐시 없이 받음, 홈 모바일 CLS 0.333.

## Console Health
| 오류 | 횟수 | 처음 본 곳 |
|---|---|---|
| (JS 오류·미처리 예외 없음) | 0 | — |
| `Failed to load resource: 404` (의도한 404 주소 방문) | 6 | `/nonexistent-page` — 점수 제외 |

## Summary
| 심각도 | 개수 |
|---|---|
| Critical | 1 |
| High | 0 |
| Medium | 6 |
| Low | 4 |
| **합계** | **11** (+ 참고 2) |

## Issues

### ISSUE-001: 새 진단·과제 수행 불가 — 진단 기록 저장소 정지
| 항목 | 값 |
|---|---|
| **심각도** | critical |
| **분류** | functional |
| **URL** | 전 페이지(공지), `POST /diagnoses` |

**관찰:** 모든 페이지 상단(홈은 히어로 아래)에 "진단 기록 저장소를 일시적으로 사용할 수 없어 새 진단과 과제 수행을 잠시 받지 않습니다" 공지가 보인다. 운영 코드(65c87cc)는 저장소 장애 중 `create_diagnosis`가 503과 같은 문장을 돌려준다(`src/web_app.py` `if cloud_store.outage(): return page(STORAGE_DOWN_MESSAGE, url, 503)`).
**기대:** 주소를 넣으면 진단이 접수된다.
**증거:** `screenshots/before/01-home-desktop-full.png`, `15-diagnoses.jpg`, 65c87cc 커밋 메시지(Blob `limits-exceeded-suspended`).
**확인 수준:** 공지와 코드 경로로 확인. 운영 POST는 보내지 않았다(위 안전 조건).
**가설·추가 확인:** 원인은 Vercel Blob Hobby 고급 작업(월 2,000회) 초과로 저장소가 정지된 것(다른 세션 보고: 2,056회). 페이지 요청마다(인스턴스당 60초 1회, POST는 매번) Blob 목록 조회를 하는 구조가 원인. 호출 절감 수정은 다른 세션(detourai-28·92)이 진행 중이며, 정지 해제 시점(30일 또는 다음 집계 주기)은 확인 불가.

### ISSUE-002: 장애 중에도 진단 폼이 그대로 열려 있고, 홈의 공지는 진단 버튼보다 한참 아래
| 항목 | 값 |
|---|---|
| **심각도** | medium |
| **분류** | ux |
| **URL** | `/`, `/diagnoses`, `/challenges` |

**관찰:** 데스크톱 홈에서 공지는 히어로 그림 뒤(y≈820px)에 있고, 모바일 첫 화면(375×812)에는 보이지 않는다. 진단 시작 버튼은 활성 상태다(`disabledBtn:false`).
**기대:** 받지 않는 기능이면 버튼 옆에서 먼저 알리거나 버튼을 비활성화한다.
**재현:** 1) 모바일로 `/` 열기 → 첫 화면에 공지 없음(`02-home-mobile-viewport.jpg`) 2) 주소 입력 후 진단 시작 → 서버가 503 안내(코드 경로).
**영향:** 사용자는 주소를 입력하고 눌러 본 뒤에야 서비스가 멈춘 것을 안다.

### ISSUE-003: https:// 없이 입력한 주소를 거부
| 항목 | 값 |
|---|---|
| **심각도** | medium (우회 가능: 전체 주소 입력·예시 버튼) — 도달 범위가 넓어 수정 우선순위는 높음 |
| **분류** | functional |
| **URL** | `/`(form#new), `/diagnoses`, `/challenges` |

**관찰:** 입력란이 `type="url"`이다. 제출 없이 `checkValidity()`로 확인한 결과:

| 입력 | 통과 | 브라우저 메시지 |
|---|---|---|
| (빈칸) | 아니오 | 이 입력란을 작성하세요. |
| `abc` | 아니오 | URL을 입력하세요. |
| `www.naver.com` | **아니오** | **URL을 입력하세요.** |
| `javascript:alert(1)` | 예 | (서버가 거부: `observer.validate_url`) |
| `http://localhost:8000` | 예 | (서버 SSRF 검사가 거부: `_unsafe_url_reason`) |
| `https://www.gov.kr/` | 예 | |

서버도 `observer.validate_url`이 스킴이 `http`/`https`가 아니면 "http:// 또는 https://로 시작하는 주소를 입력하세요."로 거부한다.
**기대:** 사람들이 가장 흔히 쓰는 `naver.com`·`www.naver.com`을 `https://`를 붙여 받아들인다. 위험한 스킴(`javascript:` 등)은 계속 막는다.
**영향:** 첫 전환 단계에서 "URL을 입력하세요."라는 일반 메시지만 보고 막힌다. 무엇을 고쳐야 하는지 알려 주지 않는다.

### ISSUE-004: 방문자가 볼 수 있는 실제 AI 행동 기록이 없음
| 항목 | 값 |
|---|---|
| **심각도** | medium |
| **분류** | content |
| **URL** | `/`, `/explore`, `/challenges` |

**관찰:** 홈 히어로는 "예시 그림 · 실제 사이트 아님", 사이트 탐색은 "등록 사이트 18개 · 공개 진단이 있는 사이트 0개", 60초 챌린지는 "아직 공개한 데모가 없습니다"(`01-home-desktop-full.png`, `11-explore.jpg`, `18-challenges.jpg`).
**기대:** 서비스의 핵심 가치(AI가 실제로 지나간 길과 막힌 지점)를 진단 전에 한 건이라도 볼 수 있다.
**참고:** 로컬 D-059 홈은 실제 실행 기록을 히어로에 재생한다(`local/L12-home-d059-desktop-2.jpg`). 운영에서는 공개 진단이 없고 저장소도 정지라 같은 화면을 볼 수 없다. 공개 여부는 운영팀 결정이 필요하다.

### ISSUE-005: 모든 페이지가 2.0MB 폰트·332KB 파비콘을 캐시 없이 받고, 홈 모바일 CLS 0.333
| 항목 | 값 |
|---|---|
| **심각도** | medium |
| **분류** | performance |
| **URL** | 전 페이지 |

**관찰:**
- `curl -I`: `/static/fonts/PretendardVariable.woff2` 2,057,688B, `/static/favicon.png` 339,141B, `/static/ac.css` 71,577B — 모두 `Cache-Control: no-cache`, `X-Vercel-Cache: MISS`(정적 파일도 Flask 함수가 응답).
- Lighthouse 13.6.0 홈 모바일: 성능 66, 전송량 2,714KiB 중 폰트 1,999KiB, CLS 0.333(원인 요소 `body.is-home > main#main`). 자세한 수치는 `04-lighthouse-report.md`.
- 브라우저 레이아웃 이동 관찰(iPhone 13 에뮬레이션): 폰트 교체 순간 h1이 줄어들며 `FORM#new`·`P.answer`가 40px 위로 이동.
**기대:** 첫 방문 전송량이 작고, 재방문은 캐시로 받으며, 글꼴 교체로 화면이 흔들리지 않는다.

### ISSUE-006: 모바일 터치 영역이 44px보다 작음
| 항목 | 값 |
|---|---|
| **심각도** | medium |
| **분류** | accessibility |
| **URL** | `/`, `/auth/login`, `/auth/signup`(상단 메뉴형 머리글) |

**관찰(375px):** 상단 메뉴 링크 63×23px(사이트 탐색·UX 커뮤니티·내 프로젝트·과제 기록), 예시 칩 64~100×32px, 새 진단·로그인·회원가입 65×34px, '다시 재생' 82×36px.
**기대:** WCAG 2.5.8(최소 24px)은 충족하나 모바일 권장 44px에 못 미친다. 특히 상단 메뉴 4개가 23px 높이로 붙어 있어 오터치가 쉽다.

### ISSUE-007: 홈·로그인 화면과 나머지 화면의 내비게이션 체계가 다름
| 항목 | 값 |
|---|---|
| **심각도** | medium |
| **분류** | ux |
| **URL** | `/`, `/auth/*` vs `/explore`, `/community`, `/challenges`, `/diagnoses` 등 |

**관찰:** 홈·로그인은 상단 메뉴(사이트 탐색 · UX 커뮤니티 · 내 프로젝트 · 과제 기록 · 새 진단 · 로그인 · 회원가입). 나머지는 왼쪽 사이드바(처음 화면 · 사이트 탐색 · UX 커뮤니티 · **60초 챌린지**, 로그인·가입). '60초 챌린지'는 홈 메뉴에 없고, '내 프로젝트·과제 기록'은 비로그인 사이드바에 없다(`01-home-desktop-full.png` vs `11-explore.jpg`).
**기대:** 같은 서비스 안에서 같은 메뉴 항목·순서를 쓴다.

### ISSUE-008: 404 화면 문구가 일반 페이지에도 '진단이나 기록이 없다'고 말함
| 항목 | 값 |
|---|---|
| **심각도** | low |
| **분류** | content |
| **URL** | `/nonexistent-page` 등 |

**관찰:** 제목 "요청을 처리하지 못했습니다", "단계: 찾을 수 없음", 본문 "주소에 해당하는 진단이나 기록이 없습니다. 진단 목록에서 다시 찾아 주세요."가 모든 404에 나온다(`25-nonexistent-page.jpg`). 오류색(분홍) 상자다.
**기대:** "페이지를 찾을 수 없습니다"처럼 상황에 맞는 문장, 내부 용어('단계') 없이.

### ISSUE-009: 모바일 일부 입력란 글자가 15px — iOS Safari에서 누르면 화면이 확대됨
| 항목 | 값 |
|---|---|
| **심각도** | low |
| **분류** | ux |
| **URL** | `/explore`(검색), `/challenges`(주소) |

**관찰:** `input[type=search] 15px`, `input[type=url] 15px`(로그인·진단 폼은 16~17px). iOS는 16px 미만 입력란에 초점이 가면 자동 확대한다. **실기기 미확인**.

### ISSUE-010: 모바일 사이트 탐색 첫 화면이 필터 양식으로만 채워짐
| 항목 | 값 |
|---|---|
| **심각도** | low |
| **분류** | ux |
| **URL** | `/explore` |

**관찰:** 375px 첫 화면에 검색·분야·진단 상태·정렬·찾기 버튼이 모두 펼쳐져 결과가 보이지 않는다(`35-explore-mobile.jpg`).

### ISSUE-011: 페이지 제목(h1)보다 사이드바 h2가 먼저, 두 번 나옴
| 항목 | 값 |
|---|---|
| **심각도** | low |
| **분류** | accessibility |
| **URL** | 사이드바가 있는 모든 화면 |

**관찰:** 제목 순서가 `H2 둘러보기 → H2 커뮤니티 → H2 둘러보기 → H2 커뮤니티 → H1 …`(모바일·데스크톱 메뉴가 DOM에 모두 있음). 화면 낭독기 제목 탐색에서 메뉴 제목이 본문보다 먼저 두 번 나온다.

### 참고(점수 제외)
- **REF-1 탭 제목이 모든 페이지에서 "DETOUR AI"**: `templates/base.html`에 "탭 제목은 'DETOUR AI'로 고정(사용자 요청 2026-11-15)"이 있어 결함이 아니라 결정으로 본다. 다만 WCAG 2.4.2(페이지 제목)와 탭·방문 기록 구분에는 불리하다 — 결정을 다시 볼 때 근거로 남긴다.
- **REF-2 광고 스크립트**: 404·처리방침을 포함한 모든 페이지에서 AdSense 스크립트(약 250KB)와 제3자 쿠키(`test_cookie`)가 로드된다. Lighthouse 권장사항 77의 원인이다(04 보고서).

## 미배포 기능(D-058·D-059) 로컬 검증 — 운영 점수에 넣지 않음
| 화면 | 결과 | 증거 |
|---|---|---|
| 진단 리포트 `/d/<id>` (첫 화면 자동 점검 포함) | 200, 콘솔 오류 0, 375px 가로 넘침 없음(코드 블록은 내부 스크롤) | `local/L01`, `L07` |
| 과제 상세 `/d/<id>/t/T-002` (AI 행동 시각화: 경로·단계 재생·클릭 위치·행동 기록) | 200, 이미지 3개 깨짐 0 | `local/L02`, `L08` |
| UX 대시보드 `/d/<id>/dashboard` | 200, "비공개 · 나만 봄", "공개해야 공유할 수 있습니다" | `local/L03`, `L09` |
| 첫 클릭 테스트 만들기 `/d/<id>/first-click` | 200(만들기 화면) | `local/L04` |
| 화면 이미지 분석 `/analyze/image` | 200, 동의 체크·EXIF 제거·4MB·하루 10회 안내 | `local/L05` |
| 60초 챌린지 만들기 `/d/<id>/challenge` | 200 | `local/L06` |
| D-059 홈 | '주소로 진단 / 화면 이미지로 분석 / 직접 참여하기' 3갈래와 실제 실행 기록 재생 | `local/L10~L12` |

- 이미지 분석·첫 클릭은 D-059 결정대로 운영에서 `DETOUR_FEATURES`로 꺼 둘 예정이다(운영 환경 변수 목록에 `DETOUR_FEATURES` 없음 → 꺼짐).
- 실제 분석 실행(이미지 업로드·첫 클릭 참여)은 fake 모드에서도 하지 않았다.

## 시험하지 못한 것(한계)
- 로그인 후 화면, 진단 시작·과제 수행·공유 링크 만들기·댓글 등 **모든 POST 흐름**(운영 데이터·비용·Blob 보호).
- 실제 공유 링크(`/s/<token>`)로 남의 진단 보기 — 운영에 공개 진단이 없다. 잘못된 토큰이 404인 것만 확인.
- 실기기 iOS/Android, 키보드 전체 순회.
- Probe budget: 900초(Full) 기준으로 진행했으나 gstack 시간 가드(`gstack-qa-deadline`)는 쓰지 않았다. Guarded command time: unmeasured.

## 제안 회귀 테스트(작성하지 않음)
- **ISSUE-003** `tests/`의 진단 생성 테스트에 행 추가: `POST /diagnoses url=www.example.com` → 303(진단 생성), `url=javascript:alert(1)` → 400 유지.
  Value: protects=스킴 없는 주소 접수; fails_when=정규화가 빠지거나 위험 스킴까지 통과; why_new=현재 테스트는 https 주소만 씀; seam=none; no_claim=실제 사이트 접속(로컬 fixture)
- **ISSUE-005** 정적 응답 헤더 테스트: `/static/ac.css` 응답에 `max-age`가 0보다 큼.
  Value: protects=정적 파일 캐시; fails_when=캐시 설정이 사라짐; why_new=정적 헤더 테스트 없음; seam=none; no_claim=Vercel CDN 동작(Flask 테스트 클라이언트)
