(function () {
  "use strict";

  var script = document.currentScript;
  if (!script || window.parent === window) { return; }
  var ORIGIN = String(script.getAttribute("data-origin") || "");
  var READER = String(script.getAttribute("data-reader") || "");
  if (!ORIGIN || !READER) { return; }

  var PATH = /^\/p\/([A-Za-z0-9_-]{1,128})(?:\/pages\/([A-Za-z0-9_-]{1,128}))?(?:\/v\/([1-9][0-9]{0,5}))?\/?$/;
  var ANCHOR = /^(?:rv-thread-[A-Za-z0-9_-]{1,128}|present(?:=[1-9][0-9]{0,4})?|[A-Za-z][A-Za-z0-9_-]{0,127})$/;
  var REQUEST = /^[A-Za-z0-9_-]{1,64}$/;
  var SECTION = /^[A-Za-z0-9_.:%-]{1,200}$/;
  var KEYS = ["ArrowRight", "ArrowLeft", " ", "PageDown", "PageUp", "Home", "End"];
  var HINT_MS = 1000;
  var REFRESH_MS = 5000;
  var SYNC_MS = 1000;
  var NAVIGATE_MS = 1000;
  var MAX_SLIDES = 10000;
  var MAX_PATH = 2048;

  function attempt(work) {
    try { return work(); } catch (err) { return undefined; }
  }

  function post(message) {
    attempt(function () { window.parent.postMessage(message, ORIGIN); });
  }

  var hintAt = {};
  var hintTimer = {};
  function hint(type) {
    var now = Date.now();
    var last = hintAt[type] || 0;
    if (now - last >= HINT_MS) {
      hintAt[type] = now;
      post({ type: type });
      return;
    }
    if (hintTimer[type]) { return; }
    hintTimer[type] = window.setTimeout(function () {
      hintTimer[type] = null;
      hintAt[type] = Date.now();
      post({ type: type });
    }, HINT_MS - (now - last));
  }

  var data = window.Agnes;
  if (data && typeof data.onData === "function") {
    attempt(function () { data.onData(function () { hint("pub-data"); }); });
  }
  document.addEventListener("agnes:data-progress", function () { hint("pub-data-progress"); });
  document.addEventListener("agnes:data-disconnected", function () { hint("pub-data-disconnected"); });

  var refreshAt = 0;
  function refresh() {
    var now = Date.now();
    var api = window.Agnes;
    if (now - refreshAt < REFRESH_MS || !api || typeof api.refresh !== "function") { return; }
    refreshAt = now;
    attempt(function () {
      var running = api.refresh();
      if (running && typeof running.then === "function") { running.then(null, function () { return null; }); }
    });
  }

  var syncAt = 0;
  function sync() {
    var now = Date.now();
    if (now - syncAt < SYNC_MS) { return; }
    syncAt = now;
    attempt(function () { document.dispatchEvent(new CustomEvent("agnes:data-sync")); });
  }

  function reveal(anchor) {
    if (typeof anchor !== "string" || !SECTION.test(anchor)) { return; }
    var decoded = attempt(function () { return decodeURIComponent(anchor); }) || anchor;
    var target = document.getElementById(decoded) || document.getElementById(anchor) ||
      document.getElementsByName(decoded)[0] || null;
    if (target && typeof target.scrollIntoView === "function") {
      attempt(function () { target.scrollIntoView({ block: "start" }); });
    }
  }

  function presenting() {
    return document.documentElement.classList.contains("agnes-presenting");
  }

  function presenter() {
    var api = window.AgnesPresent;
    return api && typeof api === "object" ? api : null;
  }

  function slideNumber(value) {
    return typeof value === "number" && Math.floor(value) === value && value >= 1 && value <= MAX_SLIDES ? value : 0;
  }

  function state(request) {
    var message = { type: "pub-present-state", active: presenting() };
    var api = presenter();
    var now = message.active && api && typeof api.state === "function" ? attempt(function () { return api.state(); }) : null;
    if (now && typeof now === "object") {
      var slide = slideNumber(now.slide);
      var total = slideNumber(now.total);
      if (slide && total && slide <= total) {
        message.slide = slide;
        message.total = total;
      }
    }
    if (request) { message.req = request; }
    return message;
  }

  var reported = JSON.stringify(state(""));
  function report() {
    var message = state("");
    var key = JSON.stringify(message);
    if (key === reported) { return; }
    reported = key;
    post(message);
  }

  function reportSoon() {
    window.setTimeout(report, 0);
  }

  function answer(request) {
    reported = JSON.stringify(state(""));
    post(state(request));
  }

  function present(message) {
    var request = typeof message.req === "string" && REQUEST.test(message.req) ? message.req : "";
    if (!request) { return; }
    if (message.auto === true) {
      var api = presenter();
      var hides = api && typeof api.hidesOwnSlides === "function" ? attempt(function () { return api.hidesOwnSlides(); }) : true;
      if (hides !== false) {
        post({ type: "pub-present-state", active: false, req: request });
        return;
      }
    }
    var detail = {};
    var slide = slideNumber(message.slide);
    if (slide) { detail.slide = slide; }
    if (message.full === true) { detail.full = true; }
    attempt(function () { document.dispatchEvent(new CustomEvent("agnes:present", { detail: detail })); });
    answer(request);
  }

  function keyTarget() {
    var focused = document.activeElement;
    return focused && focused !== document.body && document.documentElement.contains(focused) ? focused : document;
  }

  function press(name) {
    if (!presenting()) { return; }
    var target = keyTarget();
    attempt(function () {
      target.dispatchEvent(new KeyboardEvent("keydown", { key: name, bubbles: true, cancelable: true }));
    });
    reportSoon();
  }

  function stop() {
    if (presenting()) { press("Escape"); }
    window.setTimeout(function () {
      reported = JSON.stringify(state(""));
      post(state(""));
    }, 0);
  }

  new MutationObserver(report).observe(document.documentElement, { attributes: true, attributeFilter: ["class"] });
  document.addEventListener("keydown", function () { if (presenting()) { reportSoon(); } });
  document.addEventListener("click", function () { if (presenting()) { reportSoon(); } });

  window.addEventListener("message", function (event) {
    if (event.source !== window.parent || event.origin !== ORIGIN) { return; }
    var message = event.data;
    if (!message || typeof message !== "object" || typeof message.type !== "string") { return; }
    if (message.type === "pub-data-refresh") { refresh(); }
    else if (message.type === "pub-data-sync") { sync(); }
    else if (message.type === "pub-data-screen") { attempt(function () { document.dispatchEvent(new CustomEvent("agnes:data-screen")); }); }
    else if (message.type === "pub-present") { present(message); }
    else if (message.type === "pub-present-stop") { stop(); }
    else if (message.type === "pub-present-screen") {
      var full = message.full === true;
      attempt(function () { document.dispatchEvent(new CustomEvent("agnes:present-screen", { detail: { full: full } })); });
    }
    else if (message.type === "pub-nav-ready") { navigationReady = true; announce(true); }
    else if (message.type === "pub-anchor") { reveal(message.anchor); }
    else if (message.type === "pub-top") { attempt(function () { window.scrollTo(0, 0); }); }
    else if (message.type === "pub-present-key" && KEYS.indexOf(message.key) !== -1) { press(message.key); }
  });

  function linkOf(node) {
    while (node && node !== document) {
      var name = node.nodeType === 1 ? String(node.nodeName).toLowerCase() : "";
      if ((name === "a" || name === "area") && node.hasAttribute("href")) { return node; }
      node = node.parentNode;
    }
    return null;
  }

  function linkUrl(link) {
    if (link.hasAttribute("download")) { return null; }
    var raw = String(link.getAttribute("href") || "");
    if (!raw || raw.charAt(0) === "#") { return null; }
    var url = attempt(function () { return new URL(raw, document.baseURI); });
    return url && (url.origin === READER || url.origin === ORIGIN) ? url : null;
  }

  function appPath(link, url) {
    if (url.origin !== ORIGIN || authorTarget(link) || url.username || url.password) { return null; }
    var path = url.pathname + url.search + url.hash;
    if (path.length > MAX_PATH || path.charAt(0) !== "/" || path.charAt(1) === "/" || path.charAt(1) === "\\") { return null; }
    if (/[\u0000-\u001f\u007f]/.test(path)) { return null; }
    return { type: "pub-app-link", path: path };
  }

  function authorTarget(link) {
    var target = String(link.getAttribute("target") || "");
    return target !== "" && target !== "_self" ? target : "";
  }

  function destination(link, url) {
    if (authorTarget(link) || url.username || url.password || url.search) { return null; }
    var match = PATH.exec(url.pathname);
    if (!match) { return null; }
    var anchor = url.hash ? url.hash.slice(1) : "";
    if (anchor && !ANCHOR.test(anchor)) { return null; }
    var request = { type: "pub-navigate", share: match[1] };
    if (match[2]) {
      request.page = match[2];
      if (match[3]) { request.page_version = Number(match[3]); }
    } else if (match[3]) {
      request.version = Number(match[3]);
    }
    if (anchor) { request.anchor = anchor; }
    return request;
  }

  function outOfFrame(link) {
    if (authorTarget(link) === "_blank") { return; }
    link.setAttribute("target", "_blank");
    link.setAttribute("rel", "noopener noreferrer");
  }

  var navigationReady = false;
  var navigatedAt = 0;
  var navigatedTo = "";
  window.addEventListener("click", function (event) {
    if (!navigationReady || !event.isTrusted || event.defaultPrevented || event.button !== 0) { return; }
    if (event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) { return; }
    var link = linkOf(event.target);
    var url = link ? linkUrl(link) : null;
    if (!url) { return; }
    var request = url.origin === READER ? destination(link, url) : null;
    if (!request) { request = appPath(link, url); }
    if (!request) {
      outOfFrame(link);
      return;
    }
    event.preventDefault();
    var now = Date.now();
    var key = JSON.stringify(request);
    if (key === navigatedTo && now - navigatedAt < NAVIGATE_MS) { return; }
    navigatedAt = now;
    navigatedTo = key;
    post(request);
  }, true);

  function designFallback() {
    var flag = attempt(function () {
      return window.getComputedStyle(document.documentElement).getPropertyValue("--agnes-design-fallback");
    });
    if (flag && String(flag).trim()) { post({ type: "pub-design-fallback" }); }
  }
  if (document.readyState === "complete") { window.setTimeout(designFallback, 0); }
  else { window.addEventListener("load", function () { window.setTimeout(designFallback, 0); }); }

  function announce(ready) {
    var message = {
      type: "pub-bridge",
      data: !!(window.Agnes && typeof window.Agnes.refresh === "function"),
      present: !!presenter()
    };
    if (ready) { message.ready = true; }
    post(message);
  }
  announce(false);
})();
