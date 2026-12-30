// Show the type choices and layer options that match the chosen category.
(function () {
  var form = document.getElementById("details");
  if (!form) return;
  var LAYERABLE = { top: 1, dress: 1, mid: 1, outer: 1 };
  var DEFAULT = { top: "base", dress: "base", mid: "mid", outer: "outer" };
  function update(changed) {
    var c = form.querySelector('input[name="category"]:checked');
    if (!c) return;
    form.querySelectorAll(".type-group").forEach(function (g) { g.hidden = g.dataset.cat !== c.value; });
    var layers = document.getElementById("layers");
    layers.hidden = !LAYERABLE[c.value];
    if (changed && LAYERABLE[c.value]) {
      var boxes = layers.querySelectorAll('input[name="layer"]');
      var any = Array.prototype.some.call(boxes, function (b) { return b.checked; });
      if (!any) boxes.forEach(function (b) { b.checked = b.value === DEFAULT[c.value]; });
    }
  }
  form.addEventListener("change", function (e) {
    if (e.target.name === "category") update(true);
  });
  update(false);
})();
