/* The live-data helper, wave-2 spec §2.3 — `Agnes.data`, `Agnes.refresh`,
 * `Agnes.freshness`, `Agnes.onData`, `Agnes.live`.
 *
 * WHERE THIS RUNS. Inside the published document, appended by the reader
 * router after the last byte, exactly like `reader-menu.js`. The document has
 * an opaque origin (its CSP says `sandbox` without `allow-same-origin`) and
 * holds no cookie worth having; its ONE credential is the short-lived data
 * token on this script tag's `data-token` attribute, and the CSP's
 * `connect-src` names this host and nothing else — so these fetches are the
 * only network the document has, and they can only go home.
 *
 * WHY `credentials: "omit"`. The reader host's own cookies (`pub_session`,
 * `pub_unlock_*`) must never ride an author-script-triggered request: the
 * token is the whole authority here, deliberately, so that what the document
 * can do is exactly what the token says and not what the browser happens to
 * be carrying.
 *
 * WHAT IT NEVER DOES. It does not retry a 403 (a dead token means reload the
 * page, and a retry loop against an auth failure is just a slow attack), it
 * never polls faster than the artifact's own `refresh_min_interval_s` (the
 * author's cadence is a server-side rule, and this is the client honouring it
 * rather than discovering it), and it pauses entirely while the tab is
 * hidden — a background tab that keeps a warehouse busy is a cost nobody
 * asked for.
 */
(function () {
  "use strict";

  var script = document.currentScript;
  if (!script) { return; }
  var share = script.getAttribute("data-share") || "";
  var token = script.getAttribute("data-token") || "";
  /* An anonymous reader of an artifact whose author published its snapshot
   * has no token; the read routes answer it without one, refresh does not. */
  var publicSnapshot = script.getAttribute("data-public-snapshot") === "1";
  if (!share || (!token && !publicSnapshot)) { return; }

  var base = "/p/" + encodeURIComponent(share) + "/data";
  var listeners = [];
  var manifest = null;           /* the last /data answer */
  var cache = {};                /* name -> snapshot */
  var timer = null;
  var pollSeconds = 0;

  function headers() {
    if (!token) { return { "Accept": "application/json" }; }
    return { "Authorization": "Bearer " + token, "Accept": "application/json" };
  }

  function call(path, options) {
    var init = options || {};
    init.headers = headers();
    init.credentials = "omit";   /* the token is the only authority; see above */
    init.cache = "no-store";
    return fetch(base + path, init).then(function (response) {
      return response.json().catch(function () { return {}; }).then(function (body) {
        if (!response.ok) {
          var error = new Error((body && body.error) || ("http_" + response.status));
          error.status = response.status;
          error.code = (body && body.error) || null;
          error.detail = body;
          throw error;
        }
        return body;
      });
    });
  }

  function minInterval() {
    var seconds = manifest && manifest.refresh_min_interval_s;
    return seconds > 0 ? seconds : 3600;
  }

  function announce() {
    for (var i = 0; i < listeners.length; i++) {
      try { listeners[i](Agnes.freshness()); } catch (err) { /* an author's handler is not our problem */ }
    }
  }

  function loadManifest() {
    return call("", { method: "GET" }).then(function (body) {
      manifest = body;
      return body;
    });
  }

  function queryEntry(name) {
    var queries = (manifest && manifest.queries) || [];
    for (var i = 0; i < queries.length; i++) {
      if (queries[i].name === name) { return queries[i]; }
    }
    return null;
  }

  var Agnes = {
    /* One query's rows. Resolves with `{columns, rows, refreshed_at,
       stale_seconds, truncated, generation}`; in `viewer` mode a query that
       has not been run for this reader yet answers 409, which is a request to
       refresh rather than a failure, so that is what happens. */
    data: function (name) {
      return call("/" + encodeURIComponent(name), { method: "GET" })
        .catch(function (error) {
          if (error.status === 409 && error.code === "refresh_required") {
            return Agnes.refresh().then(function () {
              return call("/" + encodeURIComponent(name), { method: "GET" });
            });
          }
          throw error;
        })
        .then(function (body) {
          cache[name] = body;
          return body;
        });
    },

    /* Ask for fresh data. `shared` gets a 202 and a job id (the queries run
       in a worker under the artifact's own account); `viewer` gets the rows
       straight back. Either way the manifest is re-read afterwards, so
       `freshness()` and every `onData` handler see the new state. */
    refresh: function () {
      return call("/refresh", { method: "POST" }).then(function (body) {
        cache = {};
        return loadManifest().then(function () {
          announce();
          return body;
        });
      });
    },

    /* What the document should be telling its reader: when the data was last
       refreshed, how stale that is, and whether this reader may refresh. */
    freshness: function () {
      var queries = (manifest && manifest.queries) || [];
      var newest = null;
      var stale = null;
      var error = null;
      var truncated = false;
      for (var i = 0; i < queries.length; i++) {
        var q = queries[i];
        if (q.refreshed_at && (newest === null || q.refreshed_at > newest)) { newest = q.refreshed_at; }
        if (typeof q.stale_seconds === "number" && (stale === null || q.stale_seconds > stale)) {
          stale = q.stale_seconds;
        }
        if (q.last_error && !error) { error = q.last_error; }
        if (q.truncated) { truncated = true; }
      }
      return {
        refreshed_at: newest,
        stale_seconds: stale,
        mode: (manifest && manifest.mode) || "none",
        can_refresh: !!(manifest && manifest.can_refresh),
        next_allowed_at: (manifest && manifest.next_allowed_at) || null,
        last_error: error,
        truncated: truncated,
        queries: queries
      };
    },

    /* Called once the first manifest has loaded, and after every refresh. */
    onData: function (fn) {
      if (typeof fn !== "function") { return; }
      listeners.push(fn);
      if (manifest) { try { fn(Agnes.freshness()); } catch (err) { /* see announce() */ } }
    },

    /* Poll for a FRESHER snapshot — `/data`, never `/refresh`: a document
       that re-queried the warehouse on a timer is exactly what the author's
       cadence exists to prevent. `0` (or no argument) stops. */
    live: function (seconds) {
      if (timer) { window.clearInterval(timer); timer = null; }
      pollSeconds = Math.max(Number(seconds) || 0, 0);
      if (!pollSeconds) { return; }
      pollSeconds = Math.max(pollSeconds, minInterval());
      timer = window.setInterval(function () {
        if (document.hidden) { return; }   /* a background tab costs nothing */
        loadManifest().then(function () {
          cache = {};
          announce();
        }, function () { /* a transient failure keeps the last state on screen */ });
      }, pollSeconds * 1000);
    },

    /* The one query entry, for a document that wants a description or a row
       count without fetching the rows. */
    query: queryEntry,

    share: share
  };

  window.Agnes = window.Agnes || Agnes;
  if (window.Agnes !== Agnes) {
    /* Somebody (the author, or a second injection) already defined it. Do not
       fight over the global; the first one wins and this one stays inert. */
    return;
  }

  loadManifest().then(function () {
    announce();
    document.dispatchEvent(new CustomEvent("agnes:data", { detail: Agnes.freshness() }));
  }, function () { /* no data is not a reason to break the document */ });
})();
