// Live refresh: while #live has data-busy="1", re-fetch its partial every second.
(function () {
  function poll() {
    const cur = document.getElementById("live");
    if (!cur || cur.dataset.busy !== "1") return;
    fetch(cur.dataset.src, { cache: "no-store" })
      .then((r) => r.text())
      .then((html) => {
        const tmp = document.createElement("div");
        tmp.innerHTML = html.trim();
        if (tmp.firstElementChild) cur.replaceWith(tmp.firstElementChild);
        setTimeout(poll, 1000);
      })
      .catch(() => setTimeout(poll, 2000));
  }
  setTimeout(poll, 1000);
})();
