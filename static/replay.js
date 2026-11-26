/* AI 탐색 리플레이(D-087 3차). 다리 달린 'A'·'I' 꼬마가 실제 저장 화면 위에서 AI가 실제로 누른 자리(좌표)로 뛰어가 꾹 밟고,
   도착하면 깃발을 꽂은 뒤 둘이 붙어 'AI' 글자가 된다. 좌표·화면·버튼 이름은 모두 기록 그대로. 움직임 줄이기면 이동 없이 단계만 바뀐다. */
(function () {
  "use strict";
  var REDUCE = window.matchMedia && matchMedia("(prefers-reduced-motion: reduce)").matches;
  Array.prototype.forEach.call(document.querySelectorAll(".rp"), init);

  function init(root) {
    var all = JSON.parse(root.querySelector("[data-rp-data]").textContent || "[]");
    if (!all.length) return;
    var q = function (s) { return root.querySelector(s); };
    var stage = q("[data-rp-stage]"), shot = q("[data-rp-shot]"), bots = q("[data-rp-bots]"), say = q("[data-rp-say]"),
        cap = q("[data-rp-cap]"), dots = q("[data-rp-dots]"), press = q("[data-rp-press]"), flag = q("[data-rp-flag]"),
        end = q("[data-rp-end]"), toggle = q("[data-rp-toggle]"), goal = q("[data-rp-goal]"), endText = q("[data-rp-end-text]");
    var data = all[0], run = 0, paused = false, ended = false, pos = { x: 0, y: 0 };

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
    // 무대는 16:10으로 고정, 그림은 위·왼쪽 기준으로 꽉 채운다(object-fit: cover). 좌표 배율도 같은 기준
    function scale() {
      var nw = shot.naturalWidth || data.w || 1280, nh = shot.naturalHeight || (nw * 10 / 16);
      return Math.max(stage.clientWidth / nw, stage.clientHeight / nh);
    }
    function place(x, y, ms) {
      var w = bots.offsetWidth, h = bots.offsetHeight;
      x = Math.max(w / 2, Math.min(stage.clientWidth - w / 2, x));
      y = Math.max(h, Math.min(stage.clientHeight, y));
      bots.classList.toggle("look-l", x < pos.x - 4);
      bots.style.transition = ms ? "transform " + ms + "ms cubic-bezier(.45,.05,.35,1)" : "none";
      bots.style.transform = "translate(" + (x - w / 2) + "px," + (y - h + 4) + "px)";
      pos = { x: x, y: y };
    }
    function walk(x, y, id) {
      var d = Math.hypot(x - pos.x, y - pos.y), ms = REDUCE ? 0 : Math.max(800, Math.min(2000, d * 2.6));
      bots.classList.toggle("walking", !REDUCE);
      place(x, y, ms);
      return sleep(ms + 40, id).then(function () { bots.classList.remove("walking"); });
    }
    function show(i) {
      return new Promise(function (ok) {
        var img = new Image();
        img.onload = img.onerror = function () { shot.src = data.pages[i].img; shot.classList.remove("fade"); void shot.offsetWidth; shot.classList.add("fade"); ok(); };
        img.src = data.pages[i].img;
      }).then(function () {
        Array.prototype.forEach.call(dots.children, function (li, k) { li.className = k < i ? "done" : (k === i ? "now" : ""); });
      });
    }
    function bubble(text) { say.textContent = text; say.hidden = !text; }
    function setDots() {
      dots.innerHTML = "";
      data.pages.forEach(function () { dots.appendChild(document.createElement("li")); });
    }
    function reset() {
      ended = false; paused = false; end.hidden = true; stage.classList.remove("done"); flag.hidden = true; press.hidden = true; bubble("");
      bots.classList.remove("merged", "cheer", "jump", "walking");
      toggle.textContent = "❚❚"; toggle.setAttribute("aria-label", "일시정지");
      goal.textContent = "과제: " + data.goal;
      setDots();
    }

    function play() {
      var id = ++run;
      reset();
      var n = data.pages.length;
      return show(0).then(function () {
        place(stage.clientWidth * 0.12, stage.clientHeight * 0.96, 0);
        var chain = sleep(REDUCE ? 400 : 1000, id);
        data.pages.slice(0, -1).forEach(function (pg, i) {
          chain = chain.then(function () { return i ? show(i) : null; }).then(function () {
            cap.textContent = (i + 1) + "/" + (n - 1) + " · ‘" + pg.text + "’ 찾는 중…";
            bubble(i === 0 ? "어디 보자…" : "");
            return sleep(REDUCE ? 1200 : 1100, id);
          }).then(function () {
            var s = scale(), b = pg.box;
            return walk((b[0] + b[2] * (b[2] > 90 ? 0.8 : 0.5)) * s, (b[1] + b[3]) * s + 4, id).then(function () {
              press.style.left = b[0] * s + "px"; press.style.top = b[1] * s + "px";
              press.style.width = b[2] * s + "px"; press.style.height = b[3] * s + "px";
              press.hidden = false; press.classList.remove("hit"); void press.offsetWidth; press.classList.add("hit");
              bots.classList.add("jump"); bubble("꾹!");
              cap.textContent = (i + 1) + "/" + (n - 1) + " · ‘" + pg.text + "’ 꾹!";
              return sleep(REDUCE ? 1400 : 1200, id);
            });
          }).then(function () { bots.classList.remove("jump"); press.hidden = true; bubble(""); });
        });
        return chain.then(function () { return show(n - 1); }).then(function () {
          cap.textContent = "도착!" + (data.quote ? " 화면에 ‘" + data.quote + "’" : "");
          flag.style.left = Math.min(stage.clientWidth - 30, pos.x + 30) + "px"; flag.style.top = Math.max(0, pos.y - 70) + "px";
          flag.hidden = false; bots.classList.add("cheer"); bubble("찾았다!");
          return sleep(REDUCE ? 1600 : 2000, id);
        }).then(function () {
          bubble(""); bots.classList.remove("cheer");
          return walk(stage.clientWidth / 2, stage.clientHeight * 0.62, id);
        }).then(function () {
          bots.classList.add("merged");  // 둘이 붙고, 다리·눈이 들어가며 'AI' 글자가 된다
          return sleep(REDUCE ? 400 : 1100, id);
        }).then(function () {
          var clicks = n - 1;
          endText.textContent = data.name + "에서 " + clicks + "번 눌러 도착했어요.";
          end.hidden = false; ended = true; stage.classList.add("done");
          cap.textContent = "도착 · " + clicks + "번 클릭" + (data.quote ? " · ‘" + data.quote + "’" : "");
          toggle.textContent = "↻"; toggle.setAttribute("aria-label", "처음부터 다시");
        });
      }).catch(function () { /* 다른 기록으로 바뀌어 멈춤 */ });
    }

    toggle.addEventListener("click", function () {
      if (ended) { play(); return; }
      paused = !paused;
      root.classList.toggle("paused", paused);
      toggle.textContent = paused ? "▶" : "❚❚"; toggle.setAttribute("aria-label", paused ? "재생" : "일시정지");
    });
    q("[data-rp-again]").addEventListener("click", play);
    Array.prototype.forEach.call(root.querySelectorAll("[data-rp]"), function (btn) {
      btn.addEventListener("click", function () {
        Array.prototype.forEach.call(root.querySelectorAll("[data-rp]"), function (b) { b.removeAttribute("aria-current"); });
        btn.setAttribute("aria-current", "true");
        data = all[+btn.dataset.rp]; play();
      });
    });
    var started = false;
    function start() { if (!started) { started = true; play(); } }
    if ("IntersectionObserver" in window) {
      var io = new IntersectionObserver(function (es) { if (es[0].isIntersecting) { start(); io.disconnect(); } }, { threshold: 0.35 });
      io.observe(stage);
    } else start();
  }
})();
