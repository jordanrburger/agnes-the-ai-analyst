(function () {
  "use strict";

  var script = document.currentScript;
  if (!script) return;
  var share = script.getAttribute("data-share");
  var authored = script.getAttribute("data-authored-home") === "1";
  var home = authored || script.getAttribute("data-index-home") === "1";
  var pageReader = script.getAttribute("data-page-reader") === "1";
  var collectionScope = script.getAttribute("data-collection-scope") === "1";
  var origin = new URL(script.src).origin;
  var ancestors = String(script.getAttribute("data-collection-path") || "").split(",").filter(Boolean);
  var context = new URLSearchParams(script.getAttribute("data-collection-query") || "");
  var style = document.createElement("style");
  style.textContent = `
.pubcollection-return {
  position: relative;
  box-sizing: border-box;
  min-height: 44px;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: .75rem;
  padding: 0 1rem;
  background: var(--pubcollection-panel, #ffffff);
  color: var(--pubcollection-ink, #1a2a3d);
  border-bottom: 1px solid var(--pubcollection-line, #d8e0ea);
  font: 500 .8125rem/1.4 system-ui, sans-serif;
}
.pubcollection-return nav { min-width: 0; display: flex; flex-wrap: wrap; gap: .35rem; align-items: center; }
.pubcollection-return nav > * { overflow-wrap: anywhere; }
.pubcollection-return a { display: inline-flex; align-items: center; min-height: 44px; min-width: 44px; color: inherit; text-decoration: underline; text-underline-offset: .15em; }
.pubcollection-return a:focus-visible { outline: 3px solid var(--pubcollection-focus, #315bcc); outline-offset: 3px; }
.pubcollection-return [data-reader-menu-slot] { flex: 0 0 auto; }
html.agnes-presenting .pubcollection-return { display: none; }
@media (prefers-color-scheme: dark) {
  .pubcollection-return {
    background: var(--pubcollection-panel-dark, #121a24);
    color: var(--pubcollection-ink-dark, #e5ecf5);
    border-color: var(--pubcollection-line-dark, #4a5a6e);
  }
}
`;
  document.head.appendChild(style);

  function placeNavigation() {
    var navigation = document.querySelector(".pubcollection-return[data-agnes-chrome]");
    if (navigation && document.body && navigation !== document.body.firstElementChild) {
      document.body.insertBefore(navigation, document.body.firstChild);
    }
  }

  function enhance() {
    if ((!home && !pageReader && !collectionScope && !ancestors.length) || !share) return;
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
        ["collection", "collection_path", "collection_position", "collection_offset", "collection_limit", "collection_q"].forEach(function (key) {
          url.searchParams.delete(key);
        });
        context.forEach(function (value, key) { url.searchParams.set(key, value); });
        anchor.setAttribute("href", url.href);
        return;
      }
      var known = ancestors.indexOf(match[1]);
      if (known < 0 && !collectionScope && !ancestors.length) return;
      var viewHints = {};
      if (collectionScope && home && url.searchParams.get("collection") === share) {
        ["offset", "limit", "q"].forEach(function (key) {
          var value = url.searchParams.get("collection_" + key);
          if (value !== null) viewHints["collection_" + key] = value;
        });
      }
      ["collection", "collection_path", "collection_position", "collection_offset", "collection_limit", "collection_q"].forEach(function (key) {
        url.searchParams.delete(key);
      });
      var path = known >= 0 ? ancestors.slice(0, known) :
        (collectionScope ? ancestors.concat([share]) : ancestors.slice());
      if (path.length > 8) path = [share];
      if (!path.length) {
        anchor.setAttribute("href", url.href);
        return;
      }
      if (known < 0 && !collectionScope) {
        context.forEach(function (value, key) { url.searchParams.set(key, value); });
      }
      url.searchParams.set("collection", path[path.length - 1]);
      url.searchParams.set("collection_path", path.join(","));
      if (known >= 0) {
        anchor.setAttribute("href", url.href);
        return;
      }
      if (collectionScope && home) {
        Object.keys(viewHints).forEach(function (key) { url.searchParams.set(key, viewHints[key]); });
        url.searchParams.set("collection_position", String(Math.min(10000000, Math.max(0, Math.round(window.scrollY)))));
      }
      anchor.setAttribute("href", url.href);
    });
  }

  function restore() {
    if (!home || window.location.hash) return;
    var current = new URL(document.URL);
    if (current.searchParams.has("collection")) return;
    var positions = current.searchParams.getAll("collection_position");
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
