/* issue_report.js — "Report a problem" dialog (#issue-dialog).
 *
 * Deferred, loaded by _app_scripts.html after modal.js. A no-op on any page
 * where the dialog partial did not render (can_report_issue is False — a
 * DuckDB-backed instance, or a base.html page that never includes it).
 *
 * Submit flow: POST /api/issues with the auto-captured context envelope;
 * on 201, if the screenshot checkbox is on, lazy-load the vendored
 * html-to-image (window._agHtmlToImageUrl, stamped by _app_scripts.html),
 * capture the page with the dialog itself hidden, and PUT the PNG to
 * /api/issues/{id}/screenshot. A screenshot failure is reported as a toast
 * but never fails the already-filed report.
 *
 * Operator widget: when the instance injects a Marker.io widget through
 * `instance.custom_scripts` (window.Marker), the same button opens THAT
 * widget instead of the dialog — the reporter fills one form, the widget's,
 * and the widget files it wherever the operator wired it (Linear, Jira,
 * Slack, …). Everything the dialog attached automatically travels along as
 * the widget's custom data (Marker.setCustomData) and the signed-in user as
 * its reporter (Marker.setReporter); the widget takes the screenshot
 * itself. The dialog + POST /api/issues path stays as the fallback on an
 * instance with no widget, and whenever handing off to the widget throws.
 *
 * Exposes window.AgnesIssueReport.open() and window.AgnesDiag (from
 * client_diag.js) as the envelope's error source. See docs/issue-reporting.md.
 */
