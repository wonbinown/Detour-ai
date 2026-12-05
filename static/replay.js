/* AI 탐색 리플레이(D-087 3차 → D-098 디투). 브랜드 캐릭터 디투가 실제 저장 화면 위에서 AI가 실제로 누른 자리(좌표) 옆으로
   걸어가 돋보기로 가리키고, 도착하면 기뻐한 뒤 깃발을 든다. 화면·좌표·버튼 이름·도착 문구는 모두 기록 그대로.
   화면(무대)은 고정이고 움직이는 것은 디투와 누른 자리 표시뿐. 디투는 누른 자리를 가리지 않게 그 옆에 선다.
   움직임 줄이기면 걷지 않고 단계마다 자세만 바뀐다. 캐릭터 상태는 static/ditu.js(Ditu.mount). */
(function () {
  "use strict";
  var REDUCE = window.matchMedia && matchMedia("(prefers-reduced-motion: reduce)").matches;
  var EASE = "cubic-bezier(.45,0,.55,1)";  // ease-in-out
  Array.prototype.forEach.call(document.querySelectorAll(".rp"), init);

  function init(root) {
    var all = JSON.parse(root.querySelector("[data-rp-data]").textContent || "[]");
    if (!all.length || !window.Ditu) return;
    var q = function (s) { return root.querySelector(s); };
    var stage = q("[data-rp-stage]"), shot = q("[data-rp-shot]"), wrap = q("[data-rp-ditu]"),
        cap = q("[data-rp-cap]"), dots = q("[data-rp-dots]"), press = q("[data-rp-press]"),
        toggle = q("[data-rp-toggle]"), goal = q("[data-rp-goal]");
    var dt = Ditu.mount(wrap.querySelector("[data-ditu]"));
    var data = all[0], run = 0, paused = false, ended = false, pos = { x: 0, y: 0 }, moving = null;

    function sleep(ms, id) {  // 일시정지 동안은 시간이 흐르지 않는다
      return new Promise(function (ok, no) {
        var done = 0, last = performance.now();
        (function tick(now) {
          if (id !== run) return no("stop");
          now = now || performance.now();
          if (!paused) done += now - last;
          last = now;
          if (done >= ms) ok(); else requestAnimationFrame(tick);
        })();
      });
    }
    // 무대는 16:10으로 고정, 그림은 위·왼쪽 기준으로 꽉 채운다(object-fit: cover). 좌표 배율도 같은 기준(D-095)
    function scale() {
      var nw = shot.naturalWidth || data.w || 1280, nh = shot.naturalHeight || (nw * 10 / 16);
      return Math.max(stage.clientWidth / nw, stage.clientHeight / nh);
    }
    function size() { return { w: wrap.offsetWidth, h: wrap.offsetHeight, W: stage.clientWidth, H: stage.clientHeight }; }
    function place(x, y, ms) {  // x, y = 디투 상자의 왼쪽 위
      wrap.style.transition = ms ? "transform " + ms + "ms " + EASE : "none";
      wrap.style.transform = "translate(" + Math.round(x) + "px," + Math.round(y) + "px)";
      pos = { x: x, y: y };
    }
    function walk(x, y, id) {
      var d = Math.hypot(x - pos.x, y - pos.y);
      if (REDUCE || d < 2) { place(x, y, 0); return Promise.resolve(); }
      var ms = Math.max(900, Math.min(2200, d * 3.2));
      dt.face(x < pos.x ? "l" : "r");
      dt.set("walk");
      moving = { x: x, y: y, ms: ms, used: 0, start: performance.now() };
      place(x, y, ms);
      return sleep(ms + 40, id).then(function () { moving = null; });
    }
    // 누른 자리(b, 기록 좌표)를 가리지 않는 자리: 오른쪽 → 왼쪽 → 아래 → 위. side = 목표가 있는 쪽
    function beside(b, s) {
      var z = size(), gap = 4, bx = b[0] * s, by = b[1] * s, bw = b[2] * s, bh = b[3] * s;
      var y = Math.max(0, Math.min(z.H - z.h, by + bh / 2 - z.h * 0.6));
      if (bx + bw + gap + z.w <= z.W) return { x: bx + bw + gap, y: y, side: "l" };
      if (bx - gap - z.w >= 0) return { x: bx - gap - z.w, y: y, side: "r" };
      var x = Math.max(0, Math.min(z.W - z.w, bx + bw / 2 - z.w / 2));
      if (by + bh + gap + z.h <= z.H) return { x: x, y: by + bh + gap, side: "r" };
      return { x: x, y: Math.max(0, by - gap - z.h), side: "r" };
    }
    function show(i) {  // 화면은 미리 받아 둔 뒤 그대로 바꾼다(흐림·확대 같은 전환 효과 없음)
      return new Promise(function (ok) {
        var img = new Image();
        // 누른 자리 표시는 다음 화면으로 실제로 바뀔 때 지운다(그림을 받는 동안 '누름'인데 표시가 없는 틈을 없앰)
        img.onload = img.onerror = function () { shot.src = data.pages[i].img; press.hidden = true; ok(); };
        img.src = data.pages[i].img;
      }).then(function () {
        Array.prototype.forEach.call(dots.children, function (li, k) { li.className = k < i ? "done" : (k === i ? "now" : ""); });
      });
    }
    function setDots() {
      dots.innerHTML = "";
      data.pages.forEach(function () { dots.appendChild(document.createElement("li")); });
    }
    function reset() {
      ended = false; paused = false; moving = null; root.classList.remove("paused"); press.hidden = true;
      dt.say(""); dt.face("r"); dt.set("idle");
      toggle.textContent = "❚❚"; toggle.setAttribute("aria-label", "일시정지");
      goal.textContent = "과제: " + data.goal;
      setDots();
    }
    function mark(b, s) {
      press.style.left = b[0] * s + "px"; press.style.top = b[1] * s + "px";
      press.style.width = b[2] * s + "px"; press.style.height = b[3] * s + "px";
      press.hidden = false; press.classList.remove("hit"); void press.offsetWidth; press.classList.add("hit");
    }

    function home() { var z = size(); return { x: Math.max(8, z.W * 0.03), y: z.H - z.h - 6 }; }

    function play() {
      var id = ++run;
      reset();
      var n = data.pages.length, clicks = n - 1;
      data.pages.forEach(function (p) { var im = new Image(); im.src = p.img; });  // 단계 화면을 미리 받아 둔다
      // 리플레이에 오는 기록은 운영팀 데모(D-066: AI 판정 '도달' + 사람 확인)뿐이다. 결과 값이 따로 오면 그것을 따른다.
      var reached = data.result ? data.result === "reached" : true;
      return show(0).then(function () {
        // 등장: 무대 왼쪽 아래 제자리로(다시 보기면 걸어서 돌아온다) 와서 돋보기를 꺼낸다
        cap.textContent = "디투가 " + data.name + "에 들어왔어요";
        var h = home();
        return walk(h.x, h.y, id);
      }).then(function () {
        dt.face("r"); dt.set("enter");
        return sleep(REDUCE ? 700 : 900, id);
      }).then(function () {
        var chain = Promise.resolve();
        data.pages.slice(0, -1).forEach(function (pg, i) {
          chain = chain.then(function () { return i ? show(i) : null; }).then(function () {
            dt.set("search"); dt.say("");
            cap.textContent = (i + 1) + "/" + clicks + " · ‘" + pg.text + "’ 찾는 중…";
            return sleep(REDUCE ? 1300 : 1700, id);
          }).then(function () {
            var b = pg.box;
            if (!b) {  // 누른 자리 기록이 없으면 지어내지 않는다: 잠깐 고민하고 다음 화면으로
              dt.set("think"); dt.say("음…");
              cap.textContent = (i + 1) + "/" + clicks + " · 누른 자리 기록 없음";
              return sleep(1400, id).then(function () { dt.say(""); });
            }
            var s = scale(), spot = beside(b, s);
            return walk(spot.x, spot.y, id).then(function () {
              dt.face(spot.side); dt.set("point"); mark(b, s);
              cap.textContent = (i + 1) + "/" + clicks + " · ‘" + pg.text + "’ 누름";
              return sleep(REDUCE ? 1500 : 1300, id);
            });
          });
        });
        return chain;
      }).then(function () { return show(n - 1); }).then(function () {
        if (!reached) {
          dt.set("think"); dt.say("음…");
          cap.textContent = "도착하지 못함 · " + clicks + "번 클릭";
          return sleep(1800, id);
        }
        dt.set("surprise");  // AI가 목표를 찾은 순간: 놀람 → 기쁨 → 깃발
        cap.textContent = "도착!" + (data.quote ? " 화면에 ‘" + data.quote + "’" : "");
        return sleep(REDUCE ? 500 : 450, id).then(function () {
          dt.set("found"); dt.say("찾았다!");
          return sleep(REDUCE ? 1200 : 1500, id);
        }).then(function () { dt.say(""); dt.face("r"); dt.set("done"); });
      }).then(function () {
        ended = true;
        cap.textContent = (reached ? "도착 · " : "도착하지 못함 · ") + data.name + "에서 " + clicks + "번 클릭" + (reached && data.quote ? " · ‘" + data.quote + "’" : "");
        toggle.textContent = "↻"; toggle.setAttribute("aria-label", "처음부터 다시");
      }).catch(function () { /* 다른 기록으로 바뀌어 멈춤 */ });
    }

    toggle.addEventListener("click", function () {
      if (ended) { play(); return; }
      paused = !paused;
      root.classList.toggle("paused", paused);
      if (moving) {  // 걷는 중이면 그 자리에 멈췄다가, 남은 거리를 이어 걷는다
        var now = performance.now();
        if (paused) {
          moving.used += now - moving.start;
          var m = getComputedStyle(wrap).transform;
          wrap.style.transition = "none"; wrap.style.transform = m === "none" ? "" : m;
        } else {
          moving.start = now;
          place(moving.x, moving.y, Math.max(120, moving.ms - moving.used));
        }
      }
      toggle.textContent = paused ? "▶" : "❚❚"; toggle.setAttribute("aria-label", paused ? "재생" : "일시정지");
    });
    Array.prototype.forEach.call(root.querySelectorAll("[data-rp]"), function (btn) {
      btn.addEventListener("click", function () {
        Array.prototype.forEach.call(root.querySelectorAll("[data-rp]"), function (b) { b.removeAttribute("aria-current"); });
        btn.setAttribute("aria-current", "true");
        data = all[+btn.dataset.rp]; play();
      });
    });
    // 재생 전에도 무대 왼쪽 아래에 서 있어 처음부터 보인다
    var h0 = home(); place(h0.x, h0.y, 0);
    window.addEventListener("resize", function () { if (!started) { var h = home(); place(h.x, h.y, 0); } });
    var started = false;
    function start() { if (!started) { started = true; play(); } }
    if ("IntersectionObserver" in window) {
      var io = new IntersectionObserver(function (es) { if (es[0].isIntersecting) { start(); io.disconnect(); } }, { threshold: 0.35 });
      io.observe(stage);
    } else start();
  }
})();
