const features = [
  {
    icon: "◎",
    title: "상황을 이해하는 AI",
    description:
      "지금 무엇이 막혀 있는지 파악하고 목표와 제약 조건을 함께 고려해 답을 찾아요.",
  },
  {
    icon: "⤳",
    title: "더 나은 우회로 제안",
    description:
      "한 가지 답에 머물지 않고 여러 경로를 비교해 가장 빠르고 확실한 길을 추천해요.",
  },
  {
    icon: "⚡",
    title: "실시간 응답",
    description:
      "질문하는 순간 바로 답해요. 기다림 없이 다음 단계로 넘어갈 수 있어요.",
  },
];

const steps = [
  { step: "01", title: "질문하기", description: "고민이나 목표를 자유롭게 입력해요." },
  { step: "02", title: "경로 분석", description: "AI가 가능한 선택지를 분석하고 비교해요." },
  { step: "03", title: "앞으로 나아가기", description: "추천된 길을 따라 바로 실행해요." },
];

const examplePrompts = ["오늘 할 일 우선순위 정하기", "막힌 코드 해결 방법", "새 프로젝트 아이디어"];

export default function Home() {
  return (
    <div className="relative flex flex-1 flex-col overflow-hidden bg-[#07070b] text-zinc-100">
      {/* 배경 글로우 */}
      <div className="pointer-events-none absolute inset-0">
        <div className="absolute left-1/2 top-[-10%] h-[600px] w-[900px] -translate-x-1/2 rounded-full bg-gradient-to-r from-violet-600/30 via-fuchsia-500/20 to-sky-500/30 blur-[120px]" />
        <div className="absolute inset-0 bg-[linear-gradient(to_right,rgba(255,255,255,0.04)_1px,transparent_1px),linear-gradient(to_bottom,rgba(255,255,255,0.04)_1px,transparent_1px)] bg-[size:64px_64px] [mask-image:radial-gradient(ellipse_at_top,black_30%,transparent_75%)]" />
      </div>

      {/* 상단 내비게이션 */}
      <header className="relative z-10 mx-auto flex w-full max-w-6xl items-center justify-between px-6 py-5">
        <a href="#" className="flex items-center gap-2 text-lg font-semibold tracking-tight">
          <span className="flex h-8 w-8 items-center justify-center rounded-lg bg-gradient-to-br from-violet-500 to-sky-500 text-sm font-bold">
            D
          </span>
          Detour AI
        </a>
        <nav className="hidden items-center gap-8 text-sm text-zinc-400 md:flex">
          <a href="#features" className="transition-colors hover:text-white">기능</a>
          <a href="#how" className="transition-colors hover:text-white">사용 방법</a>
          <a href="#start" className="transition-colors hover:text-white">시작하기</a>
        </nav>
        <a
          href="#start"
          className="rounded-full bg-white px-4 py-2 text-sm font-medium text-black transition-colors hover:bg-zinc-200"
        >
          무료로 시작
        </a>
      </header>

      <main className="relative z-10 mx-auto flex w-full max-w-6xl flex-1 flex-col items-center px-6">
        {/* 히어로 */}
        <section className="flex flex-col items-center pt-20 pb-24 text-center sm:pt-28">
          <span className="mb-6 inline-flex items-center gap-2 rounded-full border border-white/10 bg-white/5 px-4 py-1.5 text-xs text-zinc-300 backdrop-blur">
            <span className="h-1.5 w-1.5 rounded-full bg-emerald-400" />
            새로운 AI 어시스턴트, Detour AI
          </span>
          <h1 className="max-w-3xl text-4xl font-bold leading-tight tracking-tight sm:text-6xl sm:leading-[1.1]">
            막힌 길 앞에서,
            <br />
            <span className="bg-gradient-to-r from-violet-400 via-fuchsia-400 to-sky-400 bg-clip-text text-transparent">
              더 나은 길을 찾아드려요
            </span>
          </h1>
          <p className="mt-6 max-w-xl text-base leading-7 text-zinc-400 sm:text-lg">
            A smarter way to move forward. Detour AI가 상황을 이해하고
            가장 빠른 우회로를 제안해요.
          </p>

          {/* 프롬프트 입력창 */}
          <div id="start" className="mt-10 w-full max-w-2xl">
            <div className="rounded-2xl border border-white/10 bg-white/[0.04] p-2 shadow-2xl shadow-violet-500/10 backdrop-blur">
              <div className="flex items-center gap-2">
                <input
                  type="text"
                  placeholder="무엇이든 물어보세요..."
                  className="flex-1 bg-transparent px-4 py-3 text-base text-white placeholder:text-zinc-500 focus:outline-none"
                />
                <button
                  type="button"
                  className="rounded-xl bg-gradient-to-r from-violet-500 to-sky-500 px-5 py-3 text-sm font-semibold text-white transition-opacity hover:opacity-90"
                >
                  보내기 →
                </button>
              </div>
            </div>
            <div className="mt-4 flex flex-wrap justify-center gap-2">
              {examplePrompts.map((prompt) => (
                <span
                  key={prompt}
                  className="rounded-full border border-white/10 bg-white/[0.03] px-3 py-1.5 text-xs text-zinc-400"
                >
                  {prompt}
                </span>
              ))}
            </div>
          </div>
        </section>

        {/* 기능 */}
        <section id="features" className="w-full pb-24">
          <h2 className="mb-10 text-center text-2xl font-semibold tracking-tight sm:text-3xl">
            Detour AI가 하는 일
          </h2>
          <div className="grid gap-4 md:grid-cols-3">
            {features.map((feature) => (
              <div
                key={feature.title}
                className="rounded-2xl border border-white/10 bg-white/[0.03] p-6 transition-colors hover:border-violet-400/40 hover:bg-white/[0.05]"
              >
                <div className="mb-4 flex h-10 w-10 items-center justify-center rounded-xl bg-gradient-to-br from-violet-500/20 to-sky-500/20 text-lg text-violet-300">
                  {feature.icon}
                </div>
                <h3 className="mb-2 font-semibold">{feature.title}</h3>
                <p className="text-sm leading-6 text-zinc-400">{feature.description}</p>
              </div>
            ))}
          </div>
        </section>

        {/* 사용 방법 */}
        <section id="how" className="w-full pb-28">
          <h2 className="mb-10 text-center text-2xl font-semibold tracking-tight sm:text-3xl">
            3단계면 충분해요
          </h2>
          <div className="grid gap-4 md:grid-cols-3">
            {steps.map((item) => (
              <div key={item.step} className="rounded-2xl border border-white/10 p-6">
                <span className="font-mono text-sm text-violet-400">{item.step}</span>
                <h3 className="mt-3 mb-2 font-semibold">{item.title}</h3>
                <p className="text-sm leading-6 text-zinc-400">{item.description}</p>
              </div>
            ))}
          </div>
        </section>
      </main>

      <footer className="relative z-10 border-t border-white/10">
        <div className="mx-auto flex w-full max-w-6xl flex-col items-center justify-between gap-2 px-6 py-6 text-xs text-zinc-500 sm:flex-row">
          <span>© 2026 Detour AI. All rights reserved.</span>
          <span>A smarter way to move forward.</span>
        </div>
      </footer>
    </div>
  );
}
