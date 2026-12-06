// 과제 결과의 단계 탐색기(Phase 1, docs/product/PHASE1.md). 서버가 그린 단계 카드를 그대로 쓰고,
// 한 번에 한 단계만 보이게 해 화면·행동·이유·관찰 결과를 같은 맥락에서 읽게 한다.
// 고르는 방법: 왼쪽 단계 목록(↑↓·Home·End), 이전/다음 버튼, 노선의 역, 주소의 #step-N(행동 기록의 단계 번호 링크 포함).
// 자바스크립트가 없으면 이 파일은 아무것도 하지 않고 카드 격자가 그대로 보인다. 기록에 없는 단계는 만들지 않는다.
(function () {
  var box = document.querySelector("[data-explorer]");
  if (!box) return;
  var legs = Array.prototype.slice.call(box.querySelectorAll(".journey > .leg"));
  var index = box.querySelector(".step-index");
  var nav = box.querySelector(".explorer-nav");
  if (legs.length < 1 || !index || !nav) return; // 한 단계여도 켠다: 직전·직후 화면을 함께 보여 주는 곳이 여기다(C1)
  var links = Array.prototype.slice.call(index.querySelectorAll("a[data-step]"));
  var pos = nav.querySelector("[data-pos]");
  var reduce = window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  var current = -1;

  box.classList.add("is-on");
  index.hidden = false;
  nav.hidden = false;

  // 노선의 역 → 같은 순서의 단계(역 목록과 단계 카드는 같은 기록 순서다. 카드가 없는 마지막 역은 연결하지 않는다)
  var stops = Array.prototype.slice.call(box.querySelectorAll(".route > .route-stop")).slice(0, legs.length);
  stops.forEach(function (stop, i) {
    stop.setAttribute("role", "button");
    stop.setAttribute("tabindex", "0");
    stop.setAttribute("aria-label", (stop.querySelector(".route-name") || {}).textContent + " 단계 보기");
    stop.addEventListener("click", function () { select(i, true); });
    stop.addEventListener("keydown", function (e) { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); select(i, true); } });
  });

  function indexOfId(id) {
    for (var i = 0; i < legs.length; i++) if (legs[i].id === id) return i;
    return -1;
  }

  function select(i, fromUser) {
    if (i < 0 || i >= legs.length) return;
    var changed = i !== current;
    current = i;
    legs.forEach(function (leg, k) { leg.classList.toggle("is-current", k === i); });
    links.forEach(function (a) {
      if (a.dataset.step === legs[i].id) a.setAttribute("aria-current", "step");
      else a.removeAttribute("aria-current");
    });
    stops.forEach(function (s, k) { s.classList.toggle("is-selected", k === i); });
    var label = (legs[i].querySelector(".leg-no") || {}).textContent || "";
    // D-109: 도착 화면은 단계가 아니다('1단계 / 전체 6'과 '단계 5'가 어긋나던 문제)
    var stepTotal = legs.filter(function (l) { return ((l.querySelector(".leg-no") || {}).textContent || "") !== "도착"; }).length;
    if (pos) pos.textContent = label === "도착" ? "도착 화면" : (i + 1) + "단계 / 전체 " + stepTotal + "단계";
    nav.querySelector("[data-prev]").disabled = i === 0;
    nav.querySelector("[data-next]").disabled = i === legs.length - 1;
    if (fromUser && history.replaceState) history.replaceState(null, "", "#" + legs[i].id);
    // 고른 단계를 알린다: 바뀐 카드만 잠깐 올라온다(움직임 줄이기면 없음)
    if (changed && fromUser && !reduce && legs[i].animate) {
      legs[i].animate([{ opacity: 0, translate: "0 8px" }, { opacity: 1, translate: "0 0" }], { duration: 220, easing: "cubic-bezier(.22, 1, .36, 1)" });
    }
    // 좁은 화면에서 목록·노선으로 고르면 카드가 화면 밖일 수 있다 → 카드 위쪽으로
    if (fromUser && legs[i].getBoundingClientRect().top < 0) legs[i].scrollIntoView({ block: "start", behavior: reduce ? "auto" : "smooth" });
  }

  links.forEach(function (a) {
    a.addEventListener("click", function (e) {
      e.preventDefault();
      select(indexOfId(a.dataset.step), true);
    });
  });
  index.addEventListener("keydown", function (e) {
    var keys = { ArrowDown: 1, ArrowRight: 1, ArrowUp: -1, ArrowLeft: -1 };
    var next = e.key in keys ? current + keys[e.key] : e.key === "Home" ? 0 : e.key === "End" ? legs.length - 1 : null;
    if (next === null || next < 0 || next >= legs.length) return;
    e.preventDefault();
    if (typeof stop === "function") stop();
    select(next, true);
    var link = links[next];
    if (link) link.focus();
  });
  nav.querySelector("[data-prev]").addEventListener("click", function () { stop(); select(current - 1, true); });
  nav.querySelector("[data-next]").addEventListener("click", function () { stop(); select(current + 1, true); });

  // 재생(D-033 AC U5): 저장된 단계별 시각이 없으므로 2초 간격 ‘단계별 보기’. 끝에서 멈춘다.
  // 사용자가 다른 조작을 하거나 탭이 숨겨지면 멈춘다. 움직임 줄이기여도 버튼으로만 시작한다(자동 재생 없음).
  var play = nav.querySelector("[data-play]"), timer = null;
  function setPlaying(on) { if (!play) return; play.textContent = on ? "일시정지" : "재생"; play.setAttribute("aria-pressed", on ? "true" : "false"); }
  function stop() { if (timer) { clearInterval(timer); timer = null; } setPlaying(false); }
  if (play) {
    play.addEventListener("click", function () {
      if (timer) { stop(); return; }
      if (current >= legs.length - 1) select(0, true);
      setPlaying(true);
      timer = setInterval(function () { if (current >= legs.length - 1) { stop(); return; } select(current + 1, true); }, 2000);
    });
    document.addEventListener("visibilitychange", function () { if (document.hidden) stop(); });
    index.addEventListener("click", stop);
    stops.forEach(function (st) { st.addEventListener("click", stop); });
  }

  // 다른 곳의 #step-N 링크(행동 기록·요약의 단계 번호)도 같은 선택으로
  function fromHash() {
    var i = indexOfId(decodeURIComponent(location.hash.slice(1)));
    if (i >= 0) { select(i, false); return true; }
    return false;
  }
  window.addEventListener("hashchange", function () {
    if (fromHash()) {
      var leg = legs[current];
      leg.scrollIntoView({ block: "start" });
      leg.focus({ preventScroll: true });
    }
  });
  if (!fromHash()) select(0, false);
})();
