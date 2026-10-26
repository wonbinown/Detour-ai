# Task Discovery v0.1 평가 — python.org 6페이지 (constrained_representative_v0.1 vs open_v0.1)

이 문서는 Task Discovery 알고리즘/프롬프트를 개선하기 위한 문서가 아니라, **현재 v0.1이 실제로 어떤 결과를 냈고 어떤 실패 패턴을 보이는지 관찰·기록**하기 위한 평가 보고서다. 원본 데이터(`data/task_candidates/`, `data/human_reference/`)와 Observer/Prompt/LLM Client 코드는 이 작업에서 전혀 수정하지 않았다.

## 1. 실험 목적

Observer가 만든 evidence.json만 보고 LLM이 "사람이 이 페이지에서 달성하려는 대표적인 상위 목적(Representative Task)"을 얼마나 잘 찾아내는지, 그리고 **어떤 방식으로 실패하는지** 관찰한다. 성능을 최대화하는 것이 목적이 아니다.

동일한 evidence를 입력으로 두 가지 프롬프트 조건을 비교한다.

- **constrained_representative_v0.1**(`src/task_discovery.py`): Representative Task 정의, Possible Action과의 구분, 수단/목적 통합, 세부 행동 묶기, "대표적인 것만 남기기" 규칙을 명시하고 0~5개로 제한.
- **open_v0.1**(`src/task_discovery_open.py`): Evidence 근거·evidence_id 제시·JSON 출력만 요구하고 위 규칙들은 의도적으로 주지 않음. 개수 제한 없음.

두 조건의 차이가 "규칙을 명시하는 것이 실제로 어떤 실패를 줄이고, 어떤 실패는 줄이지 못하는가"를 보여주는 것이 이번 평가의 핵심이다.

## 2. 실험 데이터

| 항목 | 값 |
|---|---|
| 대상 페이지 | python.org 6개(Home, Getting Started, Documentation, Help, Community, Jobs) |
| 입력 | `data/runs/<run_id>/evidence.json`(Observer 산출물, 두 baseline이 동일 evidence 사용) |
| 결과 파일 | `data/task_candidates/<run_id>/constrained_v0.1.json`, `open_v0.1.json` — 12개 |
| 모델 | `gemini-3.1-flash-lite`(`GEMINI_MODEL` 환경변수로 지정됨, `llm_client.py` 기본값인 `gemini-3.8-flash`가 아님) |
| 실행 시각 | 2026-09-21 09:18~09:22 UTC (전부 schema/run_id/필수 필드/evidence_id 검증 통과) |
| 생성된 Task 후보 총합 | 48개 (constrained 19개, open 29개) |
| 비교 기준 | `data/human_reference/python_org_v0.1.json` v0.1 — **평가 전용으로만 읽었고 Task 생성 입력에는 전혀 사용하지 않음** |

Human Reference 상태: confirmed 2페이지(Home, Getting Started), tentative 2페이지(Documentation, Jobs), unlabeled 2페이지(Help, Community).

## 3. 평가 규칙

각 Task 후보에 아래 8개 상태 중 하나를 부여했다(자동 스크립트가 아니라 evidence_id를 실제 evidence.json의 element/content_block과 대조하며 사람이 수동으로 판정).

| 라벨 | 의미 |
|---|---|
| MATCH | Human Reference의 confirmed/tentative Task와 의미상 대응 |
| PLAUSIBLE_EXTRA | 근거는 있고 합리적이나 HR에 대응 Task가 없음(주로 unlabeled 페이지) |
| MEANS_NOT_GOAL | 수단/사전 단계(로그인, 필터링, 검색 등)를 대표 Task로 착각 |
| GLOBAL_NAV_LEAKAGE | 근거가 모든/대부분 페이지에 동일하게 나오는 전역 헤더·검색창·공통 nav 위주 |
| OVER_MERGED | 목적이 다른 항목들을 하나의 Task로 과도하게 뭉침 |
| OVER_DECOMPOSED | 하나의 상위 목적을 여러 세부 Task로 불필요하게 쪼갬 |
| QUESTIONABLE | 근거는 있으나 고정 페르소나(구조를 잘 모르는 일반 첫 방문자)에 대한 대표성이 의문스러움(기여/마이그레이션 등 전문가 지향 주제) |
| NEEDS_HUMAN_REVIEW | 위 라벨로 자신 있게 확정하기 어려워 판정 보류 |

