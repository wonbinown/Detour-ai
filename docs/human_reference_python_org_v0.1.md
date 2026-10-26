# Human Reference Set v0.1 — python.org

**대상**: python.org 6개 페이지 (2026-09-21 관찰)
**상태**: v0.1, 단일 평가자 · 단일 persona 고정
**목적**: 이후 BM25/임베딩/LLM 기반 Task Candidate 자동 추출 실험의 **비교 기준(reference)**으로 쓰기 위해, 사람이 실제 화면을 보고 판단한 내용을 재현 가능한 형태로 고정한다.

## 이 문서가 아닌 것

- **절대적 Ground Truth가 아니다.** 특정 한 사람이 특정 조건에서 실제 화면을 보고 내린 판단일 뿐이다.
- HTML, DOM, `evidence.json`을 보고 역산한 것이 아니다. 평가자는 화면만 봤다.
- 자동 Task 추출, Persona 시스템, UX Test Agent의 결과가 아니다 — 그 이전 단계다.

## 평가자 조건 (Evaluator Profile)

- python.org 구조를 잘 모르는 일반적인 첫 방문자
- Python이 무엇인지는 대략 알고 있음
- Python 전문가·사이트 관리자 아님
- 한국 사용자 — 필요하면 브라우저 번역 기능 사용(Getting Started에서 실제로 사용)
- 화면만 보고 판단함(HTML/DOM/`evidence.json` 미참조)

## 표기 규칙

- **`basis: direct`**: 평가자가 실제로 쓴 문장이거나 그에 아주 가까운 표현
- **`basis: interpretation`**: 평가자의 서술을 근거로 정리자(Claude)가 구성한 문장. 반드시 `rationale`에 근거를 남김
- `page_role`, `task_clarity`, `confidence`, `representative`는 **정리자가 평가자의 서술을 스키마에 맞춰 분류한 값**이다. 평가자가 이 라벨 자체를 직접 말한 것은 아니다(단, Getting Started의 "Task clarity"는 평가자가 실제로 이 표현을 썼다)
- 대표 Task가 여러 개로 보여도 억지로 나누지 않았고, 페이지 6개 중 어느 것도 복수의 대표 Task를 필요로 하지 않았다(전부 0개 또는 1개)

### human_reference_status (2026-09-21 사용자 검토로 추가)

`basis`(작성 근거)와는 별개로, **이 reference를 실제로 얼마나 신뢰해서 쓸 수 있는지**를 나타내는 주 필드다. 자동 비교/채점은 `basis`가 아니라 이 값을 기준으로 한다.

| status | 의미 |
|---|---|
| `confirmed` | 사람의 실제 발언에서 **직접** 뒷받침되는 reference |
| `tentative` | 사람의 관찰을 바탕으로 Claude가 **해석**해 만든 reference. `confirmed`와 같은 강도로 취급하지 않는다 |
| `unlabeled` | 사람이 이 페이지에서 Task 존재 여부 자체를 **아직 충분히 판단하지 않은** 상태. "대표 Task가 없다"는 부정(negative) 판정이 **아니다** |

> **채점 시 중요한 제약**: `unlabeled` 페이지는 향후 자동 Task Candidate 비교에서 **true negative로도, false positive/negative의 근거로도 쓰면 안 된다.** 자동 추출기가 그 페이지에서 아무것도 못 찾아도 "일치(정답)"로 채점하지 말고, 반대로 뭔가 찾아냈어도 "오답"으로 채점하지 마라. 사람이 아직 판단을 안 한 것뿐이므로, 정량 채점에서는 **제외**하고 "사람 라벨링 대기 중" 목록으로만 다룬다. (자세한 채점 규칙은 `data/human_reference/python_org_v0.1.json`의 `scoring_guidance` 참고)

### 페이지별 status 요약

| 페이지 | Task | status |
|---|---|---|
| Home | Python을 다운로드한다 | **confirmed** |
| Getting Started | Python을 처음 배우기 위한 학습 자료/경로를 찾는다 | **confirmed** |
| Documentation | Python 공식 문서에서 필요한 정보를 찾는다 | **tentative** |
| Jobs | 관심 있는 채용 공고를 찾아 살펴본다 | **tentative** |
| Help | *(없음)* | **unlabeled** |
| Community | *(없음)* | **unlabeled** |

---

## [1] Python.org Home

- **URL**: https://www.python.org/
- **run_id**: `20260921T072013122017Z_4c1e4e43`
- **page_role**: `navigation_hub` *(평가자가 "~일 가능성이 있음"으로 표현 — 확정 아님)*
- **task_clarity**: `medium`
- **human_reference_status**: **`confirmed`**

