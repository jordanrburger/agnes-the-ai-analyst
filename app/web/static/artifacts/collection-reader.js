(function () {
  "use strict";

  var script = document.currentScript;
  if (!script) return;
  var share = script.getAttribute("data-share");
  var authored = script.getAttribute("data-authored-home") === "1";
  var origin = new URL(script.src).origin;
  var style = document.createElement("style");
  style.textContent = `
.pubcollection-return {
  position: fixed;
  bottom: max(1rem, env(safe-area-inset-bottom));
  left: 50%;
  transform: translateX(-50%);
  z-index: 2147483097;
  max-width: min(32rem, calc(100vw - 9rem));
  margin: 0;
  padding: 0;
  font: 500 .875rem/1.4 system-ui, sans-serif;
}
.pubcollection-return a {
  display: block;
  padding: .65rem .9rem;
  border: 1px solid var(--pubcollection-line, #d8e0ea);
  border-radius: var(--pubcollection-radius, .5rem);
  background: var(--pubcollection-panel, #ffffff);
  color: var(--pubcollection-ink, #1a2a3d);
  overflow-wrap: anywhere;
  max-height: 5.6rem;
  overflow: auto;
  text-decoration: underline;
  text-underline-offset: .15em;
}
.pubcollection-return a:focus-visible {
  outline: 3px solid var(--pubcollection-focus, #315bcc);
  outline-offset: 3px;
}
@media (prefers-color-scheme: dark) {
  .pubcollection-return a {
    background: var(--pubcollection-panel-dark, #121a24);
    color: var(--pubcollection-ink-dark, #e5ecf5);
    border-color: var(--pubcollection-line-dark, #4a5a6e);
  }
}
`;
  document.head.appendChild(style);

  function enhance() {
    if (!authored || !share) return;
    document.querySelectorAll("a[href]").forEach(function (anchor) {
      if (anchor.hasAttribute("download")) return;
      var url;
      try {
        url = new URL(anchor.getAttribute("href"), document.URL);
      } catch (_) {
        return;
      }
      if (url.origin !== origin || url.username || url.password) return;
      var match = /^\/p\/([A-Za-z0-9_-]{1,128})(?:\/v\/[1-9][0-9]{0,8})?$/.exec(url.pathname);
      if (!match || match[1] === share || url.searchParams.has("raw") || url.searchParams.has("download")) return;
      url.searchParams.set("collection", share);
      anchor.setAttribute("href", url.href);
    });
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", enhance, { once: true });
  } else {
    enhance();
  }
})();
