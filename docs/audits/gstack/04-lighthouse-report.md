# Lighthouse 보고서: DETOUR AI (web-quality-audit 대체)

## 측정 조건
| 항목 | 값 |
|---|---|
| 도구 | gstack에 `web-quality-audit` 스킬이 없어(설치된 62개 스킬 목록에 없음) **Google Lighthouse CLI 13.6.0**(`npx lighthouse`)을 사용 |
| 측정 시각 | 개선 전: 2026-11-16 11:18:12~11:19:37 UTC (20:18~20:19 KST) — 원본 `lighthouse/before/run-window-utc.txt` |
| 대상 | 운영 https://www.detourai.co.kr/ (배포 65c87cc), `/`와 `/community` 두 페이지 |
| 실행 환경 | Windows 11, Chrome 157.0.8103.52 headless(`--headless=new`), 로컬 PC(benchmarkIndex 2075.5). 같은 PC에서 다른 Chrome 프로세스(다른 세션의 테스트)가 돌고 있었다 — CPU 경합이 성능 점수를 낮출 수 있다 |
| 모바일 | Lighthouse 기본: 412×823 @1.75x, 모의 스로틀링(RTT 150ms, 1.6Mbps, CPU 4배 감속) |
| 데스크톱 | `--preset=desktop` |
| 횟수 | 조건마다 1회(운영 부하·Blob 호출을 줄이려 페이지 2개 × 2조건만 측정). 1회 측정이라 ±5점 안팎의 변동이 있을 수 있다 |
| INP | 실험실 측정이라 **측정 불가**(사용자 상호작용 필요). 현장 데이터(CrUX)도 확인하지 않음 |
| 원본 | `lighthouse/before/*.report.html` (HTML 안에 JSON 포함) |

## 점수 (개선 전)
| 페이지 | 조건 | Performance | Accessibility | Best Practices | SEO |
|---|---|---|---|---|---|
| 홈 `/` | 모바일 | **66** | 100 | 77 | 100 |
| 홈 `/` | 데스크톱 | 88 | 100 | 77 | 100 |
| 커뮤니티 `/community` | 모바일 | 87 | 100 | 77 | 100 |
| 커뮤니티 `/community` | 데스크톱 | 93 | 100 | 77 | 100 |

## 지표 (개선 전)
| 페이지·조건 | FCP | LCP | TBT | CLS | Speed Index | TTI | 전송량 | 요청 |
|---|---|---|---|---|---|---|---|---|
| 홈 모바일 | 1.6 s | 2.5 s | 430 ms | **0.333** | 4.7 s | 4.6 s | 2,714 KiB | 22 |
| 홈 데스크톱 | 1.1 s | 1.7 s | 0 ms | 0.051 | 1.7 s | 1.7 s | 2,714 KiB | 23 |
| 커뮤니티 모바일 | 1.6 s | 1.6 s | 460 ms | 0.005 | 3.3 s | 4.6 s | 2,713 KiB | 22 |
| 커뮤니티 데스크톱 | 1.1 s | 1.1 s | 10 ms | 0.075 | 1.6 s | 1.1 s | 2,713 KiB | 22 |

LCP 구성(홈 모바일): 서버 응답 290 ms + **요소 렌더 지연 2,166 ms**, LCP 요소 `section.ac-hero > p.answer`.
CLS 원인(홈 모바일): `body.is-home > main#main` 한 번의 이동 0.333.

## 전송 크기 상위 (홈 모바일)
| 리소스 | 전송 | 캐시 |
|---|---|---|
| `/static/fonts/PretendardVariable.woff2` | **1,999 KiB** | `Cache-Control: no-cache` |
| `/static/favicon.png` (2048×2048 PNG) | **332 KiB** | `no-cache` |
| AdSense `show_ads_impl_fy2021.js` | 167 KiB | Google |
| AdSense `adsbygoogle.js` | 57 KiB | Google |
| `/static/fonts/BarlowCondensed-Bold.ttf` | 51 KiB | `no-cache` |
| `/static/ac.css` | 17 KiB(압축) | `no-cache` |

`curl -I`로 확인: 정적 파일 응답이 모두 `Cache-Control: no-cache`, `X-Vercel-Cache: MISS` — Vercel CDN이 아니라 Flask 함수가 매번 응답한다(ETag로 재검증만 가능).

## 실패·경고 감사 항목과 해석
### Performance
| 감사 | 홈 모바일 결과 | 해석·원인 | 개선 방법 |
|---|---|---|---|
| cumulative-layout-shift | 0.333(나쁨 >0.25) | 2 MB 폰트가 늦게 도착해 `font-display: swap`으로 교체되는 순간 h1이 4줄→3줄로 줄며 아래 내용 전체가 이동(브라우저 관찰: 폼·설명문 40px 위로) | 폰트 하위 집합으로 도착 시간 단축, 재방문 캐시 |
| largest-contentful-paint | 2.5 s | 렌더 지연 2.2 s: 렌더 차단 CSS 5개·JS 2개 + LCP 문장(`p.answer`)이 `data-enter` 진입 애니메이션(투명→불투명)으로 늦게 보임 | LCP 후보(h1·설명문)를 진입 애니메이션에서 제외하는 것을 권고(모션 명세 D-026 결정이라 이번에는 바꾸지 않음) |
| total-byte-weight | 2,714 KiB | 폰트 74% | 폰트 하위 집합, 파비콘 축소 |
| cache-insight / uses-long-cache-ttl | 정적 파일 캐시 수명 0 | Flask 기본 `no-cache` | 정적 파일에 캐시 수명 부여 |
| render-blocking-insight | 예상 절감 620 ms | `ac.css`·`style.css`·`diagnosis.css`·`motion.css` 4개 CSS + `app.js`·`motion.js` | CSS 묶기·`defer` (이번 범위 밖) |
| total-blocking-time | 430 ms | 문서 파싱 847 ms, `motion.js` 595 ms, AdSense 421 ms(주 스레드) | 광고 지연 로드, 모션 스크립트 `defer` |
| unused-javascript | 147 KiB | 전부 AdSense | 광고 지연 로드 |
| bf-cache | 실패 | HTML 응답 `Cache-Control: private, no-store`(방문자별 화면) | 의도된 설정 — 유지 |