### Human Reference Task

| task_id | task | representative | basis | confidence |
|---|---|---|---|---|
| HR-HOME-01 | Python을 다운로드한다 | true | direct | medium |

**rationale**: 평가자가 "가장 강한 Human Reference 후보"로 직접 지목함. 단, 전문가라면 Documentation/Community를 적극 쓸 수 있다는 점과 "아무 메뉴나 탐색적으로 누를 수도 있다"는 언급이 함께 있어 완전한 확신 수준은 아님.

### Observations
- 처음 들어온 사람이 많이 올 것 같음
- 내가 처음 들어왔다면 아마 Python을 다운로드하려고 할 것 같음, Downloads를 가장 먼저 찾을 것 같음
- Python을 이미 잘 아는 개발자라면 Documentation, Community 등을 적극적으로 사용할 수도 있음

### UX/Behavior Notes
*(해당 없음 — 이 페이지에서는 피로/이탈 관련 언급 없음)*

### Ambiguity Notes
- "다운로드 외에는 뭘 해야 할지 잘 모르겠음", "아무 메뉴나 탐색적으로 누를 수도 있을 것 같음" — download 이외의 목적은 평가자 본인도 명확히 특정하지 못함
- Home은 특정 Task 수행 페이지라기보다 Navigation Hub일 가능성이 있다고 평가자가 직접 언급

---

## [2] Documentation

- **URL**: https://www.python.org/doc/
- **run_id**: `20260921T072018369231Z_c3377289`
- **page_role**: `information`
- **task_clarity**: `medium`
- **human_reference_status**: **`tentative`**

### Human Reference Task

| task_id | task | representative | basis | confidence |
|---|---|---|---|---|
| HR-DOC-01 | Python 공식 문서에서 필요한 정보를 찾는다 | true | **interpretation** | medium |

**rationale**: 평가자는 이 페이지에 대해 "C API 클릭 자체를 대표 Task로 만들지 말고, 더 상위 목적 수준에서 판단하라"고만 지시했고, 페이지 2 서술 안에서 직접 이 문장을 쓰지는 않았다. 이 문장은 평가자가 1절(Human Evaluator 조건)에서 Task 예시로 직접 제시한 "Python 공식 문서에서 필요한 정보를 찾는다"를 그대로 가져온 것이며, 2절의 "상위 목적 수준" 지시와 일치하는 사실상 유일한 후보라 판단해 채택했다. **이 문서에서 가장 해석 비중이 큰 항목**이다.

### Observations
- 화면에 Tutorial, Built-ins reference, Library reference, Language reference, Python setup and usage, Python HOWTOs, Installing Python modules, Extending and embedding, Python's C API, FAQs 등 많은 항목이 보임
- "배울 게 많군"이라는 느낌
- 그중 C 관련 내용이 궁금해서 그냥 눌러봄

### UX/Behavior Notes
- 문서를 계속 읽다 보면 피곤해져서 결국 궁금한 부분을 복사해 GPT에게 질문할 가능성이 높다고 느낌(GPT 이탈 행동 자체는 python.org 내부 Task가 아니므로 Task로 기록하지 않음)

### Ambiguity Notes
- C API를 클릭한 것은 개인적 호기심에 따른 구체 행동이지 대표 Task가 아님
- 이 페이지의 대표 Task 문장은 평가자가 2절에서 직접 쓰지 않았고, 위 표 그대로 해석을 통해 구성됨(basis 참고)

---

## [3] Help

- **URL**: https://www.python.org/about/help/
- **run_id**: `20260921T072021174565Z_1c1919b7`
- **page_role**: `task/action` *(다른 페이지보다 선택지가 행동 지향적 목록 구조라 정보 열람보다는 행동 유도에 가깝다고 정리자가 판단 — 평가자가 직접 분류한 것은 아님)*
- **task_clarity**: `high`
- **human_reference_status**: **`unlabeled`** *(= "Task 없음"이라는 부정 판정이 아니라, 사람이 아직 확정하지 않은 상태. 자동 채점에서 true negative로 쓰지 말 것)*

### Human Reference Task

**`human_reference_tasks: []`**

**rationale (비워둔 이유)**: 평가자는 이 페이지에 대해 "내용이 잘 정리됨", "필요한 항목을 누르기 편함", "다른 페이지보다 사용 목적과 선택지가 비교적 명확함"이라는 **품질 평가**만 남겼고, "나는 여기서 ~을 하려고 한다"는 형태의 목적 문장을 쓰지 않았다. 페이지 이름과 구조로 미루어 "도움/해결 방법을 찾는다" 정도를 짐작할 수는 있지만, 이는 명시적 지시("내가 명확히 말하지 않은 Task를 마음대로 만들어 추가하지 마라")에 따라 임의로 만들지 않았다.

