/* present.js — presentation mode (design spec §3).
 *
 * WHERE THIS RUNS. Inside the published document itself, appended by the
 * reader router after the last byte of the streamed HTML (spec §3 route
 * matrix: `/p/{s}` head and `/v/{n}`, never `/raw`, `?raw=1` or
 * `/review/frame`). It runs in the same opaque, sandboxed origin as
 * `reader-menu.js` — no Agnes credential, no API call, no cookie, no
 * storage. It is idle until entered.
 *
 * WHY THE CSS IS INLINE HERE. Same reason as `reader-menu.js`: the
 * document's CSP is `style-src 'unsafe-inline'` with no `'self'`, so
 * `<link rel="stylesheet">` is blocked inside it. The `CSS` constant below
 * is a byte-identical copy of `app/web/static/artifacts/present.css`, and
 * tests/test_artifacts_reader_pages.py fails if the two drift.
 *
 * SLIDE DETECTION lives in the sibling, DOM-free `slide-model.js`, loaded
 * by the same tag pair `pages.present_script_tag` emits (slide-model.js
 * first). This file is the DOM half: it builds the node descriptors the
 * model consumes, then hides/shows real elements per its verdict.
 */
(function () {
  "use strict";

  /* --- begin present.css (see the header comment; keep byte-identical) --- */
  var CSS = `
/* Presenter-chrome styles for the artifacts host (design spec §3).
 *
 * This sheet has a twin: 'present.js' carries the exact same text in its
 * 'CSS' constant and injects it as a '<style>' element. That duplication is
 * deliberate and guarded (tests/test_artifacts_reader_pages.py asserts the
 * two are byte-identical): the presenter chrome is injected into an
 * AUTHOR's document, whose CSP is 'style-src 'unsafe-inline'' with no
 * ''self'', so a '<link rel="stylesheet" href="/_static/present.css">'
 * inside that document is blocked by the browser. An inline '<style>' is
 * the only channel.
 *
 * Every background is written 'var(--token, #hex)': the fallback form keeps
 * this working in a document that has none of Agnes's design tokens, and
 * also satisfies the raw-hex design guard. Dark values live under
 * 'prefers-color-scheme', the only theme signal available inside somebody
 * else's document.
 *
 * Class prefix 'agnes-present-' and a z-index just under the 32-bit
 * ceiling, same reasoning as the reader menu's 'pubmenu-' sheet.
 */

html.agnes-presenting [data-agnes-slide-hidden] { display: none !important; }

html.agnes-presenting body {
  overflow: hidden;
  padding-bottom: 3.4rem;
}

[data-agnes-slide-text] { display: inline; }

.agnes-present-current {
  transform-origin: top left;
}

.agnes-present-chrome {
  position: fixed;
  left: 0;
  right: 0;
  bottom: 0;
  z-index: 2147483000;
  display: flex;
  align-items: center;
  gap: .6rem;
  padding: .55rem .9rem;
  border-top: 1px solid var(--agnes-present-line, #d8e0ea);
  background: var(--agnes-present-panel, #ffffff);
  color: var(--agnes-present-ink, #0d1622);
  font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, "Helvetica Neue", Arial, sans-serif;
  font-size: .82rem;
}
.agnes-present-chrome[hidden] { display: none; }
.agnes-present-chrome button {
  font: inherit;
  cursor: pointer;
  padding: .3rem .6rem;
  border-radius: 6px;
  border: 1px solid var(--agnes-present-line, #d8e0ea);
  background: var(--agnes-present-paper, #f6f8fb);
  color: var(--agnes-present-ink, #0d1622);
}
.agnes-present-chrome button:hover { border-color: var(--agnes-present-accent, #1442e0); }
.agnes-present-chrome button:focus-visible { outline: 2px solid var(--agnes-present-ink, #0d1622); outline-offset: 2px; }
.agnes-present-counter { font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; }
.agnes-present-spacer { flex: 1; }

.agnes-present-list {
  position: fixed;
  right: .9rem;
  bottom: 3.6rem;
  z-index: 2147483001;
  width: min(20rem, calc(100vw - 2rem));
  max-height: min(28rem, calc(100vh - 6rem));
  overflow: auto;
  border: 1px solid var(--agnes-present-line, #d8e0ea);
  border-radius: 10px;
  background: var(--agnes-present-panel, #ffffff);
  color: var(--agnes-present-ink, #0d1622);
  box-shadow: 0 10px 34px rgba(13, 22, 34, .22);
  padding: .5rem;
}
.agnes-present-list[hidden] { display: none; }
.agnes-present-list button {
  display: block;
  width: 100%;
  text-align: left;
  font: inherit;
  cursor: pointer;
  padding: .4rem .5rem;
  border: 0;
  border-radius: 6px;
  background: transparent;
  color: var(--agnes-present-ink, #0d1622);
}
.agnes-present-list button:hover,
.agnes-present-list button:focus-visible {
  background: var(--agnes-present-accent-soft, #e7ecfd);
  outline: none;
}

@media (prefers-color-scheme: dark) {
  .agnes-present-chrome {
    border-top-color: #22303f;
    background: #111a25;
    color: #e7edf5;
  }
  .agnes-present-chrome button {
    border-color: #22303f;
    background: #0b1119;
    color: #e7edf5;
  }
  .agnes-present-chrome button:hover { border-color: #7aa2ff; }
  .agnes-present-list {
    border-color: #22303f;
    background: #111a25;
    color: #e7edf5;
    box-shadow: 0 10px 34px rgba(0, 0, 0, .6);
  }
  .agnes-present-list button { color: #e7edf5; }
  .agnes-present-list button:hover,
  .agnes-present-list button:focus-visible { background: #16233d; }
}
`;
  /* --- end present.css --- */

  var script = document.currentScript;
  if (!script) { return; }

  var HEADING_RE = /^h[1-6]$/;

  var active = false;
  var styleEl = null;
  var chromeEl = null;
  var listEl = null;
  var listBtn = null;
  var fsBtn = null;
  var counterEl = null;
  var descriptors = null; // node descriptors, document order
  var elements = null;    // parallel real DOM nodes/elements (may be re-pointed to wrapper spans)
  var detection = null;   // {rule, slides: [{nodeIndexes, title}]}
  var depthZeroIndexes = null;
  var current = 0;
  var contentRoot = null;
  var savedScrollY = 0;
  var restoreFocus = null;

  function isChromeNode(node) {
    return !!(node && node.nodeType === 1 && node.hasAttribute && node.hasAttribute("data-agnes-chrome"));
  }

  function pickContentRoot() {
    var mains = document.querySelectorAll("main, article");
    var candidates = [];
    for (var i = 0; i < mains.length; i++) {
      if (!isChromeNode(mains[i])) { candidates.push(mains[i]); }
    }
    return candidates.length === 1 ? candidates[0] : document.body;
  }

  /* Builds the flat descriptor list `slide-model.js` consumes, alongside a
     parallel array of the real DOM nodes each descriptor came from. Agnes's
     own chrome (reader menu, status bars, this presenter's own chrome) is
     excluded via `data-agnes-chrome`, which each of those sets on its own
     root. */
  function buildDescriptors(root) {
    var nodes = [];
    var els = [];

    function walk(node, depth, parentIndex) {
      if (node.nodeType === 1) {
        if (isChromeNode(node)) { return; }
        var idx = nodes.length;
        var tag = node.tagName.toLowerCase();
        var level = HEADING_RE.test(tag) ? parseInt(tag.slice(1), 10) : null;
        var isSlide = node.hasAttribute("data-slide") ||
          (node.classList && node.classList.contains("slide"));
        nodes.push({
          kind: "element",
          tag: tag,
          level: level,
          isSlide: !!isSlide,
          depth: depth,
          parentIndex: parentIndex,
          text: (node.textContent || "").trim() || null
        });
        els.push(node);
        var kids = node.childNodes;
        for (var i = 0; i < kids.length; i++) { walk(kids[i], depth + 1, idx); }
      } else if (node.nodeType === 3) {
        var text = node.nodeValue;
        if (!text || !text.trim()) { return; }
        nodes.push({
          kind: "text",
          tag: null,
          level: null,
          isSlide: false,
          depth: depth,
          parentIndex: parentIndex,
          text: text.trim()
        });
        els.push(node);
      }
    }

    var top = root.childNodes;
    for (var i = 0; i < top.length; i++) { walk(top[i], 0, null); }
    return { nodes: nodes, elements: els };
  }

  /* CSS cannot hide a bare text node, so depth-0 text among the root's
     children is wrapped in a `<span data-agnes-slide-text>` before the
     hr/heading rules try to hide it. Removed again on exit. */
  function wrapBareDepthZeroText() {
    if (detection.rule !== "hr" && detection.rule !== "heading") { return; }
    for (var i = 0; i < descriptors.length; i++) {
      var d = descriptors[i];
      if (d.depth === 0 && d.kind === "text") {
        var textNode = elements[i];
        if (textNode && textNode.nodeType === 3 && textNode.parentNode) {
          var span = document.createElement("span");
          span.setAttribute("data-agnes-slide-text", "");
          textNode.parentNode.insertBefore(span, textNode);
          span.appendChild(textNode);
          elements[i] = span;
        }
      }
    }
  }

  function unwrapBareDepthZeroText() {
    var spans = contentRoot.querySelectorAll("[data-agnes-slide-text]");
    for (var i = 0; i < spans.length; i++) {
      var span = spans[i];
      var parent = span.parentNode;
      if (!parent) { continue; }
      while (span.firstChild) { parent.insertBefore(span.firstChild, span); }
      parent.removeChild(span);
    }
  }

  function clearHidden() {
    var marked = document.querySelectorAll("[data-agnes-slide-hidden]");
    for (var i = 0; i < marked.length; i++) { marked[i].removeAttribute("data-agnes-slide-hidden"); }
  }

  /* Rule 1 (explicit): walking from the slide mark up to the content root,
     at every level hide the siblings NOT on the path and keep the one on
     it. Ancestors themselves are never hidden, so wrappers and their
     styles survive; every other branch of the tree — including any other
     slide mark, wherever it sits — is covered because it is a descendant
     of some sibling hidden along the way. */
  function showExplicitPath(markEl) {
    var node = markEl;
    while (node && node !== contentRoot && node.parentNode) {
      var parent = node.parentNode;
      var siblings = parent.children || [];
      for (var i = 0; i < siblings.length; i++) {
        var sib = siblings[i];
        if (isChromeNode(sib)) { continue; }
        if (sib === node) {
          sib.removeAttribute("data-agnes-slide-hidden");
        } else {
          sib.setAttribute("data-agnes-slide-hidden", "");
        }
      }
      node = parent;
    }
  }

  function showDepthZeroRange(slide) {
    var keep = {};
    slide.nodeIndexes.forEach(function (idx) {
      if (descriptors[idx] && descriptors[idx].depth === 0) { keep[idx] = true; }
    });
    depthZeroIndexes.forEach(function (idx) {
      if (keep[idx]) { return; }
      var el = elements[idx];
      if (el && el.nodeType === 1) { el.setAttribute("data-agnes-slide-hidden", ""); }
    });
  }

  function fitCurrentSlide(el) {
    if (!el || el.nodeType !== 1) { return; }
    el.classList.remove("agnes-present-current");
    el.style.transform = "";
    var rect = el.getBoundingClientRect();
    var available = window.innerHeight - (chromeEl ? chromeEl.offsetHeight : 0) - 16;
    if (rect.height > available && rect.height > 0) {
      var scale = Math.max(0.3, available / rect.height);
      el.classList.add("agnes-present-current");
      el.style.transform = "scale(" + scale + ")";
    }
  }

  function show(i) {
    if (!detection || !detection.slides.length) { return; }
    current = Math.max(0, Math.min(i, detection.slides.length - 1));
    clearHidden();
    var slide = detection.slides[current];
    if (detection.rule === "explicit") {
      var markIdx = slide.nodeIndexes[0];
      showExplicitPath(elements[markIdx]);
      fitCurrentSlide(elements[markIdx]);
    } else if (detection.rule === "single") {
      // nothing hidden; nothing to fit
    } else {
      showDepthZeroRange(slide);
      var firstIdx = slide.nodeIndexes.filter(function (idx) {
        return descriptors[idx] && descriptors[idx].depth === 0;
      })[0];
      fitCurrentSlide(elements[firstIdx]);
    }
    renderChrome();
    history.replaceState(null, "", "#present=" + (current + 1));
    window.dispatchEvent(new Event("resize"));
  }

  function next() { show(current + 1); }
  function prev() { show(current - 1); }

  function slideTitle(slide, index) {
    return slide.title || ("Slide " + (index + 1));
  }

  function renderChrome() {
    if (!chromeEl) { return; }
    counterEl.textContent = (current + 1) + " / " + detection.slides.length;
  }

  function el(tag, cls, text) {
    var node = document.createElement(tag);
    if (cls) { node.className = cls; }
    if (text !== undefined && text !== null) { node.textContent = String(text); }
    return node;
  }

  function buildChrome() {
    chromeEl = el("div", "agnes-present-chrome");
    chromeEl.setAttribute("data-agnes-chrome", "");
    chromeEl.setAttribute("role", "toolbar");
    chromeEl.setAttribute("aria-label", "Presentation controls");

    var prevBtn = el("button", null, "Prev");
    prevBtn.type = "button";
    prevBtn.addEventListener("click", prev);

    counterEl = el("span", "agnes-present-counter", "");

    var nextBtn = el("button", null, "Next");
    nextBtn.type = "button";
    nextBtn.addEventListener("click", next);

    listBtn = el("button", null, "Slides");
    listBtn.type = "button";
    listBtn.setAttribute("aria-haspopup", "true");
    listBtn.setAttribute("aria-expanded", "false");
    listBtn.addEventListener("click", function () { toggleList(); });

    var spacer = el("span", "agnes-present-spacer", "");

    fsBtn = el("button", null, "Full screen");
    fsBtn.type = "button";
    fsBtn.addEventListener("click", requestFullscreenNow);
    if (!document.fullscreenEnabled) { fsBtn.hidden = true; }

    var exitBtn = el("button", null, "Exit");
    exitBtn.type = "button";
    exitBtn.addEventListener("click", exit);

    chromeEl.appendChild(prevBtn);
    chromeEl.appendChild(counterEl);
    chromeEl.appendChild(nextBtn);
    chromeEl.appendChild(listBtn);
    chromeEl.appendChild(spacer);
    chromeEl.appendChild(fsBtn);
    chromeEl.appendChild(exitBtn);

    listEl = el("div", "agnes-present-list");
    listEl.setAttribute("data-agnes-chrome", "");
    listEl.setAttribute("role", "listbox");
    listEl.hidden = true;

    detection.slides.forEach(function (slide, index) {
      var item = el("button", null, slideTitle(slide, index));
      item.type = "button";
      item.addEventListener("click", function () { show(index); toggleList(false); });
      listEl.appendChild(item);
    });

    (document.body || document.documentElement).appendChild(listEl);
    (document.body || document.documentElement).appendChild(chromeEl);
  }

  function toggleList(open) {
    listEl.hidden = open === undefined ? !listEl.hidden : !open;
    listBtn.setAttribute("aria-expanded", listEl.hidden ? "false" : "true");
  }

  function destroyChrome() {
    if (chromeEl && chromeEl.parentNode) { chromeEl.parentNode.removeChild(chromeEl); }
    if (listEl && listEl.parentNode) { listEl.parentNode.removeChild(listEl); }
    chromeEl = null;
    listEl = null;
    listBtn = null;
    fsBtn = null;
    counterEl = null;
  }

  function requestFullscreenNow() {
    if (!document.documentElement.requestFullscreen) { fsBtn.hidden = true; return; }
    document.documentElement.requestFullscreen().then(function () {
      fsBtn.hidden = true;
    }, function () {
      fsBtn.hidden = true;
    });
  }

  function menuPanel() {
    return document.getElementById("pubmenu-panel");
  }

  function menuIsOpen() {
    var panel = menuPanel();
    return !!(panel && !panel.hidden);
  }

  function onKeydown(ev) {
    if (!active) { return; }
    if (ev.key === "Escape") {
      if (menuIsOpen()) { return; }
      if (document.fullscreenElement) {
        document.exitFullscreen();
        return;
      }
      exit();
      return;
    }
    if (menuIsOpen()) { return; }
    if (ev.key === "ArrowRight" || ev.key === " " || ev.key === "PageDown") { ev.preventDefault(); next(); return; }
    if (ev.key === "ArrowLeft" || ev.key === "PageUp") { ev.preventDefault(); prev(); return; }
    if (ev.key === "Home") { ev.preventDefault(); show(0); return; }
    if (ev.key === "End") { ev.preventDefault(); show(detection.slides.length - 1); return; }
  }

  function enter(startAt) {
    if (active) {
      if (typeof startAt === "number" && !isNaN(startAt)) { show(startAt - 1); }
      return;
    }
    if (!window.AgnesSlideModel) { return; }
    contentRoot = pickContentRoot();
    var built = buildDescriptors(contentRoot);
    descriptors = built.nodes;
    elements = built.elements;
    detection = window.AgnesSlideModel.detect(descriptors);
    if (!detection || !detection.slides.length) { return; }
    wrapBareDepthZeroText();
    depthZeroIndexes = [];
    for (var i = 0; i < descriptors.length; i++) {
      if (descriptors[i].depth === 0) { depthZeroIndexes.push(i); }
    }

    savedScrollY = window.scrollY;
    active = true;
    document.documentElement.classList.add("agnes-presenting");
    restoreFocus = document.activeElement;

    buildChrome();
    if (window.AgnesStatusBar && typeof window.AgnesStatusBar.collapse === "function") {
      window.AgnesStatusBar.collapse(true);
    }

    var startIndex = typeof startAt === "number" && !isNaN(startAt) ? startAt - 1 : 0;
    show(startIndex);
    document.addEventListener("keydown", onKeydown, true);
  }

  function exit() {
    if (!active) { return; }
    active = false;
    document.removeEventListener("keydown", onKeydown, true);
    if (document.fullscreenElement) { document.exitFullscreen(); }
    clearHidden();
    unwrapBareDepthZeroText();
    destroyChrome();
    document.documentElement.classList.remove("agnes-presenting");
    history.replaceState(null, "", window.location.pathname + window.location.search);
    window.scrollTo(0, savedScrollY);
    if (window.AgnesStatusBar && typeof window.AgnesStatusBar.collapse === "function") {
      window.AgnesStatusBar.collapse(false);
    }
    if (restoreFocus && restoreFocus.focus) { restoreFocus.focus(); }
    descriptors = null;
    elements = null;
    detection = null;
    depthZeroIndexes = null;
    current = 0;
    window.dispatchEvent(new Event("resize"));
  }

  if (!styleEl) {
    styleEl = document.createElement("style");
    styleEl.textContent = CSS;
    (document.head || document.documentElement).appendChild(styleEl);
  }

  document.addEventListener("agnes:present", function (ev) {
    var slide = ev && ev.detail && typeof ev.detail.slide === "number" ? ev.detail.slide : undefined;
    enter(slide);
  });

  var HASH_RE = /^#present(?:=(\d+))?$/;
  var match = HASH_RE.exec(window.location.hash);
  if (match) {
    enter(match[1] ? parseInt(match[1], 10) : undefined);
  }
})();
