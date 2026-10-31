# DETOUR AI — Motion Site Prompt v1 (2026-10-31, D-026)

이 문서는 프롬프트이면서 디자인 명세입니다. 화면을 고칠 때는 이 문서부터 고치고, 코드는 이 문서를 따릅니다.
형식은 MotionSites 프롬프트 순서를 따릅니다: 스택 → 글꼴 → 색 토큰 → 유틸리티 → 섹션별 지정 → 애니메이션.
MotionSites 프롬프트에서 비어 있던 모션 수치(시간·곡선·지연·간격)는 Motion(motion.dev) 문서의 원칙으로 채웠습니다(출처는 §10).
기존 방향(DESIGN_DIRECTION.md, D-023)은 그대로 유지하고, 이 문서는 그 위에 모션과 체계를 더합니다.

---

## 0. 프롬프트 본문

> Build the DETOUR AI web app as a **motion-first, route-map product**, not a landing-page template.
> An AI agent tries tasks on the user's website. Every page we show is a record of what it actually did.
> The signature visual is the **route map**: pages are stations, clicks are segments, and the result is the terminal shape.
> Motion exists to tell that story in order: **arrive, travel, end**. It never invents data.
> Stack: Flask + Jinja templates, plain CSS, plain JS (no build step, no CDN, no framework).
> Animate only `transform` and `opacity`, through the Web Animations API or CSS keyframes, using the tokens in §5.
> Everything below is a specification. Use the exact values.

## 1. 스택과 제약
- 서버가 그린 HTML이 **최종 상태**입니다. 애니메이션은 그 위에 잠깐 얹힙니다.
  - WAAPI `fill: "backwards"`를 씁니다. 애니메이션이 끝나면 원래 스타일로 돌아갑니다.
  - 그래서 스크립트가 멈추거나 실패해도 내용이 숨겨진 채로 남지 않습니다.
  - CSS로 처음부터 숨겨 두는 방식(`opacity: 0` 기본값)은 금지합니다.
- 첫 움직임은 첫 그리기 전에 만듭니다. 본문 끝 스크립트가 실행될 때 이미 페인트 기록이 있으면(기기가 바쁠 때) 화면 안의 첫 움직임은 건너뜁니다. 숨겼다 다시 그리는 깜빡임을 막기 위해서입니다.
- 외부 스크립트·폰트 CDN을 쓰지 않습니다. 모든 자산은 `static/`에 둡니다.
- 파일 구성:
  - `static/motion.css`: 모션 토큰, 키프레임, 스크롤 연동, 화면 전환
  - `static/motion.js`: 노선 그리기, 노선 재생, 입장, 수행 중 변화 반영
  - `static/style.css`, `static/diagnosis.css`: 색·글자·배치

## 2. 글꼴
| 역할 | 글꼴 | 굵기 | 쓰는 곳 |
|---|---|---|---|
| 본문·제목 | IBM Plex Sans KR (`static/fonts`, OFL) | 400 / 600 | 모든 한글 |
| 표지 숫자 | Barlow Condensed | 600 / 700 | 로고, 단계 번호, 큰 숫자 |
| 인용 | IBM Plex Mono | 400 | 화면에서 그대로 옮긴 글자(판정 인용문)에만 |

글자 크기 단계는 6개에 표시용 하나를 더합니다.
- 기본 6단계: 12 / 14 / 16(본문) / 21 / 28 / 44(`clamp(32px, 4.4vw, 44px)`)
- 표시용 `--fs-display: clamp(32px, 5.6vw, 68px)`: 첫 화면 제목에만 씁니다. 자간 -0.04em, 줄 간격 1.08.

## 3. 색 토큰
밝은 화면(측량지)과 어두운 화면(다크 모드)은 기존 토큰을 유지합니다(`style.css :root`).
첫 화면 히어로는 테마와 상관없이 **밤의 아스팔트** 무대입니다(motion.dev의 검은 무대 + 단일 강조색 구조를 우리 재료로 바꾼 것).