**Human Reference 상태 존중 규칙**
- confirmed: MATCH 판정에 정식 사용, 불일치는 추출기 오류로 볼 근거가 상대적으로 강함
- tentative: MATCH 판정에 사용하되 가중치를 낮춤, 불일치를 AI 오류로 단정하지 않음
- unlabeled: MATCH·정량 평가에서 완전히 제외. "사람도 Task를 안 남겼으니 AI가 못 찾아도 정답"이라고 채점하지 않았다.

**중요한 방법론적 발견 하나**: Task 문장만 읽고 판단하면 안 된다. 예를 들어 Jobs 페이지 open_v0.1의 `"채용 공고를 검색한다"`는 문장만 보면 그럴듯하지만, 실제 `evidence_ids`는 전역 검색창(E-0010/E-0011)뿐이고 Jobs 페이지 고유의 Types/Categories/Locations 필터는 전혀 인용되지 않았다 — evidence_id 대조 없이는 발견할 수 없는 실패였다.

## 4. 페이지별 Open vs Constrained 비교

| 페이지 | HR 상태 | constrained 수 | open 수 | constrained 결함 | open 결함 |
|---|---|---|---|---|---|
| Home | confirmed | 3 | 5 | 1(nav leak) | 2(nav leak) |
| Getting Started | confirmed | 3 | 5 | 2(과다분해) | 3(과다분해 2 + nav leak 1) |
| Documentation | tentative | 3 | 5 | 0 | 3(nav leak 2 + over-merge 1) |
| Help | unlabeled | 5 | 4 | 0 | 1(nav leak) |
| Community | unlabeled | 3 | 5 | 1(과다분해) | 3(과다분해 1 + nav leak 2) |
| Jobs | tentative | 2 | 5 | 0 | 3(nav leak 1 + means/goal 2) |
| **합계** | | **19** | **29** | **4(21%)** | **15(52%)** |

(결함 = MEANS_NOT_GOAL + GLOBAL_NAV_LEAKAGE + OVER_MERGED + OVER_DECOMPOSED. QUESTIONABLE/NEEDS_HUMAN_REVIEW는 "확실한 결함"으로 세지 않았다.)

페이지별 공통/전용 Task는 `data/evaluations/task_discovery_python_org_v0.1.json`의 `pages[].comparison`에 전부 기록했다. 두 가지만 짚는다.

- **Home**: 두 baseline 모두 "Python 다운로드"를 정확히 1순위로 찾았고(둘 다 MATCH), "구인/커뮤니티" 관련 Task도 둘 다 만들었지만 open 쪽이 페이지 고유 콘텐츠(C-0010/C-0011)를 더 많이 인용해 constrained보다 근거 품질이 좋았다 — "제약이 적으면 항상 더 나쁘다"고 단순화할 수 없다.
- **Jobs**: 이번 실험에서 격차가 가장 컸다. constrained는 2개 전부 깨끗(MATCH+PLAUSIBLE_EXTRA)한 반면 open은 5개 중 3개(60%)가 결함이다. constrained의 "억지로 채우지 마라" 규칙이 실제로 더 적고 더 깨끗한 결과로 이어진 가장 뚜렷한 사례다.

## 5. Human Reference 비교

confirmed/tentative 4개 페이지에서 두 baseline 모두 핵심 HR Task를 **놓치지 않고** 찾아냈다.

| 페이지 | HR 상태 | HR Task | constrained | open |
|---|---|---|---|---|
| Home | confirmed | Python을 다운로드한다 | MATCH(T-001) | MATCH(T-001) |
| Getting Started | confirmed | 학습 자료/경로를 찾는다 | MATCH(T-001) | MATCH(T-001) |
| Documentation | tentative | 필요한 정보를 찾는다 | MATCH(T-001) | 직접 MATCH 없음(가장 근접한 T-002는 OVER_MERGED로 판정, 이질적 항목이 섞여 순수 MATCH로 보기 어려움) |
| Jobs | tentative | 관심 있는 공고를 찾아본다 | MATCH(T-001) | MATCH(T-002) |

