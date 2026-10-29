// Web UI MVP v0.1 — 최소 JS. 폼 제출 시 처리 중 상태 문구만 보여주고,
// 실제 요청은 그대로 native form submit으로 보낸다(fetch/AJAX 없음,
// WebSocket/폴링 없음 — Flask MVP 수준의 가장 단순한 방법).
function showProcessing(form, panelId, lines) {
  var panel = document.getElementById(panelId);
  if (!panel) {
    return true;
  }
  form.classList.add("hidden");
  var html = '<p class="spinner">처리 중입니다. 잠시만 기다려주세요...</p><ol>';
  for (var i = 0; i < lines.length; i++) {
    html += "<li>" + lines[i] + "</li>";
  }
  html += "</ol>";
  panel.innerHTML = html;
  panel.classList.remove("hidden");
  // 단계 표시를 다음 단계로 옮긴다(서버 응답이 올 때까지 사용자가 어디에 있는지 보이게).
  var current = document.querySelector(".flow li[aria-current]");
  if (current && current.nextElementSibling) {
    current.classList.remove("now");
    current.classList.add("done");
    current.removeAttribute("aria-current");
    current.nextElementSibling.classList.add("now");
    current.nextElementSibling.setAttribute("aria-current", "step");
  }
  return true; // 네이티브 form submit을 막지 않는다.
}
