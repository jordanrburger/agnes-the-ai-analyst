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
 * RENEWAL. The token lives minutes (`data-token-ttl` says how many seconds
 * are left). At two thirds of that the helper trades it, while still valid,
 * for a fresh one at `/data/token`, where the server re-takes every access
 * decision the page render took. A renewal the server REFUSES (401/403/404/
 * 409: access revoked, link or sharing changed, token already expired, data
 * turned off) is final: the helper stops sending anything, and
 * `freshness().disconnected` tells the chrome to ask for a reload. A renewal
 * that merely FAILED (network error, 429, 5xx) is retried with backoff
 * (5 s doubling to 60 s) for as long as the current token is still valid;
 * only when its expiry passes with no successful renewal does the helper
 * disconnect. Concurrent callers share ONE renewal in flight.
 *
 * WHAT IT NEVER DOES. It does not retry a 403 more than once, and only after
 * a renewal succeeded (a dead token means reload the page, and a retry loop
 * against an auth failure is just a slow attack), it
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
  var formResponses = script.getAttribute("data-form-responses") === "1";
  var shownVersion = parseInt(script.getAttribute("data-version") || "", 10);
  var hasData = !!(token || publicSnapshot);
  if (!share || (!hasData && !formResponses)) { return; }

  var base = "/p/" + encodeURIComponent(share) + "/data";
  var progressUrl = "/p/" + encodeURIComponent(share) + "/fetch-progress";
  var preparedUrl = "/p/" + encodeURIComponent(share) + "/prepared";
  var preparedShown = null;
  var preparedRows = Object.create(null);
  var preparedEpoch = -1;
  var preparedUntil = 0;
  var preparedGate = null;
  var preparedOpen = null;
  var preparedEarly = null;
  var preparedEarlyEpoch = 0;
  var started = window.__agnesDataStart;
  window.__agnesDataStart = null;
  if (!started || started.share !== share || started.token !== token) { started = null; }
  var lastRefreshMs = null;
  var listeners = [];
  var progressListeners = [];
  var PROGRESS_POLL_MS = 1000;
  var manifest = null;           /* the last /data answer */
  var cache = {};                /* name -> snapshot */
  var fetchedAt = {};
  var rowReads = Object.create(null);
  var entryGeneration = Object.create(null);
  var cacheGeneration = 0;
  var seeded = emptySeed();
  var seedTimer = null;
  var seedWaiters = [];
  var delivering = null;
  var disclosureEpoch = 0;
  var VERIFICATION_TTL_MS = 60000;
  var timer = null;
  var pollSeconds = 0;
  var refreshing = null;         /* the ONE refresh in flight, see Agnes.refresh */
  var pass = null;
  var renewing = null;           /* the ONE token renewal in flight */
  var renewTimer = null;
  var renewAt = 0;               /* Date.now() after which the token is renewed first */
  var tokenDeadline = 0;         /* Date.now() at which the current token expires (0: unknown) */
  var retryDelay = 0;            /* the next renewal-retry backoff, ms */
  var disconnected = false;      /* a renewal was refused: only a reload helps */
  var direct = null;
  var directGeneration = 0;
  var directOff = false;
  var directSkip = Object.create(null);
  var directResults = Object.create(null);
  var DIRECT_EXTRA_ITEMS = 8;
  var DIRECT_MEMORY_ENTRIES = 64;
  var DIRECT_MEMORY_BYTES = 2097152;
  var DAY_MS = 86400000;
  var DIRECT_BUSY_RETRY_MS = 1500;
  var DIRECT_BODY_BYTES = 60000;
  var DIRECT_IN_FLIGHT = 2;
  var directInFlight = 0;
  var directWaiters = [];
  var directMemory = new Map();
  var directMemoryBytes = 0;
  var directPending = Object.create(null);
  var directClaims = Object.create(null);
  var directRefusals = Object.create(null);
  var directQueue = [];
  var directFlushTimer = null;

  /* The statuses `/data/token` answers when it has DECIDED: 403
     invalid_data_token / sign_in_required / password_required /
     audience_exceeded, 404 for a gone or no-longer-readable artifact, 409
     data_disabled (401 for completeness). Anything else is a failure to
     decide, not a refusal. */
  var REFUSED = { 401: true, 403: true, 404: true, 409: true };
  var RETRY_MIN_MS = 5000;
  var RETRY_MAX_MS = 60000;

  var RELOAD_MESSAGE = "Reload this page to reconnect live data.";

  var DRAFT_MAX_KEY = 200;
  var DRAFT_MAX_VALUE = 32768;
  var DRAFT_SKIP_TYPES = /^(password|file|hidden|submit|button|reset|image)$/;
  var DRAFT_TOKEN = /^[0-9a-f]{32}$/;
  var DRAFT_RESTORE_MS = 5000;
  var DRAFT_RESTORE_WRITES = 5;
  var drafts = {
    port: null, doc: "", restored: false, restoring: false, touched: {}, latest: {},
    custom: {}, customSet: {}, pending: {}, written: {}, writes: {}, observer: null, scheduled: false,
    state: "", submitFields: null
  };
  var RESPOND_FIELDS = 200;

  function draftBytes(text) {
    if (typeof TextEncoder === "function") { return new TextEncoder().encode(text).length; }
    return text.length * 3;
  }

  function scheduleRenewal(ttlSeconds) {
    if (renewTimer) { window.clearTimeout(renewTimer); renewTimer = null; }
    var ttl = Number(ttlSeconds) || 0;
    if (!token || ttl <= 0) { renewAt = 0; tokenDeadline = 0; return; }
    tokenDeadline = Date.now() + ttl * 1000;
    retryDelay = 0;
    var inMs = Math.max(Math.floor(ttl * 1000 * 2 / 3), 1000);
    renewAt = Date.now() + inMs;
    renewTimer = window.setTimeout(function () { renew().catch(function () { /* reported via freshness */ }); }, inMs);
  }

  function disconnect() {
    if (disconnected) { return; }
    disconnected = true;
    if (timer) { window.clearInterval(timer); timer = null; }
    if (renewTimer) { window.clearTimeout(renewTimer); renewTimer = null; }
    announce();
    /* The reader chrome listens for this (it may have no manifest yet). */
    try {
      document.dispatchEvent(new CustomEvent("agnes:data-disconnected", { detail: Agnes.freshness() }));
    } catch (err) { /* a chrome-less document still has freshness() */ }
  }

  function disconnectedError() {
    var error = new Error("disconnected");
    error.status = 0;
    error.code = "disconnected";
    return error;
  }

  /* A renewal that failed without a verdict: try again with backoff while
     the current token still works, never past its expiry. With no known
     expiry (a tag without `data-token-ttl`) it keeps retrying; the server
     then answers 403 once the token has expired, which is a refusal. */
  function retryRenewal() {
    var now = Date.now();
    if (tokenDeadline && now >= tokenDeadline) { disconnect(); return; }
    retryDelay = retryDelay ? Math.min(retryDelay * 2, RETRY_MAX_MS) : RETRY_MIN_MS;
    var wait = tokenDeadline ? Math.min(retryDelay, tokenDeadline - now) : retryDelay;
    /* ONE scheduled retry. A data call before it goes out with the current,
       still-valid token rather than renewing on its own (call() renews first
       only once `renewAt` has passed, i.e. when this timer is due -- which
       also covers a throttled background tab whose timer fires late). */
    renewAt = now + Math.max(wait, 0);
    if (renewTimer) { window.clearTimeout(renewTimer); }
    renewTimer = window.setTimeout(function () {
      renewTimer = null;
      /* At the deadline itself this is the last attempt: a failure then
         disconnects (retryRenewal), a refusal is the server's verdict. */
      renew().catch(function () { /* reported via freshness */ });
    }, Math.max(wait, 0));
  }

  var ROW_CAP = "row_cap_exceeded";
  var TOO_LARGE = "result_too_large";

  function errorText(body, fallback) {
    var code = (body && body.error) || null;
    if ((code === ROW_CAP || code === TOO_LARGE) && typeof body.message === "string" && body.message) { return body.message; }
    return code || fallback;
  }

  function dropRowsIfRefused(error) {
    if (error.code !== "audience_exceeded" || !error.detail || !error.detail.reason) { return; }
    disclosureEpoch += 1;
    preparedShown = null;
    directResults = Object.create(null);
    directForget();
    resetCache();
    fetchedAt = {};
    if (pass) { pass.delivered = Object.create(null); }
    if (delivering) { delivering = Object.create(null); }
  }

  function refusedSince(epoch) {
    if (epoch === disclosureEpoch) { return null; }
    var error = helperError("audience_exceeded", "audience_exceeded");
    error.status = 403;
    error.detail = {};
    return error;
  }

  /* Trade the current, still-valid token for a fresh one. Single-flight: a
     second caller while one renewal is out gets the same promise. A refusal
     disconnects for good; a failure retries (retryRenewal). */
  function renew() {
    if (disconnected) { return Promise.reject(disconnectedError()); }
    if (renewing) { return renewing; }
    renewing = fetch(base + "/token", {
      method: "POST",
      headers: headers(base + "/token"),
      credentials: "omit",
      cache: "no-store"
    }).then(function (response) {
      return response.json().catch(function () { return {}; }).then(function (body) {
        if (!response.ok || !body || !body.token) {
          var error = new Error((body && body.error) || ("http_" + response.status));
          error.status = response.status;
          error.code = (body && body.error) || null;
          error.detail = body;
          dropRowsIfRefused(error);
          if (REFUSED[response.status]) { disconnect(); } else { retryRenewal(); }
          throw error;
        }
        token = body.token;
        scheduleRenewal(body.expires_in);
        return token;
      });
    }, function (error) {
      retryRenewal();            /* the network, not a verdict */
      throw error;
    });
    var settle = function () { renewing = null; };
    renewing.then(settle, settle);
    return renewing;
  }

  function helperError(code, message) {
    var error = new Error(message);
    error.code = code;
    return error;
  }

  var MAX_RESPOND_URL = 60000;

  function utf8ToBase64Url(text) {
    var binary = encodeURIComponent(text).replace(/%([0-9A-F]{2})/g, function (_, hex) {
      return String.fromCharCode(parseInt(hex, 16));
    });
    return window.btoa(binary).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
  }

  function respondUrl(input, ref, fields) {
    var title = input && typeof input.title === "string" && input.title ? input.title : null;
    var payload = { v: 1, title: title, body: input.body, version: isFinite(shownVersion) ? shownVersion : null };
    if (ref) {
      payload.ref = ref;
      payload.page = script.getAttribute("data-page") || "";
      if (fields) { payload.fields = fields; }
    }
    return "/p/" + encodeURIComponent(share) + "/respond#" + utf8ToBase64Url(JSON.stringify(payload));
  }

  function randomHex() {
    if (!window.crypto || typeof window.crypto.getRandomValues !== "function") { return ""; }
    var bytes = new Uint8Array(16);
    window.crypto.getRandomValues(bytes);
    return Array.prototype.map.call(bytes, function (b) { return (b < 16 ? "0" : "") + b.toString(16); }).join("");
  }

  var SHA_K = [];
  var SHA_H = [];
  (function () {
    for (var n = 2; SHA_K.length < 64; n++) {
      var prime = true;
      for (var d = 2; d * d <= n; d++) { if (n % d === 0) { prime = false; break; } }
      if (!prime) { continue; }
      if (SHA_H.length < 8) { SHA_H.push((Math.pow(n, 1 / 2) * 4294967296) | 0); }
      SHA_K.push((Math.pow(n, 1 / 3) * 4294967296) | 0);
    }
  })();

  function utf8(text) {
    if (typeof TextEncoder === "function") { return new TextEncoder().encode(text); }
    var encoded = encodeURIComponent(text);
    var out = [];
    for (var i = 0; i < encoded.length; i++) {
      if (encoded.charAt(i) === "%") {
        out.push(parseInt(encoded.substr(i + 1, 2), 16));
        i += 2;
      } else {
        out.push(encoded.charCodeAt(i));
      }
    }
    return out;
  }

  function rotr(x, n) { return (x >>> n) | (x << (32 - n)); }

  function sha256Hex(text) {
    var bytes = utf8(text);
    var length = bytes.length;
    var total = (((length + 8) >> 6) + 1) * 16;
    var words = [];
    for (var z = 0; z < total; z++) { words.push(0); }
    for (var i = 0; i < length; i++) { words[i >> 2] |= bytes[i] << (24 - (i % 4) * 8); }
    words[length >> 2] |= 0x80 << (24 - (length % 4) * 8);
    words[total - 2] = Math.floor(length / 536870912);
    words[total - 1] = (length * 8) | 0;
    var h = SHA_H.slice();
    var w = [];
    for (var block = 0; block < total; block += 16) {
      for (var t = 0; t < 64; t++) {
        if (t < 16) {
          w[t] = words[block + t];
        } else {
          var w15 = w[t - 15];
          var w2 = w[t - 2];
          w[t] = (w[t - 16] + (rotr(w15, 7) ^ rotr(w15, 18) ^ (w15 >>> 3)) + w[t - 7] +
            (rotr(w2, 17) ^ rotr(w2, 19) ^ (w2 >>> 10))) | 0;
        }
      }
      var a = h[0], b = h[1], c = h[2], d = h[3], e = h[4], f = h[5], g = h[6], k = h[7];
      for (var r = 0; r < 64; r++) {
        var t1 = (k + (rotr(e, 6) ^ rotr(e, 11) ^ rotr(e, 25)) + ((e & f) ^ (~e & g)) + SHA_K[r] + w[r]) | 0;
        var t2 = ((rotr(a, 2) ^ rotr(a, 13) ^ rotr(a, 22)) + ((a & b) ^ (a & c) ^ (b & c))) | 0;
        k = g; g = f; f = e; e = (d + t1) | 0; d = c; c = b; b = a; a = (t1 + t2) | 0;
      }
      h[0] = (h[0] + a) | 0; h[1] = (h[1] + b) | 0; h[2] = (h[2] + c) | 0; h[3] = (h[3] + d) | 0;
      h[4] = (h[4] + e) | 0; h[5] = (h[5] + f) | 0; h[6] = (h[6] + g) | 0; h[7] = (h[7] + k) | 0;
    }
    return h.map(function (part) { return ("0000000" + (part >>> 0).toString(16)).slice(-8); }).join("");
  }

  function fieldHashes(values) {
    if (!values) { return null; }
    var out = {};
    Object.keys(values).slice(0, RESPOND_FIELDS).forEach(function (key) { out[key] = sha256Hex(values[key]).slice(0, 32); });
    return out;
  }

  function headers(url) {
    var out = token ? { "Authorization": "Bearer " + token, "Accept": "application/json" } : { "Accept": "application/json" };
    if (typeof url === "string" && (url === base || url.indexOf(base + "/") === 0)) { out["X-Agnes-Runtime"] = "1"; }
    return out;
  }

  function send(url, method, payload, started, stream) {
    var init = {
      method: method,
      headers: headers(url),
      credentials: "omit",       /* the token is the only authority; see above */
      cache: "no-store"
    };
    if (payload !== undefined) {
      init.headers["Content-Type"] = "application/json";
      init.body = JSON.stringify(payload);
    }
    var epoch = disclosureEpoch;
    var answered = started ? started.then(null, function () { return fetch(url, init); }) : fetch(url, init);
    return answered.then(function (response) {
      if (stream && response.ok) {
        var gone = refusedSince(epoch);
        if (gone) { throw gone; }
        return response;
      }
      return response.json().catch(function () { return {}; }).then(function (body) {
        if (!response.ok) {
          var error = new Error(errorText(body, "http_" + response.status));
          error.status = response.status;
          error.code = (body && body.error) || null;
          error.detail = body;
          dropRowsIfRefused(error);
          throw error;
        }
        var late = refusedSince(epoch);
        if (late) { throw late; }
        return body;
      });
    });
  }

  /* Every data call: renew first when the token is due (a timer in a
     throttled background tab may not have fired), and on a token refusal
     renew once and retry once. */
  function call(path, options) {
    if (!hasData) { return Promise.reject(helperError("no_data", "this document has no live data")); }
    /* Disconnected: nothing will be answered, so nothing is sent. */
    if (disconnected) { return Promise.reject(disconnectedError()); }
    var method = (options && options.method) || "GET";
    var payload = options && options.body;
    var url = (options && options.url) || (base + path);
    var ready = (token && renewAt && Date.now() >= renewAt && !disconnected)
      ? renew().catch(function () { /* the call below reports it */ })
      : Promise.resolve();
    return ready.then(function () {
      if (disconnected) { throw disconnectedError(); }
      var stream = !!(options && options.stream);
      return send(url, method, payload, options && options.started, stream).catch(function (error) {
        if (!token || disconnected || error.status !== 403 || error.code !== "invalid_data_token") { return locked(error); }
        return renew().then(function () { return send(url, method, payload, null, stream).catch(locked); }, function () { throw error; });
      });
    });
  }

  function locked(error) {
    if (token && error.status === 403 && error.code === "password_required") { disconnect(); }
    throw error;
  }

  function minInterval() {
    var seconds = manifest && manifest.refresh_min_interval_s;
    return seconds > 0 ? seconds : 3600;
  }

  function announce(reason, names) {
    var said = reason === "sync" || reason === "progress" ? reason : undefined;
    for (var i = 0; i < listeners.length; i++) {
      try {
        if (said === "progress") { listeners[i](Agnes.freshness(), said, names.slice()); } else { listeners[i](Agnes.freshness(), said); }
      } catch (err) { continue; }
    }
  }

  var cadenceTimer = null;
  var CADENCE_SKEW_RETRY_MS = 30000;
  var MAX_TIMEOUT_MS = 2147483647;
  var CADENCE_MAX_RETRIES = 10;
  var cadenceRetries = 0;

  function watchCadence() {
    if (cadenceTimer) { window.clearTimeout(cadenceTimer); cadenceTimer = null; }
    if (!token || disconnected || !manifest || manifest.can_refresh || !manifest.next_allowed_at) { return; }
    var due = Date.parse(manifest.next_allowed_at);
    if (isNaN(due)) { return; }
    cadenceRetries = 0;
    scheduleCadenceCheck(due > Date.now() ? due - Date.now() + 1000 : CADENCE_SKEW_RETRY_MS);
  }

  function scheduleCadenceCheck(wait) {
    cadenceTimer = window.setTimeout(function () {
      cadenceTimer = null;
      if (disconnected) { return; }
      loadManifest().then(announce, function () {
        if (disconnected || cadenceTimer || cadenceRetries >= CADENCE_MAX_RETRIES) { return; }
        cadenceRetries += 1;
        scheduleCadenceCheck(CADENCE_SKEW_RETRY_MS);
      });
    }, Math.min(wait, MAX_TIMEOUT_MS));
  }

  function preparedWanted() {
    var flag = manifest && manifest.mode === "viewer" ? manifest.prepared : null;
    return !!(token && flag && flag.consent && flag.state !== "needs_reconsent" && !manifest.held);
  }

  function takePrepared() {
    var early = preparedEarly;
    preparedEarly = null;
    if (!preparedWanted()) { return Promise.resolve(false); }
    var asked = early ? preparedEarlyEpoch : disclosureEpoch;
    return (early || call("", { method: "GET", url: preparedUrl })).then(function (body) {
      if (refusedSince(asked)) { return false; }
      var snapshots = body && body.snapshots && typeof body.snapshots === "object" ? body.snapshots : {};
      var names = Object.keys(snapshots);
      if (!body || !body.prepared_at || !names.length) { return false; }
      var kept = 0;
      for (var i = 0; i < names.length; i++) {
        var entry = snapshots[names[i]];
        if (entry && typeof entry === "object" && Array.isArray(entry.rows) && Array.isArray(entry.columns)) {
          preparedRows[names[i]] = entry;
          kept += 1;
        }
      }
      if (!kept) { return false; }
      var until = Date.parse(body.expires_at || "");
      preparedUntil = isNaN(until) ? 0 : until;
      preparedEpoch = disclosureEpoch;
      preparedShown = { at: body.prepared_at, names: names };
      return true;
    }, function () { return false; });
  }

  function openPrepared(loaded) {
    if (!preparedOpen) { return Promise.resolve(false); }
    var finish = preparedOpen;
    var gate = preparedGate;
    preparedOpen = null;
    var step = loaded ? takePrepared() : Promise.resolve(false);
    return step.then(function (shown) {
      if (preparedGate === gate) { preparedGate = null; }
      finish();
      if (shown) {
        announce();
        window.setTimeout(function () {
          Agnes.refresh().then(function (summary) {
            if (summary && summary.status === "done") { preparedShown = null; announce(); }
          }, function () {});
        }, 0);
      }
      return shown;
    });
  }

  function withPrepared(q) {
    if (!q || !manifest || manifest.mode !== "viewer") { return q; }
    if (disconnected || preparedEpoch !== disclosureEpoch || Date.now() >= preparedUntil) { return q; }
    var kept = Object.prototype.hasOwnProperty.call(preparedRows, q.name) ? preparedRows[q.name] : null;
    if (!kept || !kept.refreshed_at || kept.error) { return q; }
    var shown = {};
    for (var key in q) { if (Object.prototype.hasOwnProperty.call(q, key)) { shown[key] = q[key]; } }
    shown.refreshed_at = kept.refreshed_at;
    shown.as_of = kept.as_of || null;
    shown.last_error = null;
    return shown;
  }

  var manifestLoads = 0;

  function loadManifest(early) {
    var load = ++manifestLoads;
    requestLog.manifest = "pending";
    requestLog.manifestReason = null;
    requestLog.generation += 1;
    return call("", { method: "GET", started: early }).then(function (body) {
      if (load !== manifestLoads) { return body; }
      manifest = body;
      requestLog.manifest = "ready";
      requestLog.generation += 1;
      watchCadence();
      return body;
    }, function (error) {
      if (load === manifestLoads) {
        requestLog.manifest = requestOutcome(error);
        requestLog.manifestReason = requestReason(error);
        requestLog.generation += 1;
      }
      throw error;
    });
  }

  /* A shared refresh runs in a worker. Poll its status with backoff (1 s,
     growing to 5 s) and resolve with the job's answer -- or, after
     JOB_WAIT_MS, with `status: "pending"` so a waiting panel is not held
     hostage by a long warehouse run. A pending job is still FOLLOWED after
     that, in the background, with a slower backoff (growing to 30 s) until
     it finishes or `maxWaitS` has passed since the refresh was asked for;
     when it finishes, the manifest is re-read and `onData` fires, so the page
     updates without `Agnes.live()`. `maxWaitS` is the server's own ceiling
     for one refresh run (`max_wait_s` on the 202: every query of a full
     bundle at the configured query timeout, plus margin -- the same budget
     the worker's lease gets), falling back to JOB_FOLLOW_DEFAULT_S. A poll
     that is refused (4xx, or the helper disconnected) stops following; a
     transient failure (network, 5xx) keeps the backoff going. */
  var JOB_WAIT_MS = 60000;
  var JOB_FOLLOW_DEFAULT_S = 3600;

  function followCeilingMs(maxWaitS) {
    return (Number(maxWaitS) > 0 ? Number(maxWaitS) : JOB_FOLLOW_DEFAULT_S) * 1000;
  }

  function refusedError(error) {
    return disconnected || !!(error && error.status >= 400 && error.status < 500 && error.status !== 429);
  }

  function waitForJob(jobId, maxWaitS) {
    var started = Date.now();
    var ceilingMs = followCeilingMs(maxWaitS);
    var delay = 1000;
    var settled = false;
    return new Promise(function (resolve) {
      function finish(value) {
        if (!settled) { settled = true; resolve(value); return true; }
        return false;
      }
      function landedLate() {
        /* The foreground wait already answered "pending"; the run has ended
           (new snapshot, or a failure recorded as last_error), so tell the
           page. */
        resetCache();
        loadManifest().then(announce, function () { /* the last state stays on screen */ });
      }
      function next() {
        var elapsed = Date.now() - started;
        if (!settled && elapsed + delay > JOB_WAIT_MS) {
          finish({ job_id: jobId, status: "pending", error: null });
        }
        if (elapsed + delay > ceilingMs) { return; }   /* stop following */
        window.setTimeout(poll, delay);
        delay = Math.min(Math.round(delay * 1.5), settled ? 30000 : 5000);
      }
      function poll() {
        call("/jobs/" + encodeURIComponent(jobId), { method: "GET" }).then(function (job) {
          var status = job && job.status;
          if (status !== "queued" && status !== "running" && status !== "pending") {
            /* Terminal (done, failed, or anything else the queue reports).
               Past the foreground wait, re-read the manifest either way so
               freshness shows the new snapshot or the run's last_error. */
            if (!finish(job)) { landedLate(); }
            return;
          }
          next();
        }, function (error) {
          if (refusedError(error)) {
            finish({ job_id: jobId, status: "unknown", error: (error && error.code) || "job_status_unavailable" });
            return;
          }
          next();
        });
      }
      window.setTimeout(poll, delay);
    });
  }

  var RUN_FAST_POLL_MS = 120000;
  var following = {};

  function runResult(body) {
    return {
      rows: body.rows || [],
      columns: body.columns || [],
      verification: body.verification || null,
      result_id: body.result_id || null,
      filters_echo: body.filters || null,
      truncated: !!body.truncated,
      refreshed_at: body.computed_at || null,
      run_key: body.run_key || null
    };
  }

  function runFailure(body) {
    var limited = body.error_code === ROW_CAP || body.error_code === TOO_LARGE;
    var failed = helperError(limited ? body.error_code : "run_failed", body.error || "the run failed");
    failed.detail = body;
    return failed;
  }

  function legacyRun(name, options) {
    var payload = {};
    if (options && options.filters) { payload.filters = options.filters; }
    if (options && options.time_range) { payload.time_range = options.time_range; }
    if (options && options.params) { payload.params = options.params; }
    var epoch = disclosureEpoch;
    return call("/" + encodeURIComponent(name) + "/runs", { method: "POST", body: payload }).then(function (body) {
      if (body.status === "ready") { return runResult(body); }
      if (body.status === "failed") { throw runFailure(body); }
      return followRun(name, body.run_key, body.max_wait_s, epoch);
    }).then(function (result) {
      var late = refusedSince(epoch);
      if (late) { throw late; }
      return copyBody(result);
    });
  }

  function followRun(name, runKey, maxWaitS, epoch) {
    var key = name + "\u0000" + runKey + "\u0000" + epoch;
    if (!following[key]) {
      var done = function () { delete following[key]; };
      following[key] = pollRun(name, runKey, maxWaitS, epoch);
      following[key].then(done, done);
    }
    return following[key];
  }

  function pollRun(name, runKey, maxWaitS, epoch) {
    var started = Date.now();
    var ceilingMs = followCeilingMs(maxWaitS);
    var delay = 500;
    return new Promise(function (resolve, reject) {
      function timedOut() { reject(helperError("run_timeout", "the filtered run took too long")); }
      function next() {
        var elapsed = Date.now() - started;
        if (elapsed >= ceilingMs) { timedOut(); return; }
        window.setTimeout(poll, Math.min(delay, ceilingMs - elapsed));
        delay = Math.min(Math.round(delay * 1.5), elapsed < RUN_FAST_POLL_MS ? 5000 : 15000);
      }
      function poll() {
        var late = refusedSince(epoch);
        if (late) { reject(late); return; }
        call("/" + encodeURIComponent(name) + "/runs/" + encodeURIComponent(runKey), { method: "GET" }).then(function (body) {
          if (body.status === "ready") { resolve(runResult(body)); return; }
          if (body.status === "failed") {
            reject(runFailure(body));
            return;
          }
          next();
        }, function (error) {
          if (error && error.code === "run_not_found") { timedOut(); return; }
          if (refusedError(error)) {
            reject(error);
            return;
          }
          next();
        });
      }
      window.setTimeout(poll, delay);
    });
  }

  function autoRefresh() {
    var queries = (manifest && manifest.queries) || [];
    var due = false;
    for (var i = 0; i < queries.length; i++) {
      if (queries[i].auto_refresh_due) { due = true; }
    }
    if (!due || disconnected || refreshing) { return; }
    call("/auto-refresh", { method: "POST" }).then(function (body) {
      if (!body || !body.enqueued || !body.job_id) { return; }
      return waitForJob(body.job_id, body.max_wait_s).then(function (job) {
        if (job && job.status === "pending") { return; }
        resetCache();
        return loadManifest().then(announce);
      });
    }).catch(function () {});
  }

  function dueOnOpen() {
    if (!token || disconnected || refreshing || !manifest || manifest.mode !== "viewer") { return false; }
    if (manifest.held || !manifest.can_refresh) { return false; }
    var queries = manifest.queries || [];
    for (var i = 0; i < queries.length; i++) {
      if (queries[i] && queries[i].refreshed_at) { return true; }
    }
    return false;
  }

  function refreshOnOpen() {
    if (directWanted() || dueOnOpen()) { Agnes.refresh().catch(function () {}); }
  }

  function directWanted() {
    return !directOff && !!token && !disconnected && !!manifest && manifest.mode === "viewer" &&
      manifest.direct === true && !manifest.held;
  }

  function directSkipped() {
    for (var name in directSkip) {
      if (Object.prototype.hasOwnProperty.call(directSkip, name)) { return true; }
    }
    return false;
  }

  function directFallback(error) {
    if (!error) { return false; }
    return (error.status === 404 && error.code === "direct_unavailable") ||
      (error.status === 429 && error.code === "direct_open_busy") || (!error.status && !error.code);
  }

  function directError(failure) {
    var detail = { error: failure.code, message: failure.message || failure.code, hint: failure.hint || null };
    var error = new Error(errorText(detail, failure.code));
    error.status = Number(failure.status) || 500;
    error.code = failure.code;
    error.detail = detail;
    return error;
  }

  function directBody(line) {
    return {
      columns: Array.isArray(line.columns) ? line.columns : [],
      rows: Array.isArray(line.rows) ? line.rows : [],
      row_count: typeof line.row_count === "number" ? line.row_count : null,
      truncated: !!line.truncated,
      refreshed_at: line.refreshed_at || null,
      stale_seconds: 0,
      last_error: null,
      verification: line.verification || null,
      generation: line.generation
    };
  }

  function directKept(kept) {
    if (kept.error) { return { promise: Promise.reject(directError(kept.error)), at: kept.at }; }
    return { promise: Promise.resolve(copyBody(kept.body)), at: kept.at };
  }

  function directKeep(stream, name, kept, always) {
    var slot = stream.pending[name];
    delete stream.pending[name];
    kept.at = Date.now();
    kept.epoch = stream.epoch;
    var current = stream === direct && stream.epoch === disclosureEpoch;
    if (current) {
      directResults[name] = kept;
      delete preparedRows[name];
      entryGeneration[name] = (entryGeneration[name] || 0) + 1;
      delete cache[name];
      delete rowReads[name];
    }
    if (slot) { slot.resolve(current || always ? kept : null); }
  }

  function directRelease(stream) {
    Object.keys(stream.pending).forEach(function (name) {
      var slot = stream.pending[name];
      delete stream.pending[name];
      slot.resolve(null);
    });
  }

  function directLine(stream, text) {
    var line = JSON.parse(text);
    if (!line || typeof line !== "object" || line.generation !== stream.generation) { return; }
    if (line.done === true) { stream.done = true; return; }
    var name = line.name;
    if (typeof name !== "string" || !stream.pending[name]) { return; }
    if (line.error && line.error.code === "direct_unsupported") {
      directSkip[name] = true;
      var slot = stream.pending[name];
      delete stream.pending[name];
      slot.resolve(null);
      return;
    }
    var failed = line.error && typeof line.error.code === "string";
    if (failed) { directRefuseQuery(name, line.error); }
    directKeep(stream, name, failed ? { error: line.error } : { body: directBody(line) });
    if (stream === direct) { announce("progress", [name]); }
  }

  function directFailRest(stream, failure, always) {
    Object.keys(stream.pending).forEach(function (name) { directKeep(stream, name, { error: failure }, always); });
  }

  function directRead(stream, response) {
    var reader = response && response.body && typeof response.body.getReader === "function" ? response.body.getReader() : null;
    var broken = { code: "live_data_stream_broken", status: 502, message: "the numbers stopped arriving; refresh the report to try again" };
    if (!reader || typeof TextDecoder !== "function") { directFailRest(stream, broken); return Promise.resolve(); }
    stream.reader = reader;
    var decoder = new TextDecoder();
    var buffered = "";
    var received = false;
    function pump() {
      return reader.read().then(function (chunk) {
        if (chunk.value && chunk.value.length) { received = true; }
        if (stream !== direct || stream.epoch !== disclosureEpoch) {
          reader.cancel().catch(function () {});
          directRelease(stream);
          return null;
        }
        buffered += chunk.done ? decoder.decode() : decoder.decode(chunk.value, { stream: true });
        var at = buffered.indexOf("\n");
        while (at >= 0) {
          var text = buffered.slice(0, at);
          buffered = buffered.slice(at + 1);
          if (text.trim()) { directLine(stream, text); }
          at = buffered.indexOf("\n");
        }
        if (!chunk.done) { return pump(); }
        if (buffered.trim()) { directLine(stream, buffered); }
        if (!stream.done) { stream.failed = broken; }
        directFailRest(stream, broken);
        return null;
      });
    }
    return pump().then(null, function (error) {
      if (!received && stream === direct) { throw error; }
      stream.failed = broken;
      directFailRest(stream, broken);
    });
  }

  function directStart() {
    var names = [];
    ((manifest && manifest.queries) || []).forEach(function (query) {
      if (query && typeof query.name === "string" && !directSkip[query.name]) { names.push(query.name); }
    });
    directGeneration += 1;
    var stream = {
      generation: directGeneration, epoch: disclosureEpoch, names: names, pending: Object.create(null),
      done: false, failed: null, reader: null
    };
    names.forEach(function (name) {
      var slot = {};
      slot.promise = new Promise(function (resolve) { slot.resolve = resolve; });
      stream.pending[name] = slot;
    });
    var previous = direct;
    direct = stream;
    if (previous && previous.reader) { previous.reader.cancel().catch(function () {}); }
    return stream;
  }

  function directSlot(stream) {
    if (directInFlight < DIRECT_IN_FLIGHT && !directWaiters.length) {
      directInFlight += 1;
      return Promise.resolve(true);
    }
    return new Promise(function (resolve) { directWaiters.push({ stream: stream, resolve: resolve }); });
  }

  function refreshDirect() {
    var stream = directStart();
    var started = Date.now();
    var slotted = false;
    var run = directSlot(stream).then(function (granted) {
      if (!granted) {
        directRelease(stream);
        return { status: "superseded", error: null, refreshed: false, generation: stream.generation };
      }
      slotted = true;
      started = Date.now();
      return refreshDirectSend(stream, started);
    });
    refreshing = run;
    var settle = function () {
      if (refreshing === run) { refreshing = null; }
      if (slotted) { directFinished(); }
      refreshState();
    };
    run.then(settle, settle);
    refreshState();
    return run;
  }

  function refreshDirectSend(stream, started) {
    return call("/query", { method: "POST", body: { queries: stream.names, generation: stream.generation }, stream: true })
      .then(function (response) { return directRead(stream, response); })
      .then(function () {
        lastRefreshMs = Date.now() - started;
        if (stream === direct && !stream.failed) { directForget(); }
        if (stream === direct && directSkipped()) {
          refreshing = null;
          return Agnes.refresh();
        }
        announce();
        return {
          status: stream.failed ? "failed" : "done",
          error: stream.failed ? stream.failed.code : null,
          refreshed: !stream.failed,
          generation: stream.generation
        };
      }, function (error) {
        if (stream === direct && directFallback(error)) {
          directOff = true;
          refreshing = null;
          var legacy = Agnes.refresh();
          directRelease(stream);
          return legacy;
        }
        if (stream === direct) {
          directResults = Object.create(null);
          directForget();
        }
        directFailRest(stream, { code: error.code || "refresh_failed", status: error.status || 500, message: error.message }, true);
        throw error;
      });
  }

  function directCanonical(value) {
    if (Array.isArray(value)) { return "[" + value.map(directCanonical).join(",") + "]"; }
    if (value && typeof value === "object") {
      return "{" + Object.keys(value).sort().map(function (key) {
        return JSON.stringify(key) + ":" + directCanonical(value[key]);
      }).join(",") + "}";
    }
    return JSON.stringify(value === undefined ? null : value);
  }

  function directCodePoints(text) {
    var points = [];
    for (var i = 0; i < text.length; i++) {
      var point = text.codePointAt(i);
      points.push(point);
      if (point > 0xffff) { i += 1; }
    }
    return points;
  }

  function directOrder(a, b) {
    var left = a && typeof a === "object" && typeof a.date === "string" ? a.date : a;
    var right = b && typeof b === "object" && typeof b.date === "string" ? b.date : b;
    if (typeof left !== typeof right) { return typeof left < typeof right ? -1 : 1; }
    if (typeof left === "string") {
      var x = directCodePoints(left);
      var y = directCodePoints(right);
      for (var i = 0; i < Math.min(x.length, y.length); i++) {
        if (x[i] !== y[i]) { return x[i] - y[i]; }
      }
      return x.length - y.length;
    }
    if (left === right) { return 0; }
    return left < right ? -1 : 1;
  }

  function directSorted(values) {
    if (!values.every(function (value) { return value === null || typeof value !== "object" || !Array.isArray(value); })) {
      return values;
    }
    return values.slice().sort(directOrder);
  }

  function directNormal(field, value) {
    if (field === "time_range" || !value || typeof value !== "object" || Array.isArray(value)) { return value; }
    var out = {};
    Object.keys(value).sort().forEach(function (key) {
      var member = value[key];
      if (field === "filters") {
        out[key] = directSorted(Array.isArray(member) ? member : [member]);
      } else {
        out[key] = Array.isArray(member) ? directSorted(member) : member;
      }
    });
    return out;
  }

  function directToday() { return Math.floor(Date.now() / DAY_MS); }

  function directVariant(name, options) {
    var opts = options || {};
    var asked = { name: name };
    var given = false;
    ["params", "filters", "time_range"].forEach(function (field) {
      var value = opts[field];
      if (value === undefined || value === null) { return; }
      if (typeof value === "object" && !Array.isArray(value) && !Object.keys(value).length) { return; }
      asked[field] = directNormal(field, JSON.parse(JSON.stringify(value)));
      given = true;
    });
    if (!given) { return null; }
    var day = directToday();
    return { body: asked, day: day, key: name + "\u0000" + directCanonical(asked) + "\u0000" + day };
  }

  function directRemembered(key) {
    var kept = directMemory.get(key);
    if (!kept) { return null; }
    directMemory.delete(key);
    var stale = Date.now() - kept.at >= minInterval() * 1000;
    if (stale || kept.epoch !== disclosureEpoch || kept.day !== directToday()) {
      directMemoryBytes -= kept.bytes;
      return null;
    }
    directMemory.set(key, kept);
    return kept;
  }

  function directRemember(key, result, bytes, epoch, day) {
    var old = directMemory.get(key);
    if (old) {
      directMemory.delete(key);
      directMemoryBytes -= old.bytes;
    }
    if (epoch !== disclosureEpoch || day !== directToday() || bytes > DIRECT_MEMORY_BYTES) { return; }
    directMemory.set(key, { result: result, bytes: bytes, epoch: epoch, day: day, at: Date.now() });
    directMemoryBytes += bytes;
    while (directMemory.size > DIRECT_MEMORY_ENTRIES || directMemoryBytes > DIRECT_MEMORY_BYTES) {
      var oldest = directMemory.keys().next().value;
      directMemoryBytes -= directMemory.get(oldest).bytes;
      directMemory.delete(oldest);
    }
  }

  function directForget() {
    directMemory = new Map();
    directMemoryBytes = 0;
  }

  function directForgetKey(key) {
    var kept = directMemory.get(key);
    if (!kept) { return; }
    directMemoryBytes -= kept.bytes;
    directMemory.delete(key);
  }

  function directForgetQuery(name) {
    var prefix = name + "\u0000";
    Array.from(directMemory.keys()).forEach(function (key) {
      if (key.indexOf(prefix) !== 0) { return; }
      directMemoryBytes -= directMemory.get(key).bytes;
      directMemory.delete(key);
    });
  }

  function directRefuseQuery(name, failure) {
    if (!directRefused(failure) || directOwnValues(failure)) { return; }
    directForgetQuery(name);
    if (failure.code === "filter_not_allowed") { return; }
    var last = directRefusals[name];
    directRefusals[name] = { count: (last ? last.count : 0) + 1, failure: failure };
  }

  function directRefusalCount(name) {
    var last = directRefusals[name];
    return last ? last.count : 0;
  }

  var OWN_VALUE_REFUSALS = {
    invalid_filters: true, invalid_time_range: true, time_range_outside_entry: true, no_filters: true,
    params_not_allowed: true, filters_not_allowed: true, invalid_parameter_value: true,
    parameter_out_of_range: true, parameter_not_allowed: true, missing_parameter: true, unexpected_parameter: true
  };
  var OWN_RESULT_LIMITS = { row_cap_exceeded: true, result_too_large: true };

  function directRefused(failure) {
    var status = Number(failure && failure.status);
    return !!failure && failure.code !== "direct_unsupported" && status > 0 && status < 500;
  }

  function directOwnValues(failure) {
    return OWN_RESULT_LIMITS[failure.code] === true ||
      (Number(failure.status) === 422 && OWN_VALUE_REFUSALS[failure.code] === true);
  }

  function directUnclaim(name, scope) {
    var claim = scope + "\u0000" + name;
    var prior = directClaims[claim];
    delete directClaims[claim];
    if (prior) { directDrop(prior, scope); }
  }

  function directRunResult(line) {
    return {
      rows: Array.isArray(line.rows) ? line.rows : [],
      columns: Array.isArray(line.columns) ? line.columns : [],
      verification: line.verification || null,
      result_id: null,
      filters_echo: line.filters || null,
      truncated: !!line.truncated,
      refreshed_at: line.refreshed_at || null,
      run_key: null
    };
  }

  function directRunError(failure) {
    var status = Number(failure.status) || 500;
    var error = helperError(status < 500 ? failure.code : "run_failed", failure.message || failure.code);
    error.status = status;
    error.detail = { error: failure.code, message: failure.message || failure.code, status: error.status };
    return error;
  }

  function directSettle(pending, value, error) {
    if (pending.done) { return; }
    pending.done = true;
    if (directPending[pending.key] === pending) { delete directPending[pending.key]; }
    if (pending.request) { pending.request.live -= 1; }
    if (error) { pending.reject(error); } else { pending.resolve(value); }
  }

  function directInterest(pending, scope) {
    if (scope === null) { pending.anyone = true; } else { pending.scopes[scope] = true; }
  }

  function directAbort(request) {
    request.aborted = true;
    if (request.reader) { request.reader.cancel().catch(function () {}); }
  }

  function directDrop(key, scope) {
    var pending = directPending[key];
    if (!pending) { return; }
    delete pending.scopes[scope];
    if (pending.anyone || Object.keys(pending.scopes).length) { return; }
    var request = pending.request;
    directSettle(pending, null, helperError("superseded", "a newer selection replaced this one"));
    if (!request) {
      var at = directQueue.indexOf(pending);
      if (at >= 0) { directQueue.splice(at, 1); }
      return;
    }
    if (request.live <= 0) { directAbort(request); }
  }

  function directLegacy(pending) {
    pending.request = null;
    legacyRun(pending.name, pending.body).then(function (result) {
      directSettle(pending, result);
    }, function (error) {
      directSettle(pending, null, error);
    });
  }

  function directRun(name, options) {
    if (!directWanted() || directSkip[name]) { return null; }
    var scope = options && typeof options.scope === "string" ? options.scope : null;
    var variant = directVariant(name, options);
    if (!variant) {
      if (scope !== null) { directUnclaim(name, scope); }
      return null;
    }
    var claim = scope === null ? null : scope + "\u0000" + name;
    var prior = claim === null ? null : directClaims[claim];
    if (claim !== null) { directClaims[claim] = variant.key; }
    var pending = directPending[variant.key];
    if (pending) { directInterest(pending, scope); }
    if (prior && prior !== variant.key) { directDrop(prior, scope); }
    var kept = directRemembered(variant.key);
    if (kept) { return Promise.resolve(copyBody(kept.result)); }
    if (!pending) {
      pending = {
        key: variant.key, name: name, body: variant.body, day: variant.day, scopes: Object.create(null),
        anyone: false, request: null, done: false
      };
      pending.promise = new Promise(function (resolve, reject) {
        pending.resolve = resolve;
        pending.reject = reject;
      });
      directPending[variant.key] = pending;
      directInterest(pending, scope);
      directQueue.push(pending);
      if (!directFlushTimer) { directFlushTimer = window.setTimeout(directFlush, 0); }
    }
    return pending.promise;
  }

  function directFinished() {
    directInFlight -= 1;
    while (directWaiters.length && directInFlight < DIRECT_IN_FLIGHT) {
      var waiter = directWaiters.shift();
      if (waiter.stream !== direct) {
        waiter.resolve(false);
        continue;
      }
      directInFlight += 1;
      waiter.resolve(true);
    }
    if (directQueue.length && !directFlushTimer) { directFlushTimer = window.setTimeout(directFlush, 0); }
  }

  function directFlush() {
    directFlushTimer = null;
    if ((directInFlight >= DIRECT_IN_FLIGHT || directWaiters.length) && directWanted()) { return; }
    var most = Math.max(1, ((manifest && manifest.queries) || []).length + DIRECT_EXTRA_ITEMS);
    var size = 0;
    var take = 0;
    while (take < directQueue.length && take < most) {
      var bytes = draftBytes(JSON.stringify(directQueue[take].body)) + 1;
      if (take > 0 && size + bytes > DIRECT_BODY_BYTES) { break; }
      size += bytes;
      take += 1;
    }
    var batch = directQueue.splice(0, take);
    if (directQueue.length) { directFlushTimer = window.setTimeout(directFlush, 0); }
    if (!batch.length) { return; }
    if (!directWanted()) {
      batch.forEach(directLegacy);
      return;
    }
    directGeneration += 1;
    var request = {
      generation: directGeneration, epoch: disclosureEpoch, items: batch, live: batch.length,
      reader: null, aborted: false, received: false
    };
    batch.forEach(function (pending) {
      pending.request = request;
      pending.refusals = directRefusalCount(pending.name);
    });
    var queries = batch.map(function (pending) { return pending.body; });
    directInFlight += 1;
    call("/query", { method: "POST", body: { queries: queries, generation: request.generation }, stream: true })
      .then(function (response) { return directRunsRead(request, response); })
      .then(null, function (error) { directRunsFailed(request, error); })
      .then(directFinished, directFinished);
  }

  function directRunsOpen(request) {
    return request.items.filter(function (pending) { return pending.request === request && !pending.done; });
  }

  function directRunsEnd(request, failure) {
    directRunsOpen(request).forEach(function (pending) { directSettle(pending, null, failure); });
  }

  function directRetry(pendings) {
    pendings.forEach(function (pending) {
      pending.retried = true;
      pending.request = null;
    });
    window.setTimeout(function () {
      var waiting = pendings.filter(function (pending) { return !pending.done; });
      if (!waiting.length) { return; }
      directQueue = waiting.concat(directQueue);
      if (!directFlushTimer) { directFlushTimer = window.setTimeout(directFlush, 0); }
    }, DIRECT_BUSY_RETRY_MS);
  }

  function directRunsFailed(request, error) {
    if (request.aborted) { return; }
    var open = directRunsOpen(request);
    if (error && error.status === 429 && error.code === "direct_open_busy") {
      var again = open.filter(function (pending) { return !pending.retried; });
      open.forEach(function (pending) { if (pending.retried) { directSettle(pending, null, error); } });
      if (again.length) { directRetry(again); }
      return;
    }
    if (directFallback(error)) {
      if (error.status === 404 && error.code === "direct_unavailable") { directOff = true; }
      open.forEach(directLegacy);
      return;
    }
    directForget();
    open.forEach(function (pending) { directSettle(pending, null, error); });
  }

  function directRunLine(request, text) {
    var line = JSON.parse(text);
    if (!line || typeof line !== "object" || line.generation !== request.generation) { return; }
    if (line.done === true) { return; }
    var positions = Array.isArray(line.items) ? line.items : [line.item];
    var failed = !!(line.error && typeof line.error.code === "string");
    if (failed && directRefused(line.error)) {
      var named = positions.some(function (position) {
        var asked = typeof position === "number" ? request.items[position] : null;
        return !!asked && asked.request === request && asked.name === line.name;
      });
      if (named) { directRefuseQuery(line.name, line.error); }
    }
    var result = failed ? null : directRunResult(line);
    var bytes = failed ? 0 : draftBytes(text);
    positions.forEach(function (position) {
      var pending = typeof position === "number" ? request.items[position] : null;
      if (!pending || pending.request !== request || pending.done || pending.name !== line.name) { return; }
      if (failed) {
        if (line.error.code === "direct_unsupported") {
          directSkip[pending.name] = true;
          request.live -= 1;
          directLegacy(pending);
          return;
        }
        directForgetKey(pending.key);
        directSettle(pending, null, directRunError(line.error));
        return;
      }
      if (directRefusalCount(pending.name) !== pending.refusals) {
        directSettle(pending, null, directRunError(directRefusals[pending.name].failure));
        return;
      }
      directRemember(pending.key, result, bytes, request.epoch, pending.day);
      directSettle(pending, copyBody(result));
    });
  }

  function directRunsRead(request, response) {
    var reader = response && response.body && typeof response.body.getReader === "function" ? response.body.getReader() : null;
    var broken = directError({ code: "live_data_stream_broken", status: 502, message: "the numbers stopped arriving; try the selection again" });
    if (!reader || typeof TextDecoder !== "function") {
      directRunsEnd(request, broken);
      return null;
    }
    request.reader = reader;
    if (request.aborted) {
      reader.cancel().catch(function () {});
      return null;
    }
    var decoder = new TextDecoder();
    var buffered = "";
    function pump() {
      return reader.read().then(function (chunk) {
        if (chunk.value && chunk.value.length) { request.received = true; }
        if (request.aborted) { return null; }
        var gone = refusedSince(request.epoch);
        if (gone) {
          reader.cancel().catch(function () {});
          directRunsEnd(request, gone);
          return null;
        }
        buffered += chunk.done ? decoder.decode() : decoder.decode(chunk.value, { stream: true });
        var at = buffered.indexOf("\n");
        while (at >= 0) {
          var text = buffered.slice(0, at);
          buffered = buffered.slice(at + 1);
          if (text.trim()) { directRunLine(request, text); }
          at = buffered.indexOf("\n");
        }
        if (!chunk.done) { return pump(); }
        if (buffered.trim()) { directRunLine(request, buffered); }
        directRunsEnd(request, broken);
        return null;
      });
    }
    return pump().then(null, function (error) {
      if (!request.received) { throw error; }
      directRunsEnd(request, broken);
    });
  }

  function directReadOnce(name) {
    if (!directWanted() || directSkip[name]) { return null; }
    var kept = directResults[name];
    if (kept && kept.epoch === disclosureEpoch) { return directKept(kept); }
    if (!direct || direct.epoch !== disclosureEpoch) { Agnes.refresh().catch(function () {}); }
    var prepared = preparedRead(name);
    if (prepared) { return prepared; }
    var stream = direct;
    var slot = stream && stream.epoch === disclosureEpoch ? stream.pending[name] : null;
    if (!slot) { return null; }
    return { promise: slot.promise.then(function (kept) { return kept ? directKept(kept).promise : readOnce(name).promise; }), at: 0 };
  }

  function withDirect(q) {
    if (!q || !directWanted()) { return q; }
    var kept = Object.prototype.hasOwnProperty.call(directResults, q.name) ? directResults[q.name] : null;
    if (!kept || kept.epoch !== disclosureEpoch) { return q; }
    var shown = {};
    for (var key in q) { if (Object.prototype.hasOwnProperty.call(q, key)) { shown[key] = q[key]; } }
    if (kept.body) {
      shown.refreshed_at = kept.body.refreshed_at;
      shown.last_attempt_at = kept.body.refreshed_at;
      shown.as_of = null;
      shown.row_count = kept.body.row_count;
      shown.truncated = kept.body.truncated;
      shown.stale_seconds = 0;
      shown.last_error = null;
      shown.refusal = null;
      shown.run_date = null;
      shown.missing_columns = (kept.body.verification && kept.body.verification.missing_columns) || null;
    } else {
      shown.refreshed_at = null;
      shown.last_error = kept.error.message || kept.error.code;
      shown.missing_columns = null;
      shown.refusal = kept.error.refusal || null;
    }
    return shown;
  }

  function withDirectNotices(q, shown) {
    var listed = {};
    for (var key in q) { if (Object.prototype.hasOwnProperty.call(q, key)) { listed[key] = q[key]; } }
    listed.missing_columns = shown.missing_columns || null;
    listed.refusal = shown.refusal || null;
    return listed;
  }

  var HOLD_POLL_MS = 5000;
  var HOLD_POLL_MAX_MS = 300000;
  var holdPolling = false;
  var holdExhausted = false;

  function holdKey() {
    var held = manifest && manifest.held;
    return held ? held.state + "|" + (held.message || "") : "";
  }

  function followHold() {
    if (holdPolling || holdExhausted || disconnected) { return; }
    holdPolling = true;
    var started = Date.now();
    var delay = HOLD_POLL_MS;
    var before = holdKey();
    function finish() {
      holdPolling = false;
      if (holdKey() !== before) {
        holdExhausted = false;
        resetCache();
        announce();
      }
    }
    function poll() {
      loadManifest().then(function () {
        var held = manifest && manifest.held;
        if (held && held.state === "pending" && !disconnected) {
          if (Date.now() - started + delay > HOLD_POLL_MAX_MS) {
            holdExhausted = true;
            finish();
            return;
          }
          window.setTimeout(poll, delay);
          delay = Math.min(Math.round(delay * 1.5), 15000);
          return;
        }
        finish();
      }, function () {
        if (disconnected || Date.now() - started + delay > HOLD_POLL_MAX_MS) {
          holdExhausted = true;
          holdPolling = false;
          return;
        }
        window.setTimeout(poll, delay);
        delay = Math.min(Math.round(delay * 1.5), 15000);
      });
    }
    window.setTimeout(poll, delay);
  }

  function fetchesExpected() {
    if (!token) { return false; }
    if (!manifest) { return true; }
    if (manifest.mode && manifest.mode !== "viewer") { return false; }
    var queries = manifest.queries || [];
    for (var i = 0; i < queries.length; i++) {
      if (queries[i] && queries[i].over === "fetches") { return true; }
    }
    return false;
  }

  function refreshState() {
    if (typeof CustomEvent === "function") {
      document.dispatchEvent(new CustomEvent("agnes:data-refreshing", { detail: { refreshing: !!refreshing } }));
    }
  }

  function emitProgress(progress) {
    for (var i = 0; i < progressListeners.length; i++) {
      try { progressListeners[i](progress); } catch (ignored) { continue; }
    }
    if (typeof CustomEvent === "function") {
      document.dispatchEvent(new CustomEvent("agnes:data-progress", { detail: progress }));
    }
  }

  function watchProgress(pending) {
    if (!fetchesExpected()) { return; }
    var settled = false;
    var shown = false;
    var waiting = null;
    function schedule() {
      if (!settled && !disconnected) { waiting = window.setTimeout(poll, PROGRESS_POLL_MS); }
    }
    function poll() {
      waiting = null;
      if (settled || disconnected) { return; }
      if (document.hidden) { schedule(); return; }
      call("", { method: "GET", url: progressUrl }).then(function (body) {
        if (settled) { return; }
        if (body && body.state === "running") {
          shown = true;
          emitProgress(body);
        }
        schedule();
      }, function (error) {
        if (!settled && !refusedError(error)) { schedule(); }
      });
    }
    function stop() {
      settled = true;
      if (waiting) { window.clearTimeout(waiting); waiting = null; }
      if (shown) { emitProgress({ state: "idle" }); }
    }
    pending.then(stop, stop);
    schedule();
  }

  function copyBody(body) {
    if (!body || typeof body !== "object") { return body; }
    return typeof structuredClone === "function" ? structuredClone(body) : JSON.parse(JSON.stringify(body));
  }

  function emptySeed() {
    return { generation: -1, at: Object.create(null), bodies: Object.create(null), refusals: Object.create(null) };
  }

  function releaseSeeds() {
    seeded = emptySeed();
    if (seedTimer) { window.clearTimeout(seedTimer); seedTimer = null; }
  }

  function resetCache() {
    cache = {};
    cacheGeneration += 1;
    releaseSeeds();
    preparedRows = Object.create(null);
  }

  function dropExpiredPrepared() {
    if (!(Date.now() >= preparedUntil)) { return; }
    for (var name in preparedRows) {
      if (!Object.prototype.hasOwnProperty.call(preparedRows, name)) { continue; }
      entryGeneration[name] = (entryGeneration[name] || 0) + 1;
      delete cache[name];
      delete fetchedAt[name];
    }
    preparedRows = Object.create(null);
    preparedShown = null;
  }

  function preparedRead(name) {
    dropExpiredPrepared();
    if (disconnected || preparedEpoch !== disclosureEpoch) { return null; }
    if (!Object.prototype.hasOwnProperty.call(preparedRows, name)) { return null; }
    return { promise: Promise.resolve(copyBody(preparedRows[name])), at: Date.now() };
  }

  function seedFromRefresh(body) {
    releaseSeeds();
    if (!body || body.job_id) { return; }
    seedEntries(body);
  }

  function seedEntries(body) {
    if (!body || !body.snapshots || typeof body.snapshots !== "object" || !Array.isArray(body.omitted)) { return; }
    if (seeded.generation !== cacheGeneration) {
      seeded = emptySeed();
      seeded.generation = cacheGeneration;
    }
    var now = Date.now();
    var name;
    for (name in body.snapshots) {
      if (!Object.prototype.hasOwnProperty.call(body.snapshots, name)) { continue; }
      var entry = body.snapshots[name];
      if (entry && typeof entry === "object" && Array.isArray(entry.rows) && Array.isArray(entry.columns)) {
        forgetSeed(name);
        seeded.bodies[name] = entry;
        seeded.at[name] = now;
      }
    }
    var refused = body.refused && typeof body.refused === "object" ? body.refused : {};
    for (name in refused) {
      if (!Object.prototype.hasOwnProperty.call(refused, name)) { continue; }
      var refusal = refused[name];
      var capped = refusal && refusal.status === 422 && refusal.body && refusal.body.error === ROW_CAP;
      if (refusal && (refusal.status === 409 || capped) && refusal.body && typeof refusal.body.error === "string") {
        forgetSeed(name);
        seeded.refusals[name] = refusal;
        seeded.at[name] = now;
      }
    }
    if (seedTimer) { window.clearTimeout(seedTimer); }
    seedTimer = window.setTimeout(releaseSeeds, VERIFICATION_TTL_MS);
  }

  function keepSeeds(kept) {
    kept.generation = cacheGeneration;
    seeded = kept;
    if (seedTimer) { window.clearTimeout(seedTimer); }
    seedTimer = window.setTimeout(releaseSeeds, VERIFICATION_TTL_MS);
  }

  function forgetSeed(name) {
    delete seeded.bodies[name];
    delete seeded.refusals[name];
    delete seeded.at[name];
  }

  function takeSeed(name) {
    var body = seeded.bodies[name];
    var refusal = seeded.refusals[name];
    var at = seeded.at[name] || 0;
    forgetSeed(name);
    if (disconnected || seeded.generation !== cacheGeneration) { return null; }
    var seed = body ? { body: body, at: at } : refusal ? { refusal: refusal, at: at } : null;
    return seed && !seedLapsed(seed) ? seed : null;
  }

  function seedLapsed(seed) {
    if (Date.now() - seed.at >= VERIFICATION_TTL_MS) { return true; }
    var expiresAt = seed.body && seed.body.verification && seed.body.verification.expires_at;
    return Boolean(expiresAt) && !(Date.parse(expiresAt) > Date.now());
  }

  function seedRead(seed, name) {
    if (disconnected || seedLapsed(seed)) { return { promise: readRows(name), at: 0 }; }
    if (seed.body) { return { promise: Promise.resolve(copyBody(seed.body)), at: seed.at }; }
    var error = new Error(errorText(seed.refusal.body, "refused"));
    error.status = seed.refusal.status;
    error.code = seed.refusal.body.error;
    error.detail = copyBody(seed.refusal.body);
    dropRowsIfRefused(error);
    return { promise: Promise.reject(error), at: seed.at };
  }

  function readOnce(name) {
    dropExpiredPrepared();
    var viaDirect = directReadOnce(name);
    if (viaDirect) { return viaDirect; }
    if (delivering && delivering[name]) { return seedRead(delivering[name], name); }
    var seed = takeSeed(name);
    if (seed && delivering) { delivering[name] = seed; }
    if (seed && pass) { pass.delivered[name] = seed; }
    if (seed) { return seedRead(seed, name); }
    if (pass && pass.progressive && !disconnected) {
      var kept = Object.prototype.hasOwnProperty.call(cache, name) && cache[name] ? { body: cache[name], at: fetchedAt[name] || 0 } : null;
      if (kept && !(kept.body.verification && seedLapsed(kept))) {
        return { promise: Promise.resolve(copyBody(kept.body)), at: kept.at };
      }
      if (pass.done[name] && pass.delivered[name] && pass.epoch === disclosureEpoch) {
        return seedRead(pass.delivered[name], name);
      }
      if (!pass.done[name] && pass.cold[name]) { return { promise: Promise.reject(notYetRun()), at: 0 }; }
    }
    var prepared = preparedRead(name);
    if (prepared) { return prepared; }
    return { promise: readRows(name), at: 0 };
  }

  function generationOf(name) {
    return cacheGeneration + ":" + (entryGeneration[name] || 0);
  }

  function notYetRun() {
    var error = helperError("refresh_required", "this query has not been run for you yet");
    error.status = 409;
    return error;
  }

  function progressed(poll) {
    if (!pass) { return; }
    var names = poll && Array.isArray(poll.completed) ? poll.completed : [];
    var fresh = [];
    for (var i = 0; i < names.length; i++) {
      var name = names[i];
      if (typeof name !== "string" || pass.done[name]) { continue; }
      pass.done[name] = true;
      delete preparedRows[name];
      entryGeneration[name] = (entryGeneration[name] || 0) + 1;
      delete cache[name];
      delete rowReads[name];
      fresh.push(name);
    }
    if (!fresh.length) { return; }
    seedEntries(poll);
    var waiters = seedWaiters;
    var woken = [];
    var delivered = Object.create(null);
    seedWaiters = [];
    for (var j = 0; j < waiters.length; j++) {
      var waiter = waiters[j];
      if (!pass.done[waiter.name]) { seedWaiters.push(waiter); continue; }
      if (!(waiter.name in delivered)) { delivered[waiter.name] = takeSeed(waiter.name); }
      waiter.seed = delivered[waiter.name];
      woken.push(waiter);
    }
    delivering = Object.create(null);
    for (name in delivered) {
      if (delivered[name]) { delivering[name] = delivered[name]; }
    }
    try {
      for (var k = 0; k < woken.length; k++) { woken[k].wake(); }
      announce("progress", fresh);
    } finally {
      for (name in delivering) { pass.delivered[name] = delivering[name]; }
      delivering = null;
    }
  }

  function followViewerRun(start) {
    var started = Date.now();
    var ceilingMs = followCeilingMs(start.max_wait_s);
    var after = Number(start.sequence) || 0;
    var delay = Number(start.poll_after_ms) > 0 ? Number(start.poll_after_ms) : 1000;
    return new Promise(function (resolve, reject) {
      function next() {
        if (Date.now() - started + delay > ceilingMs) {
          resolve({ run_id: start.run_id, status: "pending", error: null });
          return;
        }
        window.setTimeout(poll, delay);
      }
      function poll() {
        var path = "/refresh/" + encodeURIComponent(start.run_id) + "?after=" + after;
        call(path, { method: "GET" }).then(function (body) {
          if (Number(body.sequence) > after) { after = Number(body.sequence); }
          progressed(body);
          if (body.status === "running") { next(); return; }
          if (body.status === "failed") { reject(runError(body.error)); return; }
          resolve(body);
        }, function (error) {
          if (refusedError(error)) { reject(error); return; }
          next();
        });
      }
      window.setTimeout(poll, delay);
    });
  }

  function runError(failure) {
    var body = (failure && failure.body) || {};
    var code = body.error || "refresh_failed";
    var error = new Error(code);
    error.status = (failure && failure.status) || 500;
    error.code = code;
    error.detail = body;
    dropRowsIfRefused(error);
    return error;
  }

  function startRefresh(retries) {
    var path = !manifest || manifest.mode === "viewer" ? "/refresh?progressive=1" : "/refresh";
    return call(path, { method: "POST" }).then(function (body) {
      if (body && body.run_id) {
        pass.progressive = true;
        return followViewerRun(body).then(function (run) { return { body: body, run: run }; }, function (error) {
          if (retries > 0 && error && error.status === 404 && error.code === "refresh_run_unknown") {
            pass.done = Object.create(null);
            pass.delivered = Object.create(null);
            return startRefresh(retries - 1);
          }
          throw error;
        });
      }
      var wait = body && body.job_id ? waitForJob(body.job_id, body.max_wait_s) : Promise.resolve(null);
      return wait.then(function (job) { return { body: body, job: job }; });
    });
  }

  function refreshSummary(outcome) {
    var summary = {};
    var source = outcome.run || outcome.body || {};
    for (var key in source) {
      if (Object.prototype.hasOwnProperty.call(source, key) && !(outcome.run && RUN_ONLY[key])) { summary[key] = source[key]; }
    }
    var job = outcome.job;
    if (outcome.run) {
      summary.status = outcome.run.status === "done" && outcome.run.refreshed === false ? "not_refreshed" : outcome.run.status;
      summary.error = null;
    } else if (job) {
      summary.status = job.status;
      summary.error = job.error || null;
      if (job.generation !== undefined && job.generation !== null) { summary.generation = job.generation; }
    } else {
      summary.status = outcome.body && outcome.body.refreshed === false ? "not_refreshed" : "done";
      summary.error = null;
    }
    return summary;
  }

  var RUN_ONLY = { completed: true, snapshots: true, refused: true, omitted: true, sequence: true, poll_after_ms: true };

  function deliverToWaiters() {
    var delivered = Object.create(null);
    var waiters = seedWaiters;
    seedWaiters = [];
    for (var i = 0; i < waiters.length; i++) {
      var name = waiters[i].name;
      if (!delivered[name]) {
        var seed = takeSeed(name);
        if (seed) { delivered[name] = seed; }
      }
      waiters[i].seed = delivered[name] || null;
    }
    return delivered;
  }

  function readRows(name) {
    var shared = rowReads[name];
    if (shared && shared.cache === cache && shared.manifest === manifest) { return shared.promise.then(copyBody); }
    var promise = call("/" + encodeURIComponent(name), { method: "GET" });
    var entry = { cache: cache, manifest: manifest, promise: promise };
    rowReads[name] = entry;
    var release = function () {
      if (rowReads[name] === entry) { delete rowReads[name]; }
    };
    promise.then(release, release);
    return promise;
  }

  function queryEntry(name) {
    var queries = (manifest && manifest.queries) || [];
    for (var i = 0; i < queries.length; i++) {
      if (queries[i].name === name) { return queries[i]; }
    }
    return null;
  }

  var BINDING_MARK = "agnes-binding";
  var requestLog = {
    generation: 0, latest: Object.create(null), touched: Object.create(null),
    manifest: "pending", manifestReason: null
  };
  var REFUSED_CODES = {
    audience_exceeded: true, code_review_pending: true, principal_not_supported: true, disconnected: true,
    sign_in_required: true, password_required: true, invalid_data_token: true, version_not_current: true,
    filter_not_allowed: true
  };
  var STATE_RANK = { ready: 0, timed_out: 1, failed: 2, refused: 3, pending: 4 };
  var componentsRef = null;

  function requestOutcome(error) {
    var code = (error && error.code) || null;
    if (code === "run_timeout") { return "timed_out"; }
    if (disconnected || REFUSED_CODES[code] || (error && (error.status === 401 || error.status === 403))) { return "refused"; }
    return "failed";
  }

  function requestReason(error) {
    if (error && error.code) { return String(error.code).slice(0, 64); }
    return error && error.status ? "http_" + error.status : "failed";
  }

  function bodyOutcome(body) {
    if (!body || !Array.isArray(body.columns)) { return { state: "failed", reason: "data_unavailable", rows: null }; }
    var rows = Array.isArray(body.rows) ? body.rows.length : null;
    if (typeof body.error === "string" && body.error) { return { state: "failed", reason: body.error.slice(0, 64), rows: null }; }
    if (body.columns.length === 0 && !(body.row_count > 0) && !rows && typeof body.last_error === "string" && body.last_error) {
      return { state: "failed", reason: body.last_error.slice(0, 64), rows: null };
    }
    return { state: "ready", reason: null, rows: rows };
  }

  function track(name, variant, promise, mark) {
    var key = String(name).slice(0, 64);
    requestLog.generation += 1;
    requestLog.touched[key] = requestLog.generation;
    if (mark === BINDING_MARK) { return promise; }
    var record = { name: key, generation: requestLog.generation, state: "pending", reason: null, rows: null };
    var byName = requestLog.latest[key] || (requestLog.latest[key] = Object.create(null));
    if (variant.indexOf("run:") === 0) {
      Object.keys(byName).forEach(function (other) { if (other.indexOf("run:") === 0) { delete byName[other]; } });
    }
    byName[variant] = record;
    var done = function (outcome) {
      record.state = outcome.state;
      record.reason = outcome.reason;
      record.rows = outcome.rows;
      if (byName[variant] === record) { requestLog.generation += 1; }
    };
    promise.then(function (body) { done(bodyOutcome(body)); }, function (error) {
      done({ state: requestOutcome(error), reason: requestReason(error), rows: null });
    });
    return promise;
  }

  function runVariant(options) {
    var opts = options || {};
    return "run:" + JSON.stringify([opts.filters || null, opts.time_range || null, opts.params || null]);
  }

  function componentsApi() {
    if (!componentsRef) {
      var found = window.AgnesComponents;
      if (found && typeof found.bindings === "function") { componentsRef = found; }
    }
    return componentsRef;
  }

  function displayedBindings() {
    var api = componentsApi();
    if (!api) { return []; }
    var listed;
    try { listed = api.bindings(); } catch (err) { return []; }
    if (!Array.isArray(listed)) { return []; }
    return listed.filter(function (item) { return item && typeof item === "object"; }).map(function (item) {
      return {
        painted: item.painted === true,
        queries: Array.isArray(item.queries) ? item.queries.map(String) : [],
        outcomes: Array.isArray(item.outcomes) ? item.outcomes : []
      };
    });
  }

  function worse(current, candidate) {
    return !current || STATE_RANK[candidate.state] > STATE_RANK[current.state] ? candidate : current;
  }

  function queryStates(bindings) {
    var names = [];
    var seen = Object.create(null);
    var add = function (name) {
      var key = typeof name === "string" ? name.slice(0, 64) : "";
      if (key && !seen[key]) { seen[key] = true; names.push(key); }
    };
    ((manifest && manifest.queries) || []).forEach(function (entry) { add(entry && entry.name); });
    Object.keys(requestLog.latest).forEach(add);
    bindings.forEach(function (binding) { binding.queries.forEach(add); });
    return names.map(function (name) {
      var worst = null;
      var byName = requestLog.latest[name];
      if (byName) {
        Object.keys(byName).forEach(function (variant) { worst = worse(worst, byName[variant]); });
      }
      bindings.forEach(function (binding) {
        if (binding.queries.indexOf(name) < 0) { return; }
        if (!binding.painted) {
          worst = worse(worst, { state: "pending", reason: "not_painted", rows: null });
          return;
        }
        binding.outcomes.forEach(function (outcome) {
          if (!outcome || String(outcome.name) !== name || !(outcome.state in STATE_RANK)) { return; }
          worst = worse(worst, {
            state: outcome.state,
            reason: outcome.reason ? String(outcome.reason).slice(0, 64) : null,
            rows: typeof outcome.rows === "number" ? outcome.rows : null
          });
        });
      });
      if (!worst) { return { name: name, state: "not_requested", reason: null, rows: null, generation: null }; }
      return { name: name, state: worst.state, reason: worst.reason, rows: worst.rows, generation: requestLog.touched[name] || null };
    });
  }

  var bindingSignature = "";
  var TRACE_FORMATS = { number: true, percent: true, currency: true, text: true };
  var TRACE_RESULT = /^[A-Za-z0-9_-]{1,64}$/;
  var TRACE_TEXT = 200;
  var TRACE_SELECTOR = 300;
  var TRACE_DEFAULT_ELEMENTS = 500;
  var TRACE_MAX_ELEMENTS = 2000;

  function markAttr(el, name, value) {
    if (value) { el.setAttribute(name, value); } else { el.removeAttribute(name); }
  }

  function boundName(value) {
    if (typeof value !== "string" || !value.trim()) { return ""; }
    return value.trim().length <= 200 ? value.trim() : "";
  }

  function cssIdent(value) {
    if (window.CSS && typeof window.CSS.escape === "function") { return window.CSS.escape(value); }
    return String(value).replace(/^(\d)|[^A-Za-z0-9_\-\u00a0-\uffff]/g, function (match, digit) {
      return "\\" + (digit || match).charCodeAt(0).toString(16) + " ";
    });
  }

  function selectorOf(el) {
    var parts = [];
    var node = el;
    while (node && node.nodeType === 1) {
      if (node.id) { parts.unshift("#" + cssIdent(node.id)); break; }
      var tag = String(node.tagName || "").toLowerCase();
      var parent = node.parentElement;
      if (!parent) { parts.unshift(tag); break; }
      var index = 1;
      for (var sib = node.previousElementSibling; sib; sib = sib.previousElementSibling) {
        if (sib.tagName === node.tagName) { index += 1; }
      }
      parts.unshift(tag + ":nth-of-type(" + index + ")");
      node = parent;
    }
    var selector = parts.join(" > ");
    return selector.length <= TRACE_SELECTOR ? selector : "";
  }

  function shownOnScreen(el) {
    if (typeof el.getClientRects === "function" && el.getClientRects().length === 0) { return false; }
    if (typeof window.getComputedStyle !== "function") { return true; }
    var own = window.getComputedStyle(el);
    if (own.visibility === "hidden" || own.visibility === "collapse") { return false; }
    for (var node = el; node && node.nodeType === 1; node = node.parentElement) {
      var style = window.getComputedStyle(node);
      if (style.display === "none" || parseFloat(style.opacity) === 0) { return false; }
    }
    return true;
  }

  function numberSeparators() {
    var found = ",.";
    try {
      new Intl.NumberFormat().formatToParts(12345.6).forEach(function (part) {
        if (part.type === "group") { found = part.value + found.charAt(1); }
        if (part.type === "decimal") { found = found.charAt(0) + part.value; }
      });
    } catch (err) { return ",."; }
    return found;
  }

  function nearAttr(el, root, name) {
    var holder = typeof el.closest === "function" ? el.closest("[" + name + "]") : null;
    if (!holder || !(holder === root || (typeof root.contains === "function" && root.contains(holder)))) { return null; }
    return { el: holder, value: holder.getAttribute(name) };
  }

  function typedKey(found) {
    if (!found) { return null; }
    var type = found.el.getAttribute("data-agnes-key-type");
    var text = String(found.value);
    if (type === "number" && text.trim() !== "" && isFinite(Number(text))) { return Number(text); }
    if (type === "boolean" && (text === "true" || text === "false")) { return text === "true"; }
    return text.slice(0, 200);
  }

  function shownText(el) {
    var text = typeof el.innerText === "string" ? el.innerText : el.textContent;
    return String(text || "").replace(/\s+/g, " ").trim().slice(0, TRACE_TEXT);
  }

  function traceRow(found) {
    return found && /^[0-9]{1,7}$/.test(String(found.value)) ? Number(found.value) : null;
  }

  function traceEntry(el) {
    var root = typeof el.closest === "function" ? el.closest("[data-agnes-query],[data-agnes-dataset]") : null;
    if (!root) { return null; }
    var dataset = root.getAttribute("data-agnes-dataset");
    var query = String((dataset !== null ? dataset : root.getAttribute("data-agnes-query")) || "").trim().slice(0, 64);
    var field = boundName(el.getAttribute("data-agnes-column"));
    if (!query || !field) { return null; }
    var keyField = nearAttr(el, root, "data-agnes-key-field");
    var format = nearAttr(el, root, "data-agnes-format");
    var source = nearAttr(el, root, "data-agnes-source");
    var result = nearAttr(el, root, "data-agnes-result");
    var sourceName = dataset !== null ? "static" : source && source.value === "component" ? "component" : "author";
    return {
      selector: selectorOf(el),
      query: query,
      result: sourceName !== "static" && result && TRACE_RESULT.test(result.value) ? result.value : null,
      key_field: keyField ? boundName(keyField.value) || null : null,
      key: typedKey(nearAttr(el, root, "data-agnes-key")),
      field: field,
      format: format && TRACE_FORMATS[format.value] === true ? format.value : null,
      text: shownText(el),
      source: sourceName,
      separators: numberSeparators(),
      row: traceRow(nearAttr(el, root, "data-agnes-row"))
    };
  }

  function traceElements(options) {
    var limit = Math.floor(Number(options.max_elements));
    limit = limit > 0 ? Math.min(limit, TRACE_MAX_ELEMENTS) : TRACE_DEFAULT_ELEMENTS;
    if (options.element) {
      var single = options.element.nodeType === 1 ? traceEntry(options.element) : null;
      return { generation: requestLog.generation, scope_found: !!single, elements: single ? [single] : [], hidden: 0, untraced: 0, total: single ? 1 : 0, truncated: false };
    }
    var scopes = [document];
    if (typeof options.selector === "string" && options.selector) {
      var found = [];
      try { found = Array.prototype.slice.call(document.querySelectorAll(options.selector)); } catch (err) { found = []; }
      scopes = found.filter(function (s) {
        return !found.some(function (other) { return other !== s && typeof other.contains === "function" && other.contains(s); });
      });
      if (!scopes.length) { return { generation: requestLog.generation, scope_found: false, elements: [], hidden: 0, untraced: 0, total: 0, truncated: false }; }
    }
    var within = function (selector) {
      var out = [];
      scopes.forEach(function (scope) {
        if (scope !== document && typeof scope.matches === "function" && scope.matches(selector)) { out.push(scope); }
        Array.prototype.slice.call(scope.querySelectorAll(selector)).forEach(function (el) { out.push(el); });
      });
      return out;
    };
    var cells = within("[data-agnes-column]");
    var elements = [];
    var hidden = 0;
    var total = 0;
    cells.forEach(function (el) {
      var entry = traceEntry(el);
      if (!entry) { return; }
      if (!shownOnScreen(el)) { hidden += 1; return; }
      total += 1;
      if (elements.length < limit) { elements.push(entry); }
    });
    var untraced = 0;
    within("[data-agnes-query]").forEach(function (el) {
      if (!el.querySelector("[data-agnes-column]") && !el.hasAttribute("data-agnes-column") && shownOnScreen(el)) { untraced += 1; }
    });
    return {
      generation: requestLog.generation,
      scope_found: true,
      elements: elements,
      hidden: hidden,
      untraced: untraced,
      total: total,
      truncated: total > elements.length
    };
  }

  function openRequests() {
    var open = 0;
    Object.keys(requestLog.latest).forEach(function (name) {
      var byName = requestLog.latest[name];
      Object.keys(byName).forEach(function (variant) { if (byName[variant].state === "pending") { open += 1; } });
    });
    return open;
  }

  function settledState() {
    var bindings = displayedBindings();
    var signature = JSON.stringify(bindings);
    if (signature !== bindingSignature) {
      bindingSignature = signature;
      requestLog.generation += 1;
    }
    var open = openRequests();
    var unpainted = bindings.filter(function (binding) { return !binding.painted; }).length;
    var manifestDone = !hasData || requestLog.manifest !== "pending";
    return {
      runtime: true,
      has_data: hasData,
      mode: (manifest && manifest.mode) || null,
      generation: requestLog.generation,
      manifest: { state: hasData ? requestLog.manifest : "not_applicable", reason: requestLog.manifestReason },
      disconnected: disconnected,
      refreshing: !!refreshing,
      pending: open,
      unpainted: unpainted,
      settled: manifestDone && open === 0 && !refreshing && unpainted === 0,
      queries: hasData ? queryStates(bindings) : []
    };
  }

  function listed(name) {
    if (!manifest || !Array.isArray(manifest.queries)) { return true; }
    return manifest.queries.some(function (query) { return !!query && query.name === name; });
  }

  function unknownQuery(name) {
    var error = helperError("no_such_query", "no_such_query");
    error.status = 404;
    error.detail = {
      error: "no_such_query",
      message: "this artifact has no query named '" + String(name) + "'",
      hint: "GET /p/{share_id}/data lists the queries this artifact publishes"
    };
    return error;
  }

  var Agnes = {
    /* One query's rows. Resolves with `{columns, rows, refreshed_at,
       stale_seconds, truncated, generation}`; in `viewer` mode a query that
       has not been run for this reader yet answers 409, which is a request to
       refresh rather than a failure, so that is what happens. */
    data: function (name) {
      if (preparedGate) {
        var gate = preparedGate;
        var asked = disclosureEpoch;
        return gate.then(function () {
          if (preparedGate === gate) { preparedGate = null; }
          var late = refusedSince(asked);
          if (late) { throw late; }
          return Agnes.data(name).then(function (body) {
            var refused = refusedSince(asked);
            if (refused) { throw refused; }
            return body;
          });
        });
      }
      if (!listed(name)) { return Promise.reject(unknownQuery(name)); }
      var epoch = disclosureEpoch;
      var generation = generationOf(name);
      var read = readOnce(name);
      var at = read.at;
      return read.promise
        .catch(function (error) {
          if (error.status === 409 && error.code === "refresh_required") {
            var waiter = { name: name, seed: null, wake: null };
            var woken = new Promise(function (resolve) { waiter.wake = resolve; });
            var refreshed = Agnes.refresh();
            if (pass && pass.done[name]) {
              waiter.wake();
            } else {
              if (pass) { pass.cold[name] = true; }
              seedWaiters.push(waiter);
            }
            return Promise.race([woken, refreshed]).then(function () {
              generation = generationOf(name);
              var again = waiter.seed ? seedRead(waiter.seed, name) : readOnce(name);
              at = again.at;
              return again.promise;
            });
          }
          if (error.status === 409 && error.code === "code_review_pending") { followHold(); }
          if (error.code === ROW_CAP && generationOf(name) === generation) {
            delete cache[name];
            delete fetchedAt[name];
            forgetSeed(name);
          }
          throw error;
        })
        .then(function (body) {
          var late = refusedSince(epoch);
          if (late) { throw late; }
          if (generationOf(name) !== generation) {
            return Object.prototype.hasOwnProperty.call(cache, name) ? copyBody(cache[name]) : Agnes.data(name);
          }
          cache[name] = body;
          fetchedAt[name] = at || Date.now();
          return copyBody(body);
        });
    },

    run: function (name, options) {
      var epoch = disclosureEpoch;
      var viaDirect = directRun(name, options);
      if (!viaDirect) { return legacyRun(name, options); }
      return viaDirect.then(function (result) {
        var late = refusedSince(epoch);
        if (late) { throw late; }
        return copyBody(result);
      });
    },

    runsDirect: function (name) { return directWanted() && !directSkip[name]; },

    verification: function (name) {
      dropExpiredPrepared();
      var cached = cache[name] ? Promise.resolve(cache[name]) : Agnes.data(name);
      return cached.then(function (body) {
        var current = (body && body.verification) || null;
        var expires = current && current.expires_at ? Date.parse(current.expires_at) : NaN;
        var fetched = fetchedAt[name] || Date.now();
        var validUntil = Math.min(isNaN(expires) ? Infinity : expires, fetched + VERIFICATION_TTL_MS);
        if (current && (current.status === "verified" || current.status === "verified_narrowed") && validUntil <= Date.now()) {
          delete cache[name];
          forgetSeed(name);
          return Agnes.data(name).then(function (fresh) { return (fresh && fresh.verification) || null; });
        }
        return copyBody(current);
      });
    },

    /* Ask for fresh data. `shared` gets a 202 and a job id (the queries run
       in a worker under the artifact's own account), so this waits for that
       job to finish (polling `/data/jobs/{id}` with backoff, at most
       JOB_WAIT_MS) before it re-reads the manifest; `viewer` gets the rows
       straight back. Either way `onData` handlers fire only once the new
       snapshot is readable, and the promise resolves with the final summary:
       the refresh answer plus `status` ("done" | "failed" | "pending" when
       the 60 s wait ran out | "not_refreshed" inside the cadence) and
       `error`. A "pending" job keeps being followed (see waitForJob) and
       `onData` fires when its snapshot lands. While disconnected it rejects
       at once with `code: "disconnected"` and sends nothing. */
    refresh: function () {
      /* Single-flight: panels loading in parallel that each hit
         `refresh_required` share ONE refresh (in `viewer` mode each would
         otherwise run the whole query bundle against the warehouse). */
      if (refreshing) { return refreshing; }
      if (directWanted() && !directSkipped()) { return refreshDirect(); }
      pass = {
        progressive: false, cold: Object.create(null), done: Object.create(null), delivered: Object.create(null),
        epoch: disclosureEpoch
      };
      var current = pass;
      var refreshStarted = Date.now();
      refreshing = startRefresh(1).then(function (outcome) {
        lastRefreshMs = Date.now() - refreshStarted;
        var summary = refreshSummary(outcome);
        var kept = seeded;
        resetCache();
        if (outcome.run) { keepSeeds(kept); } else { seedFromRefresh(outcome.body); }
        var delivered = deliverToWaiters();
        for (var name in current.delivered) {
          if (!delivered[name]) { delivered[name] = current.delivered[name]; }
        }
        return loadManifest().then(function () {
          delivering = delivered;
          try { announce(); } finally { delivering = null; }
          return summary;
        });
      });
      var settle = function () {
        refreshing = null;
        pass = null;
        seedWaiters = [];
        refreshState();
      };
      refreshing.then(settle, settle);
      refreshState();
      watchProgress(refreshing);
      return refreshing;
    },

    /* What the document should be telling its reader: when the data was last
       refreshed, how stale that is, and whether this reader may refresh. */
    freshness: function () {
      var queries = (manifest && manifest.queries) || [];
      var newest = null;
      var stale = null;
      var stalest = null;
      var error = null;
      var truncated = false;
      var incomplete = false;
      var staleRows = false;
      var refusals = [];
      var missingColumns = [];
      var perReader = !!(manifest && manifest.mode === "viewer");
      var oldestAsOf = null;
      var notComputed = [];
      var withheld = [];
      var failedUpdates = [];
      var earlierDay = false;
      var today = Math.floor(Date.now() / 86400000);
      var listed = [];
      for (var i = 0; i < queries.length; i++) {
        var base = withPrepared(queries[i]);
        var q = withDirect(base);
        listed.push(q === base ? queries[i] : withDirectNotices(queries[i], q));
        var shownAt = q.refreshed_at ? q.as_of || q.refreshed_at : null;
        if (perReader && shownAt && (oldestAsOf === null || Date.parse(shownAt) < Date.parse(oldestAsOf))) { oldestAsOf = shownAt; }
        if (perReader && !q.refreshed_at) { (q.last_error || q.refusal ? withheld : notComputed).push(q.name); }
        if (perReader && q.refreshed_at && q.last_error) { failedUpdates.push(q.name); }
        if (perReader && q.refreshed_at && q.run_date && Math.floor(Date.parse(q.run_date) / 86400000) < today) { earlierDay = true; }
        if (q.complete === false && !q.refusal) { incomplete = true; }
        if (q.stale) { staleRows = true; }
        Object.keys(q.missing_columns || {}).forEach(function (input) {
          q.missing_columns[input].forEach(function (column) {
            missingColumns.push({ query: q.name, column: input + "." + column });
          });
        });
        if (q.refusal && q.refusal.kind) {
          refusals.push({
            query: q.name,
            kind: q.refusal.kind,
            source: q.refusal.source || null,
            connect_url: q.refusal.connect_url || null,
            refreshed_at: q.refreshed_at || null
          });
        }
        if (q.refreshed_at && (newest === null || q.refreshed_at > newest)) { newest = q.refreshed_at; }
        if (typeof q.stale_seconds === "number" && (stale === null || q.stale_seconds > stale)) {
          stale = q.stale_seconds;
          stalest = q.refreshed_at || null;
        }
        if (q.last_error && !error) { error = q.last_error; }
        if (q.truncated) { truncated = true; }
      }
      return {
        refreshed_at: newest,
        stale_seconds: stale,
        /* The refresh time of the query `stale_seconds` describes (the
           stalest one): with several queries `refreshed_at` is the newest,
           so the two must not be shown side by side as one reading. */
        oldest_refreshed_at: stalest,
        oldest_as_of: oldestAsOf,
        as_of_due: oldestAsOf !== null && (earlierDay || Date.now() - Date.parse(oldestAsOf) > minInterval() * 1000),
        failed_updates: failedUpdates,
        not_computed: notComputed,
        withheld: withheld,
        mode: (manifest && manifest.mode) || "none",
        can_refresh: !disconnected && !!(manifest && manifest.can_refresh),
        can_filter: !!token && !disconnected,
        refreshing: !!refreshing,
        next_allowed_at: (manifest && manifest.next_allowed_at) || null,
        last_error: error,
        truncated: truncated,
        incomplete: incomplete,
        stale: staleRows,
        refusals: refusals,
        missing_columns: missingColumns,
        /* `viewer` data held for this page: `{state, error, message}` —
           awaiting / failed security check, or an unapproved author. */
        held: (manifest && manifest.held) || null,
        numbers: !!(manifest && manifest.numbers),
        /* The token could not be renewed (access changed, or the page slept
           past its expiry): nothing more will load until a reload. */
        disconnected: disconnected,
        message: disconnected ? RELOAD_MESSAGE : null,
        queries: listed,
        prepared: (manifest && manifest.prepared) || null,
        prepared_at: preparedShown ? preparedShown.at : null,
        consent_url: (manifest && manifest.prepared && manifest.prepared.manage_url) ||
          "/p/" + encodeURIComponent(share) + "/prepared/consent",
        last_refresh_s: lastRefreshMs === null ? null : Math.round(lastRefreshMs / 1000)
      };
    },


    /* Called once the first manifest has loaded, and after every refresh. */
    onData: function (fn) {
      if (typeof fn !== "function") { return; }
      listeners.push(fn);
      if (manifest) { try { fn(Agnes.freshness()); } catch (err) { /* see announce() */ } }
    },

    onProgress: function (fn) {
      if (typeof fn === "function") { progressListeners.push(fn); }
    },

    /* Poll for a FRESHER snapshot — `/data`, never `/refresh`: a document
       that re-queried the warehouse on a timer is exactly what the author's
       cadence exists to prevent. `0` (or no argument) stops. */
    live: function (seconds) {
      if (timer) { window.clearInterval(timer); timer = null; }
      pollSeconds = Math.max(Number(seconds) || 0, 0);
      if (!pollSeconds || disconnected) { return; }
      pollSeconds = Math.max(pollSeconds, minInterval());
      timer = window.setInterval(function () {
        if (document.hidden) { return; }   /* a background tab costs nothing */
        loadManifest().then(function () {
          resetCache();
          announce();
        }, function () { /* a transient failure keeps the last state on screen */ });
      }, Math.min(pollSeconds, 86400) * 1000);
    },

    /* The one query entry, for a document that wants a description or a row
       count without fetching the rows. */
    query: queryEntry,

    /* Declare which live query fed an element — and, optionally, which row
       of it — for the companion page's "Ask Agnes" pick and region modes
       (spec §5.6): `data-agnes-query="<name>"` and `data-agnes-key="<key>"`
       on `el`. The attributes are the whole contract; a document that
       renders its own markup can set them directly. The helper only marks
       the element: the companion server resolves the query's rows itself,
       as the reader, from the name. Bounded like the messages that carry
       them (64 / 200 characters); a blank name clears the binding. Returns
       `el` so it chains with `document.getElementById(...)`. */
    bind: function (el, name, key, opts) {
      if (!el || typeof el.setAttribute !== "function") { return el; }
      var query = name === undefined || name === null ? "" : String(name).trim().slice(0, 64);
      if (query) { el.setAttribute("data-agnes-query", query); } else { el.removeAttribute("data-agnes-query"); }
      /* The key is the ROW the element shows: binding without one means
         "no row" — a stale key from an earlier bind must not survive a
         rebind to another query. */
      if (typeof key === "string") {
        el.setAttribute("data-agnes-key", key.slice(0, 200));
      } else if (key !== undefined && key !== null && String(key).trim()) {
        el.setAttribute("data-agnes-key", String(key).trim().slice(0, 200));
      } else {
        el.removeAttribute("data-agnes-key");
      }
      var keyType = query && (typeof key === "number" && isFinite(key) || typeof key === "boolean") ? typeof key : "";
      var options = query && opts && typeof opts === "object" ? opts : {};
      markAttr(el, "data-agnes-key-type", keyType);
      markAttr(el, "data-agnes-column", boundName(options.field));
      markAttr(el, "data-agnes-key-field", boundName(options.key_field));
      markAttr(el, "data-agnes-format", TRACE_FORMATS[options.format] === true ? options.format : "");
      markAttr(el, "data-agnes-result", typeof options.result === "string" && TRACE_RESULT.test(options.result) ? options.result : "");
      el.removeAttribute("data-agnes-source");
      return el;
    },

    trace: function (options) {
      return traceElements(options || {});
    },

    formResponses: function () { return formResponses; },

    respond: function (input) {
      return new Promise(function (resolve, reject) {
        if (!formResponses) { throw helperError("not_enabled", "this document does not accept form responses"); }
        if (!input || typeof input.body !== "string" || !input.body.trim()) {
          throw helperError("invalid_body", "respond needs a non-empty body");
        }
        var ref = drafts.port && isFinite(shownVersion) ? randomHex() : "";
        var url = respondUrl(input, ref, ref ? fieldHashes(drafts.submitFields) : null);
        if (url.length > MAX_RESPOND_URL) { throw helperError("too_large", "the answer is too long to send"); }
        var activation = typeof navigator !== "undefined" && navigator.userActivation;
        var gesture = !!(activation && activation.isActive);
        var opened = window.open(url, "_blank");
        if (!opened && !gesture) { throw helperError("popup_blocked", "the confirmation window was blocked"); }
        if (ref) { draftPost({ type: "respond-opened", ref: ref }); }
        resolve(ref ? { opened: true, ref: ref } : { opened: true });
      });
    },

    draft: {
      set: function (key, value) {
        if (typeof key !== "string" || !key || key.length > DRAFT_MAX_KEY) {
          throw helperError("invalid_key", "a draft key is a non-empty string of up to 200 characters");
        }
        if (value !== null && typeof value !== "string") { throw helperError("invalid_value", "a draft value is a string or null"); }
        if (value !== null && draftBytes(value) > DRAFT_MAX_VALUE) { throw helperError("too_large", "the draft value is too long to keep"); }
        drafts.custom[key] = value;
        drafts.customSet[key] = true;
        draftSend("c:" + key, value);
      },
      get: function (key) {
        if (typeof key !== "string" || !Object.prototype.hasOwnProperty.call(drafts.custom, key)) { return null; }
        return drafts.custom[key];
      }
    },

    settled: settledState,

    share: share
  };

  var readQuery = Agnes.data;
  var runQuery = Agnes.run;
  Agnes.data = function (name, mark, scope) {
    if (typeof scope === "string" && directWanted()) { directUnclaim(name, scope); }
    return track(name, "data", readQuery(name), mark);
  };
  Agnes.run = function (name, options, mark) { return track(name, runVariant(options), runQuery(name, options), mark); };

  if (window.Agnes && window.Agnes.composed === true && typeof window.Agnes.data !== "function") {
    Agnes.dataset = window.Agnes.dataset;
    Agnes.datasets = window.Agnes.datasets;
    Agnes.composed = true;
    window.Agnes = Agnes;
  }
  window.Agnes = window.Agnes || Agnes;
  if (typeof document.addEventListener === "function") {
    document.addEventListener("visibilitychange", function () {
      if (!document.hidden) { resetCache(); fetchedAt = {}; }
    });
  }
  if (window.Agnes !== Agnes) {
    /* Somebody (the author, or a second injection) already defined it. Do not
       fight over the global; the first one wins and this one stays inert. */
    return;
  }
  componentsApi();

  var ENTER_SUBMITS_TYPES = /^(text|search|url|tel|email|password|date|month|week|time|datetime-local|number|checkbox|radio)$/;

  function isSubmitControl(el) {
    if (!el || !el.form) { return false; }
    if (typeof el.matches === "function" && el.matches(":disabled")) { return false; }
    var tag = el.tagName;
    if (tag === "BUTTON") { return el.type === "submit"; }
    return tag === "INPUT" && (el.type === "submit" || el.type === "image");
  }

  function submitEvent(submitter) {
    try {
      return new SubmitEvent("submit", { bubbles: true, cancelable: true, submitter: submitter });
    } catch (unsupported) {
      var event = new Event("submit", { bubbles: true, cancelable: true });
      Object.defineProperty(event, "submitter", { value: submitter });
      return event;
    }
  }

  var submitting = [];

  function dispatchSubmit(form, submitter) {
    if (submitting.indexOf(form) !== -1) { return; }
    submitting.push(form);
    try {
      var novalidate = Element.prototype.hasAttribute.call(form, "novalidate") || submitter.formNoValidate;
      if (!novalidate && !HTMLFormElement.prototype.reportValidity.call(form)) { return; }
      drafts.submitFields = drafts.port ? formDraftFields(form) : null;
      EventTarget.prototype.dispatchEvent.call(form, submitEvent(submitter));
    } finally {
      drafts.submitFields = null;
      submitting.splice(submitting.indexOf(form), 1);
    }
  }

  function originalTarget(e) {
    var path = typeof e.composedPath === "function" ? e.composedPath() : null;
    var node = path && path.length ? path[0] : e.target;
    if (node && node.nodeType !== 1) { node = node.parentElement; }
    return node || null;
  }

  function clickedControl(e) {
    var path = typeof e.composedPath === "function" ? e.composedPath() : [];
    for (var i = 0; i < path.length; i++) {
      var tag = path[i] && path[i].nodeType === 1 ? path[i].tagName : "";
      if (tag === "BUTTON" || tag === "INPUT") { return path[i]; }
    }
    var target = originalTarget(e);
    return target && typeof target.closest === "function" ? target.closest("button, input") : null;
  }

  function bridgeFormSubmission() {
    window.addEventListener("keydown", function (e) {
      if (e.key !== "Enter" || e.isComposing) { return; }
      var field = originalTarget(e);
      if (field && field.form && field.tagName === "INPUT" && ENTER_SUBMITS_TYPES.test(field.type)) {
        e.preventDefault();
      }
    }, true);

    window.addEventListener("click", function (e) {
      var control = clickedControl(e);
      if (!isSubmitControl(control) || submitting.indexOf(control.form) !== -1) { return; }
      window.setTimeout(function () {
        if (e.defaultPrevented || !control.isConnected || !isSubmitControl(control)) { return; }
        dispatchSubmit(control.form, control);
      }, 0);
    }, true);
  }

  if (formResponses && typeof window.addEventListener === "function") { bridgeFormSubmission(); }

  function draftPost(message) {
    if (drafts.port) { drafts.port.postMessage(message); }
  }

  function draftSend(key, value) {
    if (value !== null && typeof value !== "string") { return; }
    if (Object.prototype.hasOwnProperty.call(drafts.latest, key) && drafts.latest[key] === value) { return; }
    drafts.latest[key] = value;
    if (value !== null && draftBytes(value) > DRAFT_MAX_VALUE) {
      draftPost({ type: "draft-skip", key: key, h: sha256Hex(value).slice(0, 32) });
      return;
    }
    if (value === null) { draftPost({ type: "draft-clear", key: key }); } else { draftPost({ type: "draft-set", key: key, value: value }); }
  }

  function isRadio(el) {
    return el.tagName === "INPUT" && String(el.type || "").toLowerCase() === "radio";
  }

  function isFormControl(el) {
    return el.tagName === "INPUT" || el.tagName === "TEXTAREA" || el.tagName === "SELECT";
  }

  function draftControl(node) {
    var el = node && node.nodeType !== 1 ? node.parentElement : node;
    if (!el || el.nodeType !== 1) { return null; }
    if (!isFormControl(el)) {
      if (!el.isContentEditable) { return null; }
      while (el.parentElement && el.parentElement.isContentEditable) { el = el.parentElement; }
    } else if (el.tagName === "INPUT" && DRAFT_SKIP_TYPES.test(String(el.type || "").toLowerCase())) {
      return null;
    }
    if (typeof el.closest === "function" && el.closest("[data-agnes-no-draft], [data-agnes-chrome]")) { return null; }
    return el;
  }

  function sameName(name) {
    var found = [];
    var named = document.getElementsByName(name);
    for (var i = 0; i < named.length; i++) {
      if (isFormControl(named[i]) && draftControl(named[i]) === named[i]) { found.push(named[i]); }
    }
    return found;
  }

  function draftPath(el) {
    var parts = [];
    var node = el;
    while (node && node.nodeType === 1 && node !== document.documentElement && parts.length < 32) {
      var index = 0;
      for (var sibling = node.previousElementSibling; sibling; sibling = sibling.previousElementSibling) {
        if (sibling.tagName === node.tagName) { index++; }
      }
      parts.unshift(String(node.tagName).toLowerCase() + ":" + index);
      node = node.parentElement;
    }
    return parts.join("/");
  }

  function draftKey(el) {
    var field = el.getAttribute("data-agnes-field");
    if (field) { return "f:a:" + field; }
    var name = isFormControl(el) ? el.getAttribute("name") : "";
    if (name) {
      if (isRadio(el)) { return "f:n:" + name + formTag(el); }
      var index = 0;
      var named = sameName(name);
      for (var i = 0; i < named.length && named[i] !== el; i++) {
        if (!isRadio(named[i])) { index++; }
      }
      return "f:n:" + name + "#" + index;
    }
    if (el.id) { return "f:i:" + el.id; }
    return "f:p:" + draftPath(el);
  }

  function formTag(el) {
    if (!el.form) { return ""; }
    return "@" + Array.prototype.indexOf.call(document.forms || [], el.form);
  }

  function radioGroup(el) {
    var form = el.form || null;
    return sameName(el.getAttribute("name") || "").filter(function (other) {
      return isRadio(other) && (other.form || null) === form;
    });
  }

  function formDraftFields(form) {
    var out = {};
    draftControls().filter(function (el) {
      return typeof form.contains === "function" && form.contains(el);
    }).slice(0, RESPOND_FIELDS).forEach(function (el) { out[draftKey(el)] = draftRead(el); });
    return out;
  }

  function unnamedToggle(el) {
    var type = String(el.type || "").toLowerCase();
    return type === "checkbox" || (type === "radio" && !el.getAttribute("name"));
  }

  function draftRead(el) {
    if (el.tagName === "SELECT") {
      if (!el.multiple) { return String(el.value || ""); }
      var picked = [];
      for (var i = 0; i < el.options.length; i++) {
        if (el.options[i].selected) { picked.push(String(el.options[i].value)); }
      }
      return JSON.stringify(picked);
    }
    if (el.tagName === "INPUT") {
      if (unnamedToggle(el)) { return el.checked ? "true" : "false"; }
      if (isRadio(el)) {
        var group = radioGroup(el);
        for (var j = 0; j < group.length; j++) {
          if (group[j].checked) { return "=" + String(group[j].value); }
        }
        return "";
      }
      return String(el.value || "");
    }
    if (el.tagName === "TEXTAREA") { return String(el.value || ""); }
    return String(el.textContent || "");
  }

  function fire(el, type) {
    var event;
    try { event = new Event(type, { bubbles: true }); } catch (unsupported) { return; }
    el.dispatchEvent(event);
  }

  function draftWrite(el, value) {
    var target = el;
    if (el.tagName === "SELECT" && el.multiple) {
      var list = null;
      try { list = JSON.parse(value); } catch (bad) { list = null; }
      if (!Array.isArray(list)) { return; }
      for (var i = 0; i < el.options.length; i++) { el.options[i].selected = list.indexOf(String(el.options[i].value)) !== -1; }
    } else if (el.tagName === "INPUT" && unnamedToggle(el)) {
      el.checked = value === "true";
    } else if (isRadio(el)) {
      var group = radioGroup(el);
      for (var j = 0; j < group.length; j++) {
        group[j].checked = "=" + String(group[j].value) === value;
        if (group[j].checked) { target = group[j]; }
      }
    } else if (isFormControl(el)) {
      el.value = value;
    } else {
      el.textContent = value;
    }
    fire(target, "input");
    fire(target, "change");
  }

  function hasOption(el, value) {
    for (var i = 0; i < el.options.length; i++) {
      if (String(el.options[i].value) === value) { return true; }
    }
    return false;
  }

  function canHold(el, value) {
    if (el.tagName === "SELECT" && el.multiple) {
      var list = null;
      try { list = JSON.parse(value); } catch (bad) { list = null; }
      return Array.isArray(list) && list.every(function (item) { return hasOption(el, String(item)); });
    }
    if (el.tagName === "SELECT") { return value === "" || hasOption(el, value); }
    if (isRadio(el) && el.getAttribute("name")) {
      return value === "" || radioGroup(el).some(function (radio) { return "=" + String(radio.value) === value; });
    }
    return true;
  }

  function draftControls() {
    var found = [];
    var nodes = document.querySelectorAll("input, textarea, select, [contenteditable]");
    for (var i = 0; i < nodes.length; i++) {
      var el = draftControl(nodes[i]);
      if (el && found.indexOf(el) === -1) { found.push(el); }
    }
    return found;
  }

  function emptied(el, value) {
    if (value !== "") { return value; }
    if (el.tagName === "SELECT" && el.multiple) { return "[]"; }
    if (el.tagName === "INPUT" && unnamedToggle(el)) { return "false"; }
    return value;
  }

  function applyPending() {
    drafts.scheduled = false;
    var controls = draftControls();
    for (var i = 0; i < controls.length; i++) {
      var el = controls[i];
      var key = draftKey(el);
      if (!Object.prototype.hasOwnProperty.call(drafts.pending, key)) { continue; }
      if (drafts.touched[key]) { delete drafts.pending[key]; continue; }
      if (el.isConnected === false) { continue; }
      var done = drafts.written[key] || (drafts.written[key] = []);
      if (done.indexOf(el) !== -1) { continue; }
      var value = emptied(el, drafts.pending[key]);
      if (draftRead(el) !== value) {
        if (!canHold(el, value)) { continue; }
        drafts.writes[key] = (drafts.writes[key] || 0) + 1;
        if (drafts.writes[key] > DRAFT_RESTORE_WRITES) { delete drafts.pending[key]; continue; }
        drafts.restoring = true;
        try { draftWrite(el, value); } finally { drafts.restoring = false; }
      }
      done.push(el);
      drafts.latest[key] = value;
    }
  }

  function endRestore() {
    drafts.pending = {};
    drafts.written = {};
    if (drafts.observer) {
      drafts.observer.disconnect();
      drafts.observer = null;
    }
  }

  function draftRestore(fields) {
    if (drafts.restored) { return; }
    drafts.restored = true;
    drafts.writes = {};
    Object.keys(fields).forEach(function (key) {
      var value = fields[key];
      if (typeof value !== "string") { return; }
      if (key.indexOf("c:") === 0) {
        var name = key.slice(2);
        if (!drafts.customSet[name]) { drafts.custom[name] = value; drafts.latest[key] = value; }
      } else if (key.indexOf("f:") === 0) {
        drafts.pending[key] = value;
      }
    });
    if (Object.keys(drafts.pending).length && typeof MutationObserver === "function" && document.documentElement) {
      drafts.observer = new MutationObserver(function () {
        if (drafts.scheduled) { return; }
        drafts.scheduled = true;
        window.setTimeout(applyPending, 0);
      });
      drafts.observer.observe(document.documentElement, { childList: true, subtree: true });
    }
    applyPending();
    window.setTimeout(endRestore, DRAFT_RESTORE_MS);
    if (typeof document.dispatchEvent === "function" && typeof CustomEvent === "function") {
      document.dispatchEvent(new CustomEvent("agnes:draft", { detail: {} }));
    }
  }

  function draftRestoreLate(fields) {
    if (!drafts.restored) {
      draftRestore(fields);
      return;
    }
    endRestore();
    var untouched = {};
    Object.keys(fields).forEach(function (key) {
      if (typeof fields[key] !== "string" || drafts.touched[key]) { return; }
      if (key.indexOf("c:") === 0 && drafts.customSet[key.slice(2)]) { return; }
      untouched[key] = fields[key];
    });
    drafts.restored = false;
    draftRestore(untouched);
  }

  function draftCapture(event) {
    if (drafts.restoring) { return; }
    var el = draftControl(event.target);
    if (!el || (typeof el.getRootNode === "function" && el.getRootNode() !== document)) { return; }
    var key = draftKey(el);
    drafts.touched[key] = true;
    draftSend(key, draftRead(el));
  }

  function draftCaptureAll() {
    var controls = draftControls();
    for (var i = 0; i < controls.length; i++) {
      var key = draftKey(controls[i]);
      drafts.touched[key] = true;
      draftSend(key, draftRead(controls[i]));
    }
  }

  function draftDocument() {
    var bytes = new Uint8Array(16);
    if (window.crypto && typeof window.crypto.getRandomValues === "function") {
      window.crypto.getRandomValues(bytes);
    } else {
      for (var i = 0; i < bytes.length; i++) { bytes[i] = Math.floor(Math.random() * 256); }
    }
    return Array.prototype.map.call(bytes, function (b) { return (b < 16 ? "0" : "") + b.toString(16); }).join("");
  }

  function draftHello(load) {
    if (!window.parent || window.parent === window) { return; }
    if (!drafts.doc) { drafts.doc = draftDocument(); }
    window.parent.postMessage({
      type: "draft-hello",
      load: load,
      doc: drafts.doc,
      share: share,
      version: script.getAttribute("data-version") || "",
      page: script.getAttribute("data-page") || ""
    }, "*");
  }

  function draftReplay() {
    Object.keys(drafts.latest).forEach(function (key) {
      var value = drafts.latest[key];
      if (value === null) { draftPost({ type: "draft-clear", key: key }); } else { draftPost({ type: "draft-set", key: key, value: value }); }
    });
  }

  function captureDrafts(load) {
    var origin = window.location ? window.location.protocol + "//" + window.location.host : "";
    document.addEventListener("input", draftCapture, true);
    document.addEventListener("change", draftCapture, true);
    document.addEventListener("reset", function () { window.setTimeout(draftCaptureAll, 0); }, true);
    window.addEventListener("message", function (event) {
      if (!window.parent || window.parent === window || event.source !== window.parent || event.origin !== origin) { return; }
      var data = event.data;
      if (!data || typeof data !== "object") { return; }
      if (data.type === "guest-config") {
        if (!drafts.port) { draftHello(load); }
      } else if (data.type === "draft-bind" && !drafts.port && drafts.doc && data.doc === drafts.doc &&
          event.ports && event.ports[0]) {
        drafts.port = event.ports[0];
        drafts.port.onmessage = draftPortMessage;
        draftReplay();
      }
    });
  }

  function draftPortMessage(event) {
    var data = event && event.data;
    if (!data || typeof data !== "object") { return; }
    if (data.type === "draft-restore" && data.fields && typeof data.fields === "object") {
      draftRestore(data.fields);
    } else if (data.type === "draft-restore-late" && data.fields && typeof data.fields === "object") {
      draftRestoreLate(data.fields);
    } else if (data.type === "draft-state" && typeof data.state === "string") {
      drafts.state = data.state;
    } else if (data.type === "response-saved" && typeof data.ref === "string" && DRAFT_TOKEN.test(data.ref) &&
        typeof document.dispatchEvent === "function" && typeof CustomEvent === "function") {
      document.dispatchEvent(new CustomEvent("agnes:response-saved", { detail: { ref: data.ref } }));
    }
  }

  var draftLoad = script.getAttribute("data-draft-load") || "";
  if (formResponses && DRAFT_TOKEN.test(draftLoad) && typeof window.addEventListener === "function" &&
      typeof document.addEventListener === "function") {
    captureDrafts(draftLoad);
    draftHello(draftLoad);
  }
  if (hasData) {
    scheduleRenewal(script.getAttribute("data-token-ttl"));

    var syncing = null;
    if (typeof document.addEventListener === "function") {
      document.addEventListener("agnes:data-sync", function () {
        if (disconnected || syncing) { return; }
        resetCache();
        syncing = loadManifest().then(function () { announce("sync"); }, function () { return null; });
        syncing.then(function () { syncing = null; });
      });
    }

    var screenTimer = null;
    var screenTick = function () {
      screenTimer = null;
      if (disconnected) { return; }
      if (document.hidden) { screenSoon(); return; }
      loadManifest().then(function () {
        resetCache();
        announce();
        autoRefresh();
        refreshOnOpen();
        screenSoon();
      }, screenSoon);
    };
    var screenSoon = function () {
      if (screenTimer || disconnected) { return; }
      screenTimer = window.setTimeout(screenTick, Math.min(manifest ? minInterval() : 60, 86400) * 1000);
    };
    var manifestSettled = false;
    var screenWhenLoaded = function () {
      if (manifest || manifestSettled) { screenSoon(); } else { screenAsked = true; }
    };
    if (typeof document.addEventListener === "function") {
      document.addEventListener("agnes:data-screen", screenWhenLoaded);
    }
    var screenAsked = script.getAttribute("data-screen") === "1";

    if (token) {
      preparedGate = new Promise(function (resolve) { preparedOpen = resolve; });
    }
    if (token && script.getAttribute("data-prepared") === "1") {
      preparedEarlyEpoch = disclosureEpoch;
      preparedEarly = call("", { method: "GET", url: preparedUrl, started: started && started.prepared })
        .then(null, function () { return null; });
    }
    loadManifest(started && started.data).then(function () {
      return openPrepared(true);
    }, function (error) {
      openPrepared(false);
      throw error;
    }).then(function () {
      manifestSettled = true;
      announce();
      document.dispatchEvent(new CustomEvent("agnes:data", { detail: Agnes.freshness() }));
      autoRefresh();
      if (directWanted()) {
        refreshOnOpen();
      } else if (dueOnOpen()) {
        window.setTimeout(refreshOnOpen, 0);
      }
      if (screenAsked) { screenSoon(); }
    }, function (error) {
      manifestSettled = true;
      if (screenAsked) { screenSoon(); }
    });
  }
})();
