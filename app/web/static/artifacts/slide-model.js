/* slide-model.js — the DOM-free half of presentation mode (design spec §3).
 *
 * Detection and hiding use the same model. `present.js` (the DOM half) walks
 * the content root, builds one descriptor per node in document order —
 * `{kind: "element"|"text", tag, level, isSlide, depth, parentIndex, text}`,
 * `depth` 0 meaning a direct child of the content root — and calls
 * `detect(nodes)` here. tests/test_artifacts_slide_model.py runs this file
 * under node (tests/_slide_model_js.py, the tests/_transcript_js.py
 * pattern), so this stays free of `document`/`window`.
 *
 * The first rule that yields at least 2 slides wins:
 *   1. Explicit marks (`isSlide`), at any depth, none nested in another.
 *      Nested marks make rule 1 inapplicable — it falls through to 2/3 — so
 *      an author document that already uses `.slide` for something
 *      unrelated (a carousel nested inside a real slide) never collapses to
 *      one hidden page.
 *   2. Depth-0 `<hr>` runs.
 *   3. Depth-0 headings, at the highest level (numerically lowest) that
 *      occurs more than once, else the highest level after the first
 *      heading (a title followed by sections). Content before the first such
 *      heading is its own, first slide (a "preamble"), dropped when empty.
 *   4. Otherwise one slide covering the whole document.
 */
