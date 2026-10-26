// frontend_preview/src/fixtures/mockData.js
//
// 이 파일은 App.jsx(실제 runtime)에서 더 이상 import하지 않는다. 이제
// frontend_preview는 실제 Flask backend(src/web_app.py의 /api/analyze,
// /api/run-task)에서 받은 데이터만 화면에 그린다 — mock은 여기 fixtures/
// 안에만 남아 있고, 나중에 frontend 테스트를 추가할 때 fixture로 쓸 수
// 있도록 보존해 둔 것이다.
//
// 아래 값들은 실제 backend 응답과 동일한 필드 이름/구조를 쓴다:
//   - task_candidates.json  (data/task_candidates/<run_id>/task_candidates.json)
//   - path_result.json      (data/path_runs/<path_run_id>/path_result.json)
//   - friction_result.json  (data/friction_analysis/<path_run_id>/friction_result.json)
// 점수/사유 텍스트는 이전 세션에서 실제 python.org Home → Downloads 실행
// 결과로 확인했던 값을 그대로 옮긴 것이다.

export const SITE_URL = "https://www.python.org/";
export const RUN_ID = "20260921T072013122017Z_4c1e4e43";
export const PATH_RUN_ID = "20260922T031401108421Z_15950238";

// data/task_candidates/<run_id>/task_candidates.json
export const taskCandidatesData = {
  run_id: RUN_ID,
  page: { url: SITE_URL, title: "Welcome to Python.org" },
  method: "llm_single_pass_v0.1",
  model: "gemini-3.1-flash-lite",
  task_candidates: [
    {
      task_id: "T-001",
      task: "Python 최신 버전을 다운로드한다.",
      confidence: "high",
      evidence_ids: ["E-0013", "E-0014", "E-0026", "C-0004"],
      rationale:
        "페이지 내에 'Downloads' 섹션이 명확히 존재하며, 최신 버전 설치 파일로 바로 연결되는 링크를 제공하고 있습니다.",
    },
    {
      task_id: "T-002",
      task: "Python 프로그래밍 학습을 시작하기 위한 자료를 찾는다.",
      confidence: "high",
      evidence_ids: ["E-0004", "E-0025", "C-0001", "C-0008"],
      rationale:
        "초보자를 위한 가이드와 공식 문서 섹션이 강조되어 있어, 학습을 시작하려는 사용자를 위한 자료를 바로 찾을 수 있습니다.",
    },
    {
      task_id: "T-003",
      task: "Python 관련 커뮤니티 소식이나 구인 정보를 확인한다.",
      confidence: "medium",
      evidence_ids: ["E-0006", "E-0007", "C-0010"],
      rationale:
        "뉴스, 이벤트, 구인 게시판 등 커뮤니티 활동과 관련된 정보를 찾을 수 있는 링크들이 배치되어 있습니다.",
    },
  ],
};

// data/path_runs/<path_run_id>/path_result.json (표시에 쓰는 필드만 발췌)
export const pathResultData = {
  path_run_id: PATH_RUN_ID,
  source_observation_run_id: RUN_ID,
  task_method: "constrained",
  task_id: "T-001",
  task: "Python 최신 버전을 다운로드한다.",
  start_url: SITE_URL,
  status: "success",
  success: true,
  total_steps: 2,
  steps: [
    {
      step_no: 1,
      url: SITE_URL,
      title: "Welcome to Python.org",
      action: "click",
      element_id: "E-0013",
      element_text: "Downloads",
      screenshot_path: `data/path_runs/${PATH_RUN_ID}/step_001.png`,
    },
    {
      step_no: 2,
      url: "https://www.python.org/downloads/",
      title: "Download Python | Python.org",
      action: "finish_success",
      element_id: null,
      element_text: null,
      screenshot_path: `data/path_runs/${PATH_RUN_ID}/step_002.png`,
    },
  ],
};

