"""UX 커뮤니티 운영팀 글 2차(2026-11-17): 연구·가이드 3, 사례 분석 2, 설계 노트 2, 질문·토론 4.

원문은 2026-11-17에 직접 열어 확인했다. 따옴표로 옮긴 영어 문장은 원문 페이지 글자와 대조했다.
사례 분석은 '공개된 연구·지침으로 본 사례'이며, DETOUR가 실제 사이트에서 발견한 문제가 아니다(본문에 밝힌다).
질문·토론은 운영팀이 발제한 글이다. 해외 커뮤니티 글은 원문을 열어 확인하지 못해 출처로 쓰지 않았다.
DETOUR에 대한 사실은 이 저장소 코드(browser_safety.py, path_executor.py, quick_ux.py, outcome_judge.py)에서 확인한 것만 쓴다.
"""
CHECKED = "2026-11-17"


def _src(title, author, edition, url, locator):
    return {"title": title, "author": author, "edition": edition, "url": url, "locator": locator, "checked": CHECKED}


# ── 공식 기준·디자인 시스템 ──
GOVUK_ERROR = _src("Error message", "GOV.UK Design System (Government Digital Service)", "날짜 표시 없음 (변경 이력 2024-01: 오류 시 입력값 유지 안내 추가)",
                   "https://design-system.service.gov.uk/components/error-message/",
                   "Be clear and concise · Be specific · Match up error messages to labels · Use instructions and descriptions")
GOVUK_SUMMARY = _src("Error summary", "GOV.UK Design System (Government Digital Service)", "날짜 표시 없음",
                     "https://design-system.service.gov.uk/components/error-summary/",
                     "When to use this component · How it works · Linking from the error summary to each answer")
GOVUK_VALIDATION = _src("Recover from validation errors", "GOV.UK Design System (Government Digital Service)", "날짜 표시 없음",
                        "https://design-system.service.gov.uk/patterns/validation/",
                        "How to tell the user about validation errors · When to tell · Client side and server side validation")
GOVUK_SELECT = _src("Select", "GOV.UK Design System (Government Digital Service)", "날짜 표시 없음",
                    "https://design-system.service.gov.uk/components/select/", "When to use this component · When not to use this component")
KRDS_ERROR = _src("기본 패턴: 오류", "행정안전부, 대한민국 정부 디자인 시스템(KRDS)", "2025-01-15 최초 등록",
                  "https://www.krds.go.kr/html/site/global/global_07.html", "사용성 가이드라인 · 접근성 가이드라인")
KRDS_FORM = _src("기본 패턴: 입력폼", "행정안전부, 대한민국 정부 디자인 시스템(KRDS)", "2025-01-15 최초 등록",
                 "https://www.krds.go.kr/html/site/global/global_08.html", "사용자로부터 최소한의 데이터만 입력받는다 · 잘못 입력/선택한 값을 자동으로 삭제하지 않는다")
KRDS_SELECT = _src("컴포넌트: 셀렉트", "행정안전부, 대한민국 정부 디자인 시스템(KRDS)", "2025-01-15 최초 등록",
                   "https://www.krds.go.kr/html/site/component/component_06_03.html", "사용성 가이드라인(옵션 개수, 라디오 버튼과의 선택)")
KRDS_SPINNER = _src("컴포넌트: 스피너", "행정안전부, 대한민국 정부 디자인 시스템(KRDS)", "2025-01-15 최초 등록",
                    "https://www.krds.go.kr/html/site/component/component_07_02.html", "사용성 가이드라인 · 접근성 가이드라인(aria-live)")
WCAG_337 = _src("Understanding SC 3.3.7: Redundant Entry (Level A)", "W3C Web Accessibility Initiative", "WCAG 2.2 Understanding Docs, 2025-09-17 갱신",
                "https://www.w3.org/WAI/WCAG22/Understanding/redundant-entry.html", "Success Criterion · Intent · Benefits")
WCAG_247 = _src("Understanding SC 2.4.7: Focus Visible (Level AA)", "W3C Web Accessibility Initiative", "WCAG 2.2 Understanding Docs, 2026-10-04 갱신",
                "https://www.w3.org/WAI/WCAG22/Understanding/focus-visible.html", "Success Criterion · Intent")
WCAG_2411 = _src("Understanding SC 2.4.11: Focus Not Obscured (Minimum) (Level AA)", "W3C Web Accessibility Initiative",
                 "WCAG 2.2 Understanding Docs, 2026-06-15 갱신",
                 "https://www.w3.org/WAI/WCAG22/Understanding/focus-not-obscured-minimum.html", "Success Criterion · Intent")
WCAG_413 = _src("Understanding SC 4.1.3: Status Messages (Level AA)", "W3C Web Accessibility Initiative", "WCAG 2.2 Understanding Docs",
                "https://www.w3.org/WAI/WCAG22/Understanding/status-messages.html", "Intent, Examples")
W3C_TOOLS = _src("Selecting Web Accessibility Evaluation Tools", "W3C Web Accessibility Initiative", "2024-05-13 갱신",
                 "https://www.w3.org/WAI/test-evaluate/tools/selecting/", "What Tools Can and Cannot Do")

# ── 연구기관 ──
NNG_DROPDOWN = _src("Does Your Form Really Need a Dropdown List?", "Huei-Hsin Wang, Nielsen Norman Group", "2026-07-17",
                    "https://www.nngroup.com/articles/dropdown-list/", "The Hidden Costs of Dropdown Lists · When to Avoid · When Dropdowns Still Make Sense")
NNG_LISTBOX = _src("Listboxes vs. Dropdown Lists", "Anna Kaley, Nielsen Norman Group", "2020-04-12",
                   "https://www.nngroup.com/articles/listbox-dropdown/", "Choosing Between a Listbox and a Dropdown List")
NNG_SYNTH = _src("Synthetic Users: If, When, and How to Use AI-Generated \"Research\"", "Maria Rosala, Kate Moran, Nielsen Norman Group", "2024-06-21",
                 "https://www.nngroup.com/articles/synthetic-users/", "TL;DR · Limitations of Synthetic Users · How to Use Fake Findings Responsibly")
NNG_SYNTH_VS = _src("Synthetic Users vs. Human Respondents: Same Conclusion, Less Variation", "Rachel Banawa, Nielsen Norman Group", "2026-10-16",
                    "https://www.nngroup.com/articles/synthetic-users-vs-human-respondents/", "Mode Collapse · Synthetic-User Research Is Still Not User Research")
NNG_AESTHETIC = _src("The Aesthetic-Usability Effect", "Kate Moran, Nielsen Norman Group", "2024-02-03 (2026-09-01 검토)",
                     "https://www.nngroup.com/articles/aesthetic-usability-effect/", "Impact on User Experience · Limitations · A Brief History")
NNG_FLAT = _src("Flat UI Elements Attract Less Attention and Cause Uncertainty", "Kate Moran, Nielsen Norman Group", "2017-09-03",
                "https://www.nngroup.com/articles/flat-ui-less-attention-cause-uncertainty/", "About the Study · Results · Limitations of the Study")
NNG_RESPONSE = _src("Response Times: The 3 Important Limits", "Jakob Nielsen, Nielsen Norman Group", "1993-01-01 (2014 웹 앱 보충)",
                    "https://www.nngroup.com/articles/response-times-3-important-limits/", "0.1 / 1.0 / 10 seconds")
NNG_PROGRESS = _src("Progress Indicators Make a Slow System Less Insufferable", "Katie Sherwin, Nielsen Norman Group", "2014-10-26",
                    "https://www.nngroup.com/articles/progress-indicators/", "The Power of Feedback · Wait-Animation Progress Indicators")
