import UrlForm from "./url-form";

const steps = [
  {
    number: "01",
    title: "페이지 관찰",
    description: "URL을 입력하면 AI가 실제 페이지를 관찰합니다.",
  },
  {
    number: "02",
    title: "Task 발견",
    description: "사람들이 이 페이지에서 수행할 만한 행동(Task) 후보를 찾아냅니다.",
  },
  {
    number: "03",
    title: "실제 경로 실행",
    description: "후보 중 하나를 선택하면 실제 브라우저에서 그 행동을 직접 수행해봅니다.",
  },
  {
    number: "04",
    title: "UX 마찰 분석",
    description:
      "수행 과정의 각 단계를 실제 화면 증거와 함께 분석해 목표를 찾고, 이해하고, 이동하는 과정이 얼마나 쉬운지 살펴봅니다.",
  },
];

const metrics = [
  {
    name: "찾기 쉬움",
    key: "Target Findability",
    description:
      "목표 요소의 화면 노출 여부, 위치, 크기와 주변 선택 경쟁을 바탕으로 얼마나 발견하기 쉬운지 추정합니다.",
  },
  {
    name: "의미 명확성",
    key: "Label Clarity",
    description: "요소의 이름만 보고 Task와의 관계를 얼마나 쉽게 이해할 수 있는지 봅니다.",
  },
  {
    name: "선택 집중도",
    key: "Choice Clarity",
    description: "같은 화면에서 경쟁하는 선택지가 얼마나 적은지 봅니다.",
  },
  {
    name: "시각적 명확성",
    key: "Visual Clarity",
    description:
      "실제 Screenshot에서 목표 요소가 주변 요소와 얼마나 잘 구분되는지 추정합니다.",
  },
  {
    name: "이동 간편성",
    key: "Navigation Effort",
    description:
      "목표까지 필요한 클릭, 반복 행동, 효과 없는 행동, 되돌아가기와 실패가 얼마나 적은지 봅니다.",
  },
];

export default function Home() {
  return (
    <div className="flex flex-1 flex-col bg-stone-50 text-stone-900">
      <header className="border-b border-stone-200">
        <nav className="mx-auto flex w-full max-w-5xl items-center justify-between px-6 py-4">
          <a
            href="#"
            className="rounded-md font-mono text-sm font-semibold tracking-widest focus:outline-none focus-visible:ring-2 focus-visible:ring-orange-600"
          >
            DETOUR
          </a>
          <a
            href="#analyze"
            className="rounded-md border border-stone-300 px-3 py-1.5 text-sm text-stone-700 focus:outline-none focus-visible:ring-2 focus-visible:ring-orange-600"
          >
            새 분석
          </a>
        </nav>
      </header>

      <main className="mx-auto w-full max-w-2xl flex-1 px-6">
        {/* Hero + URL 입력 */}
        <section id="analyze" className="py-20 sm:py-24">
          <h1 className="text-2xl font-semibold tracking-tight">
            웹사이트에서 사용자가
            <br />
            길을 찾는 과정을 직접 관찰합니다.
          </h1>
          <p className="mt-4 text-sm leading-relaxed text-stone-500">
            DetourAI는 실제 브라우저에서 사용자의 Task를 수행해보고, 각 단계에서
            무엇이 쉬웠고 무엇이 방해가 되었는지 화면 근거와 함께 분석합니다.
          </p>
          <div className="mt-8">
            <UrlForm />
            <p className="mt-2 text-xs text-stone-400">
              분석할 페이지의 URL을 입력하세요.
            </p>
          </div>
        </section>

        {/* 작동 방식 */}
        <section className="border-t border-stone-200 py-16">
          <h2 className="font-mono text-xs tracking-widest text-stone-400">HOW IT WORKS</h2>
          <p className="mt-2 text-lg font-semibold">어떻게 작동하나요?</p>
          <ol className="mt-8 divide-y divide-stone-200 border-y border-stone-200">
            {steps.map((step) => (
              <li key={step.number} className="flex gap-6 py-5">
                <span className="font-mono text-sm text-stone-400">{step.number}</span>
                <div>
                  <h3 className="text-sm font-semibold">{step.title}</h3>
                  <p className="mt-1 text-sm leading-relaxed text-stone-500">
                    {step.description}
                  </p>
                </div>
              </li>
            ))}
          </ol>
        </section>

        {/* 분석 결과에서 확인할 수 있는 것 */}
        <section className="border-t border-stone-200 py-16">
          <h2 className="font-mono text-xs tracking-widest text-stone-400">EVIDENCE</h2>
          <p className="mt-2 text-lg font-semibold">실제 화면을 근거로 확인하세요.</p>
          <p className="mt-4 text-sm leading-relaxed text-stone-500">
            결과 화면에서는 브라우저가 거쳐 간 각 단계의 실제 Screenshot과 함께, 그
            화면에서 목표 요소가 어디에 있었는지와 단계별 분석 근거를 볼 수 있습니다.
            종합 점수는 <span className="text-stone-900">예상 UX 용이성</span>으로
            표시되며, 높을수록 Task를 수행하기 쉽다는 뜻입니다.
          </p>

          <dl className="mt-8 divide-y divide-stone-200 rounded-md border border-stone-200 bg-white">
            {metrics.map((metric) => (
              <div key={metric.key} className="px-5 py-4">
                <dt className="flex flex-wrap items-baseline gap-x-2">
                  <span className="text-sm font-semibold">{metric.name}</span>
                  <span className="font-mono text-xs text-stone-400">{metric.key}</span>
                </dt>
                <dd className="mt-1 text-sm leading-relaxed text-stone-500">
                  {metric.description}
                </dd>
              </div>
            ))}
          </dl>

          <p className="mt-4 text-xs leading-relaxed text-stone-400">
            현재 점수는 <span className="font-mono">heuristic_v0.1</span> 기준의
            추정치이며, 사람 대상 실험으로 검증된 점수가 아닙니다. 각 점수와 함께
            제공되는 이유를 중심으로 확인해 주세요.
          </p>
        </section>
      </main>

      <footer className="border-t border-stone-200">
        <div className="mx-auto w-full max-w-5xl px-6 py-6 font-mono text-xs text-stone-400">
          DETOUR
        </div>
      </footer>
    </div>
  );
}