### Accessibility — 100
자동 감사 통과. 자동 감사가 보지 않는 항목(터치 영역 44px, 제목 순서, 동일한 탭 제목)은 `01-qa-report.md` ISSUE-006·011, REF-1.

### Best Practices — 77
| 감사 | 원인 |
|---|---|
| third-party-cookies | `googleads.g.doubleclick.net`의 `test_cookie`(AdSense) |
| inspector-issues | 같은 쿠키 문제(Chrome 제3자 쿠키 경고) |
광고 운영 결정(AdSense 도입 커밋 b324444. `DECISIONS.md`에는 D-번호가 없다)에 따른 결과다. 광고를 유지하면 이 점수는 그대로다.

### SEO — 100
canonical·description·og 태그(D-054)가 있어 자동 감사는 통과. 단 `<title>`이 모든 페이지에서 "DETOUR AI"로 같다(사용자 결정, `01` REF-1) — Lighthouse는 이를 감점하지 않는다.

## 개선 우선순위 (Lighthouse 인사이트 기준)
1. **폰트 2 MB → 하위 집합**: 전송량·LCP·CLS를 동시에 줄인다. 디자인(글꼴)은 그대로.
2. **정적 파일 캐시 수명**: 재방문 전송 0, 함수 호출 감소.
3. **파비콘 2048px PNG → 작은 아이콘**: 332 KiB → 수 KiB.
4. 광고 스크립트 지연 로드(운영·수익 결정 필요).
5. LCP 문장의 진입 애니메이션 제외(모션 명세 개정 필요).

## 개선 후 측정 1 — 727b073(글꼴 동적 하위 집합) 운영, 2026-11-16 12:48~12:50 UTC
| 페이지 | 조건 | Perf | A11y | BP | SEO | FCP | LCP | TBT | CLS | SI | 전송량 |
|---|---|---|---|---|---|---|---|---|---|---|---|
| 홈 | 모바일 | 69 | 100 | 77 | 100 | 3.7 s | 3.7 s | 310 ms | 0.056 | 6.8 s | 865 KiB |
| 홈 | 데스크톱 | 91 | 100 | 77 | 100 | 1.3 s | 1.3 s | 20 ms | 0.064 | 1.6 s | 760 KiB |
| 커뮤니티 | 모바일 | 78 | 100 | 77 | 100 | 3.6 s | 3.6 s | 220 ms | 0.003 | 3.7 s | 811 KiB |
| 커뮤니티 | 데스크톱 | 96 | 100 | 77 | 100 | 1.0 s | 1.0 s | 0 ms | 0.074 | 1.2 s | 811 KiB |

원본: `lighthouse/after-727b073/`. 전송량은 68~70% 줄었지만 모바일 FCP·LCP가 1.6→3.6 s로 늘었다. 원인 분석:
- 커뮤니티 모바일의 **관측(실제 로드) FCP는 1,345→1,421 ms로 거의 같고**, 모의(Lantern) FCP만 1,624→3,634 ms로 늘었다. 글꼴 조각 17~19개가 첫 그리기 전에 끝나 모의 계산이 이를 느린 회선 다운로드로 더했다.
- 실제 느린 회선 동작을 보려고 **같은 PC 로컬 A/B(DevTools 실제 throttling, 3회 중앙값, 홈 모바일)**를 했다(`lighthouse/local-ab/summary.txt`).

| 변형 | 성능 | FCP | CLS | TBT | SI | 전송 | 비고 |
|---|---|---|---|---|---|---|---|
| 수정 전(65c87cc) | 59 | 3,298 ms | 0.321 | 362 ms | 4,967 ms | 2,900 KB | 전체 글꼴 + swap |
| 727b073 동적 하위 집합 | **38** | 3,715 ms | **0.490** | **943 ms** | 3,976 ms | 1,068 KB | 조각마다 글자가 바뀌어 레이아웃 재계산(Style & Layout 1,090→1,985 ms) |
| **정정(d66cfd0)** | **64** | 3,180 ms | 0.321 | 213 ms | 4,752 ms | 2,574 KB | 전체 글꼴 + swap + 1년 캐시 |
| 참고 V3′ | 79 | 3,159 ms | 0.002 | 338 ms | 3,249 ms | 2,573 KB | 전체 글꼴 + `optional` — 첫 방문 첫 화면이 시스템 글꼴(`local-ab/v3b-optional-first-view.jpg`)이라 보류 |
| 참고 V4 | 39 | 4,140 ms | 0.333 | 563 ms | 8,534 ms | 6,482 KB | 하위 집합 + `optional` — 더 나쁨 |

결론: 동적 하위 집합은 되돌린다(d66cfd0). 모의 측정 한 번의 좋은 CLS(0.056)를 믿었으면 느린 회선 사용자에게 더 나쁜 화면을 남길 뻔했다. 최종 운영 측정과 비교는 `06-before-after.md`.