| 토큰 | 값 | 뜻 | 대비 |
|---|---|---|---|
| `--night` | `#17191B` | 무대 바탕(밤의 노면) | 기준 |
| `--night-2` | `#212427` | 무대 위 입력창 바탕 | |
| `--night-line` | `#3A3F42` | 무대 위 선 | 장식 |
| `--night-ink` | `#EEF0EB` | 무대 위 글자 | 15.4:1 |
| `--night-ink-2` | `#A9B0AB` | 무대 위 보조 글자 | 8.0:1 |
| `--amber` | `#F2A900` | 노선·에이전트 표지·주 버튼 바탕 | 무대 대비 8.8:1 |
| `--night-ok` | `#4DB497` | 무대 위 도착 종점 | 7.0:1 |
| `--night-no` | `#E7826F` | 무대 위 도달 못 함 | 6.6:1 |

호박색 버튼 위 글자는 `--night`입니다(8.8:1).

## 4. 간격·모서리·깊이
- 간격 단계: 4 / 8 / 12 / 16 / 24 / 32 / 48 / 72px. 새 코드는 이 값만 씁니다.
- 모서리는 위계별로 나눕니다(D-023).
  - 표지형 칩 4px
  - 버튼·입력 6px
  - 카드 10px
  - 패널에는 상자를 쓰지 않습니다.
- 그림자를 쓰지 않습니다. 깊이는 바탕색 차이(paper / sheet / night)로만 냅니다.
- 유리 효과(backdrop blur)와 그라데이션 테두리를 쓰지 않습니다. MotionSites의 `.liquid-glass`는 **의도적으로 가져오지 않았습니다**. 주제와 무관한 AI 기본값이기 때문입니다.

## 5. 모션 시스템

### 5.1 원칙
1. **이야기 순서대로 움직인다.** 노선의 움직임은 기록 순서(역 → 구간 → 다음 역 → 종점)를 그대로 따릅니다. 장식 반복은 쓰지 않습니다.
2. **transform과 opacity만 움직인다.** 막대는 `width`가 아니라 `scaleX`로 움직입니다. Motion Performance 문서가 이 둘을 가장 싸게 그려지는 속성으로 꼽습니다.
3. **도착은 스프링, 이동은 가감속.**
   - 역에 닿거나 종점이 나타나는 일은 물리 스프링으로 표현합니다(살짝 넘쳤다 자리 잡음).
   - 구간을 지나가는 일은 `ease-in-out`(차량 가감속)입니다.
4. **화면마다 대표 움직임(L3)은 하나.** 나머지는 조용한 입장(L1)과 반응(L0)만 둡니다.
5. **실제 값 사이만 움직인다.** 진행 막대는 서버가 저장한 이전 값과 새 값 사이만 움직입니다. 숫자를 0부터 세어 올리지 않습니다. 기록에 없는 역을 그리지 않습니다.
6. **사람이 멈출 수 있다.** 자동 재생은 5초 안에 스스로 끝나고, "다시 재생"으로만 다시 봅니다(WCAG 2.2.2).
7. **움직임 줄이기를 존중한다.** 설정이 켜져 있으면 모든 움직임을 끄고 최종 상태만 보여 줍니다(§5.5).

### 5.2 토큰 (`static/motion.css :root`)
| 토큰 | 값 | 쓰는 곳 |
|---|---|---|
| `--dur-press` | 100ms | 버튼 누름(scale .97) |
| `--dur-fast` | 160ms | 색 바뀜, 호버 |
| `--dur-state` | 240ms | 상태 글자 교체, 칩 |
| `--dur-enter` | 420ms | 블록 입장 |
| `--dur-draw` | 260ms | 리포트 노선 구간 그리기 |
| `--dur-hop` | 560ms | 히어로 재생에서 한 구간 이동 |
| `--dwell` | 380ms | 히어로 재생에서 역에 머무는 시간 |
| `--ease-out` | `cubic-bezier(.22, 1, .36, 1)` | 입장 |
| `--ease-in` | `cubic-bezier(.4, 0, 1, 1)` | 퇴장 |
| `--ease-inout` | `cubic-bezier(.65, 0, .35, 1)` | 구간 이동·그리기 |
| `--ease-spring-soft` / `--dur-spring-soft` | `linear(…)` 41점 / 680ms | 스위치, 진행 막대 |
| `--ease-spring-pop` / `--dur-spring-pop` | `linear(…)` 53점 / 880ms | 역 도착, 종점 |
| `--stagger` | 60ms | 목록 항목 사이(최대 8개까지만 늦춤) |
| `--stagger-stop` | 200ms | 리포트 노선의 역 사이(다음 역 점은 앞 구간 선이 닿을 무렵 튀어나온다) |
| `--stagger-row` | 110ms | 리포트 과제 줄 사이 |
| `--rise` | 12px | 입장 시 아래에서 올라오는 거리 |