// data/friction_analysis/<path_run_id>/friction_result.json
export const frictionResultData = {
  path_run_id: PATH_RUN_ID,
  task: "Python 최신 버전을 다운로드한다.",
  scoring_version: "heuristic_v0.1",
  validated_human_metric: false,
  steps_analyzed: 2,
  overall: {
    analysis_complete: true,
    predicted_findability: 50,
    label_clarity: 95,
    choice_clarity: 54,
    visual_clarity: 82,
    navigation_effort: 100,
    estimated_ux_ease: 76,
    estimated_ux_friction: 24,
    missing_metrics: [],
  },
  navigation_effort_detail: {
    score: 100,
    reason:
      "click 1회, 총 2 Step, 반복 행동 0회, 효과 없는 행동 0회, 이전 방문 URL로 되돌아간 경우 0회, 결정 실패 0회.",
  },
  summary:
    "목표 행동은 'Downloads'로 식별됐다(findability 62점). 최종적으로 'Python 3.14.7'에서 Task 완료 지점에 도달했다.",
  steps: [
    {
      step_no: 1,
      url: SITE_URL,
      goal_candidates: null,
      target: {
        element_id: "E-0013",
        text: "Downloads",
        target_type: "next_action",
        selection_reason: "Path Executor가 이 Step에서 실제로 클릭한 요소다.",
      },
      target_bounding_box: { x: 298.046875, y: 161.765625, width: 130.9375, height: 52.828125 },
      metrics: {
        target_findability: {
          score: 62,
          reason:
            "첫 화면(스크롤 없이 보이는 viewport) 안에 위치한다 / 요소 크기가 충분히 커서 눈에 띄기 쉽다 / 화면 상단 주요 영역에 위치한다 / 같은 화면에 동시에 노출된 클릭 가능 요소가 26개 있다(경쟁이 많은 편)",
        },
        label_clarity: {
          score: 100,
          reason:
            "'Downloads'라는 단어는 사용자가 목표하는 '다운로드' 행동과 직접적으로 일치하며, 소프트웨어 웹사이트에서 파일을 내려받는 표준적인 용어이므로 매우 명확합니다.",
        },
        choice_competition: {
          score: 46,
          reason: "현재 viewport 안에 target을 제외한 클릭 가능 요소가 26개 있고, 그중 목표와 비슷한 수직 위치에 있는 요소는 10개다.",
        },
        visual_clarity: {
          score: 90,
          reason:
            "목표 요소인 'Downloads'가 상단 내비게이션 바의 중앙에 배치되어 있으며, 주변 요소들과 일정한 간격을 유지하고 있어 시각적으로 매우 쉽게 식별 가능합니다.",
        },
      },
    },
    {
      step_no: 2,
      url: "https://www.python.org/downloads/",
      goal_candidates: [
        {
          element_id: "E-0019",
          text: "Download Python install manager",
          reason: "사용자가 다운로드를 직접 시작할 수 있는 주요 CTA다.",
        },
        {
          element_id: "E-0020",
          text: "Python 3.14.7",
          reason: "최신 버전 설치 파일로 직접 연결되는 요소다.",
        },
      ],
      target: {
        element_id: "E-0020",
        text: "Python 3.14.7",
        target_type: "goal_completion",
        selection_reason: "Task의 '최신 버전 다운로드'와 가장 직접적으로 대응한다.",
      },
      target_bounding_box: { x: 398.3125, y: 342.203125, width: 91.09375, height: 19 },
      metrics: {
        target_findability: {
          score: 37,
          reason:
            "첫 화면(스크롤 없이 보이는 viewport) 안에 위치한다 / 요소 크기가 작아 상대적으로 눈에 띄기 어렵다 / 같은 화면에 동시에 노출된 클릭 가능 요소가 28개 있다(경쟁이 많은 편)",
        },
        label_clarity: {
          score: 90,
          reason:
            "버전 명칭이 구체적으로 명시되어 있어 사용자가 해당 링크를 통해 특정 소프트웨어를 내려받을 수 있을 것이라고 직관적으로 판단할 수 있습니다.",
        },
        choice_competition: {
          score: 46,
          reason: "현재 viewport 안에 target을 제외한 클릭 가능 요소가 28개 있고, 그중 목표와 비슷한 수직 위치에 있는 요소는 9개다.",
        },
        visual_clarity: {
          score: 75,
          reason:
            "목표 요소인 'Python 3.14.7'은 텍스트 본문 영역 중앙에 배치되어 있으며, 주변 텍스트와 다른 색상으로 강조되어 있어 시각적으로 비교적 쉽게 식별됩니다.",
        },
      },
    },
  ],
};

// analysis_complete: false 상태를 테스트하기 위한 별도 mock.
// missing_metrics가 있을 때 UI가 점수를 함부로 평균 내지 않는지 확인하는 용도.
export const partialFrictionResultData = {
  ...frictionResultData,
  overall: {
    analysis_complete: false,
    predicted_findability: 50,
    label_clarity: 95,
    choice_clarity: null,
    visual_clarity: 82,
    navigation_effort: 100,
    estimated_ux_ease: null,
    estimated_ux_friction: null,
    missing_metrics: ["choice_clarity"],
  },
};
