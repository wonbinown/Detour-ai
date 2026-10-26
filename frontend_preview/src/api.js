// frontend_preview/src/api.js
//
// 실제 Flask backend(src/web_app.py)의 JSON API만 호출한다. 여기서는 응답을
// 그대로 반환할 뿐 점수나 화면 표시용 파생값을 계산하지 않는다 — Frontend는
// Backend 결과만 표현한다.
//
// 개발 중에는 vite.config.js의 server.proxy가 /api, /screenshots 요청을
// http://127.0.0.1:5000(Flask)로 그대로 전달하므로 이 파일은 항상 상대
// 경로만 쓴다(호스트를 하드코딩하지 않는다).

export class ApiError extends Error {
  constructor(message, { stage = null, status = null } = {}) {
    super(message);
    this.name = "ApiError";
    this.stage = stage;
    this.status = status;
  }
}

async function postJson(path, body) {
  let res;
  try {
    res = await fetch(path, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });
  } catch {
    throw new ApiError("서버에 연결할 수 없습니다. Flask 서버(python -m src.web_app)가 실행 중인지 확인하세요.");
  }

  let data = null;
  try {
    data = await res.json();
  } catch {
    // 서버가 JSON이 아닌 응답(예: 프록시 오류 HTML)을 반환한 경우.
  }

  if (!res.ok) {
    throw new ApiError(data?.message || `요청이 실패했습니다 (HTTP ${res.status})`, {
      stage: data?.stage ?? null,
      status: res.status,
    });
  }
  return data;
}

// POST /api/analyze -> {run_id, page, task_candidates}
export function analyzeUrl(url) {
  return postJson("/api/analyze", { url });
}

// POST /api/run-task -> {path_run_id, site_label, start_url, friction, steps_view}
export function runTask(runId, taskId) {
  return postJson("/api/run-task", { run_id: runId, task_id: taskId });
}
