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
  return true; // 네이티브 form submit을 막지 않는다.
}
