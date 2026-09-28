/* The selection helper inside the companion page's frame (Ask Agnes,
 * design spec 2026-09-27 §5.6 — text selection only).
 *
 * WHERE THIS RUNS. Appended by the reader router to the document served at
 * `/p/{share_id}/v/{n}/embed?ask=1` (with a code minted for `ask`), which the
 * companion page on the MAIN Agnes origin embeds in
 * `<iframe sandbox="allow-scripts">`. No `allow-same-origin`, so this code
 * runs in an OPAQUE origin: it cannot read the companion page's DOM, its
 * cookies, its storage or the chat session the page holds. Its only channel
 * out is `postMessage`, and the only thing it can put on that channel is a
 * proposed quote from the document it is already in.
 *
 * WHAT THE PARENT MUST ASSUME. Everything here is untrusted: this file ships
 * with Agnes, but the document it is appended to is author-controlled and may
 * override `document.createTreeWalker`, `getSelection`, `parent` or anything
 * else before this runs. So the parent checks `event.source`, schema-validates
 * every message, caps every field again, never renders a byte of it as HTML,
 * and only STAGES the selection as a chip — nothing runs or is charged until
 * the reader presses Send in the trusted panel. The server then re-verifies
 * that `exact` occurs in the version's text before grounding the turn on it.
 * A malicious author script can at worst propose a wrong quote from its own
 * document; it cannot send a message, read the chat, or reach the parent.
 *
 * `data-origin` is why the target origin is not `"*"`: the parent's origin is
 * the main Agnes origin, the router knows it, and naming it means a nested
 * embedding cannot receive selections meant for the companion page. When the
 * attribute is absent the script stays silent rather than broadcasting.
 *
 * Messages in: `ask-mode` ({mode: "off" | "text"}). The helper starts OFF and
 * posts no selection until the parent turns text mode on; any other value
 * turns it off again.
 * Messages out: `ask-ready`, `ask-select` ({exact ≤ 2000, prefix ≤ 64,
 * suffix ≤ 64}). Nothing else, ever.
 *
 * `flatten`, `offsetOf` and `post` are copied VERBATIM from
 * `review-helper.js` (the two files run in different frames and there is no
 * shared module to load them from without a second script tag); a test pins
 * the copies equal. The quote is a slice of the same flattened text the
 * review helper builds, so the server's anchor check — `exact in
 * text_of_html(version)` with whitespace collapsed — sees the same string
 * from both. A selection across table cells concatenates the cells' text
 * nodes exactly as the review helper does.
 */
(function () {
  "use strict";

  var script = document.currentScript;
  var ORIGIN = script ? String(script.getAttribute("data-origin") || "") : "";
  if (!ORIGIN) { return; }

  var MAX_EXACT = 2000;
  var CTX = 64;
  var mode = "off";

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
    return -1;
  }

  /* Where `needle` (the browser's own `selection.toString()`) sits in
     `text` (the flattened document), ignoring whitespace on both sides —
     or null. The two disagree exactly on whitespace: `toString()` puts a
     tab between table cells and a newline between rows where the flattened
     text nodes have nothing at all, so a selection across cells never
     matched by `indexOf` and left with no prefix/suffix. The offsets come
     back in `text`'s own coordinates, so the quote and its context are
     sliced from the same string the server checks. */
  function locateLoose(text, needle) {
    var squashed = "";
    var map = [];
    for (var i = 0; i < text.length; i++) {
      var ch = text.charAt(i);
      if (/\s/.test(ch)) { continue; }
      squashed += ch;
      map.push(i);
    }
    var target = needle.replace(/\s+/g, "");
    if (!target) { return null; }
    var at = squashed.indexOf(target);
    if (at < 0) { return null; }
    return { start: map[at], end: map[at + target.length - 1] + 1 };
  }

  document.addEventListener("mouseup", function () {
    if (mode !== "text") { return; }
    /* Let the browser finish updating the selection first. */
    window.setTimeout(function () {
      if (mode !== "text") { return; }
      var selection = window.getSelection();
      if (!selection || selection.isCollapsed || selection.rangeCount === 0) {
        return;
      }
      var range = selection.getRangeAt(0);
      var flat = flatten();
      var start = offsetOf(flat, range.startContainer, range.startOffset);
      var end = offsetOf(flat, range.endContainer, range.endOffset);
      var exact;
      if (start >= 0 && end > start) {
        /* Slicing the flattened text guarantees the server's own
           `exact in text_of_html(version)` check sees the same string. */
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
      if (!exact || !exact.replace(/\s+/g, "")) { return; }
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
      post({ type: "ask-select", exact: exact, prefix: prefix, suffix: suffix });
    }, 0);
  });

  window.addEventListener("message", function (event) {
    /* The parent is the only sender that can reach this frame, and the frame
       has no children of its own; the payload is still shape-checked because
       an author script could postMessage to its own window. A forged
       `ask-mode` only decides whether THIS document's selections are
       reported, so it costs nothing — unlike the reverse direction, which
       the parent validates. */
    var data = event.data;
    if (!data || typeof data !== "object") { return; }
    if (data.type === "ask-mode") {
      var next = String(data.mode || "off");
      mode = (next === "off" || next === "text") ? next : "off";
    }
  });

  post({ type: "ask-ready" });
})();
