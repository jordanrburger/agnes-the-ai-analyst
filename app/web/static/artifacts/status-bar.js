/* The status bar, design spec §2 — "is this the current version, and can I
 * trust the data on it?".
 *
 * WHERE THIS RUNS. Inside the published document itself, appended by the
 * reader router after the last byte (like `reader-menu.js`), on every route
 * the design's route matrix marks "yes" -- even a route with nothing to show
 * yet, so a state change on an open page (an expiry deadline passing, a held
 * version getting approved) can show a bar without a reload.
 *
 * WHY THE CSS IS INLINE HERE. Same reason as `reader-menu.js`: the document's
 * CSP is `style-src 'unsafe-inline'` with no `'self'`, so a stylesheet
 * `<link>` is blocked inside it. The `CSS` constant below is a byte-identical
 * copy of `app/web/static/artifacts/status-bar.css`, and
 * tests/test_artifacts_reader_pages.py fails if the two drift.
 *
 * THE STORED OBJECT IS NEVER MODIFIED. Every byte here is appended to the
 * RESPONSE only; `/raw`, `?raw=1` and every download stay exact.
 */
(function () {
  "use strict";

  /* --- begin status-bar.css (see the header comment; keep byte-identical) --- */
  var CSS = `
/* Status-bar styles for the artifacts host (design spec §2).
 *
 * This sheet has a twin: 'status-bar.js' carries the exact same text in its
 * 'CSS' constant and injects it as a '<style>' element. That duplication is
 * deliberate and guarded (tests/test_artifacts_reader_pages.py asserts the
 * two are byte-identical): the bar is injected into an AUTHOR's document,
 * whose CSP is 'style-src 'unsafe-inline'' with no ''self'', so a
 * '<link rel="stylesheet" href="/_static/status-bar.css">' inside that
 * document is blocked by the browser. An inline '<style>' is the only
 * channel. The file still exists so Agnes-owned chrome pages on the host can
 * '<link>' the same look, and so the rules are reviewable as CSS rather than
 * as a JS string.
 *
 * Class prefix 'pubstatus-' and a z-index just under the reader menu's
 * (2147483100): the bar sits ABOVE the document but BELOW the menu, so the
 * menu button always stays reachable.
 */

:where(:root) {
  --pubstatus-line: #d8e0ea;
  --pubstatus-badge-line: #d8e0ea;
  --pubstatus-draft-bg: #fdf3d8;
  --pubstatus-draft-ink: #6b4e00;
  --pubstatus-muted-bg: #eef2f7;
  --pubstatus-muted-ink: #4a5768;
  --pubstatus-danger-bg: #fbe1e1;
  --pubstatus-danger-ink: #7a1414;
  --pubstatus-hold-bg: #e7ecfd;
  --pubstatus-hold-ink: #1a2a63;
  --pubstatus-badge-bg: #0d1622;
  --pubstatus-badge-ink: #ffffff;
  --pubstatus-lift: rgba(13, 22, 34, .22);
}
.pubstatus-stack {
  position: fixed;
  top: 0;
  left: 0;
  right: 0;
  z-index: 2147483000;
  display: flex;
  flex-direction: column;
}
.pubstatus-bar {
  display: flex;
  align-items: center;
  justify-content: center;
  gap: .6rem;
  flex-wrap: wrap;
  padding: .45rem .9rem;
  font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, "Helvetica Neue", Arial, sans-serif;
  font-size: .82rem;
  line-height: 1.4;
  text-align: center;
  border-bottom: 1px solid var(--pubstatus-line);
}
.pubstatus-bar[hidden] { display: none; }
.pubstatus-bar--draft {
  background: var(--pubstatus-draft-bg);
  color: var(--pubstatus-draft-ink);
}
.pubstatus-bar--valid {
  background: var(--pubstatus-muted-bg);
  color: var(--pubstatus-muted-ink);
}
.pubstatus-bar--expired {
  background: var(--pubstatus-danger-bg);
  color: var(--pubstatus-danger-ink);
}
.pubstatus-bar--held,
.pubstatus-bar--disconnected,
.pubstatus-bar--design {
  background: var(--pubstatus-hold-bg);
  color: var(--pubstatus-hold-ink);
}
.pubstatus-action {
  font-weight: 600;
  color: inherit;
  text-decoration: underline;
  cursor: pointer;
  background: none;
  border: 0;
  padding: 0;
  font: inherit;
}
.pubstatus-action:hover { opacity: .85; }

.pubstatus-badge {
  position: fixed;
  left: 1rem;
  bottom: 1rem;
  z-index: 2147483000;
  border: 1px solid var(--pubstatus-badge-line);
  border-radius: 999px;
  background: var(--pubstatus-badge-bg);
  color: var(--pubstatus-badge-ink);
  font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, "Helvetica Neue", Arial, sans-serif;
  font-size: .74rem;
  font-weight: 600;
  padding: .3rem .7rem;
  cursor: pointer;
  box-shadow: 0 6px 22px var(--pubstatus-lift);
}
.pubstatus-badge[hidden] { display: none; }

/* The draft toggle (design 2026-09-25 §2): a small persistent, always-visible
   control at the top-left of the stack -- its own reserved height, distinct
   from the corner badge above, which only exists while presenting/collapsed.
   Native <button> so Enter/Space activate it for free; expand/collapse state
   is tracked only for the current page load. */
.pubstatus-draft-toggle {
  display: flex;
  align-items: center;
  align-self: flex-start;
  gap: .35rem;
  padding: .3rem .7rem;
  border: 0;
  border-bottom: 1px solid var(--pubstatus-line);
  background: var(--pubstatus-draft-bg);
  color: var(--pubstatus-draft-ink);
  font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, "Helvetica Neue", Arial, sans-serif;
  font-size: .74rem;
  font-weight: 600;
  cursor: pointer;
}
.pubstatus-draft-toggle:hover { opacity: .9; }
.pubstatus-draft-toggle:focus-visible { outline: 2px solid currentColor; outline-offset: -2px; }

/* Groups the draft and expiry bars, which fold into the corner text badge
   while presenting/collapsed (design spec §2/§3). The "Data held" bar is a
   sibling OUTSIDE this group, not inside it -- it stays a full bar, placed
   above this group, even while collapsed: a viewer-mode hold is a security
   condition, not merely informational, so it never shrinks to a badge. */
.pubstatus-collapsible-group {
  display: flex;
  flex-direction: column;
}

/* Screen-reader-only live region (design 2026-09-25 §2): announces a LATER
   change (an expiry window crossed, a held state that changed) politely,
   without moving focus. Initial statuses are ordinary visible text and are
   never announced through this region. */
.pubstatus-sr {
  position: absolute;
  width: 1px;
  height: 1px;
  padding: 0;
  margin: -1px;
  overflow: hidden;
  clip: rect(0, 0, 0, 0);
  white-space: nowrap;
  border: 0;
}

/* A plain-text summary that is invisible on screen but prints even when the
   bars above are collapsed to a badge -- interactive controls (the corner
   badge, the draft toggle, mailto/support links) are pointless on paper and
   are hidden instead. */
.pubstatus-print-line { display: none; }
@media print {
  .pubstatus-print-line {
    display: block;
    font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, "Helvetica Neue", Arial, sans-serif;
    font-size: .82rem;
    color: #000;
    padding: .3rem 0;
  }
  .pubstatus-badge,
  .pubstatus-draft-toggle,
  .pubstatus-action {
    display: none !important;
  }
}

/* Presenting (spec §3): the presenter toolbar is a full-width bar pinned
   to the SAME bottom edge at the SAME z-index, so the badge would sit
   underneath (and, now that the toolbar overlays the slide instead of
   reserving space, ON TOP of) it. The badge is the forced "Draft/Expired/
   Data held" signal and must stay visible even while presenting, so it
   moves to the top-right corner instead, small, clear of both the toolbar
   and the reader-menu button (which hides outright — see menu.css). */
html.agnes-presenting .pubstatus-badge {
  left: auto;
  right: .6rem;
  bottom: auto;
  top: .6rem;
  padding: .18rem .5rem;
  font-size: .62rem;
}

@media (prefers-color-scheme: dark) {
  :where(:root) {
    --pubstatus-line: #22303f;
    --pubstatus-draft-bg: #4a3900;
    --pubstatus-draft-ink: #f5d67a;
    --pubstatus-muted-bg: #16233d;
    --pubstatus-muted-ink: #b3c0d1;
    --pubstatus-danger-bg: #3d1616;
    --pubstatus-danger-ink: #f5a9a9;
    --pubstatus-hold-bg: #16233d;
    --pubstatus-hold-ink: #9dbaff;
    --pubstatus-badge-bg: #e7edf5;
    --pubstatus-badge-ink: #0b1119;
  }
  .pubstatus-bar--held { background: var(--pubstatus-hold-bg); color: var(--pubstatus-hold-ink); }
}
`;
  /* --- end status-bar.css --- */

  /* --- the "which bars apply at time T" rule -- pure, DOM-free, exported on
   * a global so tests/_status_bar_rules_js.py can drive it through node the
   * same way tests/_slide_model_js.py drives slide-model.js. Defined and
   * exported BEFORE anything below touches `document`, so this file can be
   * loaded in a document-less runtime (node) too: with no DOM, the early
   * return a few lines down (`typeof document === "undefined"`) is what
   * keeps the rest of the script from throwing. */
  var MS_PER_DAY = 24 * 60 * 60 * 1000;

  function classifyExpiry(nowMs, expiresAtIso, warningDaysRaw) {
    var deadline = new Date(expiresAtIso).getTime();
    if (isNaN(deadline)) { return { phase: "none", daysRemaining: null }; }
    if (nowMs >= deadline) { return { phase: "expired", daysRemaining: 0 }; }
    var warningDays = Math.floor(Number(warningDaysRaw));
    if (!(warningDays >= 0)) { warningDays = 0; }
    /* `expiresAtIso` is the EXCLUSIVE instant; the last VALID calendar day
       (UTC) is one instant before it. Both that day and "today" are floored
       to UTC-midnight before subtracting, so the comparison is calendar
       days, not fractional 24h windows -- 23h59m before midnight must still
       count as "today", not "tomorrow". */
    var lastValidUtcMs = Math.floor((deadline - 1) / MS_PER_DAY) * MS_PER_DAY;
    var todayUtcMs = Math.floor(nowMs / MS_PER_DAY) * MS_PER_DAY;
    var daysRemaining = Math.round((lastValidUtcMs - todayUtcMs) / MS_PER_DAY);
    if (warningDays > 0 && daysRemaining >= 0 && daysRemaining <= warningDays) {
      return { phase: "warn", daysRemaining: daysRemaining };
    }
    return { phase: "ok", daysRemaining: daysRemaining };
  }

  /* The collapsed presentation badge's text for a status and a
     `classifyExpiry` result (or null when there is no expiry): the draft
     and expiry signals the collapsed bars would have carried, including
     the pre-expiry warning — "Expires today" on the last valid day,
     "Expires soon" earlier in the window — so presenting never hides it. */
  function badgeLabel(status, expiry) {
    var parts = [];
    if (status === "draft") { parts.push("Draft"); }
    if (expiry && expiry.phase === "expired") {
      parts.push("Expired");
    } else if (expiry && expiry.phase === "warn") {
      parts.push(expiry.daysRemaining === 0 ? "Expires today" : "Expires soon");
    }
    return parts.join(" · ");
  }

  /* The text for an expiry instant -- the same rule the owner's reminder
     uses (app/worker/kinds_artifact_expiry.py::shown_date). `expires_at` is
     EXCLUSIVE: at exactly 00:00:00Z it is the date-only form ("valid through
     the day before"), so the calendar day shown is the day before, read in
     UTC -- local time would read one day early everywhere west of UTC. Any
     other instant is shown as is, with its UTC time, so a mid-day deadline
     does not read as lasting the whole day. */
  function formatExpiry(iso, locale) {
    var deadline = new Date(iso);
    if (isNaN(deadline.getTime())) { return iso; }
    var opts = { year: "numeric", month: "long", day: "numeric", timeZone: "UTC" };
    if (deadline.getTime() % MS_PER_DAY === 0) {
      return new Date(deadline.getTime() - 1).toLocaleDateString(locale, opts);
    }
    function pad(n) { return (n < 10 ? "0" : "") + n; }
    return deadline.toLocaleDateString(locale, opts) + ", " +
      pad(deadline.getUTCHours()) + ":" + pad(deadline.getUTCMinutes()) + " UTC";
  }

  if (typeof globalThis !== "undefined") {
    globalThis.AgnesStatusBarRules = { classify: classifyExpiry, badgeLabel: badgeLabel, formatExpiry: formatExpiry };
  }

  if (typeof document === "undefined") { return; }

  /* The one hard-coded reason a "Data held" bar ever shows -- the specific
     state/message from `viewer_hold()`/HOLDS is additional detail, appended
     after this sentence, never a replacement for it. */
  var HELD_WHY = "This document shows data under your own identity, so every version is checked first.";

  var script = document.currentScript;
  if (!script) { return; }
  var status = script.getAttribute("data-status") || "draft";
  var ownerName = script.getAttribute("data-owner-name") || "the owner";
  var ownerEmail = script.getAttribute("data-owner-email") || "";
  var mayFinalize = script.getAttribute("data-may-finalize") === "1";
  var detailUrl = script.getAttribute("data-detail-url") || "";
  var expiresAtRaw = script.getAttribute("data-expires-at") || "";
  var holdState = script.getAttribute("data-hold-state") || "";
  var holdMessage = script.getAttribute("data-hold-message") || "";
  var supportUrl = script.getAttribute("data-support-url") || "";
  var expiryWarningDays = parseInt(script.getAttribute("data-expiry-warning-days") || "14", 10);
  if (isNaN(expiryWarningDays) || expiryWarningDays < 0) { expiryWarningDays = 14; }
  var draftMode = script.getAttribute("data-draft-mode") === "full" ? "full" : "badge";

  /* Built with createElement/textContent throughout, never innerHTML: every
     value above may be author- or owner-chosen text (a display name, a
     security-check finding), so nothing here parses markup. */
  function el(tag, cls, text) {
    var node = document.createElement(tag);
    if (cls) { node.className = cls; }
    if (text !== undefined && text !== null) { node.textContent = String(text); }
    return node;
  }

  var style = document.createElement("style");
  style.textContent = CSS;
  (document.head || document.documentElement).appendChild(style);

  var stack = el("div", "pubstatus-stack");
  stack.setAttribute("data-agnes-chrome", "");
  /* Draft and expiry fold into the corner text badge while presenting/
     collapsed; "Data held" is NOT a child of this group (see renderHeld
     below) -- it stays a full bar, placed above this group even while
     collapsed, because a viewer-mode hold is a security condition, not
     merely informational (fix round 1). */
  var collapsibleGroup = el("div", "pubstatus-collapsible-group");
  collapsibleGroup.setAttribute("data-agnes-chrome", "");
  stack.appendChild(collapsibleGroup);
  var badge = el("button", "pubstatus-badge", "");
  badge.type = "button";
  badge.hidden = true;
  badge.setAttribute("data-agnes-chrome", "");
  (document.body || document.documentElement).appendChild(stack);
  (document.body || document.documentElement).appendChild(badge);

  /* aria-live region (spec §2): a LATER change is announced politely,
     without moving focus; the initial statuses render as ordinary text and
     are never announced through this. */
  var liveRegion = el("div", "pubstatus-sr", "");
  liveRegion.setAttribute("aria-live", "polite");
  liveRegion.setAttribute("data-agnes-chrome", "");
  (document.body || document.documentElement).appendChild(liveRegion);
  var lastAnnounced = null;
  function announce(text) {
    if (!text || text === lastAnnounced) { return; }
    lastAnnounced = text;
    liveRegion.textContent = text;
  }

  /* Print summary (spec §2): always present, invisible on screen, shown
     (plain text, no interactive controls) only under @media print -- so a
     collapsed draft badge or expiry bar still prints something. */
  var printLine = el("div", "pubstatus-print-line", "");
  printLine.setAttribute("data-agnes-chrome", "");
  (document.body || document.documentElement).appendChild(printLine);

  var collapsed = false;

  /* The author's own `body { padding-top: … }` (inline or from a stylesheet)
     must survive: this bar ADDS to it while a row is showing and restores
     EXACTLY what was there once none is -- never a bare "", which would
     erase an inline value the author set on purpose. */
  var bodyEl = document.body || document.documentElement;
  var originalPaddingTopInline = bodyEl.style.paddingTop;
  var basePaddingTop = parseFloat(window.getComputedStyle(bodyEl).paddingTop) || 0;

  function resize() {
    /* No `collapsed ? 0 : …` branch: the held bar (a sibling of the
       collapsible group, never hidden by `collapsed`) must keep reserving
       body padding while presenting, so the height is always whatever the
       stack actually renders -- the collapsible group's own `display: none`
       already accounts for its own collapse. */
    var height = stack.getBoundingClientRect().height;
    if (height > 0) {
      bodyEl.style.paddingTop = (basePaddingTop + height) + "px";
    } else if (originalPaddingTopInline) {
      bodyEl.style.paddingTop = originalPaddingTopInline;
    } else {
      bodyEl.style.removeProperty("padding-top");
    }
  }

  function formatDate(iso) {
    return formatExpiry(iso, undefined);
  }

  function msUntilNextUtcMidnight() {
    var now = Date.now();
    var next = (Math.floor(now / MS_PER_DAY) + 1) * MS_PER_DAY;
    return next - now;
  }

  function printSummary() {
    var parts = [];
    if (status === "draft") { parts.push("Draft · by " + ownerName); }
    if (expiryBar && !expiryBar.hidden) { parts.push(expiryBar.textContent); }
    if (heldBar && !heldBar.hidden) { parts.push(heldBar.textContent); }
    if (disconnectedBar) { parts.push(disconnectedBar.textContent); }
    return parts.join(" — ");
  }

  function refreshPrintLine() {
    printLine.textContent = printSummary();
  }

  // --- the draft bar/badge: never changes after load, so it is built once ---
  var draftPanel = null;
  var draftToggle = null;
  if (status === "draft") {
    if (draftMode === "full") {
      var draftBar = el("div", "pubstatus-bar pubstatus-bar--draft");
      draftBar.appendChild(el("span", null, "Draft · by " + ownerName));
      if (mayFinalize && detailUrl) {
        var finalizeLink = el("a", "pubstatus-action", "Mark as final");
        finalizeLink.href = detailUrl;
        draftBar.appendChild(finalizeLink);
      }
      collapsibleGroup.appendChild(draftBar);
    } else {
      draftToggle = el("button", "pubstatus-draft-toggle", "Draft");
      draftToggle.type = "button";
      draftToggle.setAttribute("aria-expanded", "false");
      draftToggle.setAttribute("aria-label", "Draft — show details");
      draftToggle.setAttribute("data-agnes-chrome", "");
      draftPanel = el("div", "pubstatus-bar pubstatus-bar--draft");
      draftPanel.hidden = true;
      draftPanel.appendChild(el("span", null, "Draft · by " + ownerName));
      if (mayFinalize && detailUrl) {
        var finalizeLink2 = el("a", "pubstatus-action", "Mark as final");
        finalizeLink2.href = detailUrl;
        draftPanel.appendChild(finalizeLink2);
      }
      draftToggle.addEventListener("click", function () {
        var opening = draftPanel.hidden;
        draftPanel.hidden = !opening;
        draftToggle.setAttribute("aria-expanded", opening ? "true" : "false");
        resize();
      });
      collapsibleGroup.appendChild(draftToggle);
      collapsibleGroup.appendChild(draftPanel);
    }
  }

  // --- the expiry bar: re-evaluated on a timer (and on tab visibility) so
  // the page switches between "no bar" / "Expires on …" / "Expired on …"
  // without a reload (design spec §2) ---
  var expiryBar = null;
  var expiryTimer = null;
  var MAX_TIMEOUT_MS = 24 * 60 * 60 * 1000; /* setTimeout saturates on very
     far dates in some engines well before 24h, so a long wait is re-armed
     rather than scheduled in one jump. */
  var lastExpiryPhase = null;
  var lastExpiryResult = null; /* the latest classifyExpiry result, for the badge */

  function renderExpiry() {
    if (!expiresAtRaw) { return; }
    var result = classifyExpiry(Date.now(), expiresAtRaw, expiryWarningDays);
    if (result.phase === "none") { return; }
    if (!expiryBar) {
      expiryBar = el("div", "pubstatus-bar");
      collapsibleGroup.appendChild(expiryBar);
    }
    if (result.phase === "ok") {
      // Outside the warning window: no bar (the About row in the reader
      // menu carries "Valid until {date}" instead).
      expiryBar.hidden = true;
    } else {
      expiryBar.hidden = false;
      if (result.phase === "expired") {
        expiryBar.className = "pubstatus-bar pubstatus-bar--expired";
        expiryBar.textContent = "Expired on " + formatDate(expiresAtRaw) + " · the content may be out of date";
      } else {
        expiryBar.className = "pubstatus-bar pubstatus-bar--valid";
        expiryBar.textContent = result.daysRemaining === 0
          ? "Expires today"
          : "Expires on " + formatDate(expiresAtRaw);
      }
    }
    if (lastExpiryPhase !== null && result.phase !== lastExpiryPhase) {
      announce(result.phase === "ok" ? "" : expiryBar.textContent);
    }
    lastExpiryPhase = result.phase;
    lastExpiryResult = result;
    updateBadge();
    /* The timer shows, restyles or hides the bar long after load: re-measure
       the stack here too (not only through `updateBadge`), so the body
       padding never lags behind the bar until a window resize. */
    resize();
    if (expiryTimer) { window.clearTimeout(expiryTimer); expiryTimer = null; }
    if (result.phase === "expired") { return; }
    var deadline = new Date(expiresAtRaw).getTime();
    var delay = Math.min(deadline - Date.now(), msUntilNextUtcMidnight());
    expiryTimer = window.setTimeout(renderExpiry, Math.max(Math.min(delay, MAX_TIMEOUT_MS), 0));
  }
  if (status === "final" && expiresAtRaw) { renderExpiry(); }

  document.addEventListener("visibilitychange", function () {
    if (!document.hidden && status === "final" && expiresAtRaw) { renderExpiry(); }
  });

  // --- the "data held" bar: current state at load, kept live by
  // subscribing to the live-data helper's manifest when it is present ---
  var heldBar = null;
  var lastHeldKey;
  var heldInitialized = false;

  /* `encodeURIComponent` everywhere except the `@`, which stays literal so
     the address still reads as an address rather than a percent-escaped
     blob -- browsers accept a plain `@` in a `mailto:` URL without issue. */
  function mailtoHref(address) {
    return "mailto:" + encodeURIComponent(address).replace(/%40/g, "@");
  }

  function renderHeld(state, message) {
    var key = state ? (state + "|" + (message || "")) : null;
    if (!state) {
      if (heldBar) { heldBar.hidden = true; updateBadge(); }
      if (heldInitialized && key !== lastHeldKey) { announce("Live data is not held anymore"); }
      lastHeldKey = key;
      heldInitialized = true;
      return;
    }
    if (!heldBar) {
      heldBar = el("div", "pubstatus-bar pubstatus-bar--held");
      /* Above the collapsible group (draft/expiry), and OUTSIDE it -- a
         viewer-mode hold stays a full bar even while presenting/collapsed
         (fix round 1), never folded into the corner text badge. */
      stack.insertBefore(heldBar, collapsibleGroup);
    }
    heldBar.hidden = false;
    heldBar.textContent = "";
    heldBar.appendChild(el("span", null, HELD_WHY + (message ? " " + message : "")));
    if (ownerEmail) {
      var mail = el("a", "pubstatus-action", "Contact the author");
      mail.href = mailtoHref(ownerEmail);
      heldBar.appendChild(mail);
    }
    if (supportUrl) {
      var support = el("a", "pubstatus-action", "Agnes support");
      support.href = supportUrl;
      heldBar.appendChild(support);
    }
    if (heldInitialized && key !== lastHeldKey) { announce(HELD_WHY + (message ? " " + message : "")); }
    lastHeldKey = key;
    heldInitialized = true;
    updateBadge();
  }
  if (holdState) { renderHeld(holdState, holdMessage); }

  var markdownUrl = script.getAttribute("data-markdown-url") || "";
  var designFallback = "";
  try {
    designFallback = window.getComputedStyle(document.documentElement).getPropertyValue("--agnes-design-fallback");
  } catch (err) {
    designFallback = "";
  }
  if (designFallback && designFallback.trim()) {
    var designBar = el("div", "pubstatus-bar pubstatus-bar--design");
    designBar.setAttribute("role", "status");
    designBar.appendChild(el("span", null,
      "This document uses a design system that does not exist on this instance, so it is shown in a default look." +
      (mayFinalize ? " Import or create that design system here, then publish the document again with it." : "")));
    if (markdownUrl) {
      var markdownLink = el("a", "pubstatus-action", "View as Markdown");
      markdownLink.href = markdownUrl;
      designBar.appendChild(markdownLink);
    }
    collapsibleGroup.appendChild(designBar);
    updateBadge();
  }

  // --- the "live data disconnected" bar ---
  /* The live-data helper could not renew its data token (access changed, or
     the page slept past the token's expiry), so nothing more will load. This
     bar is the one place a reader is TOLD: it is appended on every document
     route whatever the reader-menu setting, while the menu is optional and
     only notes the state. Like the held bar it never collapses. */
  var disconnectedBar = null;
  document.addEventListener("agnes:data-disconnected", function (event) {
    if (disconnectedBar) { return; }
    var detail = (event && event.detail) || {};
    var text = detail.message || "Reload this page to reconnect live data.";
    disconnectedBar = el("div", "pubstatus-bar pubstatus-bar--disconnected");
    disconnectedBar.setAttribute("role", "status");
    disconnectedBar.appendChild(el("span", null, "Live data disconnected. " + text));
    stack.insertBefore(disconnectedBar, collapsibleGroup);
    announce("Live data disconnected. " + text);
    updateBadge();
  });

  var connectBase = script.getAttribute("data-connect-base") || "";
  var fetchBar = null;
  function missingColumnsText(columns) {
    var names = [];
    Object.keys(columns || {}).forEach(function (input) {
      columns[input].forEach(function (column) { names.push(input + "." + column); });
    });
    if (!names.length) { return ""; }
    return (names.length === 1 ? "input column " : "input columns ") + names.join(", ") +
      (names.length === 1 ? " is" : " are") + " missing in every row, so this number is not verified";
  }

  function renderFetchNotice(freshness) {
    var queries = (freshness && freshness.queries) || [];
    var notes = [];
    var connect = null;
    function note(text) { if (notes.indexOf(text) < 0) { notes.push(text); } }
    for (var i = 0; i < queries.length; i++) {
      var q = queries[i];
      var missing = missingColumnsText(q && q.missing_columns);
      if (missing) { note(q.name + ": " + missing + "."); }
      if (!q || !(q.refusal || q.completeness)) { continue; }
      var refusal = q.refusal || null;
      var source = refusal && typeof refusal.source === "string" && refusal.source ? refusal.source : "the source";
      if (refusal && refusal.kind === "needs_connection") {
        note("Connect " + source + " to see these numbers.");
        if (!connect && typeof refusal.source_id === "string" && /^[A-Za-z0-9_.:-]{1,128}$/.test(refusal.source_id)) {
          connect = { id: refusal.source_id, source: source };
        }
      } else if (refusal && (refusal.kind === "forbidden" || refusal.kind === "unavailable")) {
        note("No access to " + source + " for these numbers.");
      } else if (refusal && refusal.kind === "budget_exhausted") {
        note("Daily limit reached for these numbers.");
      } else if (q.completeness && q.completeness.complete === false && !q.last_error) {
        note("Numbers may be incomplete.");
      }
    }
    var warn = notes.length > 0;
    var failed = (freshness && freshness.failed_updates) || [];
    var withheld = (freshness && freshness.withheld) || [];
    var notComputed = (freshness && freshness.not_computed) || [];
    if (withheld.length) { warn = true; note("Numbers not shown for " + joinNames(withheld) + "."); }
    if (notComputed.length && !freshness.refreshing) { note("No numbers yet for " + joinNames(notComputed) + "."); }
    var asOf = freshness && freshness.oldest_as_of;
    var dated = asOf && (failed.length || freshness.as_of_due) ? asOf : null;
    if (dated && failed.length) { warn = true; }
    if (!dated && !notes.length) {
      asOfNode = null;
      noticeShown = null;
      if (fetchBar) { fetchBar.parentNode.removeChild(fetchBar); fetchBar = null; resize(); }
      return;
    }
    var tone = warn ? "pubstatus-bar pubstatus-bar--held" : "pubstatus-bar pubstatus-bar--valid";
    var shown = JSON.stringify([tone, dated, failed.length > 0, notes, connect && connect.id, connectBase]);
    if (fetchBar && shown === noticeShown) {
      if (asOfNode) {
        asOfNode.textContent = asOfText(asOfNode.getAttribute("datetime"));
        if (window.AgnesWhen) { asOfNode.title = window.AgnesWhen.exact(asOfNode.getAttribute("datetime")); }
        resize();
      }
      return;
    }
    noticeShown = shown;
    asOfNode = null;
    if (!fetchBar) {
      fetchBar = el("div", tone);
      fetchBar.setAttribute("role", "status");
      stack.insertBefore(fetchBar, collapsibleGroup);
    }
    fetchBar.className = tone;
    fetchBar.textContent = "";
    var line = el("span", null, "");
    if (dated) {
      line.appendChild(el("span", null, "Numbers as of "));
      line.appendChild(whenElement(dated));
      line.appendChild(el("span", null, (failed.length ? ". The last update failed." : ".") + (notes.length ? " " : "")));
    }
    if (notes.length) { line.appendChild(el("span", null, notes.join(" "))); }
    fetchBar.appendChild(line);
    if (connect && connectBase) {
      var link = el("a", null, "Connect " + connect.source);
      link.href = connectBase + encodeURIComponent(connect.id);
      link.target = "_blank";
      link.rel = "noopener";
      fetchBar.appendChild(el("span", null, " "));
      fetchBar.appendChild(link);
    }
    resize();
  }

  var preparedBar = null;
  var preparedShownKey = null;

  function preparedLine(freshness) {
    var flag = freshness && freshness.prepared;
    if (!flag || !flag.available || freshness.mode !== "viewer") { return null; }
    if (flag.consent && flag.state === "needs_reconsent") {
      return { text: "This report changed. Keep your numbers ready?", link: "Keep my numbers ready" };
    }
    if (flag.consent && freshness.prepared_at) {
      return { when: freshness.prepared_at, stop: true };
    }
    if (flag.consent && flag.state === "paused_signin") {
      return { text: "Reconnect your sign-in to keep your numbers ready." };
    }
    if (flag.consent && flag.state === "paused_capacity") {
      return { text: "Not prepared today: capacity." };
    }
    var offerAfter = Number(flag.offer_after_s) || 10;
    if (!flag.consent && typeof freshness.last_refresh_s === "number" && freshness.last_refresh_s > offerAfter) {
      return { text: "These numbers took " + freshness.last_refresh_s + " s. Keep them ready?", link: "Keep my numbers ready" };
    }
    return null;
  }

  function renderPrepared(freshness) {
    var line = preparedLine(freshness);
    var key = JSON.stringify(line);
    if (key === preparedShownKey) { return; }
    preparedShownKey = key;
    if (!line) {
      if (preparedBar) { preparedBar.parentNode.removeChild(preparedBar); preparedBar = null; resize(); }
      return;
    }
    if (!preparedBar) {
      preparedBar = el("div", "pubstatus-bar pubstatus-bar--valid");
      preparedBar.setAttribute("role", "status");
      stack.insertBefore(preparedBar, collapsibleGroup);
    }
    preparedBar.textContent = "";
    if (line.when) {
      preparedBar.appendChild(el("span", null, "Prepared for you "));
      preparedBar.appendChild(whenElement(line.when));
      preparedBar.appendChild(el("span", null, " · only you can see this "));
      var stop = el("a", null, "Stop keeping my numbers ready");
      stop.href = "#";
      stop.setAttribute("role", "button");
      stop.addEventListener("click", function (event) {
        event.preventDefault();
        if (stop.getAttribute("aria-disabled") === "true") { return; }
        if (window.Agnes && typeof window.Agnes.preparedOff === "function") {
          stop.setAttribute("aria-disabled", "true");
          window.Agnes.preparedOff().catch(function () { stop.removeAttribute("aria-disabled"); });
        }
      });
      preparedBar.appendChild(stop);
    } else {
      preparedBar.appendChild(el("span", null, line.text + " "));
      if (line.link && freshness.consent_url) {
        var link = el("a", null, line.link);
        link.href = freshness.consent_url;
        link.target = "_blank";
        link.rel = "noopener";
        preparedBar.appendChild(link);
      }
    }
    resize();
  }

  var progressBar = null;
  var progressPhase = null;

  var asOfNode = null;
  var noticeShown = null;

  function asOfText(iso) {
    var text = window.AgnesWhen ? window.AgnesWhen.text(iso) : String(iso);
    return text.indexOf("Yesterday") === 0 ? "y" + text.slice(1) : text;
  }

  function whenElement(iso) {
    var node = el("time", null, asOfText(iso));
    node.setAttribute("datetime", String(iso));
    if (window.AgnesWhen) { node.title = window.AgnesWhen.exact(iso); }
    asOfNode = node;
    return node;
  }

  window.setInterval(function () {
    if (window.Agnes && typeof window.Agnes.freshness === "function") {
      renderFetchNotice(window.Agnes.freshness());
    } else if (asOfNode) {
      asOfNode.textContent = asOfText(asOfNode.getAttribute("datetime"));
      resize();
    }
  }, 60000);

  function joinNames(names) {
    if (names.length < 2) { return names.join(""); }
    return names.slice(0, -1).join(", ") + " and " + names[names.length - 1];
  }

  function progressText(progress) {
    if (!progress || progress.state !== "running") { return null; }
    if (progress.phase === "computing") { return "Computing numbers…"; }
    var fetches = Array.isArray(progress.fetches) ? progress.fetches : [];
    if (!fetches.length) { return null; }
    var names = [];
    var pending = {};
    var received = 0;
    var expected = 0;
    var allKnown = true;
    for (var i = 0; i < fetches.length; i++) {
      var f = fetches[i] || {};
      var name = typeof f.source === "string" && f.source ? f.source : "the source";
      if (names.indexOf(name) < 0) { names.push(name); }
      if (f.state !== "done" && f.state !== "failed") { pending[name] = true; }
      received += Number(f.pages_received) || 0;
      if (typeof f.pages_expected === "number") { expected += f.pages_expected; } else { allKnown = false; }
    }
    var finished = 0;
    for (var j = 0; j < names.length; j++) {
      if (!pending[names[j]]) { finished += 1; }
    }
    var pages = allKnown
      ? received + " of " + expected + (expected === 1 ? " page" : " pages")
      : received + (received === 1 ? " page received" : " pages received");
    return "Fetching numbers from " + joinNames(names) + ": " + finished + " of " + names.length +
      (names.length === 1 ? " source done, " : " sources done, ") + pages;
  }

  function renderProgress(progress) {
    var text = progressText(progress);
    if (!text) {
      if (progressBar) { progressBar.parentNode.removeChild(progressBar); progressBar = null; resize(); }
      progressPhase = null;
      return;
    }
    if (!progressBar) {
      progressBar = el("div", "pubstatus-bar pubstatus-bar--valid");
      progressBar.setAttribute("role", "status");
      stack.insertBefore(progressBar, collapsibleGroup);
    }
    progressBar.textContent = text;
    var phase = progress.phase === "computing" ? "computing" : "fetching";
    if (phase !== progressPhase) {
      progressPhase = phase;
      announce(phase === "computing" ? "Computing numbers…" : "Fetching numbers");
    }
    resize();
  }

  document.addEventListener("agnes:data-progress", function (event) {
    renderProgress(event && event.detail);
  });

  /* `agnes-artifact.js`'s tag is appended AFTER this one (`_tail`'s order),
     so `window.Agnes` does not exist yet when this script first runs; poll
     for it rather than assuming it never arrives, and give up after 10s so a
     document with no live-data helper at all does not poll forever. */
  function pollForAgnes(elapsedMs) {
    if (window.Agnes && typeof window.Agnes.onData === "function") {
      window.Agnes.onData(function (freshness) {
        var held = freshness && freshness.held;
        renderHeld(held ? held.state : null, held ? held.message : null);
        renderFetchNotice(freshness);
        renderPrepared(freshness);
      });
      return;
    }
    if (elapsedMs >= 10000) { return; }
    window.setTimeout(function () { pollForAgnes(elapsedMs + 250); }, 250);
  }
  pollForAgnes(0);

  document.addEventListener("agnes:data-refreshing", function () {
    if (window.Agnes && typeof window.Agnes.freshness === "function") {
      renderFetchNotice(window.Agnes.freshness());
      renderPrepared(window.Agnes.freshness());
    }
  });

  // --- the corner badge, presentation mode's collapsed form ---
  var badgeOpen = false;

  /* Only draft/expiry fold into the corner text badge (fix round 1) -- "Data
     held" is never in this text because it never collapses at all; it stays
     a full bar (see renderHeld's `stack.insertBefore`, above the collapsible
     group), visible even while presenting. */
  function badgeText() {
    return badgeLabel(status, lastExpiryResult);
  }

  function updateBadge() {
    var text = badgeText();
    badge.textContent = text;
    badge.hidden = !collapsed || !text;
    /* Only the collapsible group (draft/expiry) hides -- the held bar is a
       sibling of it, never touched here, so it stays visible even while
       `collapsed` is true (presentation mode). */
    collapsibleGroup.style.display = collapsed && !badgeOpen ? "none" : "";
    refreshPrintLine();
    /* Always: entering presentation mode must release the padding the
       collapsible group added, exactly like having no bar to show at all --
       `resize()` now measures the stack's actual rendered height, which
       already reflects the held bar staying and the group hiding. */
    resize();
  }

  badge.addEventListener("click", function () {
    badgeOpen = !badgeOpen;
    updateBadge();
  });

  window.addEventListener("resize", resize);
  resize();
  updateBadge();

  /* Task 12's presenter calls these: `collapse(true)` on entering
     presentation mode (the bar becomes the corner badge instead, tapped to
     reveal the full text), `collapse(false)` on exit. `refresh` lets a
     caller re-derive the badge text after it changes something the bar
     itself does not observe (currently just the badge -- the bars above
     already stay live on their own). */
  window.AgnesStatusBar = {
    collapse: function (value) {
      collapsed = !!value;
      badgeOpen = false;
      updateBadge();
    },
    refresh: function () {
      updateBadge();
    }
  };
})();
