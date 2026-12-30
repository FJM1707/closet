// Tap six body points: two shoulders, two hips, two ankles.
(function () {
  "use strict";
  var stageEl = document.getElementById("points-stage");
  var img = document.getElementById("points-img");
  var form = document.getElementById("points-form");
  if (!stageEl || !img || !form) return;
  var prompt = document.getElementById("prompt");
  var steps = document.querySelectorAll("#steps li");
  var saveBtn = document.getElementById("save");
  var PROMPTS = [
    "Tap the outer edge of one shoulder.",
    "Now the other shoulder.",
    "Tap one side of your hips, at the widest point.",
    "Now the other side of your hips.",
    "Tap one ankle.",
    "Now the other ankle.",
    "All six are set. Check the dots, then save.",
  ];
  var ORDER = ["shoulder_l", "shoulder_r", "hip_l", "hip_r", "ankle_l", "ankle_r"];
  var pts = [];

  try {
    var existing = JSON.parse(document.getElementById("points-data").textContent);
    if (existing) pts = ORDER.map(function (k) { return existing[k]; });
  } catch (e) { pts = []; }

  function draw() {
    stageEl.querySelectorAll(".marker").forEach(function (m) { m.remove(); });
    pts.forEach(function (p, i) {
      var m = document.createElement("span");
      m.className = "marker";
      m.textContent = String(i + 1);
      m.style.left = p[0] * 100 + "%";
      m.style.top = p[1] * 100 + "%";
      stageEl.appendChild(m);
    });
    prompt.textContent = PROMPTS[pts.length];
    steps.forEach(function (li, i) {
      li.classList.toggle("done", i < pts.length);
      li.classList.toggle("current", i === pts.length);
    });
    for (var i = 0; i < 6; i++) {
      form.elements["p" + i + "_x"].value = pts[i] ? pts[i][0].toFixed(4) : "";
      form.elements["p" + i + "_y"].value = pts[i] ? pts[i][1].toFixed(4) : "";
    }
    saveBtn.disabled = pts.length < 6;
  }

  img.addEventListener("click", function (e) {
    if (pts.length >= 6) return;
    var r = img.getBoundingClientRect();
    var x = (e.clientX - r.left) / r.width, y = (e.clientY - r.top) / r.height;
    if (x < 0 || x > 1 || y < 0 || y > 1) return;
    pts.push([x, y]);
    draw();
  });
  document.getElementById("undo").addEventListener("click", function () { pts.pop(); draw(); });
  document.getElementById("restart").addEventListener("click", function () { pts = []; draw(); });
  draw();
})();
