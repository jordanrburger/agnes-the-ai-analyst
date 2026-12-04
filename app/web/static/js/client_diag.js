/* client_diag.js — client-side diagnostics ring buffer.
 *
 * Loaded FIRST and non-deferred by _app_scripts.html (before every other
 * script in the file, including modal.js/app.js) so its window.onerror /
 * unhandledrejection listeners and fetch() wrapper are installed before
 * anything later on the page can throw or fetch. Keeps the last 20 entries
 * IN MEMORY, and each entry is also posted once to /api/telemetry/client-errors
 * (capped per page) so an admin sees it in the instance log without waiting for
 * a report. The "Report a problem" dialog (issue_report.js) still reads the
 * snapshot at submit time.
 *
 * Exposes window.AgnesDiag.snapshot() -> {recent_errors: [...]}.
 * See docs/issue-reporting.md.
 */
(function () {
  "use strict";

  var MAX = 20;
  var LIMIT = 300;
  var buf = [];

  var ENDPOINT = "/api/telemetry/client-errors";
  var SEND_CAP = 20;
  var sent = 0;
  var queue = [];
  var seen = {};
  var timer = null;
  var rawFetch = window.fetch;

  function flush() {
    timer = null;
    if (!queue.length || !rawFetch) return;
    var batch = queue.splice(0, 20);
    try {
      rawFetch.call(window, ENDPOINT, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ errors: batch }),
        credentials: "same-origin",
        keepalive: true,
      }).catch(function () {});
    } catch (e) {}
  }

  function report(entry) {
    if (sent >= SEND_CAP) return;
    var key = entry.kind + "|" + entry.message + "|" + (entry.source || "") + "|" + (entry.status || "");
    if (seen[key]) return;
    if (entry.message.indexOf(ENDPOINT) !== -1) return;
    seen[key] = 1;
    sent += 1;
    var out = { kind: entry.kind, message: entry.message, path: location.pathname.slice(0, LIMIT) };
    if (entry.source) out.source = entry.source;
    if (typeof entry.status === "number") out.status = entry.status;
    queue.push(out);
    if (!timer) timer = setTimeout(flush, 2000);
  }

  function push(entry) {
    buf.push(entry);
    if (buf.length > MAX) buf.shift();
    report(entry);
  }

  function trunc(s) {
    s = String(s == null ? "" : s);
    return s.length > LIMIT ? s.slice(0, LIMIT) : s;
  }

  function stripQuery(u) {
    try {
      var x = new URL(u, location.href);
      return x.origin + x.pathname;
    } catch (e) {
      return trunc(u);
    }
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

  window.AgnesDiag = {
    snapshot: function () {
      return { recent_errors: buf.slice() };
    },
  };
})();
