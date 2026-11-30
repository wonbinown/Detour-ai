/* 디투(D-TU) 캐릭터 컴포넌트(D-098). 마크업은 templates/_ditu.html, 모양·동작은 static/ditu.css.
   상태 이름 하나로 표정·소품·작은 동작이 정해진다. 위치(어디에 서는지)는 쓰는 쪽이 정한다.
   idle 대기 · enter 등장(돋보기 꺼냄) · search 살펴보기 · walk 이동 · point 가리키기
   surprise 발견 순간 · found 기뻐함 · think 고민 · done 뿌듯 */
window.Ditu = (function () {
  "use strict";
  var STATES = ["idle", "enter", "search", "walk", "point", "surprise", "found", "think", "done"];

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
  return { mount: mount, STATES: STATES };
})();