**스프링 정의**
- 매개변수의 뜻은 Motion `spring`과 같습니다. 이 값을 감쇠 진동 식으로 계산해 CSS `linear()` 점으로 옮겼습니다.
  - soft: bounce 0, visualDuration 0.42s. 넘침 없이 476ms에 98% 도달합니다.
  - pop: bounce 0.3, visualDuration 0.5s. 최고 104.6%까지 넘쳤다가 304ms에 98% 도달합니다.
- 계산 식(질량 1): 강성 k = (2π ÷ (visualDuration × 1.2))², 감쇠비 = 1 − bounce.
- 재현 스크립트: `tools/spring_easing.py`.
- `linear()`를 지원하지 않는 브라우저는 `--ease-out` 곡선을 씁니다.

### 5.3 움직임 위계
| 단계 | 뜻 | 예 | 화면당 |
|---|---|---|---|
| L0 반응 | 사람의 입력에 즉시 답함 | 버튼 누름, 스위치, 호버 색 | 제한 없음 |
| L1 입장 | 처음 열 때 내용이 자리를 잡음 | 제목·첫 블록 아래에서 12px, 60ms 간격 | 첫 화면 높이 안의 블록만 |
| L2 상태 변화 | 서버 기록이 바뀐 곳만 알려 줌 | 새 역 추가, 과제 상태 변경, 진행 막대 | 바뀐 곳만 |
| L3 대표 | 그 화면의 이야기 | 홈 노선 재생, 리포트·과제 노선 그리기, 수행 중 지금 역 | **하나** |

### 5.4 패턴(타임라인)
**A. 노선 그리기 (리포트·과제 화면의 L3)**
- 역 j(0부터)의 시작 시각: `t0 + j × 200ms`.
  - 점: scale .4 → 1, opacity 0 → 1, spring-pop.
  - 역 이름과 클릭 이름: opacity 0 → 1, translateY 4 → 0px, 420ms ease-out, 60ms 늦게 시작.
  - 이 역에서 나가는 구간 선: scaleX 0 → 1(세로 노선이면 scaleY), 260ms ease-inout, 40ms 늦게 시작. 다음 역 점(200ms)이 커지는 동안 선이 닿는다.
- 종점: scale .2 → 1, spring-pop.
- 리포트에서 과제 줄 i의 t0 = `120 + i × 110ms`.
- 처음 화면 높이 안에 있는 노선만 그립니다. 아래쪽 노선은 이미 그려진 채로 둡니다(숨겼다 다시 그리는 깜빡임 금지).

**B. 노선 재생 (홈 히어로의 L3, 실제 기록)**
- 에이전트 표지(호박색 마름모 18px, 브랜드 표지와 같은 모양)가 역에서 역으로 이동합니다. 그 뒤로 구간 선이 그려집니다.
- 시간 순서:
  - 400ms: 첫 역 점과 표지가 나타남(spring-pop).
  - 구간 j(0부터)의 시작 시각 Tj = `400 + j × (hop + dwell)`.
    - 표지 이동과 선 그리기가 동시에 시작합니다(hop, ease-inout).
    - 클릭 이름은 Tj + 0.3 × hop에 나타납니다.
    - 도착 역의 점과 이름은 Tj + hop에 나타납니다(spring-pop).
    - 도착 순간 표지 주위로 고리가 한 번 퍼집니다(scale 1 → 2.4, opacity .6 → 0, 600ms ease-out).
  - 마지막: 표지가 사라지고(scale 1 → .6, opacity → 0, 240ms ease-in) 종점 모양이 spring-pop으로 나타납니다. 결과 글자는 그 뒤 120ms에 나타납니다.
