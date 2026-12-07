/* The annotation layer inside the review frame (spec §8.4).
 *
 * WHERE THIS RUNS. Appended by the reader router to the document served at
 * `/p/{share_id}/review/frame`, which the review page embeds in
 * `<iframe sandbox="allow-scripts allow-popups allow-popups-to-escape-sandbox">`.
 * No `allow-same-origin`, so this code runs in an OPAQUE origin: it cannot
 * read the review page's DOM, its cookies, its storage or the reader session
 * the page holds. Its only channel out is `postMessage`, and the only thing it
 * can put on that channel is a proposed quote from the document it is already in.
 *
 * WHAT THE PARENT MUST ASSUME. Everything here is untrusted: this file ships
 * with Agnes, but the document it is appended to is author-controlled and may
 * override `document.createTreeWalker`, `getSelection`, `parent` or anything
 * else before this runs. So the parent schema-validates every message, never
 * renders a byte of it as HTML, and — the part that actually matters — the
 * SERVER re-verifies that `selector.exact` occurs in the referenced version's
 * text before a thread is created (`ArtifactsService.create_comment`). A
 * malicious author script can at worst propose a wrong quote from its own
 * document; it cannot post a comment, read the reader session, or reach the
 * parent.
 *
 * `data-origin` is why the target origin is not `"*"`: the parent's origin is
 * the artifacts host, the router knows it, and naming it means a nested
 * embedding cannot receive selections meant for the review page. When the
 * attribute is absent the script stays silent rather than broadcasting.
 *
 * Messages out: `pub-ready`, `pub-select` ({exact, prefix, suffix}),
 * `pub-open` (a highlight was clicked), `pub-anchored` (which thread ids
 * actually matched this rendering), `pub-scroll` (offset, so the parent can
 * tell whether swapping in a new version would yank the reader).
 * Messages in: `pub-anchors` (the quotes to highlight).
 */
