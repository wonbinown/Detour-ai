/* 디투(D-TU) 캐릭터 컴포넌트(D-098). 마크업은 templates/_ditu.html, 모양·동작은 static/ditu.css.
   상태 이름 하나로 표정·소품·작은 동작이 정해진다. 위치(어디에 서는지)는 쓰는 쪽이 정한다.
   idle 대기 · enter 등장(돋보기 꺼냄) · search 살펴보기 · walk 이동 · point 가리키기
   surprise 발견 순간 · found 기뻐함 · think 고민 · done 뿌듯
   data-ditu-auto가 붙은 디투(사이트 탐색 첫 화면·메인)는 평소에는 가만히 서 있다(첫 화면 움직임 규칙 D-026·D-084, WCAG 2.2.2:
   멈춤 단추 없이 스스로 움직이지 않는다). 처음 보일 때 말풍선으로 한 번 인사하고, 그 뒤에는 사람이 할 때만 반응한다:
   마우스를 움직이면 눈동자가 따라오고, data-ditu-focus 입력칸에 들어가면 돋보기를 들고, data-ditu-cheer 요소에 마우스·키보드가 오면 기뻐한다.
   움직임 줄이기 설정이면 눈동자는 따라오지 않고, 반응할 때 자세만 바뀐다(CSS가 동작을 멈춤). */
window.Ditu = (function () {
  "use strict";
  var STATES = ["idle", "enter", "search", "walk", "point", "surprise", "found", "think", "done"];
  var REDUCE = window.matchMedia && matchMedia("(prefers-reduced-motion: reduce)").matches;
  var each = function (list, fn) { Array.prototype.forEach.call(list, fn); };

  function mount(el) {
    var say = el.querySelector("[data-ditu-say]");
    return {
      el: el,
      set: function (state) {
        if (STATES.indexOf(state) < 0) return;
        // 같은 상태를 다시 주면 한 번만 도는 동작(점프 등)을 처음부터 다시 돌린다
        if (el.getAttribute("data-state") === state) { el.removeAttribute("data-state"); void el.getBoundingClientRect(); }
        el.setAttribute("data-state", state);
      },
      face: function (side) { el.setAttribute("data-side", side === "l" ? "l" : "r"); },
      say: function (text) { if (!say) return; say.textContent = text || ""; say.hidden = !text; }
    };
  }

  function auto(el) {
    var d = mount(el), busy = 0, timer = 0;
    function rest() { if (!busy) { d.face("r"); d.set("idle"); } }
    function hold(state, text) { busy++; clearTimeout(timer); d.face("r"); d.set(state); d.say(text || ""); }
    function release() { busy = Math.max(0, busy - 1); d.say(""); rest(); }

    var focus = el.getAttribute("data-ditu-focus");
    if (focus) each(document.querySelectorAll(focus), function (f) {
      f.addEventListener("focus", function () { hold("search"); });
      f.addEventListener("blur", release);
    });
    var cheer = el.getAttribute("data-ditu-cheer"), cheerSay = el.getAttribute("data-ditu-cheer-say") || "";
    if (cheer) each(document.querySelectorAll(cheer), function (c) {
      var on = false;
      function enter() { if (!on) { on = true; hold("found", cheerSay); } }
      function leave() { if (on) { on = false; release(); } }
      c.addEventListener("mouseenter", enter); c.addEventListener("mouseleave", leave);
      c.addEventListener("focus", enter); c.addEventListener("blur", leave);
    });
    var hello = el.getAttribute("data-ditu-hello");
    if (hello && "IntersectionObserver" in window) {
      var io = new IntersectionObserver(function (es) {
        if (!es[0].isIntersecting) return;
        io.disconnect();
        if (busy) return;
        d.say(hello);
        timer = setTimeout(function () { if (!busy) d.say(""); }, 3600);
      }, { threshold: 0.6 });
      io.observe(el);
    }
    if (!REDUCE) {  // 눈동자가 마우스를 따라온다(최대 3.4 단위, 한 프레임에 한 번만 계산)
      var frame = 0, mx = 0, my = 0;
      document.addEventListener("pointermove", function (e) {
        mx = e.clientX; my = e.clientY;
        if (frame) return;
        frame = requestAnimationFrame(function () {
          frame = 0;
          var r = el.getBoundingClientRect(), dx = mx - (r.left + r.width / 2), dy = my - (r.top + r.height * 0.45), k = Math.hypot(dx, dy) || 1;
          var m = Math.min(1, k / 240) * 3.4;
          el.style.setProperty("--dt-px", (dx / k * m).toFixed(2) + "px");
          el.style.setProperty("--dt-py", (dy / k * m * 0.7).toFixed(2) + "px");
        });
      }, { passive: true });
    }
  }

  each(document.querySelectorAll("[data-ditu-auto]"), auto);
  return { mount: mount, STATES: STATES };
})();
