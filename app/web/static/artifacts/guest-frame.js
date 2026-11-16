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
    }
  });

  function presenting() {
    return document.documentElement.classList.contains("agnes-presenting");
  }

  var was = presenting();
  new MutationObserver(function () {
    var now = presenting();
    if (was && !now) { window.parent.postMessage({ type: "guest-present-ended" }, "*"); }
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
