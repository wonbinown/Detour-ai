// 사이트 진단 화면: 진행 중이면 상태를 주기적으로 확인하고, 바뀌었을 때만 본문을 서버에서 다시 그려 바꾼다.
// 가짜 진행률은 만들지 않는다. 화면에 보이는 값은 모두 서버가 저장한 진단 기록이다.
(function () {
  var body = document.getElementById("diagnosis-body");
  if (body && body.dataset.poll) {
    var api = body.dataset.poll;
    var revision = body.dataset.revision;
    var delay = 2000;
    var failures = 0;

    var refresh = function () {
      return fetch(window.location.pathname, { headers: { "X-Partial": "body" }, cache: "no-store" })
        .then(function (r) { return r.ok ? r.text() : Promise.reject(r.status); })
        .then(function (html) { body.innerHTML = html; bindReview(); });
    };

    var tick = function () {
      fetch(api, { cache: "no-store" })
        .then(function (r) { return r.ok ? r.json() : Promise.reject(r.status); })
        .then(function (state) {
          failures = 0;
          var changed = String(state.revision) !== String(revision);
          revision = state.revision;
          var next = state.active ? function () { setTimeout(tick, delay); } : function () {};
          if (!changed) { next(); return; }
          if (!state.active) {
            // 준비가 끝나거나 진단이 끝나면 화면 구조가 바뀌므로 전체를 다시 읽는다(단계 표시·제목 포함).
            window.location.reload();
            return;
          }
          refresh().then(next, next);
        })
        .catch(function () {
          failures += 1;
          setTimeout(tick, Math.min(delay * (failures + 1), 15000));
        });
    };
    setTimeout(tick, delay);
  }

  // 과제 검토: 켠 과제 수를 세어 보여 주고, 0개이거나 최대를 넘으면 시작 버튼을 막는다.
  function bindReview() {
    var form = document.getElementById("task-review");
    if (!form || form.dataset.bound) return;
    form.dataset.bound = "1";
    var max = parseInt(form.dataset.max || "5", 10);
    var counter = form.querySelector("[data-count]");
    var button = form.querySelector("button[type=submit]");
    var update = function () {
      var on = form.querySelectorAll("input[name=enabled]:checked").length;
      var added = Array.prototype.filter.call(form.querySelectorAll("input[name=new_goal]"), function (i) {
        return i.value.trim().length > 0;
      }).length;
      var total = on + added;
      if (counter) counter.textContent = String(total);
      button.disabled = total === 0 || total > max;
      button.title = total === 0 ? "과제를 하나 이상 켜 주세요" : (total > max ? "최대 " + max + "개까지 수행할 수 있습니다" : "");
    };
    form.addEventListener("input", update);
    form.addEventListener("change", update);
    form.addEventListener("submit", function () { button.disabled = true; button.textContent = "시작하는 중…"; });
    update();
  }
  bindReview();
})();