- 전체 길이(종점 스프링이 끝나는 시각까지)는 4.6초 이하입니다. 구간이 많으면 한 구간 시간(hop + dwell)을 `(4600 − 880 − 120 − 760) ÷ (역 수 − 2 + hop 비율)`로 줄입니다.
- 재생 후에는 멈춘 상태로 둡니다. "다시 재생" 버튼으로만 다시 봅니다.
- 데이터는 가장 최근 끝난 진단의 실제 과제 기록입니다. 도착한 과제를 먼저 고르고, MOCK 기록은 쓰지 않습니다.
  - 아래에 "실제 진단 기록을 빠르게 다시 그린 것"이라고 밝히고, 그 과제 결과로 가는 링크를 둡니다.
  - 기록이 없으면 설명 그림(역 이름 "첫 화면 / 메뉴 / 목표 화면")으로 보여 주고 "설명 그림"이라고 밝힙니다.

**C. 수행 중 변화 (L2)**
- 새로 생긴 역: x −10px → 0, opacity 0 → 1, spring-soft. 바로 앞 구간 선은 scaleX 0 → 1, 260ms.
- 상태가 바뀐 과제 줄: 상태 글자 translateY 6 → 0, opacity 0 → 1, 240ms ease-out.
- 진행 막대: 이전 저장값에서 새 저장값까지 `scaleX`, spring-soft.
- 지금 수행 중인 역(L3): 고리가 퍼지는 신호(scale 1 → 2.2, opacity .5 → 0, 1.6초 반복). 화면에서 유일한 반복 움직임입니다.

**D. 입장 (L1)**
- `[data-enter]` 요소를 문서 순서대로 움직입니다: opacity 0 → 1, translateY 12 → 0px, 420ms ease-out, 60ms 간격.
- 첫 화면 높이 안의 요소만 움직입니다. 최대 8개까지만 늦추고, 9번째부터는 함께 들어옵니다.
- 아래쪽 목록(`.reveal`: 발견 항목, 단계 카드, 먼저 볼 문제, 진단 카드)은 화면에 들어오기 직전(아래 12% 여유)에 같은 움직임으로 한 번 올라옵니다(IntersectionObserver + WAAPI).
- CSS 스크롤 연동(`animation-timeline: view()`)은 쓰지 않습니다. 화면 밖 요소를 미리 투명하게 두기 때문에 전체 화면 캡처·인쇄에서 내용이 빠졌습니다(실측).

**E. 화면 전환**
- 같은 사이트 안의 이동은 교차 문서 View Transition입니다(`@view-transition { navigation: auto }`). 바탕은 200ms 교차 페이드합니다.
- 리포트의 과제 줄 노선과 과제 결과 화면의 노선은 같은 이름(`route-<과제 ID>`)으로 이어집니다. 줄을 누르면 그 노선이 결과 화면의 자리로 옮겨 갑니다(360ms ease-out). Motion의 `layoutId`와 같은 효과를 MPA에서 낸 것입니다.
- 이름은 누른 줄에만, 전환하는 동안만 붙입니다(`pageswap`/`pagereveal`, `data-vt`에 이름을 둠). 늘 붙여 두면 다른 줄의 노선까지 따로 떠서 겹쳐 보였습니다(실측).
- 전환이 취소되는 이동(POST 제출 뒤 303 이동)에서는 브라우저가 만든 약속의 거부를 `<head>`에서 먼저 받아 둡니다. 진단이 끝나 화면을 다시 읽을 때는 `reload()`가 아니라 `location.replace()`를 써서 교차 페이드로 넘어갑니다.
- 전환으로 들어온 화면에서는 노선 그리기(A)를 하지 않습니다. 움직임이 겹치지 않게 하기 위해서입니다.

