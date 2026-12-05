/* client_diag.js — client-side diagnostics and browser activity reporting.
 *
 * Loaded FIRST and non-deferred by _app_scripts.html so its error listeners and
 * fetch() wrapper exist before anything later on the page can throw or fetch.
 * Keeps the last 20 errors IN MEMORY for the "Report a problem" dialog
 * (issue_report.js reads window.AgnesDiag.snapshot()), and reports pageviews,
 * clicks, form submits, errors and timings to POST /api/telemetry/web-events.
 * Never reads input values, query strings, labels or page content. See
 * docs/observability.md -> Browser activity.
 */
(function () {
  "use strict";

  var MAX = 20;
  var LIMIT = 300;
  var buf = [];

  var ENDPOINT = "/api/telemetry/web-events";
  var ERROR_CAP = 20;
  var QUEUE_CAP = 300;
  var BUDGET = 120;
  var NAV_BUDGET = 30;
  var BUDGET_WINDOW = 60000;
  var BATCH = 50;
  var FLUSH_MS = 15000;
  var BACKOFF_START = 30000;
  var BACKOFF_MAX = 300000;
  var MAX_FAILS = 3;
  var CLICKABLE = "button,[role=button],[role=tab],[role=menuitem],a[href],input[type=submit]";

  var rawFetch = window.fetch;
  var queue = [];
  var seen = {};
  var errorsSent = 0;
  var stamps = [];
  var navStamps = [];
  var timer = null;
  var errorsOnly = false;
  var stopped = false;
  var backoff = 0;
  var fails = 0;
  var inflight = false;

  function trunc(s, n) {
    s = String(s == null ? "" : s);
    n = n || LIMIT;
    return s.length > n ? s.slice(0, n) : s;
  }

  function stripQuery(u) {
    try {
      var x = new URL(u, location.href);
      return x.origin + x.pathname;
    } catch (e) {
      return trunc(String(u).split("?")[0].split("#")[0]);
    }
  }

  function makeVisit() {
    var chars = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789_-";
    var out = "";
    var i;
    try {
      var a = new Uint8Array(16);
      window.crypto.getRandomValues(a);
      for (i = 0; i < 16; i++) out += chars.charAt(a[i] % 64);
    } catch (e) {
      out = "";
      for (i = 0; i < 16; i++) out += chars.charAt(Math.floor(Math.random() * 64));
    }
    return out;
  }

  var VISIT_KEY = "agnes:web-visit";

  function tabVisit() {
    try {
      var kept = window.sessionStorage.getItem(VISIT_KEY);
      if (kept && /^[A-Za-z0-9_-]{8,40}$/.test(kept)) return kept;
      var made = makeVisit();
      window.sessionStorage.setItem(VISIT_KEY, made);
      return made;
    } catch (e) {
      return makeVisit();
    }
  }

  var visit = tabVisit();

  function currentPath() {
    return trunc(location.pathname || "/", LIMIT);
  }

  function requeue(batch) {
    queue = batch.concat(queue);
    if (queue.length > QUEUE_CAP) queue = queue.slice(0, QUEUE_CAP);
  }

  function retryDelay(res, failed) {
    var next = backoff ? Math.min(backoff * 2, BACKOFF_MAX) : BACKOFF_START;
    var secs = 0;
    try {
      secs = res && res.headers ? parseInt(res.headers.get("Retry-After"), 10) : 0;
    } catch (e) {}
    if (secs > 0 && secs <= BACKOFF_MAX / 1000) next = Math.max(next, secs * 1000);
    backoff = next;
    return next;
  }

  function later(batch, res, countFail) {
    var drop = false;
    if (countFail) {
      fails += 1;
      drop = fails >= MAX_FAILS;
    }
    if (!drop) requeue(batch);
    var delay = retryDelay(res);
    if (timer) clearTimeout(timer);
    timer = null;
    if (queue.length) timer = setTimeout(flush, delay);
  }

  function flush(final) {
    if (timer) {
      clearTimeout(timer);
      timer = null;
    }
    if (stopped || !rawFetch) {
      queue = [];
      return;
    }
    if (inflight && !final) return;
    var batch = queue.splice(0, BATCH);
    if (!batch.length) return;
    inflight = true;
    try {
      rawFetch
        .call(window, ENDPOINT, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ events: batch }),
          credentials: "same-origin",
          keepalive: true,
        })
        .then(function (res) {
          inflight = false;
          if (res && res.ok) {
            fails = 0;
            backoff = 0;
            if (res.headers && res.headers.get("X-Agnes-Web-Events") === "errors-only") {
              errorsOnly = true;
              queue = queue.filter(function (e) {
                return e.kind === "error";
              });
            }
            if (queue.length) flush();
          } else if (res && res.status === 429) {
            later(batch, res, false);
          } else if (res && res.status >= 500) {
            later(batch, res, true);
          } else if (res && (res.status === 401 || res.status === 403)) {
            stopped = true;
            queue = [];
          } else {
            if (queue.length) flush();
          }
        })
        .catch(function () {
          inflight = false;
          later(batch, null, true);
        });
    } catch (e) {
      inflight = false;
    }
  }

  function schedule() {
    if (!timer) timer = setTimeout(flush, FLUSH_MS);
  }

  function emit(ev) {
    if (stopped) return;
    if (ev.kind !== "error") {
      if (errorsOnly) return;
      var lane = ev.kind === "action" ? stamps : navStamps;
      var cap = ev.kind === "action" ? BUDGET : NAV_BUDGET;
      var t = Date.now();
      while (lane.length && t - lane[0] > BUDGET_WINDOW) lane.shift();
      if (lane.length >= cap) return;
      lane.push(t);
    }
    ev.id = makeVisit();
    ev.visit = visit;
    if (!ev.path) ev.path = currentPath();
    queue.push(ev);
    schedule();
  }

  function report(entry) {
    if (errorsSent >= ERROR_CAP) return;
    var key = entry.kind + "|" + entry.message + "|" + (entry.source || "") + "|" + (entry.status || "");
    if (seen[key]) return;
    if (entry.message.indexOf(ENDPOINT) !== -1) return;
    seen[key] = 1;
    errorsSent += 1;
    var ev = { kind: "error", name: entry.kind, detail: trunc(entry.message) };
    if (typeof entry.status === "number") ev.status = entry.status;
    emit(ev);
  }

  function push(entry) {
    buf.push(entry);
    if (buf.length > MAX) buf.shift();
    try {
      report(entry);
    } catch (e) {}
  }

  window.addEventListener("error", function (e) {
    push({
      ts: new Date().toISOString(),
      kind: "error",
      message: trunc(e.message),
      source: trunc((e.filename || "") + ":" + (e.lineno || 0)),
    });
  });

  window.addEventListener("unhandledrejection", function (e) {
    var r = e.reason;
    push({
      ts: new Date().toISOString(),
      kind: "rejection",
      message: trunc(r && (r.message || r)),
    });
  });

  if (window.fetch) {
    var orig = window.fetch;
    window.fetch = function (input, init) {
      var method = (init && init.method) || (input && input.method) || "GET";
      var url = typeof input === "string" ? input : (input && input.url) || "";
      return orig.apply(this, arguments).then(
        function (res) {
          if (!res.ok) {
            push({
              ts: new Date().toISOString(),
              kind: "fetch",
              message: method.toUpperCase() + " " + stripQuery(url),
              status: res.status,
            });
          }
          return res;
        },
        function (err) {
          if (err && err.name === "AbortError") throw err;
          push({
            ts: new Date().toISOString(),
            kind: "fetch",
            message: method.toUpperCase() + " " + stripQuery(url) + " failed: " + trunc(err && err.message),
          });
          throw err;
        }
      );
    };
  }

  function now() {
    return typeof performance !== "undefined" && performance.now ? performance.now() : Date.now();
  }

  var visibleSince = document.visibilityState === "hidden" ? null : now();
  var visibleMs = 0;
  var lastPath = null;

  function restartClock() {
    visibleMs = 0;
    visibleSince = document.visibilityState === "hidden" ? null : now();
  }

  function pageTime() {
    if (lastPath === null) return;
    var ms = Math.round(visibleMs + (visibleSince === null ? 0 : now() - visibleSince));
    if (ms >= 0 && ms <= 3600000) emit({ kind: "timing", name: "page_time", path: lastPath, duration_ms: ms });
    restartClock();
  }

  function pathChanged() {
    var p = currentPath();
    if (p === lastPath) return;
    pageTime();
    lastPath = p;
    restartClock();
    emit({ kind: "pageview", path: p });
  }

  function wrapHistory(name) {
    var h = window.history;
    if (!h || typeof h[name] !== "function") return;
    var original = h[name];
    h[name] = function () {
      var r = original.apply(this, arguments);
      try {
        pathChanged();
      } catch (e) {}
      return r;
    };
  }

  function sendLoadTiming() {
    try {
      var nav = performance.getEntriesByType("navigation")[0];
      if (!nav) return;
      var t = nav.loadEventEnd > 0 ? nav.loadEventEnd : nav.domContentLoadedEventEnd;
      if (t > 0 && t <= 3600000) emit({ kind: "timing", name: "page_load", duration_ms: Math.round(t) });
    } catch (e) {}
  }

  function ignored(el) {
    if (!el || !el.closest) return true;
    if (el.closest("[data-no-track]") || el.closest("#issue-dialog")) return true;
    return !!el.closest("[contenteditable=''],[contenteditable=true],textarea");
  }

  function hrefPath(a) {
    try {
      var u = new URL(a.getAttribute("href"), location.href);
      return u.origin === location.origin ? u.pathname : "";
    } catch (e) {
      return "";
    }
  }

  function describe(el) {
    var d = el.getAttribute("data-testid") || el.getAttribute("name") || el.id || "";
    if (!d && el.tagName === "A") {
      var p = hrefPath(el);
      if (p) d = "link " + p;
    }
    if (!d) d = (el.getAttribute("role") || el.tagName || "").toLowerCase();
    return trunc(d, LIMIT);
  }

  var burst = { el: null, times: [], reported: false };

  function onClick(e) {
    var start = e.target && e.target.nodeType === 1 ? e.target : e.target && e.target.parentElement;
    if (!start || !start.closest || ignored(start)) return;
    var el = start.closest(CLICKABLE);
    if (!el) return;
    var detail = describe(el);
    var ev = { kind: "action", name: "click" };
    if (detail) ev.detail = detail;
    emit(ev);

    var t = now();
    if (burst.el !== el) burst = { el: el, times: [], reported: false };
    burst.times.push(t);
    while (burst.times.length && t - burst.times[0] > 1000) burst.times.shift();
    if (burst.times.length >= 3 && !burst.reported) {
      burst.reported = true;
      var rage = { kind: "action", name: "rage_click" };
      if (detail) rage.detail = detail;
      emit(rage);
    }
    if (burst.times.length < 3) burst.reported = false;
  }

  function onSubmit(e) {
    var f = e.target;
    if (!f || !f.getAttribute || ignored(f)) return;
    var d = f.getAttribute("name") || f.id || "";
    if (!d) {
      try {
        d = new URL(f.getAttribute("action") || location.href, location.href).pathname;
      } catch (err) {}
    }
    var ev = { kind: "action", name: "submit" };
    if (d) ev.detail = trunc(d);
    emit(ev);
  }

  function guard(fn) {
    return function (e) {
      try {
        fn(e);
      } catch (err) {}
    };
  }

  try {
    wrapHistory("pushState");
    wrapHistory("replaceState");
    window.addEventListener("popstate", guard(pathChanged));
    document.addEventListener("click", guard(onClick), true);
    document.addEventListener("submit", guard(onSubmit), true);
    window.addEventListener(
      "pagehide",
      guard(function () {
        pageTime();
        flush(true);
      })
    );
    document.addEventListener(
      "visibilitychange",
      guard(function () {
        if (document.visibilityState === "hidden") {
          if (visibleSince !== null) visibleMs += now() - visibleSince;
          visibleSince = null;
          flush(true);
        } else if (visibleSince === null) {
          visibleSince = now();
        }
      })
    );
    pathChanged();
    window.addEventListener(
      "pageshow",
      guard(function (e) {
        if (!e || !e.persisted) return;
        lastPath = null;
        pathChanged();
      })
    );
    if (document.readyState === "complete") {
      setTimeout(sendLoadTiming, 0);
    } else {
      window.addEventListener("load", function () {
        setTimeout(sendLoadTiming, 0);
      });
    }
  } catch (e) {}

  window.AgnesDiag = {
    snapshot: function () {
      return { recent_errors: buf.slice() };
    },
  };
})();