### Observations
- 내용이 잘 정리되어 있다고 느낌
- 필요한 항목을 누르기 편하다고 느낌
- 다른 페이지보다 사용 목적과 선택지가 비교적 명확하게 느껴짐

### UX/Behavior Notes
*(해당 없음 — 품질에 대한 긍정적 평가만 있고 피로/이탈 언급 없음)*

### Ambiguity Notes
- 대표 Task 문장이 평가자로부터 직접 나오지 않았다는 점 자체를 이 문서의 발견으로 기록함(위 rationale 참고)

---

## [4] Community

- **URL**: https://www.python.org/community/
- **run_id**: `20260921T072023898810Z_f18e4447`
- **page_role**: `navigation_hub`
- **task_clarity**: `high`
- **human_reference_status**: **`unlabeled`** *(Help와 동일 — 부정 판정 아님, 자동 채점에서 true negative로 쓰지 말 것)*

### Human Reference Task

**`human_reference_tasks: []`**

**rationale (비워둔 이유)**: Help와 동일한 이유. "화면과 정보 구조가 깔끔함", "어떤 메뉴를 선택해야 하는지 비교적 이해하기 쉬움"이라는 품질 평가만 있고, 목적 문장은 없음.

### Observations
- 화면과 정보 구조가 깔끔함
- 크게 흠잡을 부분 없이 잘 정리되어 있다고 느낌
- 어떤 메뉴를 선택해야 하는지 비교적 이해하기 쉬움

### UX/Behavior Notes
*(해당 없음)*

### Ambiguity Notes
- 대표 Task 문장이 평가자로부터 직접 나오지 않음(Help와 동일한 패턴)

---

## [5] Jobs

- **URL**: https://www.python.org/jobs/
- **run_id**: `20260921T072028475442Z_a025faf3`
- **page_role**: `listing`
- **task_clarity**: `high` *(행동 가능성 기준. 아래 Ambiguity Notes의 UI 호감도 별개 축 참고)*
- **human_reference_status**: **`tentative`**

### Human Reference Task

| task_id | task | representative | basis | confidence |
|---|---|---|---|---|
| HR-JOBS-01 | 관심 있는 채용 공고를 찾아 살펴본다 | true | **interpretation** | medium |

**rationale**: 평가자는 "항목을 클릭하거나 채용공고를 고르는 것은 어렵지 않다"고 행동의 **용이성**을 언급했으나, 이것이 본인의 방문 목적이라고 명시적으로 말하지는 않았다. 페이지의 명백한 기능(채용 목록)과 평가자의 실행-용이성 언급을 결합해 정리자가 구성한 문장이다.

### Observations
- 인간 관점에서 UI 디자인 자체는 그다지 좋아 보이지 않음
- 항목을 클릭하거나 채용공고를 고르는 것은 어렵지 않음

### UX/Behavior Notes
*(별도 피로/이탈 언급 없음 — UI 호감도에 대한 느낌은 Ambiguity Notes로 분류)*

### Ambiguity Notes
- UI 미관에 대한 부정적 인상과 Task 수행 용이성은 **별개의 축**이라고 평가자가 명시적으로 구분함("UI 미관과 Task 명확성/사용 가능성은 별개의 문제")

---

## [6] Getting Started

- **URL**: https://www.python.org/about/gettingstarted/
- **run_id**: `20260921T072015674349Z_ee15095b`
- **page_role**: `learning/resource`
- **task_clarity**: `low` *(평가자가 실제로 "Task clarity"라는 표현을 직접 사용)*
- **human_reference_status**: **`confirmed`**

### Human Reference Task

| task_id | task | representative | basis | confidence |
|---|---|---|---|---|
| HR-GETSTART-01 | Python을 처음 배우기 위한 학습 자료/경로를 찾는다 | true | direct | medium |

**rationale**: 평가자가 "가능성이 높은 상위 목적은 'Python을 처음 배우기 위한 학습 자료/경로를 찾는다' 정도"라고 거의 그대로 문장을 제시함(본인이 "정도"라는 표현으로 스스로 완전 확정은 아니라고 hedge함 → confidence를 high가 아닌 medium으로 기록).

