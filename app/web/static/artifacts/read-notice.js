/* The readership disclosure, for a document whose owner turned the reader
 * menu off.
 *
 * WHERE THIS RUNS. Like reader-menu.js: appended to the RESPONSE after the
 * last byte of the author's HTML, inside the document's sandboxed opaque
 * origin. It calls no API, reads no cookie, stores nothing, and builds its
 * one node with createElement/textContent -- nothing here parses markup.
 *
 * Colours use the var(--x, fallback) form (the raw-hex design guard) with the
 * dark values under 'prefers-color-scheme', the only theme signal available
 * inside somebody else's document. Class prefix 'pubnotice-'; the z-index
 * sits just under the reader menu's.
 */
(function () {
  "use strict";

  var CSS = `
.pubnotice {
  position: fixed;
  left: 1rem;
  bottom: 1rem;
  z-index: 2147483098;
  max-width: calc(100vw - 2rem);
  padding: .3rem .6rem;
  border: 1px solid var(--pubnotice-line, #d8e0ea);
  border-radius: 999px;
  background: var(--pubnotice-panel, #ffffff);
  color: var(--pubnotice-ink, #4a5a6e);
  font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, "Helvetica Neue", Arial, sans-serif;
  font-size: .72rem;
  line-height: 1.3;
  box-shadow: 0 2px 10px rgba(13, 22, 34, .14);
  cursor: pointer;
}
.pubnotice[hidden] { display: none; }
@media (prefers-color-scheme: dark) {
  .pubnotice {
    border-color: var(--pubnotice-line-dark, #2a3646);
    background: var(--pubnotice-panel-dark, #121a24);
    color: var(--pubnotice-ink-dark, #b8c4d2);
  }
}
`;

  var style = document.createElement("style");
  style.textContent = CSS;
  (document.head || document.documentElement).appendChild(style);

  var note = document.createElement("button");
  note.type = "button";
  note.className = "pubnotice";
  note.setAttribute("data-agnes-chrome", "");
  var script = document.currentScript;
  var named = !!script && script.getAttribute("data-signed-in") === "1";
  note.textContent = named
    ? "Reads, time and scroll depth are recorded under your name"
    : "Reads, time and scroll depth are recorded";
  note.title = named
    ? "Opening this document, time spent and scroll depth are recorded under your name for its owner. Click to hide this notice."
    : "Opening this document, time spent and scroll depth are recorded for its owner. Click to hide this notice.";
  note.addEventListener("click", function () { note.hidden = true; });

  function mount() { (document.body || document.documentElement).appendChild(note); }
  if (document.body) { mount(); } else { document.addEventListener("DOMContentLoaded", mount); }
})();
