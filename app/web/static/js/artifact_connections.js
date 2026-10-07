(function () {
  "use strict";

  var wrap = document.getElementById("pd-connections");
  var seg = document.getElementById("pd-connections-view");
  var mapPane = document.getElementById("pd-context-panel");
  var listPane = document.getElementById("pd-links-panel");
  if (!wrap || !seg || !mapPane || !listPane) return;

  var STORAGE_KEY = "agnes.artifact.connections.view";
  var VIEWS = ["map", "list"];

  function remembered() {
    try {
      var v = window.localStorage.getItem(STORAGE_KEY);
      return VIEWS.indexOf(v) >= 0 ? v : "map";
    } catch (e) {
      return "map";
    }
  }

  function remember(view) {
    try {
      window.localStorage.setItem(STORAGE_KEY, view);
    } catch (e) {
      return;
    }
  }

  function show(view) {
    wrap.setAttribute("data-view", view);
    mapPane.hidden = view !== "map";
    listPane.hidden = view !== "list";
    Array.prototype.forEach.call(seg.querySelectorAll("button[data-view]"), function (b) {
      b.setAttribute("aria-pressed", b.getAttribute("data-view") === view ? "true" : "false");
    });
    if (view === "map") document.dispatchEvent(new CustomEvent("artifact-connections-map-shown"));
  }

  seg.addEventListener("click", function (evt) {
    var b = evt.target.closest("button[data-view]");
    if (!b) return;
    var view = b.getAttribute("data-view");
    remember(view);
    show(view);
  });

  show(remembered());
})();
