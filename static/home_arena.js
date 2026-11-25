/* 메인 히어로: 사람 vs AI 졸라맨 대결(D-085) + 머리 문구 바꾸기.
   - Canvas 2D만 쓴다(외부 라이브러리·API·서버 호출 없음). 시간 기반(프레임 수와 무관), 화면 밖·백그라운드 탭·멈춤에서는 그리지 않는다.
   - 전투는 '교환(패턴)' 단위의 상태 머신이다. 교환마다 공격자·방어자의 구간(자세·이동·높이·회전·상태)이 같은 길이로 짜여 있고,
     칼 맞부딪침은 두 칼이 실제로 가장 가까운 점에서 터진다. 교환 사이에는 거리를 맞추는 이동(APPROACH)과 대치(IDLE)가 들어간다.
   - 승패를 보여 주지 않는다(누구도 쓰러지지 않는다). 소리 없음. 화면 흔들림·강한 번쩍임 없음.
   - 시험용: 주소에 ?arena_seed=숫자 또는 data-seed가 있으면 같은 순서로 재현된다. window.DetourArena로 상태를 읽을 수 있다. */
(function () {
  "use strict";

  var reduce = window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;

  /* ── 머리 문구(4~6초마다, 첫 문구 고정, 같은 문구 연속 없음). 문구는 모두 같은 칸에 겹쳐 있어 길이가 달라도 주변이 움직이지 않는다 ── */
  function Rotator(root) {
    var items = Array.prototype.slice.call(root.querySelectorAll("[data-phrase]"));
    var cur = 0, timer = null, paused = false, order = [], self = this;
    function shuffle(rng) {
      order = items.map(function (_, i) { return i; }).filter(function (i) { return i !== cur; });
      for (var i = order.length - 1; i > 0; i--) { var j = Math.floor(rng() * (i + 1)); var t = order[i]; order[i] = order[j]; order[j] = t; }
    }
    function show(i) {
      items[cur].classList.remove("is-on"); items[cur].classList.add("is-off");
      var prev = items[cur];
      setTimeout(function () { prev.classList.remove("is-off"); }, 520);
      cur = i; items[cur].classList.add("is-on");
    }
    function next() {
      if (!order.length) shuffle(Math.random);
      show(order.shift());
    }
    function schedule() {
      clearTimeout(timer);
      if (paused || document.hidden || items.length < 2) return;
      timer = setTimeout(function () { next(); schedule(); }, 4400 + Math.random() * 1200);
    }
    this.pause = function (p) { paused = p; schedule(); };
    document.addEventListener("visibilitychange", schedule);
    if (!reduce) schedule();
    self.items = items;
  }

  /* ── 난수(시드 고정 가능) ── */
  function mulberry(a) { return function () { a |= 0; a = a + 0x6D2B79F5 | 0; var t = Math.imul(a ^ a >>> 15, 1 | a); t = t + Math.imul(t ^ t >>> 7, 61 | t) ^ t; return ((t ^ t >>> 14) >>> 0) / 4294967296; }; }

  /* ── 세계 좌표(논리 단위). 바닥 y=FY, 무대 x는 [X0, X1] ── */
  var W = 800, H = 470, FY = 432, X0 = 60, X1 = 740;
  var THIGH = 46, SHIN = 48, TORSO = 64, UPPER = 31, FORE = 30, BLADE = 112;
  var D2R = Math.PI / 180;

  /* 자세: 모든 각도는 '아래쪽 0°, 앞(상대 쪽) +' 기준의 절대각. sab만 '위쪽 0°, 앞 +' 기준 */
  var P = {
    guard:      { lean: 8,  fT: 20, fS: -2, bT: -24, bS: -14, fU: 40,  fF: 96,  bU: -22, bF: -62, sab: 38 },
    crouch:     { lean: 22, fT: 70, fS: -12, bT: 10, bS: -70, fU: 46,  fF: 100, bU: -12, bF: -42, sab: 56 },
    jumpRaise:  { lean: 4,  fT: 62, fS: -20, bT: -8, bS: -58, fU: 165, fF: 176, bU: -40, bF: -82, sab: -24 },
    slashDown:  { lean: 20, fT: 40, fS: 0,  bT: -20, bS: -35, fU: 82,  fF: 102, bU: -40, bF: -80, sab: 128 },
    recoil:     { lean: -14, fT: 30, fS: 10, bT: -30, bS: -20, fU: 72, fF: 122, bU: -62, bF: -102, sab: 18 },
    land:       { lean: 16, fT: 55, fS: -20, bT: -20, bS: -55, fU: 52, fF: 92, bU: -30, bF: -62, sab: 62 },
    blockHigh:  { lean: 2,  fT: 22, fS: -4, bT: -24, bS: -14, fU: 132, fF: 162, bU: -20, bF: -50, sab: 84 },
    brace:      { lean: -4, fT: 28, fS: -8, bT: -32, bS: -20, fU: 126, fF: 158, bU: -24, bF: -56, sab: 80 },
    dashPrep:   { lean: 26, fT: 52, fS: -10, bT: -32, bS: -30, fU: 18, fF: 30,  bU: -40, bF: -80, sab: -118 },
    thrust:     { lean: 22, fT: 55, fS: 5,  bT: -45, bS: -30, fU: 88,  fF: 92,  bU: -62, bF: -92, sab: 92 },
    blockMid:   { lean: 4,  fT: 24, fS: -4, bT: -26, bS: -12, fU: 55,  fF: 100, bU: -20, bF: -50, sab: 8 },
    jumpBack:   { lean: -10, fT: 50, fS: -30, bT: 20, bS: -40, fU: 60, fF: 112, bU: -62, bF: -102, sab: 30 },
    windSide:   { lean: 0,  fT: 20, fS: -6, bT: -26, bS: -14, fU: -30, fF: 22, bU: 40, bF: 82, sab: -96 },
    slashSide:  { lean: 18, fT: 45, fS: 0,  bT: -30, bS: -28, fU: 92,  fF: 98,  bU: -50, bF: -80, sab: 104 },
    sideEnd:    { lean: 24, fT: 50, fS: 4,  bT: -34, bS: -30, fU: 100, fF: 106, bU: -50, bF: -90, sab: 122 },
    tuck:       { lean: 20, fT: 96, fS: -40, bT: 70, bS: -70, fU: 80, fF: 140, bU: -60, bF: -20, sab: 62 },
    slashUp:    { lean: 14, fT: 40, fS: 0,  bT: -30, bS: -35, fU: 122, fF: 152, bU: -40, bF: -80, sab: 40 },
    readyHigh:  { lean: 4,  fT: 22, fS: -4, bT: -24, bS: -14, fU: 160, fF: 176, bU: -30, bF: -60, sab: -26 },
    run1:       { lean: 18, fT: 55, fS: 20, bT: -45, bS: -95, fU: 50, fF: 95,  bU: -50, bF: -20, sab: 70 },
    run2:       { lean: 18, fT: -30, fS: -90, bT: 45, bS: 10, fU: 36, fF: 80,  bU: 30, bF: 62, sab: 60 },
    bind:       { lean: 16, fT: 40, fS: 0,  bT: -35, bS: -30, fU: 76,  fF: 100, bU: -30, bF: -50, sab: 30 },
    push:       { lean: 22, fT: 48, fS: 4,  bT: -40, bS: -30, fU: 80,  fF: 98,  bU: -30, bF: -50, sab: 27 },
    walkA:      { lean: 7,  fT: 25, fS: 0,  bT: -18, bS: -18, fU: 42,  fF: 96,  bU: -22, bF: -62, sab: 38 },
    walkB:      { lean: 7,  fT: -5, fS: -15, bT: 12, bS: 6,   fU: 38,  fF: 94,  bU: -18, bF: -58, sab: 40 },
    lowDash:    { lean: 40, fT: 75, fS: 10, bT: -55, bS: -40, fU: 82, fF: 86,  bU: -70, bF: -100, sab: 100 }
  };
  var KEYS = ["lean", "fT", "fS", "bT", "bS", "fU", "fF", "bU", "bF", "sab"];

  /* 사람은 부드럽게(사인 곡선), AI는 짧고 정확하게(빨리 닿고 멈춤) */
  var EASE = {
    h: { lin: function (t) { return t; }, out: function (t) { return 1 - Math.pow(1 - t, 3); }, "in": function (t) { return t * t * t; },
         io: function (t) { return t < .5 ? 4 * t * t * t : 1 - Math.pow(-2 * t + 2, 3) / 2; } },
    a: { lin: function (t) { return t; }, out: function (t) { return t >= 1 ? 1 : 1 - Math.pow(2, -9 * t); }, "in": function (t) { return t * t * t * t; },
         io: function (t) { return t < .5 ? 8 * t * t * t * t : 1 - Math.pow(-2 * t + 2, 4) / 2; } }
  };
  var AIR_EASE = { out: function (t) { return Math.sin(t * Math.PI / 2); }, "in": function (t) { return 1 - Math.cos(t * Math.PI / 2); },
                   io: function (t) { return Math.sin(t * Math.PI); }, lin: function (t) { return t; } };

  /* ── 교환(전투 패턴) ──
     구간: d 길이(ms), p 자세, x 앞(상대 쪽)으로 움직일 거리, y 이 구간 끝의 높이(없으면 그대로), ye 높이 곡선, r 회전(도),
     s 상태 이름, tr 칼 궤적, c 이 구간 끝에서 칼 맞부딪침, fx 'lines' 빠른 이동 선, e 자세 곡선.
     두 쪽 구간 길이의 합은 같아야 한다(아래 check로 확인). who: 공격자로 어울리는 쪽('h' 사람, 'a' AI, 없으면 둘 다) */
  function S(d, p, o) { var s = { d: d, p: p }; for (var k in o) s[k] = o[k]; return s; }
  var PATTERNS = [
    { id: "A", name: "공중 내려치기", gap: 300,
      atk: [S(260, "guard", { s: "IDLE" }), S(180, "crouch", { s: "JUMP" }), S(330, "jumpRaise", { x: 70, y: 120, ye: "out", s: "JUMP" }),
            S(170, "slashDown", { x: 20, y: 70, ye: "in", s: "ATTACK", tr: 1, c: 1 }), S(220, "recoil", { x: -60, y: 0, ye: "in", s: "CLASH" }),
            S(200, "land", { s: "LAND" }), S(300, "guard", { s: "RECOVER" })],
      def: [S(440, "guard", { s: "IDLE" }), S(330, "blockHigh", { s: "BLOCK" }), S(170, "brace", { x: -5, s: "BLOCK", c: 1 }),
            S(220, "recoil", { x: -45, s: "CLASH" }), S(200, "land", { s: "RECOVER" }), S(300, "guard", { s: "RECOVER" })] },
    { id: "B", name: "돌진과 회피", gap: 330, who: "a",
      atk: [S(200, "guard", { s: "IDLE" }), S(120, "dashPrep", { x: -10, s: "APPROACH" }), S(240, "thrust", { x: 190, s: "DASH", tr: 1, fx: "lines", e: "out" }),
            S(200, "thrust", { s: "ATTACK" }), S(180, "blockMid", { s: "BLOCK", c: 1 }), S(220, "recoil", { x: -50, s: "CLASH" }), S(300, "guard", { s: "RECOVER" })],
      def: [S(320, "guard", { s: "IDLE" }), S(240, "jumpBack", { x: -110, y: 60, ye: "out", s: "DODGE" }), S(200, "land", { x: -20, y: 0, ye: "in", s: "LAND" }),
            S(180, "slashSide", { x: 60, s: "COUNTER", tr: 1, c: 1, adj: { sab: -20 } }), S(220, "recoil", { x: -40, s: "CLASH" }), S(300, "guard", { s: "RECOVER" })] },
    { id: "C", name: "공중 대결", gap: 320, both: true,
      atk: [S(220, "guard", { s: "IDLE" }), S(160, "crouch", { s: "JUMP" }), S(300, "jumpRaise", { x: 50, y: 130, ye: "out", s: "JUMP" }),
            S(150, "slashSide", { x: 15, y: 136, ye: "lin", s: "ATTACK", tr: 1, c: 1 }), S(320, "tuck", { x: -90, y: 0, ye: "in", r: -360, s: "CLASH" }),
            S(200, "land", { s: "LAND" }), S(280, "guard", { s: "RECOVER" })] },
    { id: "D", name: "연속 공격", gap: 250,
      atk: [S(200, "guard", { s: "IDLE" }), S(180, "slashSide", { x: 40, s: "COMBO", tr: 1, c: 1 }), S(140, "readyHigh", { s: "COMBO" }),
            S(170, "slashDown", { x: 30, s: "COMBO", tr: 1, c: 1 }), S(120, "dashPrep", { s: "COMBO" }), S(170, "thrust", { x: 30, s: "ATTACK", tr: 1, c: 1 }),
            S(220, "recoil", { x: -50, s: "CLASH" }), S(300, "guard", { s: "RECOVER" })],
      def: [S(200, "guard", { s: "IDLE" }), S(180, "blockMid", { x: -15, s: "BLOCK", c: 1, adj: { fU: -30, fF: -30 } }), S(140, "blockMid", { x: -10, s: "BLOCK" }),
            S(170, "blockHigh", { x: -15, s: "BLOCK", c: 1, adj: { sab: 40 } }), S(120, "blockMid", { s: "BLOCK" }), S(170, "blockMid", { x: -10, s: "BLOCK", c: 1 }),
            S(220, "recoil", { x: -50, s: "CLASH" }), S(300, "guard", { s: "RECOVER" })] },
    { id: "E", name: "숙여 피하고 반격", gap: 240,
      atk: [S(220, "guard", { s: "IDLE" }), S(200, "windSide", { s: "ATTACK" }), S(200, "slashSide", { x: 30, s: "ATTACK", tr: 1 }),
            S(160, "sideEnd", { s: "ATTACK" }), S(180, "blockMid", { s: "BLOCK", c: 1 }), S(220, "recoil", { x: -40, s: "CLASH" }), S(280, "guard", { s: "RECOVER" })],
      def: [S(300, "guard", { s: "IDLE" }), S(140, "crouch", { s: "DODGE" }), S(220, "crouch", { s: "DODGE" }),
            S(300, "slashUp", { x: 50, s: "COUNTER", tr: 1, c: 1 }), S(220, "recoil", { x: -40, s: "CLASH" }), S(280, "guard", { s: "RECOVER" })] },
    { id: "F", name: "뒤로 뛰고 반격", gap: 300,
      atk: [S(200, "guard", { s: "IDLE" }), S(100, "dashPrep", { s: "APPROACH" }), S(160, "run1", { x: 90, s: "DASH", fx: "lines" }),
            S(180, "thrust", { x: 70, s: "ATTACK", tr: 1 }), S(160, "thrust", { s: "ATTACK" }), S(160, "blockMid", { s: "BLOCK", c: 1 }),
            S(220, "recoil", { x: -40, s: "CLASH" }), S(280, "guard", { s: "RECOVER" })],
      def: [S(300, "guard", { s: "IDLE" }), S(120, "crouch", { s: "DODGE" }), S(240, "tuck", { x: -120, y: 110, ye: "io", r: -360, s: "DODGE", flipOnly: "h" }),
            S(140, "land", { x: -20, s: "LAND" }), S(160, "slashDown", { x: 60, s: "COUNTER", tr: 1, c: 1, adj: { sab: -40, fF: 15 } }),
            S(220, "recoil", { x: -40, s: "CLASH" }), S(280, "guard", { s: "RECOVER" })] },
    { id: "G", name: "공중 회전 공격", gap: 300, who: "h",
      atk: [S(200, "guard", { s: "IDLE" }), S(160, "crouch", { s: "JUMP" }), S(380, "tuck", { x: 60, y: 140, ye: "out", r: 360, s: "JUMP" }),
            S(180, "slashDown", { x: 30, y: 80, ye: "in", s: "ATTACK", tr: 1, c: 1 }), S(240, "recoil", { x: -60, y: 0, ye: "in", s: "CLASH" }),
            S(180, "land", { s: "LAND" }), S(300, "guard", { s: "RECOVER" })],
      def: [S(360, "guard", { s: "IDLE" }), S(380, "blockHigh", { s: "BLOCK" }), S(180, "brace", { s: "BLOCK", c: 1 }),
            S(240, "recoil", { x: -40, s: "CLASH" }), S(180, "land", { s: "RECOVER" }), S(300, "guard", { s: "RECOVER" })] },
    { id: "H", name: "양쪽 돌진과 힘겨루기", gap: 380, both: true,
      atk: [S(200, "guard", { s: "IDLE" }), S(150, "run1", { x: 45, s: "APPROACH", fx: "lines" }), S(150, "run2", { x: 45, s: "APPROACH", fx: "lines" }),
            S(140, "bind", { x: 15, s: "CLASH", c: 1 }), S(420, "push", { x: 4, s: "CLASH", shake: 1 }), S(260, "recoil", { x: -90, s: "CLASH" }),
            S(300, "guard", { s: "RECOVER" })] },
    { id: "I", name: "막고 연속 반격", gap: 250, defWho: "a",
      atk: [S(200, "guard", { s: "IDLE" }), S(200, "slashSide", { x: 40, s: "ATTACK", tr: 1, c: 1 }), S(120, "sideEnd", { s: "ATTACK" }),
            S(300, "crouch", { x: -10, s: "DODGE" }), S(160, "guard", { x: -30, s: "RECOVER" }), S(180, "blockHigh", { s: "BLOCK", c: 1, adj: { sab: 40, fU: -30 } }),
            S(220, "recoil", { x: -40, s: "CLASH" }), S(280, "guard", { s: "RECOVER" })],
      def: [S(200, "guard", { s: "IDLE" }), S(200, "blockMid", { x: -10, s: "BLOCK", c: 1, adj: { sab: 10, fU: -15, fF: -30 } }), S(120, "windSide", { s: "COUNTER" }),
            S(300, "slashSide", { x: 40, s: "COMBO", tr: 1 }), S(160, "readyHigh", { s: "COMBO" }), S(180, "slashDown", { x: 20, s: "COMBO", tr: 1, c: 1 }),
            S(220, "recoil", { x: -40, s: "CLASH" }), S(280, "guard", { s: "RECOVER" })] },
    { id: "J", name: "자리 바꾸기", gap: 240, swap: true,
      atk: [S(200, "guard", { s: "IDLE" }), S(160, "crouch", { s: "JUMP" }), S(560, "tuck", { x: 450, y: 190, ye: "io", r: 360, s: "JUMP", e: "io" }),
            S(180, "land", { s: "LAND" })],
      def: [S(360, "guard", { s: "IDLE" }), S(400, "crouch", { s: "DODGE" }), S(340, "guard", { x: -30, s: "RECOVER" })] },
    { id: "K", name: "공중 연속 맞대기", gap: 300, both: true,
      atk: [S(200, "guard", { s: "IDLE" }), S(140, "crouch", { s: "JUMP" }), S(260, "jumpRaise", { x: 40, y: 150, ye: "out", s: "JUMP" }),
            S(130, "slashSide", { x: 10, y: 168, ye: "lin", s: "ATTACK", tr: 1, c: 1 }), S(110, "readyHigh", { x: -6, y: 172, ye: "lin", s: "COMBO" }),
            S(130, "slashDown", { x: 10, y: 166, ye: "lin", s: "COMBO", tr: 1, c: 1 }), S(110, "windSide", { x: -6, y: 158, ye: "lin", s: "COMBO" }),
            S(130, "slashSide", { x: 10, y: 146, ye: "lin", s: "COMBO", tr: 1, c: 1 }), S(300, "tuck", { x: -80, y: 0, ye: "in", r: -360, s: "CLASH", flipOnly: "h" }),
            S(180, "land", { s: "LAND" }), S(220, "guard", { s: "RECOVER" })] },
    { id: "L", name: "낮은 돌진, 막으며 밀려남", gap: 360,
      atk: [S(300, "guard", { s: "IDLE" }), S(90, "dashPrep", { s: "APPROACH" }), S(200, "lowDash", { x: 210, s: "DASH", tr: 1, fx: "lines", e: "out" }),
            S(120, "thrust", { x: 20, s: "ATTACK", c: 1, adj: { sab: -40, fU: 30, fF: 30 } }), S(380, "push", { x: 120, s: "CLASH", shake: 1 }), S(200, "recoil", { x: -40, s: "CLASH" }),
            S(260, "guard", { s: "RECOVER" })],
      def: [S(390, "guard", { s: "IDLE" }), S(200, "blockMid", { s: "BLOCK" }), S(120, "brace", { x: -10, s: "BLOCK", c: 1 }),
            S(380, "blockMid", { x: -130, s: "BLOCK", e: "out" }), S(200, "recoil", { x: -30, s: "CLASH" }), S(260, "guard", { s: "RECOVER" })] },
    { id: "M", name: "착지하자마자 공격", gap: 440,
      atk: [S(160, "guard", { s: "IDLE" }), S(120, "crouch", { s: "JUMP" }), S(300, "jumpRaise", { x: 150, y: 150, ye: "out", s: "JUMP" }),
            S(260, "tuck", { x: 80, y: 0, ye: "in", r: 360, s: "JUMP", flipOnly: "h" }), S(110, "land", { s: "LAND" }),
            S(160, "slashSide", { x: 40, s: "ATTACK", tr: 1, c: 1 }), S(220, "recoil", { x: -50, s: "CLASH" }), S(260, "guard", { s: "RECOVER" })],
      def: [S(640, "guard", { s: "IDLE" }), S(310, "blockMid", { s: "BLOCK" }), S(160, "blockMid", { x: -15, s: "BLOCK", c: 1, adj: { fU: -15, fF: -15 } }),
            S(220, "recoil", { x: -50, s: "CLASH" }), S(260, "guard", { s: "RECOVER" })] },
    { id: "N", name: "공중 회피 후 반격", gap: 280,
      atk: [S(200, "guard", { s: "IDLE" }), S(140, "crouch", { s: "JUMP" }), S(280, "jumpRaise", { x: 80, y: 120, ye: "out", s: "JUMP" }),
            S(170, "slashDown", { x: 30, y: 60, ye: "in", s: "ATTACK", tr: 1 }), S(120, "land", { y: 0, ye: "in", s: "LAND" }),
            S(170, "blockHigh", { s: "BLOCK", c: 1 }), S(200, "recoil", { x: -40, s: "CLASH" }), S(270, "guard", { s: "RECOVER" })],
      def: [S(300, "guard", { s: "IDLE" }), S(120, "crouch", { s: "DODGE" }), S(300, "jumpBack", { x: -70, y: 150, ye: "out", s: "DODGE" }),
            S(100, "readyHigh", { y: 160, ye: "lin", s: "JUMP" }), S(260, "slashDown", { x: 80, y: 40, ye: "in", s: "COUNTER", tr: 1, c: 1, adj: { fU: 30, fF: 30 } }),
            S(200, "land", { x: -20, y: 0, ye: "in", s: "LAND" }), S(270, "guard", { s: "RECOVER" })] }
  ];
  PATTERNS.forEach(function (p) { if (p.both) p.def = p.atk; });

  function total(track) { var t = 0; for (var i = 0; i < track.length; i++) t += track[i].d; return t; }

  /* ── 싸우는 사람 ── */
  function Fighter(kind) {
    this.kind = kind;            // 'h' 사람, 'a' AI
    this.x = kind === "h" ? 330 : 670; this.y = 0; this.face = kind === "h" ? 1 : -1;
    this.pose = copy(P.guard); this.from = copy(P.guard); this.to = P.guard;
    this.spin = 0; this.spinFrom = 0; this.spinTo = 0;
    this.track = null; this.i = 0; this.t = 0; this.state = "IDLE";
    this.segX0 = 0; this.segY0 = 0; this.trail = []; this.vx = 0; this.lastX = this.x;
  }
  function copy(p) { var o = {}; for (var i = 0; i < KEYS.length; i++) o[KEYS[i]] = p[KEYS[i]]; return o; }

  Fighter.prototype.start = function (track) { this.track = track; this.i = -1; this.next(); };
  Fighter.prototype.next = function () {
    this.i++;
    if (!this.track || this.i >= this.track.length) { this.track = null; return; }
    var s = this.track[this.i];
    this.t = 0; this.from = copy(this.pose); this.to = P[s.p] || P.guard;
    if (s.adj) { var m = copy(this.to); for (var ak in s.adj) m[ak] += s.adj[ak]; this.to = m; } // 맞부딪침 자리에 맞춘 미세 조정
    this.segX0 = this.x; this.segY0 = this.y; this.spinFrom = this.spin;
    var r = s.r || 0;
    if (s.flipOnly && s.flipOnly !== this.kind) r = 0;
    this.spinTo = this.spin + r;
    this.state = s.s || this.state;
  };
  /* dt만큼 진행. 구간이 끝나며 맞부딪침 표시가 있으면 onClash를 부른다 */
  Fighter.prototype.update = function (dt, onClash, world) {
    while (this.track && dt > 0) {
      var s = this.track[this.i], left = s.d - this.t, step = Math.min(dt, left);
      this.t += step; dt -= step;
      var u = Math.min(1, this.t / s.d);
      var ez = EASE[this.kind][s.e || (s.tr ? "out" : "io")];
      var k = ez(u);
      for (var q = 0; q < KEYS.length; q++) { var key = KEYS[q]; this.pose[key] = this.from[key] + (this.to[key] - this.from[key]) * k; }
      var mx = EASE[this.kind][s.tr || s.fx ? "out" : "io"](u);
      this.x = this.segX0 + (s.x || 0) * this.face * mx;
      if (s.shake) this.x += Math.sin(this.t * 0.09) * 2.2 * this.face;
      if (s.y !== undefined) this.y = this.segY0 + (s.y - this.segY0) * AIR_EASE[s.ye || "io"](u);
      this.spin = this.spinFrom + (this.spinTo - this.spinFrom) * EASE.h.io(u);
      if (s.s === "IDLE" || s.s === "RECOVER") { // 대치 중에도 살아 있게: 사람은 들썩이며 칼끝을 흔들고, AI는 짧게 끊어 조정
        var tt = (world || 0) + this.t;
        if (this.kind === "h") { this.pose.lean += Math.sin(tt / 260) * 3; this.pose.sab += Math.sin(tt / 380) * 9; this.pose.fT += Math.sin(tt / 260) * 4; }
        else { this.pose.sab += (Math.floor(tt / 420) % 3 - 1) * 6; this.pose.fU += (Math.floor(tt / 630) % 2) * 5; }
      }
      if (this.t >= s.d - 1e-6) {
        if (s.c && onClash) onClash(this);
        this.next();
      }
    }
    this.x = Math.max(X0, Math.min(X1, this.x));
    this.spin = this.track ? this.spin : ((this.spin % 360) + 360) % 360 > 180 ? 0 : 0;
  };

  /* 관절 위치 계산(세계 좌표) */
  function legDrop(t, s) { return Math.cos(t * D2R) * THIGH + Math.cos(s * D2R) * SHIN; }
  Fighter.prototype.joints = function () {
    var p = this.pose, f = this.face;
    var drop = Math.max(legDrop(p.fT, p.fS), legDrop(p.bT, p.bS));
    var hip = { x: this.x, y: FY - this.y - drop };
    function seg(o, ang, len) { return { x: o.x + Math.sin(ang * D2R) * f * len, y: o.y + Math.cos(ang * D2R) * len }; }
    var neck = { x: hip.x + Math.sin(p.lean * D2R) * f * TORSO, y: hip.y - Math.cos(p.lean * D2R) * TORSO };
    var sh = { x: hip.x + (neck.x - hip.x) * 0.9, y: hip.y + (neck.y - hip.y) * 0.9 };
    var j = {
      hip: hip, neck: neck, sh: sh,
      fK: seg(hip, p.fT, THIGH), bK: seg(hip, p.bT, THIGH)
    };
    j.fFt = seg(j.fK, p.fS, SHIN); j.bFt = seg(j.bK, p.bS, SHIN);
    j.fE = seg(sh, p.fU, UPPER); j.fH = seg(j.fE, p.fF, FORE);
    j.bE = seg(sh, p.bU, UPPER); j.bH = seg(j.bE, p.bF, FORE);
    var hx = Math.sin(p.lean * D2R) * f, hy = -Math.cos(p.lean * D2R);
    j.head = { x: neck.x + hx * 20, y: neck.y + hy * 20 };
    var bd = { x: Math.sin(p.sab * D2R) * f, y: -Math.cos(p.sab * D2R) };
    j.bladeDir = bd;
    j.hiltA = { x: j.fH.x - bd.x * 7, y: j.fH.y - bd.y * 7 };
    j.b0 = { x: j.fH.x + bd.x * 8, y: j.fH.y + bd.y * 8 };
    j.b1 = { x: j.b0.x + bd.x * BLADE, y: j.b0.y + bd.y * BLADE };
    // 회전(공중제비): 몸 가운데를 중심으로 모든 점을 돌린다
    if (this.spin % 360) {
      var c = { x: (hip.x + neck.x) / 2, y: (hip.y + neck.y) / 2 }, a = this.spin * f * D2R, ca = Math.cos(a), sa = Math.sin(a);
      for (var key in j) {
        if (key === "bladeDir") { var v = j[key]; j[key] = { x: v.x * ca - v.y * sa, y: v.x * sa + v.y * ca }; continue; }
        var pt = j[key], dx = pt.x - c.x, dy = pt.y - c.y;
        j[key] = { x: c.x + dx * ca - dy * sa, y: c.y + dx * sa + dy * ca };
      }
    }
    return j;
  };

  /* 두 선분 사이의 가장 가까운 두 점의 가운데와 거리 */
  function closest(p1, q1, p2, q2) {
    var d1 = { x: q1.x - p1.x, y: q1.y - p1.y }, d2 = { x: q2.x - p2.x, y: q2.y - p2.y }, r = { x: p1.x - p2.x, y: p1.y - p2.y };
    var a = d1.x * d1.x + d1.y * d1.y, e = d2.x * d2.x + d2.y * d2.y, f = d2.x * r.x + d2.y * r.y, c = d1.x * r.x + d1.y * r.y, b = d1.x * d2.x + d1.y * d2.y;
    var den = a * e - b * b, s = den ? Math.max(0, Math.min(1, (b * f - c * e) / den)) : 0, t = (b * s + f) / e;
    if (t < 0) { t = 0; s = Math.max(0, Math.min(1, -c / a)); } else if (t > 1) { t = 1; s = Math.max(0, Math.min(1, (b - c) / a)); }
    var c1 = { x: p1.x + d1.x * s, y: p1.y + d1.y * s }, c2 = { x: p2.x + d2.x * t, y: p2.y + d2.y * t };
    return { x: (c1.x + c2.x) / 2, y: (c1.y + c2.y) / 2, dist: Math.hypot(c1.x - c2.x, c1.y - c2.y) };
  }

  /* ── 무대 ── */
  function Arena(canvas, opts) {
    var self = this;
    this.canvas = canvas; this.ctx = canvas.getContext("2d");
    this.seed = opts.seed; this.rng = mulberry(opts.seed);
    this.lite = opts.lite;
    this.h = new Fighter("h"); this.a = new Fighter("a");
    this.mode = "idle"; this.modeT = 0; this.modeD = 600;
    this.pattern = null; this.history = []; this.attacks = { h: 0, a: 0 }; this.clashes = [];
    this.sparks = []; for (var i = 0; i < 28; i++) this.sparks.push({ life: 0 });
    this.dust = []; for (var k = 0; k < 10; k++) this.dust.push({ life: 0 });
    this.flash = null; this.time = 0; this.onSides = opts.onSides || function () {};
    this.lastSides = null;
    this.resize();
    this.planIdle(500);
    this.debug = { maxOverlapFrames: 0, outOfBounds: 0, wrongFacing: 0, frames: 0 };
    void self;
  }

  Arena.prototype.resize = function () {
    var r = this.canvas.getBoundingClientRect(), dpr = Math.min(window.devicePixelRatio || 1, this.lite ? 1 : 2);
    this.canvas.width = Math.max(1, Math.round(r.width * dpr)); this.canvas.height = Math.max(1, Math.round(r.height * dpr));
    var sc = Math.min(this.canvas.width / W, this.canvas.height / H);
    this.scale = sc; this.ox = (this.canvas.width - W * sc) / 2; this.oy = (this.canvas.height - H * sc);
  };

  /* 대치(IDLE): 마주 보고 숨 고르기 */
  Arena.prototype.planIdle = function (ms) {
    this.mode = "idle"; this.modeT = 0; this.modeD = ms;
    [this.h, this.a].forEach(function (f) { f.track = [S(ms, "guard", { s: "IDLE" })]; f.i = -1; f.next(); });
  };

  /* 다음 교환 고르기: 직전 두 번과 다른 패턴, 덜 공격한 쪽을 공격자로 더 자주 */
  Arena.prototype.pickPattern = function () {
    var rng = this.rng, recent = this.history.slice(-2).map(function (h) { return h.id; });
    var pool = PATTERNS.filter(function (p) { return recent.indexOf(p.id) < 0; });
    var p = pool[Math.floor(rng() * pool.length)];
    var atk;
    if (p.who) atk = rng() < 0.8 ? p.who : (p.who === "h" ? "a" : "h");
    else if (p.defWho) atk = rng() < 0.8 ? (p.defWho === "h" ? "a" : "h") : p.defWho;
    else { var bias = (this.attacks.a - this.attacks.h) * 0.15; atk = rng() < 0.5 + bias ? "h" : "a"; }
    if (Math.abs(this.attacks.h - this.attacks.a) >= 2) atk = this.attacks.h < this.attacks.a ? "h" : "a"; // 한쪽만 계속 공격하지 않게
    // 같은 패턴도 매번 조금 다르게: 빠르기·높이·거리(두 쪽에 같은 값이라 맞부딪치는 순간은 그대로 맞는다)
    var ts = 0.82 + rng() * 0.36, ys = 0.85 + rng() * 0.35, xs = 0.92 + rng() * 0.16;
    function vary(track) {
      return track.map(function (s, i) {
        var o = {}; for (var k in s) o[k] = s[k];
        // 끝의 숨 고르기는 짧게(두 쪽 길이가 같아 박자는 그대로), 높이 상한은 칼끝이 무대 위로 잘리지 않게
        o.d = s.d * ts * (i === track.length - 1 && s.p === "guard" ? 0.45 : 1); if (s.x) o.x = s.x * xs; if (s.y) o.y = Math.min(178, s.y * ys); return o;
      });
    }
    var q = { id: p.id, name: p.name, gap: p.gap * xs, atk: vary(p.atk) };
    q.def = p.both ? q.atk : vary(p.def);
    return { p: q, atk: atk, speed: ts };
  };

  /* 교환을 시작하기 전 자리: 두 쪽의 움직임 범위가 무대 안에 들어오게 가운데를 고른다 */
  function extent(track) { var c = 0, lo = 0, hi = 0; for (var i = 0; i < track.length; i++) { c += track[i].x || 0; lo = Math.min(lo, c); hi = Math.max(hi, c); } return { lo: lo, hi: hi }; }
  Arena.prototype.placeFor = function (pick) {
    var A = pick.atk === "h" ? this.h : this.a, B = pick.atk === "h" ? this.a : this.h;
    var dir = A.x <= B.x ? 1 : -1, g = pick.p.gap, ea = extent(pick.p.atk), eb = extent(pick.p.def);
    // A 시작 = c - dir*g/2, A 범위 = A0 + dir*[lo,hi]; B 시작 = c + dir*g/2, B 범위 = B0 - dir*[lo,hi]
    var lo = -Infinity, hi = Infinity, pad = 70;
    function bound(x0off, a, b) { // x = c + x0off + s, s in [a,b]
      lo = Math.max(lo, X0 + pad - (x0off + Math.min(a, b))); hi = Math.min(hi, X1 - pad - (x0off + Math.max(a, b)));
    }
    bound(-dir * g / 2, dir * ea.lo, dir * ea.hi);
    bound(dir * g / 2, -dir * eb.lo, -dir * eb.hi);
    // 무대 전체를 쓴다: 다음 싸움 자리를 가능한 범위에서 고르되, 지금 자리에서 멀리 가는 쪽을 자주 고른다(달려서 이동)
    var mid = (A.x + B.x) / 2, c = W / 2;
    if (lo <= hi) { var c1 = lo + this.rng() * (hi - lo), c2 = lo + this.rng() * (hi - lo); c = Math.abs(c1 - mid) > Math.abs(c2 - mid) ? c1 : c2; }
    return { A: A, B: B, ax: c - dir * g / 2, bx: c + dir * g / 2 };
  };

  /* 자리 잡기(APPROACH): 정해진 자리까지 걷거나 물러난다(뒤로 걸을 때도 상대를 본다) */
  Arena.prototype.planMove = function (pick) {
    var pl = this.placeFor(pick), self = this, longest = 0;
    [[pl.A, pl.ax], [pl.B, pl.bx]].forEach(function (pair) {
      var f = pair[0], dx = pair[1] - f.x; longest = Math.max(longest, Math.abs(dx));
      f._moveDx = dx;
    });
    // 멀면 달리고(빠른 좌우 이동), 가까우면 걷는다. 앞으로 갈 때만 달리는 자세, 뒤로 물러날 때는 상대를 보며 걷는다
    var run = longest > 150;
    var dur = Math.max(300, Math.min(1300, longest / (run ? 0.6 : 0.3)));
    var steps = Math.max(2, Math.round(dur / (run ? 150 : 210)));
    [pl.A, pl.B].forEach(function (f) {
      var tr = [], each = f._moveDx / steps, fwd = each * f.face > 0;
      for (var i = 0; i < steps; i++) {
        var pose = run && fwd && Math.abs(f._moveDx) > 120 ? (i % 2 ? "run2" : "run1") : (i % 2 ? "walkB" : "walkA");
        tr.push(S(dur / steps, pose, { x: each * f.face, s: run && fwd ? "DASH" : "APPROACH", e: "lin", fx: run && fwd && Math.abs(f._moveDx) > 120 ? "lines" : undefined }));
      }
      tr.push(S(140, "guard", { s: "IDLE" }));
      f.start(tr);
    });
    this.mode = "move"; this.pending = pick; void self;
  };

  Arena.prototype.startPattern = function (pick) {
    var A = pick.atk === "h" ? this.h : this.a, B = pick.atk === "h" ? this.a : this.h;
    A.start(pick.p.atk); B.start(pick.p.def);
    this.pattern = pick; this.mode = "fight";
    this.attacks[pick.atk]++;
    this.history.push({ id: pick.p.id, atk: pick.atk, at: Math.round(this.time) });
    if (this.history.length > 50) this.history.shift();
  };

  Arena.prototype.faceEachOther = function () {
    var hf = this.h.x <= this.a.x ? 1 : -1;
    var turned = this.h.face !== hf;
    this.h.face = hf; this.a.face = -hf;
    if (turned) { this.h.spin = 0; this.a.spin = 0; }
    var sides = hf === 1 ? "h-left" : "h-right";
    if (sides !== this.lastSides) { this.lastSides = sides; this.onSides(sides); }
  };

  Arena.prototype.clash = function () {
    var jh = this.h.joints(), ja = this.a.joints();
    var c = closest(jh.b0, jh.b1, ja.b0, ja.b1);
    if (this.clashes.length && this.time - this.clashes[this.clashes.length - 1].t < 80) return; // 두 쪽이 같은 순간에 부르면 한 번만
    this.clashes.push({ t: this.time, dist: Math.round(c.dist), p: this.pattern ? this.pattern.p.id : "-" });
    if (this.clashes.length > 60) this.clashes.shift();
    var n = this.lite ? 5 : 10, rng = this.rng;
    for (var i = 0, made = 0; i < this.sparks.length && made < n; i++) {
      var s = this.sparks[i]; if (s.life > 0) continue;
      var a = rng() * Math.PI * 2, v = 0.18 + rng() * 0.32;
      s.x = c.x; s.y = c.y; s.vx = Math.cos(a) * v; s.vy = Math.sin(a) * v - 0.08; s.life = s.max = 260 + rng() * 180; made++;
    }
    this.flash = { x: c.x, y: c.y, life: 110 };
  };

  Arena.prototype.update = function (dt) {
    this.time += dt;
    var self = this, onClash = function () { self.clash(); };
    var wasAir = { h: this.h.y, a: this.a.y };
    this.h.update(dt, onClash, this.time); this.a.update(dt, onClash, this.time + 777);
    [this.h, this.a].forEach(function (f) {
      f.vx = (f.x - f.lastX) / Math.max(dt, 1); f.lastX = f.x;
      if (wasAir[f.kind] > 18 && f.y <= 0.5) self.landDust(f.x);
    });
    if (!this.h.track && !this.a.track) {
      // 대치 길이를 들쭉날쭉하게: 보통 짧게, 가끔 길게 노려보다가 갑자기 움직인다
      if (this.mode === "fight") { this.faceEachOther(); this.planIdle(this.rng() < 0.18 ? 900 + this.rng() * 600 : 90 + this.rng() * 260); }
      else if (this.mode === "idle") { this.faceEachOther(); this.planMove(this.pickPattern()); }
      else if (this.mode === "move") { this.faceEachOther(); this.startPattern(this.pending); }
    }
    // 효과
    for (var i = 0; i < this.sparks.length; i++) { var s = this.sparks[i]; if (s.life > 0) { s.life -= dt; s.x += s.vx * dt; s.y += s.vy * dt; s.vy += 0.0009 * dt; } }
    for (var k = 0; k < this.dust.length; k++) { var d = this.dust[k]; if (d.life > 0) { d.life -= dt; d.x += d.vx * dt; } }
    if (this.flash) { this.flash.life -= dt; if (this.flash.life <= 0) this.flash = null; }
    // 칼 궤적(최근 위치)
    [this.h, this.a].forEach(function (f) {
      var seg = f.track && f.track[f.i], j = f.joints();
      if (seg && seg.tr && !self.lite) { f.trail.unshift({ a: j.b0, b: j.b1, life: 140 }); if (f.trail.length > 7) f.trail.pop(); }
      for (var q = 0; q < f.trail.length; q++) f.trail[q].life -= dt;
      while (f.trail.length && f.trail[f.trail.length - 1].life <= 0) f.trail.pop();
    });
    // 점검용 기록(겹침·범위·방향)
    this.debug.frames++;
    if (Math.abs(this.h.x - this.a.x) < 40 && this.h.y < 30 && this.a.y < 30) this.debug.maxOverlapFrames++;
    if (this.h.x <= X0 || this.h.x >= X1 || this.a.x <= X0 || this.a.x >= X1) this.debug.outOfBounds++;
  };

  Arena.prototype.landDust = function (x) {
    var rng = this.rng;
    for (var i = 0, made = 0; i < this.dust.length && made < 4; i++) {
      var d = this.dust[i]; if (d.life > 0) continue;
      d.x = x + (made - 1.5) * 10; d.vx = (made < 2 ? -1 : 1) * (0.05 + rng() * 0.05); d.life = d.max = 260; made++;
    }
  };

  /* ── 그리기 ── */
  var C = {
    hBody: "#EEF3FF", hBand: "#4F7FE5", hGlow: "rgba(79,127,229,", hCore: "#DCE8FF",
    aBody: "#EAB54F", aJoint: "#13151B", aGlow: "rgba(234,181,79,", aCore: "#FFF2CC", aEye: "#FFF4D6",
    floor: "rgba(255,255,255,.09)", shadow: "rgba(0,0,0,.5)"
  };
  Arena.prototype.draw = function () {
    var ctx = this.ctx, sc = this.scale;
    ctx.setTransform(1, 0, 0, 1, 0, 0);
    ctx.clearRect(0, 0, this.canvas.width, this.canvas.height);
    ctx.setTransform(sc, 0, 0, sc, this.ox, this.oy);
    // 바닥
    ctx.strokeStyle = C.floor; ctx.lineWidth = 2; ctx.lineCap = "round";
    ctx.beginPath(); ctx.moveTo(X0 - 40, FY + 2); ctx.lineTo(X1 + 40, FY + 2); ctx.stroke();
    var self = this;
    [this.h, this.a].forEach(function (f) { self.drawShadow(f); });
    // 움직임 선(빠른 돌진)
    [this.h, this.a].forEach(function (f) {
      var seg = f.track && f.track[f.i];
      if (seg && seg.fx === "lines" && Math.abs(f.vx) > 0.25) {
        ctx.strokeStyle = f.kind === "h" ? "rgba(220,232,255,.35)" : "rgba(255,226,160,.35)"; ctx.lineWidth = 2;
        for (var i = 0; i < 3; i++) { var y = FY - 60 - i * 26, x = f.x - f.face * (30 + i * 8); ctx.beginPath(); ctx.moveTo(x, y); ctx.lineTo(x - f.face * (36 + i * 10), y); ctx.stroke(); }
      }
    });
    // 뒤에 있는 쪽 먼저(같으면 공격 중인 쪽이 앞)
    var order = [this.h, this.a];
    order.forEach(function (f) { self.drawTrail(f); });
    order.forEach(function (f) { self.drawFighter(f); });
    // 불꽃
    for (var i = 0; i < this.sparks.length; i++) {
      var s = this.sparks[i]; if (s.life <= 0) continue;
      var k = s.life / s.max; ctx.strokeStyle = "rgba(255,244,200," + (0.9 * k).toFixed(3) + ")"; ctx.lineWidth = 2.2;
      ctx.beginPath(); ctx.moveTo(s.x, s.y); ctx.lineTo(s.x - s.vx * 28, s.y - s.vy * 28); ctx.stroke();
    }
    if (this.flash) {
      var fl = this.flash, k2 = fl.life / 110;
      var g = ctx.createRadialGradient(fl.x, fl.y, 0, fl.x, fl.y, 26);
      g.addColorStop(0, "rgba(255,255,255," + (0.55 * k2).toFixed(3) + ")"); g.addColorStop(1, "rgba(255,255,255,0)");
      ctx.fillStyle = g; ctx.beginPath(); ctx.arc(fl.x, fl.y, 26, 0, Math.PI * 2); ctx.fill();
    }
    for (var d = 0; d < this.dust.length; d++) {
      var du = this.dust[d]; if (du.life <= 0) continue;
      var kd = du.life / du.max; ctx.strokeStyle = "rgba(255,255,255," + (0.28 * kd).toFixed(3) + ")"; ctx.lineWidth = 2;
      ctx.beginPath(); ctx.arc(du.x, FY - 2, 4 + (1 - kd) * 8, Math.PI, Math.PI * 2); ctx.stroke();
    }
  };

  Arena.prototype.drawShadow = function (f) {
    var ctx = this.ctx, k = Math.max(0.35, 1 - f.y / 260);
    ctx.fillStyle = "rgba(0,0,0," + (0.45 * k).toFixed(3) + ")";
    ctx.beginPath(); ctx.ellipse(f.x, FY + 3, 38 * k, 6 * k, 0, 0, Math.PI * 2); ctx.fill();
  };

  Arena.prototype.drawTrail = function (f) {
    var ctx = this.ctx, glow = f.kind === "h" ? C.hGlow : C.aGlow;
    for (var i = 0; i < f.trail.length - 1; i++) {
      var p = f.trail[i], q = f.trail[i + 1], al = Math.max(0, p.life / 140) * (0.13 - i * 0.018);
      if (al <= 0) continue;
      ctx.fillStyle = glow + al.toFixed(3) + ")";
      ctx.beginPath(); ctx.moveTo(p.a.x, p.a.y); ctx.lineTo(p.b.x, p.b.y); ctx.lineTo(q.b.x, q.b.y); ctx.lineTo(q.a.x, q.a.y); ctx.closePath(); ctx.fill();
    }
  };

  function line(ctx, pts, curve) {
    ctx.beginPath(); ctx.moveTo(pts[0].x, pts[0].y);
    if (curve && pts.length === 3) {
      // 사람: 관절을 지나는 부드러운 곡선(무릎·팔꿈치를 살짝 둥글게)
      var m1 = { x: (pts[0].x + pts[1].x) / 2, y: (pts[0].y + pts[1].y) / 2 }, m2 = { x: (pts[1].x + pts[2].x) / 2, y: (pts[1].y + pts[2].y) / 2 };
      ctx.lineTo(m1.x, m1.y); ctx.quadraticCurveTo(pts[1].x, pts[1].y, m2.x, m2.y); ctx.lineTo(pts[2].x, pts[2].y);
    } else for (var i = 1; i < pts.length; i++) ctx.lineTo(pts[i].x, pts[i].y);
    ctx.stroke();
  }

  Arena.prototype.drawFighter = function (f) {
    var ctx = this.ctx, j = f.joints(), human = f.kind === "h", body = human ? C.hBody : C.aBody, t = this.time;
    ctx.lineCap = "round"; ctx.lineJoin = "round";
    // 뒤쪽 팔다리(조금 어둡게)
    ctx.globalAlpha = 0.62; ctx.strokeStyle = body; ctx.lineWidth = 6.5;
    line(ctx, [j.hip, j.bK, j.bFt], human); line(ctx, [j.sh, j.bE, j.bH], human);
    ctx.globalAlpha = 1;
    // 몸통·앞다리
    line(ctx, [j.hip, j.neck]);
    line(ctx, [j.hip, j.fK, j.fFt], human);
    // 머리
    if (human) {
      ctx.fillStyle = "#13151B"; ctx.lineWidth = 5;
      ctx.beginPath(); ctx.arc(j.head.x, j.head.y, 16, 0, Math.PI * 2); ctx.fill(); ctx.stroke();
      // 파란 머리띠와 휘날리는 끈(상대 반대쪽으로)
      var dirx = j.head.x - j.neck.x, diry = j.head.y - j.neck.y, len = Math.hypot(dirx, diry) || 1;
      var ux = dirx / len, uy = diry / len, px = -uy, py = ux;
      var bx = j.head.x + ux * 3, by = j.head.y + uy * 3;
      ctx.strokeStyle = C.hBand; ctx.lineWidth = 5;
      ctx.beginPath(); ctx.moveTo(bx - px * 16, by - py * 16); ctx.lineTo(bx + px * 16, by + py * 16); ctx.stroke();
      var back = -f.face, wave = Math.sin(t * 0.012) * 4, tail = { x: bx + back * 15, y: by };
      ctx.lineWidth = 3.5;
      ctx.beginPath(); ctx.moveTo(tail.x, tail.y); ctx.quadraticCurveTo(tail.x + back * 10, tail.y + 2 + wave, tail.x + back * 20, tail.y + 6 - wave); ctx.stroke();
      ctx.beginPath(); ctx.moveTo(tail.x, tail.y + 2); ctx.quadraticCurveTo(tail.x + back * 8, tail.y + 9 - wave, tail.x + back * 15, tail.y + 14 + wave * .5); ctx.stroke();
    } else {
      // AI: 모서리가 둥근 네모 머리, LED 눈 두 개, 안테나
      var hx = j.head.x, hy = j.head.y - 2, ang = Math.atan2(j.head.x - j.neck.x, -(j.head.y - j.neck.y));
      ctx.save(); ctx.translate(hx, hy); ctx.rotate(ang);
      ctx.fillStyle = "#13151B"; ctx.strokeStyle = body; ctx.lineWidth = 4.5;
      roundRect(ctx, -17, -15, 34, 30, 7); ctx.fill(); ctx.stroke();
      ctx.lineWidth = 3; ctx.beginPath(); ctx.moveTo(0, -15); ctx.lineTo(0, -25); ctx.stroke();
      ctx.fillStyle = body; ctx.beginPath(); ctx.arc(0, -28, 3.6, 0, Math.PI * 2); ctx.fill();
      var blink = (Math.floor(t / 180) % 17) === 0 ? 0.25 : 1;
      ctx.fillStyle = "rgba(255,244,214," + blink + ")";
      ctx.shadowColor = "rgba(255,220,140,.9)"; ctx.shadowBlur = this.lite ? 0 : 8;
      roundRect(ctx, f.face * 2 - 2, -6, 6, 7, 1.5); ctx.fill();
      roundRect(ctx, f.face * 11 - 2, -6, 6, 7, 1.5); ctx.fill();
      ctx.shadowBlur = 0; ctx.restore();
    }
    // 칼(앞팔보다 먼저 그려 손이 칼자루를 쥔 것처럼)
    this.drawSaber(f, j);
    ctx.strokeStyle = body; ctx.lineWidth = 6.5;
    line(ctx, [j.sh, j.fE, j.fH], human);
    if (!human) {
      // 기계 관절
      ctx.fillStyle = C.aJoint; ctx.strokeStyle = body; ctx.lineWidth = 2.5;
      [j.fK, j.bK, j.fE, j.bE].forEach(function (p) { ctx.beginPath(); ctx.arc(p.x, p.y, 4.6, 0, Math.PI * 2); ctx.fill(); ctx.stroke(); });
    }
    // 머리 위 이름(작게, 칼·불꽃에 가리지 않게 몸 위쪽)
    ctx.font = "700 15px Pretendard, 'Apple SD Gothic Neo', 'Malgun Gothic', sans-serif"; ctx.textAlign = "center";
    ctx.fillStyle = human ? "rgba(201,218,255,.85)" : "rgba(255,226,160,.85)";
    var top = Math.min(j.head.y, j.neck.y) - (human ? 30 : 46);
    ctx.fillText(human ? "사람" : "AI", j.head.x, top);
  };

  Arena.prototype.drawSaber = function (f, j) {
    var ctx = this.ctx, human = f.kind === "h";
    ctx.strokeStyle = "#5A616E"; ctx.lineWidth = 7; ctx.lineCap = "round";
    ctx.beginPath(); ctx.moveTo(j.hiltA.x, j.hiltA.y); ctx.lineTo(j.b0.x, j.b0.y); ctx.stroke();
    if (!this.lite) {
      ctx.strokeStyle = (human ? C.hGlow : C.aGlow) + "0.30)"; ctx.lineWidth = 13;
      ctx.beginPath(); ctx.moveTo(j.b0.x, j.b0.y); ctx.lineTo(j.b1.x, j.b1.y); ctx.stroke();
    }
    ctx.strokeStyle = human ? "#7FA6F0" : "#F0C063"; ctx.lineWidth = 6.5;
    ctx.beginPath(); ctx.moveTo(j.b0.x, j.b0.y); ctx.lineTo(j.b1.x, j.b1.y); ctx.stroke();
    ctx.strokeStyle = human ? C.hCore : C.aCore; ctx.lineWidth = 3;
    ctx.beginPath(); ctx.moveTo(j.b0.x, j.b0.y); ctx.lineTo(j.b1.x, j.b1.y); ctx.stroke();
  };

  function roundRect(ctx, x, y, w, h, r) {
    ctx.beginPath(); ctx.moveTo(x + r, y); ctx.lineTo(x + w - r, y); ctx.quadraticCurveTo(x + w, y, x + w, y + r);
    ctx.lineTo(x + w, y + h - r); ctx.quadraticCurveTo(x + w, y + h, x + w - r, y + h); ctx.lineTo(x + r, y + h);
    ctx.quadraticCurveTo(x, y + h, x, y + h - r); ctx.lineTo(x, y + r); ctx.quadraticCurveTo(x, y, x + r, y); ctx.closePath();
  }

  /* ── 연결: 멈춤 버튼·화면 밖·백그라운드 탭 ── */
  function boot() {
    var box = document.querySelector("[data-arena]");
    var rotEl = document.querySelector("[data-rotator]");
    var rot = rotEl ? new Rotator(rotEl) : null;
    if (!box) return;
    var canvas = box.querySelector("canvas");
    var q = /[?&]arena_seed=(\d+)/.exec(location.search);
    var seed = q ? +q[1] : (box.dataset.seed ? +box.dataset.seed : (Math.random() * 1e9) | 0);
    var lite = (navigator.hardwareConcurrency && navigator.hardwareConcurrency <= 4) || (navigator.deviceMemory && navigator.deviceMemory <= 4) ||
               (navigator.connection && navigator.connection.saveData);
    var labels = box.querySelectorAll("[data-side]");
    var arena = new Arena(canvas, { seed: seed, lite: !!lite, onSides: function (sides) {
      box.classList.toggle("is-swapped", sides === "h-right");
      void labels;
    } });
    var running = false, paused = reduce, visible = true, last = 0, raf = 0;
    function frame(ts) {
      raf = 0;
      if (!running) return;
      var dt = last ? Math.min(50, ts - last) : 16; last = ts;
      arena.update(dt); arena.draw();
      raf = requestAnimationFrame(frame);
    }
    function sync() {
      var go = !paused && visible && !document.hidden;
      if (go && !running) { running = true; last = 0; raf = requestAnimationFrame(frame); }
      if (!go && running) { running = false; if (raf) cancelAnimationFrame(raf); raf = 0; }
    }
    window.addEventListener("resize", function () { arena.resize(); arena.draw(); });
    if ("ResizeObserver" in window) new ResizeObserver(function () { arena.resize(); arena.draw(); }).observe(canvas);
    if ("IntersectionObserver" in window) new IntersectionObserver(function (es) { visible = es[0].isIntersecting; sync(); }, { threshold: 0.05 }).observe(box);
    document.addEventListener("visibilitychange", sync);
    var btn = box.querySelector("[data-arena-toggle]");
    function setPaused(p) {
      paused = p; box.classList.toggle("is-paused", p);
      if (btn) { btn.setAttribute("aria-pressed", p ? "true" : "false"); btn.setAttribute("aria-label", p ? "움직임 재생" : "움직임 멈춤"); btn.title = btn.getAttribute("aria-label"); }
      if (rot) rot.pause(p);
      sync();
    }
    if (btn) btn.addEventListener("click", function () { setPaused(!paused); });
    arena.draw(); // 첫 그림(동작 줄이기에서는 이 정지 장면만)
    setPaused(paused);
    window.DetourArena = { arena: arena, seed: seed, pause: setPaused, patterns: PATTERNS.map(function (p) { return p.id; }), P: P, PATTERNS: PATTERNS,
      /* 시험용: 패턴 하나를 화면 밖 무대에서 그대로 돌려 맞부딪침 순간의 두 칼 거리를 잰다 */
      trial: function (id, atk) {
        var cv = document.createElement("canvas"); cv.width = 800; cv.height = 470;
        var t = new Arena(cv, { seed: 1, lite: true });
        var p = PATTERNS.filter(function (x) { return x.id === id; })[0];
        var pick = { p: p, atk: atk };
        var pl = t.placeFor(pick); pl.A.x = pl.ax; pl.B.x = pl.bx; t.faceEachOther(); t.startPattern(pick);
        for (var n = 0; n < 600 && t.mode === "fight" && (t.h.track || t.a.track); n++) t.update(8);
        return t.clashes.map(function (c) { return c.dist; });
      },
      check: function () { return PATTERNS.map(function (p) { return { id: p.id, atk: total(p.atk), def: total(p.def) }; }); } };
  }
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", boot); else boot();
})();