**F. 반응 (L0)**
- 버튼: 누르는 동안 scale .97, 100ms.
- 스위치 손잡이: spring-soft.
- 카드 호버: 테두리 색만 바꿉니다(160ms). 떠오르기와 그림자는 쓰지 않습니다.

### 5.5 움직임 줄이기
- `prefers-reduced-motion: reduce`이면 A~F의 움직임을 모두 끕니다. 화면 전환도 끕니다.
- 지금 역의 신호는 움직이지 않는 이중 고리로 보여 줍니다. "다시 재생" 버튼은 숨깁니다.
- 색이 바뀌는 호버는 유지합니다. 움직임이 아니기 때문입니다.
- Motion 접근성 문서는 opacity 전환을 남기라고 권합니다. 우리는 화면 기록 스크린샷의 재현성을 위해 그것도 끕니다.

## 6. 컴포넌트

### 6.1 노선도(`templates/_route.html`)
- 구조: `ol.route > li.route-stop > span.route-line + span.route-dot + span.route-name + span.route-hop`.
  - 선은 실제 요소입니다. 가상 요소가 아니어서 WAAPI로 움직일 수 있습니다.
- 크기는 세 가지입니다.
  - 기본: 점 18px, 선 4px.
  - 히어로 `route-hero`: 점 26px, 선 6px, 이름 16px.
  - 좁은 화면(560px 이하): 세로 노선.
- 종점 모양(D-023): 도착은 이중 원, 도달 못 함은 붉은 차단 막대, 안전 정책 중단은 호박색 마름모, 판정 불가는 점선 고리입니다.
- 선택 매개변수 `vt`: 화면 전환에서 쓰는 이름(`view-transition-name`).

### 6.2 에이전트 표지(`.route-agent`)
- 호박색 마름모 18px(`rotate(45deg)`)입니다. 바깥 고리 `.route-agent-ping`이 함께 있습니다.
- JS가 노선 안에 넣는 장식이므로 `aria-hidden`입니다.

### 6.3 버튼·입력·스위치·칩
- 기존 그대로 둡니다(style.css). 무대 위 변형만 더합니다.
  - `.btn.amber`: 호박색 바탕, `--night` 글자.
  - `.field.on-night`: `--night-2` 바탕, `--night-ink` 테두리.

## 7. 화면별 섹션 지정

### 7.1 홈 `/`
**Section 1 — 머리.** 홈에서만 `--night` 바탕을 씁니다. 로고 마름모와 메뉴 글자는 `--night-ink-2`, 현재 메뉴는 `--night-ink`에 호박색 밑줄 3px입니다.

**Section 2 — 히어로**
- 바탕 `--night`, 화면 폭 전체. 위아래 여백 `clamp(32px, 6vw, 72px)`.
- 데스크톱 격자(`grid-template-areas`):
  - 1행 `stage stage`: 노선 재생 그림. 최소 높이 168px. 그림 아래에 출처 줄과 "다시 재생" 버튼.
  - 2행 `title form`: 왼쪽 7칸에 H1, 오른쪽 5칸에 답 문장·대상 한 줄·주소 입력.
- 좁은 화면(760px 이하): 제목 → 답 → 대상 → 입력 → 노선(세로) 순서입니다.
- H1(사용자 확정 문구 A, 바꾸지 않음): "사용자는 당신의 화면에서 / 무엇을 하려 할까요?"
  - `--fs-display`, 600, `--night-ink`. 두 줄로 고정합니다.
- 답 문장(확정 문구 C)과 대상 한 줄(확정 1번)은 바꾸지 않습니다. `--night-ink-2`, 17px.
- 입력: `.field.on-night`, 버튼 `.btn.amber` "진단 시작".
- 입장(L1): 제목 → 답 → 대상 → 입력 순서로 60ms 간격입니다. 노선 재생(L3)은 400ms 뒤 시작합니다.

**Section 3 — 최근 진단(측량지 바탕)**
- 카드 목록은 그대로 둡니다. 첫 화면 높이 안의 카드만 L1 입장, 나머지는 스크롤 연동입니다.

