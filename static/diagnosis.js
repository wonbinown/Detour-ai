// 사이트 진단 화면: 진행 중이면 상태를 주기적으로 확인하고, 바뀌었을 때만 본문을 서버에서 다시 그려 바꾼다.
// 가짜 진행률은 만들지 않는다. 화면에 보이는 값은 모두 서버가 저장한 진단 기록이다.
// 본문을 바꿀 때 키보드 초점을 되살리고, 진행 상황은 본문 밖의 낭독 영역으로 알린다(R1 독립 검토).
(function () {
  var body = document.getElementById("diagnosis-body");
  var announcer = document.getElementById("diagnosis-announcer");

  function announce() {
    var chip = body && body.querySelector("[data-announce]");
    if (announcer && chip && announcer.textContent !== chip.dataset.announce) {
      announcer.textContent = chip.dataset.announce;
    }
  }

  // D-108: 서버 기록이 그대로여도 시각은 흐른다. 경과 시간·'마지막 기록 N초 전'·'N초째'를 브라우저가 1초마다 올린다.
  // 본문은 다시 그려질 때 통째로 바뀌므로 매번 다시 찾는다.
  var loadedAt = Date.now();
  function fmt(sec) { return sec >= 60 ? Math.floor(sec / 60) + "분 " + (sec % 60) + "초" : sec + "초"; }
  function since(iso) { var t = Date.parse(iso); return isNaN(t) ? null : Math.max(0, Math.round((Date.now() - t) / 1000)); }
  function tickClock() {
    document.querySelectorAll("[data-elapsed]").forEach(function (el) {
      if (!el.dataset.base) { el.dataset.base = el.dataset.elapsed; el.dataset.at = String(Date.now()); }
      el.textContent = fmt(parseInt(el.dataset.base, 10) + Math.round((Date.now() - parseInt(el.dataset.at, 10)) / 1000));
    });
    document.querySelectorAll("[data-since]").forEach(function (el) {
      var s = since(el.dataset.since); if (s === null) return;
      el.textContent = s < 60 ? s + "초 전" : Math.floor(s / 60) + "분 전";
    });
    document.querySelectorAll("[data-since-count]").forEach(function (el) {
      var s = since(el.dataset.sinceCount); if (s !== null) el.textContent = "· " + s + "초째";
    });
  }
  if (document.querySelector("[data-elapsed], [data-since], [data-since-count]") || (body && body.dataset.poll)) {
    tickClock();
    setInterval(tickClock, 1000);
  }

  if (body && body.dataset.poll) {
    var api = body.dataset.poll;
    var revision = body.dataset.revision;
    var delay = 2000;
    var failures = 0;

    var refresh = function () {
      var active = document.activeElement;
      var focusId = active && body.contains(active) && active.id ? active.id : null;
      return fetch(window.location.pathname, { headers: { "X-Partial": "body" }, cache: "no-store" })
        .then(function (r) { return r.ok ? r.text() : Promise.reject(r.status); })
        .then(function (html) {
          // 바뀌기 전 모습을 적어 두고, 새 본문에서 바뀐 곳만 움직인다(새 역, 상태, 진행 막대 — motion.js)
          var before = window.DetourMotion ? window.DetourMotion.snapshot(body) : null;
          body.innerHTML = html;
          if (before) window.DetourMotion.settle(body, before);
          if (focusId) {
            var again = document.getElementById(focusId);
            if (again) again.focus({ preventScroll: true });
          }
          bindReview();
          announce();
        });
    };

    var tick = function () {
      fetch(api, { cache: "no-store" })
        .then(function (r) { return r.ok ? r.json() : Promise.reject(r.status); })
        .then(function (state) {
          failures = 0;
          var next = function () { if (state.active) setTimeout(tick, delay); };
          if (String(state.revision) === String(revision)) { next(); return; }
          if (!state.active) {
            // 준비가 끝나거나 진단이 끝나면 화면 구조가 바뀌므로 전체를 다시 읽는다(단계 표시·제목 포함).
            // reload()는 화면 전환 대상이 아니라 브라우저가 전환을 취소하며 오류를 남겼다 — 같은 주소로 바꿔 읽는다(D-026).
            window.location.replace(window.location.href);
            return;
          }
          // 다시 그리기에 성공했을 때만 revision을 넘긴다(실패하면 다음 확인에서 다시 시도)
          refresh().then(function () { revision = state.revision; next(); }, function () { setTimeout(tick, delay * 2); });
        })
        .catch(function () {
          failures += 1;
          setTimeout(tick, Math.min(delay * (failures + 1), 15000));
        });
    };
    setTimeout(tick, delay);
  }

  // 과제 검토: 켠 과제 수를 세어 보여 주고, 0개이거나 최대를 넘으면 시작 버튼을 막고 이유를 화면에 쓴다.
  function bindReview() {
    var form = document.getElementById("task-review");
    if (!form || form.dataset.bound) return;
    form.dataset.bound = "1";
    // D-108: 과제 문장 칸은 내용만큼 늘어난다(한 줄 칸에서 긴 과제 끝이 안 보이던 문제). 과제는 한 문장이라 Enter로 줄을 바꾸지 않는다
    form.querySelectorAll("textarea[data-autogrow]").forEach(function (t) {
      var grow = function () { t.style.height = "auto"; t.style.height = t.scrollHeight + "px"; };
      t.addEventListener("input", grow);
      t.addEventListener("keydown", function (e) { if (e.key === "Enter") e.preventDefault(); });
      grow();
    });
    var max = parseInt(form.dataset.max || "5", 10);
    var counter = form.querySelector("[data-count]");
    var hint = form.querySelector("[data-hint]");
    var button = form.querySelector("button[type=submit]");
    var update = function () {
      var on = form.querySelectorAll("input[name=enabled]:checked").length;
      var added = Array.prototype.filter.call(form.querySelectorAll("[name=new_goal]"), function (i) {
        return i.value.trim().length > 0;
      }).length;
      var total = on + added;
      if (counter) counter.textContent = String(total);
      if (!form.dataset.sending) button.textContent = "과제 " + total + "개 실행";
      var reason = total === 0 ? "수행할 과제를 하나 이상 켜거나 직접 적어 주세요."
        : (total > max ? "한 번에 최대 " + max + "개까지 수행할 수 있습니다. " + (total - max) + "개를 끄거나 지워 주세요." : "");
      button.disabled = reason !== "";
      if (hint) { hint.textContent = reason; hint.hidden = reason === ""; }
    };
    form.addEventListener("input", update);
    form.addEventListener("change", update);
    // 실행 전 확인(D-033): 대화상자에서 ‘실행 시작’을 눌러야 보낸다. dialog를 못 쓰는 브라우저는 바로 보낸다
    var dlg = document.getElementById("run-confirm");
    form.addEventListener("submit", function (e) {
      if (dlg && typeof dlg.showModal === "function" && !form.dataset.confirmed) {
        e.preventDefault();
        var n = dlg.querySelector("[data-confirm-count]");
        if (n && counter) n.textContent = counter.textContent;
        dlg.showModal();
        return;
      }
      form.dataset.sending = "1"; button.disabled = true; button.textContent = "시작하는 중…";
    });
    if (dlg) {
      dlg.querySelector("[data-cancel]").addEventListener("click", function () { dlg.close(); });
      dlg.addEventListener("close", function () { if (!form.dataset.confirmed) button.focus(); });
      dlg.querySelector("[data-confirm]").addEventListener("click", function () {
        form.dataset.confirmed = "1"; dlg.close();
        if (form.requestSubmit) form.requestSubmit(button); else form.submit();
      });
    }
    // 과제 번호 표시(D-074): 과제를 가리키거나 초점이 들어오면 첫 화면의 같은 번호 칸을 강조한다(근거가 기록된 과제만)
    var pick = document.getElementById("task-pick");
    if (pick) {
      var mark = function (no) {
        pick.querySelectorAll("[data-mark-task]").forEach(function (m) { m.classList.toggle("is-on", no !== null && m.dataset.markTask === no); });
        pick.querySelectorAll("[data-why-no]").forEach(function (w) { w.classList.toggle("is-on", no !== null && w.dataset.whyNo === no); });
      };
      var from = function (e) { var li = e.target.closest && e.target.closest("[data-task-no]"); if (li) mark(li.dataset.taskNo); };
      form.addEventListener("mouseover", from);
      form.addEventListener("focusin", from);
      form.addEventListener("mouseleave", function () { mark(null); });
    }
    // 검증에서 빠진 과제(D-090): 문장을 고치면 자동으로 켜고, 원래 문장으로 되돌리면 끈다(그대로는 서버가 받지 않는다)
    form.querySelectorAll("[data-rewrite]").forEach(function (li) {
      var goal = li.querySelector(".task-goal");
      var box = li.querySelector("input[name=enabled]");
      var msg = li.querySelector("[data-rewrite-msg]");
      var ok = li.querySelector("[data-rewrite-ok]");
      var norm = function (s) { return s.replace(/\s+/g, " ").trim(); };
      var sync = function () {
        var changed = norm(goal.value) !== "" && norm(goal.value) !== norm(li.dataset.original || "");
        box.checked = changed;
        if (msg) msg.hidden = changed;
        if (ok) ok.hidden = !changed;
      };
      goal.addEventListener("input", sync);
      box.addEventListener("change", function () {
        if (box.checked && norm(goal.value) === norm(li.dataset.original || "")) { box.checked = false; goal.focus(); goal.select(); }
      });
      var btn = li.querySelector("[data-rewrite-btn]");
      if (btn) btn.addEventListener("click", function () { goal.focus(); goal.select(); });
    });
    // 직접 과제 추가: 버튼을 누르면 입력칸을 연다(입력칸 이름·전송은 그대로)
    var addBtn = form.querySelector("[data-add-task]");
    var addBox = form.querySelector("[data-task-add]");
    if (addBtn && addBox) {
      addBtn.addEventListener("click", function () {
        addBox.hidden = false; addBtn.setAttribute("aria-expanded", "true"); addBtn.hidden = true;
        var first = addBox.querySelector("input"); if (first) first.focus();
      });
    }
    update();
  }
  bindReview();

  // 과제 검토의 두 보기(D-074): '과제 선택'(기본)과 '첫 화면 점검'. JS가 없으면 두 보기가 차례로 모두 보인다
  function bindTabs() {
    var root = document.querySelector("[data-tr]");
    if (!root || root.dataset.bound) return;
    root.dataset.bound = "1";
    var tabs = Array.prototype.slice.call(root.querySelectorAll("[data-tr-tab]"));
    if (!tabs.length) return;
    root.classList.add("tr-js");
    var select = function (tab, focus) {
      tabs.forEach(function (t) {
        var on = t === tab, panel = document.getElementById(t.getAttribute("aria-controls"));
        t.setAttribute("aria-selected", on ? "true" : "false");
        t.tabIndex = on ? 0 : -1;
        if (panel) panel.hidden = !on;
      });
      if (focus) tab.focus();
    };
    var byHash = function (hash) { return tabs.filter(function (t) { return t.getAttribute("href") === hash; })[0]; };
    select(byHash(window.location.hash) || tabs[0], false);
    tabs.forEach(function (t, i) {
      t.addEventListener("keydown", function (e) {
        var k = e.key === "ArrowRight" ? 1 : (e.key === "ArrowLeft" ? -1 : 0);
        if (k) { e.preventDefault(); select(tabs[(i + k + tabs.length) % tabs.length], true); }
      });
    });
    // 탭과, 같은 보기로 가는 다른 링크(#quick-check 등) 모두 보기를 바꾼다
    document.addEventListener("click", function (e) {
      var a = e.target.closest && e.target.closest("a[href^='#']");
      var tab = a && byHash(a.getAttribute("href"));
      if (!tab) return;
      e.preventDefault();
      select(tab, a !== tab);
      if (history.replaceState) history.replaceState(null, "", tab.getAttribute("href"));
    });
    // 점검 항목을 펼치면 그 항목의 근거 위치만 스크린샷에 같은 번호로 표시한다
    var check = document.getElementById("quick-check");
    if (check) {
      var sync = function () {
        var open = Array.prototype.map.call(check.querySelectorAll("details[data-check-item][open]"), function (d) { return d.dataset.checkItem; });
        check.querySelectorAll("[data-mark-check]").forEach(function (m) { m.hidden = open.indexOf(m.dataset.markCheck) < 0; });
      };
      check.querySelectorAll("details[data-check-item]").forEach(function (d) { d.addEventListener("toggle", sync); });
      sync();
    }
  }
  bindTabs();
  if (body) announce();
})();