(function () {
  "use strict";

  var dlg = document.getElementById("issue-dialog");
  if (!dlg) return;

  var SENSITIVE_PARAMS = ["token", "access_token", "code", "state"];

  function pageUrl() {
    var u = new URL(location.href);
    SENSITIVE_PARAMS.forEach(function (k) {
      u.searchParams.delete(k);
    });
    return u.toString().slice(0, 2000);
  }

  function chatSessionId() {
    return new URL(location.href).searchParams.get("session") || null;
  }

  var versionCache = null;
  function version() {
    if (versionCache) return Promise.resolve(versionCache);
    return fetch("/api/version", { credentials: "include" })
      .then(function (r) {
        return r.ok ? r.json() : {};
      })
      .then(function (v) {
        versionCache = v;
        return v;
      })
      .catch(function () {
        return {};
      });
  }

  function envelope(v) {
    var diag = window.AgnesDiag ? window.AgnesDiag.snapshot() : { recent_errors: [] };
    return {
      app_version: v.version,
      user_agent: navigator.userAgent,
      viewport: window.innerWidth + "x" + window.innerHeight,
      language: navigator.language,
      chat_session_id: chatSessionId(),
      recent_errors: diag.recent_errors,
      captured_at: new Date().toISOString(),
    };
  }

  function chip(text) {
    var s = document.createElement("span");
    s.className = "issue-chip";
    s.textContent = text;
    return s;
  }

  function renderChips(env) {
    var box = document.getElementById("issue-context-chips");
    if (!box) return;
    box.textContent = "";
    try {
      box.appendChild(chip(new URL(pageUrl()).pathname));
    } catch (e) {
      /* malformed location — skip the path chip */
    }
    if (env.app_version) box.appendChild(chip("v" + env.app_version));
    box.appendChild(chip(_browserLabel()));
    if (env.chat_session_id) box.appendChild(chip("chat " + env.chat_session_id.slice(0, 8)));
    if (env.recent_errors.length) box.appendChild(chip(env.recent_errors.length + " recent errors"));
  }

  function _browserLabel() {
    var brands = navigator.userAgentData && navigator.userAgentData.brands;
    if (brands && brands.length) return brands[brands.length - 1].brand;
    return "browser";
  }

  // ── Operator widget (Marker.io) ─────────────────────────────────────────
  // Marker's loader snippet installs window.Marker synchronously as a command
  // queue (setReporter/setCustomData/capture are all queued until the real
  // widget script arrives), so the presence check is safe at click time even
  // on a page the widget has not finished loading on — the calls replay
  // once it has, exactly as the widget's own floating button behaves.
  function widget() {
    var m = window.Marker;
    if (!m || typeof m.capture !== "function") return null;
    return m;
  }

  // Whether `m` is still the loader's command queue rather than the loaded
  // SDK. The loader (see the snippet in instance.yaml.example) keeps the
  // pending calls on `__cs`; the loaded SDK replaces the object and carries
  // no such queue. The return value of `capture` is NOT a usable signal —
  // the loaded SDK's returns nothing, exactly like the queue's.
  function widgetIsQueue(m) {
    return !!(m && m.__cs);
  }

  // At the deadline: did a widget that was a queue at click time go live?
  // The loader swapped window.Marker for the SDK, or the same object lost
  // its queue, or the SDK reports its UI as visible. Any of those means the
  // queued capture replayed and the click has its UI — it must NOT be
  // cancelled and covered by the native dialog.
  function widgetWentLive(m) {
    var cur = window.Marker;
    if (!cur) return false;
    if (cur !== m || !cur.__cs) return true;
    try {
      return typeof cur.isVisible === "function" && cur.isVisible() === true;
    } catch (e) {
      return false;
    }
  }

  // The rail's "Report a problem" is THE entry point once it hands off to the
  // widget, so Marker's own floating launcher is hidden — two buttons for one
  // form is one too many. `markerConfig.silent` does not do this (it only
  // mutes Marker's console logging). Marker shows its launcher again after a
  // capture closes, so the `show` event re-hides it; the deferral lets
  // Marker finish the show it is in the middle of before it is undone.
  // Registered through `on`, which the loader queues like every other call,
  // so this works before the widget script has arrived.
  function keepLauncherHidden(m) {
    if (!m || typeof m.on !== "function" || typeof m.hide !== "function") return;
    var hide = function () {
      var cur = window.Marker || m;
      if (typeof cur.hide === "function") cur.hide();
    };
    m.on("load", hide);
    m.on("show", function () {
      setTimeout(hide, 0);
    });
  }

  var WIDGET_ERRORS_MAX = 5;
  var WIDGET_ERRORS_CHARS = 2000;
  // How long a click waits for a queued-but-not-yet-loaded widget before the
  // native dialog opens instead. Marker's shim is small, so a healthy load
  // finishes well inside this; a blocked or unreachable shim never does.
  var WIDGET_LOAD_TIMEOUT_MS = 4000;

  // The most recent client errors that fit the character budget, as a JSON
  // string that is ALWAYS a complete, parseable array. Slicing the serialized
  // string would cut a token in half (five 300-character messages plus their
  // sources overflow 2 000), so the budget is met by dropping the OLDEST
  // entries instead — client_diag.js keeps newest last, and caps every string
  // at 300 characters, so a single entry always fits.
  function boundedErrorsJson(errs) {
    var items = errs.slice(-WIDGET_ERRORS_MAX);
    while (items.length) {
      var json = JSON.stringify(items);
      if (json.length <= WIDGET_ERRORS_CHARS) return json;
      items = items.slice(1);
    }
    return "[]";
  }

  // Marker custom data is a flat map of primitives shown on the filed issue
  // (and mapped into the tracker the operator connected), so the envelope is
  // flattened: one key per chip the dialog used to show, prefixed so it
  // cannot collide with custom data the operator's own snippet already sets.
  function widgetCustomData(env) {
    var errs = env.recent_errors || [];
    return {
      agnes_page: pageUrl(),
      agnes_app_version: env.app_version || "",
      agnes_browser: _browserLabel(),
      agnes_viewport: env.viewport,
      agnes_language: env.language,
      agnes_chat_session_id: env.chat_session_id || "",
      agnes_recent_errors_count: errs.length,
      agnes_recent_errors: boundedErrorsJson(errs),
      agnes_captured_at: env.captured_at,
    };
  }

  // Resolves once the widget has taken the report; rejects when it never
  // will, so `open()` can fall back to the native dialog.
  //
  // Before the real widget script has loaded, window.Marker is the loader's
  // command queue: every method appends to `__cs` and returns undefined. A
  // queued `capture` replays when the script arrives — but if the script is
  // blocked (an ad blocker, an offline CDN) it never arrives, and treating
  // the queued call as done would leave the click with no UI at all. So a
  // call made against the queue waits for Marker's own `load` event, bounded
  // by WIDGET_LOAD_TIMEOUT_MS. At the deadline the widget is checked once
  // more (widgetWentLive): if it did load meanwhile, its editor is open and
  // is left alone; only a still-absent widget has its queued capture
  // cancelled — so it cannot pop up later, over the dialog, if the script
  // finally arrives — before the native dialog opens. A call made against
  // the loaded SDK needs no wait: the editor is already opening.
  //
  // window.Marker is read AFTER the version fetch resolves, not at click
  // time: the loader may swap the queue for the SDK (draining the queue as
  // it goes) while that fetch is in flight, and calls sent to the abandoned
  // queue afterwards would never replay. Between the read below and the
  // capture call there is no await, so the object cannot change under us.
  function openWidget() {
    return version().then(function (v) {
      var m = widget();
      if (!m) throw new Error("widget gone");
      var email = dlg.getAttribute("data-reporter-email") || "";
      var name = dlg.getAttribute("data-reporter-name") || email;
      if (email && typeof m.setReporter === "function") m.setReporter({ email: email, fullName: name });
      if (typeof m.setCustomData === "function") m.setCustomData(widgetCustomData(envelope(v)));
      var queued = widgetIsQueue(m);
      m.capture("fullscreen");
      if (!queued) return;
      return new Promise(function (resolve, reject) {
        var settled = false;
        var timer = setTimeout(function () {
          if (settled) return;
          settled = true;
          if (widgetWentLive(m)) {
            resolve();
            return;
          }
          if (typeof m.cancelCapture === "function") m.cancelCapture();
          reject(new Error("widget did not load"));
        }, WIDGET_LOAD_TIMEOUT_MS);
        if (typeof m.on === "function") {
          m.on("load", function () {
            if (settled) return;
            settled = true;
            clearTimeout(timer);
            resolve();
          });
        }
      });
    });
  }

  function onPathUnder(el, attr) {
    var paths = [];
    try {
      paths = JSON.parse(el.getAttribute(attr) || "[]");
    } catch (e) {
      paths = [];
    }
    var here = window.location.pathname || "";
    return paths.some(function (prefix) {
      return here.indexOf(prefix) === 0;
    });
  }

  function screenshotBlocked() {
    return onPathUnder(dlg, "data-no-screenshot-paths");
  }

  function syncThreadNote() {
    var note = document.getElementById("issue-thread-note");
    if (note) note.hidden = onPathUnder(note, "data-withheld-paths");
  }

  function syncScreenshotBox() {
    var box = document.getElementById("issue-screenshot");
    if (!box) return;
    var blocked = screenshotBlocked();
    if (blocked) box.checked = false;
    else if (box.disabled) box.checked = true;
    box.disabled = blocked;
  }

  function open() {
    if (!widget() || screenshotBlocked()) {
      openDialog();
      return;
    }
    openWidget().catch(function () {
      // The hand-off failed (a widget method threw, the widget vanished, or
      // its script never loaded) — fall back to the native dialog so the
      // click still leads somewhere.
      openDialog();
    });
  }

  keepLauncherHidden(widget());

  function openDialog() {
    version().then(function (v) {
      renderChips(envelope(v));
      dlg.style.removeProperty("display"); // clear a leftover Esc-close inline style
      // Reset what only `close()` used to clear. The GLOBAL Escape handler in
      // _app_scripts.html hides this dialog by inline display + removing
      // `is-open`; it cannot call this module's private close(), so a failed
      // submission's fallback text survived and reappeared under the fresh
      // form on the next open (#2402). Clearing it here covers every way the
      // dialog can have been dismissed.
      var fallback = document.getElementById("issue-fallback");
      if (fallback) fallback.hidden = true;
      syncScreenshotBox();
      syncThreadNote();
      dlg.style.display = "";
      dlg.classList.add("is-open");
      var title = document.getElementById("issue-title");
      if (title) title.focus();
    });
  }

  function close() {
    dlg.classList.remove("is-open");
    var fallback = document.getElementById("issue-fallback");
    if (fallback) fallback.hidden = true;
  }

  function loadHtmlToImage() {
    if (window.htmlToImage) return Promise.resolve(window.htmlToImage);
    return new Promise(function (resolve, reject) {
      var s = document.createElement("script");
      s.src = window._agHtmlToImageUrl || "/static/vendor/html-to-image.min.js";
      s.onload = function () {
        resolve(window.htmlToImage);
      };
      s.onerror = reject;
      document.head.appendChild(s);
    });
  }

  // html-to-image paints through an SVG <foreignObject>, so the browser
  // renders the CSS itself — html2canvas 1.4.1 could not parse the paper
  // skin's color-mix() colors (reported as `color(srgb …)`) and failed on
  // every page. The filter drops what never belongs in a screenshot and
  // what makes the capture slow: the inlined icon sprite (hundreds of
  // <symbol>s) and any display:none subtree.
  var SCREENSHOT_TIMEOUT_MS = 15000;

  function _skipForScreenshot(node) {
    if (!node || node.nodeType !== 1) return false;
    // The dialog is excluded from the capture rather than hidden during it.
    // Hiding made the window blink twice on every save — once when the
    // capture started, once when it was restored just before closing — and
    // it also hid the "Capturing…" label, which lives on the dialog's own
    // button, exactly while there was something to report. Dropping the
    // node here keeps the form on screen and out of the picture.
    if (node === dlg) return true;
    var tag = (node.tagName || "").toUpperCase();
    if (tag === "SCRIPT" || tag === "NOSCRIPT") return true;
    if (tag === "SVG" && node.querySelectorAll("symbol").length > 20) return true;
    if (node !== document.body && getComputedStyle(node).display === "none") return true;
    return false;
  }

  function screenshotBlob() {
    // The dialog stays on screen throughout — `_skipForScreenshot` drops it
    // from the capture, so the reporter never gets a picture of the form
    // asking for a picture, and never sees the window flicker either.
    var capture = loadHtmlToImage().then(function (lib) {
      return lib.toBlob(document.body, {
        pixelRatio: 1,
        cacheBust: false,
        skipFonts: true,
        filter: function (node) {
          return !_skipForScreenshot(node);
        },
      });
    });
    var timeout = new Promise(function (_resolve, reject) {
      setTimeout(function () {
        reject(new Error("screenshot timed out"));
      }, SCREENSHOT_TIMEOUT_MS);
    });
    return Promise.race([capture, timeout])
      .then(function (blob) {
        if (!blob) throw new Error("empty screenshot");
        return blob;
      });
  }

  function _toast(kind, msg) {
    if (window.appToast) window.appToast({ kind: kind, msg: msg });
  }

  function submit() {
    var titleEl = document.getElementById("issue-title");
    var title = (titleEl.value || "").trim();
    if (!title) {
      titleEl.focus();
      return;
    }
    var bodyEl = document.getElementById("issue-body");
    var body = (bodyEl.value || "").trim();
    var wantShot = document.getElementById("issue-screenshot").checked && !screenshotBlocked();
    var btn = document.getElementById("issue-submit");
    btn.disabled = true;

    version()
      .then(function (v) {
        var payload = {
        title: title,
        body: body || null,
        page_url: pageUrl(),
        context: envelope(v),
        // Tells the mirror a screenshot is on its way, so the operator
        // message waits for it instead of promising a link the row has not
        // got yet — the upload is a separate PUT that cannot start until
        // this POST has answered.
        expect_screenshot: wantShot,
      };
        return fetch("/api/issues", {
          method: "POST",
          credentials: "include",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(payload),
        }).then(function (r) {
          return r.json().then(function (j) {
            return { status: r.status, body: j };
          });
        });
      })
      .then(function (res) {
        if (res.status !== 201) {
          var msg =
            (res.body && (res.body.message || (res.body.detail && res.body.detail.message))) ||
            "Couldn't send the report.";
          if (res.status === 501) msg = "Reporting needs the Postgres app-state backend on this instance.";
          _toast("warn", msg);
          btn.disabled = false;
          return;
        }
        var row = res.body;
        if (wantShot) btn.textContent = "Capturing\u2026";
        var done = wantShot
          ? screenshotBlob()
              .then(function (blob) {
                return fetch("/api/issues/" + row.id + "/screenshot", {
                  method: "PUT",
                  credentials: "include",
                  headers: { "Content-Type": "image/png" },
                  body: blob,
                });
              })
              .then(function (r) {
                if (!r.ok) _toast("warn", "Reported, but the screenshot was not attached.");
              })
              .catch(function () {
                _toast("warn", "Reported, but the screenshot could not be captured.");
              })
          : Promise.resolve();
        return done.then(function () {
          close();
          btn.disabled = false;
          btn.textContent = "Report";
          titleEl.value = "";
          bodyEl.value = "";
          _toast("ok", "Reported as #" + row.number + " — you'll hear back.");
          window.dispatchEvent(new CustomEvent("agnes:issue-reported", { detail: { id: row.id, number: row.number } }));
        });
      })
      .catch(function () {
        var fb = document.getElementById("issue-fallback");
        var fbText = document.getElementById("issue-fallback-text");
        if (fb && fbText) {
          fb.hidden = false;
          fbText.value = title + "\n\n" + body + "\n\nPage: " + pageUrl();
        }
        btn.disabled = false;
      });
  }

  // ONE id. There were two — a rail foot button and an account-menu item —
  // and they were the same control rendered twice; #rail-report-issue is now
  // the `?` menu's item and the only one.
  var reportBtn = document.getElementById("rail-report-issue");
  if (reportBtn) reportBtn.addEventListener("click", open);
  var cancelBtn = document.getElementById("issue-cancel");
  if (cancelBtn) cancelBtn.addEventListener("click", close);
  var submitBtn = document.getElementById("issue-submit");
  if (submitBtn) submitBtn.addEventListener("click", submit);

  window.AgnesIssueReport = { open: open };
})();
