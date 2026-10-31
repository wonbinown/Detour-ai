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
    var max = parseInt(form.dataset.max || "5", 10);
    var counter = form.querySelector("[data-count]");
    var hint = form.querySelector("[data-hint]");
    var button = form.querySelector("button[type=submit]");
    var update = function () {
      var on = form.querySelectorAll("input[name=enabled]:checked").length;
      var added = Array.prototype.filter.call(form.querySelectorAll("input[name=new_goal]"), function (i) {
        return i.value.trim().length > 0;
      }).length;
      var total = on + added;
      if (counter) counter.textContent = String(total);
      var reason = total === 0 ? "수행할 과제를 하나 이상 켜거나 직접 적어 주세요."
        : (total > max ? "한 번에 최대 " + max + "개까지 수행할 수 있습니다. " + (total - max) + "개를 끄거나 지워 주세요." : "");
      button.disabled = reason !== "";
      if (hint) { hint.textContent = reason; hint.hidden = reason === ""; }
    };
    form.addEventListener("input", update);
    form.addEventListener("change", update);
    form.addEventListener("submit", function () { button.disabled = true; button.textContent = "시작하는 중…"; });
    update();
  }
  bindReview();
  if (body) announce();
})();
