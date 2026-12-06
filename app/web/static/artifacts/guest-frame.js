(function () {
  "use strict";
  if (window.parent === window) { return; }
  var match = /^\/p\/([^/]+)/.exec(window.location.pathname);
  var share = match ? match[1] : "";

  window.addEventListener("message", function (event) {
    if (event.source !== window.parent) { return; }
    var data = event.data;
    if (data && data.type === "guest-present") {
      document.dispatchEvent(new CustomEvent("agnes:present", { detail: {} }));
    } else if (data && data.type === "guest-present-stop" && presenting()) {
      document.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true }));
    } else if (data && data.type === "guest-config" && event.origin === hostOrigin) {
      mayLink = data.link === true;
      if (!mayLink) { hideChip(); }
    }
  });

  var hostOrigin = window.location.protocol + "//" + window.location.host;
  var mayLink = false;
  var chip = null;
  var chipStyle = null;

  function ensureChipStyle() {
    if (chipStyle) { return; }
    chipStyle = document.createElement("style");
    chipStyle.textContent = ":root{--pub-ink:18,20,42;--pub-paper:255,255,255;--pub-shade:0,0,0;" +
      "--pub-radius:999px}" +
      "[data-guest-chip]:focus-visible{outline:2px solid rgb(var(--pub-ink))!important;" +
      "outline-offset:2px!important}";
    (document.head || document.documentElement).appendChild(chipStyle);
  }
  var selectionTimer = null;

  function hideChip() {
    if (chip && chip.parentNode) { chip.parentNode.removeChild(chip); }
    chip = null;
  }

  function passageFragment() {
    var api = window.AgnesPassage;
    if (!api || typeof api.capture !== "function" || typeof api.withPassage !== "function") { return ""; }
    var captured = api.capture(window.getSelection());
    if (!captured) { return ""; }
    var spec = api.linkSelector(captured.text, captured.start, captured.end, window.location.hash);
    return spec ? api.withPassage(window.location.hash, spec) || "" : "";
  }

  function showChip() {
    hideChip();
    if (!mayLink || presenting()) { return; }
    var selection = window.getSelection();
    if (!selection || selection.isCollapsed || selection.rangeCount === 0) { return; }
    var rect = selection.getRangeAt(0).getBoundingClientRect();
    if (!rect || (!rect.width && !rect.height)) { return; }
    var fragment = passageFragment();
    if (!fragment) { return; }
    ensureChipStyle();
    var button = document.createElement("button");
    button.type = "button";
    button.textContent = "Copy link";
    button.setAttribute("aria-label", "Copy a link to the selected text");
    button.setAttribute("data-guest-chip", "");
    button.setAttribute("data-agnes-chrome", "");
    button.style.cssText =
      "all:initial;position:absolute;z-index:2147483647;box-sizing:border-box;padding:6px 12px;" +
      "border-radius:var(--pub-radius);background:rgb(var(--pub-ink));color:rgb(var(--pub-paper));" +
      "font:600 13px/1.2 system-ui,-apple-system,'Segoe UI',sans-serif;cursor:pointer;" +
      "box-shadow:0 4px 14px rgba(var(--pub-shade),.18);";
    var above = rect.top - 40;
    button.style.top = ((above > 4 ? above : rect.bottom + 8) + window.scrollY) + "px";
    button.style.left = Math.max(8, Math.min(rect.right + window.scrollX - 40,
      window.scrollX + document.documentElement.clientWidth - 110)) + "px";
    button.addEventListener("mousedown", function (event) { event.preventDefault(); });
    button.addEventListener("click", function (event) {
      event.preventDefault();
      event.stopPropagation();
      hideChip();
      window.parent.postMessage({ type: "guest-passage-link", fragment: fragment }, "*");
    });
    document.documentElement.appendChild(button);
    chip = button;
  }

  document.addEventListener("mouseup", function (event) {
    if (event.target && event.target.closest && event.target.closest("[data-guest-chip]")) { return; }
    window.setTimeout(showChip, 0);
  });
  document.addEventListener("keyup", function (event) {
    if (event.shiftKey) { showChip(); }
  });
  document.addEventListener("keydown", function (event) {
    if (event.key === "Escape") { hideChip(); }
  });
  document.addEventListener("selectionchange", function () {
    if (selectionTimer !== null) { window.clearTimeout(selectionTimer); }
    selectionTimer = window.setTimeout(function () {
      selectionTimer = null;
      var selection = window.getSelection();
      if (!selection || selection.isCollapsed) { hideChip(); }
    }, 350);
  });

  function presenting() {
    return document.documentElement.classList.contains("agnes-presenting");
  }

  var was = presenting();
  window.parent.postMessage({ type: "guest-ready" }, "*");
  new MutationObserver(function () {
    var now = presenting();
    if (was && !now) { window.parent.postMessage({ type: "guest-present-ended" }, "*"); }
    if (now) { hideChip(); }
    was = now;
  }).observe(document.documentElement, { attributes: true, attributeFilter: ["class"] });

  document.addEventListener("click", function (event) {
    if (!share || event.defaultPrevented || event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey) { return; }
    var link = event.target.closest && event.target.closest("a[href]");
    if (!link || (link.target && link.target !== "_self")) { return; }
    var url;
    try { url = new URL(link.getAttribute("href"), window.location.href); } catch (e) { return; }
    if (url.origin !== window.location.origin) { return; }
    var prefix = "/p/" + share;
    var path = url.pathname.replace(/\/+$/, "");
    if (path !== prefix && path.indexOf(prefix + "/pages/") !== 0 && path.indexOf(prefix + "/v/") !== 0) { return; }
    if (path.indexOf("/guest/frame") !== -1 || path.indexOf("/raw") !== -1) { return; }
    event.preventDefault();
    window.parent.postMessage({ type: "guest-open", path: path + url.search }, "*");
  });
})();