### 7.2 진단 `/d/<id>`
| 상태 | L3 | L2 | L1 |
|---|---|---|---|
| 준비 | 지금 단계 표시의 신호 고리 | 끝난 단계 표시가 spring-pop으로 채워짐 | 제목, 단계 목록 |
| 과제 검토 | 없음(사람이 고르는 화면이므로 조용히) | 켠 과제 수 숫자 교체(240ms) | 제목, 과제 카드 60ms 간격 |
| 수행 | 지금 역의 신호 고리 | §5.4 C | 제목, 과제 줄 |
| 리포트 | §5.4 A, 과제 줄마다 | 없음 | 결론, 칩 |

### 7.3 과제 결과 `/d/<id>/t/<task>`, `/runs/<id>`
- L3: 노선 그리기 A(전환으로 들어왔으면 생략).
- L1: 판정 블록.
- 스크롤 연동: 단계 카드, 발견 항목.

## 8. 하지 말 것
- 유리 효과, 보라 그라데이션, 배경 영상, 입자 구, 커서 따라다니기. 주제와 무관한 기본값입니다.
- 숫자 세어 올리기, 가짜 진행률, 기록에 없는 역을 그린 장식 노선.
- 무한 반복 마퀴, 자동 재생 5초 초과.
- `width`/`height`/`top`/`left` 애니메이션.
- CSS 변수를 직접 애니메이션하기. Motion Performance 문서에 따르면 이렇게 하면 하드웨어 가속이 되지 않습니다.
- 처음부터 `opacity: 0`으로 숨겨 두고 JS로 보여 주기.

## 9. 받아들임 기준(자동 검사)
- `tests/test_motion.py`(실제 Chromium):
  - 움직임 허용 상태에서 홈 재생과 리포트 그리기가 끝난 뒤 모든 역·선·종점이 보이는지(opacity 1, transform 없음)
  - 재생 시간이 4.6초 이하인지
  - 움직임 줄이기 상태에서는 애니메이션이 0개인지
  - 진행 막대가 저장값과 같은지
  - 히어로 데이터가 실제 기록과 일치하는지(MOCK 제외)
  - 화면 밖 요소가 숨겨져 있지 않은지(전체 화면 캡처·인쇄)
  - 수행 중 바뀐 곳만 움직이는지, 전환 이름이 누른 과제에만 붙는지, POST 이동 뒤 오류가 없는지
- `tools/qa_service.py`: 기존 검사(넘침, JS 오류, 내부 용어, 데이터 대조)를 그대로 통과해야 합니다.
- 스크린샷 자체 비평: 홈(1280·375), 리포트, 과제 결과, 수행 중, 전환 중간 프레임. 헤드리스 브라우저의 첫 페이지는 첫 그리기가 0.5~0.9초 늦으므로 예열한 뒤 찍습니다.

## 10. 출처
| 내용 | 출처 |
|---|---|
| 프롬프트 형식(스택 → 글꼴 → 색 → 유틸리티 → 섹션 → 애니메이션) | https://github.com/TheSatyam-Singh/motionsites.ai (예: `prompts/Apex_SaaS.md`, MIT). 형식만 참고했고 문구·자산은 가져오지 않음 |
| 검은 무대 + 단일 강조색, 왼쪽 아래 큰 제목, 오른쪽 아래 실행 버튼 | https://motion.dev/ 첫 화면(2026-10-31 확인) |
| transform·opacity 우선, `width` 대신 `scaleX`, CSS 변수 애니메이션은 가속 안 됨 | https://motion.dev/docs/performance, https://motion.dev/ |
| 스프링 bounce·visualDuration의 뜻(bounce 기본 0.25, 범위 −1~1) | https://motion.dev/docs/spring |
| 목록 간격 `stagger`, 입장 패턴 | https://motion.dev/docs/quick-start |
| 공유 요소 전환(`layoutId`) | https://motion.dev/docs/react-layout-animations |
| 움직임 줄이기: 이동·패럴랙스·자동 재생을 끄고 의미 있는 전환만 | https://motion.dev/docs/react-accessibility |
