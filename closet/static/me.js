// Reload the My photo page once background removal finishes.
(function () {
  if (!document.querySelector("#body-preview[data-pending]")) return;
  function poll() {
    fetch("/me/status", { credentials: "same-origin" })
      .then(function (r) { return r.json(); })
      .then(function (d) {
        if (d.status === "pending" || d.status === "processing") setTimeout(poll, 4000);
        else location.reload();
      })
      .catch(function () { setTimeout(poll, 8000); });
  }
  setTimeout(poll, 3000);
})();
