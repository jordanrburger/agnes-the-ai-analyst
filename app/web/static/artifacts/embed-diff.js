/* The "what changed" highlight of the compare modal's side-by-side preview.
 *
 * WHERE THIS RUNS. Appended by the reader host to a version EMBED
 * (/p/{s}/v/{n}/embed?vs={other}) after the last byte of the author's HTML,
 * inside the document's sandboxed opaque origin. It calls no API, reads no
 * cookie, stores nothing, and builds its nodes with createElement/textContent
 * -- nothing here parses markup.
 *
 * WHAT IT DOES. The server compared the two versions block by block
 * (src/artifacts/visual_diff.py) and listed, in the JSON island
 * #agnes-embed-diff, the texts of THIS version's blocks that the other one
 * does not have. This script finds those blocks in the rendered page and
 * tints them: green on the newer side, red on the older. A small pill
 * bottom-right counts them and steps between them.
 *
 * normalize() MUST stay identical to src/artifacts/visual_diff.py::normalize,
 * and the block and box tag lists to BLOCK_TAGS and LEAF_TAGS there: the server computes the keys,
 * this matches them against the DOM text.
 *
 * It runs twice -- on DOMContentLoaded and again after 1200 ms -- because
 * some artifacts render their text from data with their own scripts. It never
 * throws: a highlight is a hint, never a reason for the preview to break.
 *
 * INLINE MODE. When the island also carries "removed" (the owner's working
 * copy preview), each block lists its word changes as {old, new, before}.
 * The new words are wrapped in a tinted <span data-agnes-chrome> and the old
 * ones are struck through in a <del data-agnes-chrome> right before them,
 * found by the words just before the change; a change that cannot be found
 * falls back to a leading <del> and a tinted block. The words are inserted
 * with textContent; both kinds of node are undone and rebuilt on every pass
 * so they never leak into the text the keys are matched against.
 *
 * Colours use the var(--x, fallback) form (the raw-hex design guard).
 */