Help·Community(unlabeled 2페이지)는 정량 비교에서 제외했다. 다만 두 baseline 모두 이 두 페이지에서 evidence 근거가 뚜렷한 PLAUSIBLE_EXTRA Task를 다수 생성했다는 점은 "사람이 아직 라벨링하지 않은 페이지에서도 AI가 근거 있는 후보를 만들어낸다"는 관찰로만 기록해둔다(맞았다/틀렸다는 판단이 아니다).

## 6. 발견된 Failure Pattern

| 패턴 | constrained | open | 합계 |
|---|---|---|---|
| Global Navigation Leakage | 1/19 (5.3%) | 9/29 (31.0%) | 10/48 (20.8%) |
| Means-as-Task | 0/19 (0%) | 2/29 (6.9%) | 2/48 (4.2%) |
| Over-merging | 0/19 (0%) | 1/29 (3.4%) | 1/48 (2.1%) |
| Over-decomposition | 3/19 (15.8%) | 3/29 (10.3%) | 6/48 (12.5%) |

- **Global Navigation Leakage**가 가장 흔하고, constrained-open 격차도 가장 크다. 원인은 구조적이다 — Observer의 `elements` 수집은 `content_blocks`와 달리 nav/header 태그를 제외하지 않으므로, 전역 헤더(Docs/PyPI/Jobs/Community/Donate/검색창, E-0001~E-0011)와 5개 페이지 공통 secondary nav(Downloads/Documentation/Success Stories/News/Events, E-0013~E-0018)가 **매 페이지 evidence에 똑같이 포함**된다. constrained 프롬프트의 명시적 규칙이 이걸 크게(9→1건) 억제하지만 완전히는 막지 못한다(Home-constrained-T003).
- **Means-as-Task**는 open에서만 2건 나왔고(둘 다 Jobs: 필터링, 로그인) constrained에서는 0건이다 — "수단과 목적을 구분한다" 규칙이 실제로 작동한다는 가장 직접적인 증거다.
- **Over-merging**은 open에서 1건(Documentation의 숙련도별 학습 자료 Task에 Packaging Guide·Guido's Essays 같은 이질적 항목이 섞임)뿐이라 표본이 작아 일반화하기 어렵다.
- **Over-decomposition**은 유일하게 constrained가 open과 비슷하거나 더 높은 비율(15.8% vs 10.3%)을 보였다. 특히 Getting Started 페이지에서는 "설치 방법"을 별도 Task로 분리하는 **동일한 실수가 두 baseline에서 독립적으로 재현**됐다 — constrained의 "세부 행동을 상위 목적 하나로 묶으라"는 규칙이 이 특정 패턴에는 아직 효과가 없다는 뜻이다.

## 7. 현재 v0.1에서 확실히 말할 수 있는 것

- confirmed Human Reference가 있는 2개 페이지(Home, Getting Started)에서는 **두 baseline 모두** 핵심 대표 Task를 정확히 찾아냈다. evidence 기반 단일 LLM 호출이 뚜렷한 목적을 가진 페이지에서는 기본적으로 동작한다.
- **Global Navigation Leakage와 Means-as-Task는 constrained 프롬프트의 명시적 규칙이 실제로 억제한다**(각각 31.0%→5.3%, 6.9%→0%). 이건 이번 실험에서 가장 명확한 정량적 근거를 가진 결론이다.
- Task 개수가 적다고 항상 더 좋은 것은 아니다. Help 페이지에서는 constrained(5개, 결함 0건)가 open(4개, nav leak 1건)보다 나았고, 이는 Help 페이지 자체가 evaluator 관찰상 "task_clarity: high"이며 행동 지향적 목록 구조이기 때문으로 보인다.
- Task 문장만으로는 실패를 판별할 수 없다. evidence_id를 실제 evidence.json과 대조해야만 드러나는 leakage 사례(Jobs-open-T001)가 실제로 존재했다.

## 8. 아직 말할 수 없는 것

- **Over-decomposition이 왜 constrained 규칙으로 해결되지 않는지는 모른다.** 프롬프트 문구가 약해서인지, 이런 유형의 페이지 구조(선택지가 매우 많은 학습 자료 나열) 자체가 근본적으로 어려운지 이번 데이터만으로는 구분할 수 없다.
- **QUESTIONABLE(페르소나 대표성) 5건을 "틀렸다"고 말할 근거는 없다.** Human Reference의 페르소나 정의("구조를 잘 모르는 일반 첫 방문자")가 기여/마이그레이션 같은 주제를 명시적으로 배제하지 않기 때문에, 이 5건이 실제 실패인지 아니면 평가자의 판단 기준이 더 명확해져야 하는 영역인지 확정할 수 없다.
- **Recall(사람이 찾을 법한 Task를 AI가 놓쳤는가)은 사실상 측정하지 못했다.** Human Reference가 페이지당 최대 1개 Task만 confirmed/tentative로 기록하고 있어서, "이 페이지에 사람이 찾은 Task가 있는데 AI가 놓쳤다"는 사례 자체가 이번 데이터에는 없다. Precision 쪽 관찰(AI가 만든 것 중 근거 없는/잘못된 것이 있는가)만 가능했다.
- **재현성은 확인하지 않았다.** 각 페이지·baseline을 1회씩만 실행했다. 같은 evidence로 다시 실행했을 때 Task 구성이 얼마나 흔들리는지는 이번 실험 범위 밖이다.
- 이 결과는 `gemini-3.1-flash-lite` 1개 모델 기준이며, 다른 모델(`gemini-3.8-flash` 등)로는 확인하지 않았다.

## 9. v0.2에서 검토할 개선 후보 (제안만, 구현하지 않음)

- **전역/반복 요소 표시**: Observer의 `elements`가 "이 요소가 여러 페이지에서 반복 관찰되는 전역 nav인지"를 구분할 수 있는 신호를 evidence에 추가하는 방안을 검토할 수 있다. 단, 이는 python.org 전용 규칙이 아니라 "동일 element_id/text/href 조합이 여러 run에서 반복되면 표시한다" 같은 사이트 독립적 일반 규칙으로 설계해야 한다.
- **Means-as-Task 방지 규칙 보강**: 지금도 효과가 있지만(0건), 로그인/필터링/검색처럼 구체적인 반례를 프롬프트 예시에 추가하면 더 안정적일 수 있다.
- **Over-decomposition 방지 규칙 재검토**: "같은 heading 아래 병렬 항목들은 기본적으로 하나의 Task로 간주하고, 정말 다른 목적일 때만 분리하라" 같은 더 구체적인 규칙이 필요할 수 있다. 지금 규칙("세부 행동을 상위 목적 하나로 묶어라")은 이번 실험에서 이 패턴을 막지 못했다.
- **재현성 확인**: 같은 evidence로 여러 번 실행해 Task 구성이 얼마나 안정적인지 확인하는 것이 v0.2 이전에 필요할 수 있다.
- **Human Reference 확장**: confirmed 페이지가 2개뿐이라 MATCH/recall 표본이 작다. 더 많은 페이지에 confirmed Task를 확보하면 이후 평가가 더 신뢰할 수 있어진다.
- **페르소나 대표성 기준 명확화**: QUESTIONABLE 5건(기여/마이그레이션 등)을 어떻게 볼지 — 이는 알고리즘 문제라기보다 "대표 Task"를 정의하는 기준 자체를 더 다듬어야 할 수 있다는 신호로 기록해둔다.

이번 실패 관찰을 근거로 Embedding/BM25/Clustering/Visual Weighting이 당장 필요하다고 판단할 근거는 아직 없다(관찰된 실패의 원인이 "표현의 다양성을 못 묶어서"가 아니라 "전역 nav를 페이지 콘텐츠와 구분 못해서"/"수단과 목적 구분 규칙이 특정 구조에서 약해서"에 가깝기 때문). 위 후보들은 모두 evidence 구성이나 프롬프트 규칙 수준의 개선이며, 실제 구현은 이번 작업 범위에 포함하지 않는다.
