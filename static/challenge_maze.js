/* 챌린지 목록의 '미션 지도'(D-088): 블록형(아이소메트릭) 미로에서 사람(파랑)과 AI(골드)가 같은 목적지로 서로 다른 길을 찾는다.
   - 전투가 아니라 탐색: 사람은 갈림길에서 멈칫하고 막다른 길에 들어갔다 되돌아오며, AI는 빠르지만 한 번 우회한다.
   - 매 바퀴 도착 순서가 바뀐다(누가 먼저인지 정하지 않는다). 승패 표시 없음.
   - Canvas 2D만 쓴다(외부 라이브러리·서버 호출 없음). 시간 기반, 화면 밖·백그라운드 탭·멈춤에서는 그리지 않는다.
   - 동작 줄이기 설정이면 두 경로가 다 그려진 정지 장면만 보인다. 메인의 대결 장면(home_arena.js)과는 다른 그림이다. */
(function () {
  "use strict";
  var reduce = window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;

  /* 미로: # 벽 블록, . 바닥, H 사람 출발, A AI 출발, G 목적지, h 사람이 잘못 들어가는 막다른 길, a AI가 우회하는 칸 */
  var MAP = [
    "#############",
    "#H....#.....#",
    "#.###.#.###.#",
    "#.#h#...#a..#",
    "#.#.###.#.#.#",
    "#...#.G.#.#.#",
    "###.#.###.#.#",
    "#.....#....A#",
    "#############"
  ];
  var ROWS = MAP.length, COLS = MAP[0].length;
  function at(x, y) { return (MAP[y] || "")[x] || "#"; }
  function find(ch) { for (var y = 0; y < ROWS; y++) { var x = MAP[y].indexOf(ch); if (x >= 0) return { x: x, y: y }; } return null; }
  function open(x, y) { return at(x, y) !== "#"; }
  function bfs(a, b) {
    var key = function (p) { return p.x + "," + p.y; }, prev = {}, q = [a], seen = {}; seen[key(a)] = 1;
    while (q.length) {
      var c = q.shift(); if (c.x === b.x && c.y === b.y) break;
      [[1, 0], [-1, 0], [0, 1], [0, -1]].forEach(function (d) {
        var n = { x: c.x + d[0], y: c.y + d[1] }; if (!open(n.x, n.y) || seen[key(n)]) return;
        seen[key(n)] = 1; prev[key(n)] = c; q.push(n);
      });
    }
    var out = [b], cur = b; while (prev[key(cur)]) { cur = prev[key(cur)]; out.unshift(cur); }
    return out[0].x === a.x && out[0].y === a.y ? out : [a];
  }
  function via(a, m, b) { var p = bfs(a, m); return p.concat(bfs(m, b).slice(1)); }
  function degree(p) { var n = 0; [[1, 0], [-1, 0], [0, 1], [0, -1]].forEach(function (d) { if (open(p.x + d[0], p.y + d[1])) n++; }); return n; }

  var START_H = find("H"), START_A = find("A"), GOAL = find("G");
  var PATH_H = via(START_H, find("h"), GOAL), PATH_A = via(START_A, find("a"), GOAL);

  /* 경로를 시간표로: 칸마다 걸리는 시간, 갈림길에서 멈칫(사람), 우회 칸에서 다시 계산(AI) */
  function schedule(path, kind, speed) {
    var t = 0, keys = [{ t: 0, p: path[0], wait: 0 }];
    var detour = find(kind === "h" ? "h" : "a");
    for (var i = 1; i < path.length; i++) {
      t += 1000 / speed;
      var p = path[i], wait = 0;
      if (kind === "h" && degree(p) >= 3) wait = 420;            // 사람: 갈림길에서 둘러본다
      if (p.x === detour.x && p.y === detour.y) wait = kind === "h" ? 650 : 260; // 막다른 길 / 다시 계산
      keys.push({ t: t, p: p, wait: wait }); t += wait;
    }
    return { keys: keys, total: t };
  }

  /* 아이소메트릭 투영(논리 단위). tw: 칸 너비, th: 칸 깊이, bh: 블록 높이 */
  var TW = 40, TH = 20, BH = 20;
  function iso(gx, gy, z) { return { x: (gx - gy) * TW / 2, y: (gx + gy) * TH / 2 - z * BH }; }

  function Maze(canvas, legendSwap) {
    this.c = canvas; this.ctx = canvas.getContext("2d"); this.time = 0; this.round = 0;
    this.lite = (navigator.hardwareConcurrency && navigator.hardwareConcurrency <= 4) || (navigator.deviceMemory && navigator.deviceMemory <= 4);
    this.newRound(); this.resize(); void legendSwap;
  }
  Maze.prototype.newRound = function () {
    // 사람 기준 시간에 맞춰 AI 속도를 정하고, 매 바퀴 ±0.6초 안에서 누가 먼저 오는지 바뀐다
    var h = schedule(PATH_H, "h", 2.7);
    var jitter = (Math.random() - 0.5) * 1200, aPauses = 260;
    var aMove = Math.max(1500, h.total + jitter - aPauses);
    var aSpeed = (PATH_A.length - 1) * 1000 / aMove;
    this.sh = h; this.sa = schedule(PATH_A, "a", aSpeed);
    this.end = Math.max(this.sh.total, this.sa.total); this.t = 0; this.round++;
  };
  Maze.prototype.resize = function () {
    var r = this.c.getBoundingClientRect(), dpr = Math.min(window.devicePixelRatio || 1, this.lite ? 1 : 2);
    this.c.width = Math.max(1, Math.round(r.width * dpr)); this.c.height = Math.max(1, Math.round(r.height * dpr));
    // 미로 전체(바닥 + 벽 높이)가 들어가게 맞춘다
    var minX = iso(0, ROWS, 0).x, maxX = iso(COLS, 0, 0).x, minY = iso(0, 0, 1.9).y, maxY = iso(COLS, ROWS, 0).y;
    var s = Math.min(this.c.width / (maxX - minX + 8), this.c.height / (maxY - minY + 6));
    this.s = s; this.ox = (this.c.width - (maxX + minX) * s) / 2; this.oy = (this.c.height - (maxY + minY) * s) / 2;
  };
  function lerp(a, b, k) { return a + (b - a) * k; }
  /* 시간표에서 지금 위치(칸 좌표, 소수)와 멈춤 여부 */
  function posAt(sc, t) {
    var k = sc.keys;
    for (var i = 1; i < k.length; i++) {
      var arrive = k[i].t, leavePrev = k[i - 1].t + k[i - 1].wait;
      if (t < leavePrev) return { x: k[i - 1].p.x, y: k[i - 1].p.y, idle: true, i: i - 1, dir: dirOf(k[i - 1].p, k[i].p) };
      if (t < arrive) { var u = (t - leavePrev) / (arrive - leavePrev); return { x: lerp(k[i - 1].p.x, k[i].p.x, u), y: lerp(k[i - 1].p.y, k[i].p.y, u), idle: false, i: i - 1, u: u, dir: dirOf(k[i - 1].p, k[i].p) }; }
    }
    var last = k[k.length - 1]; return { x: last.p.x, y: last.p.y, idle: true, i: k.length - 1, done: true, dir: dirOf(k[k.length - 2].p, last.p) };
  }
  function dirOf(a, b) { return { x: b.x - a.x, y: b.y - a.y }; }

  Maze.prototype.update = function (dt) {
    this.time += dt; this.t += dt;
    if (this.t > this.end + 1700) this.newRound(); // 도착 → 잠깐 머무름 → 새 바퀴
  };

  /* 블록 한 개(윗면·왼면·오른면을 다른 밝기로) */
  Maze.prototype.block = function (gx, gy, z0, h, top, left, right, w, d) {
    var ctx = this.ctx; w = w || 1; d = d || 1;
    var p = function (x, y, z) { var q = iso(x, y, z); return [q.x, q.y]; };
    var a = p(gx, gy, z0 + h), b = p(gx + w, gy, z0 + h), c = p(gx + w, gy + d, z0 + h), e = p(gx, gy + d, z0 + h);
    var c0 = p(gx + w, gy + d, z0), e0 = p(gx, gy + d, z0), b0 = p(gx + w, gy, z0);
    ctx.fillStyle = left; ctx.beginPath(); ctx.moveTo(e[0], e[1]); ctx.lineTo(c[0], c[1]); ctx.lineTo(c0[0], c0[1]); ctx.lineTo(e0[0], e0[1]); ctx.closePath(); ctx.fill();
    ctx.fillStyle = right; ctx.beginPath(); ctx.moveTo(c[0], c[1]); ctx.lineTo(b[0], b[1]); ctx.lineTo(b0[0], b0[1]); ctx.lineTo(c0[0], c0[1]); ctx.closePath(); ctx.fill();
    ctx.fillStyle = top; ctx.beginPath(); ctx.moveTo(a[0], a[1]); ctx.lineTo(b[0], b[1]); ctx.lineTo(c[0], c[1]); ctx.lineTo(e[0], e[1]); ctx.closePath(); ctx.fill();
  };

  var COL = {
    floorA: "#243552", floorB: "#28395A", wallTop: "#4A5D7E", wallL: "#33445F", wallR: "#26354D",
    h: "#2F6BF0", hTop: "#79A7FF", hDark: "#1D4BB8", a: "#E0A21A", aTop: "#FFD36B", aDark: "#A87407",
    trailH: "rgba(121,167,255,", trailA: "rgba(255,200,80,"
  };

  /* 캐릭터: 블록 다리 둘 + 몸통 + 머리. 사람은 파란 띠를 두른 머리, AI는 LED 눈이 있는 납작한 네모 머리 */
  Maze.prototype.figure = function (kind, x, y, walking, phase, look) {
    var ctx = this.ctx, cx = x + 0.5, cy = y + 0.5, s = 0.26;
    var bob = walking ? Math.abs(Math.sin(phase)) * 0.06 : 0, step = walking ? Math.sin(phase) * 0.07 : 0;
    var top = kind === "h" ? COL.hTop : COL.aTop, mid = kind === "h" ? COL.h : COL.a, dark = kind === "h" ? COL.hDark : COL.aDark;
    // 그림자
    var g = iso(cx, cy, 0); ctx.fillStyle = "rgba(0,0,0,.35)"; ctx.beginPath(); ctx.ellipse(g.x, g.y, TW * 0.22, TH * 0.22, 0, 0, Math.PI * 2); ctx.fill();
    this.block(cx - s * 0.55 + step, cy - s * 0.15, 0, 0.32, mid, dark, dark, s * 0.45, s * 0.3);       // 왼다리
    this.block(cx + 0.02 - step, cy - s * 0.15, 0, 0.32, mid, dark, dark, s * 0.45, s * 0.3);            // 오른다리
    this.block(cx - s * 0.6, cy - s * 0.3, 0.3 + bob, 0.55, top, mid, dark, s * 1.15, s * 0.6);          // 몸통
    if (kind === "h") {
      this.block(cx - s * 0.5, cy - s * 0.4, 0.86 + bob, 0.48, "#EEF3FF", "#C9D6F2", "#AFC0E4", s * 0.95, s * 0.8); // 머리
      this.block(cx - s * 0.52, cy - s * 0.42, 1.08 + bob, 0.1, COL.hTop, COL.h, COL.hDark, s * 0.99, s * 0.84);    // 파란 띠
      if (look) { // 둘러보기: 머리 위 작은 물음표 블록 대신 '…' 점 세 개
        var q = iso(cx, cy, 1.75 + bob); ctx.fillStyle = "rgba(201,218,255,.9)";
        for (var i = -1; i <= 1; i++) { ctx.beginPath(); ctx.arc(q.x + i * 6, q.y, 1.9, 0, Math.PI * 2); ctx.fill(); }
      }
    } else {
      this.block(cx - s * 0.6, cy - s * 0.45, 0.86 + bob, 0.42, "#2A2F3A", "#1E222B", "#171A21", s * 1.15, s * 0.9); // 네모 머리
      var e1 = iso(cx - s * 0.1, cy + s * 0.45, 1.05 + bob), e2 = iso(cx + s * 0.32, cy + s * 0.45, 1.05 + bob);
      ctx.fillStyle = COL.aTop; ctx.fillRect(e1.x - 2.2, e1.y - 2.2, 4.4, 4.4); ctx.fillRect(e2.x - 2.2, e2.y - 2.2, 4.4, 4.4); // LED 눈
      var an = iso(cx + s * 0.1, cy, 1.28 + bob), an2 = iso(cx + s * 0.1, cy, 1.5 + bob);
      ctx.strokeStyle = COL.a; ctx.lineWidth = 2; ctx.beginPath(); ctx.moveTo(an.x, an.y); ctx.lineTo(an2.x, an2.y); ctx.stroke();
      ctx.fillStyle = COL.aTop; ctx.beginPath(); ctx.arc(an2.x, an2.y, 2.4, 0, Math.PI * 2); ctx.fill();
      if (look) { var r = iso(cx, cy, 1.85 + bob); ctx.strokeStyle = "rgba(255,211,107,.85)"; ctx.lineWidth = 1.6;
        ctx.beginPath(); ctx.arc(r.x, r.y, 5, this.time / 120, this.time / 120 + Math.PI * 1.3); ctx.stroke(); } // 다시 계산 중
    }
  };

  /* 지나온 길(바닥 위 선): 사람은 둥근 점선, AI는 곧은 실선 — 색 말고 모양으로도 구분 */
  Maze.prototype.trail = function (sc, pos, kind) {
    var ctx = this.ctx, k = sc.keys, pts = [];
    for (var i = 0; i <= pos.i && i < k.length; i++) pts.push(k[i].p);
    var cur = { x: pos.x, y: pos.y }; pts.push(cur);
    if (pts.length < 2) return;
    ctx.save(); ctx.lineJoin = "round"; ctx.lineCap = "round";
    ctx.strokeStyle = (kind === "h" ? COL.trailH : COL.trailA) + ".75)"; ctx.lineWidth = 3.2;
    if (kind === "h") ctx.setLineDash([2, 7]); else ctx.setLineDash([]);
    ctx.beginPath();
    pts.forEach(function (p, j) { var q = iso(p.x + 0.5 + (kind === "h" ? -0.08 : 0.08), p.y + 0.5, 0.02); if (j) ctx.lineTo(q.x, q.y); else ctx.moveTo(q.x, q.y); });
    ctx.stroke(); ctx.restore();
  };

  Maze.prototype.draw = function (still) {
    var ctx = this.ctx;
    ctx.setTransform(1, 0, 0, 1, 0, 0); ctx.clearRect(0, 0, this.c.width, this.c.height);
    ctx.setTransform(this.s, 0, 0, this.s, this.ox, this.oy);
    var t = still ? this.end : this.t;
    var ph = posAt(this.sh, t), pa = posAt(this.sa, t);
    // 바닥
    for (var y = 0; y < ROWS; y++) for (var x = 0; x < COLS; x++) {
      if (at(x, y) === "#") continue;
      var f0 = iso(x, y, 0), f1 = iso(x + 1, y, 0), f2 = iso(x + 1, y + 1, 0), f3 = iso(x, y + 1, 0);
      ctx.fillStyle = (x + y) % 2 ? COL.floorA : COL.floorB;
      ctx.beginPath(); ctx.moveTo(f0.x, f0.y); ctx.lineTo(f1.x, f1.y); ctx.lineTo(f2.x, f2.y); ctx.lineTo(f3.x, f3.y); ctx.closePath(); ctx.fill();
    }
    // 출발 표시
    [[START_H, COL.trailH], [START_A, COL.trailA]].forEach(function (s) {
      var c = iso(s[0].x + 0.5, s[0].y + 0.5, 0); ctx.strokeStyle = s[1] + ".55)"; ctx.lineWidth = 2;
      ctx.beginPath(); ctx.ellipse(c.x, c.y, TW * 0.3, TH * 0.3, 0, 0, Math.PI * 2); ctx.stroke();
    });
    // 목적지: 바닥 빛과 깃발 블록(과하지 않게)
    var gc = iso(GOAL.x + 0.5, GOAL.y + 0.5, 0), glow = 0.35 + 0.15 * Math.sin(this.time / 500);
    var arrivedBoth = ph.done && pa.done;
    var gr = ctx.createRadialGradient(gc.x, gc.y, 0, gc.x, gc.y, TW * 0.9);
    gr.addColorStop(0, "rgba(255,255,255," + (arrivedBoth ? 0.45 : glow * 0.6).toFixed(3) + ")"); gr.addColorStop(1, "rgba(255,255,255,0)");
    ctx.fillStyle = gr; ctx.beginPath(); ctx.ellipse(gc.x, gc.y, TW * 0.9, TH * 0.9, 0, 0, Math.PI * 2); ctx.fill();
    this.trail(this.sh, ph, "h"); this.trail(this.sa, pa, "a");
    // 벽·캐릭터·깃발을 앞뒤 순서(x+y)로
    var items = [];
    for (var yy = 0; yy < ROWS; yy++) for (var xx = 0; xx < COLS; xx++) if (at(xx, yy) === "#") items.push({ d: xx + yy, k: "w", x: xx, y: yy });
    items.push({ d: GOAL.x + GOAL.y + 0.6, k: "g" });
    items.push({ d: ph.x + ph.y + 0.55, k: "h", p: ph });
    items.push({ d: pa.x + pa.y + 0.56, k: "a", p: pa });
    items.sort(function (a, b) { return a.d - b.d; });
    var self = this;
    items.forEach(function (it) {
      if (it.k === "w") {
        var edge = it.x === 0 || it.y === 0 || it.x === COLS - 1 || it.y === ROWS - 1;
        self.block(it.x, it.y, 0, edge ? 0.38 : 0.55, COL.wallTop, COL.wallL, COL.wallR); // 낮은 벽: 통로와 지나온 길이 가려지지 않게
      } else if (it.k === "g") {
        var pole0 = iso(GOAL.x + 0.5, GOAL.y + 0.5, 0), pole1 = iso(GOAL.x + 0.5, GOAL.y + 0.5, 1.6);
        ctx.strokeStyle = "#E8ECF3"; ctx.lineWidth = 2.4; ctx.beginPath(); ctx.moveTo(pole0.x, pole0.y); ctx.lineTo(pole1.x, pole1.y); ctx.stroke();
        var wave = Math.sin(self.time / 260) * 2;
        ctx.fillStyle = "#F5F7FA"; ctx.beginPath(); ctx.moveTo(pole1.x, pole1.y); ctx.lineTo(pole1.x + 15, pole1.y + 4 + wave); ctx.lineTo(pole1.x, pole1.y + 10); ctx.closePath(); ctx.fill();
      } else {
        var p = it.p, walking = !p.idle && !still;
        var phase = self.time / (it.k === "h" ? 95 : 70);
        self.figure(it.k, p.x, p.y, walking, phase, p.idle && !p.done && !still && p.i > 0);
      }
    });
  };

  function boot() {
    var box = document.querySelector("[data-maze]"); if (!box) return;
    var canvas = box.querySelector("canvas"), m = new Maze(canvas);
    var running = false, paused = reduce, visible = true, last = 0, raf = 0;
    function frame(ts) {
      raf = 0; if (!running) return;
      var dt = last ? Math.min(50, ts - last) : 16; last = ts;
      m.update(dt); m.draw(false); raf = requestAnimationFrame(frame);
    }
    function sync() {
      var go = !paused && visible && !document.hidden;
      if (go && !running) { running = true; last = 0; raf = requestAnimationFrame(frame); }
      if (!go && running) { running = false; if (raf) cancelAnimationFrame(raf); raf = 0; }
    }
    var redraw = function () { m.resize(); m.draw(paused); };
    window.addEventListener("resize", redraw);
    if ("ResizeObserver" in window) new ResizeObserver(redraw).observe(canvas);
    if ("IntersectionObserver" in window) new IntersectionObserver(function (es) { visible = es[0].isIntersecting; sync(); }, { threshold: 0.05 }).observe(box);
    document.addEventListener("visibilitychange", sync);
    var btn = box.querySelector("[data-maze-toggle]");
    function setPaused(p) {
      paused = p; box.classList.toggle("is-paused", p);
      if (btn) { btn.setAttribute("aria-pressed", p ? "true" : "false"); btn.setAttribute("aria-label", p ? "움직임 재생" : "움직임 멈춤"); btn.title = btn.getAttribute("aria-label"); }
      if (p) m.draw(true);
      sync();
    }
    if (btn) btn.addEventListener("click", function () { setPaused(!paused); });
    m.draw(true); setPaused(paused);
    window.DetourMaze = { maze: m, pathH: PATH_H.length, pathA: PATH_A.length, pause: setPaused };
  }
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", boot); else boot();
})();
