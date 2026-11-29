(function () {
  "use strict";

  var coarse = false;
  try { coarse = window.matchMedia("(pointer: coarse)").matches; } catch (err) { coarse = false; }
  if (!coarse) { return; }

  var MAX_NUDGES = 24;
  var SETTLE_MS = 250;
  var root = document.documentElement;
  var nudges = 0;
  var nudging = false;
  var settledHeight = -1;
  var settleTimer = null;
  var fitted = false;

  function nextFrame(callback) {
    if (window.requestAnimationFrame) { window.requestAnimationFrame(callback); }
    else { window.setTimeout(callback, 16); }
  }

  function restore(value, priority) {
    if (value) { root.style.setProperty("padding-bottom", value, priority); }
    else { root.style.removeProperty("padding-bottom"); }
    if (!root.getAttribute("style")) { root.removeAttribute("style"); }
  }

  function nudge() {
    if (fitted || nudging || nudges >= MAX_NUDGES || !document.body) { return; }
    nudging = true;
    nudges += 1;
    var value = root.style.getPropertyValue("padding-bottom");
    var priority = root.style.getPropertyPriority("padding-bottom");
    var current = parseFloat(window.getComputedStyle(root).paddingBottom) || 0;
    root.style.setProperty("padding-bottom", (current + 1) + "px", "important");
    void root.offsetHeight;
    nextFrame(function () {
      nextFrame(function () {
        restore(value, priority);
        void root.offsetHeight;
        settledHeight = root.scrollHeight;
        nudging = false;
      });
    });
  }

  function heightChanged() {
    if (nudging) { return; }
    if (settleTimer !== null) { window.clearTimeout(settleTimer); }
    settleTimer = window.setTimeout(function () {
      settleTimer = null;
      if (Math.abs(root.scrollHeight - settledHeight) > 1) { nudge(); }
    }, SETTLE_MS);
  }

  function watch() {
    if (typeof window.ResizeObserver === "function") {
      var observer = new window.ResizeObserver(heightChanged);
      observer.observe(root);
      if (document.body) { observer.observe(document.body); }
    }
    if (document.fonts && document.fonts.ready) {
      document.fonts.ready.then(heightChanged, function () { return null; });
    }
  }

  var resizeTimer = null;
  window.addEventListener("resize", function () {
    if (resizeTimer !== null) { window.clearTimeout(resizeTimer); }
    resizeTimer = window.setTimeout(function () { resizeTimer = null; nudge(); }, SETTLE_MS);
  });
  window.addEventListener("message", function (event) {
    var data = event.data;
    if (event.source === window.parent && data && typeof data === "object" && data.type === "pub-shown") { nudge(); }
  });

  document.addEventListener("agnes:fit-view", function (event) {
    var was = fitted;
    fitted = !!event.detail;
    if (was && !fitted) {
      nudges = Math.min(nudges, MAX_NUDGES - 1);
      nudge();
    }
  });

  if (document.readyState === "complete") { nudge(); }
  else { window.addEventListener("load", nudge, { once: true }); }
  window.addEventListener("pageshow", function (event) { if (event.persisted) { nudge(); } });
  if (document.readyState === "loading") { document.addEventListener("DOMContentLoaded", watch, { once: true }); }
  else { watch(); }
})();
