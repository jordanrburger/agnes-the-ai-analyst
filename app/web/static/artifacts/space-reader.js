(function () {
  "use strict";

  var script = document.currentScript;
  if (!script) return;
  var share = script.getAttribute("data-share");
  var authored = script.getAttribute("data-authored-home") === "1";
  var home = authored || script.getAttribute("data-index-home") === "1";
  var pageReader = script.getAttribute("data-page-reader") === "1";
  var spaceScope = script.getAttribute("data-space-scope") === "1";
  var origin = new URL(script.src).origin;
  var ancestors = String(script.getAttribute("data-space-path") || "").split(",").filter(Boolean);
  var context = new URLSearchParams(script.getAttribute("data-space-query") || "");
  var style = document.createElement("style");
  style.textContent = `
.pubspace-return {
  position: relative;
  box-sizing: border-box;
  min-height: 44px;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: .75rem;
  padding: 0 1rem;
  background: var(--pubspace-panel, #ffffff);
  color: var(--pubspace-ink, #1a2a3d);
  border-bottom: 1px solid var(--pubspace-line, #d8e0ea);
  font: 500 .8125rem/1.4 system-ui, sans-serif;
}
.pubspace-return nav { min-width: 0; display: flex; flex-wrap: wrap; gap: .35rem; align-items: center; }
.pubspace-return nav > * { overflow-wrap: anywhere; }
.pubspace-return a { display: inline-flex; align-items: center; min-height: 44px; min-width: 44px; color: inherit; text-decoration: underline; text-underline-offset: .15em; }
.pubspace-return a:focus-visible { outline: 3px solid var(--pubspace-focus, #315bcc); outline-offset: 3px; }
.pubspace-return [data-reader-menu-slot] { flex: 0 0 auto; }
html.agnes-presenting .pubspace-return { display: none; }
@media (prefers-color-scheme: dark) {
  .pubspace-return {
    background: var(--pubspace-panel-dark, #121a24);
    color: var(--pubspace-ink-dark, #e5ecf5);
    border-color: var(--pubspace-line-dark, #4a5a6e);
  }
}
`;
  document.head.appendChild(style);

  function placeNavigation() {
    var navigation = document.querySelector(".pubspace-return[data-agnes-chrome]");
    if (navigation && document.body && navigation !== document.body.firstElementChild) {
      document.body.insertBefore(navigation, document.body.firstChild);
    }
  }

  function enhance() {
    if ((!home && !pageReader && !spaceScope && !ancestors.length) || !share) return;
    document.querySelectorAll("a[href]").forEach(function (anchor) {
      if (anchor.hasAttribute("download") || anchor.closest("[data-agnes-chrome]")) return;
      var url;
      try {
        url = new URL(anchor.getAttribute("href"), document.URL);
      } catch (_) {
        return;
      }
      if (url.origin !== origin || url.username || url.password) return;
      var match = /^\/p\/([A-Za-z0-9_-]{1,128})(?:\/pages\/[A-Za-z0-9_-]{1,128})?(?:\/v\/[1-9][0-9]{0,8})?$/.exec(url.pathname);
      if (!match || url.searchParams.has("raw") || url.searchParams.has("download")) return;
      if (match[1] === share) {
        ["space", "space_path", "space_position", "space_offset", "space_limit", "space_q"].forEach(function (key) {
          url.searchParams.delete(key);
        });
        context.forEach(function (value, key) { url.searchParams.set(key, value); });
        anchor.setAttribute("href", url.href);
        return;
      }
      var known = ancestors.indexOf(match[1]);
      if (known < 0 && !spaceScope && !ancestors.length) return;
      var viewHints = {};
      if (spaceScope && home && url.searchParams.get("space") === share) {
        ["offset", "limit", "q"].forEach(function (key) {
          var value = url.searchParams.get("space_" + key);
          if (value !== null) viewHints["space_" + key] = value;
        });
      }
      ["space", "space_path", "space_position", "space_offset", "space_limit", "space_q"].forEach(function (key) {
        url.searchParams.delete(key);
      });
      var path = known >= 0 ? ancestors.slice(0, known) :
        (spaceScope ? ancestors.concat([share]) : ancestors.slice());
      if (path.length > 8) path = [share];
      if (!path.length) {
        anchor.setAttribute("href", url.href);
        return;
      }
      if (known < 0 && !spaceScope) {
        context.forEach(function (value, key) { url.searchParams.set(key, value); });
      }
      url.searchParams.set("space", path[path.length - 1]);
      url.searchParams.set("space_path", path.join(","));
      if (known >= 0) {
        anchor.setAttribute("href", url.href);
        return;
      }
      if (spaceScope && home) {
        Object.keys(viewHints).forEach(function (key) { url.searchParams.set(key, viewHints[key]); });
        url.searchParams.set("space_position", String(Math.min(10000000, Math.max(0, Math.round(window.scrollY)))));
      }
      anchor.setAttribute("href", url.href);
    });
  }

  function restore() {
    if (!home || window.location.hash) return;
    var current = new URL(document.URL);
    if (current.searchParams.has("space")) return;
    var positions = current.searchParams.getAll("space_position");
    if (positions.length !== 1 || !/^[0-9]{1,8}$/.test(positions[0])) return;
    var position = Number(positions[0]);
    if (position > 10000000) return;
    window.requestAnimationFrame(function () { window.scrollTo(0, position); });
  }

  var scheduled = false;
  window.addEventListener("scroll", function () {
    if (!home || scheduled) return;
    scheduled = true;
    window.requestAnimationFrame(function () {
      enhance();
      scheduled = false;
    });
  }, { passive: true });
  ["pointerdown", "contextmenu", "focusin", "keydown"].forEach(function (event) {
    document.addEventListener(event, enhance, { passive: true });
  });
  if (document.readyState === "complete") restore();
  else window.addEventListener("load", restore, { once: true });

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", function () {
      placeNavigation();
      enhance();
    }, { once: true });
  } else {
    placeNavigation();
    enhance();
  }
})();
