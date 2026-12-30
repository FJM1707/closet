// Dress-up board: body photo underneath, clothing cutouts as layers on top.
// Positions are kept in body-photo pixels and stored as fractions of its size,
// so a saved board looks the same at any screen size or orientation.
(function () {
  "use strict";
  var dataEl = document.getElementById("board-data");
  if (!dataEl) return;
  var data = JSON.parse(dataEl.textContent);
  var body = data.body, W = body.width, H = body.height, LM = body.landmarks;
  var itemsById = {};
  data.items.forEach(function (it) { itemsById[it.id] = it; });

  var wrap = document.getElementById("stage-wrap");
  var stage = document.getElementById("stage");
  var toolbar = document.getElementById("toolbar");
  var hint = document.getElementById("tray-hint");
  var STORE = "closet.board.v1." + body.image_id;

  // Default stacking, bottom to top.
  var Z_BASE = { shoes: 1, bottom: 2, dress: 3, top: 4, mid: 5, outer: 6, accessory: 7 };
  // One of each at a time (accessories can stack).
  var EXCLUSIVE = { top: 1, bottom: 1, dress: 1, mid: 1, outer: 1, shoes: 1 };

  var layers = [];
  var selected = null;
  var k = 1; // screen px per body-photo px

  // ------------------------------------------------------------ geometry
  function P(name) { return [LM[name][0] * W, LM[name][1] * H]; }
  function dist(a, b) { return Math.hypot(a[0] - b[0], a[1] - b[1]); }
  function mid(a, b) { return [(a[0] + b[0]) / 2, (a[1] + b[1]) / 2]; }
  function deg(a, b) { return Math.atan2(b[1] - a[1], b[0] - a[0]) * 180 / Math.PI; }

  // Where a piece goes on this body. The numbers come from FIT in render.py,
  // so outfit previews and the board agree.
  var FIT = data.fit;
  function fit(cat, aspect) {
    var f = FIT[cat] || FIT.accessory;
    function m(name) { return mid(P(name + "_l"), P(name + "_r")); }
    function wd(name) { return dist(P(name + "_l"), P(name + "_r")); }
    var sw = wd("shoulder"), len = m("ankle")[1] - m("shoulder")[1];
    var ref = m(f.ref);
    var y = ref[1] + f.off * (f.oref === "sw" ? sw : len);
    var w = f.w * wd(f.wref), h = w * aspect;
    var cy = f.anchor === "top" ? y + h / 2 : f.anchor === "bottom" ? y - h / 2 : y;
    var rot = f.tilt ? deg(P(f.tilt + "_l"), P(f.tilt + "_r")) : 0;
    return { cx: ref[0], cy: cy, bw: w, rot: rot };
  }

  // ------------------------------------------------------------ layers
  function ready(L) { return !!L.aspect; }

  function render(L) {
    if (!ready(L)) return;
    var w = L.bw * k, h = w * L.aspect;
    L.el.style.width = w + "px";
    L.el.style.height = h + "px";
    L.el.style.transform = "translate(" + (L.cx * k - w / 2) + "px," + (L.cy * k - h / 2) +
      "px) rotate(" + L.rot + "deg)";
    L.el.style.zIndex = String(10 + L.z);
  }

  function nextZ(cat) {
    var base = Z_BASE[cat] * 100, z = base - 1;
    layers.forEach(function (L) { if (L.z >= base && L.z < base + 100) z = Math.max(z, L.z); });
    return z + 1;
  }

  // Low-res alpha mask, so taps on a transparent part reach the layer below.
  function alphaMap(img) {
    var w = 128, h = Math.max(1, Math.round(128 * img.naturalHeight / img.naturalWidth));
    try {
      var c = document.createElement("canvas");
      c.width = w; c.height = h;
      var ctx = c.getContext("2d");
      ctx.drawImage(img, 0, 0, w, h);
      var d = ctx.getImageData(0, 0, w, h).data, a = new Uint8Array(w * h);
      for (var i = 0; i < w * h; i++) a[i] = d[i * 4 + 3];
      return { w: w, h: h, a: a };
    } catch (e) {
      return null;
    }
  }

  function addLayer(id, saved) {
    var it = itemsById[id];
    if (!it) return null;
    var el = new Image();
    el.className = "layer";
    el.alt = "";
    el.draggable = false;
    var L = { id: id, cat: it.category, el: el,
              z: saved && saved.z != null ? saved.z : nextZ(it.category) };
    el.onload = function () {
      L.aspect = el.naturalHeight / el.naturalWidth;
      L.alpha = alphaMap(el);
      if (saved) {
        L.cx = saved.cx * W; L.cy = saved.cy * H; L.bw = saved.bw * W; L.rot = saved.rot || 0;
      } else {
        var f = fit(L.cat, L.aspect);
        L.cx = f.cx; L.cy = f.cy; L.bw = f.bw; L.rot = f.rot;
      }
      el.classList.add("ready");
      render(L);
      save();
    };
    el.onerror = function () { removeLayer(L); };
    el.src = it.src;
    stage.appendChild(el);
    layers.push(L);
    return L;
  }

  function removeLayer(L) {
    if (L.el.parentNode) L.el.parentNode.removeChild(L.el);
    layers = layers.filter(function (x) { return x !== L; });
    if (selected === L) select(null);
    markTray();
    save();
  }

  function select(L) {
    if (selected) selected.el.classList.remove("selected");
    selected = L;
    if (L) L.el.classList.add("selected");
    if (toolbar) toolbar.hidden = !L;
    if (hint) hint.hidden = !!L;
  }

  function hit(px, py) {
    var bx = px / k, by = py / k;
    var order = layers.filter(ready).sort(function (a, b) { return b.z - a.z; });
    var boxHit = null;
    for (var i = 0; i < order.length; i++) {
      var L = order[i];
      var dx = bx - L.cx, dy = by - L.cy, r = L.rot * Math.PI / 180;
      var lx = dx * Math.cos(r) + dy * Math.sin(r);
      var ly = -dx * Math.sin(r) + dy * Math.cos(r);
      var u = lx / L.bw + 0.5, v = ly / (L.bw * L.aspect) + 0.5;
      if (u < 0 || u > 1 || v < 0 || v > 1) continue;
      if (!boxHit) boxHit = L;
      if (!L.alpha) return L;
      var ax = Math.min(L.alpha.w - 1, Math.floor(u * L.alpha.w));
      var ay = Math.min(L.alpha.h - 1, Math.floor(v * L.alpha.h));
      if (L.alpha.a[ay * L.alpha.w + ax] > 40) return L;
    }
    return boxHit; // tapped only transparent edges: take the top box
  }

  // ------------------------------------------------------------ persistence
  function save() {
    var state = layers.filter(ready).map(function (L) {
      return { id: L.id, cx: L.cx / W, cy: L.cy / H, bw: L.bw / W, rot: L.rot, z: L.z };
    });
    try { localStorage.setItem(STORE, JSON.stringify(state)); } catch (e) { /* private mode */ }
  }

  function restore() {
    var state = [];
    try { state = JSON.parse(localStorage.getItem(STORE) || "[]"); } catch (e) { state = []; }
    if (!Array.isArray(state)) return;
    state.forEach(function (s) {
      if (s && itemsById[s.id] && isFinite(s.cx) && isFinite(s.cy) && isFinite(s.bw)) addLayer(s.id, s);
    });
    markTray();
  }

  // ------------------------------------------------------------ layout
  function layout() {
    var scale = Math.min(wrap.clientWidth / W, wrap.clientHeight / H);
    if (!(scale > 0)) return;
    k = scale;
    stage.style.width = W * k + "px";
    stage.style.height = H * k + "px";
    layers.forEach(render);
  }

  // ------------------------------------------------------------ gestures
  var pointers = new Map();
  var gesture = null;

  function local(e) {
    var r = stage.getBoundingClientRect();
    return [e.clientX - r.left, e.clientY - r.top];
  }

  function startDrag(p) {
    gesture = { type: "drag", p0: p, cx0: selected.cx, cy0: selected.cy };
  }

  function startPinch() {
    var ps = Array.from(pointers.values());
    gesture = {
      type: "pinch", d0: Math.max(10, dist(ps[0], ps[1])), a0: deg(ps[0], ps[1]),
      m0: mid(ps[0], ps[1]), bw0: selected.bw, rot0: selected.rot,
      cx0: selected.cx, cy0: selected.cy,
    };
  }

  // Fingers come from touch events (reliable multi-touch on iPad Safari);
  // mouse and pen come from pointer events.
  function down(key, p) {
    pointers.set(key, p);
    if (pointers.size === 1) {
      var L = hit(p[0], p[1]);
      select(L);
      gesture = null;
      if (L) startDrag(p);
    } else if (pointers.size === 2 && selected) {
      startPinch();
    }
  }

  function move(key, p) {
    if (!pointers.has(key)) return;
    pointers.set(key, p);
    if (!selected || !gesture) return;
    var L = selected;
    if (gesture.type === "drag" && pointers.size === 1) {
      L.cx = gesture.cx0 + (p[0] - gesture.p0[0]) / k;
      L.cy = gesture.cy0 + (p[1] - gesture.p0[1]) / k;
    } else if (gesture.type === "pinch" && pointers.size >= 2) {
      var ps = Array.from(pointers.values());
      var m = mid(ps[0], ps[1]);
      L.bw = Math.min(W * 1.5, Math.max(W * 0.03, gesture.bw0 * dist(ps[0], ps[1]) / gesture.d0));
      L.rot = gesture.rot0 + deg(ps[0], ps[1]) - gesture.a0;
      L.cx = gesture.cx0 + (m[0] - gesture.m0[0]) / k;
      L.cy = gesture.cy0 + (m[1] - gesture.m0[1]) / k;
    }
    render(L);
  }

  function up(key) {
    if (!pointers.delete(key)) return;
    if (pointers.size === 1 && selected) {
      startDrag(Array.from(pointers.values())[0]); // finish a pinch without a jump
    } else if (pointers.size === 0) {
      gesture = null;
      save();
    }
  }

  function eachTouch(e, fn) {
    e.preventDefault();
    for (var i = 0; i < e.changedTouches.length; i++) {
      var t = e.changedTouches[i];
      fn("t" + t.identifier, local(t));
    }
  }
  var opt = { passive: false };
  stage.addEventListener("touchstart", function (e) { eachTouch(e, down); }, opt);
  stage.addEventListener("touchmove", function (e) { eachTouch(e, move); }, opt);
  stage.addEventListener("touchend", function (e) { eachTouch(e, up); }, opt);
  stage.addEventListener("touchcancel", function (e) { eachTouch(e, up); }, opt);

  stage.addEventListener("pointerdown", function (e) {
    if (e.pointerType === "touch") return;
    e.preventDefault();
    try { stage.setPointerCapture(e.pointerId); } catch (err) { /* ignore */ }
    down("p" + e.pointerId, local(e));
  });
  stage.addEventListener("pointermove", function (e) {
    if (e.pointerType !== "touch") move("p" + e.pointerId, local(e));
  });
  function pointerEnd(e) { if (e.pointerType !== "touch") up("p" + e.pointerId); }
  stage.addEventListener("pointerup", pointerEnd);
  stage.addEventListener("pointercancel", pointerEnd);

  // Mouse wheel resizes on a computer.
  stage.addEventListener("wheel", function (e) {
    if (!selected) return;
    e.preventDefault();
    selected.bw = Math.min(W * 1.5, Math.max(W * 0.03, selected.bw * Math.exp(-e.deltaY * 0.001)));
    render(selected);
    save();
  }, { passive: false });

  // Keep Safari from zooming the page instead of the piece.
  document.addEventListener("gesturestart", function (e) { e.preventDefault(); });

  // ------------------------------------------------------------ toolbar
  if (toolbar) toolbar.addEventListener("click", function (e) {
    var btn = e.target.closest("button[data-action]");
    if (!btn || !selected) return;
    var L = selected, action = btn.dataset.action;
    if (action === "forward" || action === "back") {
      var order = layers.filter(ready).sort(function (a, b) { return a.z - b.z; });
      var i = order.indexOf(L), j = action === "forward" ? i + 1 : i - 1;
      if (j >= 0 && j < order.length) {
        var other = order[j], z = L.z;
        L.z = other.z; other.z = z;
        render(other);
      }
    } else if (action === "smaller") {
      L.bw = Math.max(W * 0.03, L.bw * 0.92);
    } else if (action === "bigger") {
      L.bw = Math.min(W * 1.5, L.bw * 1.08);
    } else if (action === "refit") {
      var f = fit(L.cat, L.aspect);
      L.cx = f.cx; L.cy = f.cy; L.bw = f.bw; L.rot = f.rot;
    } else if (action === "remove") {
      removeLayer(L);
      return;
    }
    render(L);
    save();
  });

  // ------------------------------------------------------------ tray
  var grid = document.getElementById("tray-grid");
  var filters = document.getElementById("tray-filters");

  function markTray() {
    if (!grid) return;
    var on = {};
    layers.forEach(function (L) { on[L.id] = true; });
    grid.querySelectorAll(".tray-item").forEach(function (b) {
      var isOn = !!on[Number(b.dataset.id)];
      b.classList.toggle("on", isOn);
      b.setAttribute("aria-pressed", isOn ? "true" : "false");
    });
  }

  function toggle(id) {
    var existing = layers.filter(function (L) { return L.id === id; })[0];
    if (existing) { removeLayer(existing); return; }
    var cat = itemsById[id].category;
    var clash = layers.filter(function (L) {
      return (EXCLUSIVE[cat] && L.cat === cat) ||
        (cat === "dress" && (L.cat === "top" || L.cat === "bottom")) ||
        ((cat === "top" || cat === "bottom") && L.cat === "dress");
    });
    clash.forEach(removeLayer);
    var L = addLayer(id, null);
    if (L) select(L);
    markTray();
  }

  if (filters) filters.addEventListener("click", function (e) {
    var chip = e.target.closest("button[data-cat]");
    if (!chip) return;
    filters.querySelectorAll(".chip").forEach(function (c) { c.classList.toggle("active", c === chip); });
    grid.querySelectorAll("li").forEach(function (li) { li.hidden = li.dataset.cat !== chip.dataset.cat; });
  });

  if (grid) grid.addEventListener("click", function (e) {
    var b = e.target.closest(".tray-item");
    if (b) toggle(Number(b.dataset.id));
  });

  var clear = document.getElementById("clear");
  if (clear) clear.addEventListener("click", function () {
    layers.slice().forEach(removeLayer);
  });

  // ------------------------------------------------------------ Style me / Save
  var root = document.querySelector(".board.styling");
  var note = document.getElementById("style-note");
  var styleSkips = [];

  function say(text, link) {
    if (!note) return;
    note.textContent = text;
    if (link) {
      note.appendChild(document.createTextNode(" "));
      var a = document.createElement("a");
      a.href = link.href; a.textContent = link.text;
      note.appendChild(a);
    }
    note.hidden = false;
  }

  function post(url, body) {
    return fetch(url, {
      method: "POST", credentials: "same-origin",
      headers: { "Content-Type": "application/json", "X-CSRFToken": root.dataset.csrf },
      body: JSON.stringify(body),
    }).then(function (r) { return r.json(); });
  }

  function wearIds(ids) {
    layers.slice().forEach(removeLayer);
    ids.forEach(function (id) { if (itemsById[id]) addLayer(id, null); });
    select(null);
    markTray();
  }

  var styleBtn = document.getElementById("style-me");
  if (styleBtn && root) styleBtn.addEventListener("click", function () {
    styleBtn.disabled = true;
    post(root.dataset.styleUrl, { skip: styleSkips })
      .then(function (d) {
        if (d.ok) {
          styleSkips.push(d.ids);
          wearIds(d.ids);
          say(d.context + ": " + d.reason);
        } else {
          if (d.reset) styleSkips = [];
          say(d.message);
        }
      })
      .catch(function () { say("Couldn't reach the closet. Check the Wi-Fi and try again."); })
      .then(function () { styleBtn.disabled = false; });
  });

  var saveBtn = document.getElementById("save-look");
  if (saveBtn && root) saveBtn.addEventListener("click", function () {
    var ids = layers.filter(ready).sort(function (a, b) { return a.z - b.z; })
      .map(function (L) { return L.id; });
    saveBtn.disabled = true;
    post(root.dataset.saveUrl, { ids: ids })
      .then(function (d) { say(d.message, d.ok ? { href: d.url, text: "See saved outfits" } : null); })
      .catch(function () { say("Couldn't save. Check the Wi-Fi and try again."); })
      .then(function () { saveBtn.disabled = false; });
  });

  window.addEventListener("resize", layout);
  window.addEventListener("orientationchange", function () { setTimeout(layout, 200); });
  layout();
  // /dress?ids=1,2,3 opens a suggested or saved outfit on the board.
  var wanted = new URLSearchParams(location.search).get("ids");
  if (wanted) {
    wanted.split(",").map(Number).forEach(function (id) { if (itemsById[id]) addLayer(id, null); });
    markTray();
    history.replaceState(null, "", location.pathname);
  } else {
    restore();
  }

  // Exposed for automated browser tests only.
  window.__board = { layers: function () { return layers; }, fit: fit, hit: hit, wearIds: wearIds,
                     scale: function () { return k; }, selected: function () { return selected; } };
})();
