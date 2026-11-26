/* 사람이 먼저 만드는 챌린지 편집기(CHALLENGE-03, D-083).
   화면: 올리기(줄이기·이미지 정보 지우기) → 순서 바꾸기 → 화면마다 누른 곳 네모(✔·순번, 옮기기·크기) → 가리기 → 미리 플레이 → 제출.
   좌표는 모두 '올릴 이미지'의 원본 픽셀이다(플레이 화면도 원본 픽셀로 맞는지 본다). */
(function () {
  "use strict";
  var form = document.getElementById("hf");
  if (!form) return;
  var MAX = +form.dataset.maxPages, MIN = +form.dataset.minPages, MAX_BYTES = +form.dataset.maxImage;
  var MAX_W = 1600, MIN_SIDE = 200, TOL = 4;
  var pages = [], cur = 0, mode = "mark", drag = null, seq = 0;
  var $ = function (id) { return document.getElementById(id); };
  var stage = $("hf-stage"), canvas = $("hf-canvas"), ctx = canvas.getContext("2d"), boxEl = $("hf-box"), note = $("hf-note");

  // ── 이미지 처리: 가로 1600px 이하로 다시 그려 이미지 정보(EXIF 등)를 버린다 ──
  function fromImage(img) {
    var s = Math.min(1, MAX_W / img.naturalWidth), c = document.createElement("canvas");
    c.width = Math.round(img.naturalWidth * s); c.height = Math.round(img.naturalHeight * s);
    c.getContext("2d").drawImage(img, 0, 0, c.width, c.height);
    return c;
  }
  function loadImage(src) {
    return new Promise(function (ok, no) { var i = new Image(); i.onload = function () { ok(i); }; i.onerror = no; i.src = src; });
  }
  function addPage(c, box, text) {
    pages.push({ id: ++seq, canvas: c, w: c.width, h: c.height, masks: [], box: box || null, note: text || "", hist: [],
                 thumb: c.toDataURL("image/jpeg", 0.5) });
  }
  function addFiles(files) {
    var list = Array.prototype.slice.call(files).filter(function (f) { return /^image\/(png|jpeg|webp)$/.test(f.type); });
    if (pages.length + list.length > MAX) { err(MAX + "장까지만 올릴 수 있습니다."); list = list.slice(0, MAX - pages.length); }
    return list.reduce(function (p, f) {
      return p.then(function () {
        var url = URL.createObjectURL(f);
        return loadImage(url).then(function (img) {
          URL.revokeObjectURL(url);
          if (img.naturalWidth < MIN_SIDE || img.naturalHeight < MIN_SIDE) { err("‘" + f.name + "’은(는) 너무 작습니다(가로·세로 " + MIN_SIDE + "px 이상)."); return; }
          addPage(fromImage(img));
        }, function () { err("‘" + f.name + "’을(를) 읽지 못했습니다."); });
      });
    }, Promise.resolve()).then(function () { if (pages.length && cur >= pages.length) cur = pages.length - 1; refresh(); });
  }

  // ── 썸네일: 선택·삭제·끌어서 순서 바꾸기 ──
  function thumbs() {
    var ol = $("hf-thumbs"); ol.innerHTML = "";
    pages.forEach(function (p, i) {
      var li = document.createElement("li"), last = i === pages.length - 1;
      li.draggable = true; li.dataset.i = i; li.className = (i === cur ? "on " : "") + (p.box ? "done" : "todo");
      li.innerHTML = '<button type="button" class="hf-th-pick" aria-label="' + (i + 1) + '번째 화면 표시하기"><img alt="" src="' + p.thumb + '"></button>' +
        '<span class="hf-th-no">' + (i + 1) + "/" + pages.length + (last ? " 도착" : "") + (p.w < 900 ? " · 모바일" : "") + "</span>" +
        '<span class="hf-th-st">' + (p.box ? "✔ 표시함" : "표시 전") + "</span>" +
        '<button type="button" class="hf-th-del" aria-label="' + (i + 1) + '번째 화면 지우기">✕</button>' +
        '<span class="hf-th-move"><button type="button" class="hf-th-l" aria-label="' + (i + 1) + '번째 화면을 앞으로"' + (i ? "" : " disabled") + '>‹</button>' +
        '<button type="button" class="hf-th-r" aria-label="' + (i + 1) + '번째 화면을 뒤로"' + (last ? " disabled" : "") + '>›</button></span>';
      li.querySelector(".hf-th-pick").onclick = function () { go(i); };
      li.querySelector(".hf-th-l").onclick = function () { moveTo(i, i - 1); };
      li.querySelector(".hf-th-r").onclick = function () { moveTo(i, i + 1); };
      li.querySelector(".hf-th-del").onclick = function () { pages.splice(i, 1); if (cur >= pages.length) cur = Math.max(0, pages.length - 1); refresh(); };
      li.ondragstart = function (e) { e.dataTransfer.setData("text/plain", String(i)); li.classList.add("drag"); };
      li.ondragend = function () { li.classList.remove("drag"); };
      li.ondragover = function (e) { e.preventDefault(); };
      li.ondrop = function (e) {
        e.preventDefault();
        var from = +e.dataTransfer.getData("text/plain"), to = i;
        if (isNaN(from) || from === to) return;
        moveTo(from, to);
      };
      ol.appendChild(li);
    });
  }
  function moveTo(from, to) {  // 순서 바꾸기(버튼·끌기 공통). 표시(네모)는 화면을 따라간다
    if (to < 0 || to >= pages.length || from === to) return;
    var moved = pages.splice(from, 1)[0]; pages.splice(to, 0, moved); cur = to; refresh();
    var b = document.querySelector('#hf-thumbs li[data-i="' + to + '"] ' + (to < from ? ".hf-th-l" : ".hf-th-r"));
    if (b && !b.disabled) b.focus();
  }

  // ── 무대: 화면 + 가린 곳 + 네모 ──
  function scale() { var p = pages[cur]; return p ? canvas.clientWidth / p.w : 1; }
  function draw() {
    var p = pages[cur];
    stage.classList.toggle("empty", !p); stage.classList.toggle("masking", mode === "mask");
    if (!p) { boxEl.hidden = true; canvas.width = 0; canvas.height = 0; return; }
    canvas.width = p.w; canvas.height = p.h;
    ctx.drawImage(p.canvas, 0, 0);
    ctx.fillStyle = "#8A8D88";
    p.masks.forEach(function (m) { ctx.fillRect(m[0], m[1], m[2], m[3]); });
    if (drag && drag.kind === "mask") { ctx.fillStyle = "rgba(138,141,136,.7)"; ctx.fillRect(drag.r[0], drag.r[1], drag.r[2], drag.r[3]); }
    var last = cur === pages.length - 1;
    if (p.box) {
      var s = scale();
      boxEl.hidden = false; boxEl.classList.toggle("arrive", last);
      boxEl.style.left = p.box[0] * s + "px"; boxEl.style.top = p.box[1] * s + "px";
      boxEl.style.width = p.box[2] * s + "px"; boxEl.style.height = p.box[3] * s + "px";
      boxEl.querySelector(".hf-badge").textContent = last ? "✔ 도착(답)" : "✔ " + (cur + 1);
    } else boxEl.hidden = true;
  }
  function refresh() {
    var p = pages[cur], last = cur === pages.length - 1;
    $("hf-pos").textContent = p ? (cur + 1) + " / " + pages.length + (last ? " · 도착 화면" : "") : "화면을 올려 주세요";
    $("hf-hint").textContent = !p ? "" : mode === "mask" ? "가릴 부분을 끌어서 네모를 그리세요. 올릴 때 회색으로 칠해집니다." :
      last ? "도착 화면입니다. 답이 보이는 곳(예: 요금표, 영업시간)을 누르고 네모를 맞추세요." :
      "이 화면에서 다음으로 누른 곳을 누르세요. ✔와 순번이 붙은 네모가 생기고, 끌어서 옮기거나 오른쪽 아래 모서리로 크기를 맞춥니다.";
    $("hf-note-label").firstChild.textContent = last ? "도착 화면 메모 " : "이 화면 메모 ";
    note.value = p ? p.note : ""; note.disabled = !p;
    $("hf-prev").disabled = !p || cur === 0; $("hf-next").disabled = !p || last;
    var miss = pages.map(function (q, i) { return q.box ? null : i + 1; }).filter(Boolean);
    $("hf-missing").textContent = pages.length && miss.length ? miss.join(", ") + "번째 화면에 아직 표시가 없습니다." : "";
    $("hf-thumbs-help").hidden = !pages.length;
    thumbs(); draw();
  }
  function go(i) { if (i >= 0 && i < pages.length) { cur = i; refresh(); } }
  function save(p) { p.hist.push(JSON.stringify({ box: p.box, masks: p.masks })); if (p.hist.length > 50) p.hist.shift(); }
  function undo() {
    var p = pages[cur]; if (!p || !p.hist.length) return;
    var s = JSON.parse(p.hist.pop()); p.box = s.box; p.masks = s.masks; refresh();
  }
  function pt(e) {
    var r = canvas.getBoundingClientRect(), p = pages[cur];
    return [Math.max(0, Math.min(p.w, (e.clientX - r.left) * p.w / r.width)), Math.max(0, Math.min(p.h, (e.clientY - r.top) * p.h / r.height))];
  }
  function clampBox(p, b) {
    var w = Math.max(16, Math.min(b[2], p.w)), h = Math.max(16, Math.min(b[3], p.h));
    return [Math.round(Math.max(0, Math.min(b[0], p.w - w))), Math.round(Math.max(0, Math.min(b[1], p.h - h))), Math.round(w), Math.round(h)];
  }
  canvas.addEventListener("pointerdown", function (e) {
    var p = pages[cur]; if (!p) return;
    var q = pt(e); save(p);
    if (mode === "mask") { drag = { kind: "mask", o: q, r: [q[0], q[1], 0, 0] }; canvas.setPointerCapture(e.pointerId); return; }
    var w = Math.round(Math.min(180, p.w * 0.18)), h = Math.round(Math.min(56, p.h * 0.08));
    p.box = clampBox(p, [q[0] - w / 2, q[1] - h / 2, w, h]); refresh();
  });
  boxEl.addEventListener("pointerdown", function (e) {
    var p = pages[cur]; if (!p || mode === "mask") return;
    e.preventDefault(); e.stopPropagation(); save(p);
    drag = { kind: e.target.classList.contains("hf-handle") ? "size" : "move", o: pt(e), b: p.box.slice() };
    boxEl.setPointerCapture(e.pointerId);
  });
  function move(e) {
    if (!drag) return;
    var p = pages[cur], q = pt(e), dx = q[0] - drag.o[0], dy = q[1] - drag.o[1];
    if (drag.kind === "mask") {
      drag.r = [Math.min(q[0], drag.o[0]), Math.min(q[1], drag.o[1]), Math.abs(dx), Math.abs(dy)]; draw(); return;
    }
    p.box = clampBox(p, drag.kind === "move" ? [drag.b[0] + dx, drag.b[1] + dy, drag.b[2], drag.b[3]] : [drag.b[0], drag.b[1], drag.b[2] + dx, drag.b[3] + dy]);
    draw();
  }
  function up() {
    if (!drag) return;
    var p = pages[cur];
    if (drag.kind === "mask" && drag.r[2] > 6 && drag.r[3] > 6) p.masks.push(drag.r.map(Math.round));
    else if (drag.kind === "mask") p.hist.pop();
    drag = null; p.thumb = render(p, 0.5, true); refresh();
  }
  canvas.addEventListener("pointermove", move); boxEl.addEventListener("pointermove", move);
  canvas.addEventListener("pointerup", up); boxEl.addEventListener("pointerup", up);
  window.addEventListener("resize", draw);
  document.addEventListener("keydown", function (e) {
    if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "z" && document.activeElement.tagName !== "INPUT") { e.preventDefault(); undo(); }
  });
  note.addEventListener("input", function () { if (pages[cur]) pages[cur].note = note.value; });
  $("hf-prev").onclick = function () { go(cur - 1); };
  $("hf-next").onclick = function () { go(cur + 1); };
  $("hf-undo").onclick = undo;
  $("hf-clear").onclick = function () { var p = pages[cur]; if (!p) return; save(p); p.box = null; p.masks = []; p.thumb = render(p, 0.5, true); refresh(); };
  $("hf-mode").onclick = function () {
    mode = mode === "mask" ? "mark" : "mask"; this.setAttribute("aria-pressed", mode === "mask"); this.classList.toggle("on", mode === "mask"); refresh();
  };
  $("hf-files").onchange = function () { addFiles(this.files); this.value = ""; };
  var drop = $("hf-drop");
  ["dragenter", "dragover"].forEach(function (t) { drop.addEventListener(t, function (e) { e.preventDefault(); drop.classList.add("over"); }); });
  ["dragleave", "drop"].forEach(function (t) { drop.addEventListener(t, function () { drop.classList.remove("over"); }); });
  drop.addEventListener("drop", function (e) { e.preventDefault(); if (e.dataTransfer.files.length) addFiles(e.dataTransfer.files); });

  // ── 내보내기: 가린 곳을 칠한 이미지(올릴 것) ──
  function render(p, q, url) {
    var c = document.createElement("canvas"); c.width = p.w; c.height = p.h;
    var x = c.getContext("2d"); x.drawImage(p.canvas, 0, 0); x.fillStyle = "#8A8D88";
    p.masks.forEach(function (m) { x.fillRect(m[0], m[1], m[2], m[3]); });
    return url ? c.toDataURL("image/jpeg", q) : c;
  }
  // 한 번에 보내는 양은 서버·호스팅 상한(4.3MB) 아래로: 화면 수로 나눈 몫에 맞춰 화질을, 그래도 크면 크기를 줄인다(좌표는 원본 픽셀 비율로 맞춤)
  var TOTAL = 3900000;
  function blobOf(p, cap) {
    var c = render(p);
    var tryQ = function (q) {
      return new Promise(function (ok) { c.toBlob(ok, "image/jpeg", q); }).then(function (b) {
        if (b.size <= cap) return b;
        if (q > 0.5) return tryQ(q - 0.12);
        if (c.width <= 640) return b;
        var s = document.createElement("canvas"); s.width = Math.round(c.width * 0.8); s.height = Math.round(c.height * 0.8);
        s.getContext("2d").drawImage(c, 0, 0, s.width, s.height); c = s;
        return tryQ(0.7);
      });
    };
    return tryQ(0.85).then(function (b) { return { blob: b, k: c.width / p.w }; });
  }

  // ── 카드 썸네일(선택): 가로 640px JPEG로 줄여 이미지 정보를 버린다 ──
  var cover = null, keepCover = false;
  function setCover(c) {
    var box = $("hf-cover-img");
    if (!c) { cover = null; keepCover = false; box.innerHTML = "<span>첫 화면</span>"; $("hf-cover-del").hidden = true; return; }
    // 카드 비율(16:10) 640×400으로 위쪽 기준 맞춰 자른다(짧은 그림은 가운데에 두고 바탕을 칠한다)
    var t = document.createElement("canvas"), x = t.getContext("2d"), k = Math.max(640 / c.width, 400 / c.height);
    t.width = 640; t.height = 400; x.fillStyle = "#F4F1EA"; x.fillRect(0, 0, 640, 400);
    if (c.height * (640 / c.width) < 400) k = 640 / c.width;
    var dw = c.width * k, dh = c.height * k;
    x.drawImage(c, (640 - dw) / 2, dh < 400 ? (400 - dh) / 2 : 0, dw, dh);
    cover = t; keepCover = false;
    box.innerHTML = ""; var im = new Image(); im.alt = "카드 썸네일 미리보기"; im.src = t.toDataURL("image/jpeg", 0.8); box.appendChild(im);
    $("hf-cover-del").hidden = false;
  }
  function coverBlob() {
    if (!cover) return Promise.resolve(null);
    var max = +form.dataset.maxCover || 400000;
    var tryQ = function (q) {
      return new Promise(function (ok) { cover.toBlob(ok, "image/jpeg", q); }).then(function (b) { return b.size <= max || q < 0.4 ? b : tryQ(q - 0.15); });
    };
    return tryQ(0.82);
  }
  $("hf-cover-file").onchange = function () {
    var f = this.files[0]; this.value = "";
    if (!f || !/^image\/(png|jpeg|webp)$/.test(f.type)) { if (f) err("썸네일은 PNG·JPEG·WebP만 됩니다."); return; }
    var u = URL.createObjectURL(f);
    loadImage(u).then(function (img) { URL.revokeObjectURL(u); setCover(fromImage(img)); }, function () { err("썸네일을 읽지 못했습니다."); });
  };
  $("hf-cover-cur").onclick = function () {
    var p = pages[cur]; if (!p) return err("화면을 먼저 올려 주세요.");
    if (cur === pages.length - 1 && pages.length > 1 && !confirm("도착 화면에는 답이 보입니다. 그래도 썸네일로 쓸까요?")) return;
    setCover(render(p));
  };
  $("hf-cover-del").onclick = function () { setCover(null); };

  // ── 로그인으로 넘어가도 쓰던 내용이 남도록: 화면(가리기 전 원본)·표시·글을 이 브라우저(IndexedDB)에 잠시 둔다 ──
  var DRAFT_KEY = "hf-draft";
  function idb() {
    return new Promise(function (ok, no) {
      if (!window.indexedDB) return no();
      var r = indexedDB.open("detour-drafts", 1);
      r.onupgradeneeded = function () { r.result.createObjectStore("d"); };
      r.onsuccess = function () { ok(r.result); }; r.onerror = no;
    });
  }
  function idbDo(mode, fn) {
    return idb().then(function (db) {
      return new Promise(function (ok, no) {
        var tx = db.transaction("d", mode), st = tx.objectStore("d"), req = fn(st);
        tx.oncomplete = function () { ok(req && req.result); }; tx.onerror = no;
      });
    });
  }
  function toBlob(c) { return new Promise(function (ok) { c.toBlob(ok, "image/png"); }); }
  function saveDraft() {
    if (form.dataset.cid) return Promise.resolve();
    return Promise.all(pages.map(function (p) { return toBlob(p.canvas); }).concat([cover ? toBlob(cover) : null])).then(function (bl) {
      var d = { at: Date.now(), url: $("hf-url").value, goal: $("hf-goal").value, title: $("hf-title").value, blurb: $("hf-blurb").value,
        cover: bl.pop(), pages: pages.map(function (p, i) { return { img: bl[i], box: p.box, masks: p.masks, note: p.note }; }) };
      return idbDo("readwrite", function (st) { return st.put(d, DRAFT_KEY); });
    }).catch(function () {});
  }
  function dropDraft() { return idbDo("readwrite", function (st) { return st.delete(DRAFT_KEY); }).catch(function () {}); }
  function restoreDraft() {
    return idbDo("readonly", function (st) { return st.get(DRAFT_KEY); }).then(function (d) {
      if (!d || Date.now() - d.at > 864e5) return false;
      ["url", "goal", "title", "blurb"].forEach(function (k) { if (!$("hf-" + k).value) $("hf-" + k).value = d[k] || ""; });
      return d.pages.reduce(function (pr, pg) {
        return pr.then(function () {
          var u = URL.createObjectURL(pg.img);
          return loadImage(u).then(function (img) { URL.revokeObjectURL(u); addPage(fromImage(img), pg.box, pg.note); var p = pages[pages.length - 1]; p.masks = pg.masks || []; p.thumb = render(p, 0.5, true); });
        });
      }, Promise.resolve()).then(function () {
        if (!d.cover) return;
        var u = URL.createObjectURL(d.cover);
        return loadImage(u).then(function (img) { URL.revokeObjectURL(u); setCover(fromImage(img)); });
      }).then(function () {
        document.querySelectorAll("[data-count-for]").forEach(function (el) { $(el.dataset.countFor).dispatchEvent(new Event("input")); });
        return true;
      });
    }).catch(function () { return false; });
  }
  Array.prototype.forEach.call(document.querySelectorAll('[data-testid="hf-login"] a'), function (a) {
    a.addEventListener("click", function (e) {  // 위쪽 로그인·가입 버튼: 쓰던 것이 있으면 저장하고 넘어간다
      if (!pages.length && !$("hf-goal").value) return;
      e.preventDefault(); saveDraft().then(function () { location.href = a.href; });
    });
  });

  // ── 미리 플레이(기록 없음) ──
  var play = { i: 0, t0: 0, miss: 0, timer: null };
  function playShow() {
    var p = pages[play.i], img = $("hf-play-img");
    img.src = render(p, 0.85, true);
    $("hf-play-info").textContent = (play.i + 1) + " / " + pages.length + " · 헛클릭 " + play.miss;
    $("hf-play-back").disabled = play.i === 0;
  }
  $("hf-preview").onclick = function () {
    var miss = pages.filter(function (p) { return !p.box; }).length;
    if (pages.length < MIN || miss) { err(pages.length < MIN ? "화면을 " + MIN + "장 이상 올려 주세요." : "표시가 없는 화면이 있습니다."); return; }
    play = { i: 0, t0: Date.now(), miss: 0 };
    var moves = pages.length - 1, limit = moves <= 2 ? 60 : moves === 3 ? 90 : 120;
    $("hf-play-goal").textContent = "과제: " + ($("hf-goal").value || "(과제 문장 없음)") + " · 제한 " + limit + "초";
    $("hf-play").hidden = false; playShow();
  };
  $("hf-play-img").addEventListener("click", function (e) {
    var img = e.currentTarget, r = img.getBoundingClientRect(), p = pages[play.i];
    var x = (e.clientX - r.left) * img.naturalWidth / r.width, y = (e.clientY - r.top) * img.naturalHeight / r.height, b = p.box;
    var hit = x >= b[0] - TOL && x <= b[0] + b[2] + TOL && y >= b[1] - TOL && y <= b[1] + b[3] + TOL;
    var dot = document.createElement("span"); dot.className = "hf-dot " + (hit ? "ok" : "no");
    dot.style.left = (e.clientX - r.left) + "px"; dot.style.top = (e.clientY - r.top) + "px";
    $("hf-play-stage").appendChild(dot); setTimeout(function () { dot.remove(); }, 600);
    if (!hit) { play.miss++; playShow(); return; }
    if (play.i === pages.length - 2 || pages.length === 1) {
      play.i = pages.length - 1; playShow();
      $("hf-play-info").textContent = "도착했습니다 · " + ((Date.now() - play.t0) / 1000).toFixed(1) + "초 · 헛클릭 " + play.miss + "번";
      return;
    }
    if (play.i < pages.length - 1) { play.i++; playShow(); }
  });
  $("hf-play-back").onclick = function () { if (play.i > 0) { play.i--; playShow(); } };
  $("hf-play-close").onclick = function () { $("hf-play").hidden = true; };

  // ── 제출 ──
  function err(t) { $("hf-error").textContent = t || ""; if (t) $("hf-error").scrollIntoView({ block: "center", behavior: "smooth" }); }
  form.addEventListener("submit", function (e) {
    e.preventDefault(); err("");
    var goal = $("hf-goal").value.trim(), url = $("hf-url").value.trim();
    if (!/^https?:\/\/\S+/.test(url)) return err("사이트 주소를 http:// 또는 https://로 시작하게 넣어 주세요.");
    if (goal.length < 10) return err("과제는 10자 이상, 무엇을 찾으면 끝나는지 알 수 있게 적어 주세요.");
    if (pages.length < MIN) return err("화면을 " + MIN + "장 이상 올려 주세요.");
    var miss = pages.map(function (p, i) { return p.box ? null : i + 1; }).filter(Boolean);
    if (miss.length) { go(miss[0] - 1); return err(miss.join(", ") + "번째 화면에 누른 곳(도착 화면은 답이 보이는 곳)을 표시해 주세요."); }
    if (!$("hf-pii").checked) return err("개인정보가 보이는 화면이 없는지 확인하고 체크해 주세요.");
    var btn = $("hf-submit");
    if (form.dataset.loggedIn !== "1") {  // 로그인 전: 쓰던 것을 저장하고 로그인으로(돌아오면 그대로 불러온다)
      err("로그인해야 제출할 수 있습니다. 쓰던 내용은 이 브라우저에 저장해 두고 로그인 화면으로 갑니다.");
      saveDraft().then(function () { location.href = $("hf-login-next").value; });
      btn.disabled = false; return;
    }
    btn.disabled = true; btn.textContent = "올리는 중…";
    coverBlob().then(function (cb) {
      var cap = Math.min(MAX_BYTES, Math.floor((TOTAL - (cb ? cb.size : 0)) / pages.length));
      return Promise.all(pages.map(function (p) { return blobOf(p, cap); })).then(function (out) { return { out: out, cb: cb }; });
    }).then(function (o) {
      var fd = new FormData();
      fd.append("meta", JSON.stringify({ url: url, goal: goal, title: $("hf-title").value, blurb: $("hf-blurb").value, pii_confirmed: true, keep_cover: keepCover,
        pages: pages.map(function (p, i) { var k = o.out[i].k; return { box: p.box.map(function (v) { return Math.round(v * k); }), note: p.note }; }) }));
      if (form.dataset.cid) fd.append("cid", form.dataset.cid);
      o.out.forEach(function (x, i) { fd.append("images", x.blob, (i + 1) + ".jpg"); });
      if (o.cb) fd.append("cover", o.cb, "cover.jpg");
      return fetch(form.dataset.submit, { method: "POST", body: fd, credentials: "same-origin" });
    }).then(function (r) {  // 호스팅이 막은 응답(413 등)은 JSON이 아니다: 상태로 안내한다
      return r.json().then(function (j) { return { s: r.status, j: j }; }, function () {
        return { s: r.status, j: { error: r.status === 413 ? "올린 화면이 모두 합쳐 너무 큽니다. 화면 수를 줄여 주세요." : "서버 오류(" + r.status + ")로 제출하지 못했습니다. 잠시 뒤 다시 시도해 주세요." } };
      });
    }).then(function (res) {
      if (res.j.ok) { dropDraft().then(function () { location.href = res.j.next; }); return; }
      if (res.s === 401 && res.j.login) { err("로그인이 풀렸습니다. 쓰던 내용은 저장해 두고 로그인 화면으로 갑니다."); saveDraft().then(function () { location.href = res.j.login; }); return; }
      err(res.j.error || "제출하지 못했습니다.");
    }).catch(function () { err("네트워크 오류로 제출하지 못했습니다. 다시 시도해 주세요."); })
      .then(function () { btn.disabled = false; btn.textContent = form.dataset.cid ? "고쳐서 다시 제출" : "제출하기"; });
  });

  // ── 글자 수 ──
  Array.prototype.forEach.call(document.querySelectorAll("[data-count-for]"), function (el) {
    var input = $(el.dataset.countFor), max = input.maxLength;
    var upd = function () { el.textContent = input.value.length + "/" + max; el.classList.toggle("near", input.value.length > max * 0.9); };
    input.addEventListener("input", upd); upd();
  });

  // ── 고치기: 저장된 화면과 표시를 불러온다 ──
  var ex = window.HF_EXISTING;
  if (ex && ex.raw && ex.raw.length) {
    ex.raw.reduce(function (pr, u, i) {
      return pr.then(function () {
        return fetch(u, { credentials: "same-origin" }).then(function (r) { return r.blob(); }).then(function (b) {
          var url = URL.createObjectURL(b);
          return loadImage(url).then(function (img) {
            var c = fromImage(img), pg = ex.pages[i] || {};
            addPage(c, (pg.go && pg.go.box) || pg.answer_box || null, pg.note || "");
          });
        });
      });
    }, Promise.resolve()).then(function () {
      if (!ex.cover) return;
      return loadImage(ex.cover).then(function (img) { setCover(fromImage(img)); keepCover = true; }, function () {});
    }).then(refresh, function () { err("저장된 화면을 불러오지 못했습니다. 새로 올려 주세요."); });
  } else restoreDraft().then(function (ok) {
    refresh();
    if (!ok) return;
    $("hf-hint").textContent = "로그인 전에 쓰던 내용을 불러왔습니다. 확인하고 제출하세요.";
    if (form.dataset.loggedIn === "1") dropDraft();
  });
})();
