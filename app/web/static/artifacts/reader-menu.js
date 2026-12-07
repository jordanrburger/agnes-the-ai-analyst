/* The reader menu, spec §8.5 — "what can I do with this document?".
 *
 * WHERE THIS RUNS. Inside the published document itself, appended by the
 * reader router after the last byte of the streamed HTML. There is no wrapper
 * frame (unlike the Hub this is ported from): the document IS the page, in an
 * opaque origin created by the `sandbox` directive of its own CSP. So this
 * script has no access to any Agnes credential — there is none on the page to
 * have — and it deliberately keeps it that way: it calls no API, reads no
 * cookie and stores nothing. Its entire job is links plus a copy button.
 *
 * WHY THE CSS IS INLINE HERE. The document's CSP is `style-src
 * 'unsafe-inline'` with no `'self'`, so `<link rel="stylesheet">` is blocked
 * inside it. The `CSS` constant below is therefore a byte-identical copy of
 * `app/web/static/artifacts/menu.css`, and
 * tests/test_artifacts_reader_pages.py fails if the two drift.
 *
 * THE STORED OBJECT IS NEVER MODIFIED. `/p/{id}/raw`, `/v/{n}` and every
 * download are byte-exact; this tag is appended to the RESPONSE only. An
 * author whose own script hides the menu has made a choice Agnes honours —
 * the `Link` response headers, `/review` and `/versions` all remain.
 *
 * REDESIGN (information hierarchy + first-time reader, spec §8.5 v2). The
 * trigger is now a hamburger, drawn with three plain `<span>` bars (no SVG
 * parsing, no markup — `createElement`/`className` only), never a "?" that
 * implies help. The panel opens with a plain-language header, a status block
 * that discloses version/draft-final/expiry/readership/view-as and is NEVER
 * hideable by the author, one primary-actions row (Copy link / Comment),
 * and two small groups — "Read" (Present as slides / Version history /
 * Download Markdown) and "AI" (one chat row, plus Copy for an AI assistant)
 * — each row at most one heading line and one short secondary line. A
 * per-artifact deny-list (`data-hide`, space-separated item keys from
 * `src/artifacts/reader_menu.py::READER_MENU_ITEMS`) skips the matching
 * rows; an empty group (every one of its rows hidden or unavailable) is
 * omitted entirely, group label included, and the primary-actions row is
 * omitted the same way when both its rows are hidden/unavailable. Never
 * hideable: the status block, "Manage document" (`data-manage`, presence
 * alone decides it — no key in the vocabulary covers it) and sign-out (the
 * row was retired outright; `/_signout` itself still works, just no longer
 * from inside a document a reader might not trust).
 */
