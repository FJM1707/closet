// Upload feedback and live updates while backgrounds are removed.
(function () {
  var input = document.getElementById("photos");
  var label = document.getElementById("photos-label");
  var form = document.getElementById("upload");
  var button = document.getElementById("upload-btn");
  if (input && label) {
    input.addEventListener("change", function () {
      var n = input.files.length;
      label.textContent = n ? n + (n === 1 ? " photo chosen" : " photos chosen") : "Choose photos";
    });
  }
  if (form && button) {
    form.addEventListener("submit", function () {
      button.disabled = true;
      button.textContent = "Uploading…";
    });
  }
  document.querySelectorAll("form").forEach(function (f) {
    if (f === form) return;
    f.addEventListener("submit", function () {
      var b = f.querySelector("button.btn-danger, button.btn-primary");
      if (b) { setTimeout(function () { b.disabled = true; }, 0); }
    });
  });

  function poll() {
    var tiles = document.querySelectorAll(".tile[data-pending]");
    if (!tiles.length) return;
    var ids = Array.prototype.map.call(tiles, function (t) { return t.dataset.id; });
    fetch("/items/status?ids=" + ids.join(","), { credentials: "same-origin" })
      .then(function (r) { return r.ok ? r.json() : { items: [] }; })
      .then(function (data) {
        data.items.forEach(function (it) {
          if (it.status === "pending" || it.status === "processing") return;
          var tile = document.querySelector('.tile[data-id="' + it.id + '"]');
          if (!tile) return;
          tile.removeAttribute("data-pending");
          tile.querySelector("img").src = it.thumb;
          var badge = tile.querySelector(".badge");
          if (it.status === "failed") {
            badge.textContent = "Original photo";
            badge.classList.add("badge-muted");
          } else if (badge) {
            badge.remove();
          }
        });
      })
      .catch(function () {})
      .then(function () { setTimeout(poll, 4000); });
  }
  setTimeout(poll, 3000);
})();