(function () {
  "use strict";

  var script = document.currentScript;
  var ORIGIN = script ? String(script.getAttribute("data-origin") || "") : "";
  if (!ORIGIN) { return; }
  var VIEWER = !!script && script.getAttribute("data-mode") === "viewer";
  var PAGE = VIEWER ? String(script.getAttribute("data-page") || "") : "";
  if (!/^[A-Za-z0-9_-]{1,128}$/.test(PAGE)) { PAGE = ""; }
  var SIMILAR_TOKEN = VIEWER && !PAGE ? String(script.getAttribute("data-similar-token") || "") : "";
  var SIMILAR_SHARE = String(script.getAttribute("data-share") || "");
  var SIMILAR_VERSION = String(script.getAttribute("data-version") || "");
  if (!/^[A-Za-z0-9._-]{1,4096}$/.test(SIMILAR_TOKEN) || !/^[A-Za-z0-9_-]{1,128}$/.test(SIMILAR_SHARE) ||
      !/^[1-9][0-9]{0,8}$/.test(SIMILAR_VERSION) || typeof window.fetch !== "function") {
    SIMILAR_TOKEN = "";
  }

  var MAX_EXACT = 2000;
  var MAX_COPY = 100000;
  var CTX = 32;
  var ATTR = "data-pub-tid";
  var SVG_NS = "http://www.w3.org/2000/svg";
  var SVG_TEXT = { text: true, tspan: true, textPath: true, a: true };
  var MARKS = "mark[" + ATTR + "],tspan[" + ATTR + "]";
  var RUN_TAG = "pub-run";
  var runs = [];
  var SCROLL_THROTTLE_MS = 200;
  var SELECTION_DEBOUNCE_MS = 350;

  var style = document.createElement("style");
  style.textContent = ":root{--pub-hl:250,204,21;--pub-ink:18,20,42;--pub-paper:255,255,255;--pub-shade:0,0,0;" +
    "--pub-radius:999px;--pub-hl-edge:212,114,6;--pub-edit:37,99,235;--pub-box:255,255,255;--pub-box-ink:18,20,42;--pub-box-muted:90,96,110;" +
    "--pub-box-line:226,228,234;--pub-box-link:29,78,216}" +
    "@media (prefers-color-scheme: dark){:root{--pub-box:28,30,38;--pub-box-ink:236,238,243;" +
    "--pub-box-muted:160,166,180;--pub-box-line:58,62,74;--pub-box-link:147,197,253}}" +
    "[data-pub-similar] a:focus-visible,[data-pub-similar] button:focus-visible{" +
    "outline:2px solid rgb(var(--pub-box-ink))!important;outline-offset:1px!important}" +
    "[data-pub-similar] a:hover{text-decoration:underline!important}" +
    "html.agnes-presenting [data-pub-similar]{display:none!important}" +
    "[data-pub-chip] button:focus-visible{outline:2px solid rgb(var(--pub-ink))!important;" +
    "outline-offset:2px!important}" +
    "tspan[" + ATTR + "]{display:inline!important;visibility:inherit!important;font:inherit!important;fill:inherit!important;cursor:pointer;paint-order:stroke;" +
    "stroke:rgba(var(--pub-hl),.45);stroke-width:.4em;stroke-linejoin:round}" +
    "tspan[" + ATTR + "]:hover,tspan[" + ATTR + "]:focus-visible{stroke:rgba(var(--pub-hl),.65);outline:none}" +
    "tspan[" + ATTR + "].pub-active,tspan[" + ATTR + "].pub-revealed{stroke:rgba(var(--pub-hl),.85)}" +
    ".pub-focus tspan[" + ATTR + "]:not(.pub-active):not(.pub-revealed):not(:hover){stroke:rgba(var(--pub-hl),.2)}" + (VIEWER ?
    "mark[" + ATTR + "]{background:rgba(var(--pub-hl),.28);color:inherit;" +
    "border-radius:2px;cursor:pointer;transition:background .2s}" +
    "mark[" + ATTR + "]:hover,mark[" + ATTR + "]:focus-visible{background:rgba(var(--pub-hl),.5);outline:none}" +
    "mark[" + ATTR + "].pub-active,mark[" + ATTR + "].pub-revealed{background:rgba(var(--pub-hl),.6)}" +
    ".pub-focus mark[" + ATTR + "]:not(.pub-active):not(.pub-revealed):not(:hover){background:rgba(var(--pub-hl),.12)}" +
    "mark[" + ATTR + "].pub-active{background:rgba(var(--pub-hl),.55);box-shadow:inset 0 -2px 0 rgb(var(--pub-hl-edge))}" +
    "[data-agnes-edit]{outline:2px solid rgba(var(--pub-edit),.75);outline-offset:2px;border-radius:2px;" +
    "background:rgba(var(--pub-edit),.08);cursor:text;white-space:pre-wrap}" +
    "[data-agnes-edit]:focus{outline-color:rgb(var(--pub-edit))}" +
    "[data-agnes-edit].pub-edit-pending{outline-style:dashed;opacity:.6;cursor:progress}" +
    "@media (prefers-reduced-motion:no-preference){[data-agnes-edit].pub-edit-pending{animation:pub-edit-wait 1.2s ease-in-out infinite}}" +
    "@keyframes pub-edit-wait{50%{opacity:.35}}" +
    ".pub-edit-hover,.pub-edit-hover *{cursor:text!important}" +
    ".agnes-presenting [data-pub-tip]{display:none!important}" +
    "[data-pub-chip][data-pub-pop] button:focus-visible{outline:2px solid rgb(var(--pub-paper))!important;outline-offset:2px}" +
    "[data-pub-hover]{position:absolute;z-index:2147483646;pointer-events:none;box-sizing:border-box;border-radius:3px;" +
    "background:rgba(var(--pub-edit),.08);box-shadow:0 0 0 2px rgba(var(--pub-edit),.85)}" +
    "[data-pub-peek]{background:rgba(var(--pub-edit),.05);box-shadow:0 0 0 1px rgba(var(--pub-edit),.55)}" +
    "@media (prefers-color-scheme: dark){:root{--pub-hl-edge:var(--pub-hl);--pub-edit:147,197,253;--pub-ink:236,238,245;--pub-paper:22,24,38;--pub-shade:0,0,0}mark[" + ATTR + "]{background:rgba(var(--pub-hl),.16);" +
    "box-shadow:inset 0 -2px 0 rgba(var(--pub-hl),.55)}" +
    "mark[" + ATTR + "]:hover,mark[" + ATTR + "]:focus-visible{background:rgba(var(--pub-hl),.26)}" +
    "mark[" + ATTR + "].pub-active,mark[" + ATTR + "].pub-revealed{background:rgba(var(--pub-hl),.42);" +
    "box-shadow:inset 0 -2px 0 rgb(var(--pub-hl-edge))}" +
    ".pub-focus mark[" + ATTR + "]:not(.pub-active):not(.pub-revealed):not(:hover){background:rgba(var(--pub-hl),.05);box-shadow:inset 0 -1px 0 rgba(var(--pub-hl),.22)}}" :
    "mark[" + ATTR + "]{background:rgba(250,204,21,.35);color:inherit;" +
    "outline:2px solid rgba(245,158,11,1);outline-offset:1px;border-radius:2px;" +
    "cursor:pointer}" +
    "mark[" + ATTR + "]:hover{background:rgba(250,204,21,.62)}" +
    "mark[" + ATTR + "].pub-revealed{background:rgba(250,204,21,.85);" +
    "outline-width:3px;transition:background .3s}");
  (document.head || document.documentElement).appendChild(style);

  function onPage(message) {
    if (PAGE) { message.page = PAGE; }
    return message;
  }

  function post(message) {
    try { parent.postMessage(message, ORIGIN); } catch (err) { /* detached */ }
  }

  var fitView = null;
  function viewTop() { return fitView ? fitView.top : 0; }
  function viewBottom() { return fitView ? fitView.bottom : window.innerHeight; }

  /* The rendered document as one string, plus the text nodes that built it.
     Recomputed on demand: wrapping a quote in <mark> keeps the text identical
     but rearranges the nodes. */
  function flatten() {
    var root = document.body || document.documentElement;
    var parts = [];
    var text = "";
    if (!root) { return { text: text, parts: parts }; }
    var walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT, null);
    var node;
    while ((node = walker.nextNode())) {
      var tag = node.parentNode ? node.parentNode.nodeName : "";
      if (tag === "SCRIPT" || tag === "STYLE" || tag === "NOSCRIPT") { continue; }
      var value = node.nodeValue || "";
      if (!value) { continue; }
      parts.push({ node: node, start: text.length, end: text.length + value.length });
      text += value;
    }
    return { text: text, parts: parts };
  }

  function offsetOf(flat, container, offset) {
    for (var i = 0; i < flat.parts.length; i++) {
      if (flat.parts[i].node === container) { return flat.parts[i].start + offset; }
    }
    if (!container || container.nodeType === 3) { return -1; }
    try {
      var boundary = document.createRange();
      boundary.setStart(container, offset);
      boundary.collapse(true);
      for (var j = 0; j < flat.parts.length; j++) {
        if (boundary.comparePoint(flat.parts[j].node, 0) > 0) { return flat.parts[j].start; }
      }
      return flat.text.length;
    } catch (err) {
      return -1;
    }
  }

  function locateLoose(text, needle) {
    var squashed = "";
    var map = [];
    for (var i = 0; i < text.length; i++) {
      var ch = text.charAt(i);
      if (/\s/.test(ch)) { continue; }
      var lowered = ch.toLowerCase();
      for (var k = 0; k < lowered.length; k++) {
        squashed += lowered.charAt(k);
        map.push(i);
      }
    }
    var target = needle.replace(/\s+/g, "").toLowerCase();
    if (!target) { return null; }
    var at = squashed.indexOf(target);
    if (at < 0) { return null; }
    return { start: map[at], end: map[at + target.length - 1] + 1 };
  }

  /* Longest common run of two strings, from the start or from the end. */
  function overlap(a, b, fromEnd) {
    var limit = Math.min(a.length, b.length);
    var i = 0;
    while (i < limit) {
      var ca = fromEnd ? a.charAt(a.length - 1 - i) : a.charAt(i);
      var cb = fromEnd ? b.charAt(b.length - 1 - i) : b.charAt(i);
      if (ca !== cb) { break; }
      i += 1;
    }
    return i;
  }

  /* Offset of the best occurrence of spec.exact, or -1. Ties between repeated
     quotes are broken by how much of the recorded prefix/suffix matches.

     This is the preferred path: a quote captured from a real browser selection
     is a slice of the very string searched here, so it always lands exactly. */
  function inMeta(parts, start, end) {
    var low = 0;
    var high = parts.length;
    while (low < high) {
      var middle = (low + high) >> 1;
      if (parts[middle].end <= start) { low = middle + 1; } else { high = middle; }
    }
    var hit = false;
    for (var i = low; i < parts.length && parts[i].start < end; i++) {
      var holder = parts[i].node.parentNode;
      if (!inSvg(holder) || svgTextHolder(holder)) { return false; }
      hit = true;
    }
    return hit;
  }

  function locateExact(text, spec, parts) {
    var exact = String(spec.exact || "");
    if (!exact) { return -1; }
    var best = -1;
    var bestScore = -1;
    var from = 0;
    for (;;) {
      var at = text.indexOf(exact, from);
      if (at < 0) { break; }
      var before = text.slice(Math.max(0, at - CTX), at);
      var after = text.slice(at + exact.length, at + exact.length + CTX);
      var score = overlap(before, String(spec.prefix || ""), true) +
        overlap(after, String(spec.suffix || ""), false);
      if (score > bestScore && !inMeta(parts, at, at + exact.length)) { bestScore = score; best = at; }
      from = at + 1;
    }
    return best;
  }

  /* Every run of whitespace — spaces, tabs, newlines and the non-breaking
     space   — counts as one ASCII space. The flattened document keeps the
     source HTML's own line breaks and indentation inside a paragraph, so a
     quote written by an agent through the API ("... 11% of signups") never
     matches the raw text ("... 11%\n      of signups") without this. */
  var WS = /[\s ]/;

  function collapseText(value) {
    return String(value === undefined || value === null ? "" : value)
      .replace(/[\s ]+/g, " ");
  }

  /* The whitespace-collapsed projection of `text`, plus the index map back to
     raw offsets: normalized character i came from the raw span
     [starts[i], ends[i]). A normalized match [i, j) is therefore the raw span
     [starts[i], ends[j - 1]) — which is generally *not* i + needle.length
     characters long. */
  function collapseFlat(text) {
    var out = "";
    var starts = [];
    var ends = [];
    var len = text.length;
    var i = 0;
    while (i < len) {
      var ch = text.charAt(i);
      if (WS.test(ch)) {
        var run = i;
        while (i < len && WS.test(text.charAt(i))) { i += 1; }
        out += " ";
        starts.push(run);
        ends.push(i);
        continue;
      }
      out += ch;
      starts.push(i);
      ends.push(i + 1);
      i += 1;
    }
    return { text: out, starts: starts, ends: ends };
  }

  /* Fallback for quotes whose whitespace does not match the document's:
     same prefix/suffix scoring, run over the normalized projection, with the
     winning normalized span mapped back to raw offsets. Returns null when the
     quote is empty once trimmed, when it is longer than we ever anchor, or
     when nothing matches — never a guess. */
  function locateNormalized(text, spec, parts) {
    var needle = collapseText(spec.exact).replace(/^ +/, "").replace(/ +$/, "");
    if (!needle || needle.length > MAX_EXACT) { return null; }
    var flat = collapseFlat(text);
    var hay = flat.text;
    var prefix = collapseText(spec.prefix);
    var suffix = collapseText(spec.suffix);
    var best = -1;
    var bestScore = -1;
    var from = 0;
    for (;;) {
      var at = hay.indexOf(needle, from);
      if (at < 0) { break; }
      var before = hay.slice(Math.max(0, at - CTX), at);
      var after = hay.slice(at + needle.length, at + needle.length + CTX);
      var score = overlap(before, prefix, true) + overlap(after, suffix, false);
      if (score > bestScore && !inMeta(parts, flat.starts[at], flat.ends[at + needle.length - 1])) {
        bestScore = score;
        best = at;
      }
      from = at + 1;
    }
    if (best < 0) { return null; }
    var last = best + needle.length - 1;
    if (best >= flat.starts.length || last < 0 || last >= flat.ends.length) {
      return null;
    }
    return { start: flat.starts[best], end: flat.ends[last] };
  }

  /* The raw [start, end) span of the best occurrence of spec.exact, or null.
     An exact match always wins, at the same offset it has always had; the
     whitespace-tolerant pass only runs when the exact scan finds nothing. */
  function locate(text, spec, parts) {
    var exact = String(spec.exact || "");
    if (!exact) { return null; }
    var at = locateExact(text, spec, parts);
    if (at >= 0) { return { start: at, end: at + exact.length }; }
    try {
      return locateNormalized(text, spec, parts);
    } catch (err) {
      return null;
    }
  }

  function rangeFor(flat, start, end) {
    var range = document.createRange();
    var started = false;
    for (var i = 0; i < flat.parts.length; i++) {
      var part = flat.parts[i];
      if (!started && start >= part.start && start < part.end) {
        range.setStart(part.node, start - part.start);
        started = true;
      }
      if (started && end > part.start && end <= part.end) {
        range.setEnd(part.node, end - part.start);
        return range;
      }
    }
    return null;
  }

  function unwrapAll(nodes) {
    for (var i = 0; i < nodes.length; i++) {
      var node = nodes[i];
      var parent = node.parentNode;
      if (!parent) { continue; }
      while (node.firstChild) { parent.insertBefore(node.firstChild, node); }
      parent.removeChild(node);
      if (parent.normalize) { parent.normalize(); }
    }
  }

  function clearMarks() {
    unwrapAll(document.querySelectorAll(MARKS));
    unwrapAll(runs.splice(0));
  }

  function isRunPiece(node) {
    if (node.nodeType === 3) { return true; }
    return node.nodeType === 1 && node.nodeName === "MARK" && node.hasAttribute(ATTR);
  }

  function keepInFlow(mark) {
    var parent = mark.parentNode;
    if (!parent || parent.nodeType !== 1) { return; }
    var display = "";
    try { display = String(window.getComputedStyle(parent).display || ""); } catch (err) { return; }
    if (display.indexOf("flex") < 0 && display.indexOf("grid") < 0) { return; }
    var first = mark;
    while (first.previousSibling && isRunPiece(first.previousSibling)) { first = first.previousSibling; }
    var last = mark;
    while (last.nextSibling && isRunPiece(last.nextSibling)) { last = last.nextSibling; }
    var run = document.createElement(RUN_TAG);
    runs.push(run);
    parent.insertBefore(run, first);
    var node = first;
    while (node) {
      var next = node === last ? null : node.nextSibling;
      run.appendChild(node);
      node = next;
    }
  }

  function inSvg(node) {
    return !!node && node.namespaceURI === SVG_NS && node.localName !== "foreignObject";
  }

  function svgTextHolder(node) {
    for (var el = node; inSvg(el); el = el.parentNode) {
      if (!SVG_TEXT[el.localName]) { return false; }
      if (el.localName === "text") { return true; }
    }
    return false;
  }

  function newMark(tid, first, svg) {
    var mark = svg ? document.createElementNS(SVG_NS, "tspan") : document.createElement("mark");
    mark.setAttribute(ATTR, tid);
    if (VIEWER && first) {
      mark.setAttribute("tabindex", "0");
      mark.setAttribute("role", "button");
      mark.setAttribute("aria-label", "Commented passage, open its comment");
    }
    return mark;
  }

  function wrap(flat, start, end, tid) {
    var pieces = [];
    for (var i = 0; i < flat.parts.length; i++) {
      var part = flat.parts[i];
      if (part.end <= start || part.start >= end) { continue; }
      pieces.push({
        node: part.node,
        from: Math.max(start, part.start) - part.start,
        to: Math.min(end, part.end) - part.start
      });
    }
    var made = 0;
    for (var j = 0; j < pieces.length; j++) {
      var piece = pieces[j];
      if (!String(piece.node.nodeValue || "").slice(piece.from, piece.to).replace(/\s+/g, "")) { continue; }
      var svg = inSvg(piece.node.parentNode);
      if (svg && !svgTextHolder(piece.node.parentNode)) { continue; }
      try {
        var target = piece.node;
        if (piece.from > 0) { target = target.splitText(piece.from); }
        if (piece.to - piece.from < target.nodeValue.length) { target.splitText(piece.to - piece.from); }
        var mark = newMark(tid, made === 0, svg);
        target.parentNode.insertBefore(mark, target);
        mark.appendChild(target);
        if (!svg) { keepInFlow(mark); }
        made += 1;
      } catch (err) {
        continue;
      }
    }
    return made > 0;
  }

  function pageOrder(tids) {
    var wanted = {};
    for (var i = 0; i < tids.length; i++) { wanted[tids[i]] = true; }
    var out = [];
    var marks = document.querySelectorAll("[" + ATTR + "]");
    for (var j = 0; j < marks.length; j++) {
      if (marks[j].hasAttribute(TWIN_ATTR)) { continue; }
      var tid = marks[j].getAttribute(ATTR);
      if (wanted[tid]) { out.push(tid); wanted[tid] = false; }
    }
    return out;
  }

  /* Highlight every quote we can still find. A quote that no longer matches
     this rendering is skipped silently; the parent learns which ones anchored
     from the pub-anchored reply and labels the rest "detached" rather than
     dropping the thread. */
  function applyAnchors(list) {
    clearMarks();
    var done = [];
    for (var i = 0; i < list.length; i++) {
      var spec = list[i];
      if (!spec || !spec.tid || !spec.exact) { continue; }
      var flat = flatten();
      var span = locate(flat.text, spec, flat.parts);
      if (!span || span.end <= span.start) { continue; }
      if (wrap(flat, span.start, span.end, String(spec.tid))) {
        done.push(String(spec.tid));
        markTranslation(String(spec.tid));
      }
    }
    if (activeTid) { markActive(activeTid); }
    anchoredTids = pageOrder(done);
    lastReport = "";
    reportAnchored();
  }

  var anchoredTids = [];
  var lastReport = "";
  var TWIN_ATTR = "data-pub-twin";
  var MAX_TWIN = 4000;

  function rendered(node) {
    return !!node && !!node.getClientRects && node.getClientRects().length > 0;
  }

  function marksOf(tid) {
    var all = document.querySelectorAll(MARKS);
    var hits = [];
    for (var i = 0; i < all.length; i++) {
      if (all[i].getAttribute(ATTR) === tid) { hits.push(all[i]); }
    }
    return hits;
  }

  function langHolder(node) {
    for (var el = node.parentElement; el && el !== document.documentElement; el = el.parentElement) {
      if (el.getAttribute("lang")) { return el; }
    }
    return null;
  }

  function withLang(all, lang) {
    var hits = [];
    for (var i = 0; i < all.length; i++) {
      if (all[i] !== document.documentElement && all[i].getAttribute("lang") === lang) { hits.push(all[i]); }
    }
    return hits;
  }

  function pairIn(all, holder) {
    var lang = holder.getAttribute("lang");
    var own = withLang(all, lang);
    var at = own.indexOf(holder);
    if (at < 0) { return null; }
    var seen = [];
    for (var i = 0; i < all.length; i++) {
      var code = all[i].getAttribute("lang");
      if (all[i] === document.documentElement || !code || code === lang || seen.indexOf(code) >= 0) { continue; }
      seen.push(code);
      var list = withLang(all, code);
      if (list.length === own.length && !list[at].contains(holder) && !holder.contains(list[at]) &&
          exclusive(holder, list[at])) {
        return list[at];
      }
    }
    return null;
  }

  function exclusive(a, b) {
    return rendered(a) !== rendered(b);
  }

  function counterpart(holder) {
    var parent = holder.parentElement;
    return parent ? pairIn(parent.children, holder) : null;
  }

  function holderOf(holders, paired, mark) {
    for (var i = 0; i < holders.length; i++) {
      if (holders[i].contains(mark)) { return holders[i]; }
    }
    return holders[0];
  }

  function tagCrossed(crossed, source) {
    for (var i = 0; i < crossed.length; i++) { crossed[i].setAttribute(TWIN_ATTR, source); }
    return crossed.length > 0;
  }

  function markTranslation(tid) {
    var marks = marksOf(tid);
    if (!marks.length) { return false; }
    var holders = [];
    var paired = [];
    for (var i = 0; i < marks.length; i++) {
      var holder = null;
      var found = null;
      for (var el = langHolder(marks[i]); el; el = langHolder(el)) {
        found = counterpart(el);
        if (found) { holder = el; break; }
      }
      if (!holder) { return false; }
      if (holders.indexOf(holder) < 0) { holders.push(holder); paired.push(found); }
    }
    var source = holderOf(holders, paired, marks[0]).getAttribute("lang");
    var incidental = holderOf(holders, paired, marks[marks.length - 1]).getAttribute("lang") === source;
    var twins = [];
    var lang = "";
    var crossed = [];
    for (var h = 0; h < holders.length; h++) {
      if (holders.indexOf(paired[h]) >= 0) {
        if (!incidental || holders[h].getAttribute("lang") === source) { continue; }
        for (var m = 0; m < marks.length; m++) {
          if (holders[h].contains(marks[m])) { crossed.push(marks[m]); }
        }
        continue;
      }
      twins.push(paired[h]);
      if (!lang) { lang = holders[h].getAttribute("lang"); }
    }
    if (!twins.length) { return tagCrossed(crossed, source); }
    var span = document.createRange();
    span.setStartBefore(marks[0]);
    span.setEndAfter(marks[marks.length - 1]);
    var quote = span.toString();
    var flat = flatten();
    var ranges = [];
    for (var t = 0; t < twins.length; t++) {
      var start = -1;
      var end = -1;
      for (var j = 0; j < flat.parts.length; j++) {
        if (!twins[t].contains(flat.parts[j].node)) { continue; }
        if (start < 0) { start = flat.parts[j].start; }
        end = flat.parts[j].end;
      }
      if (start < 0 || end <= start || end - start > MAX_TWIN) { return false; }
      var same = sameQuoteIn(flat.text.slice(start, end), quote, twins[t].getAttribute("lang"));
      if (same && !shownWithin(flat, start + same.start, start + same.end, twins[t])) { same = null; }
      if (same) {
        end = start + same.end;
        start += same.start;
      }
      ranges.push([start, end]);
    }
    var made = false;
    for (var r = ranges.length - 1; r >= 0; r--) {
      if (wrap(flat, ranges[r][0], ranges[r][1], tid)) { made = true; }
    }
    if (!made) { return false; }
    tagCrossed(crossed, source);
    var all = marksOf(tid);
    for (var k = 0; k < all.length; k++) {
      for (var w = 0; w < twins.length; w++) {
        if (twins[w].contains(all[k])) { all[k].setAttribute(TWIN_ATTR, lang); break; }
      }
    }
    return true;
  }

  function wordEdges(text, lang) {
    if (!window.Intl || !Intl.Segmenter) { return null; }
    var edges = {};
    var segments;
    try {
      segments = new Intl.Segmenter(lang || undefined, { granularity: "word" }).segment(text);
    } catch (err) {
      segments = new Intl.Segmenter(undefined, { granularity: "word" }).segment(text);
    }
    for (var it = segments[Symbol.iterator](), step = it.next(); !step.done; step = it.next()) {
      edges[step.value.index] = true;
      edges[step.value.index + step.value.segment.length] = true;
    }
    return edges;
  }

  function wordChar(ch) {
    return !!ch && /[\p{L}\p{N}\p{M}]/u.test(ch);
  }

  function wholeWords(text, needle, at, end, edges) {
    if (edges) { return !!edges[at] && !!edges[end]; }
    if (wordChar(needle.charAt(0)) && wordChar(text.charAt(at - 1))) { return false; }
    return !(wordChar(needle.charAt(needle.length - 1)) && wordChar(text.charAt(end)));
  }

  function shownWithin(flat, start, end, holder) {
    var holderVisibility = window.getComputedStyle(holder).visibility;
    for (var i = 0; i < flat.parts.length; i++) {
      var part = flat.parts[i];
      if (part.end <= start || part.start >= end) { continue; }
      var parent = part.node.parentNode;
      if (inSvg(parent) && !svgTextHolder(parent)) { return false; }
      for (var el = parent; el && el !== holder; el = el.parentElement) {
        if (el.hidden) { return false; }
        var style = window.getComputedStyle(el);
        if (style.display === "none" || style.visibility !== holderVisibility) { return false; }
      }
    }
    return true;
  }

  function sameQuoteIn(text, quote, lang) {
    var needle = quote.replace(/^\s+|\s+$/g, "");
    if (!needle) { return null; }
    var edges = text.indexOf(needle) >= 0 ? wordEdges(text, lang) : null;
    var found = null;
    for (var at = text.indexOf(needle); at >= 0; at = text.indexOf(needle, at + 1)) {
      var end = at + needle.length;
      if (!wholeWords(text, needle, at, end, edges)) { continue; }
      if (found) { return null; }
      found = { start: at, end: end };
    }
    return found;
  }

  function translations() {
    var out = {};
    for (var i = 0; i < anchoredTids.length; i++) {
      var tid = anchoredTids[i];
      var marks = marksOf(tid);
      var lang = "";
      var shown = false;
      for (var j = 0; j < marks.length; j++) {
        if (marks[j].hasAttribute(TWIN_ATTR)) { lang = marks[j].getAttribute(TWIN_ATTR); continue; }
        if (rendered(marks[j])) { shown = true; }
      }
      if (lang && !shown) { out[tid] = lang; }
    }
    return out;
  }

  function shownOrder() {
    var own = {};
    var twin = {};
    var marks = document.querySelectorAll(MARKS);
    for (var j = 0; j < marks.length; j++) {
      var tid = marks[j].getAttribute(ATTR);
      var bucket = marks[j].hasAttribute(TWIN_ATTR) ? twin : own;
      if (bucket[tid] === undefined && rendered(marks[j])) { bucket[tid] = j; }
    }
    var keyed = [];
    for (var i = 0; i < anchoredTids.length; i++) {
      var id = anchoredTids[i];
      var at = own[id] !== undefined ? own[id] : twin[id] !== undefined ? twin[id] : marks.length + i;
      keyed.push({ tid: id, at: at });
    }
    keyed.sort(function (a, b) { return a.at - b.at; });
    return keyed.map(function (entry) { return entry.tid; });
  }

  function reportAnchored() {
    var twins = translations();
    var order = shownOrder();
    var key = order.join(",") + "|" + JSON.stringify(twins);
    if (key === lastReport) { return; }
    lastReport = key;
    post({ type: "pub-anchored", tids: order, translated: twins });
  }

  var retryTimer = null;
  var RETRY_MS = 100;
  function retryTranslations() {
    retryTimer = null;
    var added = false;
    for (var i = 0; i < anchoredTids.length; i++) {
      var marks = marksOf(anchoredTids[i]);
      var twinned = false;
      for (var j = 0; j < marks.length; j++) {
        if (marks[j].hasAttribute(TWIN_ATTR)) { twinned = true; break; }
      }
      if (!twinned && marks.length && markTranslation(anchoredTids[i])) { added = true; }
    }
    if (added && activeTid) { markActive(activeTid); }
    reportAnchored();
  }

  window.addEventListener("resize", function () {
    if (retryTimer !== null || !anchoredTids.length) { return; }
    retryTimer = window.setTimeout(retryTranslations, RETRY_MS);
  });

  if (window.MutationObserver) {
    new window.MutationObserver(function (records) {
      if (retryTimer !== null || !anchoredTids.length) { return; }
      var relevant = false;
      for (var i = 0; i < records.length; i++) {
        var target = records[i].target;
        if (target.matches && target.matches(MARKS)) { continue; }
        if (target === document.documentElement || target.hasAttribute("lang") ||
            (target.querySelector && target.querySelector("[lang]"))) { relevant = true; break; }
      }
      if (!relevant) { return; }
      retryTimer = window.setTimeout(retryTranslations, RETRY_MS);
    }).observe(document.documentElement, {
      attributes: true, subtree: true, attributeFilter: ["lang", "class", "hidden", "style"]
    });
  }

  var LINE_TAGS = { br: true, hr: true, img: true };
  function moved(el) {
    if (el.hasAttribute("x") || el.hasAttribute("y")) { return true; }
    var dy = String(el.getAttribute("dy") || "").trim();
    return !!dy && (/[\s,]/.test(dy) || parseFloat(dy) !== 0);
  }

  function breaksText(el, leaving) {
    var name = String(el.localName || "");
    if (inSvg(el)) {
      if (name === "tspan") { return !leaving && moved(el); }
      return name !== "a" && name !== "textPath";
    }
    var display = "";
    try { display = String(window.getComputedStyle(el).display || ""); } catch (err) { return false; }
    if (display === "none") { return false; }
    if (LINE_TAGS[name]) { return true; }
    return !!display && display !== "inline" && display !== "contents";
  }

  function brokenBetween(before, after) {
    for (var up = before.parentNode; up && up.nodeType === 1 && !up.contains(after); up = up.parentNode) {
      if (breaksText(up, true)) { return true; }
    }
    var walker = document.createTreeWalker(document.body || document.documentElement, NodeFilter.SHOW_ELEMENT, null);
    walker.currentNode = before;
    var el;
    while ((el = walker.nextNode())) {
      if (!(el.compareDocumentPosition(after) & 4)) { return false; }
      if (breaksText(el, false)) { return true; }
    }
    return false;
  }

  function joined(flat, offset, forward) {
    var parts = flat.parts;
    var at = -1;
    for (var i = 0; i < parts.length; i++) {
      if (forward ? (offset > parts[i].start && offset <= parts[i].end) : (offset >= parts[i].start && offset < parts[i].end)) {
        at = i;
        break;
      }
    }
    if (at < 0) { return 0; }
    var reach = forward ? parts[at].end - offset : offset - parts[at].start;
    while (reach < CTX) {
      var next = forward ? at + 1 : at - 1;
      if (!parts[next]) { break; }
      var apart = forward ? brokenBetween(parts[at].node, parts[next].node) : brokenBetween(parts[next].node, parts[at].node);
      if (apart) { break; }
      reach += parts[next].end - parts[next].start;
      at = next;
    }
    return Math.min(reach, CTX);
  }

  function readQuote() {
    var selection = window.getSelection();
    if (!selection || selection.isCollapsed || selection.rangeCount === 0) {
      return null;
    }
    if (editing && selection.anchorNode && editing.host.contains(selection.anchorNode)) { return null; }
    var range = selection.getRangeAt(0);
    var flat = flatten();
    var start = offsetOf(flat, range.startContainer, range.startOffset);
    var end = offsetOf(flat, range.endContainer, range.endOffset);
    var exact;
    if (start >= 0 && end > start) {
      exact = flat.text.slice(start, end);
    } else {
      exact = String(selection.toString());
      start = flat.text.indexOf(exact);
      end = start < 0 ? -1 : start + exact.length;
      if (start < 0) {
        var loose = locateLoose(flat.text, exact);
        if (loose) {
          start = loose.start;
          end = loose.end;
          exact = flat.text.slice(start, end);
        }
      }
    }
    if (start >= 0 && end > start) {
      var lead = exact.length - exact.replace(/^\s+/, "").length;
      var trail = exact.length - exact.replace(/\s+$/, "").length;
      if (lead + trail < exact.length) {
        start += lead;
        end -= trail;
        exact = exact.slice(lead, exact.length - trail);
      }
    }
    if (!exact || !exact.replace(/\s+/g, "")) { return null; }
    if (exact.length > MAX_EXACT) {
      exact = exact.slice(0, MAX_EXACT);
      end = start + exact.length;
    }
    var prefix = "";
    var suffix = "";
    if (start >= 0) {
      prefix = flat.text.slice(Math.max(0, start - CTX), start);
      suffix = flat.text.slice(end, end + CTX);
    }
    var quote = onPage({
      type: "pub-select", exact: exact, prefix: prefix, suffix: suffix,
      before: start >= 0 ? joined(flat, start, false) : 0, after: start >= 0 ? joined(flat, end, true) : 0,
      text: String(selection.toString()).slice(0, MAX_COPY)
    });
    if (!commentChanged && touchesChange(range)) { quote.changed = true; }
    return quote;
  }

  var reported = false;
  var mayComment = false;
  var maySuggest = false;
  var mayLink = false;
  var askLabel = "";
  var chip = null;
  var QUICK_LABELS = { rewrite: "Rewrite", shorten: "Shorten", formal: "Make formal" };
  var quickKeys = [];
  var mayEdit = false;
  var mayBegin = false;
  var held = false;
  var editHint = false;
  var commentChanged = true;
  var editing = null;
  var readOnly = false;
  var mayUndo = false;

  function chipWanted() {
    return mayComment || mayLink || !!askLabel || quickKeys.length > 0 || !!SIMILAR_TOKEN;
  }

  function quickList(value) {
    var out = [];
    if (!Array.isArray(value)) { return out; }
    for (var i = 0; i < value.length && out.length < 3; i++) {
      var key = value[i];
      if (typeof key === "string" && Object.prototype.hasOwnProperty.call(QUICK_LABELS, key) && out.indexOf(key) < 0) {
        out.push(key);
      }
    }
    return out;
  }

  function hideChip() {
    if (chip && chip.parentNode) { chip.parentNode.removeChild(chip); }
    chip = null;
  }

  function chipButton(label, aria) {
    var button = document.createElement("button");
    button.type = "button";
    button.textContent = label;
    button.setAttribute("aria-label", aria);
    button.style.cssText =
      "all:initial;box-sizing:border-box;padding:6px 12px;border-radius:var(--pub-radius);" +
      "background:rgb(var(--pub-ink));color:rgb(var(--pub-paper));white-space:nowrap;" +
      "font:600 13px/1.2 system-ui,-apple-system,'Segoe UI',sans-serif;cursor:pointer;" +
      "box-shadow:0 4px 14px rgba(var(--pub-shade),.18);";
    if (coarse()) { button.style.padding = "11px 14px"; }
    button.addEventListener("mousedown", function (event) { event.preventDefault(); });
    return button;
  }

  function chipAction(button, action) {
    button.addEventListener("click", function (event) {
      event.preventDefault();
      event.stopPropagation();
      action();
    });
    return button;
  }

  function quickMenu(quote, opensUp) {
    var wrap = document.createElement("span");
    wrap.style.cssText = "all:initial;position:relative;display:inline-flex;";
    var toggle = chipButton("\u25BE", "More ways to change the selected text with Agnes");
    toggle.style.padding = "6px 9px";
    toggle.setAttribute("aria-haspopup", "menu");
    toggle.setAttribute("aria-expanded", "false");
    var menu = document.createElement("span");
    menu.setAttribute("role", "menu");
    menu.style.cssText =
      "all:initial;position:absolute;right:0;display:none;flex-direction:column;gap:2px;padding:4px;" +
      "border-radius:10px;background:rgb(var(--pub-ink));box-shadow:0 4px 14px rgba(var(--pub-shade),.24);" +
      (opensUp ? "bottom:calc(100% + 4px);" : "top:calc(100% + 4px);");
    var items = quickKeys.map(function (key) {
      var label = QUICK_LABELS[key];
      var item = chipButton(label, label + " the selected text with Agnes");
      item.setAttribute("role", "menuitem");
      item.style.boxShadow = "none";
      item.style.borderRadius = "6px";
      item.style.textAlign = "left";
      return chipAction(item, function () {
        hideChip();
        post(onPage({ type: "pub-ask", exact: quote.exact, prefix: quote.prefix, suffix: quote.suffix, before: quote.before, after: quote.after, quick: key }));
      });
    });
    items.forEach(function (item) { menu.appendChild(item); });
    function setOpen(open, focusItem) {
      menu.style.display = open ? "flex" : "none";
      toggle.setAttribute("aria-expanded", open ? "true" : "false");
      if (open && focusItem && items[0]) { items[0].focus(); }
    }
    chipAction(toggle, function () { setOpen(menu.style.display === "none", false); });
    toggle.addEventListener("keydown", function (event) {
      if (event.key === "ArrowDown" || event.key === "ArrowUp") { event.preventDefault(); setOpen(true, true); }
    });
    menu.addEventListener("keydown", function (event) {
      var at = items.indexOf(document.activeElement);
      if (event.key === "Escape") {
        event.preventDefault();
        event.stopPropagation();
        setOpen(false, false);
        toggle.focus();
      } else if (event.key === "ArrowDown" || event.key === "ArrowUp") {
        event.preventDefault();
        var next = (at + (event.key === "ArrowDown" ? 1 : items.length - 1)) % items.length;
        items[next].focus();
      }
    });
    wrap.appendChild(toggle);
    wrap.appendChild(menu);
    return wrap;
  }

  function passageFragment() {
    var api = window.AgnesPassage;
    if (!api || typeof api.capture !== "function" || typeof api.withPassage !== "function") { return ""; }
    var captured = api.capture(window.getSelection());
    if (!captured) { return ""; }
    var spec = api.linkSelector(captured.text, captured.start, captured.end, window.location.hash);
    return spec ? api.withPassage(window.location.hash, spec) || "" : "";
  }

  function presenting() {
    return document.documentElement.classList.contains("agnes-presenting");
  }

  var SIMILAR_TEXTS = {
    other_version: "Similar sections are available for the current version only.",
    not_found: "This passage could not be matched to a section of the document. Try a different selection.",
    ambiguous: "This passage appears more than once in the document. Select a longer passage.",
    duplicate_heading: "Another section has the same heading, so this one cannot be compared.",
    too_short: "Select a longer passage to look for similar sections.",
    pending: "Similar sections aren't ready for this document yet. Try again in a few minutes.",
    model_changed: "Similar sections aren't ready for this document yet. Try again in a few minutes.",
    not_indexable: "This document has no text that can be compared.",
    deadline: "Looking for similar sections took too long. Try again.",
    not_configured: "Similar sections aren't available right now.",
    unavailable: "Similar sections aren't available right now."
  };
  var similarBox = null;
  var similarAsk = 0;

  function similarQuote() {
    var api = window.AgnesPassage;
    if (!SIMILAR_TOKEN || !api || typeof api.capture !== "function" || typeof api.selector !== "function") { return ""; }
    var captured = api.capture(window.getSelection());
    if (!captured) { return ""; }
    var spec = api.selector(captured.text, captured.start, captured.end, api.LINK_EXACT);
    return spec && typeof spec.exact === "string" ? spec.exact : "";
  }

  function boxNode(tag, css, text) {
    var node = document.createElement(tag);
    node.style.cssText = "all:initial;box-sizing:border-box;display:block;" +
      "font:400 13px/1.4 system-ui,-apple-system,'Segoe UI',sans-serif;color:rgb(var(--pub-box-ink));" + css;
    if (text) { node.textContent = text; }
    return node;
  }

  function closeSimilar() {
    similarAsk += 1;
    if (similarBox && similarBox.parentNode) { similarBox.parentNode.removeChild(similarBox); }
    similarBox = null;
  }

  function similarSource(source) {
    if (!source) { return null; }
    var heading = String(source.heading || "");
    var leaf = heading ? heading.split(" > ").pop() : "";
    var text = leaf ? "Compared from the section \u201c" + leaf + "\u201d" : "Compared from the text before the first heading";
    if (source.spans) { text += ", where your selection starts"; }
    return boxNode("p", "margin:6px 0 0;color:rgb(var(--pub-box-muted));", text + ".");
  }

  function showSimilar(status, body, data) {
    var code = data && typeof data.status === "string" ? data.status : "";
    if (code !== "ok") {
      status.textContent = SIMILAR_TEXTS[code] || "Similar sections could not be loaded. Try again.";
      return;
    }
    var source = similarSource(data.source);
    if (source) { body.appendChild(source); }
    var rows = Array.isArray(data.data) ? data.data : [];
    var list = boxNode("ul", "margin:6px 0 0;padding:0;list-style:none;");
    rows.slice(0, 5).forEach(function (row) {
      var url = typeof row.url === "string" ? row.url : "";
      if (!/^\/p\/[A-Za-z0-9_-]{1,128}(?:\/pages\/[A-Za-z0-9_-]{1,128})?$/.test(url)) { return; }
      var item = boxNode("li", "padding:7px 0;border-top:1px solid rgb(var(--pub-box-line));");
      var link = boxNode("a", "display:inline;font-weight:600;color:rgb(var(--pub-box-link));cursor:pointer;" +
        "text-decoration:none;", String(row.title || "Untitled") + (row.page_title ? " \u00b7 " + String(row.page_title) : ""));
      link.href = url;
      item.appendChild(link);
      var heading = String(row.heading || "");
      if (heading) {
        item.appendChild(boxNode("p", "margin:2px 0 0;color:rgb(var(--pub-box-muted));", heading.split(" > ").pop()));
      }
      var snippet = String(row.snippet || "");
      if (snippet) {
        item.appendChild(boxNode("p", "margin:2px 0 0;color:rgb(var(--pub-box-muted));",
          snippet.length > 160 ? snippet.slice(0, 159) + "\u2026" : snippet));
      }
      list.appendChild(item);
    });
    var count = list.children.length;
    if (!count) {
      status.textContent = "Nothing in other documents is similar enough.";
      return;
    }
    status.textContent = count === 1 ? "1 similar section found." : count + " similar sections found.";
    body.appendChild(list);
  }

  function similarRefused(status) {
    if (status === 404) { return "Similar sections aren't available right now."; }
    if (status === 429) { return "Too many requests. Try again in a minute."; }
    if (status === 403) { return "Reload the document to look for similar sections."; }
    return "Similar sections could not be loaded. Try again.";
  }

  function openSimilar(exact, rect) {
    closeSimilar();
    var ask = similarAsk;
    var box = boxNode("div", "position:absolute;z-index:2147483647;width:352px;max-width:calc(100vw - 16px);" +
      "max-height:416px;overflow:auto;padding:12px 14px;border-radius:12px;background:rgb(var(--pub-box));" +
      "border:1px solid rgb(var(--pub-box-line));box-shadow:0 8px 28px rgba(var(--pub-shade),.22);");
    box.setAttribute("data-pub-similar", "");
    box.setAttribute("data-agnes-chrome", "");
    box.setAttribute("role", "dialog");
    box.setAttribute("aria-label", "Similar sections");
    var head = boxNode("div", "display:flex;align-items:center;justify-content:space-between;gap:8px;");
    head.appendChild(boxNode("h2", "display:block;margin:0;font-weight:650;font-size:15px;", "Similar sections"));
    var close = boxNode("button", "display:inline-block;padding:0 6px;font-size:18px;line-height:1;cursor:pointer;" +
      "background:transparent;", "\u00d7");
    close.type = "button";
    close.setAttribute("aria-label", "Close similar sections");
    close.addEventListener("click", function (event) {
      event.preventDefault();
      event.stopPropagation();
      closeSimilar();
    });
    head.appendChild(close);
    box.appendChild(head);
    var status = boxNode("p", "margin:6px 0 0;color:rgb(var(--pub-box-muted));", "Looking for similar sections\u2026");
    status.setAttribute("role", "status");
    status.setAttribute("aria-live", "polite");
    box.appendChild(status);
    var body = boxNode("div", "");
    box.appendChild(body);
    box.addEventListener("mousedown", function (event) {
      if (event.target && event.target.closest && event.target.closest("a")) { return; }
      event.preventDefault();
    });
    box.addEventListener("keydown", function (event) {
      if (event.key !== "Escape") { return; }
      event.preventDefault();
      event.stopPropagation();
      closeSimilar();
    });
    var viewWidth = document.documentElement.clientWidth;
    var left = Math.max(8, Math.min(rect.left + window.scrollX, window.scrollX + viewWidth - Math.min(352, viewWidth - 16) - 8));
    box.style.left = left + "px";
    box.style.top = rect.bottom + 8 + window.scrollY + "px";
    document.documentElement.appendChild(box);
    similarBox = box;
    close.focus();
    var call;
    try {
      call = fetch("/p/" + encodeURIComponent(SIMILAR_SHARE) + "/similar", {
        method: "POST",
        credentials: "omit",
        cache: "no-store",
        headers: { "Authorization": "Bearer " + SIMILAR_TOKEN, "Content-Type": "application/json" },
        body: JSON.stringify({ quote: exact, revision: parseInt(SIMILAR_VERSION, 10) })
      });
    } catch (err) {
      call = Promise.reject(err);
    }
    call.then(function (response) {
      if (!response.ok) { throw response.status; }
      return response.json();
    }).then(function (data) {
      if (ask !== similarAsk) { return; }
      showSimilar(status, body, data);
    }, function (code) {
      if (ask !== similarAsk) { return; }
      status.textContent = similarRefused(typeof code === "number" ? code : 0);
    });
  }

  if (SIMILAR_TOKEN) {
    document.addEventListener("keydown", function (event) {
      if (event.key === "Escape" && similarBox) { closeSimilar(); }
    });
    document.addEventListener("click", function (event) {
      if (!similarBox || similarBox.contains(event.target)) { return; }
      if (event.target && event.target.closest && event.target.closest("[data-pub-chip]")) { return; }
      closeSimilar();
    });
  }

  var lastQuote = null;

  function dropSelection() {
    var selection = window.getSelection();
    if (selection) { selection.removeAllRanges(); }
    reported = false;
    post({ type: "pub-select-clear" });
  }

  var WORD_CHANGE = ".agnes-diff-word";
  var BLOCK_CHANGE = ".agnes-diff-mark-new,.agnes-diff-mark-line";

  function wholeBlockNew(block) {
    return !block.querySelector(WORD_CHANGE + ",del[data-agnes-chrome]");
  }

  function touchesChange(range) {
    var root = range.commonAncestorContainer;
    var el = root.nodeType === 1 ? root : root.parentElement;
    if (!el || !el.closest) { return false; }
    if (el.closest(WORD_CHANGE)) { return true; }
    var block = el.closest(BLOCK_CHANGE);
    if (block && wholeBlockNew(block)) { return true; }
    var words = el.querySelectorAll(WORD_CHANGE);
    for (var i = 0; i < words.length; i++) {
      if (range.intersectsNode(words[i])) { return true; }
    }
    var blocks = el.querySelectorAll(BLOCK_CHANGE);
    for (var j = 0; j < blocks.length; j++) {
      if (range.intersectsNode(blocks[j]) && wholeBlockNew(blocks[j])) { return true; }
    }
    return false;
  }

  function showChip(quote) {
    hideChip();
    hideHint();
    lastQuote = quote;
    if (presenting()) { return; }
    var selection = window.getSelection();
    if (!selection || selection.rangeCount === 0) { return; }
    var range = selection.getRangeAt(0);
    var rect = range.getBoundingClientRect();
    if (!rect || (!rect.width && !rect.height)) { return; }
    var fragment = mayLink ? passageFragment() : "";
    var editAt = selectedRun(selection);
    var similarExact = similarQuote();
    if (!mayComment && !fragment && !askLabel && !quickKeys.length && !editAt && !similarExact) { return; }
    var bar = document.createElement("span");
    bar.setAttribute("data-pub-chip", "");
    bar.setAttribute("data-agnes-chrome", "");
    bar.setAttribute("role", "toolbar");
    bar.setAttribute("aria-label", "Selected text");
    bar.style.cssText = "all:initial;position:absolute;z-index:2147483647;display:flex;gap:4px;visibility:hidden;" +
      "padding:4px;border-radius:calc(var(--pub-radius) + 4px);background:rgb(var(--pub-paper));" +
      "box-shadow:0 0 0 1px rgba(var(--pub-ink),.08),0 6px 18px rgba(var(--pub-shade),.18);";
    document.documentElement.appendChild(bar);
    var room = 40 + (quickKeys.length ? quickKeys.length * 30 + 16 : 0);
    var opensUp = rect.bottom + 8 + room > viewBottom() && rect.top - room > viewTop() + 4;
    if (editAt) {
      bar.appendChild(chipAction(chipButton("Edit text", "Edit the selected text"), function () {
        hideChip();
        if (!within(editAt.node)) { return; }
        if (mayEdit && editable()) { startEdit(editAt.node, editAt.offset, editAt.end, editAt.endOffset); }
        else if (!beginFormat("select")) { beginFrom(editAt.node, editAt.offset); }
      }));
    }
    if (askLabel || quickKeys.length) {
      var group = document.createElement("span");
      group.style.cssText = "all:initial;display:inline-flex;gap:2px;";
      if (askLabel) {
        group.appendChild(chipAction(chipButton(askLabel, askLabel), function () {
          hideChip();
          dropSelection();
          post(onPage({ type: "pub-ask", exact: quote.exact, prefix: quote.prefix, suffix: quote.suffix, before: quote.before, after: quote.after }));
        }));
      }
      if (quickKeys.length) { group.appendChild(quickMenu(quote, opensUp)); }
      bar.appendChild(group);
    }
    if (mayComment && (commentChanged || !touchesChange(range))) {
      bar.appendChild(chipAction(chipButton("Comment", "Comment on the selected text"), function () {
        hideChip();
        dropSelection();
        post(onPage({ type: "pub-comment", exact: quote.exact, prefix: quote.prefix, suffix: quote.suffix, before: quote.before, after: quote.after }));
      }));
      if (maySuggest) {
        bar.appendChild(chipAction(chipButton("Suggest text", "Suggest new text for the selected statement"), function () {
          hideChip();
          post(onPage({ type: "pub-comment", exact: quote.exact, prefix: quote.prefix, suffix: quote.suffix, suggest: true }));
        }));
      }
    }
    if (fragment) {
      bar.appendChild(chipAction(chipButton("Copy link", "Copy a link to the selected text"), function () {
        hideChip();
        post(onPage({ type: "pub-passage-link", fragment: fragment }));
      }));
    }
    if (similarExact) {
      var similar = chipButton("Similar sections", "Find similar sections in other documents");
      similar.addEventListener("click", function (event) {
        event.preventDefault();
        event.stopPropagation();
        var held = window.getSelection();
        var anchor = held && held.rangeCount ? held.getRangeAt(0).getBoundingClientRect() : null;
        if (!anchor || (!anchor.width && !anchor.height)) { anchor = bar.getBoundingClientRect(); }
        hideChip();
        openSimilar(similarExact, anchor);
      });
      bar.appendChild(similar);
    }
    var width = bar.offsetWidth || 240;
    var height = bar.offsetHeight || 32;
    var top = (opensUp ? rect.top - height - 8 : rect.bottom + 8) + window.scrollY;
    var left = Math.max(window.scrollX + 8, Math.min(rect.left + window.scrollX,
      window.scrollX + document.documentElement.clientWidth - width - 8));
    bar.style.top = top + "px";
    bar.style.left = left + "px";
    bar.style.visibility = "visible";
    chip = bar;
  }

  document.addEventListener("mouseup", function (event) {
    if (event.target && event.target.closest && event.target.closest("[data-agnes-edit]")) {
      window.setTimeout(function () {
        if (!releaseUnchanged()) { return; }
        var picked = readQuote();
        if (!picked) { return; }
        reported = true;
        post(picked);
        if (VIEWER && (chipWanted() || editable())) { showChip(picked); }
      }, 0);
      return;
    }
    if (event.target && event.target.closest && event.target.closest("[data-pub-chip],[data-pub-similar]")) { return; }
    window.setTimeout(function () {
      var quote = readQuote();
      if (!quote) { return; }
      reported = true;
      post(quote);
      if (VIEWER && (chipWanted() || editable())) { showChip(quote); }
    }, 0);
  });
  document.addEventListener("keyup", function (event) {
    if (!VIEWER || !chipWanted()) { return; }
    if (event.key === "Shift") {
      var inside = window.getSelection();
      if (editing && inside && !inside.isCollapsed && inside.anchorNode && editing.host.contains(inside.anchorNode) && releaseUnchanged()) {
        var released = readQuote();
        if (released) {
          reported = true;
          post(released);
          showChip(released);
        }
        return;
      }
    }
    if (event.key === "Shift") {
      var done = readQuote();
      if (done) {
        reported = true;
        post(done);
        showChip(done);
      }
      return;
    }
    if (!event.shiftKey) { return; }
    var quote = readQuote();
    if (quote) { showChip(quote); }
  });

  var selectionTimer = null;
  document.addEventListener("selectionchange", function () {
    if (selecting()) { hideHint(); }
    if (selectionTimer !== null) { window.clearTimeout(selectionTimer); }
    selectionTimer = window.setTimeout(function () {
      selectionTimer = null;
      var quote = readQuote();
      if (quote) {
        reported = true;
        quote.pending = true;
        post(quote);
        if (VIEWER && lastPointer === "touch" && !editing) { showChip(quote); }
      } else if (reported) {
        reported = false;
        hideChip();
        post({ type: "pub-select-clear" });
      } else {
        hideChip();
      }
    }, SELECTION_DEBOUNCE_MS);
  });

  /* Links open in a new tab. A link that navigated this frame would load a
     page that refuses to be framed (every reader-host document but this one,
     and the main Agnes site, send `frame-ancestors 'none'`), so the reader
     saw "refused to connect"; `_top`/`_parent` are blocked outright by the
     sandbox. The review page's iframe lets a popup escape the sandbox, so
     the new tab is an ordinary one. A same-document fragment link still
     scrolls in place, and anything that is not http(s) is left alone. */
  function linkOf(node) {
    while (node && node !== document) {
      /* SVG anchors report a lower-case `nodeName`. */
      var name = node.nodeType === 1 ? String(node.nodeName).toLowerCase() : "";
      if ((name === "a" || name === "area") &&
          (node.hasAttribute("href") || node.hasAttribute("xlink:href"))) {
        return node;
      }
      node = node.parentNode;
    }
    return null;
  }

  function opensInNewTab(link) {
    var raw = String(link.getAttribute("href") || link.getAttribute("xlink:href") || "");
    if (!raw || raw.charAt(0) === "#" || link.hasAttribute("download")) { return false; }
    /* Resolved here rather than read from `link.href`, which is an
       SVGAnimatedString on an SVG anchor. */
    var url;
    try { url = String(new URL(raw, document.baseURI)); } catch (err) { return false; }
    if (url.indexOf("https:") !== 0 && url.indexOf("http:") !== 0) { return false; }
    var here = String(document.URL || "").split("#")[0];
    return !(url.split("#")[0] === here && url.indexOf("#") >= 0);
  }

  document.addEventListener("click", function (event) {
    /* The link first: a link inside a highlighted quote both opens its
       thread and follows — in a new tab, never inside this frame. */
    var link = linkOf(event.target);
    if (link && !event.defaultPrevented && opensInNewTab(link)) {
      link.setAttribute("target", "_blank");
      link.setAttribute("rel", "noopener noreferrer");
    }
    var node = event.target;
    var first = null;
    while (node && node !== document) {
      if (node.nodeType === 1 && node.hasAttribute && node.hasAttribute(ATTR)) {
        if (!node.hasAttribute(TWIN_ATTR)) { first = node; break; }
        if (!first) { first = node; }
      }
      node = node.parentNode;
    }
    if (!first) { return; }
    var tid = first.getAttribute(ATTR);
    if (openTimer !== null) { window.clearTimeout(openTimer); openTimer = null; }
    if (event.detail > 1) { return; }
    openTimer = window.setTimeout(function () {
      openTimer = null;
      var now = window.getSelection();
      if (now && !now.isCollapsed) { return; }
      post({ type: "pub-open", tid: tid });
    }, event.detail === 1 ? 320 : 0);
  });
  var openTimer = null;

  /* Scroll position, throttled. The parent has no other way to learn it (no
     allow-same-origin), and it needs it for exactly one decision: whether
     swapping a newly published version in under the reader would yank them.
     A document that overrides scrolling simply reports nothing and the parent
     falls back to asking with a banner. */
  var scrollTimer = null;
  function reportScroll() {
    scrollTimer = null;
    var y = 0;
    try {
      y = window.pageYOffset || (document.documentElement || {}).scrollTop || 0;
    } catch (err) { y = 0; }
    var message = { type: "pub-scroll", y: Number(y) || 0 };
    if (releaseNext) { message.settled = true; releaseNext = false; }
    post(onPage(message));
  }
  window.addEventListener("scroll", function () {
    if (scrollTimer !== null) { return; }
    scrollTimer = bpLive && window.requestAnimationFrame ?
      window.requestAnimationFrame(reportScroll) : window.setTimeout(reportScroll, SCROLL_THROTTLE_MS);
  }, true);

  var SETTLE_MS = 3000;
  var SETTLE_STEP_MS = 100;
  var SETTLE_STOPPERS = ["wheel", "touchstart", "keydown", "pointerdown", "hashchange"];
  var stopSettling = function () {};
  var releaseNext = false;
  function scrollToSettled(y) {
    stopSettling();
    releaseNext = false;
    var until = Date.now() + SETTLE_MS;
    var timer = null;
    function stop(timedOut) {
      if (timer === null) { return; }
      window.clearInterval(timer);
      timer = null;
      SETTLE_STOPPERS.forEach(function (name) { window.removeEventListener(name, stop, true); });
      stopSettling = function () {};
      releaseNext = timedOut !== true;
    }
    function step() {
      if (Date.now() > until) { stop(true); return; }
      if (Math.abs((window.pageYOffset || 0) - y) >= 2) { window.scrollTo(0, y); }
    }
    window.scrollTo(0, y);
    SETTLE_STOPPERS.forEach(function (name) { window.addEventListener(name, stop, true); });
    stopSettling = stop;
    timer = window.setInterval(step, SETTLE_STEP_MS);
  }

  var BP_SID = /^bs_[0-9a-f]{16}$/;
  var BP_MAX = 2000;
  var BP_LINE_PX = 12;
  var BP_DOT_PX = 18;
  var BP_GUTTER_BASE_PX = 14;
  var BP_GUTTER_DOTS = 4;
  var bpLive = false;
  var bpAsked = false;
  var bpTimer = null;
  var bpGutter = null;
  var bpSentences = null;
  var bpRanges = null;
  var BP_TEXT_MAX = 2000;
  var BP_SKIP = { SCRIPT: true, STYLE: true, NOSCRIPT: true, TEMPLATE: true, H1: true, H2: true, H3: true,
    H4: true, H5: true, H6: true };
  var BP_BLOCK = "p,li,blockquote,dd,dt,td,th,figcaption,pre,section,article,main,div,body";
  var BP_COLUMN = "main,article,[role=main]";
  var BP_COLUMN_ATTR = "data-pub-bp-column";
  var bpColumnEl = null;
  var bpColumnBase = 0;
  function bpSentencesOf(value) {
    if (!value || typeof value.length !== "number") { return null; }
    var out = [];
    for (var i = 0; i < value.length && out.length < BP_MAX; i++) {
      var row = value[i];
      if (!row || typeof row.sid !== "string" || !BP_SID.test(row.sid) || typeof row.text !== "string") { continue; }
      var text = row.text.slice(0, BP_TEXT_MAX).replace(/\s+/g, " ").trim();
      if (text) { out.push({ sid: row.sid, text: text }); }
    }
    return out;
  }
  function bpSkipped(node) {
    for (var el = node.parentNode; el && el.nodeType === 1; el = el.parentNode) {
      if (BP_SKIP[el.nodeName]) { return true; }
      if (el.hasAttribute("data-pub-chip") || el.hasAttribute("data-agnes-chrome")) { return true; }
    }
    return false;
  }
  function bpTextIndex() {
    var root = document.body || document.documentElement;
    var index = { text: "", nodes: [], owner: [], at: [] };
    if (!root) { return index; }
    var walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT, null);
    var parts = [];
    var space = true;
    var node;
    while ((node = walker.nextNode())) {
      var value = node.nodeValue || "";
      if (!value || bpSkipped(node)) { continue; }
      var n = index.nodes.length;
      index.nodes.push(node);
      for (var j = 0; j < value.length; j++) {
        var ch = value.charAt(j);
        if (/\s/.test(ch)) {
          if (space) { continue; }
          ch = " ";
          space = true;
        } else {
          space = false;
        }
        parts.push(ch);
        index.owner.push(n);
        index.at.push(j);
      }
    }
    index.text = parts.join("");
    return index;
  }
  function bpMatch() {
    var index = bpTextIndex();
    var found = [];
    var cursor = 0;
    for (var i = 0; i < bpSentences.length; i++) {
      var sentence = bpSentences[i];
      var start = index.text.indexOf(sentence.text, cursor);
      if (start < 0) { continue; }
      var end = start + sentence.text.length - 1;
      try {
        var range = document.createRange();
        range.setStart(index.nodes[index.owner[start]], index.at[start]);
        range.setEnd(index.nodes[index.owner[end]], index.at[end] + 1);
        found.push({ sid: sentence.sid, range: range, text: sentence.text });
      } catch (err) {
        continue;
      }
      cursor = end + 1;
    }
    return found;
  }
  function bpStale(entry) {
    var range = entry.range;
    if (range.collapsed || !range.startContainer.isConnected || !range.endContainer.isConnected) { return true; }
    return String(range.toString()).replace(/\s+/g, " ").trim() !== entry.text;
  }
  function bpRanged() {
    if (!bpRanges || bpRanges.some(bpStale)) { bpRanges = bpMatch(); }
    return bpRanges;
  }
  function bpSpans() {
    var spans = [];
    try { spans = document.querySelectorAll("[data-bp]"); } catch (err) { spans = []; }
    var found = [];
    for (var i = 0; i < spans.length && found.length < BP_MAX; i++) {
      var sid = String(spans[i].getAttribute("data-bp") || "");
      if (BP_SID.test(sid)) { found.push({ sid: sid, range: spans[i] }); }
    }
    return found;
  }
  function bpTop(target) {
    var rects = target.getClientRects ? target.getClientRects() : null;
    var rect = rects && rects.length ? rects[0] : (target.getBoundingClientRect ? target.getBoundingClientRect() : null);
    return rect ? Number(rect.top) : NaN;
  }
  function bpBlock(target) {
    var node = target.nodeType === 1 ? target.parentElement : target.startContainer;
    var el = node && node.nodeType === 1 ? node : node && node.parentElement;
    if (!el) { return null; }
    return el.closest ? (el.closest(BP_BLOCK) || el) : el;
  }
  function bpColumn(found) {
    var common = null;
    for (var i = 0; i < found.length; i++) {
      var block = bpBlock(found[i].range);
      if (!block) { continue; }
      if (!common) { common = block; continue; }
      while (common && !common.contains(block)) { common = common.parentElement; }
    }
    var body = document.body || null;
    if (!common) { return body; }
    return (common.closest && common.closest(BP_COLUMN)) || body || common;
  }
  function bpPadRight(el) {
    try {
      return parseFloat(window.getComputedStyle(el).paddingRight) || 0;
    } catch (err) { return 0; }
  }
  function bpColumnRight(column) {
    if (!column || !column.getBoundingClientRect) { return Infinity; }
    var box = column.getBoundingClientRect();
    if (!box || !(Number(box.width) > 0)) { return Infinity; }
    return Number(box.right) - bpPadRight(column);
  }
  function reserveGutter(found, column) {
    var tops = [];
    for (var k = 0; k < found.length; k++) {
      var at = bpTop(found[k].range);
      if (isFinite(at)) { tops.push(at); }
    }
    tops.sort(function (a, b) { return a - b; });
    var most = 0;
    var run = 0;
    var lineTop = -Infinity;
    for (var i = 0; i < tops.length; i++) {
      if (tops[i] - lineTop < BP_LINE_PX) { run += 1; } else { lineTop = tops[i]; run = 1; }
      if (run > most) { most = run; }
    }
    var width = BP_GUTTER_BASE_PX + BP_DOT_PX * Math.min(Math.max(most, 1), BP_GUTTER_DOTS);
    if (!bpGutter) {
      bpGutter = document.createElement("style");
      (document.head || document.documentElement).appendChild(bpGutter);
    }
    if (column !== bpColumnEl) {
      if (bpColumnEl && bpColumnEl.removeAttribute) { bpColumnEl.removeAttribute(BP_COLUMN_ATTR); }
      bpGutter.textContent = "";
      bpColumnEl = column;
      bpColumnBase = column ? bpPadRight(column) : 0;
      if (column && column.setAttribute) { column.setAttribute(BP_COLUMN_ATTR, ""); }
    }
    var rule = "html [" + BP_COLUMN_ATTR + "]{padding-right:" + (bpColumnBase + width) + "px!important}";
    if (bpGutter.textContent !== rule) { bpGutter.textContent = rule; }
  }
  function reportMarks() {
    bpTimer = null;
    if (!VIEWER) { return; }
    var found = bpSentences && bpSentences.length ? bpRanged() : [];
    if (!found.length) { found = bpSpans(); }
    if (!found.length) { return; }
    var column = bpColumn(found);
    if (bpAsked) { reserveGutter(found, column); }
    var y = 0;
    try {
      y = window.pageYOffset || (document.documentElement || {}).scrollTop || 0;
    } catch (err) { y = 0; }
    var marks = [];
    var edge = 0;
    for (var i = 0; i < found.length && marks.length < BP_MAX; i++) {
      var top = bpTop(found[i].range) + (Number(y) || 0);
      if (!isFinite(top)) { continue; }
      marks.push({ sid: found[i].sid, top: Math.max(0, top) });
      var block = bpBlock(found[i].range);
      var right = block ? Number(block.getBoundingClientRect().right) : 0;
      if (isFinite(right) && right > edge) { edge = right; }
    }
    if (!marks.length) { return; }
    edge = Math.min(edge, bpColumnRight(column));
    bpLive = true;
    post({ type: "pub-bp-marks", marks: marks, edge: edge });
  }
  function scheduleMarks() {
    if (bpTimer !== null) { return; }
    bpTimer = window.setTimeout(reportMarks, SCROLL_THROTTLE_MS);
  }
  function watchFonts() {
    try {
      if (document.fonts && document.fonts.ready) { document.fonts.ready.then(scheduleMarks); }
    } catch (err) { return; }
  }
  if (VIEWER) {
    window.addEventListener("resize", scheduleMarks);
    watchFonts();
  }

  var lastDirty = false;
  function controlHoldsInput(el) {
    var type = String(el.type || "").toLowerCase();
    if (type === "hidden" || type === "submit" || type === "button" || type === "reset" || type === "image") { return false; }
    if (type === "checkbox" || type === "radio") { return el.checked !== el.defaultChecked; }
    if (el.tagName === "SELECT") {
      if (!el.multiple) {
        var initial = 0;
        for (var j = 0; j < el.options.length; j++) {
          if (el.options[j].defaultSelected) { initial = j; }
        }
        return el.options.length > 0 && el.selectedIndex !== initial;
      }
      for (var i = 0; i < el.options.length; i++) {
        if (el.options[i].selected !== el.options[i].defaultSelected) { return true; }
      }
      return false;
    }
    return String(el.value || "") !== String(el.defaultValue || "");
  }
  function reportDirty() {
    var dirty = false;
    try {
      var controls = document.querySelectorAll("input, textarea, select");
      for (var i = 0; i < controls.length && !dirty; i++) { dirty = controlHoldsInput(controls[i]); }
    } catch (err) { dirty = false; }
    if (dirty === lastDirty) { return; }
    lastDirty = dirty;
    post({ type: "pub-dirty", dirty: dirty });
  }
  document.addEventListener("input", reportDirty, true);
  document.addEventListener("change", reportDirty, true);
  document.addEventListener("reset", function () { window.setTimeout(reportDirty, 0); }, true);

  window.addEventListener("message", function (event) {
    /* The parent is the only sender that can reach this frame, and the frame
       has no children of its own; the payload is still shape-checked because
       an author script could postMessage to its own window. `pub-anchors`
       only ever causes a highlight in this document, so a forged one costs
       nothing — unlike the reverse direction, which the parent validates. */
    var data = event.data;
    if (!data || typeof data !== "object") { return; }
    if (data.type === "pub-anchor" || data.type === "pub-top" || data.type === "pub-reveal") { stopSettling(); }
    if (data.type === "pub-anchors") {
      lastAnchors = data.anchors || [];
      if (editing) { anchorsWaiting = true; } else { applyAnchors(lastAnchors); }
    }
    if (data.type === "pub-preselect" && event.source === window.parent && event.origin === ORIGIN) {
      preselectPassage(data);
    }
    if (data.type === "pub-reveal" && typeof data.tid === "string") { reveal(data.tid); }
    if (data.type === "pub-fit" && event.source === window.parent && event.origin === ORIGIN) {
      var wasFit = fitView !== null;
      fitView = data.on === true && isFinite(data.top) && isFinite(data.bottom) ?
        { top: Number(data.top), bottom: Number(data.bottom) } : null;
      if (!wasFit && fitView && lastReveal && Date.now() - lastReveal.at < REVEAL_REPLAY_MS) { reveal(lastReveal.tid); }
    }
    if (data.type === "pub-config" && event.source === window.parent && event.origin === ORIGIN) {
      mayComment = data.comment === true;
      commentChanged = data.commentChanged !== false;
      maySuggest = VIEWER && data.suggest === true;
      mayLink = data.link === true;
      askLabel = typeof data.ask === "string" ? data.ask.slice(0, 60) : "";
      quickKeys = VIEWER ? quickList(data.quick) : [];
      mayEdit = VIEWER && data.edit === true;
      mayBegin = VIEWER && !mayEdit && data.beginEdit === true;
      editHint = data.editHint === true;
      if (data.tipShown === true) { hintShown = true; }
      if (editHint && !hintShown && lastPointer !== "touch") {
        window.setTimeout(offerHint, 1500);
      }
      readOnly = VIEWER && data.readonly === true;
      mayUndo = VIEWER && data.undo === true;
      setHeld(VIEWER && data.held === true);
      if (!mayEdit && editing && !editing.pending) { revertEdit(""); }
      if (!editable()) { clearHover(); }
      if (pop && ((pop.kind === "undo" && !mayUndo) || (pop.kind === "reader" && !readOnly) || (pop.kind === "tap" && !editable()))) { hidePop(); }
      if (!chipWanted()) { hideChip(); } else if (chip && lastQuote) { showChip(lastQuote); }
    }
    if (data.type === "pub-peek" && event.source === window.parent && event.origin === ORIGIN) {
      setPeek(data.on === true);
    }
    if (data.type === "pub-edit-flush" && event.source === window.parent && event.origin === ORIGIN) {
      if (editing && !editing.pending) { commitEdit(); }
    }
    if (data.type === "pub-edit-result" && event.source === window.parent && event.origin === ORIGIN) {
      settleEdit(data);
    }
    if (data.type === "pub-undo-result" && event.source === window.parent && event.origin === ORIGIN) {
      settleUndo(data);
    }
    if (data.type === "pub-undo-who" && event.source === window.parent && event.origin === ORIGIN) {
      showChangedBy(data);
    }
    if (data.type === "pub-scroll-to" && event.source === window.parent && event.origin === ORIGIN &&
        typeof data.y === "number" && isFinite(data.y)) {
      if (data.settle === true) { scrollToSettled(Math.max(0, data.y)); }
      else { stopSettling(); window.scrollTo(0, Math.max(0, data.y)); }
    }
    if (data.type === "pub-active") { markActive(typeof data.tid === "string" ? data.tid : ""); }
    if (data.type === "pub-bp-report" && event.source === window.parent && event.origin === ORIGIN) {
      bpAsked = true;
      var listed = bpSentencesOf(data.sentences);
      if (listed) {
        bpSentences = listed;
        bpRanges = null;
      }
      reportMarks();
    }
  });

  var activeTid = "";
  function markActive(tid) {
    activeTid = tid;
    var marks = document.querySelectorAll(MARKS);
    var found = false;
    for (var i = 0; i < marks.length; i++) {
      var on = !!tid && marks[i].getAttribute(ATTR) === tid;
      marks[i].classList.toggle("pub-active", on);
      if (on) { found = true; }
    }
    document.documentElement.classList.toggle("pub-focus", found);
  }

  if (VIEWER) {
    document.addEventListener("keydown", function (event) {
      if (event.key !== "Enter" && event.key !== " ") { return; }
      var node = event.target;
      if (node && node.nodeType === 1 && node.hasAttribute && node.hasAttribute(ATTR)) {
        event.preventDefault();
        post({ type: "pub-open", tid: node.getAttribute(ATTR) });
      }
    }, true);
  }

  function bestTies(hay, needle, prefix, suffix, hidden) {
    var best = -1;
    var ties = 0;
    var from = 0;
    for (;;) {
      var at = hay.indexOf(needle, from);
      if (at < 0) { break; }
      var score = overlap(hay.slice(Math.max(0, at - CTX), at), prefix, true) +
        overlap(hay.slice(at + needle.length, at + needle.length + CTX), suffix, false);
      if (!hidden(at, at + needle.length)) {
        if (score > best) { best = score; ties = 1; } else if (score === best) { ties += 1; }
      }
      from = at + 1;
    }
    return ties;
  }

  function tiedBest(flat, spec) {
    var raw = bestTies(flat.text, spec.exact, String(spec.prefix || ""), String(spec.suffix || ""), function (from, to) {
      return inMeta(flat.parts, from, to);
    });
    if (raw > 0) { return raw > 1; }
    var needle = collapseText(spec.exact).replace(/^ +/, "").replace(/ +$/, "");
    if (!needle) { return false; }
    var packed = collapseFlat(flat.text);
    return bestTies(packed.text, needle, collapseText(spec.prefix), collapseText(spec.suffix), function (from, to) {
      return inMeta(flat.parts, packed.starts[from], packed.ends[to - 1]);
    }) > 1;
  }

  function preselectPassage(data) {
    var spec = {
      exact: typeof data.exact === "string" ? data.exact.slice(0, MAX_EXACT) : "",
      prefix: typeof data.prefix === "string" ? data.prefix.slice(0, 200) : "",
      suffix: typeof data.suffix === "string" ? data.suffix.slice(0, 200) : ""
    };
    var range = null;
    if (spec.exact.replace(/\s+/g, "")) {
      var flat = flatten();
      var span = locate(flat.text, spec, flat.parts);
      range = span && span.end > span.start ? rangeFor(flat, span.start, span.end) : null;
      if (range && tiedBest(flat, spec)) {
        post({ type: "pub-preselect-ambiguous" });
        return;
      }
    }
    var selection = window.getSelection();
    if (!range || !selection) { post({ type: "pub-preselect-missing" }); return; }
    selection.removeAllRanges();
    selection.addRange(range);
    var holder = range.startContainer.nodeType === 1 ? range.startContainer : range.startContainer.parentNode;
    if (holder) { bringIntoView([{ item: range, from: holder, target: holder }]); }
    var quote = readQuote();
    if (!quote) { post({ type: "pub-preselect-missing" }); return; }
    quote.requested = true;
    reported = true;
    post(quote);
  }

  function unionOf(items) {
    var box = null;
    for (var i = 0; i < items.length; i++) {
      var rects = items[i].getClientRects ? items[i].getClientRects() : [];
      for (var j = 0; j < rects.length; j++) {
        var r = rects[j];
        if (!r.width && !r.height) { continue; }
        if (!box) { box = { top: r.top, bottom: r.bottom, left: r.left, right: r.right }; continue; }
        box.top = Math.min(box.top, r.top);
        box.bottom = Math.max(box.bottom, r.bottom);
        box.left = Math.min(box.left, r.left);
        box.right = Math.max(box.right, r.right);
      }
    }
    return box;
  }

  function clips(value) {
    return !!value && value !== "visible";
  }

  function clipBoxes(starts) {
    var seen = [];
    var boxes = [];
    var rootStyle = window.getComputedStyle ? window.getComputedStyle(document.documentElement) : null;
    var bodyIsViewport = !rootStyle || (!clips(rootStyle.overflowX) && !clips(rootStyle.overflowY));
    for (var i = 0; i < starts.length; i++) {
      for (var node = starts[i]; node && node.nodeType === 1; node = node.parentElement) {
        if (node === document.documentElement) { break; }
        if (node === document.body && bodyIsViewport) { break; }
        if (seen.indexOf(node) >= 0) { break; }
        seen.push(node);
        var style = window.getComputedStyle ? window.getComputedStyle(node) : null;
        if (!style || style.display === "inline") { continue; }
        var x = clips(style.overflowX);
        var y = clips(style.overflowY);
        if (!x && !y) { continue; }
        var r = node.getBoundingClientRect();
        var left = r.left + node.clientLeft;
        var top = r.top + node.clientTop;
        boxes.push({ node: node, x: x, y: y, left: left, right: left + node.clientWidth,
          top: top, bottom: top + node.clientHeight });
      }
    }
    return boxes;
  }

  function clipped(entries, boxes) {
    for (var i = 0; i < entries.length; i++) {
      var own = unionOf([entries[i].item]);
      if (!own) { continue; }
      for (var j = 0; j < boxes.length; j++) {
        var b = boxes[j];
        if (!b.node.contains(entries[i].from)) { continue; }
        if (b.x && (own.left < b.left || own.right > b.right)) { return true; }
        if (b.y && (own.top < b.top || own.bottom > b.bottom)) { return true; }
      }
    }
    return false;
  }

  function inViewport(box) {
    return box.top >= viewTop() && box.bottom <= viewBottom() && box.left >= 0 && box.right <= window.innerWidth;
  }

  function scrollBehavior() {
    var reduce = window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)");
    return reduce && reduce.matches ? "instant" : "smooth";
  }

  function nearestMiddle(entries, box) {
    var middle = (box.top + box.bottom) / 2;
    var best = entries[0].target;
    var bestDistance = Infinity;
    for (var i = 0; i < entries.length; i++) {
      var own = unionOf([entries[i].item]);
      if (!own) { continue; }
      var distance = Math.abs((own.top + own.bottom) / 2 - middle);
      if (distance < bestDistance) { bestDistance = distance; best = entries[i].target; }
    }
    return best;
  }

  function bringIntoView(entries) {
    if (!entries.length) { return; }
    var box = unionOf(entries.map(function (e) { return e.item; }));
    if (!box) { return; }
    var boxes = clipBoxes(entries.map(function (e) { return e.from; }));
    if (inViewport(box) && !clipped(entries, boxes)) { return; }
    var fits = box.bottom - box.top <= viewBottom() - viewTop();
    var target = fits ? nearestMiddle(entries, box) : entries[0].target;
    if (!target || !target.scrollIntoView) { return; }
    target.scrollIntoView({ block: fits ? "center" : "start", inline: "nearest", behavior: scrollBehavior() });
  }

  var revealTimer = null;
  var lastReveal = null;
  var REVEAL_REPLAY_MS = 3000;
  function reveal(tid) {
    lastReveal = { tid: tid, at: Date.now() };
    var marks = document.querySelectorAll(MARKS);
    var hits = [];
    for (var i = 0; i < marks.length; i++) {
      marks[i].classList.remove("pub-revealed");
      if (marks[i].getAttribute(ATTR) === tid) { hits.push(marks[i]); }
    }
    if (!hits.length) { return; }
    var shown = hits.filter(rendered);
    bringIntoView((shown.length ? shown : hits).map(function (mark) { return { item: mark, from: mark, target: mark }; }));
    hits.forEach(function (mark) { mark.classList.add("pub-revealed"); });
    if (revealTimer !== null) { window.clearTimeout(revealTimer); }
    revealTimer = window.setTimeout(function () {
      revealTimer = null;
      hits.forEach(function (mark) { mark.classList.remove("pub-revealed"); });
    }, 1600);
  }

  var EDIT_ATTR = "data-agnes-edit";
  var EDIT_MAX = 4000;
  var NEW_MAX = 4000;
  var EDIT_WAIT_MS = 30000;
  var BEGIN_GAP_MS = 2000;
  var NOTE_MS = 5000;
  var READER_NOTE_MS = 8000;
  var DIFF_MARKS = "span.agnes-diff-word[data-agnes-chrome],del.agnes-diff-del[data-agnes-chrome]";
  var LONG_PRESS_MS = 500;
  var PRESS_SLOP = 10;
  var HTML_SPACE = /^[ \t\n\f\r]+|[ \t\n\f\r]+$/g;
  var INTERACTIVE = "script,style,svg,math,template,noscript,iframe,textarea,input,select,option,button,a,summary,label," +
    "[role=button],[role=tab],[role=link],[role=menuitem],[role=menuitemcheckbox],[role=menuitemradio],[role=option]," +
    "[role=checkbox],[role=radio],[role=switch],[role=slider],[role=textbox],[onclick],[tabindex]:not([tabindex='-1'])," +
    "[draggable=true],[contenteditable],[data-pub-chip],del[data-agnes-chrome]";
  var NOT_EDITABLE = INTERACTIVE + ",code,pre";
  var NOT_OPENABLE = INTERACTIVE;
  var NOT_COUNTED = "script,style,svg,math,template,noscript,textarea,select,option,title,[data-pub-chip],del[data-agnes-chrome]";
  var lastAnchors = [];
  var anchorsWaiting = false;
  var beginAt = 0;
  var editNote = null;
  var editNoteTimer = null;
  var heldNote = null;
  var liveRegion = null;
  var hover = null;
  var hoverFrame = 0;
  var hintShown = false;
  var hintUp = false;
  var peeking = false;
  var pointerAt = null;
  var restTimer = null;
  var pop = null;
  var undoing = null;
  var readerNoted = false;
  var press = null;
  var lastPointer = "mouse";

  function isGap(node) {
    return node.nodeType === 1 && node.nodeName === "DEL" && node.hasAttribute("data-agnes-chrome");
  }

  function isWrapper(node) {
    if (!node || node.nodeType !== 1) { return false; }
    var name = node.nodeName;
    var known = (name === "SPAN" && node.classList.contains("agnes-diff-word") && node.hasAttribute("data-agnes-chrome")) ||
      (name === "MARK" && node.hasAttribute(ATTR)) || name === RUN_TAG.toUpperCase();
    if (!known) { return false; }
    for (var child = node.firstChild; child; child = child.nextSibling) {
      if (!isPiece(child) && !isGap(child)) { return false; }
    }
    return true;
  }

  function isPiece(node) {
    return node.nodeType === 3 || isWrapper(node);
  }

  function inRun(node) {
    return !!node && (isPiece(node) || isGap(node));
  }

  function runOf(text) {
    var node = text;
    while (isWrapper(node.parentNode)) { node = node.parentNode; }
    var first = node;
    var last = node;
    while (inRun(first.previousSibling)) { first = first.previousSibling; }
    while (inRun(last.nextSibling)) { last = last.nextSibling; }
    return { parent: node.parentNode, first: first, last: last };
  }

  function runNodes(run) {
    var list = [];
    var node = run.first;
    while (node) {
      list.push(node);
      node = node === run.last ? null : node.nextSibling;
    }
    return list;
  }

  function collectTexts(node, out) {
    if (node.nodeType === 3) { out.push(node); return; }
    if (isGap(node)) { return; }
    for (var child = node.firstChild; child; child = child.nextSibling) { collectTexts(child, out); }
  }

  function runTexts(run) {
    var out = [];
    var nodes = runNodes(run);
    for (var i = 0; i < nodes.length; i++) { collectTexts(nodes[i], out); }
    return out;
  }

  function rawOf(texts) {
    var raw = "";
    for (var i = 0; i < texts.length; i++) { raw += texts[i].nodeValue || ""; }
    return raw;
  }

  function trimmedOf(raw) {
    return raw.replace(HTML_SPACE, "");
  }

  function closestEl(node, selector) {
    var el = node.nodeType === 1 ? node : node.parentElement;
    return el && el.closest ? el.closest(selector) : null;
  }

  var QUEUE_BLOCK = "p,li,td,th,h1,h2,h3,h4,h5,h6,dt,dd,blockquote,figcaption,caption,summary,label,div";

  function blockTexts(block) {
    var out = [];
    var walker = document.createTreeWalker(block, NodeFilter.SHOW_TEXT, null);
    var text;
    while ((text = walker.nextNode())) { out.push(text); }
    return out;
  }

  function queuedAt(node, offset) {
    var block = closestEl(node, QUEUE_BLOCK);
    var at = offset;
    if (block) {
      var texts = blockTexts(block);
      at = 0;
      for (var i = 0; i < texts.length && texts[i] !== node; i++) { at += (texts[i].nodeValue || "").length; }
      at += offset;
    }
    return { node: node, offset: offset, block: block, at: at, keys: "", commit: false };
  }

  function queuedSpot(queued) {
    if (queued.node && within(queued.node) && eligible(queued.node)) { return { node: queued.node, offset: queued.offset }; }
    if (!queued.block || !within(queued.block)) { return null; }
    var texts = blockTexts(queued.block).filter(function (text) { return !!eligible(text); });
    if (!texts.length) { return null; }
    if (queued.at < 0) {
      var last = texts[texts.length - 1];
      return { node: last, offset: (last.nodeValue || "").length };
    }
    var left = queued.at;
    var all = blockTexts(queued.block);
    for (var i = 0; i < all.length; i++) {
      var size = (all[i].nodeValue || "").length;
      if (left <= size && eligible(all[i])) { return { node: all[i], offset: left }; }
      left -= size;
    }
    return { node: texts[texts.length - 1], offset: (texts[texts.length - 1].nodeValue || "").length };
  }

  function within(node) {
    return !!document.body && document.body.contains(node);
  }

  function pointerCursor(el) {
    try {
      return !!el && window.getComputedStyle(el).cursor === "pointer";
    } catch (err) {
      return false;
    }
  }

  function editable() {
    return VIEWER && (mayEdit || mayBegin) && !held && !presenting();
  }

  function blockedBy(node, selector) {
    var el = closestEl(node, selector);
    while (el && el.nodeName === "MARK" && el.hasAttribute(ATTR)) {
      el = el.parentNode ? closestEl(el.parentNode, selector) : null;
    }
    return !!el;
  }

  function eligible(node) {
    if (!node || node.nodeType !== 3 || !within(node)) { return null; }
    if (blockedBy(node, mayEdit ? NOT_EDITABLE : NOT_OPENABLE)) { return null; }
    var run = runOf(node);
    var parent = run.parent;
    if (!parent || parent.nodeType !== 1 || pointerCursor(parent)) { return null; }
    if (!mayEdit) { return { run: run, texts: [node], raw: node.nodeValue || "", old: "" }; }
    var texts = runTexts(run);
    if (!texts.length) { return null; }
    var raw = rawOf(texts);
    var old = trimmedOf(raw);
    if (!old || old.length > EDIT_MAX || /[\r\n]/.test(old)) { return null; }
    return { run: run, texts: texts, raw: raw, old: old };
  }

  function gapOf(node) {
    for (var at = node; at && at !== document; at = at.parentNode) {
      if (isGap(at)) { return at; }
    }
    return null;
  }

  function textAfter(el) {
    var walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT, null);
    walker.currentNode = el;
    var next;
    while ((next = walker.nextNode())) {
      if (!el.contains(next) && !gapOf(next)) { return next; }
    }
    return null;
  }

  function textBefore(el) {
    var walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT, null);
    walker.currentNode = el;
    var prev;
    while ((prev = walker.previousNode())) {
      if (!el.contains(prev) && !gapOf(prev)) { return prev; }
    }
    return null;
  }

  function selectedRun(selection) {
    if (!editable() || editing || !selection || selection.rangeCount === 0) { return null; }
    var range = selection.getRangeAt(0);
    var node = range.startContainer;
    var offset = range.startOffset;
    var end = range.endContainer;
    var endOffset = range.endOffset;
    var startGap = node ? gapOf(node) : null;
    if (startGap) { node = textAfter(startGap); offset = 0; }
    var endGap = end ? gapOf(end) : null;
    if (endGap) { end = textBefore(endGap); endOffset = end ? (end.nodeValue || "").length : 0; }
    if (!node || node.nodeType !== 3 || !end || end.nodeType !== 3) { return null; }
    var found = eligible(node);
    if (!found) { return null; }
    if (end !== node && found.texts.indexOf(end) < 0) { return null; }
    if (end === node && endOffset <= offset) { return null; }
    return { node: node, offset: offset, end: end, endOffset: endOffset };
  }

  function tally(target, text) {
    var walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT, null);
    var last = null;
    var count = 0;
    var occurrence = 0;
    var node;
    while ((node = walker.nextNode())) {
      if (last && (last === node || last.contains(node) ||
          (last.compareDocumentPosition(node) & Node.DOCUMENT_POSITION_PRECEDING))) { continue; }
      if (closestEl(node, NOT_COUNTED)) { continue; }
      var run = runOf(node);
      last = run.last;
      if (trimmedOf(rawOf(runTexts(run))) !== text) { continue; }
      count += 1;
      if (run.first === target.first) { occurrence = count; }
    }
    return { count: count, occurrence: occurrence };
  }

  function contextOf(texts) {
    var flat = flatten();
    var tail = texts[texts.length - 1];
    var start = offsetOf(flat, texts[0], 0);
    var end = offsetOf(flat, tail, (tail.nodeValue || "").length);
    if (start < 0 || end < start) { return { prefix: "", suffix: "" }; }
    return { prefix: flat.text.slice(Math.max(0, start - CTX), start), suffix: flat.text.slice(end, end + CTX) };
  }

  function caretAt(x, y) {
    try {
      if (document.caretPositionFromPoint) {
        var position = document.caretPositionFromPoint(x, y);
        if (position && position.offsetNode) { return { node: position.offsetNode, offset: position.offset }; }
      }
      if (document.caretRangeFromPoint) {
        var range = document.caretRangeFromPoint(x, y);
        if (range) { return { node: range.startContainer, offset: range.startOffset }; }
      }
    } catch (err) {
      return null;
    }
    return null;
  }

  function announce(text) {
    if (!liveRegion) {
      liveRegion = document.createElement("span");
      liveRegion.setAttribute("data-pub-chip", "");
      liveRegion.setAttribute("data-agnes-chrome", "");
      liveRegion.setAttribute("role", "status");
      liveRegion.setAttribute("aria-live", "polite");
      liveRegion.style.cssText =
        "all:initial;position:absolute;width:1px;height:1px;overflow:hidden;clip:rect(0 0 0 0);white-space:nowrap;";
      document.documentElement.appendChild(liveRegion);
    }
    liveRegion.textContent = "";
    var region = liveRegion;
    window.setTimeout(function () { region.textContent = text; }, 40);
  }

  function noteStyle(warn) {
    return "all:initial;position:absolute;z-index:2147483647;box-sizing:border-box;max-width:320px;padding:6px 10px;" +
      "border-radius:8px;background:rgb(var(--pub-ink));color:rgb(var(--pub-paper));" +
      "font:500 12px/1.35 system-ui,-apple-system,'Segoe UI',sans-serif;" +
      "box-shadow:0 4px 14px rgba(var(--pub-shade),.18)" + (warn ? ",inset 3px 0 0 rgb(var(--pub-hl-edge));" : ";");
  }

  function selecting() {
    var selection = window.getSelection();
    return !!selection && !selection.isCollapsed;
  }

  function hideHint() {
    if (hintUp) { hideNote(); }
  }

  function hideNote() {
    hintUp = false;
    if (editNoteTimer !== null) { window.clearTimeout(editNoteTimer); editNoteTimer = null; }
    if (editNote && editNote.parentNode) { editNote.parentNode.removeChild(editNote); }
    editNote = null;
  }

  function showNote(rect, text, warn, sticky) {
    hideNote();
    if (!rect) { return; }
    var note = document.createElement("span");
    note.setAttribute("data-pub-chip", "");
    note.setAttribute("data-agnes-chrome", "");
    note.setAttribute("aria-hidden", "true");
    note.textContent = text;
    note.style.cssText = noteStyle(warn);
    var width = document.documentElement.clientWidth;
    var below = rect.bottom + 6 + 44 <= viewBottom();
    note.style.top = ((below ? rect.bottom + 6 : Math.max(viewTop() + 4, rect.top - 6 - 40)) + window.scrollY) + "px";
    note.style.left = Math.max(8, Math.min(rect.left + window.scrollX, window.scrollX + width - 328)) + "px";
    if (sticky) {
      note.textContent = text + " ×";
      note.style.pointerEvents = "auto";
      note.style.cursor = "pointer";
      note.title = "Dismiss";
      note.addEventListener("click", function (event) {
        event.preventDefault();
        event.stopPropagation();
        hideNote();
      });
    }
    document.documentElement.appendChild(note);
    editNote = note;
    if (warn && !sticky) {
      editNoteTimer = window.setTimeout(hideNote, NOTE_MS);
    }
  }

  function setHeld(next) {
    if (next === held) { return; }
    held = next;
    if (held) {
      press = null;
      hidePop();
      clearHover();
      hideChip();
      if (editing && !editing.pending) { commitEdit(); }
      heldNote = document.createElement("span");
      heldNote.setAttribute("data-pub-chip", "");
      heldNote.setAttribute("data-agnes-chrome", "");
      heldNote.textContent = "Agnes is editing…";
      heldNote.style.cssText = noteStyle(false) + "position:fixed;top:8px;right:8px;";
      document.documentElement.appendChild(heldNote);
      announce("Agnes is editing the page.");
    } else if (heldNote) {
      if (heldNote.parentNode) { heldNote.parentNode.removeChild(heldNote); }
      heldNote = null;
    }
  }

  function clearHover() {
    if (!hover) { return; }
    if (hover.box.parentNode) { hover.box.parentNode.removeChild(hover.box); }
    hover.parent.classList.remove("pub-edit-hover");
    hover = null;
  }

  function showHover(found) {
    var block = mayBegin && !mayEdit && found.run.parent.closest
      ? found.run.parent.closest("p,li,h1,h2,h3,h4,h5,h6,blockquote,pre,td,th,dd,dt,figcaption")
      : null;
    if (hover && (block ? hover.block === block : hover.first === found.run.first)) { return; }
    hideHint();
    clearHover();
    var rect;
    if (block) {
      rect = block.getBoundingClientRect();
    } else {
      var range = document.createRange();
      range.setStartBefore(found.run.first);
      range.setEndAfter(found.run.last);
      rect = range.getBoundingClientRect();
    }
    if (!rect || (!rect.width && !rect.height)) { return; }
    var box = document.createElement("span");
    box.setAttribute("data-pub-hover", "");
    box.setAttribute("data-pub-chip", "");
    box.setAttribute("data-agnes-chrome", "");
    box.style.top = (rect.top + window.scrollY - 2) + "px";
    box.style.left = (rect.left + window.scrollX - 3) + "px";
    box.style.width = (rect.width + 6) + "px";
    box.style.height = (rect.height + 4) + "px";
    document.documentElement.appendChild(box);
    found.run.parent.classList.add("pub-edit-hover");
    hover = { first: found.run.first, parent: found.run.parent, box: box, block: block };
  }

  var tip = null;
  var peekBoxes = [];

  function peekKey() {
    return /Mac|iPhone|iPad/.test(navigator.platform || "") ? "Option" : "Alt";
  }

  function learned() {
    if (!editHint) { return; }
    editHint = false;
    hideTip();
    post({ type: "pub-edit-hint-shown" });
  }

  function hideTip() {
    if (tip && tip.parentNode) { tip.parentNode.removeChild(tip); }
    tip = null;
  }

  function coarse() {
    try { return window.matchMedia("(pointer: coarse)").matches; } catch (err) { return false; }
  }

  function offerHint() {
    if (!editHint || hintShown || selecting() || editing || !editable() || presenting()) { return; }
    if (lastPointer === "touch" || coarse()) { return; }
    hintShown = true;
    post({ type: "pub-edit-tip-shown" });
    var bar = document.createElement("span");
    bar.setAttribute("data-pub-chip", "");
    bar.setAttribute("data-agnes-chrome", "");
    bar.setAttribute("role", "status");
    bar.setAttribute("data-pub-tip", "");
    bar.style.cssText = noteStyle(false) + "position:fixed;right:16px;bottom:16px;max-width:380px;display:flex;gap:10px;align-items:center;" +
      "padding:8px 8px 8px 12px;font-size:13px;pointer-events:auto;";
    var words = document.createElement("span");
    words.style.cssText = "all:initial;color:inherit;font:inherit;";
    var extra = mayComment && askLabel ? " Select text to comment or ask Agnes." : mayComment ? " Select text to comment." : "";
    words.textContent = "You can edit this page. Click any text to change it, or hold " + peekKey() + " to see what’s editable." + extra;
    var close = document.createElement("button");
    close.type = "button";
    close.textContent = "Got it";
    close.setAttribute("aria-label", "Got it, hide this tip");
    close.style.cssText = "all:initial;cursor:pointer;padding:4px 10px;border-radius:6px;white-space:nowrap;" +
      "background:rgb(var(--pub-paper));color:rgb(var(--pub-ink));font:600 12px/1.2 system-ui,-apple-system,'Segoe UI',sans-serif;";
    close.addEventListener("mousedown", function (event) { event.preventDefault(); });
    close.addEventListener("click", function (event) {
      event.preventDefault();
      event.stopPropagation();
      learned();
    });
    bar.appendChild(words);
    bar.appendChild(close);
    document.documentElement.appendChild(bar);
    tip = bar;
    window.setTimeout(function () { if (tip === bar) { hideTip(); } }, 15000);
  }

  function clearPeek() {
    for (var i = 0; i < peekBoxes.length; i++) {
      if (peekBoxes[i].parentNode) { peekBoxes[i].parentNode.removeChild(peekBoxes[i]); }
    }
    peekBoxes = [];
  }

  var PEEK_BLOCKS = "p,li,h1,h2,h3,h4,h5,h6,blockquote,td,th,dd,dt,figcaption,caption,label,summary";

  function drawPeek() {
    clearPeek();
    if (!peeking || !editable() || editing) { return; }
    var seen = [];
    var walker = document.createTreeWalker(document.body || document.documentElement, NodeFilter.SHOW_TEXT, null);
    var node;
    var floor = viewTop();
    var height = viewBottom();
    while ((node = walker.nextNode()) && peekBoxes.length < 250) {
      if (!(node.nodeValue || "").trim()) { continue; }
      var parent = node.parentElement;
      if (!parent) { continue; }
      var top = parent.getBoundingClientRect();
      if (top.bottom < floor || top.top > height) { continue; }
      var found = eligible(node);
      if (!found) { continue; }
      var block = (parent.closest && parent.closest(PEEK_BLOCKS)) || found.run.parent;
      if (seen.indexOf(block) >= 0) { continue; }
      seen.push(block);
      var rect = block.getBoundingClientRect();
      if (!rect.width || !rect.height) { continue; }
      var box = document.createElement("span");
      box.setAttribute("data-pub-hover", "");
      box.setAttribute("data-pub-peek", "");
      box.setAttribute("data-pub-chip", "");
      box.setAttribute("data-agnes-chrome", "");
      box.style.top = (rect.top + window.scrollY - 2) + "px";
      box.style.left = (rect.left + window.scrollX - 3) + "px";
      box.style.width = (rect.width + 6) + "px";
      box.style.height = (rect.height + 4) + "px";
      document.documentElement.appendChild(box);
      peekBoxes.push(box);
    }
  }

  function setPeek(on) {
    if (lastPointer === "touch") { on = false; }
    if (on === peeking) { return; }
    peeking = on;
    if (on) {
      hideTip();
      learned();
      drawPeek();
      if (pointerAt) { peekAt(pointerAt.x, pointerAt.y); }
    } else {
      clearPeek();
      clearHover();
    }
  }

  function peekAt(x, y) {
    if (!peeking || !editable() || editing) { clearHover(); return; }
    var target = document.elementFromPoint(x, y);
    var caret = target ? caretFor({ target: target }, x, y) : null;
    var found = caret ? eligible(caret.node) : null;
    if (found) { showHover(found); } else { clearHover(); }
  }

  function endEdit(state, replacement) {
    var parent = state.parent;
    if (replacement) {
      parent.insertBefore(replacement, state.lead);
    } else {
      for (var i = 0; i < state.nodes.length; i++) { parent.insertBefore(state.nodes[i], state.lead); }
    }
    [state.lead, state.host, state.trail].forEach(function (node) {
      if (node.parentNode) { node.parentNode.removeChild(node); }
    });
    if (replacement && parent.normalize) { parent.normalize(); }
    if (replacement || anchorsWaiting) {
      anchorsWaiting = false;
      applyAnchors(lastAnchors);
    }
  }

  function revertEdit(message) {
    var state = editing;
    if (!state) { return; }
    editing = null;
    if (state.timer !== null) { window.clearTimeout(state.timer); }
    var rect = state.host.getBoundingClientRect();
    endEdit(state, null);
    post(onPage({ type: "pub-edit-close", id: state.id }));
    if (message) {
      showNote(rect, message, true);
      announce(message);
    } else {
      hideNote();
    }
  }

  function settleEdit(data) {
    var state = editing;
    if (!state || data.id !== state.id) { return; }
    if (data.ok !== true) {
      revertEdit(typeof data.message === "string" && data.message ? data.message.slice(0, 200) : "Couldn’t save the change.");
      return;
    }
    if (!state.pending) { return; }
    editing = null;
    if (state.timer !== null) { window.clearTimeout(state.timer); }
    hideNote();
    var rect = state.host.getBoundingClientRect();
    endEdit(state, document.createTextNode(state.lead.nodeValue + state.typed + state.trail.nodeValue));
    announce("Saved to unpublished changes.");
    var next = state.next;
    var queued = state.queued;
    if (next && editable() && mayEdit && within(next)) { startEdit(next, 0, next, (next.nodeValue || "").length); }
    else if (queued && queued.keys) {
      var spot = queuedSpot(queued);
      if (spot && editable() && mayEdit && startEdit(spot.node, spot.offset)) {
        document.execCommand("insertText", false, queued.keys);
        if (queued.commit) { commitEdit(); }
      } else {
        var lost = queued.block && within(queued.block) ? queued.block.getBoundingClientRect() : rect;
        showNote(lost, "Your next change wasn’t saved. Click the text and type it again.", true, true);
        announce("Your next change wasn’t saved.");
      }
    } else if (queued && editable() && mayEdit) {
      var place = queuedSpot(queued);
      if (place) { startEdit(place.node, place.offset); }
    }
  }

  function releaseUnchanged() {
    var state = editing;
    if (!state || state.pending) { return false; }
    var selection = window.getSelection();
    if (!selection || selection.isCollapsed || selection.rangeCount === 0) { return false; }
    var text = state.host.firstChild;
    var range = selection.getRangeAt(0);
    if (!text || String(state.host.textContent || "") !== state.old) { return false; }
    if (!state.host.contains(range.startContainer) || !state.host.contains(range.endContainer)) { return false; }
    var from = range.startContainer === text ? range.startOffset : 0;
    var to = range.endContainer === text ? range.endOffset : state.old.length;
    editing = null;
    if (state.timer !== null) { window.clearTimeout(state.timer); }
    endEdit(state, null);
    post(onPage({ type: "pub-edit-close", id: state.id }));
    var start = spotIn(state.texts, from + state.skip);
    var end = spotIn(state.texts, to + state.skip);
    if (!start || !end) { return false; }
    var picked = document.createRange();
    picked.setStart(start.node, start.offset);
    picked.setEnd(end.node, end.offset);
    selection.removeAllRanges();
    selection.addRange(picked);
    return true;
  }

  function spotIn(texts, at) {
    for (var i = 0; i < texts.length; i++) {
      var size = (texts[i].nodeValue || "").length;
      if (at <= size) { return { node: texts[i], offset: at }; }
      at -= size;
    }
    return null;
  }

  function commitEdit() {
    var state = editing;
    if (!state || state.pending) { return; }
    var typed = String(state.host.textContent || "").replace(/[\r\n\t]+/g, " ").replace(HTML_SPACE, "");
    var next = state.next;
    if (typed === state.old) {
      revertEdit("");
      if (next && editable() && mayEdit && within(next)) { startEdit(next, 0, next, (next.nodeValue || "").length); }
      return;
    }
    if (!typed) { revertEdit("Text can’t be empty here. Ask Agnes to remove it."); return; }
    if (typed.length > NEW_MAX) { revertEdit("That’s too long to change here. Ask Agnes instead."); return; }
    state.typed = typed;
    state.pending = true;
    state.host.contentEditable = "false";
    state.host.setAttribute("aria-busy", "true");
    state.host.classList.add("pub-edit-pending");
    showNote(state.host.getBoundingClientRect(), "Saving…", false);
    announce("Saving…");
    state.timer = window.setTimeout(function () {
      if (editing === state) { revertEdit("Couldn’t save the change. Try again."); }
    }, EDIT_WAIT_MS);
    post(onPage({
      type: "pub-edit", id: state.id, old: state.old, new: typed, prefix: state.prefix, suffix: state.suffix,
      occurrence: state.occurrence, count: state.count
    }));
  }

  function cellText(cell) {
    var walker = document.createTreeWalker(cell, NodeFilter.SHOW_TEXT, null);
    var node;
    while ((node = walker.nextNode())) {
      if (eligible(node)) { return node; }
    }
    return null;
  }

  function nextCellText(host, back) {
    var cell = closestEl(host, "td,th");
    var table = cell ? cell.closest("table") : null;
    if (!table) { return null; }
    var cells = Array.prototype.filter.call(table.querySelectorAll("td,th"), function (el) {
      return el.closest("table") === table;
    });
    var at = cells.indexOf(cell);
    for (var i = at + (back ? -1 : 1); i >= 0 && i < cells.length; i += back ? -1 : 1) {
      var text = cellText(cells[i]);
      if (text) { return text; }
    }
    return null;
  }

  function onEditKey(event) {
    if (!editing || editing.pending) {
      if (event.key !== "Tab") { event.preventDefault(); }
      return;
    }
    if (event.key === "Enter") {
      event.preventDefault();
      commitEdit();
    } else if (event.key === "Escape") {
      event.preventDefault();
      event.stopPropagation();
      var changed = String(editing.host.textContent || "") !== editing.old;
      revertEdit(changed ? "Edit cancelled. Nothing changed." : "");
    } else if ((event.key === "Home" || event.key === "End") && !event.shiftKey) {
      event.preventDefault();
      placeCaret(editing.host, event.key === "Home" ? 0 : (editing.host.textContent || "").length);
    } else if (event.key === "Tab") {
      var next = nextCellText(editing.host, event.shiftKey);
      if (!next) { return; }
      event.preventDefault();
      editing.next = next;
      commitEdit();
    }
  }

  function onEditPaste(event) {
    event.preventDefault();
    var text = event.clipboardData ? String(event.clipboardData.getData("text/plain") || "") : "";
    text = text.replace(/[\r\n\t]+/g, " ");
    if (text) { document.execCommand("insertText", false, text); }
  }

  function placeCaret(host, at, to) {
    var selection = window.getSelection();
    var text = host.firstChild;
    if (!selection || !text) { return; }
    var range = document.createRange();
    var size = (text.nodeValue || "").length;
    range.setStart(text, Math.min(at, size));
    if (typeof to === "number" && to > at) { range.setEnd(text, Math.min(to, size)); }
    else { range.collapse(true); }
    selection.removeAllRanges();
    selection.addRange(range);
  }

  function editId() {
    var bytes = new Uint8Array(9);
    try { window.crypto.getRandomValues(bytes); } catch (err) { return "e" + Date.now().toString(36) + Math.random().toString(36).slice(2, 10); }
    return "e" + Array.prototype.map.call(bytes, function (b) { return (b < 16 ? "0" : "") + b.toString(16); }).join("");
  }

  function startEdit(node, offset, endNode, endOffset) {
    if (editing || !mayEdit || held) { return false; }
    var found = eligible(node);
    if (!found) { return false; }
    var run = found.run;
    var parent = run.parent;
    var texts = found.texts;
    var raw = found.raw;
    var old = found.old;
    var place = tally(run, old);
    if (!place.occurrence) { return false; }
    var context = contextOf(texts);
    var before = 0;
    for (var i = 0; i < texts.length && texts[i] !== node; i++) { before += (texts[i].nodeValue || "").length; }
    var until = -1;
    if (endNode) {
      until = 0;
      for (var e = 0; e < texts.length && texts[e] !== endNode; e++) { until += (texts[e].nodeValue || "").length; }
      until = texts.indexOf(endNode) < 0 ? -1 : until + endOffset;
    }
    var lead = raw.length - raw.replace(/^[ \t\n\f\r]+/, "").length;
    var trail = raw.length - raw.replace(/[ \t\n\f\r]+$/, "").length;
    var nodes = runNodes(run);
    clearHover();
    var host = document.createElement("span");
    host.setAttribute(EDIT_ATTR, "");
    host.setAttribute("role", "textbox");
    host.setAttribute("aria-label", "Edit text. Enter saves, Escape cancels.");
    host.setAttribute("aria-multiline", "false");
    host.setAttribute("spellcheck", "true");
    try { host.contentEditable = "plaintext-only"; } catch (err) { host.contentEditable = "true"; }
    if (host.contentEditable !== "plaintext-only") { host.contentEditable = "true"; }
    host.textContent = old;
    var leadNode = document.createTextNode(raw.slice(0, lead));
    var trailNode = document.createTextNode(raw.slice(raw.length - trail));
    parent.insertBefore(leadNode, run.first);
    parent.insertBefore(host, run.first);
    parent.insertBefore(trailNode, run.first);
    for (var j = 0; j < nodes.length; j++) { parent.removeChild(nodes[j]); }
    editing = {
      id: editId(), host: host, lead: leadNode, trail: trailNode, nodes: nodes, parent: parent, old: old, typed: "",
      texts: texts, skip: lead,
      prefix: context.prefix, suffix: context.suffix, occurrence: place.occurrence, count: place.count,
      pending: false, timer: null, next: null
    };
    post(onPage({ type: "pub-edit-open", id: editing.id, old: old }));
    learned();
    hideChip();
    hideNote();
    host.addEventListener("keydown", onEditKey);
    host.addEventListener("paste", onEditPaste);
    host.addEventListener("drop", function (event) { event.preventDefault(); });
    host.addEventListener("blur", function () {
      if (editing && editing.host === host && !editing.pending) { commitEdit(); }
    });
    host.focus();
    var start = Math.max(0, Math.min(old.length, before + offset - lead));
    placeCaret(host, start, until < 0 ? undefined : Math.max(start, Math.min(old.length, until - lead)));
    return true;
  }

  function beginInEditor(node, offset, extra) {
    var now = Date.now();
    if (now - beginAt < BEGIN_GAP_MS) { return false; }
    if (!eligible(node)) { return false; }
    var value = node.nodeValue || "";
    var after = value.slice(offset, offset + 64);
    var atEnd = !after.replace(/\s+/g, "");
    var exact = atEnd ? value.slice(Math.max(0, offset - 64), offset) : after;
    if (!exact.replace(/\s+/g, "")) { return false; }
    var flat = flatten();
    var at = offsetOf(flat, node, atEnd ? offset - exact.length : offset);
    if (at < 0) { return false; }
    beginAt = now;
    var message = {
      type: "pub-edit-begin", exact: exact, edge: atEnd ? "end" : "start",
      prefix: flat.text.slice(Math.max(0, at - CTX), at),
      suffix: flat.text.slice(at + exact.length, at + exact.length + CTX)
    };
    if (extra && extra.key) { message.key = extra.key; }
    post(onPage(message));
    learned();
    return true;
  }

  function beginFormat(format) {
    var now = Date.now();
    if (now - beginAt < BEGIN_GAP_MS) { return false; }
    var quote = readQuote();
    if (!quote || quote.exact.length >= MAX_EXACT) { return false; }
    var selection = window.getSelection();
    var node = selection && selection.rangeCount ? selection.getRangeAt(0).startContainer : null;
    if (!node || node.nodeType !== 3 || !eligible(node)) { return false; }
    beginAt = now;
    hideChip();
    post(onPage({
      type: "pub-edit-begin", exact: quote.exact, prefix: quote.prefix, suffix: quote.suffix, before: quote.before, after: quote.after, edge: "start", format: format
    }));
    return true;
  }

  function beginFrom(node, offset, key) {
    if (!editable() || editing) { return false; }
    if (!mayEdit) { return beginInEditor(node, offset, { key: key || "" }); }
    if (!startEdit(node, offset)) { return false; }
    if (key) { document.execCommand("insertText", false, key); }
    return true;
  }

  function firstVisibleText() {
    var walker = document.createTreeWalker(document.body || document.documentElement, NodeFilter.SHOW_TEXT, null);
    var node;
    while ((node = walker.nextNode())) {
      if (!(node.nodeValue || "").trim() || !eligible(node)) { continue; }
      var box = node.parentElement ? node.parentElement.getBoundingClientRect() : null;
      if (box && box.bottom > viewTop() && box.top < viewBottom()) { return node; }
    }
    return null;
  }

  function pointRect(x, y) {
    return { left: x, right: x, top: y - 2, bottom: y + 14, width: 0, height: 16 };
  }

  function caretRect(node, offset) {
    try {
      var range = document.createRange();
      range.setStart(node, offset);
      range.collapse(true);
      var rects = range.getClientRects();
      if (rects.length) { return rects[0]; }
      var parent = node.parentElement;
      return parent ? parent.getBoundingClientRect() : null;
    } catch (err) {
      return null;
    }
  }

  function popButton(label, primary) {
    var button = chipButton(label, label);
    button.style.padding = "4px 10px";
    button.style.fontSize = "12px";
    button.style.background = primary ? "rgb(var(--pub-paper))" : "transparent";
    button.style.color = primary ? "rgb(var(--pub-ink))" : "rgb(var(--pub-paper))";
    button.style.boxShadow = primary ? "none" : "inset 0 0 0 1px rgba(var(--pub-paper),.45)";
    return button;
  }

  function hidePop() {
    if (!pop) { return; }
    var gone = pop;
    pop = null;
    if (gone.timer !== null) { window.clearTimeout(gone.timer); }
    if (gone.el.parentNode) { gone.el.parentNode.removeChild(gone.el); }
  }

  function placePop(el, rect) {
    el.style.left = "0px";
    var width = el.offsetWidth || 260;
    var height = el.offsetHeight || 36;
    var vw = document.documentElement.clientWidth;
    var below = rect.bottom + 8 + height <= viewBottom() || rect.top - height - 8 < viewTop();
    el.style.top = ((below ? rect.bottom + 8 : rect.top - height - 8) + window.scrollY) + "px";
    el.style.left = (Math.max(12, Math.min(rect.left, vw - width - 12)) + window.scrollX) + "px";
  }

  function showPop(kind, rect, text, actions, label, ms, focus) {
    hidePop();
    hideNote();
    hideChip();
    if (!rect) { return; }
    var el = document.createElement("span");
    el.setAttribute("data-pub-chip", "");
    el.setAttribute("data-pub-pop", "");
    el.setAttribute("data-agnes-chrome", "");
    el.setAttribute("role", "dialog");
    el.setAttribute("aria-label", label);
    el.style.cssText = noteStyle(false) + "display:flex;flex-wrap:wrap;align-items:center;gap:8px;visibility:hidden;";
    if (text) {
      var message = document.createElement("span");
      message.style.cssText = "all:initial;font:inherit;color:inherit;";
      message.textContent = text;
      el.appendChild(message);
    }
    var buttons = actions.map(function (action, i) {
      var button = chipAction(popButton(action.label, i === 0), action.run);
      el.appendChild(button);
      return button;
    });
    if (buttons.length && lastPointer !== "touch") {
      var hint = document.createElement("span");
      hint.style.cssText = "all:initial;font:inherit;font-size:11px;color:inherit;opacity:.6;";
      hint.textContent = "Esc";
      el.appendChild(hint);
    }
    el.style.maxWidth = "min(320px, calc(100vw - 24px))";
    document.documentElement.appendChild(el);
    placePop(el, rect);
    el.style.visibility = "visible";
    pop = { kind: kind, el: el, rect: rect, timer: ms ? window.setTimeout(hidePop, ms) : null };
    if (focus && buttons[0]) {
      try { buttons[0].focus({ preventScroll: true }); } catch (err) { buttons[0].focus(); }
    }
    if (text) { announce(text); }
  }

  function quoteAround(node, offset) {
    var value = node.nodeValue || "";
    var start = 0;
    var end = value.length;
    if (end > EDIT_MAX) {
      start = Math.max(0, offset - Math.floor(EDIT_MAX / 2));
      end = Math.min(value.length, start + EDIT_MAX);
    }
    var piece = value.slice(start, end);
    var lead = piece.length - piece.replace(/^\s+/, "").length;
    var exact = piece.replace(/^\s+|\s+$/g, "");
    if (!exact) { return null; }
    var flat = flatten();
    var at = offsetOf(flat, node, start + lead);
    if (at < 0) { return { exact: exact, prefix: "", suffix: "", before: 0, after: 0 }; }
    return {
      exact: exact,
      prefix: flat.text.slice(Math.max(0, at - CTX), at),
      suffix: flat.text.slice(at + exact.length, at + exact.length + CTX),
      before: joined(flat, at, false),
      after: joined(flat, at + exact.length, true)
    };
  }

  function readerNote(node, offset, rect) {
    if (!readOnly || readerNoted || presenting()) { return false; }
    readerNoted = true;
    var quote = mayComment ? quoteAround(node, offset) : null;
    var actions = quote ? [{ label: "Comment", run: function () {
      hidePop();
      post(onPage({ type: "pub-comment", exact: quote.exact, prefix: quote.prefix, suffix: quote.suffix, before: quote.before, after: quote.after }));
    } }] : [];
    showPop("reader", rect, quote ? "You can view and comment. Only editors change this page." :
      "Only editors change this page.", actions, "View only", READER_NOTE_MS, false);
    return true;
  }

  function changeAt(target) {
    var el = target && target.nodeType === 1 && target.closest ? target.closest(DIFF_MARKS) : null;
    if (!el || closestEl(el, MARKS) || linkOf(el)) { return null; }
    return el;
  }

  function textIn(node, last) {
    var walker = document.createTreeWalker(node, NodeFilter.SHOW_TEXT, null);
    var found = null;
    var next;
    while ((next = walker.nextNode())) {
      found = next;
      if (!last) { break; }
    }
    return found;
  }

  function besideText(del) {
    var prev = del.previousSibling;
    var next = del.nextSibling;
    if (prev && prev.nodeType === 3) { return prev; }
    if (prev && isWrapper(prev)) { return textIn(prev, true); }
    if (next && next.nodeType === 3) { return next; }
    if (next && isWrapper(next)) { return textIn(next, false); }
    return null;
  }

  function reverseOf(el) {
    var del = null;
    var span = null;
    var isDiffWord = function (node) {
      return !!node && node.nodeType === 1 && node.matches("span.agnes-diff-word[data-agnes-chrome]");
    };
    if (el.nodeName === "DEL") {
      del = el;
      if (!del.classList.contains("agnes-diff-gap")) {
        if (!isDiffWord(del.nextSibling)) { return null; }
        span = del.nextSibling;
      }
    } else {
      span = el;
      var before = span.previousSibling;
      if (before && before.nodeType === 1 && before.matches("del.agnes-diff-del[data-agnes-chrome]") &&
          !before.classList.contains("agnes-diff-gap")) { del = before; }
    }
    if (span && !isWrapper(span)) { return null; }
    var anchor = span ? textIn(span, false) : besideText(del);
    if (!anchor || !within(anchor)) { return null; }
    var run = runOf(anchor);
    var target = span || del;
    var parts = { before: "", after: "", found: false };
    var visit = function (node) {
      if (node === target) { parts.found = true; return; }
      if (node.nodeType === 3) {
        if (parts.found) { parts.after += node.nodeValue || ""; } else { parts.before += node.nodeValue || ""; }
        return;
      }
      if (isGap(node)) { return; }
      for (var child = node.firstChild; child; child = child.nextSibling) { visit(child); }
    };
    runNodes(run).forEach(visit);
    if (!parts.found) { return null; }
    var shown = span ? span.textContent || "" : "";
    var old = del ? del.textContent || "" : "";
    var head = parts.before;
    var tail = parts.after;
    var restored;
    if (span) {
      if (!old && /\s$/.test(head) && /^\s/.test(tail)) { tail = tail.replace(/^\s+/, ""); }
      restored = head + old + tail;
    } else {
      var lead = head.trim() && !/\s$/.test(head) ? " " : "";
      var gap = !head.trim() && tail && !/^\s/.test(tail) ? " " : "";
      restored = head + lead + old + gap + tail;
    }
    var current = trimmedOf(head + shown + parts.after);
    restored = trimmedOf(restored);
    if (!current || current.length > EDIT_MAX || /[\r\n]/.test(current)) { return null; }
    if (!restored || restored.length > NEW_MAX || restored === current) { return null; }
    var place = tally(run, current);
    if (!place.occurrence) { return null; }
    var context = contextOf(runTexts(run));
    return {
      current: current, restored: restored, anchor: anchor, prefix: context.prefix, suffix: context.suffix,
      occurrence: place.occurrence, count: place.count
    };
  }

  function openUndo(el, rect, caret) {
    var change = reverseOf(el);
    if (!change) {
      showPop("undo", rect, "Use Undo in the Agnes panel to undo this change.", [], "Change", NOTE_MS, false);
      return;
    }
    var id = editId();
    post(onPage({ type: "pub-undo-open", id: id, old: change.current }));
    var actions = [{ label: "Undo this change", run: function () { sendUndo(id, change, rect); } }];
    if (mayEdit) {
      actions.push({ label: "Edit text", run: function () {
        hidePop();
        if (caret && within(caret.node) && eligible(caret.node)) { startEdit(caret.node, caret.offset); }
        else if (within(change.anchor)) { startEdit(change.anchor, 0); }
      } });
    }
    showPop("undo", rect, "", actions, "Change", 0, true);
    if (pop && pop.kind === "undo") { pop.id = id; }
  }

  function offerEdit(caret, rect) {
    showPop("tap", rect, "", [{ label: "Edit", run: function () {
      hidePop();
      if (within(caret.node)) { beginFrom(caret.node, caret.offset); }
    } }], "Edit text", NOTE_MS, false);
  }

  function showChangedBy(data) {
    if (!pop || pop.kind !== "undo" || pop.id !== data.id) { return; }
    if (data.by !== "agnes" && data.by !== "you") { return; }
    var who = document.createElement("span");
    who.style.cssText = "all:initial;font:inherit;color:inherit;opacity:.75;";
    who.textContent = data.by === "agnes" ? "Changed by Agnes" : "Changed by you";
    pop.el.insertBefore(who, pop.el.firstChild);
    if (pop.rect) { placePop(pop.el, pop.rect); }
  }

  function sendUndo(id, change, rect) {
    if (undoing) { return; }
    hidePop();
    showNote(rect, "Undoing…", false);
    announce("Undoing…");
    undoing = { id: id, rect: rect, timer: window.setTimeout(function () {
      if (undoing && undoing.id === id) {
        undoing = null;
        showNote(rect, "Couldn’t undo the change. Try again.", true);
      }
    }, EDIT_WAIT_MS) };
    post(onPage({
      type: "pub-undo-change", id: id, old: change.restored, new: change.current, prefix: change.prefix,
      suffix: change.suffix, occurrence: change.occurrence, count: change.count
    }));
  }

  function settleUndo(data) {
    var state = undoing;
    if (!state || data.id !== state.id) { return; }
    undoing = null;
    window.clearTimeout(state.timer);
    if (data.ok === true) {
      hideNote();
      announce("Change undone.");
      return;
    }
    var message = typeof data.message === "string" && data.message ? data.message.slice(0, 200) : "Couldn’t undo the change.";
    showNote(state.rect, message, true);
    announce(message);
  }

  function formKey(target) {
    return !!target && target.nodeType === 1 && target !== document.body && target !== document.documentElement &&
      blockedBy(target, INTERACTIVE);
  }

  function caretFor(event, x, y) {
    var target = event.target;
    if (!target || target.nodeType !== 1 || closestEl(target, MARKS)) { return null; }
    var caret = caretAt(x, y);
    if (!caret || !caret.node || caret.node.nodeType !== 3 || !within(caret.node) || !target.contains(caret.node)) { return null; }
    if (!overText(caret.node, caret.offset, x, y)) { return null; }
    return caret;
  }

  function overText(node, offset, x, y) {
    var size = (node.nodeValue || "").length;
    var from = Math.max(0, offset - 1);
    var to = Math.min(size, offset + 1);
    if (to <= from) { return false; }
    try {
      var range = document.createRange();
      range.setStart(node, from);
      range.setEnd(node, to);
      var rects = range.getClientRects();
      for (var i = 0; i < rects.length; i++) {
        var r = rects[i];
        if (x >= r.left - 6 && x <= r.right + 6 && y >= r.top - 3 && y <= r.bottom + 3) { return true; }
      }
    } catch (err) {
      return false;
    }
    return false;
  }

  if (VIEWER) {
    document.addEventListener("pointerdown", function (event) {
      lastPointer = event.pointerType || "mouse";
      press = null;
      if (lastPointer !== "touch" || !event.isTrusted || !event.isPrimary || !editable() || editing) { return; }
      press = { x: event.clientX, y: event.clientY, at: Date.now(), target: event.target };
    }, true);
    document.addEventListener("pointermove", function (event) {
      if (press && (Math.abs(event.clientX - press.x) > PRESS_SLOP || Math.abs(event.clientY - press.y) > PRESS_SLOP)) {
        press = null;
      }
    }, true);
    document.addEventListener("pointercancel", function () { press = null; }, true);
    window.addEventListener("scroll", function () { press = null; }, true);
    document.addEventListener("contextmenu", function (event) {
      if (!press || Date.now() - press.at < LONG_PRESS_MS - 50) { return; }
      var caret = caretFor({ target: press.target }, press.x, press.y);
      if (caret && eligible(caret.node)) { event.preventDefault(); }
    }, true);
    document.addEventListener("pointerup", function (event) {
      var pressed = press;
      press = null;
      if (!pressed || !event.isTrusted || event.pointerType !== "touch" || Date.now() - pressed.at < LONG_PRESS_MS) { return; }
      var caret = caretFor({ target: pressed.target }, pressed.x, pressed.y);
      if (caret && beginFrom(caret.node, caret.offset)) { event.preventDefault(); }
    }, true);

    document.addEventListener("pointerdown", function (event) {
      if (pop && !(event.target && pop.el.contains(event.target))) { hidePop(); }
    }, true);
    document.addEventListener("keydown", function (event) {
      if (!pop || event.key !== "Escape") { return; }
      event.preventDefault();
      event.stopPropagation();
      hidePop();
    }, true);

    var downAt = null;
    var openLater = null;
    document.addEventListener("mousedown", function (event) {
      downAt = { x: event.clientX, y: event.clientY };
      if (openLater !== null) { window.clearTimeout(openLater); openLater = null; }
    }, true);
    document.addEventListener("click", function (event) {
      if (!event.isTrusted || event.defaultPrevented || event.detail > 1) { return; }
      if (downAt && (Math.abs(event.clientX - downAt.x) > 4 || Math.abs(event.clientY - downAt.y) > 4)) { return; }
      if (event.button !== 0 || event.altKey || event.ctrlKey || event.metaKey || event.shiftKey) { return; }
      if (editing && editing.pending && !presenting() && mayEdit && lastPointer !== "touch") {
        var queued = caretFor(event, event.clientX, event.clientY);
        if (queued && eligible(queued.node) && !editing.host.contains(queued.node)) {
          editing.queued = queuedAt(queued.node, queued.offset);
        }
        return;
      }
      if (editing || presenting()) { return; }
      var change = mayUndo && !held ? changeAt(event.target) : null;
      if (change) {
        event.preventDefault();
        var at = caretAt(event.clientX, event.clientY);
        openUndo(change, change.getBoundingClientRect(), at && at.node && at.node.nodeType === 3 ? at : null);
        return;
      }
      if (lastPointer === "touch" && !readOnly && !editable()) { return; }
      var selection = window.getSelection();
      if (selection && !selection.isCollapsed) { return; }
      var caret = caretFor(event, event.clientX, event.clientY);
      if (!caret || !eligible(caret.node)) { return; }
      if (editable()) {
        if (lastPointer === "touch") { offerEdit(caret, pointRect(event.clientX, event.clientY)); }
        else if (mayEdit) { beginFrom(caret.node, caret.offset); }
        else {
          openLater = window.setTimeout(function () {
            openLater = null;
            var now = window.getSelection();
            if (now && !now.isCollapsed) { return; }
            if (within(caret.node)) { beginFrom(caret.node, caret.offset); }
          }, 320);
        }
        return;
      }
      readerNote(caret.node, caret.offset, pointRect(event.clientX, event.clientY));
    });

    document.addEventListener("keydown", function (event) {
      if (event.isTrusted && editing && editing.pending && editing.queued &&
          !event.metaKey && !event.ctrlKey && !event.altKey) {
        if (typeof event.key === "string" && event.key.length === 1) {
          event.preventDefault();
          editing.queued.keys += event.key;
        } else if (event.key === "Backspace" && editing.queued.keys) {
          event.preventDefault();
          editing.queued.keys = editing.queued.keys.slice(0, -1);
        } else if (event.key === "Enter" && editing.queued.keys) {
          event.preventDefault();
          editing.queued.commit = true;
        } else if ((event.key === "End" || event.key === "Home") && !event.shiftKey && !editing.queued.keys) {
          event.preventDefault();
          editing.queued.at = event.key === "End" ? -1 : 0;
          editing.queued.node = null;
        }
        return;
      }
      if (!event.isTrusted || event.isComposing || editing) { return; }
      var mod = event.metaKey || event.ctrlKey;
      var lower = String(event.key || "").toLowerCase();
      if (mod && !event.altKey && !event.shiftKey && lower === "z") {
        if (!mayEdit || held || presenting() || formKey(event.target)) { return; }
        event.preventDefault();
        post(onPage({ type: "pub-undo" }));
        return;
      }
      if (mod && !event.altKey && !event.shiftKey && (lower === "b" || lower === "i")) {
        if (!mayBegin || !editable() || formKey(event.target)) { return; }
        if (beginFormat(lower === "b" ? "bold" : "italic")) { event.preventDefault(); }
        return;
      }
      if (event.key === "Escape" && chip && !formKey(event.target)) {
        hideChip();
        var cleared = window.getSelection();
        if (cleared) { cleared.removeAllRanges(); }
        return;
      }
      var replacing = !mod && !event.altKey && mayEdit && editable() && !formKey(event.target) &&
        (event.key === "Backspace" || event.key === "Delete" || event.key === "Enter" || event.key === "F2" ||
          (typeof event.key === "string" && event.key.length === 1));
      if (replacing) {
        var ranged = window.getSelection();
        var span = ranged && !ranged.isCollapsed ? selectedRun(ranged) : null;
        if (span && startEdit(span.node, span.offset, span.end, span.endOffset)) {
          event.preventDefault();
          if (event.key === "Backspace" || event.key === "Delete") { document.execCommand("delete"); }
          else if (event.key.length === 1) { document.execCommand("insertText", false, event.key); }
          return;
        }
      }
      if ((event.key === "Backspace" || event.key === "Delete") && !mod && !event.altKey && editable() && mayEdit && !formKey(event.target)) {
        var caretSel = window.getSelection();
        if (caretSel && caretSel.isCollapsed && caretSel.rangeCount && caretSel.focusNode && caretSel.focusNode.nodeType === 3 &&
            eligible(caretSel.focusNode) && startEdit(caretSel.focusNode, caretSel.focusOffset)) {
          event.preventDefault();
          document.execCommand(event.key === "Backspace" ? "delete" : "forwardDelete");
        }
        return;
      }
      var printable = !mod && !event.altKey && typeof event.key === "string" && event.key.length === 1 && event.key !== " ";
      if (printable) {
        if (formKey(event.target)) { return; }
        var sel = window.getSelection();
        if (!sel || !sel.isCollapsed || sel.rangeCount === 0) { return; }
        var at = sel.focusNode;
        var off = sel.focusOffset;
        if (!at || at.nodeType !== 3 || !eligible(at)) { return; }
        if (editable()) {
          if (beginFrom(at, off, event.key)) { event.preventDefault(); }
        } else if (readerNote(at, off, caretRect(at, off))) {
          event.preventDefault();
        }
        return;
      }
      if (event.key === "Tab" && !event.shiftKey && chip && !formKey(event.target)) {
        var first = chip.querySelector("button");
        if (first) {
          event.preventDefault();
          first.focus();
        }
        return;
      }
      if (event.key !== "Enter" && event.key !== "F2") { return; }
      if (!editable() || event.altKey || mod || event.shiftKey) { return; }
      if (formKey(event.target)) { return; }
      var selection = window.getSelection();
      if (event.key === "F2" && (!selection || selection.rangeCount === 0)) {
        var start = firstVisibleText();
        if (start && beginFrom(start, 0)) { event.preventDefault(); }
        return;
      }
      if (!selection || selection.rangeCount === 0) { return; }
      var node = selection.focusNode;
      var offset = selection.focusOffset;
      if (!selection.isCollapsed) {
        var picked = selectedRun(selection);
        if (!picked) { return; }
        node = picked.node;
        offset = picked.offset;
      }
      if (!node || node.nodeType !== 3) { return; }
      if (beginFrom(node, offset)) { event.preventDefault(); }
    });

    document.addEventListener("mousemove", function (event) {
      pointerAt = { x: event.clientX, y: event.clientY };
      if (restTimer !== null) { window.clearTimeout(restTimer); restTimer = null; }
      if (!editable() || editing || lastPointer === "touch") { clearHover(); return; }
      setPeek(event.altKey && !event.ctrlKey && !event.metaKey);
      if (editHint && !hintShown) {
        restTimer = window.setTimeout(function () {
          restTimer = null;
          offerHint();
        }, 500);
      }
      if (!peeking) { return; }
      if (hoverFrame) { return; }
      hoverFrame = window.requestAnimationFrame(function () {
        hoverFrame = 0;
        if (pointerAt) { peekAt(pointerAt.x, pointerAt.y); }
      });
    }, { passive: true });
    document.addEventListener("keydown", function (event) {
      if (event.key === "Alt" && !event.ctrlKey && !event.metaKey) { setPeek(true); }
    });
    document.addEventListener("keyup", function (event) {
      if (event.key === "Alt") { setPeek(false); }
    });
    window.addEventListener("blur", function () { setPeek(false); });
    window.addEventListener("scroll", function () {
      if (restTimer !== null) { window.clearTimeout(restTimer); restTimer = null; }
      if (peeking) {
        drawPeek();
        if (pointerAt) { peekAt(pointerAt.x, pointerAt.y); }
      }
    }, { passive: true });
    document.addEventListener("mouseleave", function () {
      pointerAt = null;
      if (restTimer !== null) { window.clearTimeout(restTimer); restTimer = null; }
      clearHover();
    });
  }

  post({ type: "pub-ready" });
  reportScroll();
  reportMarks();
})();