(function () {
  "use strict";

  /* --- begin menu.css (see the header comment; keep byte-identical) --- */
  var CSS = `
/* Reader-menu styles for the artifacts host (spec §8.5).
 *
 * This sheet has a twin: 'reader-menu.js' carries the exact same text in its
 * 'CSS' constant and injects it as a '<style>' element. That duplication is
 * deliberate and guarded (tests/test_artifacts_reader_pages.py asserts the
 * two are byte-identical): the menu is injected into an AUTHOR's document,
 * whose CSP is 'style-src 'unsafe-inline'' with no ''self'', so a
 * '<link rel="stylesheet" href="/_static/menu.css">' inside that document is
 * blocked by the browser. An inline '<style>' is the only channel. The file
 * still exists so Agnes-owned chrome pages on the host can '<link>' the same
 * look, and so the rules are reviewable as CSS rather than as a JS string.
 *
 * Class prefix 'pubmenu-' and a z-index just under the 32-bit ceiling: the
 * document this is injected into is author-controlled and may itself stack
 * things high.
 *
 * REDESIGN (information hierarchy + first-time reader, spec §8.5 v2): the
 * trigger is a hamburger (three '.pubmenu-bar' spans, not a glyph -- no
 * markup parsing needed to draw it) rather than a "?", the panel opens with
 * a plain-language header + close button, a status block that is NEVER
 * hideable, one primary-actions row (Copy link / Comment), and two small
 * groups ("Read", "AI") whose rows are each one line plus at most one short
 * secondary line -- built to fit without scrolling on a normal viewport;
 * 'max-height' + 'overflow: auto' below stay only as a safety net.
 */

:where(:root) {
  --pubmenu-accent: #1442e0;
  --pubmenu-on-accent: #ffffff;
  --pubmenu-danger: #c62828;
  --pubmenu-on-danger: #ffffff;
  --pubmenu-accent-ink: #1442e0;
  --pubmenu-ink: #0d1622;
  --pubmenu-ink-2: #38455a;
  --pubmenu-muted: #697687;
  --pubmenu-line: #d8e0ea;
  --pubmenu-grid: #e6ecf3;
  --pubmenu-panel: #ffffff;
  --pubmenu-paper: #f6f8fb;
  --pubmenu-lift: rgba(13, 22, 34, .22);
  --pubmenu-lift-panel: rgba(13, 22, 34, .22);
}
.pubmenu-btn {
  position: fixed;
  right: 1rem;
  bottom: 1rem;
  z-index: 2147483100;
  width: 44px;
  height: 44px;
  padding: 0;
  border-radius: 50%;
  border: 1px solid var(--pubmenu-accent);
  background: var(--pubmenu-accent);
  color: var(--pubmenu-on-accent);
  cursor: pointer;
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 4px;
  box-shadow: 0 6px 22px var(--pubmenu-lift);
}
.pubmenu-btn:hover { opacity: .9; }
.pubmenu-btn:focus-visible { outline: 2px solid var(--pubmenu-ink); outline-offset: 2px; }
.pubmenu-bar {
  display: block;
  width: 18px;
  height: 2px;
  border-radius: 1px;
  background: var(--pubmenu-on-accent);
}

/* Presenting (spec §3): the presenter toolbar's own controls (including its
   Exit button) cover this corner, and the toolbar itself already offers a
   "Present" exit path — so the reader-menu button (and its panel, in case
   it was already open) simply hides while 'html.agnes-presenting' is set,
   rather than being lifted above the toolbar. Pure CSS, so it returns on
   exit with no JS bookkeeping. */
html.agnes-presenting .pubmenu-btn { display: none; }
html.agnes-presenting .pubmenu { display: none; }

.pubmenu {
  position: fixed;
  box-sizing: border-box;
  right: 1rem;
  bottom: 4.2rem;
  z-index: 2147483099;
  width: min(23rem, calc(100vw - 2rem));
  max-height: min(34rem, calc(100dvh - 6rem));
  overflow: auto;
  border: 1px solid var(--pubmenu-line);
  border-radius: 10px;
  background: var(--pubmenu-panel);
  color: var(--pubmenu-ink);
  box-shadow: 0 10px 34px var(--pubmenu-lift-panel);
  font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, "Helvetica Neue", Arial, sans-serif;
  font-size: .82rem;
  line-height: 1.45;
  padding: .85rem .95rem 0;
}
.pubmenu[hidden] { display: none; }

.pubmenu-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: .5rem;
  margin: 0 0 .6rem;
}
.pubmenu-head h2 {
  margin: 0;
  font-size: 1rem;
  font-weight: 600;
  color: var(--pubmenu-ink);
}
.pubmenu-close {
  flex: none;
  font: inherit;
  font-size: 1.2rem;
  line-height: 1;
  padding: .2rem .45rem;
  border: 0;
  border-radius: 6px;
  background: transparent;
  color: var(--pubmenu-muted);
  cursor: pointer;
}
.pubmenu-close:hover { color: var(--pubmenu-ink); }
.pubmenu-close:focus-visible { outline: 2px solid var(--pubmenu-ink); outline-offset: 1px; }

.pubmenu-status { padding-bottom: .6rem; border-bottom: 1px solid var(--pubmenu-grid); }
.pubmenu-status p { margin: .18rem 0; color: var(--pubmenu-ink-2); }
.pubmenu-status p[hidden] { display: none; }

.pubmenu-actions { display: flex; gap: .5rem; margin: .7rem 0; }
.pubmenu-action {
  flex: 1;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  box-sizing: border-box;
  text-align: center;
  font: inherit;
  font-weight: 600;
  cursor: pointer;
  padding: .45rem .55rem;
  border-radius: 6px;
  border: 1px solid var(--pubmenu-line);
  background: var(--pubmenu-paper);
  color: var(--pubmenu-ink);
  text-decoration: none;
}
.pubmenu-action:hover { border-color: var(--pubmenu-accent); }

.pubmenu-group { padding: .5rem 0; border-top: 1px solid var(--pubmenu-grid); }
.pubmenu-group-label {
  font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
  font-size: .66rem;
  font-weight: 600;
  letter-spacing: .06em;
  text-transform: uppercase;
  color: var(--pubmenu-muted);
  margin-bottom: .3rem;
}
.pubmenu-row { padding: .3rem 0; }
.pubmenu-row-title {
  display: inline-block;
  font: inherit;
  font-weight: 600;
  text-align: left;
  border: 0;
  padding: 0;
  background: transparent;
  color: var(--pubmenu-accent-ink);
  text-decoration: none;
  cursor: pointer;
}
.pubmenu-row-title:hover { text-decoration: underline; }
.pubmenu-row-note { margin: .1rem 0 0; color: var(--pubmenu-ink-2); font-size: .74rem; }

.pubmenu-copy {
  font: inherit;
  font-weight: 600;
  cursor: pointer;
  margin-top: .3rem;
  padding: .25rem .55rem;
  border-radius: 6px;
  border: 1px solid var(--pubmenu-line);
  background: var(--pubmenu-paper);
  color: var(--pubmenu-ink);
}
.pubmenu-copy:hover { border-color: var(--pubmenu-accent); }
.pubmenu-copy[hidden] { display: none; }
.pubmenu-copy[aria-disabled="true"] { cursor: not-allowed; opacity: .6; }
.pubmenu-copy:disabled { cursor: progress; opacity: .6; }
a.pubmenu-copy { display: inline-block; text-decoration: none; }
a.pubmenu-copy[hidden] { display: none; }
.pubmenu-url {
  display: block;
  width: 100%;
  margin-top: .35rem;
  padding: .3rem .4rem;
  border: 1px solid var(--pubmenu-line);
  border-radius: 6px;
  background: var(--pubmenu-paper);
  color: var(--pubmenu-ink-2);
  font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
  font-size: .72rem;
  box-sizing: border-box;
}
.pubmenu-url[hidden] { display: none; }
.pubmenu-foot {
  margin: .3rem -.95rem 0;
  padding: .55rem .95rem;
  border-top: 1px solid var(--pubmenu-grid);
  background: var(--pubmenu-paper);
  color: var(--pubmenu-muted);
  font-size: .72rem;
  border-radius: 0 0 9px 9px;
}
.pubmenu-foot a { color: var(--pubmenu-muted); text-decoration: underline; }

/* Mobile (spec §8.5 v2): a bottom sheet rather than a floating card, full
   width, anchored to the viewport's bottom edge, with 44px minimum touch
   targets on every interactive row. */
@media (max-width: 600px) {
  .pubmenu {
    left: 0;
    right: 0;
    bottom: 0;
    width: 100%;
    max-width: none;
    max-height: 85dvh;
    border-radius: 14px 14px 0 0;
    border-width: 1px 0 0 0;
  }
  .pubmenu-action { min-height: 44px; }
  .pubmenu-row-title { min-height: 44px; display: flex; align-items: center; }
  .pubmenu-close { min-width: 44px; min-height: 44px; }
  /* The sheet spans the whole width and has its own Close button, so the
     floating trigger would only sit on top of its last rows. */
  .pubmenu-btn[aria-expanded="true"] { display: none; }
}

@media (prefers-color-scheme: dark) {
  :where(:root) {
    --pubmenu-accent: #7aa2ff;
    --pubmenu-on-accent: #0b1119;
    --pubmenu-accent-ink: #9dbaff;
    --pubmenu-ink: #e7edf5;
    --pubmenu-ink-2: #b3c0d1;
    --pubmenu-muted: #8e9cae;
    --pubmenu-line: #22303f;
    --pubmenu-grid: #141e2b;
    --pubmenu-panel: #111a25;
    --pubmenu-paper: #0b1119;
    --pubmenu-lift: rgba(0, 0, 0, .55);
    --pubmenu-lift-panel: rgba(0, 0, 0, .6);
  }
}

.pubspace-return .pubmenu-btn {
  position: static;
  width: 44px;
  height: 44px;
  box-shadow: none;
}
@media (min-width: 601px) {
  .pubmenu.pubmenu-in-header {
    top: 3rem;
    bottom: auto;
  }
}
html.agnes-presenting .pubspace-return { display: none; }

.pubchip {
  position: fixed;
  z-index: 2147483101;
  box-sizing: border-box;
  display: inline-flex;
  align-items: center;
  min-height: 36px;
  padding: .35rem .85rem;
  border-radius: 999px;
  border: 1px solid var(--pubmenu-accent);
  background: var(--pubmenu-accent);
  color: var(--pubmenu-on-accent);
  font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, "Helvetica Neue", Arial, sans-serif;
  font-size: .82rem;
  font-weight: 600;
  line-height: 1.2;
  text-decoration: none;
  cursor: pointer;
  user-select: none;
  -webkit-user-select: none;
  box-shadow: 0 6px 22px rgba(13, 22, 34, .22);
}
.pubchip[hidden] { display: none; }
.pubchip:hover { opacity: .9; }
.pubchip:focus-visible { outline: 2px solid var(--pubmenu-ink); outline-offset: 2px; }
html.agnes-presenting .pubchip { display: none; }
.pubchips {
  position: fixed;
  z-index: 2147483101;
  display: inline-flex;
  flex-wrap: wrap;
  max-width: calc(100vw - 1rem);
  gap: .4rem;
}
.pubchips[hidden] { display: none; }
.pubchips .pubchip { position: static; }
html.agnes-presenting .pubchips { display: none; }
.pubsimilar {
  position: fixed;
  z-index: 2147483101;
  box-sizing: border-box;
  width: min(22rem, calc(100vw - 1rem));
  max-height: min(26rem, calc(100dvh - 2rem));
  overflow: auto;
  padding: .7rem .85rem;
  border: 1px solid var(--pubmenu-line);
  border-radius: 10px;
  background: var(--pubmenu-panel);
  color: var(--pubmenu-ink);
  box-shadow: 0 10px 34px var(--pubmenu-lift-panel);
  font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, "Helvetica Neue", Arial, sans-serif;
  font-size: .85rem;
  line-height: 1.4;
}
.pubsimilar[hidden] { display: none; }
html.agnes-presenting .pubsimilar { display: none; }
.pubsimilar-head { display: flex; align-items: center; justify-content: space-between; gap: .5rem; }
.pubsimilar-head h2 { margin: 0; font-size: .95rem; font-weight: 650; }
.pubsimilar-note { margin: .4rem 0 0; color: var(--pubmenu-ink-2); }
.pubsimilar-list { list-style: none; margin: .5rem 0 0; padding: 0; }
.pubsimilar-list li { padding: .45rem 0; border-top: 1px solid var(--pubmenu-grid); }
.pubsimilar-title { color: var(--pubmenu-accent-ink); font-weight: 600; text-decoration: none; }
.pubsimilar-title:hover { text-decoration: underline; }
.pubsimilar-title:focus-visible { outline: 2px solid var(--pubmenu-ink); outline-offset: 1px; }
.pubsimilar-heading { margin: .1rem 0 0; color: var(--pubmenu-ink-2); }
.pubsimilar-snippet { margin: .15rem 0 0; color: var(--pubmenu-muted); }
@media (max-width: 600px) {
  .pubchip { min-height: 44px; padding: .5rem 1rem; }
}
@media (prefers-color-scheme: dark) {
  .pubchip { border-color: #7aa2ff; background: #7aa2ff; color: #0b1119; }
  .pubchip:focus-visible { outline-color: #e7edf5; }
}

.pubmenu-presence[hidden] { display: none; }
.pubmenu-presence p[hidden] { display: none; }
.pubmenu-sr {
  position: absolute;
  width: 1px;
  height: 1px;
  margin: -1px;
  padding: 0;
  overflow: hidden;
  clip: rect(0, 0, 0, 0);
  white-space: nowrap;
  border: 0;
}
.pubmenu-faces { display: flex; flex-wrap: wrap; align-items: center; gap: .3rem; margin: .1rem 0 .15rem; }
.pubmenu-faces:empty { display: none; }
.pubmenu-face {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  box-sizing: border-box;
  min-width: 24px;
  height: 24px;
  padding: 0 .3rem;
  border-radius: 999px;
  background: var(--pubmenu-paper);
  color: var(--pubmenu-ink);
  font-size: .66rem;
  font-weight: 700;
  line-height: 1;
}
.pubmenu-face-more { color: var(--pubmenu-ink-2); }

.pubmenu-notice {
  position: fixed;
  left: 50%;
  bottom: 1rem;
  z-index: 2147483098;
  box-sizing: border-box;
  width: min(24rem, calc(100vw - 2rem));
  transform: translateX(-50%);
  padding: .65rem .8rem;
  border: 1px solid var(--pubmenu-line);
  border-radius: 10px;
  background: var(--pubmenu-panel);
  color: var(--pubmenu-ink);
  font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, "Helvetica Neue", Arial, sans-serif;
  font-size: .78rem;
  line-height: 1.4;
  box-shadow: 0 6px 22px var(--pubmenu-lift-panel);
}
.pubmenu-notice p { margin: 0; }
.pubmenu-notice p[hidden] { display: none; }
.pubmenu-notice .pubmenu-actions { margin: .5rem 0 0; }
.pubmenu-notice .pubmenu-action:disabled { cursor: progress; opacity: .6; }
html.agnes-presenting .pubmenu-notice { display: none; }
@media (max-width: 600px) {
  .pubmenu-notice { bottom: 4.2rem; }
}
`;
  /* --- end menu.css --- */

  var script = document.currentScript;
  if (!script) { return; }
  var share = String(script.getAttribute("data-share") || "");
  var readershipOn = script.getAttribute("data-readership") === "1";
  /* `data-signed-in` itself is still emitted (other chrome, and a reader
     inspecting the DOM, may care) but this script no longer branches on it:
     the sign-out row it used to gate was retired outright (product
     decision — `/_signout` remains reachable directly, just not from
     inside a document a reader might not trust), and the chat/manage rows
     are already gated server side by whether `data-ask`/`data-discuss`/
     `data-manage` carry a URL at all. */
  var named = script.getAttribute("data-named") === "1";
  var viewAs = script.getAttribute("data-view-as") === "1";
  var mayComment = script.getAttribute("data-may-comment") === "1";
  var openCommentsRaw = script.getAttribute("data-open-comments") || "";
  var openComments = /^[1-9][0-9]{0,8}$/.test(openCommentsRaw) ? parseInt(openCommentsRaw, 10) : 0;
  /* Fix round 2 (spec §3 Entry): 'off' drops the "Present as slides" row --
     the `#present` URL fragment still works, this is only the menu offer. */
  var presentationOff = script.getAttribute("data-presentation") === "off";
  var pubStatus = script.getAttribute("data-status") || "";
  /* The instance's short brand ("Agnes" unless configured otherwise), so
     the chat row and the AI hand-off text name the product the reader
     actually uses. Text only -- always set via textContent. */
  var brand = String(script.getAttribute("data-brand") || "").trim() || "Agnes";
  var expiresAt = script.getAttribute("data-expires-at") || "";
  /* The version number shown in the status block (never hideable) --
     `_menu_tail` passes the version being read, or the head version. */
  var version = script.getAttribute("data-version") || "";
  /* The per-artifact deny-list (spec §8.5 v2): space-separated item keys
     from `src/artifacts/reader_menu.py::READER_MENU_ITEMS`. Hiding a row is
     discoverability, never access control -- the routes it would have
     linked stay reachable by URL. An unknown key is simply never matched by
     `isHidden`, the same tolerant read `_menu_tail` already does server
     side. */
  var hidden = String(script.getAttribute("data-hide") || "").split(/\s+/).filter(function (key) {
    return key.length > 0;
  });
  function isHidden(key) {
    return hidden.indexOf(key) !== -1;
  }
  /* Task 6: opens `<main origin>/chat?artifact=<id>` in a new tab, offered
     only when the server decided this reader may have it (signed in, not a
     view-as session) -- see `_menu_tail` in app/api/artifacts_reader.py.
     Defence in depth even so: only an http(s) URL from the attribute is
     ever used, and it is set via `a.href`, never innerHTML. */
  var discussUrl = script.getAttribute("data-discuss") || "";
  if (discussUrl.indexOf("https:") !== 0 && discussUrl.indexOf("http:") !== 0) {
    discussUrl = "";
  }
  /* Ask Agnes (phase 2): the main-origin companion page, offered only when
     the server decided this reader may have it (the Discuss guard plus the
     instance switch and the artifact's own opt-in) -- same http(s)-only
     rule, same `a.href` assignment. */
  var askUrl = script.getAttribute("data-ask") || "";
  if (askUrl.indexOf("https:") !== 0 && askUrl.indexOf("http:") !== 0) {
    askUrl = "";
  }
  /* "Manage document": offered only to someone who could actually manage
     this artifact from the main origin -- `_menu_tail` decides that, never
     this script. Not in the deny-list vocabulary: an author cannot hide
     their own manage entry point from themselves. Same http(s)-only,
     `a.href`-only rule as Discuss/Ask above. */
  var manageUrl = script.getAttribute("data-manage") || "";
  if (manageUrl.indexOf("https:") !== 0 && manageUrl.indexOf("http:") !== 0) {
    manageUrl = "";
  }
  var sharingUrl = script.getAttribute("data-sharing") || "";
  if (sharingUrl.indexOf("https:") !== 0 && sharingUrl.indexOf("http:") !== 0) {
    sharingUrl = "";
  }
  var similarToken = script.getAttribute("data-similar-token") || "";
  if (!/^[A-Za-z0-9._-]{1,4096}$/.test(similarToken)) {
    similarToken = "";
  }
  var nearbyUrl = script.getAttribute("data-nearby") || "";
  if (nearbyUrl.indexOf("https:") !== 0 && nearbyUrl.indexOf("http:") !== 0) {
    nearbyUrl = "";
  }
  var editUrl = script.getAttribute("data-edit") || "";
  if (editUrl.indexOf("https:") !== 0 && editUrl.indexOf("http:") !== 0) {
    editUrl = "";
  }
  if (!share) { return; }
  var spaceTitle = script.getAttribute("data-space-title") || "";
  var spaceReturn = script.getAttribute("data-space-return") || "";
  if (!/^\/p\/[A-Za-z0-9_-]{1,128}(?:\?|$)/.test(spaceReturn)) {
    spaceReturn = "";
    spaceTitle = "";
  }
  var spaceHome = script.getAttribute("data-space-home") === "1";
  var menuLabel = spaceHome ? "Space menu" : "Document menu";

  /* "Available until {date}" (status bars design 2026-09-25 §2): the ONE
     place an artifact's expiry date is always shown, regardless of the
     status bar's own warning/expired window -- the bar itself stays silent
     outside the last N days, so a reader who wants to know earlier looks
     here. */
  function formatExpiryDate(iso) {
    var deadline = new Date(iso);
    if (isNaN(deadline.getTime())) { return ""; }
    /* Same rule as status-bar.js `formatExpiry`: `expires_at` is exclusive;
       at exactly 00:00:00Z the day shown is the one before (the date-only
       form), any other instant is shown with its UTC time. */
    var opts = { year: "numeric", month: "long", day: "numeric", timeZone: "UTC" };
    if (deadline.getTime() % 86400000 === 0) {
      return new Date(deadline.getTime() - 1).toLocaleDateString(undefined, opts);
    }
    function pad(n) { return (n < 10 ? "0" : "") + n; }
    return deadline.toLocaleDateString(undefined, opts) + ", " +
      pad(deadline.getUTCHours()) + ":" + pad(deadline.getUTCMinutes()) + " UTC";
  }

  /* Built with createElement/textContent throughout rather than innerHTML:
     the share id arrives from the URL, and this script runs in a document
     that is author-controlled to begin with. Nothing here parses markup --
     the trigger's hamburger glyph is three plain `<span>` bars, not an SVG
     parsed from a string. */
  function el(tag, cls, text) {
    var node = document.createElement(tag);
    if (cls) { node.className = cls; }
    if (text !== undefined && text !== null) { node.textContent = String(text); }
    return node;
  }

  var base = "/p/" + encodeURIComponent(share);
  var pageId = script.getAttribute("data-page") || "";
  if (pageId && /^[A-Za-z0-9_-]{1,128}$/.test(pageId)) base += "/pages/" + encodeURIComponent(pageId);
  var origin = window.location.origin;
  var copyUrl = origin + base;
  var suppliedCopyPath = script.getAttribute("data-copy-path");
  if (suppliedCopyPath) {
    try {
      var parsedCopyUrl = new URL(suppliedCopyPath, origin);
      var suffix = parsedCopyUrl.pathname.slice(base.length);
      if (parsedCopyUrl.origin === origin && parsedCopyUrl.pathname.indexOf(base) === 0 &&
          (suffix === "" || /^\/v\/[1-9][0-9]{0,8}$/.test(suffix))) {
        parsedCopyUrl.hash = "";
        copyUrl = parsedCopyUrl.href;
      }
    } catch (_) {}
  }
  var linkUrl = copyUrl;
  var suppliedShareUrl = script.getAttribute("data-share-url") || "";
  if ((copyUrl === origin + base || copyUrl === origin + base + "?latest=1") && /^https?:\/\/[^\/?#]+\/a\/[a-z]+(?:-[a-z]+){3}$/.test(suppliedShareUrl)) {
    linkUrl = suppliedShareUrl;
  }

  var style = document.createElement("style");
  style.textContent = CSS;
  (document.head || document.documentElement).appendChild(style);

  /* --- trigger: a hamburger, never a "?" (that implies help) ------------- */
  var btn = el("button", "pubmenu-btn", null);
  btn.type = "button";
  btn.id = "pubmenu-btn";
  btn.setAttribute("aria-haspopup", "dialog");
  btn.setAttribute("aria-expanded", "false");
  btn.setAttribute("aria-controls", "pubmenu-panel");
  btn.setAttribute("aria-label", "Open " + menuLabel.toLowerCase());
  btn.title = menuLabel;
  /* Agnes-injected chrome, not the author's document — the presenter
     (present.js) excludes any node carrying this attribute when it builds
     its slide model, so the menu button/panel never become slide content. */
  btn.setAttribute("data-agnes-chrome", "");
  btn.appendChild(el("span", "pubmenu-bar", null));
  btn.appendChild(el("span", "pubmenu-bar", null));
  btn.appendChild(el("span", "pubmenu-bar", null));
  if (openComments > 0 && !isHidden("comment")) {
    var countBadge = el("span", "pubmenu-count", openComments > 99 ? "99+" : String(openComments));
    countBadge.style.cssText = "position:absolute;top:-6px;right:-6px;min-width:20px;height:20px;" +
      "box-sizing:border-box;padding:0 5px;border-radius:10px;background:var(--pubmenu-danger);color:var(--pubmenu-on-danger);" +
      "font:700 11px/20px system-ui,sans-serif;text-align:center;pointer-events:none";
    btn.appendChild(countBadge);
    btn.setAttribute("aria-label", btn.getAttribute("aria-label") + ", " + openComments +
      (openComments === 1 ? " open comment" : " open comments"));
  }

  var panel = el("div", "pubmenu");
  panel.id = "pubmenu-panel";
  panel.setAttribute("role", "dialog");
  panel.setAttribute("aria-label", menuLabel);
  panel.setAttribute("data-agnes-chrome", "");
  panel.hidden = true;

  var head = el("div", "pubmenu-head");
  head.appendChild(el("h2", null, menuLabel));
  var closeBtn = el("button", "pubmenu-close", "×");
  closeBtn.type = "button";
  closeBtn.setAttribute("aria-label", "Close " + menuLabel.toLowerCase());
  head.appendChild(closeBtn);
  panel.appendChild(head);

  /* --- status block: never hideable by the author ------------------------ */
  var status = el("div", "pubmenu-status");
  panel.appendChild(status);

  function statusLine(text) {
    status.appendChild(el("p", null, text));
  }

  var statusWord = pubStatus === "final" ? "Final" : pubStatus === "draft" ? "Draft" : "";
  if (pageId) {
    statusLine(version ? "Page version " + version : "Page");
    if (statusWord) { statusLine("Artifact · " + statusWord); }
  } else if (version || statusWord) {
    statusLine(version ? "Version " + version + (statusWord ? " · " + statusWord : "") : statusWord);
  }

  if (pubStatus === "final" && expiresAt) {
    var expiryDate = formatExpiryDate(expiresAt);
    if (expiryDate) {
      statusLine("Available until " + expiryDate);
    }
  }

  if (readershipOn) {
    statusLine(
      named
        ? "Reads, time and scroll depth are recorded under your name"
        : "Reads, time and scroll depth are recorded"
    );
  }

  /* Never a name or email -- the document around this tag is the author's,
     and a view-as session is not the viewed-as person's own read. */
  if (viewAs) {
    statusLine("Viewing as another person · read-only");
  }
  if (spaceReturn || spaceHome) {
    var spaceNav = group("Space");
    spaceNav.setAttribute("role", "navigation");
    spaceNav.setAttribute("aria-label", "Space navigation");
    if (spaceHome) {
      groupRow(spaceNav, el("span", "pubmenu-row-title", "Space homepage"));
    }
    if (spaceReturn) {
      var spaceLink = el("a", "pubmenu-row-title", "Back to " + spaceTitle);
      spaceLink.href = spaceReturn;
      groupRow(spaceNav, spaceLink);
    }
    panel.appendChild(spaceNav);
  }

  /* --- live data: freshness in the TRUSTED chrome (wave 2 §2.4, §2.5) ---
     The author's own script may render the numbers any way it likes; WHEN
     they were last refreshed, whether the last refresh failed and whether a
     result was truncated are reported here instead, in Agnes's own row, so a
     document cannot show fresh-looking figures over stale or partial data.
     Everything is read from `window.Agnes` (agnes-artifact.js, injected on
     the same document for signed-in readers) and nothing is fetched here. */
  var freshLine = el("p", null, "");
  freshLine.hidden = true;
  var freshNote = el("p", null, "");
  freshNote.hidden = true;
  var refreshBtn = el("button", "pubmenu-copy", "Refresh data");
  refreshBtn.type = "button";
  refreshBtn.hidden = true;
  var refreshHint = el("p", null, "");
  refreshHint.id = "pubmenu-refresh-hint";
  refreshHint.hidden = true;
  status.appendChild(freshLine);
  status.appendChild(freshNote);
  status.appendChild(refreshBtn);
  status.appendChild(refreshHint);
  var preparedLink = el("a", "pubmenu-copy", "");
  preparedLink.target = "_blank";
  preparedLink.rel = "noopener";
  preparedLink.hidden = true;
  status.appendChild(preparedLink);

  function renderPreparedLink(info) {
    var flag = info && info.mode === "viewer" && !info.held && !info.disconnected ? info.prepared : null;
    if (!flag || !flag.available || !info.consent_url) {
      preparedLink.hidden = true;
      return;
    }
    var on = flag.consent && flag.state !== "needs_reconsent";
    preparedLink.textContent = on ? "Stop keeping my numbers ready" : "Keep my numbers ready";
    preparedLink.href = info.consent_url;
    preparedLink.hidden = false;
  }

  function state() {
    return (window.Agnes && typeof window.Agnes.freshness === "function") ? window.Agnes.freshness() : null;
  }

  function ago(seconds) {
    if (typeof seconds !== "number") { return "never"; }
    if (seconds < 90) { return "just now"; }
    if (seconds < 5400) { return Math.round(seconds / 60) + " minutes ago"; }
    if (seconds < 172800) { return Math.round(seconds / 3600) + " hours ago"; }
    return Math.round(seconds / 86400) + " days ago";
  }

  function formatRefreshTime(iso) {
    var at = new Date(iso);
    if (isNaN(at.getTime())) { return ""; }
    var time = at.toLocaleTimeString(undefined, { hour: "2-digit", minute: "2-digit" });
    if (at.toDateString() === new Date().toDateString()) { return time; }
    return at.toLocaleDateString(undefined, { month: "short", day: "numeric" }) + ", " + time;
  }

  function setRefreshControl(allowed, nextLabel) {
    refreshBtn.hidden = !allowed && !nextLabel;
    if (allowed || !nextLabel) {
      refreshBtn.removeAttribute("aria-disabled");
      refreshBtn.removeAttribute("aria-describedby");
      refreshBtn.removeAttribute("title");
      refreshHint.hidden = true;
      refreshHint.textContent = "";
      return;
    }
    refreshBtn.setAttribute("aria-disabled", "true");
    refreshBtn.setAttribute("aria-describedby", refreshHint.id);
    refreshBtn.title = "Next refresh available at " + nextLabel;
    refreshHint.hidden = false;
    refreshHint.textContent = "Next refresh available at " + nextLabel +
      " — the author limits how often this data is refreshed.";
  }

  var REFRESH_LABEL = "Refresh data";
  var REFRESHING_LABEL = "Refreshing data\u2026";

  function setRefreshBusy(busy) {
    if (busy) {
      refreshBtn.disabled = true;
      refreshBtn.setAttribute("aria-busy", "true");
      refreshBtn.textContent = REFRESHING_LABEL;
      return;
    }
    if (refreshBtn.getAttribute("aria-busy") !== "true") { return; }
    refreshBtn.removeAttribute("aria-busy");
    refreshBtn.disabled = false;
    refreshBtn.textContent = REFRESH_LABEL;
  }

  function renderFreshness() {
    var info = state();
    renderPreparedLink(info);
    setRefreshBusy(!!(info && info.refreshing));
    if (info && info.disconnected) {
      /* The data token could not be renewed: nothing more will load. The
         status bar (always present, unlike this menu) carries the "reload"
         instruction; the menu only stops claiming the data is current. */
      freshLine.hidden = false;
      freshLine.textContent = "Live data disconnected";
      freshNote.hidden = true;
      freshNote.textContent = "";
      setRefreshControl(false, "");
      return;
    }
    if (!info || info.mode === "none") {
      freshLine.hidden = true;
      freshNote.hidden = true;
      setRefreshControl(false, "");
      return;
    }
    if (info.held) {
      /* Per-reader data is held for this version (security check pending or
         flagged, or its author not approved) — say why, offer nothing. */
      freshLine.hidden = false;
      freshLine.textContent = "Live data is not shown yet";
      freshNote.hidden = false;
      freshNote.textContent = info.held.message || "Live data is held for this version.";
      setRefreshControl(false, "");
      return;
    }
    freshLine.hidden = false;
    /* `stale_seconds` is as of the last manifest, so on a document left
       open the relative age can lag; the exact refresh time next to it
       never does. Both describe the SAME (stalest) query --
       `oldest_refreshed_at`, not `refreshed_at`, which is the newest of
       several and would contradict the age beside it. */
    var shownAt = info.oldest_refreshed_at || info.refreshed_at;
    freshLine.textContent = "Data updated " + ago(info.stale_seconds) +
      (shownAt ? " (" + shownAt + ")" : "") +
      (info.mode === "viewer" ? " — computed for you" : "");
    var notes = [];
    var refusals = info.refusals || [];
    for (var r = 0; r < refusals.length; r++) {
      var refusal = refusals[r];
      var source = refusal.source || "the source";
      if (refusal.kind === "needs_connection") {
        notes.push("Connect " + source + " to see these numbers.");
      } else if (refusal.kind === "budget_exhausted") {
        notes.push("Daily limit reached" + (refusal.refreshed_at ? "; showing numbers from " + refusal.refreshed_at : "") + ".");
      } else if (refusal.kind === "forbidden" || refusal.kind === "unavailable") {
        notes.push("No access to " + source + " for these numbers.");
      }
    }
    if (info.incomplete) { notes.push("Numbers may be incomplete."); }
    if (info.stale) { notes.push("Some numbers are from an earlier refresh."); }
    var failed = null;
    var listed = info.queries || [];
    for (var k = 0; k < listed.length; k++) {
      if (listed[k] && listed[k].last_error && !listed[k].refusal) { failed = listed[k]; break; }
    }
    if (failed) {
      notes.push("Last refresh of " + (failed.name || "a query") + " reported: " + failed.last_error);
    } else if (info.last_error && !refusals.length) {
      notes.push("Last refresh reported: " + info.last_error);
    }
    freshNote.hidden = notes.length === 0;
    freshNote.textContent = notes.join(" ");
    var waitUntil = !info.can_refresh ? info.next_allowed_at : null;
    setRefreshControl(info.can_refresh, waitUntil ? formatRefreshTime(waitUntil) : "");
  }

  refreshBtn.addEventListener("click", function () {
    if (refreshBtn.disabled || refreshBtn.getAttribute("aria-disabled") === "true") { return; }
    if (!window.Agnes || typeof window.Agnes.refresh !== "function") { return; }
    window.Agnes.refresh().then(renderFreshness, function () {
      /* Say so rather than reporting a refresh that did not happen. */
      renderFreshness();
      refreshBtn.textContent = "Refresh failed";
    });
    renderFreshness();
  });

  /* The helper's tag is appended AFTER this one, so `window.Agnes` does not
     exist yet; its first manifest arrives as this event. */
  var followingData = false;
  document.addEventListener("agnes:data", function () {
    renderFreshness();
    if (followingData || !window.Agnes || typeof window.Agnes.onData !== "function") { return; }
    followingData = true;
    window.Agnes.onData(function () { renderFreshness(); });
  });
  document.addEventListener("agnes:data-disconnected", renderFreshness);
  document.addEventListener("agnes:data-refreshing", renderFreshness);

  /* --- primary actions: Copy link, Comment -------------------------------
     Two real buttons/links side by side, the loudest affordances in the
     menu -- everything else is a compact text row below. Omitted entirely
     when both are hidden/unavailable. */
  var actions = el("div", "pubmenu-actions");
  var actionCount = 0;
  var copy = null;
  var field = null;
  if (sharingUrl) {
    var sharingLink = el("a", "pubmenu-action", "Share");
    sharingLink.href = sharingUrl;
    actions.appendChild(sharingLink);
    actionCount += 1;
  }
  if (!isHidden("copy_link")) {
    copy = el("button", "pubmenu-action", "Copy link");
    copy.type = "button";
    actions.appendChild(copy);
    actionCount += 1;
    field = document.createElement("input");
    field.className = "pubmenu-url";
    field.readOnly = true;
    field.hidden = true;
    field.setAttribute("aria-label", "Link to this document");
    field.value = linkUrl;
  }
  var showCommentCount = openComments > 0 && !isHidden("comment");
  if ((mayComment || showCommentCount) && !isHidden("comment")) {
    var commentLink = el("a", "pubmenu-action", showCommentCount ? "Open comments (" + openComments + ")" : "Comment");
    commentLink.href = base + (pageId && /^[1-9][0-9]{0,8}$/.test(version) ? "/v/" + version : "") + "/review";
    actions.appendChild(commentLink);
    actionCount += 1;
  }
  if (actionCount) {
    panel.appendChild(actions);
    if (field) { panel.appendChild(field); }
  }

  var manualCopy = false;
  function showManualCopy(url) {
    if (!copy || !field) { return; }
    field.value = url;
    manualCopy = true;
    setOpen(true);
    field.hidden = false;
    field.focus();
    field.select();
    copy.textContent = "Copy it from here";
  }

  function resetManualCopy() {
    if (!manualCopy) { return; }
    manualCopy = false;
    field.value = linkUrl;
    field.hidden = true;
    copy.textContent = "Copy link";
  }

  if (copy) {
    copy.addEventListener("click", function () {
      var url = field.value;
      function fallback() {
        /* Clipboard denied (or absent): show the link to copy by hand rather
           than reporting a success that did not happen. */
        field.hidden = false;
        field.focus();
        field.select();
        copy.textContent = "Copy it from here";
      }
      if (!navigator.clipboard || !navigator.clipboard.writeText) { fallback(); return; }
      navigator.clipboard.writeText(url).then(function () {
        copy.textContent = "Link copied";
        window.setTimeout(function () { copy.textContent = "Copy link"; }, 2000);
      }, fallback);
    });
  }

  function group(labelText) {
    var g = el("div", "pubmenu-group");
    g.appendChild(el("div", "pubmenu-group-label", labelText));
    return g;
  }

  function groupRow(container, headingNode, note) {
    var r = el("div", "pubmenu-row");
    r.appendChild(headingNode);
    if (note) { r.appendChild(el("p", "pubmenu-row-note", note)); }
    container.appendChild(r);
  }

  var presenceGroup = group("Reading now");
  presenceGroup.classList.add("pubmenu-presence");
  presenceGroup.hidden = true;
  var presenceFaces = el("div", "pubmenu-faces");
  presenceFaces.setAttribute("aria-hidden", "true");
  var presenceSummary = el("p", "pubmenu-row-note", "");
  presenceSummary.setAttribute("aria-hidden", "true");
  var presenceSpoken = el("p", "pubmenu-sr", "");
  var presenceSelf = el("p", "pubmenu-row-note", "");
  var presenceToggle = el("button", "pubmenu-copy", "Hide my cursor");
  presenceToggle.type = "button";
  presenceToggle.hidden = true;
  var presenceShow = showLink("pubmenu-copy");
  presenceShow.hidden = true;
  var presenceError = el("p", "pubmenu-row-note", "");
  presenceError.hidden = true;
  presenceGroup.appendChild(presenceFaces);
  presenceGroup.appendChild(presenceSummary);
  presenceGroup.appendChild(presenceSpoken);
  presenceGroup.appendChild(presenceSelf);
  presenceGroup.appendChild(presenceToggle);
  presenceGroup.appendChild(presenceShow);
  presenceGroup.appendChild(presenceError);
  panel.appendChild(presenceGroup);
  var presenceBusy = false;
  var presenceNotice = null;
  var presenceNoticeDone = false;

  function showLink(cls) {
    var link = el("a", cls, "Show my cursor ↗");
    link.target = "_blank";
    link.rel = "noopener noreferrer";
    link.setAttribute("aria-label", "Show my cursor (opens in a new tab)");
    return link;
  }

  function presenceApi() {
    var api = window.AgnesPresence;
    return api && typeof api.state === "function" && typeof api.setVisibility === "function" ? api : null;
  }

  function presenceState() {
    var api = presenceApi();
    if (!api) { return null; }
    try { return api.state(); } catch (_) { return null; }
  }

  function initials(name) {
    var words = String(name || "").trim().split(/\s+/).filter(Boolean);
    if (!words.length) { return "?"; }
    var first = Array.from(words[0])[0] || "";
    var last = words.length > 1 ? Array.from(words[words.length - 1])[0] || "" : "";
    return (first + last).toUpperCase();
  }

  function faceInk(hex) {
    var lum = [1, 3, 5].map(function (at) {
      var c = parseInt(hex.slice(at, at + 2), 16) / 255;
      return c <= 0.03928 ? c / 12.92 : Math.pow((c + 0.055) / 1.055, 2.4);
    });
    var l = 0.2126 * lum[0] + 0.7152 * lum[1] + 0.0722 * lum[2];
    return (l + 0.05) / 0.058 >= 1.05 / (l + 0.05) ? "rgb(13, 22, 34)" : "rgb(255, 255, 255)";
  }

  function othersWord(n) {
    return n + (n === 1 ? " other" : " others") + " reading now";
  }

  var CHOICE_FAILED = "Couldn't save your choice. Try again.";

  function choosePresence(next) {
    var api = presenceApi();
    if (!api) { return Promise.resolve(false); }
    var call;
    try { call = api.setVisibility(next); } catch (_) { call = Promise.reject(_); }
    return Promise.resolve(call).then(function () { return true; }, function () { return false; });
  }

  function closePresenceNotice(chosen) {
    if (chosen) { presenceNoticeDone = true; }
    if (presenceNotice && presenceNotice.contains(document.activeElement)) { btn.focus(); }
    if (presenceNotice && presenceNotice.parentNode) { presenceNotice.parentNode.removeChild(presenceNotice); }
    presenceNotice = null;
  }

  function openPresenceNotice(choiceUrl) {
    if (presenceNotice || presenceNoticeDone || !choiceUrl) { return; }
    if (!window.matchMedia || !window.matchMedia("(any-pointer: fine)").matches) { return; }
    presenceNotice = el("div", "pubmenu-notice");
    presenceNotice.setAttribute("role", "region");
    presenceNotice.setAttribute("aria-labelledby", "pubmenu-notice-text");
    presenceNotice.setAttribute("data-agnes-chrome", "");
    var question = el("p", null, "Show your cursor and name to others reading the same page? This applies to every artifact you open.");
    question.id = "pubmenu-notice-text";
    presenceNotice.appendChild(question);
    var choices = el("div", "pubmenu-actions");
    var showBtn = showLink("pubmenu-action");
    showBtn.href = choiceUrl;
    var stayBtn = el("button", "pubmenu-action", "Hide my cursor");
    stayBtn.type = "button";
    choices.appendChild(showBtn);
    choices.appendChild(stayBtn);
    presenceNotice.appendChild(choices);
    var noticeError = el("p", null, "");
    noticeError.hidden = true;
    presenceNotice.appendChild(noticeError);
    function pick(next) {
      stayBtn.disabled = true;
      noticeError.hidden = true;
      choosePresence(next).then(function (saved) {
        if (saved) {
          closePresenceNotice(true);
          renderPresence();
          return;
        }
        stayBtn.disabled = false;
        noticeError.hidden = false;
        noticeError.textContent = CHOICE_FAILED + " You can change it later in the " + menuLabel.toLowerCase() + ".";
      });
    }
    stayBtn.addEventListener("click", function () { pick("hidden"); });
    (document.body || document.documentElement).appendChild(presenceNotice);
  }

  function renderPresence() {
    var info = presenceState();
    if (!info || info.status === "off") {
      presenceGroup.hidden = true;
      closePresenceNotice(false);
      return;
    }
    if (info.status !== "live") {
      presenceGroup.hidden = true;
      return;
    }
    presenceGroup.hidden = false;
    var people = Array.isArray(info.people) ? info.people.filter(function (person) {
      return person && typeof person.name === "string";
    }) : [];
    var shown = info.visibility === "visible";
    var total = typeof info.count === "number" && isFinite(info.count) ? Math.floor(info.count) : 0;
    var others = Math.max(people.length, total - (shown ? 1 : 0));
    var faces = people.slice(0, 5);
    presenceFaces.textContent = "";
    faces.forEach(function (person) {
      var face = el("span", "pubmenu-face", initials(person.name));
      face.title = person.name;
      if (typeof person.color === "string" && /^#[0-9a-fA-F]{6}$/.test(person.color)) {
        face.style.backgroundColor = person.color;
        face.style.color = faceInk(person.color);
      }
      presenceFaces.appendChild(face);
    });
    if (others > faces.length) {
      presenceFaces.appendChild(el("span", "pubmenu-face pubmenu-face-more", "+" + (others - faces.length)));
    }
    var summary = others === 0 ? "No others reading now" : othersWord(others);
    presenceSummary.textContent = summary;
    var named = people.slice(0, 10).map(function (person) { return person.name; });
    var spoken = summary;
    if (named.length) {
      spoken += ": " + named.join(", ") + (others > named.length ? " and " + (others - named.length) + " more" : "");
    }
    presenceSpoken.textContent = spoken;
    presenceSelf.textContent = shown
      ? "Others reading see your cursor and name"
      : "Others reading don't see your cursor";
    var choiceUrl = typeof info.choiceUrl === "string" && /^https?:/.test(info.choiceUrl) ? info.choiceUrl : "";
    presenceToggle.hidden = !shown;
    presenceShow.hidden = shown || !choiceUrl;
    if (choiceUrl) { presenceShow.href = choiceUrl; } else { presenceShow.removeAttribute("href"); }
    if (info.visibility === "unset") { openPresenceNotice(choiceUrl); } else { closePresenceNotice(true); }
  }

  presenceToggle.addEventListener("click", function () {
    var info = presenceState();
    if (!info || presenceBusy) { return; }
    presenceBusy = true;
    presenceToggle.disabled = true;
    presenceError.hidden = true;
    choosePresence("hidden").then(function (saved) {
      presenceBusy = false;
      presenceToggle.disabled = false;
      if (saved) {
        closePresenceNotice(true);
      } else {
        presenceError.hidden = false;
        presenceError.textContent = CHOICE_FAILED;
      }
      renderPresence();
      if (saved) { (presenceShow.hidden ? closeBtn : presenceShow).focus(); }
    });
  });
  document.addEventListener("agnes:presence", renderPresence);
  renderPresence();

  /* --- group: Read --------------------------------------------------------
     Omitted entirely (label included) when every row in it is hidden or
     unavailable. */
  var readGroup = group("Read");
  var readRows = 0;

  /* Presentation mode (design spec §3): present.js listens for this event
     rather than a link, since entering fills the window in place — there is
     nothing to navigate to. Omitted entirely when the artifact's
     presentation setting is 'off' -- the `#present` URL fragment still
     enters, this is only the menu's own offer. */
  if (!presentationOff && !isHidden("present")) {
    var presentBtn = el("button", "pubmenu-row-title", "Present as slides");
    presentBtn.type = "button";
    presentBtn.addEventListener("click", function () {
      setOpen(false);
      document.dispatchEvent(new CustomEvent("agnes:present"));
    });
    groupRow(readGroup, presentBtn);
    readRows += 1;
  }
  if (!isHidden("versions")) {
    var versionsLink = el("a", "pubmenu-row-title", "Version history");
    versionsLink.href = base + "/versions?format=html";
    if (suppliedCopyPath) versionsLink.href += new URL(suppliedCopyPath, origin).search.replace("?", "&");
    groupRow(readGroup, versionsLink);
    readRows += 1;
  }
  if (!isHidden("markdown")) {
    var markdownLink = el("a", "pubmenu-row-title", "Download Markdown");
    markdownLink.href = base + "/export/markdown" + (version ? (pageId ? "?version=" : "?v=") + encodeURIComponent(version) : "");
    groupRow(readGroup, markdownLink);
    readRows += 1;
  }
  if (script.getAttribute("data-xlsx") === "1" && !isHidden("xlsx")) {
    var xlsxLink = el("a", "pubmenu-row-title", "Download xlsx");
    xlsxLink.href = base + "/sheet.xlsx" + (version ? "?v=" + encodeURIComponent(version) : "");
    groupRow(readGroup, xlsxLink);
    readRows += 1;
  }
  if (script.getAttribute("data-numbers") === "1") {
    var numbersLink = el("a", "pubmenu-row-title", "Check numbers");
    numbersLink.href = base + "/numbers";
    groupRow(readGroup, numbersLink);
    readRows += 1;
  }
  var pagesUrl = script.getAttribute("data-pages-url") || "";
  if (!isHidden("versions") && /^\/p\/[A-Za-z0-9_-]{1,128}\/pages(?:\?|$)/.test(pagesUrl)) {
    var pagesLink = el("a", "pubmenu-row-title", "Pages in this artifact");
    pagesLink.href = pagesUrl;
    groupRow(readGroup, pagesLink);
    readRows += 1;
  }
  if (nearbyUrl && !isHidden("nearby")) {
    var nearbyLink = el("a", "pubmenu-row-title", "Nearby artifacts");
    nearbyLink.href = nearbyUrl;
    groupRow(readGroup, nearbyLink, "Other artifacts on a similar topic");
    readRows += 1;
  }
  if (readRows) { panel.appendChild(readGroup); }

  /* --- group: AI -----------------------------------------------------------
     ONE chat row rather than two near-identical ones: "Ask Agnes" when the
     grounded companion page is offered, else "Open in Agnes chat" when only
     the wider chat is, else neither. Both are same-tab navigations (never
     `target="_blank"`): a tab opened from this sandboxed document (CSP
     `sandbox allow-scripts allow-popups` without
     `allow-popups-to-escape-sandbox`) inherits the sandbox — origin null —
     and the page it points at would load nothing. Same-tab navigation gives
     the new document its own headers, so it navigates the top-level document
     instead. */
  var aiGroup = group("AI");
  var aiRows = 0;

  if (!isHidden("chat")) {
    if (askUrl) {
      var askLink = el("a", "pubmenu-row-title", "Ask " + brand);
      askLink.href = askUrl;
      groupRow(aiGroup, askLink, "Chat alongside this document");
      aiRows += 1;
    } else if (discussUrl) {
      var discussLink = el("a", "pubmenu-row-title", "Open in " + brand + " chat");
      discussLink.href = discussUrl;
      groupRow(aiGroup, discussLink, "Ask about it or have " + brand + " act on it");
      aiRows += 1;
    }
  }

  if (!isHidden("copy_for_ai")) {
    var aiField = document.createElement("textarea");
    aiField.className = "pubmenu-url";
    aiField.readOnly = true;
    aiField.hidden = true;
    aiField.setAttribute("aria-label", "Text to copy for an AI assistant");
    var copyAiBtn = el("button", "pubmenu-row-title", "Copy for an AI assistant");
    copyAiBtn.type = "button";
    groupRow(aiGroup, copyAiBtn, "Copies the link with instructions for your assistant");
    aiGroup.appendChild(aiField);
    aiRows += 1;
    copyAiBtn.addEventListener("click", function () {
      var docTitle = document.title || "";
      var url = copyUrl;
      var text = (docTitle ? docTitle + "\n" : "") + url + "\n\n" +
        "This is " + (/^[aeiou]/i.test(brand) ? "an " : "a ") + brand + " artifact. Read " + origin + "/context first to learn how to read it and " +
        "leave comments; " + origin + "/llms.txt is a plain-language orientation.";
      if (pageId) {
        text = (docTitle ? docTitle + "\n" : "") + url + "\n\nRead the Markdown companion at " +
          origin + base + "/export/markdown.";
      }
      function fallback() {
        /* Clipboard denied (or absent): reveal the text to copy by hand. */
        aiField.value = text;
        aiField.hidden = false;
        aiField.focus();
        aiField.select();
      }
      if (!navigator.clipboard || !navigator.clipboard.writeText) { fallback(); return; }
      navigator.clipboard.writeText(text).then(function () {
        copyAiBtn.textContent = "Copied";
        window.setTimeout(function () { copyAiBtn.textContent = "Copy for an AI assistant"; }, 2000);
      }, fallback);
    });
  }

  if (aiRows) { panel.appendChild(aiGroup); }

  /* --- footer: Manage document, About artifacts ---------------------------
     "Manage document" is never in the deny-list vocabulary (an author
     cannot hide their own manage entry point from themselves) -- its
     presence is decided entirely server side by `data-manage`. "About
     artifacts" is the one remaining hideable item here. */
  var footItems = [];
  if (editUrl) {
    var editLink = el("a", null, script.getAttribute("data-edit-label") || "Edit");
    editLink.href = editUrl;
    footItems.push(editLink);
  }
  if (manageUrl) {
    var manageLink = el("a", null, "Manage document");
    manageLink.href = manageUrl;
    footItems.push(manageLink);
  }
  if (!isHidden("about")) {
    var aboutLink = el("a", null, "About artifacts");
    aboutLink.href = "/llms.txt";
    footItems.push(aboutLink);
  }
  if (footItems.length) {
    var foot = el("div", "pubmenu-foot");
    for (var i = 0; i < footItems.length; i += 1) {
      if (i > 0) { foot.appendChild(document.createTextNode(" · ")); }
      foot.appendChild(footItems[i]);
    }
    panel.appendChild(foot);
  }

  var root = document.body || document.documentElement;
  root.appendChild(panel);
  var menuSlot = document.querySelector("[data-reader-menu-slot]");
  (menuSlot || root).appendChild(btn);
  if (menuSlot) {
    panel.classList.add("pubmenu-in-header");
    btn.style.position = "relative";
  }

  function focusable() {
    var nodes = panel.querySelectorAll('a[href], button:not([disabled]), input:not([disabled]), textarea:not([disabled])');
    return Array.prototype.slice.call(nodes).filter(function (node) {
      return node.getClientRects().length > 0;
    });
  }

  function setOpen(open) {
    if (!open) { resetManualCopy(); }
    panel.hidden = !open;
    btn.setAttribute("aria-expanded", open ? "true" : "false");
    if (open) {
      /* The panel is a dialog, so move the reading position into it rather
         than leaving a screen reader on the button it just described. */
      panel.tabIndex = -1;
      panel.focus();
    }
  }

  btn.addEventListener("click", function () { renderFreshness(); setOpen(panel.hidden); });
  closeBtn.addEventListener("click", function () { setOpen(false); btn.focus(); });
  document.addEventListener("keydown", function (ev) {
    if (ev.key === "Escape" && !panel.hidden) { setOpen(false); btn.focus(); }
  });
  document.addEventListener("click", function (ev) {
    if (panel.hidden) { return; }
    if (panel.contains(ev.target) || btn.contains(ev.target)) { return; }
    setOpen(false);
  });

  /* A simple Tab loop while the panel is open: it is a dialog, and nothing
     outside it should be reachable by keyboard until it closes. */
  panel.addEventListener("keydown", function (ev) {
    if (ev.key !== "Tab") { return; }
    var nodes = focusable();
    if (!nodes.length) { return; }
    var first = nodes[0];
    var last = nodes[nodes.length - 1];
    /* Focus starts on the panel itself (tabIndex -1), so Shift-Tab from
       there wraps to the last control as well. */
    if (ev.shiftKey && (document.activeElement === first || document.activeElement === panel)) {
      ev.preventDefault();
      last.focus();
    } else if (!ev.shiftKey && document.activeElement === last) {
      ev.preventDefault();
      first.focus();
    }
  });

  var passageApi = window.AgnesPassage;
  var chipComment = script.getAttribute("data-selection-comment") === "1" && mayComment && !isHidden("comment");
  var chipCopy = !!copy && !!passageApi && typeof passageApi.linkFor === "function";
  var chipSimilar = !!similarToken && !pageId && typeof window.fetch === "function";
  if ((chipComment || chipCopy || chipSimilar) && passageApi && typeof passageApi.capture === "function" &&
      !viewAs && /^[1-9][0-9]{0,8}$/.test(version)) {
    (function () {
      var MAX_EXACT = 2000;
      var DELAY_MS = 200;
      var BLOCKED = "[data-agnes-chrome], input, textarea, select, [contenteditable]:not([contenteditable=false])";
      var bar = el("div", "pubchips");
      bar.setAttribute("data-agnes-chrome", "");
      bar.hidden = true;
      var chip = null;
      if (chipComment) {
        chip = el("a", "pubchip", "Comment");
        bar.appendChild(chip);
      }
      var linkChip = null;
      if (chipCopy) {
        linkChip = el("button", "pubchip", "Copy link");
        linkChip.type = "button";
        bar.appendChild(linkChip);
      }
      var similarChip = null;
      if (chipSimilar) {
        similarChip = el("button", "pubchip", "Similar sections");
        similarChip.type = "button";
        bar.appendChild(similarChip);
      }
      (document.body || document.documentElement).appendChild(bar);
      var timer = null;
      var picked = null;
      var afterPlace = null;
      var copiedTimer = null;

      function blocked(node) {
        var holder = node && node.nodeType === 1 ? node : node && node.parentNode;
        return !holder || !holder.closest || !!holder.closest(BLOCKED);
      }

      function read() {
        var selection = window.getSelection();
        if (!selection || selection.isCollapsed || selection.rangeCount === 0) { return null; }
        if (blocked(selection.anchorNode) || blocked(selection.focusNode)) { return null; }
        var captured = passageApi.capture(selection);
        if (!captured) { return null; }
        var review = passageApi.selector(captured.text, captured.start, captured.end, MAX_EXACT);
        if (!review) { return null; }
        return { rect: captured.rect, review: review, captured: captured };
      }

      function reviewUrl(spec) {
        var path = pageId ? base + "/v/" + version + "/review" : base + "/review?v=" + version;
        return path + "#rv-select=" + encodeURIComponent(JSON.stringify(spec));
      }

      function place(rect) {
        var vv = window.visualViewport;
        var width = vv ? vv.width : window.innerWidth;
        var height = vv ? vv.height : window.innerHeight;
        var offsetX = vv ? vv.offsetLeft : 0;
        var offsetY = vv ? vv.offsetTop : 0;
        bar.hidden = false;
        var barWidth = bar.offsetWidth || 160;
        var barHeight = bar.offsetHeight || 36;
        var left = Math.min(Math.max(rect.left, offsetX + 8), offsetX + width - barWidth - 8);
        var top = rect.bottom + 8;
        if (top + barHeight > offsetY + height - 8) { top = Math.max(offsetY + 8, rect.top - barHeight - 8); }
        bar.style.left = Math.max(0, left) + "px";
        bar.style.top = Math.max(0, top) + "px";
      }

      function resetLinkChip() {
        if (copiedTimer !== null) { window.clearTimeout(copiedTimer); copiedTimer = null; }
        if (linkChip) { linkChip.textContent = "Copy link"; }
      }

      function hide() {
        bar.hidden = true;
        picked = null;
        if (chip) { chip.removeAttribute("href"); }
        resetLinkChip();
      }

      function update() {
        timer = null;
        if (bar.contains(document.activeElement)) { return; }
        if (document.documentElement.classList.contains("agnes-presenting")) { hide(); return; }
        var next = read();
        if (!next) { hide(); return; }
        picked = next;
        if (chip) { chip.href = reviewUrl(next.review); }
        resetLinkChip();
        place(next.rect);
        if (afterPlace) { afterPlace(); }
      }

      function schedule() {
        if (timer !== null) { window.clearTimeout(timer); }
        timer = window.setTimeout(update, DELAY_MS);
      }

      if (linkChip) {
        linkChip.addEventListener("click", function () {
          var captured = picked ? picked.captured : null;
          var link = captured ? passageApi.linkSelector(captured.text, captured.start, captured.end, window.location.hash) : null;
          var url = link ? passageApi.linkFor(copyUrl, base, version, window.location.hash, link) : null;
          if (!url) { return; }
          function fallback() {
            hide();
            showManualCopy(url);
          }
          if (!navigator.clipboard || !navigator.clipboard.writeText) { window.setTimeout(fallback, 0); return; }
          navigator.clipboard.writeText(url).then(function () {
            linkChip.textContent = "Link copied";
            if (copiedTimer !== null) { window.clearTimeout(copiedTimer); }
            copiedTimer = window.setTimeout(resetLinkChip, 2000);
          }, fallback);
        });
      }
      if (similarChip) {
        var similarBox = el("div", "pubsimilar");
        similarBox.setAttribute("data-agnes-chrome", "");
        similarBox.setAttribute("role", "dialog");
        similarBox.setAttribute("aria-label", "Similar sections");
        similarBox.hidden = true;
        var similarHead = el("div", "pubsimilar-head");
        similarHead.appendChild(el("h2", null, "Similar sections"));
        var similarClose = el("button", "pubmenu-close", "×");
        similarClose.type = "button";
        similarClose.setAttribute("aria-label", "Close similar sections");
        similarHead.appendChild(similarClose);
        similarBox.appendChild(similarHead);
        var similarStatus = el("p", "pubsimilar-note", "");
        similarStatus.setAttribute("role", "status");
        similarStatus.setAttribute("aria-live", "polite");
        similarBox.appendChild(similarStatus);
        var similarBody = el("div", "pubsimilar-body");
        similarBox.appendChild(similarBody);
        (document.body || document.documentElement).appendChild(similarBox);
        var similarAsk = 0;
        var similarFrom = null;
        var SIMILAR_TEXTS = {
          other_version: "Similar sections are available for the current version only.",
          not_found: "This passage could not be matched to a section of the document. Try a different selection.",
          ambiguous: "This passage appears more than once in the document. Select a longer passage.",
          duplicate_heading: "Another section has the same heading, so this one cannot be compared.",
          too_short: "Select a longer passage to look for similar sections.",
          pending: "Similar sections aren't ready for this document yet. Try again in a few minutes.",
          model_changed: "Similar sections aren't ready for this document yet. Try again in a few minutes.",
          not_indexable: "This document has no text that can be compared.",
          deadline: "Looking for similar sections took too long. Try again.",
          not_configured: "Similar sections aren't available right now.",
          unavailable: "Similar sections aren't available right now."
        };
        var NOTHING_SIMILAR = "Nothing in other documents is similar enough.";

        var closeSimilar = function () {
          similarAsk += 1;
          similarBox.hidden = true;
          if (similarFrom && similarFrom.focus && !bar.hidden) { similarFrom.focus(); }
          similarFrom = null;
        };

        var clearSimilar = function () {
          while (similarBody.firstChild) { similarBody.removeChild(similarBody.firstChild); }
        };

        var placeSimilar = function (rect) {
          var vv = window.visualViewport;
          var width = vv ? vv.width : window.innerWidth;
          var height = vv ? vv.height : window.innerHeight;
          var offsetX = vv ? vv.offsetLeft : 0;
          var offsetY = vv ? vv.offsetTop : 0;
          similarBox.hidden = false;
          similarBox.style.maxWidth = Math.max(0, Math.min(352, width - 16)) + "px";
          similarBox.style.maxHeight = Math.max(0, Math.min(416, height - 16)) + "px";
          var boxWidth = similarBox.offsetWidth || 320;
          var boxHeight = similarBox.offsetHeight || 200;
          var minLeft = offsetX + 8;
          var minTop = offsetY + 8;
          var maxLeft = offsetX + width - boxWidth - 8;
          var maxTop = offsetY + height - boxHeight - 8;
          var top = rect.bottom + 8;
          if (top > maxTop) { top = rect.top - boxHeight - 8; }
          var left = Math.max(minLeft, Math.min(rect.left, maxLeft));
          top = Math.max(minTop, Math.min(top, maxTop));
          similarBox.style.left = left + "px";
          similarBox.style.top = top + "px";
        };

        var similarAnchor = null;
        var replaceSimilar = function () {
          if (similarBox.hidden) { return; }
          if (!bar.hidden) { similarAnchor = bar.getBoundingClientRect(); }
          if (similarAnchor) { placeSimilar(similarAnchor); }
        };
        afterPlace = replaceSimilar;
        window.addEventListener("resize", replaceSimilar);
        window.addEventListener("scroll", replaceSimilar, { passive: true });
        if (window.visualViewport) {
          window.visualViewport.addEventListener("resize", replaceSimilar);
          window.visualViewport.addEventListener("scroll", replaceSimilar);
        }

        var sourceLine = function (source) {
          if (!source) { return null; }
          var heading = String(source.heading || "");
          var leaf = heading ? heading.split(" > ").pop() : "";
          var text = leaf ? "Compared from the section “" + leaf + "”" : "Compared from the text before the first heading";
          if (source.spans) { text += ", where your selection starts"; }
          return el("p", "pubsimilar-note", text + ".");
        };

        var showSimilar = function (data) {
          clearSimilar();
          var status = data && typeof data.status === "string" ? data.status : "";
          if (status !== "ok") {
            similarStatus.textContent = SIMILAR_TEXTS[status] || "Similar sections could not be loaded. Try again.";
            return;
          }
          var source = sourceLine(data.source);
          if (source) { similarBody.appendChild(source); }
          var rows = Array.isArray(data.data) ? data.data : [];
          var list = el("ul", "pubsimilar-list");
          rows.slice(0, 5).forEach(function (row) {
            var url = typeof row.url === "string" ? row.url : "";
            if (!/^\/p\/[A-Za-z0-9_-]{1,128}(?:\/pages\/[A-Za-z0-9_-]{1,128})?$/.test(url)) { return; }
            var item = el("li", null);
            var link = el("a", "pubsimilar-title", String(row.title || "Untitled") +
              (row.page_title ? " · " + String(row.page_title) : ""));
            link.href = url;
            item.appendChild(link);
            var heading = String(row.heading || "");
            if (heading) { item.appendChild(el("p", "pubsimilar-heading", heading.split(" > ").pop())); }
            var snippet = String(row.snippet || "");
            if (snippet) { item.appendChild(el("p", "pubsimilar-snippet", snippet.length > 160 ? snippet.slice(0, 159) + "…" : snippet)); }
            list.appendChild(item);
          });
          var count = list.children.length;
          if (!count) {
            similarStatus.textContent = NOTHING_SIMILAR;
            return;
          }
          similarStatus.textContent = count === 1 ? "1 similar section found." : count + " similar sections found.";
          similarBody.appendChild(list);
        };

        var refusedText = function (status) {
          if (status === 404) { return "Similar sections aren't available right now."; }
          if (status === 429) { return "Too many requests. Try again in a minute."; }
          if (status === 403) { return "Reload the document to look for similar sections."; }
          return "Similar sections could not be loaded. Try again.";
        };

        similarChip.addEventListener("click", function () {
          if (!picked) { return; }
          var exact = picked.review.exact.slice(0, passageApi.LINK_EXACT).replace(/[\ud800-\udbff]$/, "");
          var rect = bar.getBoundingClientRect();
          similarAsk += 1;
          var ask = similarAsk;
          similarFrom = similarChip;
          clearSimilar();
          similarStatus.textContent = "Looking for similar sections…";
          similarAnchor = rect;
          placeSimilar(rect);
          similarClose.focus();
          var call;
          try {
            call = fetch("/p/" + encodeURIComponent(share) + "/similar", {
              method: "POST",
              credentials: "omit",
              cache: "no-store",
              headers: { "Authorization": "Bearer " + similarToken, "Content-Type": "application/json" },
              body: JSON.stringify({ quote: exact, revision: parseInt(version, 10) })
            });
          } catch (err) {
            call = Promise.reject(err);
          }
          call.then(function (response) {
            if (!response.ok) { throw response.status; }
            return response.json();
          }).then(function (data) {
            if (ask !== similarAsk) { return; }
            showSimilar(data);
            replaceSimilar();
          }, function (status) {
            if (ask !== similarAsk) { return; }
            clearSimilar();
            similarStatus.textContent = refusedText(typeof status === "number" ? status : 0);
            replaceSimilar();
          });
        });
        similarClose.addEventListener("click", closeSimilar);
        similarBox.addEventListener("mousedown", function (ev) {
          if (ev.target && ev.target.closest && ev.target.closest("a")) { return; }
          ev.preventDefault();
        });
        similarBox.addEventListener("keydown", function (ev) {
          if (ev.key !== "Escape") { return; }
          ev.preventDefault();
          ev.stopPropagation();
          closeSimilar();
        });
        document.addEventListener("keydown", function (ev) {
          if (ev.key === "Escape" && !similarBox.hidden) { closeSimilar(); }
        });
        document.addEventListener("click", function (ev) {
          if (similarBox.hidden) { return; }
          if (similarBox.contains(ev.target) || bar.contains(ev.target)) { return; }
          closeSimilar();
        });
      }
      Array.prototype.forEach.call(bar.children, function (action) {
        action.addEventListener("mousedown", function (ev) { ev.preventDefault(); });
        action.addEventListener("blur", schedule);
      });
      document.addEventListener("selectionchange", schedule);
      window.addEventListener("scroll", function () { if (!bar.hidden) { schedule(); } }, { passive: true });
      window.addEventListener("resize", function () { if (!bar.hidden) { schedule(); } });
      if (window.visualViewport) {
        window.visualViewport.addEventListener("resize", function () { if (!bar.hidden) { schedule(); } });
        window.visualViewport.addEventListener("scroll", function () { if (!bar.hidden) { schedule(); } });
      }
      document.addEventListener("keydown", function (ev) {
        if (bar.hidden) { return; }
        if (ev.key === "Escape") { hide(); return; }
        if (ev.key === "Tab" && !ev.shiftKey && (!document.activeElement || document.activeElement === document.body)) {
          ev.preventDefault();
          bar.firstChild.focus();
        }
      });
    })();
  }
})();