NNG_STATUS = _src("Visibility of System Status (Usability Heuristic #1)", "Aurora Harley, Nielsen Norman Group", "2018-06-03",
                  "https://www.nngroup.com/articles/visibility-system-status/", "Appropriate Feedback · Communication Creates Trust")
NNG_MENU = _src("Menu-Design Checklist: 17 UX Guidelines", "Page Laubheimer, Nielsen Norman Group", "2024-06-07",
                "https://www.nngroup.com/articles/menu-design/", "Communicate the Current Location (5·6)")
NNG_ERRORS = _src("Error-Message Guidelines", "Tim Neusesser, Evan Sunwall, Nielsen Norman Group", "2023-05-14",
                  "https://www.nngroup.com/articles/error-message-guidelines/", "Visibility · Communication · Efficiency Guidelines")
BAYMARD_INLINE = _src("Usability Testing of Inline Form Validation: 31% Don't Have It, 4% Get It Wrong", "Edward Scott, Baymard Institute", "2024-01-09",
                      "https://baymard.com/blog/inline-form-validation", "Why Getting Errors Only When Submitting a Page Is Harmful · 3 Critical Details")
BAYMARD_CARD = _src("Retain Data in Sensitive Credit Card Fields after Validation Errors (34% Don't)", "Sonia Sousa, Baymard Institute", "2024-02-06",
                    "https://baymard.com/research-articles/preserve-card-details-on-error", "Forcing Users to Retype Card Data Is Problematic · 3 Ways to Retain")
BAYMARD_ABANDON = _src("Cart Abandonment Rate Statistics", "Baymard Institute", "2026-10-28 갱신",
                       "https://baymard.com/lists/cart-abandonment-rate", "Reasons for abandonment during checkout(표)")
BAYMARD_REPEAT = _src("Observation: Users Will Go Far to Avoid Repeat Form Errors", "Christian Holst, Baymard Institute", "2011-07-12",
                      "https://baymard.com/research-articles/avoiding-repeat-form-errors", "본문(관찰 기록)")

# ── 논문·도구 ──
SYNTH_CW = _src("Synthetic Cognitive Walkthrough: Aligning Large Language Model Performance with Human Cognitive Walkthrough",
                "Ruican Zhong, David W. McDonald, Gary Hsieh", "arXiv 2512.03568 v1, 2025-12-03 (동료 심사 여부 표시 없음)",
                "https://arxiv.org/abs/2512.03568", "4.4 Results · 5.4 Results · 7 Limitations")
UXAGENT = _src("UXAgent: A System for Simulating Usability Testing of Web Design with LLM Agents",
               "Yuxuan Lu, Bingsheng Yao, Hansu Gu, Jing Huang, Jessie Wang, Yang Li, Jiri Gesi, Qi He, Toby Jia-Jun Li, Dakuo Wang",
               "arXiv 2504.09407 v3, 2025-09-19", "https://arxiv.org/abs/2504.09407", "1 Introduction · 5.4 Limitations")
CLAWBENCH = _src("ClawBench: Can AI Agents Complete Everyday Online Tasks?", "Yuxuan Zhang 외", "arXiv 2604.08523 v2, 2026-07-20",
                 "https://arxiv.org/abs/2604.08523", "부록 B.4 Failure Case Evidence(Table 6)")
AXE = _src("axe-core README", "Deque Systems", "GitHub 저장소(날짜 표시 없음)", "https://github.com/dequelabs/axe-core", "Introduction · Manifesto")
DEQUE_COVERAGE = _src("The Automated Accessibility Coverage Report", "Deque Systems", "날짜 표시 없음",
                      "https://www.deque.com/automated-accessibility-coverage-report/", "Accessibility coverage: WCAG criteria vs. individual issues")
GOVUK_TOOLS = _src("What we found when we tested tools on the world's least-accessible webpage", "Mehmet Duran, GOV.UK Accessibility blog", "2017-02-24",
                   "https://accessibility.blog.gov.uk/2017/02/24/what-we-found-when-we-tested-tools-on-the-worlds-least-accessible-webpage/",
                   "본문(시험 방법·결과)")
GATSBY_ROUTING = _src("What we learned from user testing of accessible client-side routing techniques with Fable Tech Labs",
                      "Marcy Sutton, Gatsby", "2019-07-11", "https://www.gatsbyjs.com/blog/2019-07-11-user-testing-accessible-client-routing",
                      "Prototypes(Example 1~5) · Findings")


