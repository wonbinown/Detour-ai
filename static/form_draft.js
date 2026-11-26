/* 로그인으로 튕겨도 쓰던 글이 남도록(D-093). POST 폼의 글자 칸을 이 탭(sessionStorage)에 잠시 두고, 같은 화면으로 돌아오면 빈 칸에만 채운다.
   로그인한 상태로 제출하면 지운다. 비밀번호 칸이 있는 폼·파일·숨김 칸은 저장하지 않는다. 하루 지나면 버린다. */
(function () {
  "use strict";
  var me = document.currentScript, loggedIn = me && me.dataset.user === "1", DAY = 864e5, store;
  try { store = window.sessionStorage; store.getItem("x"); } catch (e) { return; }
  var TEXT = /^(text|url|email|search|tel|number)$/;
  Array.prototype.forEach.call(document.querySelectorAll("form"), function (form, idx) {
    if ((form.getAttribute("method") || "").toLowerCase() !== "post" || form.hasAttribute("data-no-draft") || form.id === "hf") return;
    if (form.querySelector('input[type="password"]')) return;
    var key = "fd:" + location.pathname + ":" + (form.getAttribute("action") || "") + ":" + idx;
    var fields = Array.prototype.filter.call(form.elements, function (el) {
      return el.name && (el.tagName === "TEXTAREA" || (el.tagName === "INPUT" && TEXT.test(el.type || "text")));
    });
    if (!fields.length) return;
    try {
      var d = JSON.parse(store.getItem(key) || "null");
      if (d && Date.now() - d.at < DAY) {
        fields.forEach(function (el) {
          var v = d.v[el.name];
          if (typeof v === "string" && v && !el.value) { el.value = v; el.dispatchEvent(new Event("input", { bubbles: true })); }
        });
      } else if (d) store.removeItem(key);
    } catch (e) { /* 깨진 값은 무시 */ }
    var save = function () {
      var v = {}, any = false;
      fields.forEach(function (el) { if (el.value) { v[el.name] = el.value.slice(0, 20000); any = true; } });
      try { any ? store.setItem(key, JSON.stringify({ at: Date.now(), v: v })) : store.removeItem(key); } catch (e) { /* 저장 공간 없음 */ }
    };
    form.addEventListener("input", save);
    form.addEventListener("submit", function () { if (loggedIn) { try { store.removeItem(key); } catch (e) { /* 무시 */ } } else save(); });
  });
})();
