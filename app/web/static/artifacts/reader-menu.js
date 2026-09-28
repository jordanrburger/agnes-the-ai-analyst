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
 */
(function () {
  "use strict";

  var LABEL = "What can I do with this document?";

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
 * Every background is written 'var(--token, #hex)': the reader menu lands in a
 * document that has none of Agnes's design tokens (a self-contained
 * artifact, possibly with its own '--*' names), so a working fallback is
 * mandatory — and the fallback form is also what keeps the raw-hex design
 * guard satisfied. Dark values live under 'prefers-color-scheme', which is the
 * only theme signal available inside somebody else's document.
 *
 * Class prefix 'pubmenu-' and a z-index just under the 32-bit ceiling: the
 * document this is injected into is author-controlled and may itself stack
 * things high.
 */

.pubmenu-btn {
  position: fixed;
  right: 1rem;
  bottom: 1rem;
  z-index: 2147483100;
  width: 44px;
  height: 44px;
  padding: 0;
  border-radius: 50%;
  border: 1px solid var(--pubmenu-accent, #1442e0);
  background: var(--pubmenu-accent, #1442e0);
  color: var(--pubmenu-on-accent, #ffffff);
  cursor: pointer;
  font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
  font-size: 1.1rem;
  line-height: 1;
  font-weight: 600;
  display: flex;
  align-items: center;
  justify-content: center;
  box-shadow: 0 6px 22px rgba(13, 22, 34, .22);
}
.pubmenu-btn:hover { opacity: .9; }
.pubmenu-btn:focus-visible { outline: 2px solid var(--pubmenu-ink, #0d1622); outline-offset: 2px; }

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
  right: 1rem;
  bottom: 4.2rem;
  z-index: 2147483099;
  width: min(23rem, calc(100vw - 2rem));
  max-height: min(32rem, calc(100vh - 6rem));
  overflow: auto;
  border: 1px solid var(--pubmenu-line, #d8e0ea);
  border-radius: 10px;
  background: var(--pubmenu-panel, #ffffff);
  color: var(--pubmenu-ink, #0d1622);
  box-shadow: 0 10px 34px rgba(13, 22, 34, .22);
  font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, "Helvetica Neue", Arial, sans-serif;
  font-size: .82rem;
  line-height: 1.45;
  padding: .85rem .95rem 0;
}
.pubmenu[hidden] { display: none; }
.pubmenu h2 {
  margin: 0 0 .5rem;
  font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
  font-size: .74rem;
  font-weight: 600;
  letter-spacing: .06em;
  text-transform: uppercase;
  color: var(--pubmenu-muted, #697687);
}
.pubmenu-item { padding: .5rem 0; border-top: 1px solid var(--pubmenu-grid, #e6ecf3); }
.pubmenu-item:first-of-type { border-top: 0; }
.pubmenu-item a { color: var(--pubmenu-accent-ink, #1442e0); font-weight: 600; text-decoration: none; }
.pubmenu-item a:hover { text-decoration: underline; }
.pubmenu-item p { margin: .2rem 0 0; color: var(--pubmenu-ink-2, #38455a); }
.pubmenu-item code {
  font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
  font-size: .92em;
  background: var(--pubmenu-accent-soft, #e7ecfd);
  color: var(--pubmenu-accent-ink, #1442e0);
  padding: .05rem .25rem;
  border-radius: 4px;
}
.pubmenu-copy {
  font: inherit;
  font-weight: 600;
  cursor: pointer;
  margin-top: .35rem;
  padding: .25rem .55rem;
  border-radius: 6px;
  border: 1px solid var(--pubmenu-line, #d8e0ea);
  background: var(--pubmenu-paper, #f6f8fb);
  color: var(--pubmenu-ink, #0d1622);
}
.pubmenu-copy:hover { border-color: var(--pubmenu-accent, #1442e0); }
.pubmenu-url {
  display: block;
  width: 100%;
  margin-top: .35rem;
  padding: .3rem .4rem;
  border: 1px solid var(--pubmenu-line, #d8e0ea);
  border-radius: 6px;
  background: var(--pubmenu-paper, #f6f8fb);
  color: var(--pubmenu-ink-2, #38455a);
  font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
  font-size: .72rem;
  box-sizing: border-box;
}
.pubmenu-url[hidden] { display: none; }
.pubmenu-foot {
  margin: .2rem -.95rem 0;
  padding: .55rem .95rem;
  border-top: 1px solid var(--pubmenu-grid, #e6ecf3);
  background: var(--pubmenu-paper, #f6f8fb);
  color: var(--pubmenu-muted, #697687);
  font-size: .72rem;
  border-radius: 0 0 9px 9px;
}

@media (prefers-color-scheme: dark) {
  .pubmenu-btn {
    border-color: #7aa2ff;
    background: #7aa2ff;
    color: #0b1119;
    box-shadow: 0 6px 22px rgba(0, 0, 0, .55);
  }
  .pubmenu-btn:focus-visible { outline-color: #e7edf5; }
  .pubmenu {
    border-color: #22303f;
    background: #111a25;
    color: #e7edf5;
    box-shadow: 0 10px 34px rgba(0, 0, 0, .6);
  }
  .pubmenu h2 { color: #8e9cae; }
  .pubmenu-item { border-top-color: #141e2b; }
  .pubmenu-item a { color: #9dbaff; }
  .pubmenu-item p { color: #b3c0d1; }
  .pubmenu-item code { background: #16233d; color: #9dbaff; }
  .pubmenu-copy { border-color: #22303f; background: #0b1119; color: #e7edf5; }
  .pubmenu-copy:hover { border-color: #7aa2ff; }
  .pubmenu-url { border-color: #22303f; background: #0b1119; color: #b3c0d1; }
  .pubmenu-foot { border-top-color: #141e2b; background: #0b1119; color: #8e9cae; }
}
`;
  /* --- end menu.css --- */

  var script = document.currentScript;
  if (!script) { return; }
  var share = String(script.getAttribute("data-share") || "");
  var readershipOn = script.getAttribute("data-readership") === "1";
  var signedIn = script.getAttribute("data-signed-in") === "1";
  var viewAs = script.getAttribute("data-view-as") === "1";
  /* Offer commenting only to a reader the review page would let comment
     (Reader role with comments closed, a Final artifact and a read-only
     view-as session all may not). */
  var mayComment = script.getAttribute("data-may-comment") === "1";
  /* Fix round 2 (spec §3 Entry): 'off' drops the "Present" row below --
     the `#present` URL fragment still works, this is only the menu offer. */
  var presentationOff = script.getAttribute("data-presentation") === "off";
  var pubStatus = script.getAttribute("data-status") || "";
  var expiresAt = script.getAttribute("data-expires-at") || "";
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
  if (!share) { return; }

  /* "Valid until {date}" (status bars design 2026-09-25 §2): the ONE place
     an artifact's expiry date is always shown, regardless of the status
     bar's own warning/expired window -- the bar itself stays silent outside
     the last N days, so a reader who wants to know earlier looks here. */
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
     that is author-controlled to begin with. Nothing here parses markup. */
  function el(tag, cls, text) {
    var node = document.createElement(tag);
    if (cls) { node.className = cls; }
    if (text !== undefined && text !== null) { node.textContent = String(text); }
    return node;
  }

  var base = "/p/" + encodeURIComponent(share);
  var origin = window.location.origin;

  var style = document.createElement("style");
  style.textContent = CSS;
  (document.head || document.documentElement).appendChild(style);

  var btn = el("button", "pubmenu-btn", "?");
  btn.type = "button";
  btn.id = "pubmenu-btn";
  btn.setAttribute("aria-haspopup", "dialog");
  btn.setAttribute("aria-expanded", "false");
  btn.setAttribute("aria-controls", "pubmenu-panel");
  btn.setAttribute("aria-label", LABEL);
  btn.title = LABEL;
  /* Agnes-injected chrome, not the author's document — the presenter
     (present.js) excludes any node carrying this attribute when it builds
     its slide model, so the menu button/panel never become slide content. */
  btn.setAttribute("data-agnes-chrome", "");

  var panel = el("div", "pubmenu");
  panel.id = "pubmenu-panel";
  panel.setAttribute("role", "dialog");
  panel.setAttribute("aria-label", LABEL);
  panel.setAttribute("data-agnes-chrome", "");
  panel.hidden = true;
  panel.appendChild(el("h2", null, LABEL));

  /* One row: a heading line (link or plain text), a one-line how-to, and
     whatever extra node the row needs. */
  function item(headingNode, note, extra) {
    var row = el("div", "pubmenu-item");
    row.appendChild(headingNode);
    row.appendChild(el("p", null, note));
    if (extra) { row.appendChild(extra); }
    panel.appendChild(row);
  }

  function link(href, text) {
    var a = el("a", null, text);
    a.href = href;
    return a;
  }

  /* --- live data: freshness in the TRUSTED chrome (wave 2 §2.4, §2.5) ---
     The author's own script may render the numbers any way it likes; WHEN
     they were last refreshed, whether the last refresh failed and whether a
     result was truncated are reported here instead, in Agnes's own row, so a
     document cannot show fresh-looking figures over stale or partial data.
     Everything is read from `window.Agnes` (agnes-artifact.js, injected on
     the same document for signed-in readers) and nothing is fetched here. */
  var freshLine = el("p", null, "");
  var freshNote = el("p", null, "");
  var refreshBtn = el("button", "pubmenu-copy", "Refresh data");
  refreshBtn.type = "button";
  refreshBtn.hidden = true;
  var freshExtra = document.createElement("span");
  freshExtra.appendChild(freshNote);
  freshExtra.appendChild(refreshBtn);
  var freshRow = el("div", "pubmenu-item");
  freshRow.appendChild(el("strong", null, "Live data"));
  freshRow.appendChild(freshLine);
  freshRow.appendChild(freshExtra);
  freshRow.hidden = true;
  panel.appendChild(freshRow);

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

  function renderFreshness() {
    var info = state();
    if (info && info.disconnected) {
      /* The data token could not be renewed: nothing more will load. The
         status bar (always present, unlike this menu) carries the "reload"
         instruction; the menu only stops claiming the data is current. */
      freshRow.hidden = false;
      freshLine.textContent = "Live data disconnected";
      freshNote.textContent = "";
      refreshBtn.hidden = true;
      return;
    }
    if (!info || info.mode === "none") { freshRow.hidden = true; return; }
    freshRow.hidden = false;
    if (info.held) {
      /* Per-reader data is held for this version (security check pending or
         flagged, or its author not approved) — say why, offer nothing. */
      freshLine.textContent = "Live data is not shown yet";
      freshNote.textContent = info.held.message || "Live data is held for this version.";
      refreshBtn.hidden = true;
      return;
    }
    freshLine.textContent = "Data as of " + ago(info.stale_seconds) +
      (info.refreshed_at ? " (" + info.refreshed_at + ")" : "") +
      (info.mode === "viewer" ? " — computed for you" : "");
    var notes = [];
    if (info.last_error) { notes.push("Last refresh reported: " + info.last_error); }
    if (info.truncated) { notes.push("A result hit its row limit and is truncated."); }
    if (!info.can_refresh && info.next_allowed_at) {
      notes.push("The author set a refresh interval; next refresh allowed at " + info.next_allowed_at + ".");
    }
    freshNote.textContent = notes.join(" ");
    refreshBtn.hidden = !info.can_refresh;
  }

  refreshBtn.addEventListener("click", function () {
    if (!window.Agnes || typeof window.Agnes.refresh !== "function") { return; }
    refreshBtn.disabled = true;
    refreshBtn.textContent = "Refreshing...";
    window.Agnes.refresh().then(function () {
      refreshBtn.textContent = "Refresh data";
      refreshBtn.disabled = false;
      renderFreshness();
    }, function () {
      /* Say so rather than reporting a refresh that did not happen. */
      refreshBtn.textContent = "Refresh failed";
      refreshBtn.disabled = false;
      renderFreshness();
    });
  });

  /* The helper's tag is appended AFTER this one, so `window.Agnes` does not
     exist yet; its first manifest arrives as this event. */
  document.addEventListener("agnes:data", renderFreshness);
  document.addEventListener("agnes:data-disconnected", renderFreshness);

  if (mayComment) {
    item(
      link(base + "/review", "Comment on this document"),
      "Select a passage and write a note, or leave a comment on the whole " +
        "document."
    );
  }
  item(
    link(base + "/versions?format=html", "Versions and history"),
    "Every version this artifact has had, who submitted it and what changed."
  );
  item(
    el("strong", null, "Suggest changes"),
    "Leave a document comment — your assistant can send one with " +
      "`agnes artifact comment --file`. The author folds it into a new version."
  );
  item(
    link(base + "/export/markdown", "Read as Markdown"),
    "Downloads the document as a plain Markdown file, for reading somewhere " +
      "else or for reuse."
  );

  /* Presentation mode (design spec §3): present.js listens for this event
     rather than a link, since entering fills the window in place — there is
     nothing to navigate to. Omitted entirely when the artifact's
     presentation setting is 'off' -- the `#present` fragment still enters,
     this is only the menu's own offer. */
  if (!presentationOff) {
    var presentBtn = el("button", null, "Present");
    presentBtn.type = "button";
    presentBtn.addEventListener("click", function () {
      setOpen(false);
      document.dispatchEvent(new CustomEvent("agnes:present"));
    });
    item(
      presentBtn,
      "Shows this document as slides. Mark slides explicitly with a " +
        "`slide` class, or let Agnes split on headings or horizontal rules."
    );
  }

  var copy = el("button", "pubmenu-copy", "Copy link");
  copy.type = "button";
  var field = document.createElement("input");
  field.className = "pubmenu-url";
  field.readOnly = true;
  field.hidden = true;
  field.setAttribute("aria-label", "Link to this document");
  field.value = window.location.origin + base;
  var share_extra = document.createElement("span");
  share_extra.appendChild(copy);
  share_extra.appendChild(field);
  item(
    el("strong", null, "Share with an AI assistant"),
    "Paste this link to your assistant; it reads /context (" + origin +
      "/context) to learn how to read it and leave comments, or start " +
      "from /llms.txt (" + origin + "/llms.txt) for a plain-language " +
      "orientation.",
    share_extra
  );
  var aboutNote = "One web address for a document, governed by the Agnes account you " +
      "already have.";
  if (readershipOn) {
    aboutNote += " Reads are recorded.";
  }
  if (pubStatus === "final" && expiresAt) {
    var expiryDate = formatExpiryDate(expiresAt);
    if (expiryDate) {
      aboutNote += " Valid until " + expiryDate + ".";
    }
  }
  item(
    link("/llms.txt", "About artifacts"),
    aboutNote
  );

  /* This host keeps its own sign-in, apart from the main site's. Say so, and
     offer the way out: without it a browser that was ever signed in here
     (or signed in while an admin was viewing as someone) cannot read a
     public link as an anonymous visitor again. */
  if (signedIn) {
    if (askUrl) {
      // Same-tab on purpose, like Discuss below: a tab opened from this
      // sandboxed document inherits the sandbox (origin null) and the
      // companion page would load nothing.
      var askLink = link(askUrl, "Ask Agnes");
      item(
        askLink,
        "Ask questions about this document, side by side with it. Answers " +
          "are grounded in what you are reading."
      );
    }
    if (discussUrl) {
      // Deliberately no target="_blank": a new tab opened from this
      // sandboxed artifact document (CSP `sandbox allow-scripts
      // allow-popups` without `allow-popups-to-escape-sandbox`) inherits
      // the sandbox — origin null — and the Agnes chat it points at loads
      // nothing. Same-tab navigation gives the new document its own
      // headers, so it navigates the top-level document instead.
      var discussLink = link(discussUrl, "Discuss in Agnes");
      item(
        discussLink,
        "Opens this document in an Agnes chat, so you can ask about it or " +
          "have Agnes act on it."
      );
    }
    item(
      link("/_signout?next=" + encodeURIComponent(base), "Sign out of the reader host"),
      viewAs
        ? "You are reading as the person an admin is viewing as, read-only. " +
          "Signing out here ends this reader session only."
        : "You are signed in on this reader host. Signing out ends this " +
          "reader session only, not your Agnes session."
    );
  }

  var foot = el("p", "pubmenu-foot", "Hidden by the owner? Toggle the reader menu in the artifact's settings.");
  panel.appendChild(foot);

  var root = document.body || document.documentElement;
  root.appendChild(panel);
  root.appendChild(btn);

  function setOpen(open) {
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
  document.addEventListener("keydown", function (ev) {
    if (ev.key === "Escape" && !panel.hidden) { setOpen(false); btn.focus(); }
  });
  document.addEventListener("click", function (ev) {
    if (panel.hidden) { return; }
    if (panel.contains(ev.target) || btn.contains(ev.target)) { return; }
    setOpen(false);
  });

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
})();
