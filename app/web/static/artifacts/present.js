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
 *
 * RESTORING THE AUTHOR'S DOM. On exit this script removes only what it
 * added to AUTHOR elements (its own chrome it simply deletes): its
 * `data-agnes-*` attributes, its own `<html>` class tokens and the CSS
 * custom properties it set inline — never overwriting an attribute with an
 * entry-time snapshot, so whatever the page's OWN script changed while
 * presenting survives. The entry-time string (or the attribute's absence)
 * is put back only when nothing but the presenter's additions changed,
 * which keeps an untouched document byte-identical after exit.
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
 * Class prefix 'agnes-present-' and a z-index just under the 32-bit
 * ceiling, same reasoning as the reader menu's 'pubmenu-' sheet.
 */

html.agnes-presenting [data-agnes-slide-hidden] { display: none !important; }

/* The toolbar OVERLAYS the slide (fixed, on top) rather than reserving
   space at the bottom of the layout — a slide sized to exactly fill the
   viewport (e.g. every panel at 'min-height: 100vh') must still render
   full-bleed, with nothing reserved for chrome the reader may not even be
   looking at (it auto-hides — see '.agnes-present-chrome[hidden]' and
   present.js's 'scheduleHide'). */
html.agnes-presenting body {
  overflow: hidden;
}

/* Rule "single" always scrolls (there is nothing to hide/scale), and any
   other rule adds this class back when even the scale floor does not make
   the current slide fit — see present.js's 'fitElements'. */
html.agnes-presenting.agnes-present-scroll body {
  overflow: auto;
}

[data-agnes-slide-text] { display: inline; }

/* The scale factor and the centering offset each live in a custom
   property, set per element by present.js via 'style.setProperty', rather
   than writing 'transform' directly. An element with the author's own
   inline 'transform' outranks this rule, so there present.js writes the
   same transform inline and restores the author's value on exit. The translate is expressed in the element's own,
   unscaled pixel space (it is applied outside the 'scale()' term), which is
   what lets present.js re-center a slide that had to be scaled down instead
   of leaving it pinned to its top-left corner. */
[data-agnes-slide-scale] {
  transform: translate(var(--agnes-present-tx, 0px), var(--agnes-present-ty, 0px)) scale(var(--agnes-present-scale, 1));
  transform-origin: top left;
}

:where(:root) {
  --agnes-present-line: #e4e7ee;
  --agnes-present-panel: #ffffff;
  --agnes-present-ink: #0e1020;
  --agnes-present-muted: #5d6577;
  --agnes-present-hover: #f0f2f6;
  --agnes-present-focus: #4f5bd5;
  --agnes-present-accent: var(--agnes-present-focus);
  --agnes-present-accent-soft: #eceefc;
  --agnes-present-lift: color-mix(in srgb, var(--agnes-present-ink) 16%, transparent);
}
.agnes-present-chrome {
  position: fixed;
  left: 50%;
  bottom: max(16px, env(safe-area-inset-bottom, 0px));
  transform: translateX(-50%);
  z-index: 2147483000;
  display: flex;
  align-items: center;
  gap: 2px;
  max-width: calc(100vw - 24px);
  padding: 4px;
  border: 1px solid var(--agnes-present-line);
  border-radius: 12px;
  background: var(--agnes-present-panel);
  color: var(--agnes-present-ink);
  box-shadow: 0 8px 28px var(--agnes-present-lift);
  font-family: Inter, ui-sans-serif, system-ui, -apple-system, "Segoe UI", sans-serif;
  font-size: 13px;
  line-height: 1;
}
.agnes-present-chrome[hidden] { display: none; }
.agnes-present-chrome button {
  flex-shrink: 0;
  white-space: nowrap;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 6px;
  min-width: 32px;
  height: 32px;
  font: inherit;
  font-weight: 500;
  cursor: pointer;
  padding: 0 10px;
  border-radius: 8px;
  border: 0;
  background: transparent;
  color: var(--agnes-present-ink);
}
.agnes-present-chrome button.agnes-present-icon { padding: 0 0 2px; width: 32px; font-size: 20px; font-weight: 400; color: var(--agnes-present-muted); }
.agnes-present-chrome button:hover { background: var(--agnes-present-hover); color: var(--agnes-present-ink); }
.agnes-present-chrome button:disabled { opacity: .4; cursor: default; background: transparent; }
.agnes-present-chrome button[aria-expanded="true"] { background: var(--agnes-present-accent-soft); color: var(--agnes-present-accent); }
.agnes-present-chrome button:focus-visible { outline: 2px solid var(--agnes-present-focus); outline-offset: 1px; }
.agnes-present-counter { min-width: 52px; text-align: center; color: var(--agnes-present-muted); font-variant-numeric: tabular-nums; }
.agnes-present-spacer { width: 1px; height: 20px; margin: 0 4px; background: var(--agnes-present-line); }

@media (max-width: 359px) {
  .agnes-present-chrome button { padding: 0 6px; }
  .agnes-present-counter { min-width: 40px; }
  .agnes-present-spacer { margin: 0 2px; }
}

.agnes-present-list {
  position: fixed;
  left: 50%;
  transform: translateX(-50%);
  bottom: calc(max(16px, env(safe-area-inset-bottom, 0px)) + 52px);
  z-index: 2147483001;
  width: min(20rem, calc(100vw - 2rem));
  max-height: min(28rem, calc(100vh - 6rem));
  overflow: auto;
  border: 1px solid var(--agnes-present-line);
  border-radius: 12px;
  background: var(--agnes-present-panel);
  color: var(--agnes-present-ink);
  box-shadow: 0 8px 28px var(--agnes-present-lift);
  padding: 6px;
  font-family: Inter, ui-sans-serif, system-ui, -apple-system, "Segoe UI", sans-serif;
  font-size: 13px;
}
.agnes-present-list[hidden] { display: none; }
.agnes-present-list button {
  display: block;
  width: 100%;
  text-align: left;
  font: inherit;
  cursor: pointer;
  padding: 8px 10px;
  border: 0;
  border-radius: 8px;
  background: transparent;
  color: var(--agnes-present-ink);
}
.agnes-present-list button:hover,
.agnes-present-list button:focus-visible {
  background: var(--agnes-present-hover);
  outline: none;
}
.agnes-present-list button[aria-selected="true"] { background: var(--agnes-present-accent-soft); color: var(--agnes-present-accent); }

.agnes-present-hint {
  position: fixed;
  bottom: calc(max(16px, env(safe-area-inset-bottom, 0px)) + 52px);
  left: 50%;
  transform: translateX(-50%);
  z-index: 2147483000;
  display: flex;
  align-items: center;
  gap: 8px;
  max-width: calc(100vw - 24px);
  padding: 4px 4px 4px 12px;
  border: 1px solid var(--agnes-present-line);
  border-radius: 999px;
  background: var(--agnes-present-panel);
  color: var(--agnes-present-ink);
  box-shadow: 0 8px 28px var(--agnes-present-lift);
  font-family: Inter, ui-sans-serif, system-ui, -apple-system, "Segoe UI", sans-serif;
  font-size: 13px;
  line-height: 1.2;
  white-space: nowrap;
}
.agnes-present-hint-icon { font-size: 16px; color: var(--agnes-present-accent); }
.agnes-present-hint button {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 28px;
  height: 28px;
  padding: 0;
  border: 0;
  border-radius: 999px;
  background: transparent;
  color: var(--agnes-present-muted);
  font: inherit;
  font-size: 18px;
  cursor: pointer;
}
.agnes-present-hint button:hover { background: var(--agnes-present-hover); color: var(--agnes-present-ink); }
.agnes-present-hint button:focus-visible { outline: 2px solid var(--agnes-present-focus); outline-offset: 1px; }

@media (prefers-color-scheme: dark) {
  :where(:root) {
    --agnes-present-line: #2a2e40;
    --agnes-present-panel: #181a26;
    --agnes-present-ink: #e9ebf2;
    --agnes-present-muted: #a3a9b8;
    --agnes-present-hover: #21243a;
    --agnes-present-focus: #8b94f5;
    --agnes-present-accent: var(--agnes-present-focus);
    --agnes-present-accent-soft: #262a4d;
    --agnes-present-lift: rgba(0, 0, 0, .5);
  }
}
`;
  /* --- end present.css --- */

  var script = document.currentScript;
  if (!script) { return; }

  /* Fix round 2 (spec §3 Entry): 'start' opens the reader head straight into
     presentation mode, on load, exactly like the `#present` fragment. Read
     once here; the initial-entry check below is the only reader. */
  var presentationMode = String(script.getAttribute("data-presentation") || "available");
  var parentEntry = script.getAttribute("data-entry") === "parent";

  var HEADING_RE = /^h[1-6]$/;
  var MIN_SCALE = 0.3;
  var MAX_SCALE = 2;
  var RESIZE_DEBOUNCE_MS = 150;
  var HIDE_DELAY_MS = 2000;

  var active = false;
  var styleEl = null;
  var chromeEl = null;
  var listEl = null;
  var listBtn = null;
  var fsBtn = null;
  var fsSpacer = null;
  var hostFull = false;
  var counterEl = null;
  var descriptors = null; // node descriptors, document order
  var elements = null;    // parallel real DOM nodes/elements (may be re-pointed to wrapper spans)
  var detection = null;   // {rule, slides: [{nodeIndexes, title}]}
  var depthZeroIndexes = null;
  var current = 0;
  var contentRoot = null;
  var savedScrollY = 0;
  var restoreFocus = null;
  var htmlOriginalClass = null; // <html>'s `class` attribute before entry (null = absent)
  var originalHash = "";        // location.hash before entry, restored on exit unless it was #present
  var fittedTracked = [];       // [{el, style, cssText, overrides}] — elements fitElements touched, for exact restore
  var resizeTimer = null;
  var hideTimer = null;

  function isChromeNode(node) {
    return !!(node && node.nodeType === 1 && node.hasAttribute && node.hasAttribute("data-agnes-chrome"));
  }

  // Elements that never render content and must not be treated as slide
  // content by buildDescriptors below.
  var SKIP_TAGS = { script: true, style: true, template: true, noscript: true };

  /* An element has no content of its own when every child is Agnes chrome,
     a never-rendered tag, or whitespace-only text — used below to let an
     empty sibling (`<header></header>`) stay out of the way of narrowing
     without blocking it, unlike a sibling that actually renders something
     (`<header>Overview</header>`). */
  function isEmptyOfContent(el) {
    var kids = el.childNodes;
    for (var i = 0; i < kids.length; i++) {
      var n = kids[i];
      if (n.nodeType === 1) {
        if (isChromeNode(n) || SKIP_TAGS[n.tagName.toLowerCase()]) { continue; }
        return false;
      } else if (n.nodeType === 3) {
        if (n.nodeValue && /\S/.test(n.nodeValue)) { return false; }
      }
    }
    return true;
  }

  function describeChildNodes(parent) {
    var kids = parent.childNodes;
    var described = [];
    for (var k = 0; k < kids.length; k++) {
      var n = kids[k];
      if (n.nodeType === 1) {
        described.push({
          kind: "element",
          tag: n.tagName.toLowerCase(),
          chrome: isChromeNode(n),
          empty: isEmptyOfContent(n),
          text: null
        });
      } else if (n.nodeType === 3) {
        described.push({ kind: "text", tag: null, chrome: false, empty: false, text: n.nodeValue });
      } else {
        described.push({ kind: "other", tag: null, chrome: true, empty: true, text: null });
      }
    }
    return { kids: kids, described: described };
  }

  /* True when narrowing to `candidate` drops nothing: at every level
     between it and `document.body`, every sibling along the way carries no
     content of its own (`AgnesSlideModel.siblingsAreContentFree`). A
     candidate with a meaningful sibling anywhere on that path — e.g.
     `<header>Overview</header>` beside the `<article>` — fails this check,
     so the wider root is kept instead of silently dropping the header. */
  function pathKeepsAllContent(candidate) {
    var node = candidate;
    while (node && node !== document.body) {
      var parent = node.parentNode;
      if (!parent) { return false; }
      var level = describeChildNodes(parent);
      var index = -1;
      for (var i = 0; i < level.kids.length; i++) {
        if (level.kids[i] === node) { index = i; break; }
      }
      if (index < 0 || !window.AgnesSlideModel.siblingsAreContentFree(level.described, index)) {
        return false;
      }
      node = parent;
    }
    return true;
  }

  /* The element whose children become the slide walk's depth 0. The
     choice itself is DOM-free (`AgnesSlideModel.pickRootTag`: a single
     `article`, else a single `main`, else `<body>` — so `<main><article>`
     picks the article instead of counting two candidates) as long as
     narrowing to it does not drop a meaningful sibling anywhere between it
     and `<body>` (`pathKeepsAllContent`, falling back from `article` to
     `main` to `<body>` itself when it does); and so is the descent that
     follows (`singleContainerChild`): through every generic wrapper that is
     the current root's only meaningful child, so `<body><div class="page">
     <div>…headings…` still splits on headings. */
  function pickContentRoot() {
    function nonChrome(tag) {
      var found = document.getElementsByTagName(tag);
      var out = [];
      for (var i = 0; i < found.length; i++) {
        if (!isChromeNode(found[i])) { out.push(found[i]); }
      }
      return out;
    }
    var articles = nonChrome("article");
    var mains = nonChrome("main");
    var tag = window.AgnesSlideModel.pickRootTag({ article: articles.length, main: mains.length });
    var candidate = tag === "article" ? articles[0] : tag === "main" ? mains[0] : null;
    var root = null;
    if (candidate && pathKeepsAllContent(candidate)) {
      root = candidate;
    } else if (tag === "article" && mains.length === 1 && pathKeepsAllContent(mains[0])) {
      root = mains[0];
    }
    if (!root) { root = document.body; }
    while (root) {
      var kids = root.childNodes;
      var described = [];
      for (var k = 0; k < kids.length; k++) {
        var n = kids[k];
        if (n.nodeType === 1) {
          described.push({
            kind: "element",
            tag: n.tagName.toLowerCase(),
            chrome: isChromeNode(n),
            isSlide: n.hasAttribute("data-slide") || !!(n.classList && n.classList.contains("slide")),
            text: null
          });
        } else if (n.nodeType === 3) {
          described.push({ kind: "text", tag: null, chrome: false, isSlide: false, text: n.nodeValue });
        } else {
          described.push({ kind: "other", tag: null, chrome: true, isSlide: false, text: null });
        }
      }
      var next = window.AgnesSlideModel.singleContainerChild(described);
      if (next < 0) { break; }
      root = kids[next];
    }
    return root || document.body;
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
        var tag0 = node.tagName.toLowerCase();
        // Never-rendered elements are not "content": a trailing <script>
        // or <style> appended after the document's real content (or a
        // <template>/<noscript> anywhere in it) must not read as an extra
        // slide-model node — e.g. a trailing <hr> followed by an appended
        // <script> would otherwise look like one more section to split on.
        if (SKIP_TAGS[tag0]) { return; }
        var idx = nodes.length;
        var tag = tag0;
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
          elements[i] = wrapTextNode(textNode);
        }
      }
    }
  }

  /* Wraps one bare text node in a hideable `<span data-agnes-slide-text>`
     and returns the span. `unwrapBareDepthZeroText` removes every such span
     on exit, whichever rule created it. */
  function wrapTextNode(textNode) {
    var span = document.createElement("span");
    span.setAttribute("data-agnes-slide-text", "");
    textNode.parentNode.insertBefore(span, textNode);
    span.appendChild(textNode);
    return span;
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

  var forcedDisplay = [];

  function clearCurrent() {
    forcedDisplay.forEach(function (f) {
      var s = f.el.style;
      if (s.getPropertyValue("display") === "block" && s.getPropertyPriority("display") === "important") {
        if (f.value) { s.setProperty("display", f.value, f.priority); } else { s.removeProperty("display"); }
        if (!f.hadStyle && !f.el.getAttribute("style")) { f.el.removeAttribute("style"); }
      }
    });
    forcedDisplay = [];
  }

  function isAuthorHidden(el) {
    return typeof window.getComputedStyle === "function" && window.getComputedStyle(el).display === "none";
  }

  function hiddenOnPath(el) {
    var out = [];
    for (var node = el; node && node.nodeType === 1; node = node.parentNode) {
      if (isAuthorHidden(node)) { out.push(node); }
      if (node === document.body) { break; }
    }
    return out;
  }

  function documentHidesItsOwnSlides() {
    var root = pickContentRoot();
    var marks = root.querySelectorAll("[data-slide], .slide");
    if (marks.length < 2) { return false; }
    for (var i = 0; i < marks.length; i++) {
      if (hiddenOnPath(marks[i]).length) { return true; }
    }
    return false;
  }

  /* Rule 1 (explicit): walking from the slide mark up to the content root,
     at every level hide the siblings NOT on the path and keep the one on
     it. Ancestors themselves are never hidden, so wrappers and their
     styles survive; every other branch of the tree — including any other
     slide mark, wherever it sits — is covered because it is a descendant
     of some sibling hidden along the way. A bare, non-whitespace text node
     among those siblings (`<body>Intro<section class="slide">…`) cannot be
     hidden by CSS, so it is wrapped in a `<span data-agnes-slide-text>`
     first — the same wrapper the hr/heading rules use at depth 0, removed
     again on exit. */
  function showExplicitPath(markEl) {
    var node = markEl;
    while (node && node !== contentRoot && node.parentNode) {
      var parent = node.parentNode;
      var siblings = parent.childNodes || [];
      for (var i = 0; i < siblings.length; i++) {
        var sib = siblings[i];
        if (sib.nodeType === 3) {
          if (!/\S/.test(sib.nodeValue || "")) { continue; }
          sib = wrapTextNode(sib);
        } else if (sib.nodeType !== 1) {
          continue;
        }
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

  function keptElementsFor(slide) {
    if (detection.rule === "explicit") {
      var markEl = elements[slide.nodeIndexes[0]];
      return markEl ? [markEl] : [];
    }
    return slide.nodeIndexes
      .filter(function (idx) { return descriptors[idx] && descriptors[idx].depth === 0; })
      .map(function (idx) { return elements[idx]; })
      .filter(function (el) { return el && el.nodeType === 1; });
  }

  /* Undoes `fitElements`: removes only the three custom properties it set
     (and its own marker attribute), so an inline style the author's own
     script changed on the same element while it was scaled survives. When
     what is left is exactly the entry-time declaration list, the entry-time
     attribute string itself (or its absence) is put back, so an untouched
     element leaves byte-identical. */
  function restoreFit() {
    fittedTracked.forEach(function (t) {
      /* An author inline value the presenter overrode goes back only while
         the inline value is still the presenter's own: one the author's
         script changed during the presentation is theirs and stays. */
      t.overrides.forEach(function (o) {
        if (t.el.style.getPropertyValue(o.prop) === o.own && t.el.style.getPropertyPriority(o.prop) === "important") {
          t.el.style.setProperty(o.prop, o.authorValue, o.authorPriority);
        }
      });
      restoreCanvas(t);
      t.el.style.removeProperty("--agnes-present-scale");
      t.el.style.removeProperty("--agnes-present-tx");
      t.el.style.removeProperty("--agnes-present-ty");
      if (t.el.style.cssText === t.cssText) {
        if (t.style === null) { t.el.removeAttribute("style"); } else { t.el.setAttribute("style", t.style); }
      }
      t.el.removeAttribute("data-agnes-slide-scale");
    });
    fittedTracked = [];
  }

  /* The union of `elsArray`'s bounding boxes as the browser renders them
     right now (transforms included), in DOCUMENT coordinates — the
     viewport rect plus the current scroll offset — so a measurement taken
     while a scrolling slide is scrolled still describes the same layout
     `show()` lays out at scroll (0, 0). */
  function unionRect(elsArray) {
    var box = { top: Infinity, bottom: -Infinity, left: Infinity, right: -Infinity };
    var sx = window.scrollX || 0;
    var sy = window.scrollY || 0;
    elsArray.forEach(function (el) {
      var rect = el.getBoundingClientRect();
      if (rect.top + sy < box.top) { box.top = rect.top + sy; }
      if (rect.bottom + sy > box.bottom) { box.bottom = rect.bottom + sy; }
      if (rect.left + sx < box.left) { box.left = rect.left + sx; }
      if (rect.right + sx > box.right) { box.right = rect.right + sx; }
    });
    return box;
  }

  /* Whether the union, as actually rendered, lies anywhere outside the
     viewport at scroll (0, 0) — its POSITION, not just its size: a box that
     fits but starts at x=100 of an 800px-wide 1600px-wide layout, or that an
     author's own `translate` pushes off an edge, is clipped just the same.
     This is the check behind "never clip": whatever kept the fit from
     taking effect, the slide then scrolls instead. One pixel of slack
     absorbs sub-pixel rounding. */
  function unionOverflows(elsArray) {
    var box = unionRect(elsArray);
    return box.top < -1 || box.left < -1 ||
      box.bottom > window.innerHeight + 1 || box.right > window.innerWidth + 1;
  }

  /* Inline properties that outrank the `[data-agnes-slide-scale]` rule: an
     author's inline value for either would silently cancel the scale. */
  var OVERRIDABLE_PROPS = ["transform", "transform-origin"];

  function transformValue(tx, ty, scale) {
    return "translate(" + tx + "px, " + ty + "px) scale(" + scale + ")";
  }

  /* Writes the presenter's transform onto one tracked element: the three
     custom properties the `[data-agnes-slide-scale]` rule reads, plus — on
     an element whose author inline `transform`/`transform-origin` would
     cancel that rule — the same values inline, `!important`. The serialized
     value is read back rather than assumed, so `restoreFit`'s comparison
     matches the browser's own normalisation. */
  function writeTransform(entry, tx, ty, scale) {
    var el = entry.el;
    var own = { "transform": transformValue(tx, ty, scale), "transform-origin": "top left" };
    el.style.setProperty("--agnes-present-scale", String(scale));
    el.style.setProperty("--agnes-present-tx", tx + "px");
    el.style.setProperty("--agnes-present-ty", ty + "px");
    entry.overrides.forEach(function (o) {
      el.style.setProperty(o.prop, own[o.prop], "important");
      o.own = el.style.getPropertyValue(o.prop);
    });
  }

  /* Fits the current slide — the UNION of `elsArray`'s boxes — into the
     FULL viewport (the toolbar overlays the slide rather than reserving
     space, see present.css). Must run with the presenting classes and the
     hidden markers already applied and the document at scroll (0, 0):
     `show()` guarantees that order, since measuring before hidden siblings
     collapse gives a box the slide leaves the moment the class lands.

     A union that is already inside the viewport, at its natural size and
     position, is left alone. Anything else — too big, OR merely positioned
     off an edge — is transformed:

       1. Every element first gets an identity transform (overriding an
          author inline one), and its LAYOUT box is measured: the
          transform-origin is the element's own top-left, so the geometry
          below needs the untransformed position.
       2. One scale `s` for the whole union (floored at MIN_SCALE) and one
          target corner T that centers the scaled union (top-anchored on an
          axis where it still exceeds the viewport — centering there would
          push its start out of reach).
       3. Each element is scaled about ITS OWN top-left `o`, so for the
          union to scale as one rigid picture (gaps included) about the
          union's corner `U`, element i needs its own translate:
            t_i = T - s*U - (1 - s)*o_i
          (a point p renders at o_i + t_i + s*(p - o_i), which for p = U is
          exactly T). A single shared translate would leave the gaps between
          stacked elements unscaled.

     Returns whether the rendered union still lies outside the viewport,
     which `show()` turns into scrolling instead of clipping. */
  function pageScale(width, height) {
    var padX = Math.max(24, window.innerWidth * 0.06);
    var padY = Math.max(24, window.innerHeight * 0.08);
    var grow = Math.min(MAX_SCALE, (window.innerWidth - 2 * padX) / width, (window.innerHeight - 2 * padY) / height);
    if (grow >= 1) { return grow; }
    if (width <= window.innerWidth && height <= window.innerHeight) { return 1; }
    return Math.min(1, window.innerWidth / width, window.innerHeight / height);
  }

  var BOXED_TAGS = { img: true, svg: true, canvas: true, video: true, iframe: true, table: true, pre: true, input: true, button: true, select: true, textarea: true };

  function contentRect(elsArray) {
    if (typeof document.createRange !== "function") { return unionRect(elsArray); }
    var box = { top: Infinity, bottom: -Infinity, left: Infinity, right: -Infinity };
    var sx = window.scrollX || 0;
    var sy = window.scrollY || 0;
    function add(rect) {
      if (!rect || (rect.width === 0 && rect.height === 0)) { return; }
      if (rect.top + sy < box.top) { box.top = rect.top + sy; }
      if (rect.bottom + sy > box.bottom) { box.bottom = rect.bottom + sy; }
      if (rect.left + sx < box.left) { box.left = rect.left + sx; }
      if (rect.right + sx > box.right) { box.right = rect.right + sx; }
    }
    function walk(node) {
      if (node.nodeType === 3) {
        if (!/\S/.test(node.nodeValue || "")) { return; }
        var range = document.createRange();
        range.selectNodeContents(node);
        var rects = range.getClientRects();
        for (var i = 0; i < rects.length; i++) { add(rects[i]); }
        return;
      }
      if (node.nodeType !== 1 || isChromeNode(node) || SKIP_TAGS[node.tagName.toLowerCase()]) { return; }
      if (BOXED_TAGS[node.tagName.toLowerCase()]) { add(node.getBoundingClientRect()); return; }
      for (var k = 0; k < node.childNodes.length; k++) { walk(node.childNodes[k]); }
    }
    elsArray.forEach(walk);
    return box.top === Infinity ? unionRect(elsArray) : box;
  }

  function contentOverflows(elsArray) {
    var box = contentRect(elsArray);
    return box.top < -1 || box.left < -1 ||
      box.bottom > window.innerHeight + 1 || box.right > window.innerWidth + 1;
  }

  var CANVAS_WIDTH = 1280;
  var CANVAS_MIN_WIDTH = 960;
  var CANVAS_GUTTER = 12;
  var CANVAS_MIN_SCALE = 0.15;
  var CANVAS_PROPS = ["width", "max-width", "min-width", "zoom"];

  function zoomValue(z) {
    return String(Math.round(z * 10000) / 10000);
  }

  function setCanvasZoom(entry, z) {
    entry.canvas.forEach(function (c) {
      if (c.prop !== "zoom") { return; }
      entry.el.style.setProperty("zoom", zoomValue(z), "important");
      c.own = entry.el.style.getPropertyValue("zoom");
    });
  }

  function clipsOwnContent(el, cs) {
    var clipY = cs.overflowY === "hidden" || cs.overflowY === "clip";
    var clipX = cs.overflowX === "hidden" || cs.overflowX === "clip";
    return (clipY && el.scrollHeight > el.clientHeight + 1) || (clipX && el.scrollWidth > el.clientWidth + 1);
  }

  var REPLACED_TAGS = { img: true, video: true, canvas: true, svg: true, iframe: true, picture: true, object: true, embed: true };

  function canvasShaped(el) {
    if (typeof window.getComputedStyle !== "function" || REPLACED_TAGS[el.tagName.toLowerCase()]) { return false; }
    var cs = window.getComputedStyle(el);
    return (!!cs.aspectRatio && cs.aspectRatio !== "auto") || clipsOwnContent(el, cs);
  }

  function currentIsCanvasShaped() {
    if (fittedTracked.some(function (t) { return !!t.canvas; })) { return true; }
    var kept = keptElementsFor(detection.slides[current]);
    return kept.length === 1 && zoomSupported() && canvasShaped(kept[0]);
  }

  function needsCanvasWidth(el) {
    var viewport = window.innerWidth;
    if (!viewport || viewport >= CANVAS_MIN_WIDTH || typeof window.getComputedStyle !== "function" || !zoomSupported()) { return false; }
    if (!canvasShaped(el)) { return false; }
    var width = el.getBoundingClientRect().width;
    return width >= viewport * 0.8 && width <= viewport + 1;
  }

  function widenCanvas(entry, viewportWidth, stackZoom) {
    var el = entry.el;
    var ratio = Math.min(1, el.getBoundingClientRect().width / viewportWidth);
    var maxWidth = String(window.getComputedStyle(el).maxWidth || "");
    var authorMax = /px$/.test(maxWidth) ? parseFloat(maxWidth) : NaN;
    var width = CANVAS_WIDTH * ratio;
    if (authorMax > viewportWidth && authorMax < width) { width = authorMax; }
    var target = Math.round(width) + "px";
    var values = { "width": target, "max-width": "none", "min-width": target };
    var footprint = Math.min(el.getBoundingClientRect().width, viewportWidth - 2 * CANVAS_GUTTER);
    values.zoom = stackZoom ? zoomValue(footprint / Math.round(width)) : "1";
    entry.canvas = CANVAS_PROPS.map(function (prop) {
      var saved = { prop: prop, authorValue: el.style.getPropertyValue(prop), authorPriority: el.style.getPropertyPriority(prop), own: null };
      el.style.setProperty(prop, values[prop], "important");
      saved.own = el.style.getPropertyValue(prop);
      return saved;
    });
  }

  function restoreCanvas(entry) {
    if (!entry.canvas) { return; }
    entry.canvas.forEach(function (c) {
      if (entry.el.style.getPropertyValue(c.prop) !== c.own || entry.el.style.getPropertyPriority(c.prop) !== "important") { return; }
      if (c.authorValue) {
        entry.el.style.setProperty(c.prop, c.authorValue, c.authorPriority);
      } else {
        entry.el.style.removeProperty(c.prop);
      }
    });
    entry.canvas = null;
  }

  function fitCanvas(el) {
    var availableWidth = window.innerWidth;
    var availableHeight = window.innerHeight;
    var entry = trackForFit(el);
    widenCanvas(entry, availableWidth, false);
    writeTransform(entry, 0, 0, 1);
    var natural = el.getBoundingClientRect();
    var scale = Math.max(CANVAS_MIN_SCALE, Math.min(1,
      (availableWidth - 2 * CANVAS_GUTTER) / natural.width,
      (availableHeight - 2 * CANVAS_GUTTER) / natural.height));
    setCanvasZoom(entry, scale);
    var zoomed = el.getBoundingClientRect();
    var targetLeft = Math.max(0, (availableWidth - zoomed.width) / 2);
    var targetTop = Math.max(0, (availableHeight - zoomed.height) / 2);
    writeTransform(entry, (targetLeft - zoomed.left) / scale, (targetTop - zoomed.top) / scale, 1);
    return unionOverflows([el]);
  }

  function trackForFit(el) {
    var entry = { el: el, style: el.getAttribute("style"), cssText: el.style.cssText, overrides: [], canvas: null };
    fittedTracked.push(entry);
    el.setAttribute("data-agnes-slide-scale", "");
    OVERRIDABLE_PROPS.forEach(function (prop) {
      var authorValue = el.style.getPropertyValue(prop);
      if (!authorValue) { return; }
      entry.overrides.push({ prop: prop, authorValue: authorValue, authorPriority: el.style.getPropertyPriority(prop), own: null });
    });
    return entry;
  }

  function fitElements(elsArray, page) {
    restoreFit();
    if (!elsArray.length) { return false; }
    if (elsArray.length === 1 && needsCanvasWidth(elsArray[0])) { return fitCanvas(elsArray[0]); }
    if (!page && !unionOverflows(elsArray)) { return false; }
    elsArray.forEach(function (el) {
      var entry = { el: el, style: el.getAttribute("style"), cssText: el.style.cssText, overrides: [], canvas: null };
      fittedTracked.push(entry);
      el.setAttribute("data-agnes-slide-scale", "");
      /* An author inline value beats the stylesheet rule, so the
         presenter's own goes inline too, remembering the author's for
         `restoreFit`. */
      OVERRIDABLE_PROPS.forEach(function (prop) {
        var authorValue = el.style.getPropertyValue(prop);
        if (!authorValue) { return; }
        entry.overrides.push({
          prop: prop,
          authorValue: authorValue,
          authorPriority: el.style.getPropertyPriority(prop),
          own: null
        });
      });
      writeTransform(entry, 0, 0, 1);
    });
    var sx = window.scrollX || 0;
    var sy = window.scrollY || 0;
    var origins = fittedTracked.map(function (t) {
      var r = t.el.getBoundingClientRect();
      return { left: r.left + sx, top: r.top + sy };
    });
    var box = page ? contentRect(elsArray) : unionRect(elsArray);
    var height = box.bottom - box.top;
    var width = box.right - box.left;
    var availableHeight = window.innerHeight;
    var availableWidth = window.innerWidth;
    if (height <= 0 || width <= 0) { restoreFit(); return false; }
    var scale = Math.max(MIN_SCALE, page ? pageScale(width, height) : Math.min(1, availableHeight / height, availableWidth / width));
    var targetLeft = width * scale > availableWidth ? 0 : (availableWidth - width * scale) / 2;
    var targetTop = height * scale > availableHeight ? 0 : (availableHeight - height * scale) / 2;
    fittedTracked.forEach(function (t, i) {
      var tx = targetLeft - scale * box.left - (1 - scale) * origins[i].left;
      var ty = targetTop - scale * box.top - (1 - scale) * origins[i].top;
      writeTransform(t, tx, ty, scale);
    });
    return page ? contentOverflows(elsArray) : unionOverflows(elsArray);
  }

  /* Sets `<html>`'s presentation classes on top of whatever is there right
     now, touching only the presenter's own tokens — a class the author's
     own script toggles on `<html>` while presenting is left exactly as the
     author set it. */
  var OWN_HTML_CLASSES = ["agnes-presenting", "agnes-present-scroll"];

  function applyHtmlClasses(scrolling) {
    var list = document.documentElement.classList;
    list.add("agnes-presenting");
    if (scrolling) { list.add("agnes-present-scroll"); } else { list.remove("agnes-present-scroll"); }
  }

  var stacked = false;
  var hint = null;
  var hintOffered = false;
  var laidOutAt = 0;
  var jumpedTo = null;
  var hintTimer = null;
  var HINT_MS = 6000;

  function isPortraitPhone() {
    return window.innerWidth < CANVAS_MIN_WIDTH && window.innerHeight > window.innerWidth;
  }

  function zoomSupported() {
    var api = window.CSS;
    return !!api && typeof api.supports === "function" && api.supports("zoom", "0.5");
  }

  function slideElement(slide) {
    var kept = keptElementsFor(slide);
    return kept.length === 1 ? kept[0] : null;
  }

  function canStack() {
    if (!isPortraitPhone() || detection.rule === "single" || detection.slides.length < 2) { return false; }
    restoreFit();
    clearCurrent();
    clearHidden();
    applyHtmlClasses(false);
    var previousBottom = -Infinity;
    return detection.slides.every(function (slide) {
      var slideEl = slideElement(slide);
      if (!slideEl || !needsCanvasWidth(slideEl) || scrollsInsideBox(slideEl)) { return false; }
      var rect = slideEl.getBoundingClientRect();
      if (rect.height <= 0 || rect.top < previousBottom - 1) { return false; }
      previousBottom = rect.bottom;
      return true;
    });
  }

  function scrollsInsideBox(el) {
    for (var node = el.parentNode; node && node.nodeType === 1 && node !== document.body && node !== document.documentElement; node = node.parentNode) {
      var overflowY = window.getComputedStyle(node).overflowY;
      if (overflowY === "auto" || overflowY === "scroll" || overflowY === "hidden" || overflowY === "clip") { return true; }
    }
    return false;
  }

  function layoutStacked() {
    restoreFit();
    var viewportWidth = window.innerWidth;
    var entries = detection.slides.map(slideElement).map(function (slideEl) {
      return { el: slideEl, style: slideEl.getAttribute("style"), cssText: slideEl.style.cssText, overrides: [], canvas: null };
    });
    entries.forEach(function (entry) {
      widenCanvas(entry, viewportWidth, true);
      fittedTracked.push(entry);
    });
    stacked = true;
    applyHtmlClasses(true);
  }

  function jumpTo(index) {
    jumpedTo = index;
    var slideEl = slideElement(detection.slides[index]);
    if (!slideEl) { return; }
    var top = slideEl.getBoundingClientRect().top + (window.scrollY || 0) - CANVAS_GUTTER;
    window.scrollTo(0, Math.max(0, top));
  }

  function setCurrent(index) {
    if (index === current) { return; }
    current = index;
    renderChrome();
    history.replaceState(history.state, "", "#present=" + (current + 1));
  }

  function onStackedScroll() {
    if (!active || !stacked) { return; }
    var found = 0;
    detection.slides.forEach(function (slide, index) {
      var slideEl = slideElement(slide);
      if (!slideEl) { return; }
      var rect = slideEl.getBoundingClientRect();
      if (rect.top <= rect.height / 2) { found = index; }
    });
    var page = document.documentElement;
    var atEnd = (window.scrollY || 0) + window.innerHeight >= Math.max(page.scrollHeight || 0, document.body ? document.body.scrollHeight || 0 : 0) - 2;
    if (atEnd && jumpedTo !== null && jumpedTo > found) { found = jumpedTo; } else { jumpedTo = null; }
    setCurrent(found);
  }

  function hideHint() {
    if (hintTimer) { window.clearTimeout(hintTimer); hintTimer = null; }
    if (hint && hint.parentNode) { hint.parentNode.removeChild(hint); }
    hint = null;
  }

  function offerRotateHint() {
    if (hintOffered || !isPortraitPhone()) { return; }
    hintOffered = true;
    hint = el("div", "agnes-present-hint");
    hint.setAttribute("data-agnes-chrome", "");
    hint.setAttribute("role", "status");
    var icon = el("span", "agnes-present-hint-icon", "\u21BB");
    icon.setAttribute("aria-hidden", "true");
    hint.appendChild(icon);
    hint.appendChild(el("span", null, "Turn your phone for a bigger view"));
    var close = el("button", null, "\u00D7");
    close.type = "button";
    close.setAttribute("aria-label", "Dismiss");
    close.addEventListener("click", hideHint);
    hint.appendChild(close);
    (document.body || document.documentElement).appendChild(hint);
    hintTimer = window.setTimeout(hideHint, HINT_MS);
  }

  function show(i) {
    if (!detection || !detection.slides.length) { return; }
    current = Math.max(0, Math.min(i, detection.slides.length - 1));
    laidOutAt = window.innerWidth;
    if (stacked && isPortraitPhone()) {
      jumpTo(current);
      renderChrome();
      history.replaceState(history.state, "", "#present=" + (current + 1));
      return;
    }
    if (canStack()) {
      layoutStacked();
      jumpTo(current);
      renderChrome();
      history.replaceState(history.state, "", "#present=" + (current + 1));
      offerRotateHint();
      return;
    }
    stacked = false;
    clearHidden();
    clearCurrent();
    restoreFit();
    var slide = detection.slides[current];
    if (detection.rule === "explicit") {
      showExplicitPath(elements[slide.nodeIndexes[0]]);
    } else if (detection.rule !== "single") {
      showDepthZeroRange(slide);
    }
    /* Layout first, measurement second: the presenting class is what
       collapses the hidden siblings (`display: none`), so the slide only
       reaches its presented position once it is on — and at scroll (0, 0).
       `fitElements` (via `refitCurrent`) measures after both. */
    applyHtmlClasses(false);
    if (detection.rule === "explicit") {
      var markNow = elements[slide.nodeIndexes[0]];
      hiddenOnPath(markNow).forEach(function (el) {
        forcedDisplay.push({
          el: el,
          hadStyle: el.hasAttribute("style"),
          value: el.style.getPropertyValue("display"),
          priority: el.style.getPropertyPriority("display")
        });
        el.style.setProperty("display", "block", "important");
      });
    }
    window.scrollTo(0, 0);
    refitCurrent();
    renderChrome();
    if (fittedTracked.some(function (t) { return !!t.canvas; })) { offerRotateHint(); }
    /* Pass the document's own `history.state` through — `null` would wipe
       whatever the author's script stored there on every slide change. */
    history.replaceState(history.state, "", "#present=" + (current + 1));
    window.dispatchEvent(new Event("resize"));
  }

  /* The debounced `resize` handler: re-fits the CURRENT slide only — no
     re-detection, no `resize` re-dispatch (which would loop back into this
     same listener). */
  function refitCurrent() {
    if (!active || !detection) { return; }
    var slide = detection.slides[current];
    /* The scroll class is dropped before measuring, so a scrollbar left by
       the previous fit does not narrow the viewport being fitted to. */
    applyHtmlClasses(false);
    var kept = keptElementsFor(slide);
    var box = kept.length ? unionRect(kept) : null;
    if (detection.rule === "single" && (!box || box.bottom - box.top > window.innerHeight)) {
      restoreFit();
      applyHtmlClasses(true);
      return;
    }
    applyHtmlClasses(fitElements(kept, detection.rule !== "explicit"));
  }

  function onWindowResize() {
    if (resizeTimer) { window.clearTimeout(resizeTimer); }
    resizeTimer = window.setTimeout(function () {
      resizeTimer = null;
      var widthChanged = window.innerWidth !== laidOutAt;
      laidOutAt = window.innerWidth;
      if (!isPortraitPhone()) { hideHint(); }
      if (widthChanged && active && detection && (stacked || currentIsCanvasShaped())) {
        stacked = false;
        restoreFit();
        show(current);
        return;
      }
      if (stacked) { return; }
      refitCurrent();
    }, RESIZE_DEBOUNCE_MS);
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

  var prevBtn = null;

  function buildChrome() {
    chromeEl = el("div", "agnes-present-chrome");
    chromeEl.setAttribute("data-agnes-chrome", "");
    chromeEl.setAttribute("role", "toolbar");
    chromeEl.setAttribute("aria-label", "Presentation controls");

    prevBtn = el("button", "agnes-present-icon", "\u2039");
    prevBtn.setAttribute("aria-label", "Previous slide");
    prevBtn.title = "Previous slide";
    prevBtn.type = "button";
    prevBtn.addEventListener("click", prev);

    counterEl = el("span", "agnes-present-counter", "");

    var nextBtn = el("button", "agnes-present-icon", "\u203A");
    nextBtn.setAttribute("aria-label", "Next slide");
    nextBtn.title = "Next slide";
    nextBtn.type = "button";
    nextBtn.addEventListener("click", next);

    listBtn = el("button", null, "Slides");
    listBtn.type = "button";
    listBtn.setAttribute("aria-haspopup", "true");
    listBtn.setAttribute("aria-expanded", "false");
    listBtn.addEventListener("click", function () { toggleList(); });
    if (detection.slides.length < 2) { listBtn.hidden = true; }

    var spacer = el("span", "agnes-present-spacer", "");
    fsSpacer = spacer;

    fsBtn = el("button", null, "Full screen");
    fsBtn.type = "button";
    fsBtn.addEventListener("click", toggleFullscreen);
    syncFullscreenButton();

    var exitBtn = el("button", null, "Exit");
    exitBtn.type = "button";
    exitBtn.title = "Exit (Esc)";
    exitBtn.addEventListener("click", exit);

    chromeEl.appendChild(prevBtn);
    chromeEl.appendChild(counterEl);
    chromeEl.appendChild(nextBtn);
    chromeEl.appendChild(listBtn);
    chromeEl.appendChild(spacer);
    chromeEl.appendChild(fsBtn);
    if (!parentEntry) { chromeEl.appendChild(exitBtn); }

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
    showToolbar(); // opening/closing the list is activity, and the list stays reachable while open
  }

  function destroyChrome() {
    if (chromeEl && chromeEl.parentNode) { chromeEl.parentNode.removeChild(chromeEl); }
    if (listEl && listEl.parentNode) { listEl.parentNode.removeChild(listEl); }
    chromeEl = null;
    listEl = null;
    listBtn = null;
    fsBtn = null;
    fsSpacer = null;
    counterEl = null;
    prevBtn = null;
  }

  /* Whether the toolbar (or its open slide list) currently holds focus —
     `scheduleHide` never hides it in that case, and the Tab trap must be
     able to find its controls even while auto-hidden (see `onKeydown`,
     which calls `showToolbar` on every keypress before `trapTab` runs). */
  function chromeHasFocus() {
    var target = document.activeElement;
    if (!target) { return false; }
    if (chromeEl && chromeEl.contains(target)) { return true; }
    if (listEl && !listEl.hidden && listEl.contains(target)) { return true; }
    return false;
  }

  /* Auto-hide (design fix): the toolbar is shown on entry and on any
     pointer movement or key press, and hides itself again after
     `HIDE_DELAY_MS` of inactivity — never while it (or the open slide
     list) has focus, and never while the slide list is open. */
  function scheduleHide() {
    if (hideTimer) { window.clearTimeout(hideTimer); hideTimer = null; }
    hideTimer = window.setTimeout(function () {
      hideTimer = null;
      if (!active || !chromeEl) { return; }
      if (chromeHasFocus()) { return; }
      if (listEl && !listEl.hidden) { return; }
      chromeEl.hidden = true;
    }, HIDE_DELAY_MS);
  }

  function showToolbar() {
    if (!active || !chromeEl) { return; }
    chromeEl.hidden = false;
    scheduleHide();
  }

  function onPointerActivity() {
    if (!active) { return; }
    showToolbar();
  }

  function onChromeFocusIn(ev) {
    if (!active) { return; }
    if ((chromeEl && chromeEl.contains(ev.target)) || (listEl && listEl.contains(ev.target))) {
      showToolbar();
    }
  }

  /* Toggles full screen rather than only ever requesting it, and never
     hides the button on success — only when the API is unsupported or a
     request is refused, so a reader who exits full screen with Esc/F11
     still has a button to get back in. `onFullscreenChange` keeps its
     label in sync either way. */
  function syncFullscreenButton() {
    if (!fsBtn) { return; }
    fsBtn.hidden = !document.fullscreenEnabled || (hostFull && !document.fullscreenElement);
    if (fsSpacer) { fsSpacer.hidden = fsBtn.hidden && parentEntry; }
  }

  function toggleFullscreen() {
    if (document.fullscreenElement) {
      document.exitFullscreen();
      return;
    }
    if (!document.documentElement.requestFullscreen) { fsBtn.hidden = true; return; }
    document.documentElement.requestFullscreen().catch(function () {
      if (fsBtn) { fsBtn.hidden = true; }
    });
  }

  function onFullscreenChange() {
    if (!fsBtn) { return; }
    fsBtn.textContent = document.fullscreenElement ? "Exit full screen" : "Full screen";
  }

  function menuPanel() {
    return document.getElementById("pubmenu-panel");
  }

  function menuIsOpen() {
    var panel = menuPanel();
    return !!(panel && !panel.hidden);
  }

  function isTypingTarget(target) {
    if (!target) { return false; }
    var tag = target.tagName ? target.tagName.toLowerCase() : "";
    if (tag === "input" || tag === "textarea" || tag === "select") { return true; }
    return !!target.isContentEditable;
  }

  /* Every focusable control in the chrome, and in the slide list when it is
     open — `onKeydown`'s Tab trap cycles within exactly this set. */
  function focusableChromeElements() {
    var roots = [];
    if (chromeEl) { roots.push(chromeEl); }
    if (listEl && !listEl.hidden) { roots.push(listEl); }
    var out = [];
    roots.forEach(function (root) {
      var found = root.querySelectorAll("button, [href], input, select, textarea, [tabindex]:not([tabindex='-1'])");
      for (var i = 0; i < found.length; i++) {
        if (!found[i].hidden && !found[i].disabled) { out.push(found[i]); }
      }
    });
    return out;
  }

  function trapTab(ev) {
    var focusables = focusableChromeElements();
    if (!focusables.length) { return; }
    var idx = focusables.indexOf(document.activeElement);
    if (ev.shiftKey) {
      if (idx <= 0) { ev.preventDefault(); focusables[focusables.length - 1].focus(); }
    } else if (idx === -1 || idx === focusables.length - 1) {
      ev.preventDefault();
      focusables[0].focus();
    }
  }

  function onKeydown(ev) {
    if (!active) { return; }
    showToolbar(); // any key press is activity — un-hides before the Tab trap looks for focusables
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
    if (ev.key === "Tab") { trapTab(ev); return; }
    if (isTypingTarget(ev.target)) { return; }
    if (ev.key === " " && ev.target && ev.target.tagName === "BUTTON") { return; } // let the button activate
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
    originalHash = window.location.hash;
    htmlOriginalClass = document.documentElement.getAttribute("class");
    active = true;
    restoreFocus = document.activeElement;

    buildChrome();
    if (window.AgnesStatusBar && typeof window.AgnesStatusBar.collapse === "function") {
      window.AgnesStatusBar.collapse(true);
    }

    var startIndex = typeof startAt === "number" && !isNaN(startAt) ? startAt - 1 : 0;
    show(startIndex);
    /* No autofocus into the toolbar here (unlike the reader menu's own
       dialog pattern): every navigation key already works from the
       document-level `onKeydown` regardless of focus, and starting with
       nothing focused inside the toolbar is what lets it auto-hide after
       entry — an initial `prevBtn.focus()` would satisfy "never hidden
       while it has focus" forever, since nothing else moves focus away on
       its own. Tab still reaches it: `trapTab` sends focus to the first
       control when nothing in the toolbar currently has it. */
    document.addEventListener("keydown", onKeydown, true);
    document.addEventListener("fullscreenchange", onFullscreenChange);
    window.addEventListener("resize", onWindowResize);
    window.addEventListener("scroll", onStackedScroll);
    document.addEventListener("mousemove", onPointerActivity);
    document.addEventListener("pointermove", onPointerActivity);
    document.addEventListener("focusin", onChromeFocusIn);
    showToolbar();
  }

  function exit() {
    if (!active) { return; }
    active = false;
    hostFull = false;
    document.removeEventListener("keydown", onKeydown, true);
    document.removeEventListener("fullscreenchange", onFullscreenChange);
    window.removeEventListener("resize", onWindowResize);
    window.removeEventListener("scroll", onStackedScroll);
    document.removeEventListener("mousemove", onPointerActivity);
    document.removeEventListener("pointermove", onPointerActivity);
    document.removeEventListener("focusin", onChromeFocusIn);
    if (resizeTimer) { window.clearTimeout(resizeTimer); resizeTimer = null; }
    if (hideTimer) { window.clearTimeout(hideTimer); hideTimer = null; }
    if (document.fullscreenElement) { document.exitFullscreen(); }
    stacked = false;
    hideHint();
    clearHidden();
    clearCurrent();
    restoreFit();
    unwrapBareDepthZeroText();
    destroyChrome();
    /* Strip only the presenter's own tokens; the entry-time string comes
       back byte for byte only when the author changed nothing else. */
    var htmlClass = window.AgnesSlideModel.classAttrWithout(
      htmlOriginalClass, document.documentElement.getAttribute("class"), OWN_HTML_CLASSES);
    if (htmlClass === null) { document.documentElement.removeAttribute("class"); } else { document.documentElement.setAttribute("class", htmlClass); }
    /* Leave the reader where they came from: `/p/abc#methodology` comes back
       to `#methodology`. A `#present[=N]` entry hash is dropped instead, or
       the next `hashchange`/reload would re-enter the presentation. */
    var restoredHash = originalHash && !HASH_RE.test(originalHash) ? originalHash : "";
    history.replaceState(history.state, "", window.location.pathname + window.location.search + restoredHash);
    originalHash = "";
    window.scrollTo(0, savedScrollY);
    if (window.AgnesStatusBar && typeof window.AgnesStatusBar.collapse === "function") {
      window.AgnesStatusBar.collapse(false);
    }
    if (restoreFocus && restoreFocus.focus) { restoreFocus.focus(); }
    descriptors = null;
    elements = null;
    detection = null;
    depthZeroIndexes = null;
    htmlOriginalClass = null;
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
    if (!active) { hostFull = !!(ev && ev.detail && ev.detail.full === true); }
    enter(slide);
  });

  document.addEventListener("agnes:present-screen", function (ev) {
    hostFull = !!(ev && ev.detail && ev.detail.full === true);
    syncFullscreenButton();
  });

  var HASH_RE = /^#present(?:=(\d+))?$/;

  window.AgnesPresent = {
    hidesOwnSlides: documentHidesItsOwnSlides,
    state: function () {
      return { active: active, slide: active ? current + 1 : 0, total: active && detection ? detection.slides.length : 0 };
    }
  };

  /* Deferred to `load`: entering at parse time would build the slide model
     before an author's own scripts (Mermaid, charts) have rendered their
     content, and a slide would be measured/hidden on stale DOM. */
  function tryHashEntry() {
    var match = HASH_RE.exec(window.location.hash);
    if (match) { enter(match[1] ? parseInt(match[1], 10) : undefined); }
  }
  /* The ONE-TIME initial entry: the hash (an explicit link) wins over
     `presentation="start"`, and the auto-start itself only ever runs here --
     never from `hashchange` -- so leaving the presentation (Exit/Esc, which
     clears the hash via `history.replaceState` rather than firing
     `hashchange`) does not re-enter until the page is reloaded. */
  function tryInitialEntry() {
    var match = HASH_RE.exec(window.location.hash);
    if (match) {
      enter(match[1] ? parseInt(match[1], 10) : undefined);
    } else if (presentationMode === "start" && !documentHidesItsOwnSlides()) {
      enter();
    }
  }
  if (parentEntry) { return; }
  if (document.readyState === "complete") {
    tryInitialEntry();
  } else {
    window.addEventListener("load", tryInitialEntry);
  }
  // Setting #present[=N] on an ALREADY-open page (e.g. a reader pasting a
  // link, or "back"/"forward" through presenter history) must also enter
  // or re-page -- `enter()` itself already no-ops into a page jump when
  // `active` is true.
  window.addEventListener("hashchange", tryHashEntry);
})();