### Observations
- 사용자 유형이 최소 두 가지일 수 있다고 느낌: (a) 이미 "무엇을 배우고 싶은지" 알고 들어오는 사람, (b) 강의/안내를 따라가며 무엇을 할지 결정하는 초보 사용자
- 초보자 가이드 관련 링크를 눌렀을 때 **보관(archived) 처리된 Python Wiki 페이지**로 이동함 — 사용량 감소·운영 리소스 부족으로 보관 중, 편집 비권장, 최신 정보는 python.org 방문 권고 안내가 있었음
  - *(데이터 출처 참고: 이 Wiki 하위 페이지는 Observer로 별도 관찰하지 않았다 — run_id 없음. 평가자의 수동 탐색 기록일 뿐이다)*
- 그 아래에 책, 무료 온라인 서적, 대화형 코스, 퀴즈, 프로그래밍 문제, 어린 학습자를 위한 자료, 다양한 튜토리얼, 강의, 앱, 동영상, 이메일 강좌, IDE 등 매우 많은 초보자 자료가 있었음
- 한국 사용자라 브라우저 번역 기능을 사용해서 내용을 봄

### UX/Behavior Notes
- 자료 자체는 매우 많지만, 초보자라면 오히려 "그래서 나는 무엇부터 해야 하지?"라고 느낄 수 있을 것 같음
- 초보자는 여러 선택지를 직접 평가하기보다 누군가가 순서를 정해주거나 시키는 대로 따라가고 싶어 할 것 같음
- 본인도 많은 자료 중 하나를 직접 고르기보다, 내용을 GPT에 복사해 "무엇부터 하면 되냐"고 물어볼 것 같다고 예상함(GPT 이탈 행동 자체는 Task로 기록하지 않음)

### Ambiguity Notes
- "책을 찾는다", "동영상을 찾는다", "앱을 찾는다" 등을 전부 별개의 대표 Task로 과다 생성하지 말 것 — 책/코스/영상/앱 등은 상위 목적을 위한 수단으로 취급
- "선택지가 많다 = 대표 Task가 많다"로 해석하면 안 됨(평가자가 명시적으로 경고)

---

## Findings (연구적 관찰)

이번 Human Evaluation에서 보존해야 할 7가지 관찰. 원문 표현을 최대한 유지했다.

1. **페이지에 링크/기능이 많다고 해서 대표 Task가 많은 것은 아니다.** (Getting Started에서 가장 뚜렷하게 관찰됨 — 자료 종류가 10가지 넘게 있어도 대표 Task는 1개로 수렴)
2. **Possible Action과 Representative Task는 다르다.** (Documentation에서 "C API를 클릭"은 가능한 행동이지 대표 목적이 아니었음)
3. **Home 같은 페이지는 Task 수행 페이지라기보다 Navigation Hub일 수 있다.**
4. **Getting Started처럼 선택지가 지나치게 많으면 오히려 초보자의 Task clarity가 떨어질 수 있다.**
5. **Documentation에서 정보는 풍부하지만, 사용자가 중간에 외부 도구(GPT 등)로 이탈할 가능성이 있다.** 단, 이탈 행동 자체는 python.org의 Task로 분류하지 않는다.
6. **UI 디자인에 대한 호감과, Task를 이해하고 클릭하기 쉬운지는 별개의 축이다.** Jobs 페이지에서 이 차이가 관찰됨(UI는 별로지만 행동은 쉬움).
7. **대표 Task는 웹페이지 자체만으로 절대 결정되지 않으며, 사용자 숙련도/방문 목적에 따라 달라질 가능성이 있다.** 이번 v0.1에서는 persona를 "잘 모르는 일반 첫 방문자" 하나로 고정했고, 별도의 Persona 시스템은 아직 구현하지 않았다.

## 부가 관찰: unlabeled 페이지가 2곳 있었다는 사실 자체

Help와 Community는 평가자가 화면 품질에는 만족했지만 목적 문장을 스스로 제시하지 않아 `unlabeled`로 남겼다. **이것은 "이 페이지에는 대표 Task가 없다"는 결론이 아니다** — 사람이 아직 판단하지 않았다는 뜻일 뿐이다. 페이지가 "쓰기 편해 보인다"는 것과 "방문자가 명확한 목적을 갖고 온다"는 것은 다른 질문일 수 있다는 신호로 볼 수는 있지만(이것도 정리자의 해석이며 평가자가 직접 이렇게 결론 내리지는 않았다), 이 신호를 이유로 `unlabeled`를 "Task 없음이 확정됨(negative)"으로 격상해서도 안 된다. 향후 자동 Task 추출 결과를 이 두 페이지와 비교할 때는 정량 채점에서 제외하고, 사람이 직접 라벨링할 때까지 별도 대기 목록으로 관리한다.