(function (global) {
  "use strict";

  var HEADING_RE = /^h[1-6]$/;

  function headingLevel(n) {
    if (n.kind !== "element" || !n.tag || !HEADING_RE.test(n.tag)) { return null; }
    return typeof n.level === "number" ? n.level : parseInt(n.tag.slice(1), 10);
  }

  /* First heading-tag node's own `.text` among `indexes`, else null. */
  function titleFor(nodes, indexes) {
    for (var i = 0; i < indexes.length; i++) {
      var n = nodes[indexes[i]];
      if (headingLevel(n) !== null) {
        return n.text == null ? null : n.text;
      }
    }
    return null;
  }

  function isDescendant(nodes, idx, ancestorIdx) {
    var cur = nodes[idx].parentIndex;
    while (cur !== null && cur !== undefined) {
      if (cur === ancestorIdx) { return true; }
      cur = nodes[cur].parentIndex;
    }
    return false;
  }

  /* Rule 1: explicit marks, none nested in another. */
  function detectExplicit(nodes) {
    var marks = [];
    for (var i = 0; i < nodes.length; i++) {
      if (nodes[i].isSlide) { marks.push(i); }
    }
    if (marks.length < 2) { return null; }
    for (i = 0; i < marks.length; i++) {
      for (var j = 0; j < marks.length; j++) {
        if (i !== j && isDescendant(nodes, marks[i], marks[j])) {
          return null; // a mark nested in another mark: fall through
        }
      }
    }
    var slides = marks.map(function (markIdx) {
      var subtree = [markIdx];
      for (var k = 0; k < nodes.length; k++) {
        if (k !== markIdx && isDescendant(nodes, k, markIdx)) { subtree.push(k); }
      }
      subtree.sort(function (a, b) { return a - b; });
      return { nodeIndexes: subtree, title: titleFor(nodes, subtree) };
    });
    return { rule: "explicit", slides: slides };
  }

  /* Depth-0 node indexes, document order. */
  function depthZero(nodes) {
    var out = [];
    for (var i = 0; i < nodes.length; i++) {
      if (nodes[i].depth === 0) { out.push(i); }
    }
    return out;
  }

  /* Contiguous document-order slice, from `startIdx` (inclusive) up to but
     excluding `endIdx` (or the end of `nodes` when `endIdx` is null). Picks
     up every node in that document-order range regardless of depth, which is
     what lets a nested heading still be found for a slide's title. */
  function slice(nodes, startIdx, endIdx) {
    var out = [];
    var stop = endIdx === null ? nodes.length : endIdx;
    for (var i = startIdx; i < stop; i++) { out.push(i); }
    return out;
  }

  /* Rule 2: depth-0 `<hr>` runs. */
  function detectHr(nodes) {
    var zero = depthZero(nodes);
    var hrPositions = zero.filter(function (i) {
      return nodes[i].kind === "element" && nodes[i].tag === "hr";
    });
    if (hrPositions.length < 1) { return null; }
    var boundaries = hrPositions.slice();
    var groups = [];
    var start = 0;
    for (var b = 0; b < boundaries.length; b++) {
      var hrIdx = boundaries[b];
      var before = slice(nodes, start, hrIdx);
      if (before.length) { groups.push(before); }
      start = hrIdx + 1;
    }
    var after = slice(nodes, start, null);
    if (after.length) { groups.push(after); }
    if (groups.length < 2) { return null; }
    return {
      rule: "hr",
      slides: groups.map(function (g) { return { nodeIndexes: g, title: titleFor(nodes, g) }; }),
    };
  }

  /* Rule 3: depth-0 headings, highest (numerically lowest) level repeated. */
  function detectHeading(nodes) {
    var zero = depthZero(nodes);
    var counts = {};
    zero.forEach(function (i) {
      var lvl = headingLevel(nodes[i]);
      if (lvl !== null) { counts[lvl] = (counts[lvl] || 0) + 1; }
    });
    var levels = Object.keys(counts).map(Number).sort(function (a, b) { return a - b; });
    var splitLevel = null;
    for (var l = 0; l < levels.length; l++) {
      if (counts[levels[l]] > 1) { splitLevel = levels[l]; break; }
    }
    if (splitLevel === null) {
      var later = zero.map(function (i) { return headingLevel(nodes[i]); })
        .filter(function (lvl) { return lvl !== null; })
        .slice(1);
      if (later.length) { splitLevel = Math.min.apply(null, later); }
    }
    if (splitLevel === null) { return null; }
    var boundaries = zero.filter(function (i) { return headingLevel(nodes[i]) === splitLevel; });
    var groups = [];
    var preambleEnd = boundaries[0];
    var preamble = slice(nodes, 0, preambleEnd);
    if (preamble.length) { groups.push(preamble); }
    for (var b = 0; b < boundaries.length; b++) {
      var end = b + 1 < boundaries.length ? boundaries[b + 1] : null;
      groups.push(slice(nodes, boundaries[b], end));
    }
    if (groups.length < 2) { return null; }
    return {
      rule: "heading",
      slides: groups.map(function (g) { return { nodeIndexes: g, title: titleFor(nodes, g) }; }),
    };
  }

  /* Rule 4: everything is one slide. */
  function detectSingle(nodes) {
    var all = slice(nodes, 0, null);
    return { rule: "single", slides: [{ nodeIndexes: all, title: titleFor(nodes, all) }] };
  }

  function detect(nodes) {
    return detectExplicit(nodes) || detectHr(nodes) || detectHeading(nodes) || detectSingle(nodes);
  }

  /* --- DOM-free helpers present.js delegates to ------------------------- */

  /* Which element the slide walk starts from, given how many `<article>`
     and `<main>` elements (Agnes chrome excluded) the document has: a
     single `article` wins even inside a single `main` (`<main><article>`
     is the common shape), then a single `main`, else `<body>`. */
  function pickRootTag(counts) {
    if (counts.article === 1) { return "article"; }
    if (counts.main === 1) { return "main"; }
    return "body";
  }

  var CONTAINER_TAGS = { div: true, section: true, main: true, article: true };
  var NEVER_RENDERED = { script: true, style: true, template: true, noscript: true };

  /* True when a child descriptor `{kind, tag, chrome, empty, text}` carries
     content of its own: a non-whitespace text node, or an element that is
     neither Agnes chrome, a never-rendered tag, nor empty (no rendered
     content of its own — see `empty` below). */
  function isContentChild(c) {
    if (c.kind === "text") { return !!(c.text && /\S/.test(c.text)); }
    if (c.kind !== "element") { return false; }
    if (c.chrome || NEVER_RENDERED[c.tag]) { return false; }
    return !c.empty;
  }

  /* Given a level's children descriptors and the index of the one child
     that leads toward a candidate content root (an `<article>`/`<main>`
     picked by `pickRootTag`, or a wrapper `singleContainerChild` is about
     to descend into), true when every OTHER child at this level carries no
     content of its own. Narrowing to `targetIndex` is safe exactly when
     this holds at every level between the document root and the
     candidate — a sibling like `<header>Overview</header>` blocks it, an
     empty or chrome-only one does not. */
  function siblingsAreContentFree(children, targetIndex) {
    for (var i = 0; i < children.length; i++) {
      if (i === targetIndex) { continue; }
      if (isContentChild(children[i])) { return false; }
    }
    return true;
  }

  /* Given the current root's child nodes as `{kind, tag, chrome, isSlide,
     text}`, returns the index of the one child the walk should descend
     into — a generic wrapper `<div>`/`<section>`/`<main>`/`<article>` that
     is the root's ONLY meaningful child (Agnes chrome, never-rendered
     elements and whitespace text ignored) — or -1 when the root is already
     where the content starts. A lone explicit slide mark is not descended
     into: it is one slide, not a wrapper to split. */
  function singleContainerChild(children) {
    var found = -1;
    for (var i = 0; i < children.length; i++) {
      var c = children[i];
      if (c.kind === "text") {
        if (c.text && /\S/.test(c.text)) { return -1; }
        continue;
      }
      if (c.chrome || NEVER_RENDERED[c.tag]) { continue; }
      if (found !== -1) { return -1; }
      found = i;
    }
    if (found === -1) { return -1; }
    var only = children[found];
    return CONTAINER_TAGS[only.tag] && !only.isSlide ? found : -1;
  }

  /* The `class` attribute to leave on `<html>` on exit: the CURRENT value
     minus only the presenter's own tokens, so a class the author's script
     toggled while presenting survives. When what remains is exactly the
     entry-time token list, the entry-time string itself (or its absence,
     `null`) comes back, byte for byte. */
  function classAttrWithout(original, current, ownTokens) {
    var own = {};
    ownTokens.forEach(function (t) { own[t] = true; });
    var remaining = (current || "").split(/\s+/).filter(function (t) { return t && !own[t]; });
    var before = (original || "").split(/\s+/).filter(Boolean);
    if (remaining.join(" ") === before.join(" ")) { return original; }
    return remaining.join(" ");
  }

  global.AgnesSlideModel = {
    detect: detect,
    pickRootTag: pickRootTag,
    singleContainerChild: singleContainerChild,
    siblingsAreContentFree: siblingsAreContentFree,
    classAttrWithout: classAttrWithout
  };
})(typeof window !== "undefined" ? window : globalThis);
