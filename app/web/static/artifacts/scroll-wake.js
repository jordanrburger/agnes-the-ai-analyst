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
    if (nudging || nudges >= MAX_NUDGES || !document.body) { return; }
    nudging = true;
    nudges += 1;
    var value = root.style.getPropertyValue("padding-bottom");
    var priority = root.style.getPropertyPriority("padding-bottom");
    root.style.setProperty("padding-bottom", "1px", "important");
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
      new window.ResizeObserver(heightChanged).observe(root);
    }
    if (document.fonts && document.fonts.ready) {
      document.fonts.ready.then(heightChanged, function () { return null; });
    }
  }

  if (document.readyState === "complete") { nudge(); }
  else { window.addEventListener("load", nudge, { once: true }); }
  window.addEventListener("pageshow", function (event) { if (event.persisted) { nudge(); } });
  if (document.readyState === "loading") { document.addEventListener("DOMContentLoaded", watch, { once: true }); }
  else { watch(); }
})();
