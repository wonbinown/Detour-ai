// DETOUR AI 모션. 명세: docs/product/MOTION_SITE_PROMPT.md §5 (D-026).
// 서버가 그린 화면이 최종 상태다. 여기서는 Web Animations API로 그 위에 잠깐 움직임을 얹는다.
// fill "backwards"라서 끝나거나 취소되면 원래 스타일로 돌아가고, 스크립트가 실패해도 내용이 숨겨진 채 남지 않는다.
// 움직이는 값은 모두 저장된 기록이다(가짜 진행 없음). 움직임 줄이기 설정이면 아무것도 움직이지 않는다.
// 처음 움직임은 이 파일이 실행되는 즉시(첫 그리기 전에) 만든다 — 다 그려진 화면이 잠깐 보였다가 사라지는 깜빡임을 막는다.
window.DetourMotion = (function () {
  var root = document.documentElement;
  var reduceQuery = window.matchMedia ? window.matchMedia("(prefers-reduced-motion: reduce)") : null;
  var T = null;

  function still() { return !Element.prototype.animate || !!(reduceQuery && reduceQuery.matches); }
  function each(list, fn) { Array.prototype.forEach.call(list, fn); }

  function tokens() {
    if (T) return T;
    var cs = getComputedStyle(root);
    var get = function (name, fallback) { return cs.getPropertyValue(name).trim() || fallback; };
    var ms = function (name, fallback) { var v = parseFloat(get(name, "")); return isNaN(v) ? fallback : v; };
    T = {
      state: ms("--dur-state", 240), enter: ms("--dur-enter", 420), draw: ms("--dur-draw", 260),
      hop: ms("--dur-hop", 560), dwell: ms("--dwell", 380), soft: ms("--dur-spring-soft", 680), pop: ms("--dur-spring-pop", 880),
      stagger: ms("--stagger", 60), stop: ms("--stagger-stop", 200), row: ms("--stagger-row", 110), rise: ms("--rise", 12),
      out: get("--ease-out", "ease-out"), easeIn: get("--ease-in", "ease-in"), inout: get("--ease-inout", "ease-in-out"),
      springSoft: get("--ease-spring-soft", "ease-out"), springPop: get("--ease-spring-pop", "ease-out")
    };
    return T;
  }

  // 요소 하나에 움직임 하나. 곡선(linear())을 모르는 브라우저면 일반 곡선으로 다시 시도한다.
  function play(el, frames, opts, list) {
    if (!el) return null;
    var o = { fill: "backwards" }, a = null, k;
    for (k in opts) o[k] = opts[k];
    try { a = el.animate(frames, o); } catch (e) {
      o.easing = "ease-out";
      try { a = el.animate(frames, o); } catch (e2) { a = null; }
    }
    if (a && list) list.push(a);
    return a;
  }

  function column(ol) { return getComputedStyle(ol).flexDirection === "column"; }
  function stopsOf(ol) { return Array.prototype.filter.call(ol.children, function (c) { return c.classList.contains("route-stop"); }); }
  function inView(el, below) {
    var r = el.getBoundingClientRect(), vh = window.innerHeight || 800;
    return r.bottom > 0 && r.top < vh + (below || 0);
  }
  function fadeUp(d) { return [{ opacity: 0, translate: "0 " + d + "px" }, { opacity: 1, translate: "0 0" }]; }
  function pop(from) { return [{ opacity: 0, scale: String(from) }, { opacity: 1, scale: "1" }]; }
  function grow(ol) { return [{ scale: column(ol) ? "1 0" : "0 1" }, { scale: "1 1" }]; }

  // §5.4 A — 노선을 역 순서대로 그린다(점이 튀어나오고, 나가는 구간 선이 다음 역까지 자란다).
  function drawRoute(ol, t0, list) {
    var t = tokens(), stops = stopsOf(ol), line = grow(ol);
    stops.forEach(function (s, j) {
      var at = t0 + j * t.stop, last = j === stops.length - 1;
      play(s.querySelector(".route-dot"), pop(last ? 0.2 : 0.4), { duration: t.pop, delay: at, easing: t.springPop }, list);
      play(s.querySelector(".route-name"), fadeUp(4), { duration: t.enter, delay: at + 60, easing: t.out }, list);
      play(s.querySelector(".route-hop"), fadeUp(4), { duration: t.enter, delay: at + 60 + t.draw / 2, easing: t.out }, list);
      play(s.querySelector(".route-line"), line, { duration: t.draw, delay: at + 40, easing: t.inout }, list);
    });
    return list;
  }

  // §5.4 E — 같은 진단의 리포트와 과제 결과 사이를 오갈 때 그 과제 노선의 전환 이름. 그 밖의 이동이면 null.
  function pairName(from, to) {
    var a, b, re = /^\/d\/([^/]+)(?:\/t\/([^/]+))?\/?$/;
    try { from = new URL(from, location.href); to = new URL(to, location.href); } catch (e) { return null; }
    if (from.origin !== to.origin) return null;
    a = from.pathname.match(re); b = to.pathname.match(re);
    if (!a || !b || a[1] !== b[1] || !a[2] === !b[2]) return null;
    return "route-" + (a[2] || b[2]);
  }
  function namedRoute(name) { return name ? document.querySelector('.route[data-vt="' + name + '"]') : null; }

  var drawn = [];
  function drawVisible() {
    var i = 0, t = tokens();
    each(document.querySelectorAll(".route[data-draw]"), function (ol) {
      if (!inView(ol)) return; // 아래쪽 노선은 그려진 채로 둔다(숨겼다 다시 그리는 깜빡임 금지)
      drawn.push({ ol: ol, anims: drawRoute(ol, 120 + i * t.row, []) });
      i += 1;
    });
  }

  // §5.4 D — 첫 화면 높이 안의 [data-enter]·.reveal을 문서 순서대로(최대 8개까지 늦춘다).
  function enter(scope) {
    var t = tokens(), i = 0;
    each(scope.querySelectorAll("[data-enter], .reveal"), function (el) {
      if (!inView(el)) return;
      play(el, fadeUp(t.rise), { duration: t.enter, delay: Math.min(i, 8) * t.stagger, easing: t.out });
      i += 1;
    });
  }
  // 아래쪽 목록(.reveal): 화면에 들어오기 직전에 한 번 올라온다. 아직 안 본 요소를 숨겨 두지 않으므로
  // 전체 화면 캡처·인쇄·검색에는 그대로 보인다(CSS 스크롤 연동을 쓰지 않는 이유).
  function armReveal() {
    if (!("IntersectionObserver" in window)) return;
    var t = tokens();
    var io = new IntersectionObserver(function (entries) {
      var i = 0;
      entries.forEach(function (e) {
        if (!e.isIntersecting) return;
        io.unobserve(e.target);
        play(e.target, fadeUp(t.rise), { duration: t.enter, delay: Math.min(i, 6) * t.stagger, easing: t.out });
        i += 1;
      });
    }, { rootMargin: "0px 0px 12% 0px" });
    each(document.querySelectorAll(".reveal"), function (el) { if (!inView(el)) io.observe(el); });
  }

  // §5.4 B — 히어로 노선 재생: 에이전트 표지가 역에서 역으로 가고, 지나간 뒤로 선이 그려진다. 4.6초 안에 끝나고 멈춘다.
  function stopReplay(fig) {
    (fig._motion || []).forEach(function (a) { a.cancel(); });
    fig._motion = [];
  }
  function replay(fig) {
    var ol = fig.querySelector(".route"), track = fig.querySelector(".replay-track");
    if (!ol || !track) return 0;
    stopReplay(fig);
    var t = tokens(), stops = stopsOf(ol), n = stops.length, list = [];
    if (n < 2) return 0;
    var agent = track.querySelector(".route-agent");
    if (!agent) {
      agent = document.createElement("span");
      agent.className = "route-agent";
      agent.setAttribute("aria-hidden", "true");
      agent.innerHTML = '<span class="route-agent-ping"></span>';
      track.appendChild(agent);
    }
    var ping = agent.firstChild, half = (agent.offsetWidth || 18) / 2, box = track.getBoundingClientRect();
    var pts = stops.map(function (s) {
      var r = s.querySelector(".route-dot").getBoundingClientRect();
      return Math.round(r.left + r.width / 2 - box.left - half) + "px " + Math.round(r.top + r.height / 2 - box.top - half) + "px";
    });

    // 마지막 움직임(종점 스프링)이 4.6초 안에 끝나도록 구간이 많으면 구간 시간을 줄인다(§5.4 B, WCAG 2.2.2)
    var appear = 400, first = appear + 360, ratio = t.hop / (t.hop + t.dwell);
    var step = Math.min(t.hop + t.dwell, (4600 - t.pop - 120 - first) / (n - 2 + ratio));
    var hop = step * ratio;
    var finish = first + (n - 2) * step + hop + 120, total = finish + 240, line = grow(ol);

    stops.forEach(function (s, j) {
      var last = j === n - 1, arrive = j === 0 ? appear : first + (j - 1) * step + hop;
      play(s.querySelector(".route-dot"), pop(last ? 0.2 : 0.4), { duration: t.pop, delay: last ? finish : arrive, easing: t.springPop }, list);
      play(s.querySelector(".route-name"), fadeUp(4), { duration: t.enter, delay: arrive, easing: t.out }, list);
      if (!last) {
        var go = first + j * step;
        play(s.querySelector(".route-line"), line, { duration: hop, delay: go, easing: t.inout }, list);
        play(s.querySelector(".route-hop"), fadeUp(4), { duration: t.enter, delay: go + hop * 0.3, easing: t.out }, list);
      }
      // 역에 닿는 순간 고리가 한 번 퍼진다. 기다리는 동안 보이면 안 되므로 fill 없음
      if (j > 0) play(ping, [{ opacity: 0.6, scale: "1" }, { opacity: 0, scale: "2.4" }], { duration: 600, delay: arrive, easing: t.out, fill: "none" }, list);
    });

    var frames = [];
    var key = function (ms, props, easing) { props.offset = ms / total; if (easing) props.easing = easing; frames.push(props); };
    key(0, { translate: pts[0], opacity: 0, scale: "0.4" });
    key(appear, { translate: pts[0], opacity: 0, scale: "0.4" }, t.out);
    key(appear + 240, { translate: pts[0], opacity: 1, scale: "1" });
    for (var j = 0; j < n - 1; j++) {
      key(first + j * step, { translate: pts[j], opacity: 1, scale: "1" }, t.inout);
      key(first + j * step + hop, { translate: pts[j + 1], opacity: 1, scale: "1" });
    }
    key(finish, { translate: pts[n - 1], opacity: 1, scale: "1" }, t.easeIn);
    key(total, { translate: pts[n - 1], opacity: 0, scale: "0.6" });
    play(agent, frames, { duration: total, easing: "linear", fill: "none" }, list);
    play(fig.querySelector(".replay-result"), [{ opacity: 0 }, { opacity: 1 }], { duration: t.enter, delay: finish + 120, easing: t.out }, list);

    fig._motion = list;
    var end = Math.round(Math.max(total, finish + t.pop, finish + 120 + t.enter));
    fig.dataset.replayMs = String(end);
    return end;
  }
  function armReplay(fig, late) {
    var again = fig.querySelector("[data-replay-again]"), width = window.innerWidth, started = false;
    var go = function () {
      if (started) return;
      started = true;
      replay(fig);
      if (again) again.hidden = false;
    };
    if (again) again.addEventListener("click", function () { replay(fig); });
    // 폭이 바뀌면 역 위치가 달라지므로 재생을 멈추고 최종 상태로(휴대폰 주소창이 접히는 높이 변화는 무시)
    window.addEventListener("resize", function () { if (window.innerWidth !== width) { width = window.innerWidth; stopReplay(fig); } });
    // 이미 그려진 화면(late): 경계 근처 그림도 다시 그리지 않는다. 글꼴이 늦게 적용되면 처음엔 화면 밖으로 재었다가
    // 곧 화면 안으로 올라와, 아래 감시가 보이는 그림을 다시 그리던 문제(D-059 홈 시작 방법 추가로 그림이 경계에 걸림)
    if (late && inView(fig, (window.innerHeight || 800) * 0.25)) { if (again) again.hidden = false; return; }
    if (inView(fig) && !document.hidden) { go(); return; }
    if (!("IntersectionObserver" in window)) { if (again) again.hidden = false; return; }
    // 화면에 들어오기 조금 전에 시작해, 다 그려진 노선이 보였다가 사라지는 일이 없게 한다
    var io = new IntersectionObserver(function (entries) {
      if (document.hidden || !entries.some(function (e) { return e.isIntersecting; })) return;
      io.disconnect();
      go();
    }, { rootMargin: "0px 0px 160px 0px" });
    io.observe(fig);
  }

  // §5.4 C — 수행 중 본문을 바꿀 때: 바뀌기 전 모습을 적어 두고, 바뀐 곳만 움직인다.
  function snapshot(scope) {
    var s = { stops: {}, status: {}, progress: null, stages: [] };
    each(scope.querySelectorAll("[data-task]"), function (li) {
      s.stops[li.dataset.task] = li.querySelectorAll(".route-stop").length;
      s.status[li.dataset.task] = li.dataset.status;
    });
    var bar = scope.querySelector(".progress-bar [data-p]");
    if (bar) s.progress = parseFloat(bar.dataset.p);
    each(scope.querySelectorAll(".stage"), function (el) { s.stages.push(el.classList.contains("stage-done")); });
    return s;
  }
  function settle(scope, before) {
    if (still() || !before) return;
    var t = tokens();
    each(scope.querySelectorAll("[data-task]"), function (li) {
      var id = li.dataset.task, had = before.stops[id] || 0, ol = li.querySelector(".route");
      if (ol) {
        var stops = stopsOf(ol), line = grow(ol), from = column(ol) ? "0 -10px" : "-10px 0";
        for (var j = had; j < stops.length; j++) {
          var delay = (j - had) * t.stagger;
          play(stops[j], [{ opacity: 0, translate: from }, { opacity: 1, translate: "0 0" }], { duration: t.soft, delay: delay, easing: t.springSoft });
          if (j > 0) play(stops[j - 1].querySelector(".route-line"), line, { duration: t.draw, delay: delay, easing: t.inout });
        }
      }
      if (before.status[id] !== undefined && before.status[id] !== li.dataset.status) {
        play(li.querySelector(".run-task-status"), fadeUp(6), { duration: t.state, easing: t.out });
        if (li.dataset.status === "done" && ol) play(ol.querySelector(".route-end .route-dot"), pop(0.2), { duration: t.pop, easing: t.springPop });
      }
    });
    var bar = scope.querySelector(".progress-bar [data-p]");
    if (bar && before.progress !== null) {
      var p = parseFloat(bar.dataset.p);
      if (p !== before.progress) play(bar, [{ scale: before.progress + " 1" }, { scale: p + " 1" }], { duration: t.soft, easing: t.springSoft });
    }
    each(scope.querySelectorAll(".stage"), function (el, i) {
      if (el.classList.contains("stage-done") && before.stages[i] === false) {
        play(el.querySelector(".stage-mark"), pop(0.4), { duration: t.pop, easing: t.springPop });
      }
    });
  }

  // 전환 이름은 누른 과제의 노선에만, 전환하는 동안만 붙인다. 늘 붙여 두면 다른 줄의 노선까지 따로 떠서
  // 새 화면 위에 겹쳐 보였다(2026-10-31 프레임 확인).
  // 전환 객체를 읽으면 브라우저가 약속(promise)을 만든다. 전환이 취소되는 이동(POST 제출 뒤 이동 등)에서는 그 약속이
  // 거부되고, 받는 곳이 없으면 오류로 찍힌다(2026-10-31 실측). 이동은 전환 없이 그대로 진행되므로 거부만 받아 둔다.
  function quiet(vt) {
    var ignore = function () {};
    ["ready", "finished", "updateCallbackDone"].forEach(function (k) { if (vt[k] && vt[k].catch) vt[k].catch(ignore); });
    return vt;
  }
  // 같은 경로를 다시 읽을 때(진단 상태가 바뀌어 다시 읽기, 멈추기·시작 뒤 같은 화면으로 돌아오기)는 전환하지 않는다.
  // 배치가 통째로 바뀌는데 이전·새 화면을 0.2초 겹쳐 보이면 깨진 화면처럼 보였다(2026-11-01 캡처, D-040).
  function samePath(a, b) { try { return new URL(a, location.href).pathname === new URL(b, location.href).pathname; } catch (x) { return false; } }
  addEventListener("pageswap", function (e) {
    if (!e.viewTransition) return;
    quiet(e.viewTransition);
    if (e.activation && e.activation.entry && samePath(e.activation.entry.url, location.href)) { e.viewTransition.skipTransition(); return; }
    var el = e.activation && e.activation.entry ? namedRoute(pairName(location.href, e.activation.entry.url)) : null;
    if (el) el.style.viewTransitionName = el.dataset.vt;
  });
  // 새 화면: 첫 그리기 직전에 온다. 옮겨 온 노선은 이미 움직였으므로 다시 그리지 않는다(취소는 첫 그리기 전이라 보이지 않는다).
  // 이 스크립트보다 먼저 왔으면 <head>가 보관해 둔 이벤트(window.__detourReveal)를 이어받는다(실측: 리포트에서 43ms, 스크립트 118ms).
  function onReveal(e) {
    if (!e || !e.viewTransition) return;
    quiet(e.viewTransition);
    var nav = window.navigation && window.navigation.activation;
    if (nav && nav.from && samePath(nav.from.url, location.href)) { e.viewTransition.skipTransition(); return; }
    var el = namedRoute(pairName(nav && nav.from ? nav.from.url : document.referrer, location.href));
    if (!el) return;
    el.style.viewTransitionName = el.dataset.vt;
    drawn.forEach(function (d) { if (d.ol === el) d.anims.forEach(function (a) { a.cancel(); }); });
    var clear = function () { el.style.viewTransitionName = ""; };
    e.viewTransition.finished.then(clear, clear);
  }
  addEventListener("pagereveal", onReveal);

  // 이 스크립트보다 첫 그리기가 먼저 끝났으면(기기가 바쁠 때) 화면이 이미 다 보였다: 첫 화면 높이 안의 움직임은
  // 건너뛰고(숨겼다 다시 그리는 깜빡임 방지), 재생은 "다시 재생" 버튼으로만. 판단은 실제 페인트 기록으로 한다 —
  // pagereveal은 그리기 전에도 온다(위 실측).
  var late = !!(window.performance && performance.getEntriesByType && performance.getEntriesByType("paint").length);
  if (!still()) {
    if (!late) {
      enter(document);
      drawVisible();
    }
    armReveal();
    var fig = document.querySelector("[data-replay]");
    if (fig) armReplay(fig, late);
  }
  onReveal(window.__detourReveal);

  return { snapshot: snapshot, settle: settle, replay: replay, drawRoute: drawRoute, still: still };
})();
