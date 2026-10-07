(function () {
  "use strict";

  var frames = {
    older: document.getElementById("vd-older"),
    newer: document.getElementById("vd-newer"),
  };
  var together = document.getElementById("vd-scroll-sync");

  function sideOf(source) {
    if (frames.older && source === frames.older.contentWindow) return "older";
    if (frames.newer && source === frames.newer.contentWindow) return "newer";
    return null;
  }

  window.addEventListener("message", function (e) {
    if (!e.data || e.data.type !== "agnes-embed-scroll") return;
    if (together && !together.checked) return;
    var side = sideOf(e.source);
    if (!side) return;
    var other = frames[side === "older" ? "newer" : "older"];
    if (!other || !other.contentWindow) return;
    var ratio = Number(e.data.ratio);
    if (!(ratio >= 0 && ratio <= 1)) return;
    other.contentWindow.postMessage({ type: "agnes-embed-scroll-to", ratio: ratio }, "*");
  });
})();
