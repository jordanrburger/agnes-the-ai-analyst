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
  var FIT_SCAN_MAX = 6000;
  var FIT_MAX_HEIGHT = 200000;
  var VIEWPORT_UNIT = /(^|[^a-z0-9_-])-?[0-9.]+(d|s|l)?vh\b/i;
  var LAYOUT_PROPS = ["height", "min-height", "max-height", "block-size", "min-block-size", "max-block-size",
    "top", "bottom", "inset", "inset-block", "inset-block-start", "inset-block-end", "flex-basis",
    "grid-template-rows", "grid-auto-rows"];
  var fitAsked = false;
  var fitUnsafe = "";
  var fitView = null;
  var fitSent = "";
  var fitFrame = 0;
  var fitScanTimer = null;
  var nativeScrollTo = window.scrollTo;
  var nativeScrollBy = window.scrollBy;
  var nativeIntoView = Element.prototype.scrollIntoView;

  function agnesOwned(node) {
    var el = node;
    while (el && el.nodeType === 1) {
      if (el.hasAttribute("data-agnes-chrome")) { return true; }
      var id = String(el.id || "");
      var cls = typeof el.className === "string" ? el.className : "";
      if (/^(agnes|pub-|rv-)/.test(id) || /(^|\s)(agnes|pub-|rv-)/.test(cls)) { return true; }
      el = el.parentElement;
    }
    return false;
  }

  function viewportBound(style) {
    for (var i = 0; i < LAYOUT_PROPS.length; i++) {
      if (VIEWPORT_UNIT.test(String(style.getPropertyValue(LAYOUT_PROPS[i]) || ""))) { return true; }
    }
    return false;
  }

  function rulesUseViewport(rules) {
    for (var i = 0; i < rules.length; i++) {
      var rule = rules[i];
      if (rule.cssRules && rule.cssRules.length && rulesUseViewport(rule.cssRules)) { return true; }
      if (!rule.style) { continue; }
      if (/agnes|pub-|rv-/i.test(String(rule.selectorText || ""))) { continue; }
      if (viewportBound(rule.style)) { return true; }
    }
    return false;
  }

  function usesViewport() {
    var sheets = document.styleSheets;
    for (var i = 0; i < sheets.length; i++) {
      var owner = sheets[i].ownerNode;
      if (owner && owner.nodeType === 1 && owner.hasAttribute("data-agnes-chrome")) { continue; }
      var rules = attempt(function () { return sheets[i].cssRules; });
      if (rules && rulesUseViewport(rules)) { return true; }
    }
    var styled = document.querySelectorAll("[style]");
    for (var j = 0; j < styled.length; j++) {
      if (!agnesOwned(styled[j]) && viewportBound(styled[j].style)) { return true; }
    }
    return false;
  }

  function pinnedKind() {
    var all = document.body ? document.body.getElementsByTagName("*") : [];
    var count = Math.min(all.length, FIT_SCAN_MAX);
    for (var i = 0; i < count; i++) {
      var position = attempt(function () { return window.getComputedStyle(all[i]).position; });
      if ((position === "fixed" || position === "sticky") && !agnesOwned(all[i])) { return position; }
    }
    return "";
  }

  function scanFit() {
    if (fitUnsafe) { return; }
    if (usesViewport()) { fitUnsafe = "viewport"; return; }
    fitUnsafe = pinnedKind();
  }

  function px(value) {
    var n = parseFloat(value);
    return isFinite(n) ? n : 0;
  }

  function lowestEdge(parent, depth) {
    var bottom = 0;
    for (var i = 0; i < parent.children.length; i++) {
      var el = parent.children[i];
      var style = window.getComputedStyle(el);
      if (style.display === "none" || style.position === "fixed" || agnesOwned(el)) { continue; }
      var edge = style.display === "contents" ?
        (depth < 32 ? lowestEdge(el, depth + 1) : 0) :
        el.getBoundingClientRect().bottom + px(style.marginBottom);
      if (edge > bottom) { bottom = edge; }
    }
    return bottom;
  }

  function textTop(node) {
    if (!/\S/.test(node.nodeValue || "")) { return 0; }
    var range = document.createRange();
    range.selectNodeContents(node);
    return range.getBoundingClientRect().top;
  }

  function contentTop(body) {
    var top = 0;
    var left = FIT_SCAN_MAX;
    var queue = [body];
    for (var q = 0; q < queue.length; q++) {
      for (var node = queue[q].firstChild; node; node = node.nextSibling) {
        if (node.nodeType === 3) {
          top = Math.min(top, textTop(node));
          continue;
        }
        if (node.nodeType !== 1) { continue; }
        if (left <= 0) { return { top: top, complete: false }; }
        left -= 1;
        var style = window.getComputedStyle(node);
        if (style.display === "none" || style.position === "fixed" || style.position === "absolute" || agnesOwned(node)) { continue; }
        var box = node.getBoundingClientRect();
        if (box.width || box.height) { top = Math.min(top, box.top); }
        if (style.display === "contents" || visibleOverflow(style)) { queue.push(node); }
      }
    }
    return { top: top, complete: true };
  }

  function aboveOrigin() {
    var body = document.body;
    if (!body || !body.firstChild) { return 0; }
    var scrolled = window.pageYOffset || 0;
    var range = document.createRange();
    range.selectNodeContents(body);
    var rangeTop = range.getBoundingClientRect().top;
    var scan = contentTop(body);
    var top = scan.complete ? scan.top : Math.min(scan.top, rangeTop);
    return Math.ceil(Math.max(0, -(top + scrolled)));
  }

  function contentHeight() {
    var root = document.documentElement;
    var body = document.body;
    if (!body || !body.children.length) { return root.scrollHeight; }
    var bottom = lowestEdge(body, 0);
    var b = window.getComputedStyle(body);
    var r = window.getComputedStyle(root);
    bottom += px(b.paddingBottom) + px(b.borderBottomWidth) + px(b.marginBottom) +
      px(r.paddingBottom) + px(r.borderBottomWidth) + (window.pageYOffset || 0);
    return Math.ceil(bottom);
  }

  function forceStyle(el, pairs) {
    var saved = [];
    for (var i = 0; i < pairs.length; i++) {
      saved.push([pairs[i][0], el.style.getPropertyValue(pairs[i][0]), el.style.getPropertyPriority(pairs[i][0])]);
      el.style.setProperty(pairs[i][0], pairs[i][1], "important");
    }
    return saved;
  }

  function restoreStyle(el, saved) {
    for (var i = 0; i < saved.length; i++) {
      if (saved[i][1]) { el.style.setProperty(saved[i][0], saved[i][1], saved[i][2]); }
      else { el.style.removeProperty(saved[i][0]); }
    }
    if (!el.getAttribute("style")) { el.removeAttribute("style"); }
  }

  function renderedHeight() {
    var body = document.body;
    if (!body) { return 0; }
    var b = window.getComputedStyle(body);
    var r = window.getComputedStyle(document.documentElement);
    return Math.ceil(body.getBoundingClientRect().top + body.clientTop + body.scrollHeight +
      px(b.borderBottomWidth) + px(b.marginBottom) + px(r.paddingBottom) + px(r.borderBottomWidth) +
      (window.pageYOffset || 0));
  }

  function visibleOverflow(style) {
    return style.overflowX === "visible" && style.overflowY === "visible";
  }

  function viewportDriver() {
    var root = document.documentElement;
    var body = document.body;
    return body && visibleOverflow(window.getComputedStyle(root)) ? body : root;
  }

  function ownScroller() {
    var body = document.body;
    if (!body || visibleOverflow(window.getComputedStyle(document.documentElement))) { return false; }
    var overflow = window.getComputedStyle(body).overflowY;
    return (overflow === "auto" || overflow === "scroll") && body.scrollHeight > body.clientHeight + 1;
  }

  var LOCK_PROPS = [["overflow-y", "hidden"]];
  var scrollLock = null;
  function lockFrameScroll(on) {
    if (on && !scrollLock && document.body) {
      var el = viewportDriver();
      scrollLock = { el: el, saved: forceStyle(el, LOCK_PROPS) };
      nativeScrollTo.call(window, 0, 0);
    } else if (!on && scrollLock) {
      restoreStyle(scrollLock.el, scrollLock.saved);
      scrollLock = null;
    }
  }

  var followTimer = null;
  function followAfterResize() {
    if (followTimer !== null) { window.clearTimeout(followTimer); }
    followTimer = null;
    window.removeEventListener("resize", followAfterResize);
    attempt(followTarget);
  }

  var READER_MS = 1500;
  var readerAt = 0;
  ["touchstart", "pointerdown", "keydown", "click"].forEach(function (name) {
    window.addEventListener(name, function (event) { if (event.isTrusted) { readerAt = Date.now(); } }, { capture: true, passive: true });
  });

  function reportFit() {
    fitFrame = 0;
    if (!fitAsked || !document.body) { attempt(followTarget); return; }
    if (!fitUnsafe && attempt(ownScroller)) { fitUnsafe = "scroller"; }
    var height = Math.max(attempt(contentHeight) || 0, attempt(renderedHeight) || 0) + (attempt(aboveOrigin) || 0);
    var fits = !fitUnsafe && height > 0 && height <= FIT_MAX_HEIGHT;
    var message = { type: "pub-height", h: height, fit: fits };
    if (Date.now() - readerAt < READER_MS) { message.reader = true; }
    if (!fits) { message.why = fitUnsafe || "size"; }
    var key = JSON.stringify(message);
    if (key === fitSent) { attempt(followTarget); return; }
    fitSent = key;
    post(message);
    if (!fitView || followTimer !== null) { return; }
    window.addEventListener("resize", followAfterResize);
    followTimer = window.setTimeout(followAfterResize, FOLLOW_RESIZE_MS);
  }

  function scheduleFit() {
    if (!fitAsked || fitFrame) { return; }
    fitFrame = window.requestAnimationFrame ? window.requestAnimationFrame(reportFit) : window.setTimeout(reportFit, 16);
  }

  var fitSoonTimer = null;
  function fitSoon() {
    if (fitSoonTimer !== null) { return; }
    fitSoonTimer = window.setTimeout(function () {
      fitSoonTimer = null;
      scheduleFit();
    }, 150);
  }

  function rescanSoon() {
    if (fitUnsafe || fitScanTimer !== null) { return; }
    fitScanTimer = window.setTimeout(function () {
      fitScanTimer = null;
      attempt(scanFit);
      scheduleFit();
    }, 500);
  }

  function watchFit() {
    attempt(scanFit);
    if (typeof window.ResizeObserver === "function" && document.body) {
      var observer = new window.ResizeObserver(scheduleFit);
      observer.observe(document.body);
      for (var i = 0; i < document.body.children.length; i++) { observer.observe(document.body.children[i]); }
      new MutationObserver(function (records) {
        for (var r = 0; r < records.length; r++) {
          for (var n = 0; n < records[r].addedNodes.length; n++) {
            var added = records[r].addedNodes[n];
            if (added.nodeType === 1 && added.parentNode === document.body) { observer.observe(added); }
          }
        }
        rescanSoon();
        scheduleFit();
        if (fitView) { attempt(rebaseChrome); }
      }).observe(document.documentElement, { childList: true, subtree: true });
    }
    new MutationObserver(fitSoon).observe(document.documentElement,
      { attributes: true, subtree: true, attributeFilter: ["open", "hidden", "class", "style"] });
    ["load", "toggle", "transitionend", "animationend"].forEach(function (name) {
      document.addEventListener(name, scheduleFit, true);
    });
    if (document.fonts && document.fonts.ready) { document.fonts.ready.then(scheduleFit, function () { return null; }); }
    scheduleFit();
  }

  function askFit() {
    if (fitAsked) { return; }
    fitAsked = true;
    installFit();
    if (document.readyState === "complete") { watchFit(); }
    else { window.addEventListener("load", watchFit, { once: true }); }
  }

  function scrollInto(top, bottom, block, smooth) {
    post({ type: "pub-scroll-into", top: Math.round(top), bottom: Math.round(bottom), block: block, smooth: smooth === true });
  }

  function targetTop(args) {
    var first = args[0];
    if (first && typeof first === "object") { return { top: Number(first.top), smooth: first.behavior === "smooth" }; }
    return { top: Number(args[1]), smooth: false };
  }

  function fitScrollTo() {
    if (!fitView) { return nativeScrollTo.apply(window, arguments); }
    var to = targetTop(arguments);
    if (isFinite(to.top)) { scrollInto(Math.max(0, to.top), Math.max(0, to.top), "start", to.smooth); }
  }

  function fitScrollBy() {
    if (!fitView) { return nativeScrollBy.apply(window, arguments); }
    var by = targetTop(arguments);
    if (isFinite(by.top)) {
      var top = Math.max(0, fitView.top + by.top);
      scrollInto(top, top, "start", by.smooth);
    }
  }

  var FOLLOW_MS = 3000;
  var FOLLOW_RESIZE_MS = 400;
  var touched = false;
  var enteredOnce = false;

  function hashTarget() {
    var raw = String(window.location.hash || "").slice(1);
    if (!raw || !SECTION.test(raw)) { return null; }
    var name = attempt(function () { return decodeURIComponent(raw); }) || raw;
    return document.getElementById(name) || document.getElementsByName(name)[0] || null;
  }
  var following = null;
  function followTarget() {
    if (!fitView || !following || Date.now() > following.until || !following.el.isConnected) { following = null; return; }
    var box = following.el.getBoundingClientRect();
    if (Math.abs(box.top - following.top) < 1) { return; }
    following.top = box.top;
    scrollInto(box.top, box.bottom, following.block, false);
  }

  ["touchstart", "pointerdown", "wheel", "keydown"].forEach(function (name) {
    window.addEventListener(name, function () { following = null; touched = true; }, { capture: true, passive: true });
  });

  function fitIntoView(options) {
    var result = nativeIntoView.apply(this, arguments);
    var box = this.getBoundingClientRect();
    var block = "start";
    var smooth = false;
    if (options && typeof options === "object") {
      if (/^(start|center|end|nearest)$/.test(String(options.block || ""))) { block = options.block; }
      smooth = options.behavior === "smooth";
    } else if (options === false) {
      block = "end";
    }
    following = { el: this, block: block, top: box.top, until: Date.now() + FOLLOW_MS };
    if (fitView) { scrollInto(box.top, box.bottom, block, smooth); }
    return result;
  }

  function settleAt(y) {
    var done = false;
    function apply() {
      if (done || fitView) { return; }
      nativeScrollTo.call(window, 0, y);
    }
    function finish() {
      apply();
      done = true;
      window.removeEventListener("resize", apply);
    }
    apply();
    window.addEventListener("resize", apply);
    window.setTimeout(finish, 600);
  }

  var pinned = [];
  function rebaseChrome() {
    var height = window.innerHeight;
    for (var p = 0; p < pinned.length; p++) { pinned[p].el.style.transform = pinned[p].base; }
    pinned = [];
    if (!fitView) { return; }
    var chrome = document.querySelectorAll("[data-agnes-chrome]");
    for (var i = 0; i < chrome.length; i++) {
      var el = chrome[i];
      if (el.parentElement !== document.body && el.parentElement !== document.documentElement) { continue; }
      if (window.getComputedStyle(el).position !== "fixed") { continue; }
      var rect = el.getBoundingClientRect();
      var shift = rect.top + rect.height / 2 < height / 2 ? Math.max(0, fitView.top) : Math.min(0, fitView.bottom - height);
      var base = el.style.transform;
      pinned.push({ el: el, base: base });
      el.style.transform = (base ? base + " " : "") + "translateY(" + Math.round(shift) + "px)";
    }
  }

  function installFit() {
    window.scrollTo = fitScrollTo;
    window.scroll = fitScrollTo;
    window.scrollBy = fitScrollBy;
    Element.prototype.scrollIntoView = fitIntoView;
  }

  function handoffTarget() {
    if (following && Date.now() <= following.until && following.el.isConnected && following.block === "start") { return following.el; }
    return !touched && !following && !enteredOnce ? hashTarget() : null;
  }

  function handoffOffset() {
    var y = Math.max(0, Math.round(window.pageYOffset || 0));
    var target = enteredOnce ? (following && following.block === "start" && Date.now() <= following.until ? following.el : null) : handoffTarget();
    if (!target) { return y; }
    return Math.max(0, Math.round(target.getBoundingClientRect().top + (window.pageYOffset || 0)));
  }

  function setFit(message) {
    var on = message.on === true && isFinite(message.top) && isFinite(message.bottom);
    var entering = on && !fitView;
    fitView = on ? { top: Number(message.top), bottom: Number(message.bottom) } : null;
    if (entering) {
      var target = handoffTarget();
      enteredOnce = true;
      if (target) {
        var box = target.getBoundingClientRect();
        following = { el: target, block: "start", top: box.top, until: Date.now() + FOLLOW_MS };
        scrollInto(box.top, box.bottom, "start", false);
      }
    }
    attempt(function () { lockFrameScroll(on); });
    attempt(rebaseChrome);
    attempt(function () {
      document.dispatchEvent(new CustomEvent("agnes:fit-view", { detail: fitView ? { top: fitView.top, bottom: fitView.bottom } : null }));
    });
    if (!on && typeof message.y === "number" && isFinite(message.y) && message.y > 0) { settleAt(message.y); }
    installFit();
  }

  window.addEventListener("click", function (event) {
    if (!fitView || event.defaultPrevented) { return; }
    var link = linkOf(event.target);
    var raw = link ? String(link.getAttribute("href") || "") : "";
    if (raw.charAt(0) !== "#" || raw.length < 2) { return; }
    window.setTimeout(function () {
      var name = attempt(function () { return decodeURIComponent(raw.slice(1)); }) || raw.slice(1);
      var target = document.getElementById(name) || document.getElementsByName(name)[0] || null;
      if (target) { attempt(function () { target.scrollIntoView({ block: "start" }); }); }
    }, 0);
  });

  window.addEventListener("message", function (event) {
    if (event.source !== window.parent || event.origin !== ORIGIN) { return; }
    var message = event.data;
    if (!message || typeof message !== "object") { return; }
    if (message.type === "pub-fit-ask") { askFit(); }
    else if (message.type === "pub-fit") { setFit(message); }
    else if (message.type === "pub-fit-prepare") { post({ type: "pub-fit-from", y: handoffOffset() }); }
  });

  announce(false);
})();
