(function () {
  "use strict";

  var script = document.currentScript;
  if (!script || typeof fetch !== "function") { return; }
  var share = script.getAttribute("data-share") || "";
  var token = script.getAttribute("data-watch-token") || "";
  var shown = Number(script.getAttribute("data-version")) || 0;
  var ttl = Number(script.getAttribute("data-watch-token-ttl")) || 0;
  var guest = script.getAttribute("data-guest") === "1";
  var screen = !guest && script.getAttribute("data-screen") === "1";
  if (!share || !token || !shown) { return; }

  var EVERY_MS = 30000;
  var BACKOFF_MAX_MS = 300000;
  var endpoint = "/p/" + encodeURIComponent(share) + "/head";
  var deadline = ttl > 0 ? Date.now() + ttl * 1000 : 0;
  var delay = EVERY_MS;
  var timer = null;
  var stopped = false;
  var note = null;

  var CSS = `
.pubwatch {
  position: fixed;
  left: 0;
  right: 0;
  bottom: 1rem;
  z-index: 2147483098;
  width: max-content;
  max-width: calc(100vw - 2rem);
  margin: 0 auto;
  padding: .4rem .8rem;
  border: 1px solid GrayText;
  border-radius: 999px;
  color-scheme: light dark;
  background: Canvas;
  color: CanvasText;
  font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, "Helvetica Neue", Arial, sans-serif;
  font-size: .8rem;
  line-height: 1.3;
  cursor: pointer;
}
.pubwatch[hidden] { display: none; }
html.agnes-presenting .pubwatch { display: none; }
@media print { .pubwatch { display: none; } }
`;

  function reload() {
    if (guest) {
      var drafts = window.AgnesGuestDrafts;
      if (drafts && typeof drafts.mayLeave === "function" && !drafts.mayLeave()) { return; }
      stopped = true;
      var url = new URL(window.location.href);
      url.searchParams.set("latest", "1");
      window.location.assign(url.pathname + url.search);
      return;
    }
    stopped = true;
    window.location.reload();
  }

  function mountNote() {
    var style = document.createElement("style");
    style.textContent = CSS;
    (document.head || document.documentElement).appendChild(style);
    note = document.createElement("button");
    note.type = "button";
    note.className = "pubwatch";
    note.setAttribute("data-agnes-chrome", "");
    note.setAttribute("aria-live", "polite");
    note.addEventListener("click", function () {
      if (guest && (stopped || expired())) { refused(); return; }
      reload();
    });
    (document.body || document.documentElement).appendChild(note);
  }

  function announce(head) {
    if (screen) {
      if (head !== shown) { reload(); }
      return;
    }
    if (head <= shown) { return; }
    if (!note) { mountNote(); }
    note.textContent = guest ? "A newer version is available · Switch" : "v" + head + " has been published · Show it";
    note.hidden = false;
  }

  function schedule(wait) {
    if (stopped || timer !== null || document.visibilityState === "hidden") { return; }
    timer = window.setTimeout(check, wait);
  }

  function expired() {
    return deadline > 0 && Date.now() >= deadline;
  }

  function refused() {
    stopped = true;
    if (guest && note) {
      note.hidden = true;
      note.disabled = true;
    }
    if (screen) { reload(); }
  }

  function retry() {
    delay = Math.min(delay * 2, BACKOFF_MAX_MS);
    schedule(delay);
  }

  function check() {
    timer = null;
    if (stopped) { return; }
    if (document.visibilityState === "hidden") { return; }
    if (expired()) {
      if (screen && navigator.onLine === false) { retry(); return; }
      refused();
      return;
    }
    fetch(endpoint, {
      method: "GET",
      credentials: "omit",
      cache: "no-store",
      headers: { "Authorization": "Bearer " + token, "Accept": "application/json" }
    }).then(function (response) {
      if (response.status === 429 || response.status >= 500) { retry(); return null; }
      if (!response.ok) { refused(); return null; }
      return response.json().then(function (body) {
        if (stopped) { return; }
        delay = EVERY_MS;
        var head = body && typeof body.head_version === "number" ? body.head_version : 0;
        if (head) { announce(head); }
        schedule(EVERY_MS);
      });
    }).catch(retry);
  }

  document.addEventListener("visibilitychange", function () {
    if (document.visibilityState === "hidden") { return; }
    if (guest && expired()) { refused(); return; }
    schedule(screen ? 0 : EVERY_MS);
  });
  if (guest && deadline) { window.setTimeout(refused, ttl * 1000); }
  schedule(EVERY_MS);
})();
