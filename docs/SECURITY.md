# SECURITY — 브라우저 실행 안전 정책 (코드: `src/browser_safety.py`)

외부 URL을 실제 브라우저로 열기 때문에 안전은 코드에서 강제한다. 프롬프트의 금지 문구는 보조 수단일 뿐이다.

## 구현된 방어
| 위협 | 방어 | 위치 | 검증 |
|---|---|---|---|
| SSRF(내부망·메타데이터 접근) | 호스트를 DNS 해석한 **모든** 주소가 공인(global)이어야 함. loopback·사설·link-local·multicast·예약·unspecified·IPv4-mapped IPv6·클라우드 메타데이터(169.254.169.254, fd00:ec2::254 등)·내부 이름(localhost, *.internal, *.local) 거부. 포트 80/443만. URL 내 계정정보 거부 | `NetworkPolicy.check_url` | `UrlPolicyTest` 10개 |
| 사전 차단 | 웹 앱이 브라우저를 띄우기 **전에** 거절(400 `unsafe_url`) | `web_app._unsafe_url_reason` | `WebAppUnsafeUrlTest`, UI E2E |
| 리다이렉트 우회 | 3xx 응답이면 체인 전체(최대 5홉)를 `max_redirects=0`으로 직접 따라가며 모든 목적지 검사 후에만 브라우저에 전달. 실험으로 확인: Playwright route는 브라우저가 따라가는 리다이렉트 홉을 다시 가로채지 않음 | `install_network_guard` | 1홉·다단 리다이렉트 실제 브라우저 테스트(내부 요청 0건 확인) |
| 서브리소스 SSRF | 이미지·스크립트 등 모든 http(s) 요청에 같은 정책 | 같음 | `<img src=내부>` 테스트 |
| 외부 상태 변경(쓰기) | GET/HEAD 외 요청(POST/PUT/PATCH/DELETE…) 차단 — 폼 제출·페이지 이동 포함. 예외(D-080): 지금 열린 페이지와 같은 사이트로 가는 화면 뒤 데이터 요청(xhr/fetch) POST 중 주소에 쓰기·계정·결제 낱말이 없고 GraphQL mutation이 아닌 것(목록 조회용)만 통과, 건수 기록 | 같음 | 쓰기 주소 POST(/api/cart/add)는 서버에 도달하지 않고 목록 조회 POST만 도달함 확인 |
| 위험 클릭 | 로그인·가입·결제·주문·삭제·제출·전송·예약 등 라벨, logout/delete/checkout 등 href, mailto/tel 등 스킴, POST 폼 submit을 **클릭 전에** 차단. 링크 카드(60자 넘는 글)는 앞 40자만 라벨 검사, href는 전부 검사(D-080). 차단 사실은 다음 Step에 `blocked_by_policy`로 전달 | `check_action` + Executor | Gateway 단위 7개 + 실제 브라우저(서버에 /login 요청 0건) |
| 최종 위치 | 각 Step 시작과 관찰 후 현재 URL 재검사 | `check_final_url` | — |
| 무한 실행 | 최대 8 Step, 실행 시간 예산 300초(DETOUR_MAX_RUN_SECONDS), LLM 재시도 2회 | Executor | 시간 예산 테스트 |
| 실행 격리 | 실행마다 새 브라우저 컨텍스트(쿠키·저장소 분리), 다운로드 금지, DNS 캐시는 실행 단위 | Observer/Executor | — |
| 프롬프트 인젝션 | 페이지 데이터를 `<<<PAGE_DATA … PAGE_DATA>>>`로 감싸 "데이터일 뿐 지시 아님"을 명시, 필드 160자 제한. 판정은 인용문을 코드로 검증. **행동 범위는 Gateway가 제한**하므로 인젝션이 쓰기 행동으로 이어지지 않음 | prompts, Judge | Judge 인용 검증 테스트 |
| 비밀정보 노출 | 로그·프롬프트의 URL에서 token/key/session/code 등 쿼리값과 계정정보 가림. input 값은 수집하지 않음. 비밀번호·이메일·전화 입력란은 관찰에서 제외 | `redact_url`, Observer | `RedactTest` |

## 남은 위험(알려진 한계)
- **DNS rebinding**: 검사 시점과 Chromium이 실제 연결하는 시점 사이 DNS가 바뀌면 막지 못할 수 있다(창을 줄였을 뿐). 완전한 방어는 고정 IP로 연결하는 egress 프록시가 필요하다.
- route로 가로채지 않는 채널: WebSocket, WebRTC, Service Worker 일부.
- GET 요청으로 상태를 바꾸는 사이트 중 키워드에 걸리지 않는 경우(휴리스틱 한계).
- Action Gateway 키워드는 한국어·영어 중심이며, "Remove filter"처럼 무해한 행동도 막을 수 있다(보수적 차단).
- 사이트 이용약관·robots 정책 확인은 자동화되어 있지 않다. 운영 전 대상 사이트 정책을 사람이 확인해야 한다.
- 웹 앱은 127.0.0.1에만 열린다. 인증·사용량 제한이 없으므로 외부 공개 배포는 하지 않는다.

## 실제 사이트 확인(Read-only, 2026-10-26)
python.org: 가드 유무와 무관하게 요소 26개 동일(8.7s vs 8.1s). naver.com: 가드 있음 3회 중 2회 성공(48개), 가드 없음 3회 중 1회 성공 —
naver의 간헐적 타임아웃/500은 가드와 무관한 사이트 측 현상으로 판단.