(function () {
  "use strict";

  var BLOCKS = "h1,h2,h3,h4,h5,h6,p,li,td,th,pre,blockquote,figcaption,dt,dd";
  var LEAVES = "div,section,article,aside,header,footer";
  var ANY = BLOCKS + "," + LEAVES;
  var MAX_KEY = 200;
  var MARK = "agnes-diff-mark";

  var CSS =
    ".agnes-diff-mark-new, .agnes-diff-mark-line { --agnes-diff-ink: var(--agnes-diff-new, #16a34a); }\n" +
    ".agnes-diff-mark-new { --agnes-diff-tint: rgba(34,197,94,.18); }\n" +
    ".agnes-diff-mark-old, .agnes-diff-del { --agnes-diff-tint: rgba(239,68,68,.14); }\n" +
    ".agnes-diff-mark-old { --agnes-diff-ink: var(--agnes-diff-old, #dc2626); }\n" +
    ".agnes-diff-mark-new, .agnes-diff-mark-old { background: var(--agnes-diff-tint) !important;" +
    " box-shadow: inset 3px 0 0 var(--agnes-diff-ink) !important; }\n" +
    ".agnes-diff-worded { background: color-mix(in srgb, var(--agnes-diff-tint) 40%, transparent) !important; }\n" +
    ".agnes-diff-word { border-radius: 2px; overflow-wrap: anywhere;" +
    " background: color-mix(in srgb, var(--agnes-diff-ink) 35%, transparent) !important; }\n" +
    ".agnes-diff-mark-old .agnes-diff-word { text-decoration: line-through; }\n" +
    ".agnes-diff-bar { position: absolute; z-index: 1; width: 3px; border-radius: 2px; pointer-events: none;" +
    " background: var(--agnes-diff-new, #16a34a); }\n" +
    ".agnes-diff-del { display: inline-block; max-width: 100%; overflow-wrap: anywhere; text-decoration: line-through !important; margin-right: .25em; font-weight: inherit;" +
    " color: inherit; background: var(--agnes-diff-tint) !important; border-radius: 2px; }\n" +
    ".agnes-diff-gap { margin-left: .25em; }\n" +
    ".agnes-diff-focus { outline: 2px solid var(--agnes-diff-focus, #2563eb) !important; outline-offset: 2px; }\n" +
    ".agnes-diff-pill { position: fixed; right: 1rem; bottom: 1rem; z-index: 2147483000;" +
    " display: flex; align-items: center; gap: .35rem; padding: .3rem .6rem; border-radius: 999px;" +
    " border: 1px solid var(--agnes-diff-line, #d8e0ea); background: var(--agnes-diff-panel, #ffffff);" +
    " color: var(--agnes-diff-ink, #1f2a37); box-shadow: 0 2px 10px rgba(13,22,34,.18);" +
    " font: 500 12px/1.3 -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, Arial, sans-serif; }\n" +
    ".agnes-diff-pill button { all: unset; cursor: pointer; padding: 0 .3rem; border-radius: 4px; font-size: 13px; }\n" +
    ".agnes-diff-pill button:hover { background: rgba(13,22,34,.08); }\n";

  function normalize(text) {
    return String(text || "")
      .replace(/[​‌‍⁠﻿]/g, "")
      .replace(/\s+/g, " ")
      .replace(/^ | $/g, "");
  }

  function truncate(text) {
    // Code points, like Python slicing -- not UTF-16 units.
    var chars = Array.from ? Array.from(text) : text.split("");
    return chars.length > MAX_KEY ? chars.slice(0, MAX_KEY).join("") : text;
  }

  function readIsland() {
    var node = document.getElementById("agnes-embed-diff");
    if (!node) return null;
    var data = JSON.parse(node.textContent || "{}");
    var keys = Object.create(null);
    var list = Array.isArray(data.keys) ? data.keys : [];
    for (var i = 0; i < list.length; i++) keys[String(list[i])] = true;
    var removed = Object.create(null);
    var raw = data.removed;
    if (raw && typeof raw === "object" && !Array.isArray(raw)) {
      var names = Object.keys(raw);
      for (var j = 0; j < names.length; j++) {
        var items = Array.isArray(raw[names[j]]) ? raw[names[j]] : [];
        var changes = [];
        for (var c = 0; c < items.length; c++) {
          var item = items[c] || {};
          changes.push({ old: String(item.old || ""), new: String(item.new || ""), before: String(item.before || "") });
        }
        if (changes.length) removed[names[j]] = changes;
      }
    }
    var words = Object.create(null);
    var given = data.words && typeof data.words === "object" ? data.words : {};
    for (var key in given) {
      if (Object.prototype.hasOwnProperty.call(given, key) && Array.isArray(given[key])) words[key] = given[key];
    }
    return { side: data.side === "old" ? "old" : "new", keys: keys, words: words, removed: removed };
  }

  var state = { diff: null, marked: [], index: -1, pill: null, label: null, nav: [] };

  function ensureStyle() {
    if (document.getElementById("agnes-diff-style")) return;
    var style = document.createElement("style");
    style.id = "agnes-diff-style";
    style.textContent = CSS;
    (document.head || document.documentElement).appendChild(style);
  }

  function isOurs(el) {
    return state.pill && state.pill.contains(el);
  }

  function glue(nodes) {
    var current = nodes[0];
    for (var i = 1; i < nodes.length; i++) {
      var next = nodes[i];
      if (current && next && current.nodeType === 3 && next.nodeType === 3 && current.nextSibling === next) {
        current.data += next.data;
        next.parentNode.removeChild(next);
      } else {
        current = next;
      }
    }
  }

  function readable(el) {
    if (!el.querySelector("script,style,template")) return el.textContent;
    var copy = el.cloneNode(true);
    var hidden = copy.querySelectorAll("script,style,template");
    for (var h = 0; h < hidden.length; h++) hidden[h].parentNode.removeChild(hidden[h]);
    return copy.textContent;
  }

  function unmark() {
    var bars = document.querySelectorAll(".agnes-diff-bar");
    for (var f = 0; f < bars.length; f++) bars[f].parentNode.removeChild(bars[f]);
    var stale = document.querySelectorAll("del.agnes-diff-del[data-agnes-chrome]");
    for (var s = 0; s < stale.length; s++) {
      var strike = stale[s];
      var around = [strike.previousSibling, strike.nextSibling];
      strike.parentNode.removeChild(strike);
      glue(around);
    }
    var words = document.querySelectorAll("span.agnes-diff-word[data-agnes-chrome]");
    for (var w = 0; w < words.length; w++) {
      var word = words[w];
      var parent = word.parentNode;
      var sequence = [word.previousSibling];
      while (word.firstChild) {
        sequence.push(word.firstChild);
        parent.insertBefore(word.firstChild, word);
      }
      sequence.push(word.nextSibling);
      parent.removeChild(word);
      glue(sequence);
    }
  }

  function textMap(el) {
    var walker = document.createTreeWalker(el, NodeFilter.SHOW_TEXT);
    var text = "";
    var map = [];
    var node;
    while ((node = walker.nextNode())) {
      if (node.parentNode && node.parentNode.closest && node.parentNode.closest("del[data-agnes-chrome], [data-pub-chip]")) continue;
      var data = node.data;
      for (var i = 0; i < data.length; i++) {
        var ch = data.charAt(i);
        if (/[\u200B\u200C\u200D\u2060\uFEFF]/.test(ch)) continue;
        if (/\s/.test(ch)) {
          if (!text.length || text.charAt(text.length - 1) === " ") continue;
          ch = " ";
        }
        text += ch;
        map.push([node, i]);
      }
    }
    return { text: text, map: map };
  }

  function strike(words, gap) {
    var del = document.createElement("del");
    del.className = gap ? "agnes-diff-del agnes-diff-gap" : "agnes-diff-del";
    del.setAttribute("data-agnes-chrome", "");
    del.textContent = words;
    return del;
  }

  function placeInline(el, change) {
    var needle = change.before ? change.before + (change.new ? " " + change.new : "") : change.new;
    if (!needle) return false;
    var found = textMap(el);
    var tail = found.text.length - needle.length;
    var at = tail >= 0 && found.text.slice(tail) === needle ? tail : found.text.indexOf(needle);
    if (at < 0) return false;
    var range = document.createRange();
    if (!change.new) {
      var last = found.map[at + needle.length - 1];
      range.setStart(last[0], last[1] + 1);
      range.collapse(true);
      if (change.old) range.insertNode(strike(change.old, true));
      return true;
    }
    var from = found.map[at + needle.length - change.new.length];
    var to = found.map[at + needle.length - 1];
    range.setStart(from[0], from[1]);
    range.setEnd(to[0], to[1] + 1);
    var span = document.createElement("span");
    span.className = "agnes-diff-word";
    span.setAttribute("data-agnes-chrome", "");
    span.appendChild(range.extractContents());
    range.insertNode(span);
    if (change.old) span.parentNode.insertBefore(strike(change.old), span);
    return true;
  }

  function mark() {
    var cls = MARK + "-" + state.diff.side;
    unmark();
    var nodes = document.querySelectorAll(ANY);
    var marked = [];
    var inserts = [];
    for (var i = 0; i < nodes.length; i++) {
      var el = nodes[i];
      if (isOurs(el)) continue;
      if (el.matches(LEAVES) && el.querySelector(ANY)) continue;
      var key = truncate(normalize(readable(el)));
      var inline = key ? state.diff.removed[key] : undefined;
      if (inline) {
        for (var q = inserts.length - 1; q >= 0; q--) {
          if (inserts[q][2] === key && inserts[q][0].contains(el)) inserts.splice(q, 1);
        }
        inserts.push([el, inline, key]);
      }
      if (key && (state.diff.keys[key] === true || inline)) {
        if (!inline) {
          el.classList.add(cls);
          markWords(el, state.diff.words[key]);
        }
        // Count only the outermost marked block: a <p> inside a marked <li>
        // is the same change, not a second one.
        var outer = true;
        for (var j = 0; j < marked.length; j++) {
          if (marked[j].contains(el)) {
            outer = false;
            break;
          }
        }
        if (outer) marked.push(el);
      }
    }
    for (var k = 0; k < inserts.length; k++) {
      var block = inserts[k][0];
      var changes = inserts[k][1];
      var inline = true;
      var done = {};
      for (var m = 0; m < changes.length; m++) {
        var sig = [changes[m].old, changes[m].new, changes[m].before].join("\u0000");
        if (done[sig]) continue;
        done[sig] = true;
        var placed = false;
        try {
          placed = placeInline(block, changes[m]);
        } catch (e) {
          placed = false;
        }
        if (!placed) {
          inline = false;
          if (changes[m].old) block.insertBefore(strike(changes[m].old), block.firstChild);
        }
      }
      block.classList.add(inline ? MARK + "-line" : cls);
    }
    state.marked = marked;
    drawBars();
  }

  function drawBars() {
    var old = document.querySelectorAll(".agnes-diff-bar");
    for (var o = 0; o < old.length; o++) old[o].parentNode.removeChild(old[o]);
    var lines = document.querySelectorAll("." + MARK + "-line");
    for (var l = 0; l < lines.length; l++) {
      var rect = lines[l].getBoundingClientRect();
      if (!rect.height) continue;
      var bar = document.createElement("div");
      bar.className = "agnes-diff-bar";
      bar.setAttribute("data-agnes-chrome", "");
      bar.setAttribute("aria-hidden", "true");
      var list = lines[l].nodeName === "LI" && lines[l].parentElement;
      var edge = list ? Math.min(rect.left, list.getBoundingClientRect().left) : rect.left;
      var left = edge - 9 >= 2 ? edge - 9 : rect.left + 1;
      bar.style.left = left + window.scrollX + "px";
      bar.style.top = rect.top + window.scrollY + 3 + "px";
      bar.style.height = Math.max(8, rect.height - 6) + "px";
      document.documentElement.appendChild(bar);
    }
  }

  function textPositions(el) {
    var walker = document.createTreeWalker(el, NodeFilter.SHOW_TEXT, null);
    var positions = [];
    var pending = null;
    var node;
    while ((node = walker.nextNode())) {
      var text = node.nodeValue || "";
      var i = 0;
      while (i < text.length) {
        var ch = String.fromCodePoint(text.codePointAt(i));
        var at = { node: node, offset: i, end: i + ch.length };
        i = at.end;
        if (/[\u200b\u200c\u200d\u2060\ufeff]/.test(ch)) continue;
        if (/\s/.test(ch)) {
          if (positions.length && !pending) pending = at;
          continue;
        }
        if (pending) {
          positions.push(pending);
          pending = null;
        }
        positions.push(at);
      }
    }
    return positions;
  }

  function wrapPiece(node, start, end, cls) {
    var middle = node.splitText(start);
    middle.splitText(end - start);
    var span = document.createElement("span");
    span.className = cls;
    middle.parentNode.replaceChild(span, middle);
    span.appendChild(middle);
  }

  function markWords(el, ranges) {
    if (!Array.isArray(ranges) || !ranges.length || el.classList.contains("agnes-diff-worded")) return;
    if (el.parentElement && el.parentElement.closest(".agnes-diff-worded")) return;
    var positions = textPositions(el);
    var pieces = [];
    for (var r = 0; r < ranges.length; r++) {
      if (!Array.isArray(ranges[r])) continue;
      var start = Math.max(0, Number(ranges[r][0]) || 0);
      var end = Math.min(Number(ranges[r][1]) || 0, positions.length);
      for (var k = start; k < end; k++) {
        var at = positions[k];
        var last = pieces[pieces.length - 1];
        if (last && last.node === at.node && last.end === at.offset) last.end = at.end;
        else pieces.push({ node: at.node, start: at.offset, end: at.end });
      }
    }
    if (!pieces.length) return;
    for (var p = pieces.length - 1; p >= 0; p--) {
      wrapPiece(pieces[p].node, pieces[p].start, pieces[p].end, "agnes-diff-word");
    }
    el.classList.add("agnes-diff-worded");
  }

  function focusAt(i) {
    if (!state.marked.length) return;
    state.index = (i + state.marked.length) % state.marked.length;
    var el = state.marked[state.index];
    el.scrollIntoView({ block: "center", behavior: "smooth" });
    el.classList.add("agnes-diff-focus");
    setTimeout(function () {
      el.classList.remove("agnes-diff-focus");
    }, 1200);
  }

  function button(text, title, onClick) {
    var b = document.createElement("button");
    b.type = "button";
    b.textContent = text;
    b.title = title;
    b.setAttribute("aria-label", title);
    b.addEventListener("click", function (ev) {
      ev.preventDefault();
      try {
        onClick();
      } catch (e) {
        /* never throw into the author's page */
      }
    });
    return b;
  }

  var quiet = /[?&]pill=0(?:&|$)/.test(window.location.search || "");

  function reportCount() {
    if (!window.parent || window.parent === window) return;
    try {
      window.parent.postMessage({ type: "agnes-embed-diff-count", count: state.marked.length }, "*");
    } catch (e) {}
  }

  function ensureRoom() {
    if (document.getElementById("agnes-diff-room") || !document.body) return;
    var room = document.createElement("div");
    room.id = "agnes-diff-room";
    room.setAttribute("data-agnes-chrome", "");
    room.setAttribute("aria-hidden", "true");
    room.style.cssText = "display:block;clear:both;height:" + (window.innerWidth < 640 ? 200 : 88) + "px;pointer-events:none";
    document.body.appendChild(room);
  }

  function renderPill() {
    if (quiet) {
      ensureRoom();
      reportCount();
      return;
    }
    if (!state.pill) {
      state.pill = document.createElement("div");
      state.pill.className = "agnes-diff-pill";
      state.pill.setAttribute("role", "status");
      state.label = document.createElement("span");
      state.pill.appendChild(state.label);
      state.nav = [
        button("↑", "Previous change", function () {
          focusAt(state.index < 0 ? state.marked.length - 1 : state.index - 1);
        }),
        button("↓", "Next change", function () {
          focusAt(state.index + 1);
        }),
      ];
      state.pill.appendChild(state.nav[0]);
      state.pill.appendChild(state.nav[1]);
      (document.body || document.documentElement).appendChild(state.pill);
    }
    var n = state.marked.length;
    state.label.textContent =
      n === 0
        ? "Text unchanged — charts and live data are not compared"
        : n + (n === 1 ? " change" : " changes");
    for (var i = 0; i < state.nav.length; i++) state.nav[i].style.display = n ? "" : "none";
  }

  function run() {
    try {
      if (!state.diff) state.diff = readIsland();
      if (!state.diff) return;
      ensureStyle();
      mark();
      renderPill();
    } catch (e) {
      /* never throw into the author's page */
    }
  }

  // Scroll together. The compare modal shows two of these frames side by
  // side; each reports its scroll position to the parent as a 0..1 ratio
  // and follows a ratio the parent relays from the other frame. Only a
  // number crosses the boundary, so no content leaves the sandbox. A scroll
  // this script caused itself is not reported back (no echo loop).
  var followUntil = 0;

  function scroller() {
    return document.scrollingElement || document.documentElement;
  }

  function scrollRatio() {
    var el = scroller();
    var room = el.scrollHeight - el.clientHeight;
    return room > 0 ? el.scrollTop / room : 0;
  }

  function syncScroll() {
    if (!window.parent || window.parent === window) return;
    var pending = false;
    window.addEventListener(
      "scroll",
      function () {
        if (pending || Date.now() < followUntil) return;
        pending = true;
        requestAnimationFrame(function () {
          pending = false;
          try {
            window.parent.postMessage({ type: "agnes-embed-scroll", ratio: scrollRatio() }, "*");
          } catch (e) {
            /* never throw into the author's page */
          }
        });
      },
      { passive: true }
    );
    window.addEventListener("message", function (e) {
      if (e.source === window.parent && e.data && e.data.type === "agnes-embed-diff-step") {
        if (e.data.dir === -1) focusAt(state.index < 0 ? state.marked.length - 1 : state.index - 1);
        else focusAt(state.index + 1);
        return;
      }
      if (e.source !== window.parent || !e.data || e.data.type !== "agnes-embed-scroll-to") return;
      var ratio = Number(e.data.ratio);
      if (!(ratio >= 0 && ratio <= 1)) return;
      var el = scroller();
      followUntil = Date.now() + 150;
      el.scrollTop = ratio * Math.max(0, el.scrollHeight - el.clientHeight);
    });
  }

  function start() {
    window.addEventListener("resize", function () {
      try {
        drawBars();
      } catch (e) {}
    });
    run();
    setTimeout(run, 1200);
    try {
      syncScroll();
    } catch (e) {
      /* never throw into the author's page */
    }
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", start);
  } else {
    start();
  }
})();
