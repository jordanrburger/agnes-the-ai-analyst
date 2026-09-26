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
 * Every background is written 'var(--token, #hex)': the bar lands in a
 * document that has none of Agnes's design tokens (a self-contained
 * artifact, possibly with its own '--*' names), so a working fallback is
 * mandatory. Dark values live under 'prefers-color-scheme', the only theme
 * signal available inside somebody else's document.
 *
 * Class prefix 'pubstatus-' and a z-index just under the reader menu's
 * (2147483100): the bar sits ABOVE the document but BELOW the menu, so the
 * menu button always stays reachable.
 */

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
  border-bottom: 1px solid var(--pubstatus-line, #d8e0ea);
}
.pubstatus-bar[hidden] { display: none; }
.pubstatus-bar--draft {
  background: var(--pubstatus-draft-bg, #fdf3d8);
  color: var(--pubstatus-draft-ink, #6b4e00);
}
.pubstatus-bar--valid {
  background: var(--pubstatus-muted-bg, #eef2f7);
  color: var(--pubstatus-muted-ink, #4a5768);
}
.pubstatus-bar--expired {
  background: var(--pubstatus-danger-bg, #fbe1e1);
  color: var(--pubstatus-danger-ink, #7a1414);
}
.pubstatus-bar--held {
  background: var(--pubstatus-hold-bg, #e7ecfd);
  color: var(--pubstatus-hold-ink, #1a2a63);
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
  border: 1px solid var(--pubstatus-line, #d8e0ea);
  border-radius: 999px;
  background: var(--pubstatus-badge-bg, #0d1622);
  color: var(--pubstatus-badge-ink, #ffffff);
  font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, "Helvetica Neue", Arial, sans-serif;
  font-size: .74rem;
  font-weight: 600;
  padding: .3rem .7rem;
  cursor: pointer;
  box-shadow: 0 6px 22px rgba(13, 22, 34, .22);
}
.pubstatus-badge[hidden] { display: none; }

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
  .pubstatus-stack { border-color: #22303f; }
  .pubstatus-bar { border-bottom-color: #22303f; }
  .pubstatus-bar--draft { background: #4a3900; color: #f5d67a; }
  .pubstatus-bar--valid { background: #16233d; color: #b3c0d1; }
  .pubstatus-bar--expired { background: #3d1616; color: #f5a9a9; }
  .pubstatus-bar--held { background: #16233d; color: #9dbaff; }
  .pubstatus-badge { background: #e7edf5; color: #0b1119; }
}
`;
  /* --- end status-bar.css --- */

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
  var badge = el("button", "pubstatus-badge", "");
  badge.type = "button";
  badge.hidden = true;
  badge.setAttribute("data-agnes-chrome", "");
  (document.body || document.documentElement).appendChild(stack);
  (document.body || document.documentElement).appendChild(badge);

  var collapsed = false;

  /* The author's own `body { padding-top: … }` (inline or from a stylesheet)
     must survive: this bar ADDS to it while a row is showing and restores
     EXACTLY what was there once none is -- never a bare "", which would
     erase an inline value the author set on purpose. */
  var bodyEl = document.body || document.documentElement;
  var originalPaddingTopInline = bodyEl.style.paddingTop;
  var basePaddingTop = parseFloat(window.getComputedStyle(bodyEl).paddingTop) || 0;

  function resize() {
    var height = collapsed ? 0 : stack.getBoundingClientRect().height;
    if (height > 0) {
      bodyEl.style.paddingTop = (basePaddingTop + height) + "px";
    } else if (originalPaddingTopInline) {
      bodyEl.style.paddingTop = originalPaddingTopInline;
    } else {
      bodyEl.style.removeProperty("padding-top");
    }
  }

  function formatDate(iso) {
    var deadline = new Date(iso);
    if (isNaN(deadline.getTime())) { return iso; }
    /* `expires_at` is the EXCLUSIVE instant the artifact expires (a
       date-only input means "next day 00:00:00Z"); the CALENDAR DAY shown
       is one instant before that, read in UTC -- local time would read one
       day early everywhere west of UTC and the deadline's own day (not the
       intended last-valid day) everywhere east of it. */
    var shown = new Date(deadline.getTime() - 1);
    return shown.toLocaleDateString(undefined, {
      year: "numeric",
      month: "long",
      day: "numeric",
      timeZone: "UTC"
    });
  }

  // --- the draft bar: never changes after load, so it is built once ---
  if (status === "draft") {
    var draftBar = el("div", "pubstatus-bar pubstatus-bar--draft");
    draftBar.appendChild(el("span", null, "Draft · by " + ownerName));
    if (mayFinalize && detailUrl) {
      var finalizeLink = el("a", "pubstatus-action", "Mark as final");
      finalizeLink.href = detailUrl;
      draftBar.appendChild(finalizeLink);
    }
    stack.appendChild(draftBar);
  }

  // --- the valid-until / expired bar: re-evaluated on a timer so the page
  // switches from one to the other without a reload (design spec §2) ---
  var expiryBar = null;
  var expiryTimer = null;
  var MAX_TIMEOUT_MS = 24 * 60 * 60 * 1000; /* setTimeout saturates on very
     far dates in some engines well before 24h, so a long wait is re-armed
     rather than scheduled in one jump. */

  function renderExpiry() {
    var deadline = new Date(expiresAtRaw);
    if (isNaN(deadline.getTime())) { return; }
    if (!expiryBar) {
      expiryBar = el("div", "pubstatus-bar");
      stack.appendChild(expiryBar);
    }
    var expired = Date.now() >= deadline.getTime();
    expiryBar.className = "pubstatus-bar " + (expired ? "pubstatus-bar--expired" : "pubstatus-bar--valid");
    expiryBar.textContent = expired
      ? "Expired on " + formatDate(expiresAtRaw) + " · the content may be out of date"
      : "Valid until " + formatDate(expiresAtRaw);
    updateBadge();
    if (expiryTimer) { window.clearTimeout(expiryTimer); expiryTimer = null; }
    if (expired) { return; }
    var delay = deadline.getTime() - Date.now();
    expiryTimer = window.setTimeout(renderExpiry, Math.max(Math.min(delay, MAX_TIMEOUT_MS), 0));
  }
  if (status === "final" && expiresAtRaw) { renderExpiry(); }

  // --- the "data held" bar: current state at load, kept live by
  // subscribing to the live-data helper's manifest when it is present ---
  var heldBar = null;

  /* `encodeURIComponent` everywhere except the `@`, which stays literal so
     the address still reads as an address rather than a percent-escaped
     blob -- browsers accept a plain `@` in a `mailto:` URL without issue. */
  function mailtoHref(address) {
    return "mailto:" + encodeURIComponent(address).replace(/%40/g, "@");
  }

  function renderHeld(state, message) {
    if (!state) {
      if (heldBar) { heldBar.hidden = true; updateBadge(); }
      return;
    }
    if (!heldBar) {
      heldBar = el("div", "pubstatus-bar pubstatus-bar--held");
      stack.appendChild(heldBar);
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
    updateBadge();
  }
  if (holdState) { renderHeld(holdState, holdMessage); }

  /* `agnes-artifact.js`'s tag is appended AFTER this one (`_tail`'s order),
     so `window.Agnes` does not exist yet when this script first runs; poll
     for it rather than assuming it never arrives, and give up after 10s so a
     document with no live-data helper at all does not poll forever. */
  function pollForAgnes(elapsedMs) {
    if (window.Agnes && typeof window.Agnes.onData === "function") {
      window.Agnes.onData(function (freshness) {
        var held = freshness && freshness.held;
        renderHeld(held ? held.state : null, held ? held.message : null);
      });
      return;
    }
    if (elapsedMs >= 10000) { return; }
    window.setTimeout(function () { pollForAgnes(elapsedMs + 250); }, 250);
  }
  pollForAgnes(0);

  // --- the corner badge, presentation mode's collapsed form ---
  var badgeOpen = false;

  function badgeText() {
    var parts = [];
    if (status === "draft") { parts.push("Draft"); }
    if (expiryBar && expiryBar.className.indexOf("pubstatus-bar--expired") !== -1) { parts.push("Expired"); }
    if (heldBar && !heldBar.hidden) { parts.push("Data held"); }
    return parts.join(" · ");
  }

  function updateBadge() {
    var text = badgeText();
    badge.textContent = text;
    badge.hidden = !collapsed || !text;
    stack.style.display = collapsed && !badgeOpen ? "none" : "flex";
    /* Always, not just when uncollapsed: entering presentation mode must
       release the padding this bar added, exactly like having no bar to
       show at all -- `resize()` already computes zero height for either. */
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
