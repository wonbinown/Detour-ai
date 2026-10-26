import { useEffect, useRef, useState } from "react";
import { analyzeUrl, runTask, ApiError } from "./api.js";

const FOCUS =
  "focus:outline-none focus-visible:ring-2 focus-visible:ring-orange-600 focus-visible:ring-offset-2 focus-visible:ring-offset-white";

function cx(...parts) {
  return parts.filter(Boolean).join(" ");
}

function normalizeUrl(raw) {
  const v = raw.trim();
  if (!v) return null;
  if (/^https?:\/\//i.test(v)) return v;
  if (/^[\w-]+(\.[\w-]+)+/.test(v)) return `https://${v}`;
  return null;
}

// path_executor.py가 고정으로 쓰는 viewport 크기. bounding_box는 이 크기를
// 기준으로 한 픽셀 좌표라서, 퍼센트로 환산해 이미지 위에 겹쳐 그린다
// (step_friction_analyzer.py가 이미 가진 것과 같은 가정/한계 — backend가
// 이 값을 API로 내려주지 않으므로 계속 상수로 둔다).
const VIEWPORT_WIDTH = 1280;
const VIEWPORT_HEIGHT = 800;

// backend(src/step_friction_analyzer.py)의 overall 5개 metric key를 그대로
// 쓴다. 프론트 전용 metric 스키마를 새로 만들지 않는다.
const METRICS = [
  {
    key: "predicted_findability",
    ko: "찾기 쉬움",
    en: "Target Findability",
    tip: "목표 요소의 화면 노출 여부, 위치, 크기와 주변 선택 경쟁을 바탕으로 얼마나 발견하기 쉬운지 추정합니다.",
  },
  {
    key: "label_clarity",
    ko: "의미 명확성",
    en: "Label Clarity",
    tip: "요소의 이름만 보고 Task와의 관계를 얼마나 쉽게 이해할 수 있는지 봅니다.",
  },
  {
    key: "choice_clarity",
    ko: "선택 집중도",
    en: "Choice Clarity",
    tip: "같은 화면에서 경쟁하는 선택지가 얼마나 적은지 봅니다.",
  },
  {
    key: "visual_clarity",
    ko: "시각적 명확성",
    en: "Visual Clarity",
    tip: "실제 Screenshot에서 목표 요소가 주변 요소와 얼마나 잘 구분되는지 추정합니다.",
  },
  {
    key: "navigation_effort",
    ko: "이동 간편성",
    en: "Navigation Effort",
    tip: "목표까지 필요한 클릭, 반복 행동, 효과 없는 행동, 되돌아가기와 실패가 얼마나 적은지 봅니다.",
  },
];

// Running 화면에 "어떤 단계들을 거치는지" 맥락으로만 보여준다 — 어느 단계가
// 지금 진행 중인지는 backend가 progress event를 제공하지 않아 알 수 없다.
const STAGE_LABELS = ["페이지 관찰", "Task 생성", "경로 분석", "UX 측정"];

function Wordmark({ onClick }) {
  return (
    <button type="button" onClick={onClick} className={cx("flex items-center gap-2 rounded-sm", FOCUS)}>
      <svg width="20" height="20" viewBox="0 0 20 20" fill="none" aria-hidden="true">
        <path d="M2 10a8 8 0 1 1 16 0 8 8 0 0 1-16 0Z" stroke="#1c1917" strokeWidth="1.4" />
        <circle cx="10" cy="10" r="2.2" fill="#ea580c" />
      </svg>
      <span className="text-sm font-semibold tracking-tight text-stone-900">DETOUR</span>
    </button>
  );
}

// 분석 기록/Desktop-Mobile 토글/Quick-Standard/Runs 카운터/Pricing/Sign in/
// avatar 없음. "DETOUR" + "새 분석"만 남긴다.
function Nav({ onHome }) {
  return (
    <header className="border-b border-stone-200 bg-white">
      <div className="mx-auto flex max-w-5xl items-center justify-between px-6 py-4">
        <Wordmark onClick={onHome} />
        <button
          type="button"
          onClick={onHome}
          className={cx(
            "rounded-md border border-stone-300 px-3 py-1.5 text-sm font-medium text-stone-700 hover:border-stone-400 hover:text-stone-900",
            FOCUS
          )}
        >
          새 분석
        </button>
      </div>
    </header>
  );
}

function ScaleLegend() {
  return (
    <div className="flex items-center gap-2 text-[11px] text-stone-400">
      <span>0 어려움</span>
      <span className="h-px w-8 bg-stone-300" />
      <span>100 쉬움</span>
    </div>
  );
}

function UrlField({ value, onChange, onSubmit, disabled }) {
  return (
    <form
      onSubmit={(e) => {
        e.preventDefault();
        onSubmit();
      }}
      className="flex w-full flex-col gap-3 sm:flex-row"
    >
      <input
        type="text"
        value={value}
        onChange={(e) => onChange(e.target.value)}
        placeholder="분석할 웹사이트 URL을 입력하세요 (예: www.python.org)"
        autoComplete="off"
        disabled={disabled}
        className={cx(
          "w-full rounded-md border border-stone-300 bg-white px-4 py-3 text-sm text-stone-900 placeholder:text-stone-400 disabled:opacity-50",
          FOCUS
        )}
      />
      <button
        type="submit"
        disabled={disabled}
        className={cx(
          "shrink-0 rounded-md bg-stone-900 px-5 py-3 text-sm font-semibold text-white hover:bg-stone-800 disabled:opacity-50",
          FOCUS
        )}
      >
        분석 시작
      </button>
    </form>
  );
}

function ContextBar({ url, task }) {
  return (
    <div className="flex flex-col gap-1 border-b border-stone-200 pb-4">
      <span className="font-mono text-xs text-stone-400">{url}</span>
      {task && <span className="text-sm text-stone-600">{task}</span>}
    </div>
  );
}

// Backend 호출이 실패했을 때만 보여준다. stage는 어느 단계(Observer/Task
// Discovery/Path Executor/Step Friction Analyzer)에서 실패했는지, message는
// web_app.py가 만든 사용자용 문구다 — 프론트가 새 문구를 지어내지 않는다.
function ErrorBanner({ stage, message }) {
  return (
    <div className="rounded-md border border-orange-200 bg-orange-50 px-4 py-3 text-sm text-orange-800">
      {stage && <span className="font-medium">{stage} — </span>}
      {message}
    </div>
  );
}

// Fix: needsWork/40-cutoff 같은 검증되지 않은 threshold를 쓰지 않는다.
// score + reason만 그대로 보여준다. 5개 지표는 모두 같은 중립 색(stone)이다.
function MetricRow({ mkey, value }) {
  const m = METRICS.find((x) => x.key === mkey);
  const known = typeof value === "number";
  return (
    <div className="py-3">
      <div className="flex items-baseline justify-between gap-3">
        <div className="flex min-w-0 items-baseline gap-2">
          <span className="text-sm font-medium text-stone-900">{m.ko}</span>
          <span className="truncate font-mono text-[11px] text-stone-400">{m.en}</span>
        </div>
        <span className="font-mono text-sm tabular-nums text-stone-900">{known ? value : "—"}</span>
      </div>
      <div className="mt-2 h-1 w-full overflow-hidden rounded-full bg-stone-100">
        <div className="h-full rounded-full bg-stone-800" style={{ width: `${known ? value : 0}%` }} />
      </div>
      <p className="mt-1.5 text-xs leading-relaxed text-stone-400">{m.tip}</p>
    </div>
  );
}

// 실제 /screenshots/<path_run_id>/step_NNN.png를 그린다(src는 backend가 준
// steps_view[].screenshot_url을 그대로 씀). bounding_box가 있으면 실제 픽셀
// 좌표를 퍼센트로 환산해 target overlay를 그리고, 없거나 이미지 로드에
// 실패하면 임의 위치에 박스를 그리지 않고 명확한 placeholder만 보여준다.
function ScreenshotFrame({ src, alt, box }) {
  const [failed, setFailed] = useState(false);
  const showOverlay = box && !failed;

  return (
    <div className="overflow-hidden rounded-md border border-stone-300 bg-white">
      <div className="flex items-center gap-1.5 border-b border-stone-200 bg-stone-100 px-3 py-2">
        {[0, 1, 2].map((i) => (
          <span key={i} className="h-2 w-2 rounded-full bg-stone-300" />
        ))}
        <span className="ml-2 truncate font-mono text-[10px] text-stone-500">{alt}</span>
      </div>

      <div className="relative w-full bg-stone-50" style={{ aspectRatio: `${VIEWPORT_WIDTH} / ${VIEWPORT_HEIGHT}` }}>
        {src && !failed ? (
          <img src={src} alt={alt} className="h-full w-full object-contain" onError={() => setFailed(true)} />
        ) : (
          <div className="flex h-full w-full flex-col items-center justify-center gap-1 px-6 text-center">
            <p className="text-sm text-stone-400">스크린숏을 표시할 수 없습니다</p>
            {src && <p className="break-all font-mono text-[10px] text-stone-300">{src}</p>}
          </div>
        )}

        {showOverlay && (
          <div
            className="pointer-events-none absolute rounded-[3px] ring-2 ring-orange-600"
            style={{
              left: `${(box.x / VIEWPORT_WIDTH) * 100}%`,
              top: `${(box.y / VIEWPORT_HEIGHT) * 100}%`,
              width: `${(box.width / VIEWPORT_WIDTH) * 100}%`,
              height: `${(box.height / VIEWPORT_HEIGHT) * 100}%`,
            }}
            aria-hidden="true"
          />
        )}
      </div>
    </div>
  );
}

// candidate.chosen 같은 없는 필드를 만들지 않고, 실제 target.element_id와
// candidate.element_id를 비교해서 "선택됨"을 계산한다.
function GoalCandidates({ candidates, target }) {
  const [open, setOpen] = useState(false);
  if (!candidates || candidates.length === 0) return null;
  return (
    <div className="border-t border-stone-200 pt-3">
      <button
        type="button"
        onClick={() => setOpen((v) => !v)}
        aria-expanded={open}
        className={cx("text-xs font-medium text-stone-500 hover:text-stone-800", FOCUS)}
      >
        왜 이 목표 요소를 선택했나요? {open ? "▲" : "▼"}
      </button>
      {open && (
        <div className="mt-3 space-y-3">
          <ul className="space-y-2 border-l-2 border-stone-200 pl-3">
            {candidates.map((c) => {
              const chosen = target && c.element_id === target.element_id;
              return (
                <li key={c.element_id} className="text-xs leading-relaxed">
                  <span className={cx("font-medium", chosen ? "text-stone-900" : "text-stone-500")}>
                    {c.text}
                    {chosen && <span className="ml-1.5 font-mono text-[10px] text-orange-700">선택됨</span>}
                  </span>
                  <span className="text-stone-500"> — {c.reason}</span>
                </li>
              );
            })}
          </ul>
          {target?.selection_reason && (
            <p className="text-xs leading-relaxed text-stone-500">
              <span className="font-medium text-stone-700">선정 이유 — </span>
              {target.selection_reason}
            </p>
          )}
        </div>
      )}
    </div>
  );
}

function LandingView({ url, setUrl, onAnalyze, error, busy }) {
  return (
    <main className="mx-auto flex max-w-2xl flex-1 flex-col justify-center gap-8 px-6 py-24">
      <div className="space-y-3">
        <h1 className="text-2xl font-semibold tracking-tight text-stone-900">
          사람이 원하는 행동을, 이 사이트는 얼마나 쉽게 시켜주나요?
        </h1>
        <p className="text-sm leading-relaxed text-stone-500">
          URL을 입력하면 이 사이트에서 사람들이 할 만한 Task를 찾고, 그 Task를 실제로 수행하면서 화면 증거를 바탕으로
          얼마나 쉬운지 측정합니다.
        </p>
      </div>
      {error && <ErrorBanner stage={error.stage} message={error.message} />}
      <UrlField value={url} onChange={setUrl} onSubmit={onAnalyze} disabled={busy} />
      <ScaleLegend />
    </main>
  );
}

// backend가 진행률을 제공하지 않으므로, 정확한 단계 진행을 흉내 내는 가짜
// timer는 쓰지 않는다. "분석 중..."이라는 non-deterministic 상태와, 거치는
// 단계 이름을 맥락으로만 보여준다. elapsedSec은 실제 경과 시간(초)이며
// 단계별 진행률을 의미하지 않는다.
function RunningView({ url, elapsedSec }) {
  return (
    <main className="mx-auto flex max-w-2xl flex-1 flex-col justify-center gap-6 px-6 py-24">
      <ContextBar url={url} />
      <div className="flex items-center gap-3">
        <span className="h-2 w-2 animate-pulse rounded-full bg-orange-600" aria-hidden="true" />
        <p className="text-sm text-stone-600">분석 중입니다…</p>
      </div>
      <p className="text-xs leading-relaxed text-stone-400">
        {STAGE_LABELS.join(" · ")} 순서로 진행됩니다. 사이트와 Task에 따라 걸리는 시간이 달라질 수 있습니다.
      </p>
      <p className="font-mono text-xs text-stone-400">경과 시간 {elapsedSec}s</p>
    </main>
  );
}

function TasksView({ url, tasks, onSelect, error }) {
  return (
    <main className="mx-auto flex max-w-2xl flex-1 flex-col gap-6 px-6 py-16">
      <ContextBar url={url} />
      <div className="space-y-2">
        <h2 className="text-lg font-semibold text-stone-900">어떤 Task를 확인해볼까요?</h2>
        <p className="text-sm text-stone-500">이 페이지에서 사람들이 할 만한 행동을 찾았습니다. 하나를 선택하세요.</p>
      </div>
      {error && <ErrorBanner stage={error.stage} message={error.message} />}
      <ul className="space-y-2">
        {tasks.map((t) => (
          <li key={t.task_id}>
            <button
              type="button"
              onClick={() => onSelect(t)}
              className={cx(
                "w-full rounded-md border border-stone-300 bg-white px-4 py-3 text-left hover:border-stone-400",
                FOCUS
              )}
            >
              <span className="block text-sm font-medium text-stone-900">{t.task}</span>
              {t.rationale && <span className="mt-1 block text-xs leading-relaxed text-stone-500">{t.rationale}</span>}
            </button>
          </li>
        ))}
      </ul>
    </main>
  );
}

// result = { pathRunId, siteLabel, startUrl, friction, stepsView } — 전부
// POST /api/run-task 응답을 그대로 옮긴 것이다. 여기서 점수나 "잘된 점/
// 방해되는 점" 같은 해석을 새로 만들지 않는다 — friction.summary처럼
// backend가 명시적으로 준 문장만 그대로 보여준다.
function ResultView({ result }) {
  const { friction, stepsView, startUrl } = result;
  const overall = friction.overall;
  const finalStep = stepsView[stepsView.length - 1];
  const pageLabels = stepsView.map((s) => s.title || s.url);

  return (
    <main className="mx-auto flex max-w-3xl flex-1 flex-col gap-8 px-6 py-12">
      <ContextBar url={startUrl} task={friction.task} />
      <p className="font-mono text-xs text-stone-400">{pageLabels.join("  →  ")}</p>

      {/* Task + Primary Target 중심 Hero */}
      <section className="space-y-4 border-b border-stone-200 pb-8">
        <div>
          <p className="text-xs text-stone-400">Task</p>
          <p className="text-base text-stone-900">{friction.task}</p>
        </div>
        {finalStep?.target && (
          <div>
            <p className="text-xs text-stone-400">Primary Target</p>
            <p className="text-xl font-semibold text-orange-700">{finalStep.target.text}</p>
          </div>
        )}

        {/* overall.estimated_ux_ease / estimated_ux_friction을 그대로
            렌더링만 한다 — 프론트에서 재계산하지 않는다. */}
        {overall.analysis_complete ? (
          <div className="flex gap-8">
            <div>
              <p className="text-xs text-stone-500">예상 UX 용이성</p>
              <p className="font-mono text-3xl font-semibold text-stone-900">
                {overall.estimated_ux_ease}
                <span className="text-base font-normal text-stone-400">/100</span>
              </p>
            </div>
            <div>
              <p className="text-xs text-stone-500">예상 UX 마찰</p>
              <p className="font-mono text-3xl font-semibold text-stone-900">
                {overall.estimated_ux_friction}
                <span className="text-base font-normal text-stone-400">/100</span>
              </p>
            </div>
          </div>
        ) : (
          <div className="rounded-md border border-orange-200 bg-orange-50 px-4 py-3 text-sm text-orange-800">
            일부 지표를 계산하지 못해 종합 점수를 표시할 수 없습니다. (미계산: {overall.missing_metrics.join(", ")})
          </div>
        )}

        <ScaleLegend />
        <GoalCandidates candidates={finalStep?.goal_candidates} target={finalStep?.target} />
      </section>

      {/* Screenshot + Metrics 2-column. 점수는 Task 전체 기준(overall)이고
          스크린숏은 최종 도달 화면이라, 서로 다른 범위라는 걸 라벨로 밝힌다. */}
      <section className="grid gap-8 sm:grid-cols-2">
        <div className="space-y-2">
          <p className="text-xs text-stone-400">최종 도달 화면 · Step {finalStep?.step_no}</p>
          {finalStep && (
            <ScreenshotFrame
              src={finalStep.screenshot_url}
              alt={`Step ${finalStep.step_no} — ${finalStep.title}`}
              box={finalStep.target_bounding_box}
            />
          )}
        </div>
        <div>
          <p className="text-xs text-stone-400">Task 전체 UX 지표</p>
          <div className="divide-y divide-stone-100">
            {METRICS.map((m) => (
              <MetricRow key={m.key} mkey={m.key} value={overall[m.key]} />
            ))}
          </div>
        </div>
      </section>

      <p className="border-t border-stone-200 pt-4 text-xs leading-relaxed text-stone-400">
        {friction.summary} · 이 점수는 검증되지 않은 휴리스틱({friction.scoring_version})입니다. 사람 대상 실험으로
        보정되지 않았습니다.
      </p>
    </main>
  );
}

export default function App() {
  const [step, setStep] = useState("landing");
  const [url, setUrl] = useState("");
  const [elapsedSec, setElapsedSec] = useState(0);
  const [error, setError] = useState(null);
  const [analysis, setAnalysis] = useState(null); // {runId, page, taskCandidates}
  const [result, setResult] = useState(null); // {pathRunId, siteLabel, startUrl, friction, stepsView}

  // 화면을 떠난 뒤(예: "새 분석" 클릭) 도착하는 오래된 응답이 상태를
  // 덮어쓰지 않도록 막는 간단한 요청 세대 카운터.
  const requestIdRef = useRef(0);

  useEffect(() => {
    if (step !== "running") {
      setElapsedSec(0);
      return;
    }
    const clock = setInterval(() => setElapsedSec((s) => s + 1), 1000);
    return () => clearInterval(clock);
  }, [step]);

  async function goAnalyze() {
    const normalized = normalizeUrl(url);
    if (!normalized) return;
    const myRequestId = ++requestIdRef.current;
    setError(null);
    setStep("running");
    try {
      const data = await analyzeUrl(normalized);
      if (requestIdRef.current !== myRequestId) return;
      setAnalysis({ runId: data.run_id, page: data.page, taskCandidates: data.task_candidates || [] });
      setStep("tasks");
    } catch (e) {
      if (requestIdRef.current !== myRequestId) return;
      const apiErr = e instanceof ApiError ? e : new ApiError(e.message);
      setError({ stage: apiErr.stage, message: apiErr.message });
      setStep("landing");
    }
  }

  async function goRunTask(task) {
    const myRequestId = ++requestIdRef.current;
    setError(null);
    setStep("running");
    try {
      const data = await runTask(analysis.runId, task.task_id);
      if (requestIdRef.current !== myRequestId) return;
      setResult({
        pathRunId: data.path_run_id,
        siteLabel: data.site_label,
        startUrl: data.start_url,
        friction: data.friction,
        stepsView: data.steps_view || [],
      });
      setStep("result");
    } catch (e) {
      if (requestIdRef.current !== myRequestId) return;
      const apiErr = e instanceof ApiError ? e : new ApiError(e.message);
      setError({ stage: apiErr.stage, message: apiErr.message });
      setStep("tasks");
    }
  }

  function goHome() {
    requestIdRef.current += 1; // 진행 중이던 응답은 전부 무시한다.
    setError(null);
    setAnalysis(null);
    setResult(null);
    setUrl("");
    setStep("landing");
  }

  const runningUrl = analysis?.page?.url || normalizeUrl(url) || url;

  return (
    <div className="flex min-h-screen flex-col bg-stone-50 text-stone-900">
      <Nav onHome={goHome} />

      {step === "landing" && (
        <LandingView url={url} setUrl={setUrl} onAnalyze={goAnalyze} error={error} busy={false} />
      )}
      {step === "running" && <RunningView url={runningUrl} elapsedSec={elapsedSec} />}
      {step === "tasks" && analysis && (
        <TasksView url={analysis.page.url} tasks={analysis.taskCandidates} onSelect={goRunTask} error={error} />
      )}
      {step === "result" && result && <ResultView result={result} />}
    </div>
  );
}
