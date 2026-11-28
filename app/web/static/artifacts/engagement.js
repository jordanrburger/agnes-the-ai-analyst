(function () {
  "use strict";

  var script = document.currentScript;
  if (!script) { return; }
  var token = script.getAttribute("data-token");
  var share = script.getAttribute("data-share");
  if (!token || !share) { return; }

  var reportMs = Number(script.getAttribute("data-report-seconds")) * 1000 || 15000;
  var idleMs = Number(script.getAttribute("data-idle-seconds")) * 1000 || 60000;
  var labels = {};
  try { labels = JSON.parse(script.getAttribute("data-utm") || "{}") || {}; } catch (error) { labels = {}; }

  var origin = new URL(script.src).origin;
  var base = "/p/" + encodeURIComponent(share);
  var endpoint = origin + base + "/engagement";
  var pagePath = new RegExp("^" + base.replace(/[.*+?^${}()|[\]\\]/g, "\\$&") + "/pages/[^/]+(/v/[0-9]+)?$");

  var visible = document.visibilityState === "visible";
  var mark = performance.now();
  var lastInput = mark;
  var activeMs = 0;
  var interacted = false;
  var seq = 0;
  var lastSent = null;

  var scrollMode = null;
  var scrollEl = null;
  var maxPct = null;

  function integrate() {
    var now = performance.now();
    if (visible) {
      var end = Math.min(now, lastInput + idleMs);
      if (end > mark) { activeMs += end - mark; }
    }
    mark = now;
  }

  function presenting() {
    return document.documentElement.classList.contains("agnes-presenting");
  }

  function scrollable(el) {
    return el.scrollHeight > el.clientHeight + 1;
  }

  function coversHalf(el) {
    var rect = el.getBoundingClientRect();
    var width = Math.max(0, Math.min(rect.right, window.innerWidth) - Math.max(rect.left, 0));
    var height = Math.max(0, Math.min(rect.bottom, window.innerHeight) - Math.max(rect.top, 0));
    return width * height * 2 >= window.innerWidth * window.innerHeight;
  }

  function innerRoots() {
    var named = document.querySelectorAll("[data-agnes-scroll-root]");
    if (named.length) { return Array.prototype.slice.call(named).filter(scrollable); }
    var found = [];
    var all = document.body ? document.body.getElementsByTagName("*") : [];
    for (var i = 0; i < all.length && i < 5000; i++) {
      var el = all[i];
      if (!scrollable(el) || el.closest("[data-agnes-chrome]")) { continue; }
      var overflow = window.getComputedStyle(el).overflowY;
      if ((overflow === "auto" || overflow === "scroll") && coversHalf(el)) { found.push(el); }
    }
    return found;
  }

  function overflowHidden() {
    var root = window.getComputedStyle(document.documentElement).overflowY;
    if (root !== "visible" || !document.body) { return root === "hidden"; }
    return window.getComputedStyle(document.body).overflowY === "hidden";
  }

  function pickRoot() {
    var page = document.scrollingElement || document.documentElement;
    var hidden = overflowHidden();
    if (scrollable(page) && !hidden) {
      scrollMode = "document";
      scrollEl = page;
      return;
    }
    var roots = innerRoots();
    if (roots.length === 1) {
      scrollMode = "element";
      scrollEl = roots[0];
    } else if (roots.length > 1 || hidden) {
      scrollMode = "none";
    } else {
      scrollMode = "document";
      scrollEl = page;
    }
  }

  var fitView = null;
  function measureScroll() {
    if (presenting()) { return; }
    if (scrollMode === null) { pickRoot(); }
    if (!scrollEl) { return; }
    var height = scrollEl.scrollHeight;
    var seen = fitView && scrollMode === "document" ? Math.min(height, fitView.bottom) : scrollEl.scrollTop + scrollEl.clientHeight;
    var pct = height > 0 ? Math.round(seen * 100 / height) : 100;
    pct = Math.max(0, Math.min(100, pct));
    if (maxPct === null || pct > maxPct) { maxPct = pct; }
  }

  function post(body) {
    if (navigator.sendBeacon) { return navigator.sendBeacon(endpoint, body); }
    fetch(endpoint, { method: "POST", body: body, keepalive: true, credentials: "omit" }).catch(function () {});
    return true;
  }

  function report() {
    integrate();
    measureScroll();
    var measured = !presenting() && maxPct !== null && scrollMode !== "none";
    var seconds = Math.floor(activeMs / 1000);
    var scrollPct = measured ? maxPct : null;
    var mode = measured ? scrollMode : "none";
    var state = [seconds, scrollPct, mode, interacted].join("|");
    if (state === lastSent) { return; }
    seq += 1;
    try {
      if (post(JSON.stringify({
        token: token,
        seq: seq,
        active_seconds: seconds,
        scroll_pct: scrollPct,
        scroll_mode: mode,
        interacted: interacted
      }))) {
        lastSent = state;
      }
    } catch (error) {
      lastSent = null;
    }
  }

  function restart() {
    var now = performance.now();
    visible = true;
    mark = now;
    lastInput = now;
  }

  function onInput(event) {
    if (!event.isTrusted) { return; }
    integrate();
    lastInput = performance.now();
    interacted = true;
  }

  function onScroll(event) {
    if (event.isTrusted && scrollMode !== null) { measureScroll(); }
  }

  function carryLabels(event) {
    var link = event.target && event.target.closest ? event.target.closest("a[href]") : null;
    if (!link || typeof link.href !== "string") { return; }
    var url;
    try { url = new URL(link.href); } catch (error) { return; }
    if (url.origin !== origin || (url.pathname !== base && !pagePath.test(url.pathname))) { return; }
    Object.keys(labels).forEach(function (name) {
      if (!url.searchParams.has(name)) { url.searchParams.set(name, labels[name]); }
    });
    link.href = url.href;
  }

  ["keydown", "pointerdown", "mousemove", "wheel", "touchstart", "touchmove"].forEach(function (name) {
    window.addEventListener(name, onInput, { capture: true, passive: true });
  });
  window.addEventListener("scroll", onScroll, { capture: true, passive: true });
  document.addEventListener("agnes:fit-view", function (event) {
    var view = event.detail;
    fitView = view && isFinite(view.top) && isFinite(view.bottom) ? { top: Number(view.top), bottom: Number(view.bottom) } : null;
    measureScroll();
  });

  document.addEventListener("visibilitychange", function () {
    if (document.visibilityState === "visible") {
      restart();
    } else {
      report();
      visible = false;
    }
  });
  window.addEventListener("pagehide", function () {
    report();
    visible = false;
  });
  window.addEventListener("pageshow", function (event) {
    if (event.persisted) { restart(); }
  });

  if (Object.keys(labels).length) {
    document.addEventListener("click", carryLabels, true);
    document.addEventListener("auxclick", carryLabels, true);
  }

  if (document.readyState === "complete") {
    measureScroll();
  } else {
    window.addEventListener("load", measureScroll);
  }
  window.setInterval(report, reportMs);
})();