POSTS_V2 = [
    # ───────────────────────── 연구·가이드 ─────────────────────────
    {
        "seed_key": "v2-error-message-wording", "slug": "error-message-wording", "kind": "guide", "featured": True,
        "tags": ["input_recovery", "wording", "accessibility"],
        "title": "'입력값이 올바르지 않습니다' 대신 무엇을 쓸까: 오류 문구와 오류 요약",
        "summary": "GOV.UK 디자인 시스템과 행정안전부 KRDS가 오류 문구를 어떻게 쓰고, 어디에 두고, 언제 보여 주라고 하는지 원문대로 정리했습니다. "
                   "두 기준이 서로 다르게 말하는 지점과 DETOUR 진단이 이 문제를 어디까지 볼 수 있는지도 나눠 적었습니다.",
        "sources": [GOVUK_ERROR, GOVUK_SUMMARY, GOVUK_VALIDATION, KRDS_ERROR, KRDS_FORM, NNG_ERRORS],
        "related": {"posts": ["error-suggestion", "signup-lost-input"]},
        "internal_note": "기존 글 error-suggestion(WCAG 3.3.3)과 겹치지 않게, 이 글은 문구 작성법·위치·시점(GOV.UK·KRDS)을 다룬다. "
                         "GOV.UK 문서의 이용 조건(OGL v3.0)은 페이지 본문에서 확인하지 못해 원문 문장은 짧게만 인용했다.",
        "body": """## 다루는 사용자 문제
오류가 났다는 사실만 알려 주는 문구는 사용자를 다시 추측하게 만듭니다. '입력값이 올바르지 않습니다', '필수 항목입니다' 같은 문장은 무엇이 틀렸는지도, 어떻게 고치는지도 말하지 않습니다.

[개발팀 제안] 아래는 설명을 위한 가상 예시입니다. 실제 서비스의 화면이 아닙니다.
- 개선 전: 이메일 칸에 'abc@'를 넣자 "입력값이 올바르지 않습니다."
- 개선 후: "이메일 주소에 @ 뒤의 도메인까지 입력해 주세요. 예: name@example.com"

## 원문 근거와 핵심 내용
[공식 기준] GOV.UK 디자인 시스템은 오류 문구가 무엇이 일어났는지 설명하고 고치는 방법을 알려 줘야 한다고 씁니다.

> Describe what has happened and tell them how to fix it.

[공식 기준] 같은 문서는 나쁜 예로 "This field is required", "An error occurred"를, 좋은 예로 "Enter your first name"을 듭니다. 문구는 입력란의 질문(레이블)을 따라 씁니다. 예를 들어 질문이 "일주일에 몇 시간 일하나요?"라면 오류는 "일주일에 일하는 시간을 입력하세요"가 됩니다.

[공식 기준] GOV.UK는 오류가 하나뿐이어도 페이지 맨 위에 오류 요약을 두라고 합니다. 요약의 각 항목은 해당 입력란으로 바로 가는 링크이고, 입력란 옆 문구와 같은 문장을 씁니다. 페이지 제목 앞에는 'Error:'를 붙입니다.

[공식 기준] KRDS(행정안전부 정부 디자인 시스템)의 '오류' 패턴은 오류를 빠르게 인지하게 하고, 문제를 분명히 설명하고, 수정 방법을 제공하고, 정중한 문체를 쓰라고 합니다. 접근성 항목에서는 오류가 난 요소로 초점을 옮기고 "사용자의 입력값이 유지되도록 한다"고 적습니다.

## 두 기준이 다르게 말하는 지점
[공식 기준] 검증 시점이 다릅니다. GOV.UK '검증 오류에서 회복하기' 패턴은 사용자가 입력란을 떠날 때 검증하지 말고, 계속하기를 눌렀을 때 알리라고 합니다.

> Do not validate when the user moves away from a field.

[공식 기준] KRDS '입력폼' 패턴은 아이디 중복이나 비밀번호 규칙처럼 입력 중에 알려 주면 좋은 항목은 키 입력 때, 날짜처럼 값 전체가 있어야 하는 항목은 입력란을 떠날 때 검증할 수 있다고 안내합니다.

[연구 결과] NN/g의 오류 메시지 지침은 오류를 해당 요소 옆에 보여 주고, 색만으로 알리지 말고, 입력을 끝내기 전에 오류를 띄우지 말라고 합니다. 사용자가 입력한 값을 남겨 두라는 권고도 있습니다.

[개발팀 제안] 두 기준 모두 '서버 검증은 반드시 한다', '입력값을 지우지 않는다', '오류 문구는 입력란 옆에 둔다'에는 같은 입장입니다. 실시간 검증을 쓸지는 항목의 성격(형식 규칙이 분명한가, 다 입력해야 판단할 수 있는가)에 따라 고르는 것이 두 원문을 함께 읽은 해석입니다.

## 적용 조건과 한계
- GOV.UK는 영국 공공서비스를 위한 기준이고, KRDS는 한국 공공 웹사이트를 위한 기준입니다. 민간 서비스에 그대로 의무가 되지는 않습니다.
- 두 문서 모두 '어떻게 쓰라'는 지침입니다. 이 문구가 실제로 오류 수정 시간을 얼마나 줄이는지에 대한 수치는 이 문서들에 없습니다.

## DETOUR에서 확인할 수 있는 것과 없는 것
[확인된 사실] DETOUR의 브라우저 에이전트는 클릭만 하고 글자를 입력하지 않습니다. 또 안전 정책으로 제출·전송·로그인·결제 버튼과 POST 방식의 폼 제출을 누르지 않습니다.

[확인된 사실] 그래서 지금의 DETOUR 진단은 입력 오류 문구가 어떻게 뜨는지 직접 확인하지 못합니다. 진단 결과에 오류 문구에 대한 판단이 없다고 해서 그 사이트의 오류 문구가 좋다는 뜻은 아닙니다.

[검증 필요] 오류 문구 품질은 사람이 직접 틀린 값을 넣어 보는 점검이나 사용성 시험으로 확인해야 합니다.

## 토론 질문
- 여러분 서비스에서 가장 자주 보이는 오류 문구 하나를 위 원칙대로 고쳐 본다면 어떻게 바뀔까요?
- 실시간 검증과 제출 후 검증 가운데, 회원가입 폼에는 어느 쪽이 더 맞다고 보시나요?""",
    },
    {
        "seed_key": "v2-loading-or-stuck", "slug": "loading-or-stuck", "kind": "guide", "featured": False,
        "tags": ["status", "accessibility"],
        "title": "로딩 중인지, 멈춘 것인지 알 수 없는 화면",
        "summary": "버튼을 눌렀는데 아무 반응이 없으면 사용자는 다시 누르거나 떠납니다. 응답 시간 0.1초·1초·10초 기준과 진행 표시 방식, "
                   "KRDS 스피너 지침과 WCAG 상태 메시지 기준을 함께 정리했습니다.",
        "sources": [NNG_RESPONSE, NNG_PROGRESS, NNG_STATUS, KRDS_SPINNER, WCAG_413],
        "related": {"posts": ["menu-click-nothing-changes", "error-message-wording"]},
        "internal_note": "USWDS에는 로딩·스피너 전용 지침 페이지가 없어(2026-11-17 확인) 출처로 쓰지 않았다.",
        "body": """## 다루는 사용자 문제
제출 버튼을 누른 뒤 화면이 그대로면, 사용자는 처리 중인지 실패했는지 알 수 없습니다. 같은 버튼을 다시 누르거나(중복 제출), 페이지를 새로 고치거나, 떠납니다.

## 원문 근거와 핵심 내용
[연구 결과] Jakob Nielsen의 응답 시간 글(1993, 2014년 웹 앱 보충)은 세 가지 한계를 제시합니다. 0.1초 안이면 즉시 반응한다고 느끼고, 1초 안이면 생각의 흐름이 끊기지 않으며, 10초는 주의를 붙잡아 둘 수 있는 한계입니다. 1초를 넘으면 시스템이 일하고 있다는 표시가, 10초를 넘으면 진행률과 중단 방법이 필요하다고 봅니다.

[연구 결과] NN/g의 진행 표시 글(2014)은 모든 동작에 즉시 피드백을 주라고 합니다. 2~10초 정도는 반복 애니메이션, 10초 이상은 진행률(percent-done)을 권합니다. 이 글은 네브래스카-링컨 대학의 연구를 인용해, 반복되는 진행 막대를 본 사용자가 표시가 없을 때보다 평균 3배 더 오래 기다렸다고 소개합니다. 연구의 세부 조건은 원문에 나오지 않습니다.

[연구 결과] NN/g 휴리스틱 1번 '시스템 상태의 가시성'은 사용자가 자신의 행동이 받아들여졌는지 알 수 있어야 하고, 정보가 없으면 통제감도 잃는다고 설명합니다.

[공식 기준] KRDS '스피너' 컴포넌트는 1초 미만의 처리에는 스피너를 쓰지 않고, 처리하는 영역 가까이(예: 제출 버튼 안)에 두라고 합니다. 화면 낭독기 사용자에게 로딩 시작과 완료를 알리되, aria-live는 assertive가 아니라 polite로 쓰라고 안내합니다.

[공식 기준] WCAG 2.2 성공 기준 4.1.3(상태 메시지)은 초점을 옮기지 않고 나타나는 상태 메시지를 보조기술이 알릴 수 있게 하라고 요구합니다.

## 바로 적용할 수 있는 점검표
[개발팀 제안]
- 누른 즉시(0.1초 안) 버튼 모양이 바뀌는가: 눌림 상태, 비활성화, 버튼 안 스피너
- 1초가 넘으면 '처리 중' 표시가 처리 영역 가까이에 나오는가
- 10초가 넘을 수 있는 작업이면 진행률이나 단계, 그리고 취소 방법이 있는가
- 끝났을 때 성공과 실패가 글자로 구분되는가: 색이나 아이콘만으로 구분하지 않는가
- 이 모든 변화가 화면 낭독기에도 전달되는가(polite 알림)

## 적용 조건과 한계
- 0.1초·1초·10초는 1993년에 제시된 기준을 2014년에 웹 앱에도 그대로 적용한다고 다시 확인한 것입니다. 기기와 네트워크가 바뀐 지금의 사용자 기대를 새로 잰 수치는 아닙니다.
- 진행률 표시의 예상 시간이 틀리면 오히려 신뢰를 잃을 수 있다고 원문도 경고합니다.

## DETOUR에서 확인할 수 있는 것과 없는 것
[확인된 사실] DETOUR 에이전트는 클릭할 때마다 클릭 전후를 비교해 '주소 이동', '화면 내용 변화', '관찰된 변화 없음', '안전 정책으로 차단' 가운데 하나로 기록합니다.

[추정] '관찰된 변화 없음'이 반복되는 지점은 피드백이 부족한 화면일 가능성이 있습니다. 다만 아주 짧은 스피너처럼 비교 시점 사이에 나타났다 사라진 변화는 놓칠 수 있습니다.

[검증 필요] 처리 시간이 실제로 몇 초인지, 사용자가 그 시간을 어떻게 느끼는지는 DETOUR 기록만으로 알 수 없습니다. 성능 측정과 사람의 관찰이 함께 필요합니다.

## 토론 질문
- 여러분 서비스에서 '두 번 눌러서 생긴 문제'(중복 결제, 중복 글)를 겪은 적이 있나요? 어떻게 막았나요?
- 3초 정도 걸리는 작업에는 스피너와 진행 단계 안내 중 무엇이 더 나을까요?""",
    },
    {
        "seed_key": "v2-keyboard-focus-visible", "slug": "keyboard-focus-visible", "kind": "guide", "featured": False,
        "tags": ["accessibility", "navigation"],
        "title": "키보드로 다닐 때 '지금 어디에 있는지' 보이게: 초점 표시와 초점 가림",
        "summary": "마우스 없이 Tab 키로 다니는 사용자에게 초점 표시는 마우스 포인터와 같습니다. WCAG 2.2의 2.4.7(초점 표시)과 새로 생긴 2.4.11(초점이 가려지지 않음)을 정리하고, 5분 점검 방법을 적었습니다.",
        "sources": [WCAG_247, WCAG_2411],
        "related": {"posts": ["what-automation-cannot-check"]},
        "internal_note": "처음 기획은 KWCAG 2.2 점검 10가지였으나, 2026-11-17 원문 PDF의 검사항목명을 정확히 읽지 못해 원문을 확인한 WCAG 2.2 두 기준으로 바꿨다. KWCAG 글은 원문 확인 뒤 따로 쓴다.",
        "body": """## 다루는 사용자 문제
디자인을 깔끔하게 하려고 초점 테두리(outline)를 지우는 경우가 있습니다. 그러면 Tab 키로 이동하는 사용자는 지금 어느 링크나 버튼 위에 있는지 알 수 없습니다. 초점이 보이더라도 화면 아래에 고정된 쿠키 안내나 채팅 버튼에 완전히 가려지면 결과는 같습니다.

## 원문 근거와 핵심 내용
[공식 기준] 성공 기준 2.4.7 초점 표시(AA): 키보드로 조작할 수 있는 화면에는 키보드 초점 표시가 보이는 작동 방식이 있어야 합니다.

> keyboard focus indicator is visible

[공식 기준] 성공 기준 2.4.11 초점 가림 방지(최소, AA, WCAG 2.2에서 새로 추가): 요소가 키보드 초점을 받았을 때, 제작자가 만든 콘텐츠 때문에 그 요소가 완전히 가려져서는 안 됩니다. 일부만 가려지는 것은 AA에서 허용되고, 완전히 보이게 하는 것은 AAA 기준(2.4.12)입니다.

> not entirely hidden due to author-created content

## 5분 점검 방법
[개발팀 제안]
- 페이지를 열고 마우스를 놓은 채 Tab 키만 눌러 끝까지 이동해 봅니다.
- 초점이 어디 있는지 매번 바로 보이는지 확인합니다. 배경색만 살짝 바뀌는 정도라면 다른 사람에게도 보이는지 물어봅니다.
- 화면 아래에 고정된 띠(쿠키 동의, 채팅 버튼, 하단 메뉴)가 있다면, 초점이 그 뒤로 들어가 완전히 사라지는 순간이 있는지 봅니다.
- 메뉴를 펼쳤을 때 펼쳐진 항목들로 초점이 들어가는지, 닫은 뒤 원래 위치로 돌아오는지 확인합니다.

## 적용 조건과 한계
- 2.4.7은 초점이 '보이는 방식이 있을 것'을 요구할 뿐, 얼마나 두껍고 진한지 수치를 정하지 않습니다. 대비와 크기 기준은 AAA인 2.4.13(초점 모양)에 있습니다.
- 이 기준을 지켜도 초점 이동 순서가 이상하면 여전히 쓰기 어렵습니다. 순서는 2.4.3(초점 순서)이 따로 다룹니다.

## DETOUR에서 확인할 수 있는 것과 없는 것
[확인된 사실] DETOUR 에이전트는 화면 요소를 클릭하는 방식으로 움직이고, Tab 키 이동은 하지 않습니다. 첫 화면 자동 점검도 페이지 제목, 이름을 찾지 못한 링크·버튼, 작은 누를 곳 같은 항목을 보고 초점 표시는 보지 않습니다.

[검증 필요] 초점 표시와 가림은 지금은 사람이 키보드로 직접 확인해야 합니다. 자동 점검 도구로도 일부만 확인할 수 있습니다.

## 토론 질문
- 디자인 팀에서 '초점 테두리가 예쁘지 않다'는 의견이 나오면 어떻게 설득하시나요?
- 하단 고정 띠가 있는 사이트에서 초점 가림을 막는 가장 간단한 방법은 무엇일까요?""",
    },
    # ───────────────────────── 사례 분석 ─────────────────────────
    {
        "seed_key": "v2-checkout-error-recovery", "slug": "checkout-error-recovery", "kind": "case", "featured": False,
        "tags": ["input_recovery", "status"],
        "title": "결제 단계에서 입력 오류가 나면: 공개 연구로 본 재입력의 마찰",
        "summary": "Baymard Institute가 공개한 결제 화면 연구 세 편을 바탕으로, 제출 뒤에야 오류를 알려 주고 카드 번호를 지우는 결제 화면이 어떤 마찰을 만드는지 정리했습니다. "
                   "DETOUR가 실제 사이트에서 찾은 사례가 아니라 공개 연구를 읽은 사례 분석입니다.",
        "sources": [BAYMARD_INLINE, BAYMARD_CARD, BAYMARD_ABANDON, GOVUK_ERROR],
        "related": {"posts": ["error-message-wording", "signup-lost-input"]},
        "internal_note": "Baymard 인라인 검증 글은 제목은 31%, 영상 요약은 32%로 서로 달라 제목의 31%만 썼다. 제목의 '4%'는 본문 설명을 찾지 못해 쓰지 않았다. "
                         "장바구니 포기 이유 표는 조사 연도·표본 수가 페이지에 없어 연도를 붙이지 않았다.",
        "body": """## 이 글의 성격
[확인된 사실] 이 글은 Baymard Institute가 공개한 연구 글을 읽고 정리한 사례 분석입니다. DETOUR가 특정 쇼핑몰에서 직접 발견한 문제가 아닙니다. DETOUR 에이전트는 안전 정책상 결제·주문 버튼을 누르지 않기 때문에 결제 화면을 직접 진단하지 않습니다.

## 상황
사용자가 배송지, 연락처, 카드 정보를 모두 입력하고 '결제하기'를 누릅니다. 페이지가 다시 열리면서 위쪽에 "입력 정보를 확인해 주세요"가 뜨고, 방금 입력한 카드 번호 칸은 비어 있습니다. 실제로 틀린 곳은 우편번호 한 칸이었습니다.
[개발팀 제안] 위 상황은 설명을 위한 가상 예시입니다.

## 연구 근거
[연구 결과] Baymard의 인라인 검증 글(2024)은 제출할 때에만 오류를 알려 주면 사용자가 문제를 찾아 헤매야 하고, 많은 폼이 초기화되어 다시 입력하게 된다고 설명합니다. 같은 글은 Baymard 전자상거래 벤치마크에서 사이트의 31%가 인라인 검증을 제공하지 않는다고 밝힙니다.

[연구 결과] Baymard의 카드 정보 유지 글(2024)은 벤치마크 사이트의 34%가 검증 오류 뒤 카드 번호를 남기지 않는다고 합니다. 한 번에 제출하는 구조에서는 다른 칸의 오류 때문에 페이지가 다시 그려지며 카드 칸까지 지워지는 경우가 있고, 시험에서 카드 정보가 지워진 것이 직접 이탈로 이어진 사례가 관찰됐다고 적습니다. 참여자 수는 공개 글에 나오지 않습니다.

[연구 결과] Baymard의 장바구니 포기 통계 페이지(2026-10-28 갱신)는 결제 중 포기 이유로 '사이트에 오류가 있거나 멈췄다'와 '결제 과정이 너무 길거나 복잡했다'를 각각 17%로 보여 줍니다. 페이지에 조사 연도와 표본 수가 나오지 않고, 여러 이유를 고를 수 있는 질문으로 보여(합계가 100%를 넘음) 순위 비교에만 참고하는 것이 안전합니다.

[공식 기준] GOV.UK 오류 메시지 지침은 오류를 보여 줄 때 어떤 입력란도 지우지 말라고 합니다.

> Do not clear any form fields when showing the error message component.

## 원인 분석
[추정] 카드 정보가 지워지는 이유는 대개 두 가지가 겹칩니다. 서버가 페이지 전체를 다시 그리는 구조와, 보안상 카드 번호를 서버에 다시 돌려보내지 않으려는 결정입니다. Baymard 글도 카드 정보 보관 규정 때문에 사이트가 값을 버리게 된다고 설명합니다.

## 개선 방법
[연구 결과] Baymard 글이 제시한 방법은 세 가지입니다. 검증을 두 단계로 나누기(카드 외 항목을 먼저 확인), 칸마다 검증하기, 결제 과정을 단계로 나누기입니다.
[개발팀 제안] 어떤 방법이든 '틀린 칸 옆에 고칠 방법을 쓰고, 맞게 입력한 값은 남긴다'가 공통 목표입니다. 카드 정보를 남길 수 없는 결제 대행사 구조라면, 적어도 왜 다시 입력해야 하는지를 문구로 알려 줍니다.

## DETOUR에서 확인할 수 있는 것과 없는 것
[확인된 사실] DETOUR는 결제·주문 클릭을 막기 때문에 결제 단계의 오류 처리는 확인하지 못합니다. 결제 직전까지 가는 길(장바구니 찾기, 결제 버튼 찾기)만 볼 수 있습니다.

## 토론 질문
- 카드 번호를 다시 입력하게 하는 것이 보안상 꼭 필요한 경우, 사용자에게 어떻게 설명하는 것이 좋을까요?
- 여러분이 겪은 가장 답답했던 결제 오류는 무엇이었나요?""",
    },
    {
        "seed_key": "v2-signup-lost-input", "slug": "signup-lost-input", "kind": "case", "featured": False,
        "tags": ["input_recovery", "accessibility"],
        "title": "회원가입 중 입력한 내용이 사라질 때: WCAG 3.3.7과 KRDS 입력폼",
        "summary": "오류 한 번에 폼 전체가 비워지거나, 다음 단계에서 앞서 쓴 정보를 다시 묻는 회원가입 흐름을 WCAG 2.2의 새 기준 3.3.7(중복 입력)과 KRDS 입력폼 패턴으로 분석했습니다. "
                   "설명용 가상 사례이며 특정 서비스의 문제가 아닙니다.",
        "sources": [WCAG_337, KRDS_FORM, KRDS_ERROR, GOVUK_ERROR, BAYMARD_REPEAT],
        "related": {"posts": ["error-message-wording", "checkout-error-recovery"]},
        "internal_note": "Baymard 2011 관찰 글은 수치 없는 일화라 '관찰'로만 인용했다.",
        "body": """## 이 글의 성격
[확인된 사실] 아래 사례는 설명을 위한 가상 사례입니다. DETOUR가 특정 사이트에서 발견한 문제가 아닙니다.

## 상황
[개발팀 제안] 가상 사례: 3단계 회원가입에서 1단계에 이름·이메일·휴대폰 번호를 넣고, 2단계에서 비밀번호 규칙을 지키지 못해 오류가 납니다. 다시 열린 2단계에는 오류 문구와 함께 빈 칸만 있고, 3단계 '본인 확인'에서는 1단계에 쓴 휴대폰 번호를 다시 묻습니다.

## 연구·기준 근거
[공식 기준] WCAG 2.2 성공 기준 3.3.7 중복 입력(A 수준): 같은 과정 안에서 사용자가 이미 입력했거나 제공한 정보를 다시 입력해야 한다면, 자동으로 채워 두거나 선택할 수 있게 해야 합니다. 예외는 다시 입력하는 것이 꼭 필요한 경우(예: 기억력 확인 게임), 보안상 필요한 경우, 이전 정보가 더 이상 유효하지 않은 경우입니다.

[공식 기준] W3C 해설은 이 기준이 여러 단계로 된 과정에서 기억 부담을 줄이기 위한 것이며, 인지 장애가 있는 사용자와 스위치·음성으로 입력하는 사용자에게 특히 도움이 된다고 설명합니다. 브라우저 자동완성에만 기대는 것으로는 이 기준을 충족하지 못한다고도 밝힙니다.

[공식 기준] KRDS 입력폼 패턴은 사용자가 잘못 입력하거나 선택한 값을 자동으로 삭제하지 말라고 합니다. 무엇을 잘못 입력했는지 확인하고 고칠 수 있어야 하기 때문입니다. 같은 패턴은 직전에 입력한 정보를 그대로 쓰는 옵션을 주거나 autocomplete 속성을 활용하라고 권합니다.

[공식 기준] GOV.UK 오류 메시지 지침도 오류를 보여 줄 때 입력란을 지우지 말라고 합니다.

[관찰] Baymard의 2011년 관찰 글은 오류를 한 번 겪은 시험 참가자들이 다음 오류를 피하려고 필요 없는 칸까지 채우는 행동을 기록했습니다(예: 회사명 칸에 'N/A'). 수치 없는 관찰 기록입니다.

## 원인 분석
[추정] 입력값이 사라지는 흔한 원인은 서버 검증 뒤 빈 폼을 다시 그리는 구현, 단계 사이에 값을 저장하지 않는 구조, 단계마다 다른 팀이 만든 폼입니다.

## 개선 방법
[개발팀 제안]
- 오류가 나도 비밀번호를 뺀 모든 값은 그대로 남깁니다.
- 다음 단계에서 앞 단계의 값이 필요하면 미리 채워 두거나 '앞에서 입력한 번호 사용'을 고르게 합니다.
- 비밀번호처럼 남길 수 없는 값은 왜 지워졌는지 알려 줍니다.
- 입력란에 맞는 autocomplete 속성(name, email, tel 등)을 붙입니다.

## DETOUR에서 확인할 수 있는 것과 없는 것
[확인된 사실] DETOUR 에이전트는 글자를 입력하지 않고, 가입·로그인 버튼도 누르지 않습니다. 그래서 회원가입 흐름의 입력 유지 여부는 확인할 수 없습니다. 가입 화면까지 찾아가는 길만 볼 수 있습니다.

[검증 필요] 이 문제는 사람이 직접 틀린 값을 넣어 보는 점검이 가장 확실합니다. 3.3.7은 A 수준이라 접근성 점검 목록에 넣어 둘 만합니다.

## 토론 질문
- 보안 때문에 다시 입력하게 해야 하는 항목과, 습관적으로 다시 묻고 있는 항목을 어떻게 구분하시나요?
- 단계형 가입에서 '뒤로 가기'를 눌렀을 때 값이 남아 있어야 할까요?""",
    },
    # ───────────────────────── 설계 노트 ─────────────────────────
    {
        "seed_key": "v2-ai-users-vs-people", "slug": "ai-users-vs-people", "kind": "design", "featured": True,
        "tags": ["ai_trust"],
        "title": "AI 사용자 여러 번과 실제 사람 몇 명은 무엇이 다를까",
        "summary": "LLM 에이전트로 사용성 평가를 흉내 낸 연구들을 읽고, AI가 사람보다 '너무 잘' 과제를 끝내는 문제와 그것이 DETOUR 진단 결과를 읽는 방식에 주는 뜻을 정리했습니다.",
        "sources": [SYNTH_CW, UXAGENT, NNG_SYNTH, NNG_SYNTH_VS],
        "related": {"posts": ["can-ai-replace-ux-testing", "ai-judgement-review", "execution-vs-task-failure"]},
        "internal_note": "Synthetic Cognitive Walkthrough는 모바일 앱 화면으로 한 연구다. 웹에 그대로 옮길 수 없다는 점을 본문에 밝혔다.",
        "body": """## 왜 이 질문이 DETOUR에 중요한가
DETOUR는 AI 브라우저 에이전트가 실제 사이트에서 과제를 수행하게 하고, 어디서 막혔는지 기록합니다. 그렇다면 'AI가 막힌 곳'과 '사람이 막히는 곳'은 얼마나 같을까요? 이 질문에 답한 연구를 찾아 읽었습니다.

## 연구가 보여 준 차이
[연구 결과] Zhong·McDonald·Hsieh의 Synthetic Cognitive Walkthrough(arXiv, 2025-12)는 같은 앱 과제를 사람 10명과 LLM(GPT-4, Gemini 2.5 Pro)에게 맡겼습니다. 과제 완료율은 GPT-4 100%, Gemini 97.2%, 사람 88.2%로 LLM이 더 높았습니다. 그런데 사용자가 헤맬 수 있는 지점은 사람들이 모두 합쳐 10곳을 찾은 반면, LLM 실행은 모두 합쳐 3곳만 찾았습니다.

[연구 결과] 같은 연구는 차이의 이유로 두 가지를 관찰했습니다. 사람은 다음 행동이 불확실할 때 여러 메뉴를 넓게 열어 보지만 LLM은 가장 그럴듯한 하나를 고릅니다. 또 사람은 기능의 위치를 잘못 기억해 실수하지만, LLM은 이전 기록을 모두 받아 그런 실수를 하지 않았습니다.

[연구 결과] 다만 후속 실험에서 LLM에게 '어디서 헷갈릴 수 있는지 평가하라'는 맥락을 따로 주자, 사람이 찾은 실패 지점을 꽤 잘 예측했습니다. 맥락 없이 물었을 때는 결과가 약하고 들쭉날쭉했습니다.

[연구 결과] UXAgent(arXiv 2504.09407)는 LLM 에이전트로 사용성 시험을 흉내 내는 시스템입니다. 저자들은 에이전트가 실제 참가자를 대신하려는 것이 아니라 본 시험 전에 연구 설계를 다듬는 도구라고 분명히 밝힙니다.

> LLM agents are not meant to replace human participants in UX studies

이 논문은 에이전트와 사람의 행동을 수치로 비교하지 않았고, 저자들도 그것을 앞으로의 과제로 적었습니다.

[연구 결과] NN/g는 AI로 만든 '합성 사용자' 인터뷰가 실제 사용자보다 낙관적이라고 보고했습니다(예: 실제 학습자는 중간에 그만둔 강의를 합성 사용자는 다 들었다고 답함). 2026년 비교에서는 합성 응답자 120명과 실제 응답자 604명이 같은 결론에 이르렀지만, 합성 응답은 표현의 폭이 훨씬 좁았습니다.

> Research with synthetic users is still not user research.

## DETOUR 결과를 읽는 방법에 주는 뜻
[개발팀 제안] AI가 과제에 성공했다고 해서 사람에게도 쉽다는 뜻은 아닙니다. 위 연구에서 LLM은 사람보다 덜 헤매고 더 짧은 길로 갔습니다. DETOUR의 '성공'은 '적어도 길은 있다'는 확인으로 읽는 것이 맞습니다.

[개발팀 제안] 반대로 AI가 막힌 곳은 사람도 막힐 가능성이 높은 후보입니다. 길을 잘 찾는 쪽이 막혔다는 뜻이기 때문입니다. 다만 접속 차단이나 실행 오류처럼 사이트 UX와 무관한 실패는 따로 나눠야 합니다(설계 노트 '과제 실패와 접속 차단·실행 오류를 구분하는 이유' 참고).

[확인된 사실] DETOUR는 AI 판정을 그대로 확정하지 않고 사람이 검수하는 단계를 둡니다.

## 남은 한계
- Synthetic Cognitive Walkthrough는 모바일 앱 화면을 손으로 만든 환경에서 한 연구입니다. 실제 웹사이트를 수행하는 DETOUR에 그대로 옮길 수 없습니다.
- 위 연구들의 참가자 수는 10~16명 수준입니다. 큰 결론을 내리기에는 작습니다.

[검증 필요] DETOUR의 같은 과제를 실제 사람 5명 안팎과 비교해, AI가 놓친 헤맴 지점이 무엇인지 기록하는 시험을 계획하고 있습니다. 아직 하지 않았습니다.

## 토론 질문
- AI가 '너무 잘 찾는' 문제를 줄이려면, 에이전트에게 사람처럼 헤매도록 지시하는 것이 맞을까요, 아니면 결과를 해석할 때 보정하는 것이 맞을까요?""",
    },
    {
        "seed_key": "v2-what-automation-cannot-check", "slug": "what-automation-cannot-check", "kind": "design", "featured": False,
        "tags": ["ai_trust", "accessibility"],
        "title": "웹사이트 자동 진단이 확인할 수 없는 것",
        "summary": "자동 접근성 검사 도구가 찾는다는 '57%'는 무엇을 센 숫자일까요? axe-core·Deque 보고서·GOV.UK 실험을 비교하고, DETOUR의 첫 화면 자동 점검과 AI 수행 진단이 각각 무엇을 못 보는지 적었습니다.",
        "sources": [AXE, DEQUE_COVERAGE, GOVUK_TOOLS, W3C_TOOLS, CLAWBENCH],
        "related": {"posts": ["execution-vs-task-failure", "keyboard-focus-visible", "ai-users-vs-people"]},
        "internal_note": "Deque 보고서는 페이지에 날짜가 없다. GOV.UK 2017 실험은 일부러 나쁘게 만든 페이지라 실제 사이트 비율로 쓰지 말 것.",
        "body": """## 같은 '자동 검사'라도 숫자가 다르다
[연구 결과] axe-core(Deque의 오픈소스 접근성 검사 엔진)의 소개 글은 다음과 같이 말합니다.

> With axe-core, you can find on average 57% of WCAG issues automatically.

[연구 결과] 이 57%의 근거인 Deque의 자동 검사 범위 보고서는 처음 감사한 13,000여 페이지에서 나온 문제 294,958건 가운데 57.38%를 자동으로 찾을 수 있었다고 밝힙니다. 이것은 '문제 건수' 기준입니다. 같은 보고서는 WCAG 2.1 AA 성공 기준 50개 가운데 자동 검사로 문제가 나온 기준은 16개였다고도 적습니다. 흔히 말하는 '자동 검사는 20~30%만 본다'는 기준 개수로 센 숫자이며, Deque는 이 정의가 실제 문제의 양을 잘 반영하지 못한다고 주장합니다. 검사 도구를 만드는 회사의 자체 자료라는 점도 함께 봐야 합니다.

[연구 결과] GOV.UK 접근성 팀은 2017년, 일부러 접근성 장벽 143개를 넣은 페이지에 무료 도구 10개를 돌렸습니다. 143개 중 29%는 어떤 도구도 찾지 못했고, 가장 많이 찾은 도구도 37~41%였습니다. 일부러 만든 시험 페이지라 실제 사이트의 비율은 아닙니다.

[공식 기준] W3C는 평가 도구 선택 안내에서 이렇게 씁니다.

> Tools cannot check all accessibility aspects automatically. Human judgement is required.

## DETOUR의 자동 점검이 보는 것
[확인된 사실] DETOUR의 첫 화면 자동 점검은 이미 저장한 첫 화면 관찰 기록만으로 규칙을 적용합니다. 보는 항목은 페이지 제목(WCAG 2.4.2), 글자·aria-label을 찾지 못한 링크·버튼(4.1.2, 2.4.4), 목적이 드러나지 않는 링크 이름(2.4.4), 같은 이름으로 다른 곳에 가는 링크, 24px보다 작은 누를 곳(2.5.8), 첫 화면의 누를 곳 개수입니다.

[확인된 사실] 이 점검은 근거 없는 종합 점수를 만들지 않습니다. 항목마다 근거 기준과 예외, 사람이 확인할 방법을 함께 적습니다. 규칙에 걸린다고 해서 모두 실제 문제는 아니기 때문입니다.

## 보지 못하는 것
[확인된 사실] DETOUR의 첫 화면 자동 점검과 AI 수행 진단 모두 다음을 보지 않습니다.
- 키보드만으로 이동할 수 있는지, 초점이 보이는지
- 화면 낭독기가 실제로 어떻게 읽는지
- 글자를 입력한 뒤의 오류 처리(에이전트는 입력하지 않음)
- 로그인·결제·제출 뒤의 화면(안전 정책으로 누르지 않음)
- 명도 대비, 영상 자막, 움직이는 콘텐츠

## AI 수행 진단에는 다른 종류의 한계가 있다
[연구 결과] 실제 웹사이트에서 AI 에이전트를 평가한 ClawBench(arXiv 2604.08523)는 한 모델(Claude Sonnet 4.6)의 실패 26건을 직접 살펴봤습니다. 가장 많은 유형은 자동화 차단(8건)이었고, 로그인·가입 단계에서 멈춘 경우가 5건이었습니다. 한 모델의 작은 표본이라 일반화할 수는 없지만, 'AI가 실패했다'와 '사이트 UX가 나쁘다'가 다른 이야기일 수 있음을 보여 줍니다.

[확인된 사실] DETOUR는 멈춘 이유를 나눠 표시합니다. 로그인·결제·제출 클릭을 안전 정책으로 막은 경우는 '안전 정책으로 중단', 도착 화면이 로그인 화면이면 '로그인 화면에서 중단', 사이트가 자동화를 막는 화면을 띄우면 '사이트의 자동화 차단 화면에서 중단'입니다. 이런 기록은 사이트의 UX 문제로 공개하지 않습니다. 화면 근거만으로 성공 여부를 정할 수 없을 때는 '판정 불가'로 둡니다.

## 토론 질문
- 자동 검사 결과를 보고서에 넣을 때 '몇 %를 확인했다'는 표현을 써도 될까요? 쓴다면 무엇을 기준으로 해야 할까요?""",
    },
    # ───────────────────────── 질문·토론 (운영팀 발제) ─────────────────────────
    {
        "seed_key": "v2-dropdown-three-options", "slug": "dropdown-three-options", "kind": "question", "featured": False,
        "tags": ["wording", "navigation"],
        "title": "[운영팀 발제] 선택지가 3개뿐인데 드롭다운에 숨기는 게 좋을까요?",
        "summary": "화면을 깔끔하게 하려고 선택지 3개를 드롭다운에 넣는 경우가 많습니다. NN/g, GOV.UK, KRDS가 각각 무엇을 권하는지 짧게 정리하고 여러분의 경험을 묻습니다.",
        "sources": [NNG_DROPDOWN, NNG_LISTBOX, GOVUK_SELECT, KRDS_SELECT],
        "related": {"posts": ["pretty-vs-findable"]},
        "internal_note": "운영팀 발제 글. 해외 커뮤니티 토론은 원문을 열어 확인하지 못해 인용하지 않았다.",
        "body": """## 발제 배경
DETOUR 운영팀이 연 토론입니다. 배송 방법(일반·빠른·방문 수령), 문의 유형(결제·배송·기타)처럼 선택지가 셋뿐인 항목을 드롭다운으로 만들지, 라디오 버튼으로 펼쳐 둘지 고민해 본 적이 있으실 겁니다.

## 기준과 연구는 이렇게 말합니다
[연구 결과] NN/g의 2026년 글은 선택지가 5개보다 적으면 대개 라디오 버튼이 낫다고 봅니다. 모든 선택지가 보이고 한 번에 고를 수 있기 때문입니다. 드롭다운은 열고, 찾고, 다시 눌러 고르는 세 단계가 필요하다고 설명합니다. 드롭다운이 맞는 경우로는 대략 5~10개의 선택지, 주된 과제가 아닌 부가 항목을 듭니다.

[연구 결과] NN/g의 2020년 글도 선택지가 5개 이하라면 라디오 버튼이나 체크박스를 권합니다.

[공식 기준] GOV.UK 디자인 시스템은 일부 사용자가 셀렉트를 매우 어려워한다는 연구를 근거로, 공공서비스에서 셀렉트를 마지막 수단으로만 쓰라고 합니다.

> should only be used as a last resort in public-facing services

[공식 기준] KRDS 셀렉트 컴포넌트는 옵션이 7개 이상 20개 이하일 때 셀렉트를 쓰고, 옵션을 비교하며 고르는 것이 중요하면 셀렉트보다 라디오 버튼이 적합하다고 안내합니다.

## 그래도 드롭다운을 쓰는 이유
[개발팀 제안] 실무에서는 화면 공간(특히 모바일), 기본값을 강하게 권하고 싶은 경우, 디자인 일관성 때문에 드롭다운을 고르기도 합니다. NN/g 2026년 글도 이 결정을 '언제나 틀린 선택'이 아니라 맞바꿈(tradeoff)으로 다루고, 정확한 기준 개수는 화면 배치와 정보의 복잡도에 따라 달라진다고 봅니다.

## 여러분의 의견은?
- A. 3개라면 무조건 펼쳐 둔다(라디오 버튼)
- B. 모바일이나 부가 항목이면 드롭다운도 괜찮다
- C. 기본값이 분명하면 드롭다운이 낫다
- D. 다른 방법이 있다(세그먼트 버튼 등)

댓글로 고른 이유와 실제로 바꿔 본 경험을 나눠 주세요. 특히 바꾼 뒤 무엇이 달라졌는지(문의, 오입력, 완료율)를 본 적이 있다면 큰 도움이 됩니다.""",
    },
    {
        "seed_key": "v2-can-ai-replace-ux-testing", "slug": "can-ai-replace-ux-testing", "kind": "question", "featured": False,
        "tags": ["ai_trust"],
        "title": "[운영팀 발제] AI가 사람을 대신해 사용성 테스트를 할 수 있을까요?",
        "summary": "AI 에이전트로 사용성 평가를 하는 도구가 늘고 있습니다. DETOUR도 그런 도구입니다. 우리가 읽은 연구가 말하는 것과 말하지 않는 것을 정리하고, 여러분의 생각을 묻습니다.",
        "sources": [NNG_SYNTH, SYNTH_CW, UXAGENT],
        "related": {"posts": ["ai-users-vs-people"]},
        "internal_note": "운영팀 발제 글. DETOUR 자신의 한계를 먼저 밝히는 것이 이 글의 목적.",
        "body": """## 발제 배경
DETOUR 운영팀이 연 토론입니다. DETOUR는 AI 브라우저 에이전트가 사이트에서 과제를 수행하며 막히는 곳을 찾는 서비스입니다. 그래서 이 질문은 우리 자신에게 가장 먼저 던져야 하는 질문이기도 합니다.

## 우리가 읽은 연구의 요약
[연구 결과] NN/g(2024)는 AI로 만든 합성 사용자가 실제 사용자 조사를 대신할 수 없고, 가설을 세우는 자료 조사 단계에서 보조로 쓸 수 있다고 정리합니다.

[연구 결과] Synthetic Cognitive Walkthrough(arXiv, 2025-12)에서 LLM은 사람보다 과제를 더 잘 끝냈지만(완료율 97~100% 대 88.2%), 사람이 헤맨 지점은 훨씬 적게 찾았습니다(사람 전체 10곳 대 LLM 실행 전체 3곳).

[연구 결과] UXAgent 논문의 저자들은 에이전트를 실제 참가자의 대체가 아니라 본 시험 전에 연구 설계를 점검하는 도구로 제시합니다.

## DETOUR 운영팀의 현재 입장
[개발팀 제안] DETOUR는 사람을 대신하는 시험이 아니라, 사람을 모으기 전에 '길 자체가 막혀 있는 곳'을 빨리 찾는 점검으로 봅니다. AI가 막힌 곳은 사람에게도 문제일 가능성이 높은 후보이고, AI가 통과한 곳은 '사람에게도 쉽다'는 증거가 아닙니다. 자세한 근거는 설계 노트 'AI 사용자 여러 번과 실제 사람 몇 명은 무엇이 다를까'에 적었습니다.

## 여러분의 의견은?
- A. 보조 도구로는 쓸 만하다(사람 시험 전 점검)
- B. 사람 시험을 할 여유가 없는 팀에게는 없는 것보다 낫다
- C. 잘못된 확신을 줄 수 있어 오히려 위험하다
- D. 과제 종류에 따라 다르다

AI 평가 도구를 실제로 써 본 경험, 그리고 사람 시험 결과와 비교해 본 적이 있다면 꼭 나눠 주세요.""",
    },
    {
        "seed_key": "v2-pretty-vs-findable", "slug": "pretty-vs-findable", "kind": "question", "featured": False,
        "tags": ["wording", "navigation"],
        "title": "[운영팀 발제] 보기 좋은 UI와 찾기 쉬운 UI가 부딪힐 때, 무엇을 먼저 볼까요?",
        "summary": "버튼 테두리를 지우고 여백을 늘리면 화면은 깔끔해지지만, 어디를 눌러야 하는지 덜 보일 수 있습니다. 미적-사용성 효과와 평면 디자인 연구를 정리하고 의견을 묻습니다.",
        "sources": [NNG_AESTHETIC, NNG_FLAT],
        "related": {"posts": ["dropdown-three-options", "menu-click-nothing-changes"]},
        "internal_note": "운영팀 발제 글.",
        "body": """## 발제 배경
DETOUR 운영팀이 연 토론입니다. 디자인 시안 회의에서 '더 깔끔하게'와 '더 눈에 띄게'가 부딪히는 일은 흔합니다.

## 연구는 양쪽을 모두 말합니다
[연구 결과] NN/g의 '미적-사용성 효과' 글은 사람들이 보기 좋은 화면을 더 쓰기 쉽다고 느낀다고 설명합니다. 1995년 히타치 디자인 센터 연구(참가자 252명, ATM 화면 26종)에서 '보기 좋다'는 평가와 '쓰기 쉬워 보인다'는 평가의 상관이 실제 사용 편의와의 상관보다 강했습니다. 같은 글은 보기 좋은 디자인이 작은 사용성 문제는 너그럽게 넘기게 하지만 큰 문제까지 덮지는 못한다고 덧붙입니다. 사용성 시험에서 참가자가 헤매면서도 화면을 칭찬해 문제가 가려질 수 있다는 경고도 있습니다.

[연구 결과] NN/g의 2017년 시선 추적 연구(일반 사용자 71명)는 같은 페이지를 '누를 수 있다는 신호가 강한' 버전과 '약한' 버전으로 만들어 비교했습니다. 신호가 약한 버전에서 누를 곳을 찾는 시간이 평균 22% 길었고 시선 고정은 25% 많았습니다. 원문은 이 수치가 누를 곳을 찾는 시간만 잰 것이라 전체 과제에서의 차이는 더 작을 수 있고, 잘못 누른 뒤 돌아오는 시간은 재지 않았다고 밝힙니다.

## 여러분의 의견은?
- A. 찾기 쉬움이 먼저다. 보기 좋음은 그다음이다
- B. 첫인상과 신뢰도 사용성의 일부다. 균형이 필요하다
- C. 서비스 성격에 따라 다르다(예: 정부 민원과 브랜드 쇼핑몰)
- D. 둘은 부딪히지 않는다. 부딪힌다면 디자인이 덜 된 것이다

'깔끔하게' 바꾼 뒤 클릭률이나 문의가 달라진 경험이 있다면 숫자와 함께 나눠 주세요. 숫자가 없어도 관찰한 장면만으로 충분합니다.""",
    },
    {
        "seed_key": "v2-menu-click-nothing-changes", "slug": "menu-click-nothing-changes", "kind": "question", "featured": False,
        "tags": ["navigation", "status", "accessibility"],
        "title": "[운영팀 발제] 메뉴를 눌렀는데 화면이 바뀐 것 같지 않다면, 무엇이 문제일까요?",
        "summary": "메뉴를 눌렀는데 주소만 바뀌거나, 본문 일부만 바뀌어 사용자가 이동했는지 모르는 경우가 있습니다. 관련 지침과 연구를 정리하고, 여러분이 본 원인을 묻습니다.",
        "sources": [NNG_MENU, NNG_STATUS, GATSBY_ROUTING],
        "related": {"posts": ["loading-or-stuck", "pretty-vs-findable"]},
        "internal_note": "운영팀 발제 글. Gatsby 2019 시험은 '아무 알림 없음' 조건을 시험하지 않았으므로 그런 결과를 주장하지 않는다. 2020년 후속 글은 열어 보지 못해 인용하지 않았다.",
        "body": """## 발제 배경
DETOUR 운영팀이 연 토론입니다. DETOUR 에이전트는 클릭할 때마다 클릭 전후를 비교해 '주소 이동', '화면 내용 변화', '관찰된 변화 없음' 가운데 하나로 기록합니다. 그런데 사람에게는 화면이 바뀌었는데도 '안 바뀐 것처럼' 보이는 경우가 있습니다. 그 반대도 있습니다.

## 자주 거론되는 원인
[연구 결과] NN/g의 메뉴 설계 체크리스트(2024)는 메뉴에서 현재 위치를 표시하지 않는 것이 웹사이트 메뉴에서 가장 흔한 실수일 것이라고 적습니다.

> probably the single most common mistake we see on website menus

[연구 결과] NN/g 휴리스틱 1번 '시스템 상태의 가시성'은 사용자가 자신의 행동이 받아들여졌는지 알 수 있어야 한다고 설명합니다.

[연구 결과] 페이지를 새로 불러오지 않고 본문만 바꾸는 화면(싱글 페이지 앱)에서는 화면 낭독기 사용자에게 이동이 전달되지 않을 수 있습니다. Marcy Sutton이 2019년에 화면 낭독기·화면 확대·음성 입력·스위치 사용자 5명과 진행한 시험에서는, 화면이 바뀐 뒤 새 내용의 제목으로 초점을 옮기는 방식이 화면 낭독기 사용자에게 가장 좋은 평가를 받았습니다. 시험 인원이 적고, 실제 서비스가 아닌 시제품으로 한 시험입니다.

## 여러분이 본 원인은 무엇인가요?
- A. 현재 메뉴 표시가 없거나 너무 약하다
- B. 바뀐 부분이 화면 아래쪽이라 첫 화면에서 안 보인다
- C. 바뀐 페이지의 제목이 이전 페이지와 같다
- D. 싱글 페이지 앱에서 초점과 알림을 처리하지 않았다
- E. 응답이 느려 바뀌기 전에 다시 눌렀다

댓글로 실제로 겪은 사례를 알려 주세요. 사이트 이름을 밝히기 어렵다면 상황만 적어도 됩니다. 모인 사례는 DETOUR가 '관찰된 변화 없음'을 해석하는 규칙을 다듬는 데 참고하겠습니다.""",
    },
]
