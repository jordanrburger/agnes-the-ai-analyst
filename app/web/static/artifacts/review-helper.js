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

  var MAX_EXACT = 2000;
  var MAX_COPY = 100000;
  var CTX = 32;
  var ATTR = "data-pub-tid";
  var RUN_TAG = "pub-run";
  var runs = [];
  var SCROLL_THROTTLE_MS = 200;
  var SELECTION_DEBOUNCE_MS = 350;

  var style = document.createElement("style");
  style.textContent = ":root{--pub-hl:250,204,21;--pub-ink:18,20,42;--pub-paper:255,255,255;--pub-shade:0,0,0;" +
    "--pub-radius:999px;--pub-hl-edge:212,114,6}" +
    "[data-pub-chip] button:focus-visible{outline:2px solid rgb(var(--pub-ink))!important;" +
    "outline-offset:2px!important}" + (VIEWER ?
    "mark[" + ATTR + "]{background:rgba(var(--pub-hl),.28);color:inherit;" +
    "border-radius:2px;cursor:pointer;transition:background .2s}" +
    "mark[" + ATTR + "]:hover,mark[" + ATTR + "]:focus-visible{background:rgba(var(--pub-hl),.5);outline:none}" +
    "mark[" + ATTR + "].pub-active,mark[" + ATTR + "].pub-revealed{background:rgba(var(--pub-hl),.6)}" +
    ".pub-focus mark[" + ATTR + "]:not(.pub-active):not(.pub-revealed):not(:hover){background:rgba(var(--pub-hl),.12)}" +
    "mark[" + ATTR + "].pub-active{background:rgba(var(--pub-hl),.55);box-shadow:inset 0 -2px 0 rgb(var(--pub-hl-edge))}" +
    "@media (prefers-color-scheme: dark){:root{--pub-hl-edge:var(--pub-hl)}mark[" + ATTR + "]{background:rgba(var(--pub-hl),.16);" +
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
  function locateExact(text, spec) {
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
      if (score > bestScore) { bestScore = score; best = at; }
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
  function locateNormalized(text, spec) {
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
      if (score > bestScore) { bestScore = score; best = at; }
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
  function locate(text, spec) {
    var exact = String(spec.exact || "");
    if (!exact) { return null; }
    var at = locateExact(text, spec);
    if (at >= 0) { return { start: at, end: at + exact.length }; }
    try {
      return locateNormalized(text, spec);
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
    unwrapAll(document.querySelectorAll("mark[" + ATTR + "]"));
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

  function newMark(tid, first) {
    var mark = document.createElement("mark");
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
      try {
        var target = piece.node;
        if (piece.from > 0) { target = target.splitText(piece.from); }
        if (piece.to - piece.from < target.nodeValue.length) { target.splitText(piece.to - piece.from); }
        var mark = newMark(tid, made === 0);
        target.parentNode.insertBefore(mark, target);
        mark.appendChild(target);
        keepInFlow(mark);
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
      var span = locate(flat.text, spec);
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
    var all = document.querySelectorAll("mark[" + ATTR + "]");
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
    var marks = document.querySelectorAll("mark[" + ATTR + "]");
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
        if (target.nodeName === "MARK" && target.hasAttribute(ATTR)) { continue; }
        if (target === document.documentElement || target.hasAttribute("lang") ||
            (target.querySelector && target.querySelector("[lang]"))) { relevant = true; break; }
      }
      if (!relevant) { return; }
      retryTimer = window.setTimeout(retryTranslations, RETRY_MS);
    }).observe(document.documentElement, {
      attributes: true, subtree: true, attributeFilter: ["lang", "class", "hidden", "style"]
    });
  }

  function readQuote() {
    var selection = window.getSelection();
    if (!selection || selection.isCollapsed || selection.rangeCount === 0) {
      return null;
    }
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
    return onPage({
      type: "pub-select", exact: exact, prefix: prefix, suffix: suffix,
      text: String(selection.toString()).slice(0, MAX_COPY)
    });
  }

  var reported = false;
  var mayComment = false;
  var mayLink = false;
  var chip = null;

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
      "background:rgb(var(--pub-ink));color:rgb(var(--pub-paper));" +
      "font:600 13px/1.2 system-ui,-apple-system,'Segoe UI',sans-serif;cursor:pointer;" +
      "box-shadow:0 4px 14px rgba(var(--pub-shade),.18);";
    button.addEventListener("mousedown", function (event) { event.preventDefault(); });
    return button;
  }

  function passageFragment() {
    var api = window.AgnesPassage;
    if (!api || typeof api.capture !== "function" || typeof api.withPassage !== "function") { return ""; }
    var captured = api.capture(window.getSelection());
    if (!captured) { return ""; }
    var spec = api.selector(captured.text, captured.start, captured.end, api.LINK_EXACT);
    return spec ? api.withPassage(window.location.hash, spec) || "" : "";
  }

  function presenting() {
    return document.documentElement.classList.contains("agnes-presenting");
  }

  var lastQuote = null;

  function showChip(quote) {
    hideChip();
    lastQuote = quote;
    if (presenting()) { return; }
    var selection = window.getSelection();
    if (!selection || selection.rangeCount === 0) { return; }
    var rect = selection.getRangeAt(0).getBoundingClientRect();
    if (!rect || (!rect.width && !rect.height)) { return; }
    var fragment = mayLink ? passageFragment() : "";
    if (!mayComment && !fragment) { return; }
    var bar = document.createElement("span");
    bar.setAttribute("data-pub-chip", "");
    bar.setAttribute("data-agnes-chrome", "");
    bar.style.cssText = "all:initial;position:absolute;z-index:2147483647;display:flex;gap:6px;";
    if (mayComment) {
      var comment = chipButton("Comment", "Comment on the selected text");
      comment.addEventListener("click", function (event) {
        event.preventDefault();
        event.stopPropagation();
        hideChip();
        post(onPage({ type: "pub-comment", exact: quote.exact, prefix: quote.prefix, suffix: quote.suffix }));
      });
      bar.appendChild(comment);
    }
    if (fragment) {
      var link = chipButton("Copy link", "Copy a link to the selected text");
      link.addEventListener("click", function (event) {
        event.preventDefault();
        event.stopPropagation();
        hideChip();
        post(onPage({ type: "pub-passage-link", fragment: fragment }));
      });
      bar.appendChild(link);
    }
    var width = fragment && mayComment ? 200 : 110;
    var above = rect.top - 40;
    var top = (above > 4 ? above : rect.bottom + 8) + window.scrollY;
    var left = Math.max(8, Math.min(rect.right + window.scrollX - 40,
      window.scrollX + document.documentElement.clientWidth - width));
    bar.style.top = top + "px";
    bar.style.left = left + "px";
    document.documentElement.appendChild(bar);
    chip = bar;
  }

  document.addEventListener("mouseup", function (event) {
    if (event.target && event.target.closest && event.target.closest("[data-pub-chip]")) { return; }
    window.setTimeout(function () {
      var quote = readQuote();
      if (!quote) { return; }
      reported = true;
      post(quote);
      if (VIEWER && (mayComment || mayLink)) { showChip(quote); }
    }, 0);
  });
  document.addEventListener("keyup", function (event) {
    if (!VIEWER || !(mayComment || mayLink)) { return; }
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
    if (selectionTimer !== null) { window.clearTimeout(selectionTimer); }
    selectionTimer = window.setTimeout(function () {
      selectionTimer = null;
      var quote = readQuote();
      if (quote) {
        reported = true;
        quote.pending = true;
        post(quote);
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
    if (first) { post({ type: "pub-open", tid: first.getAttribute(ATTR) }); }
  });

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
    post({ type: "pub-scroll", y: Number(y) || 0 });
  }
  window.addEventListener("scroll", function () {
    if (scrollTimer !== null) { return; }
    scrollTimer = window.setTimeout(reportScroll, SCROLL_THROTTLE_MS);
  }, true);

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
    if (data.type === "pub-anchors") { applyAnchors(data.anchors || []); }
    if (data.type === "pub-preselect" && event.source === window.parent && event.origin === ORIGIN) {
      preselectPassage(data);
    }
    if (data.type === "pub-reveal" && typeof data.tid === "string") { reveal(data.tid); }
    if (data.type === "pub-config" && event.source === window.parent && event.origin === ORIGIN) {
      mayComment = data.comment === true;
      mayLink = data.link === true;
      if (!mayComment && !mayLink) { hideChip(); } else if (chip && lastQuote) { showChip(lastQuote); }
    }
    if (data.type === "pub-active") { markActive(typeof data.tid === "string" ? data.tid : ""); }
  });

  var activeTid = "";
  function markActive(tid) {
    activeTid = tid;
    var marks = document.querySelectorAll("mark[" + ATTR + "]");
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

  function bestTies(hay, needle, prefix, suffix) {
    var best = -1;
    var ties = 0;
    var from = 0;
    for (;;) {
      var at = hay.indexOf(needle, from);
      if (at < 0) { break; }
      var score = overlap(hay.slice(Math.max(0, at - CTX), at), prefix, true) +
        overlap(hay.slice(at + needle.length, at + needle.length + CTX), suffix, false);
      if (score > best) { best = score; ties = 1; } else if (score === best) { ties += 1; }
      from = at + 1;
    }
    return ties;
  }

  function tiedBest(text, spec) {
    var raw = bestTies(text, spec.exact, String(spec.prefix || ""), String(spec.suffix || ""));
    if (raw > 0) { return raw > 1; }
    var needle = collapseText(spec.exact).replace(/^ +/, "").replace(/ +$/, "");
    if (!needle) { return false; }
    return bestTies(collapseFlat(text).text, needle, collapseText(spec.prefix), collapseText(spec.suffix)) > 1;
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
      var span = locate(flat.text, spec);
      range = span && span.end > span.start ? rangeFor(flat, span.start, span.end) : null;
      if (range && tiedBest(flat.text, spec)) {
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
    return box.top >= 0 && box.bottom <= window.innerHeight && box.left >= 0 && box.right <= window.innerWidth;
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
    var fits = box.bottom - box.top <= window.innerHeight;
    var target = fits ? nearestMiddle(entries, box) : entries[0].target;
    if (!target || !target.scrollIntoView) { return; }
    target.scrollIntoView({ block: fits ? "center" : "start", inline: "nearest", behavior: scrollBehavior() });
  }

  var revealTimer = null;
  function reveal(tid) {
    var marks = document.querySelectorAll("mark[" + ATTR + "]");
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

  post({ type: "pub-ready" });
  reportScroll();
})();
