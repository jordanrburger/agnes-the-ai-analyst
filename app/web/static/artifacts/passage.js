(function (global) {
  "use strict";

  var CTX = 32;
  var LINK_EXACT = 300;
  var LINK_CTX = 20;
  var RANGE_MIN = 80;
  var RANGE_MAX = 200000;
  var WORDS_FIRST = 3;
  var WORDS_LAST = 24;
  var CHARS_FIRST = 10;
  var CHARS_STEP = 4;
  var CHARS_LAST = 60;
  var MAX_ENCODED = 4000;
  var KEY = "agnes-passage=";
  var CARRY_MAX = 3900;
  var CARRY_SHARE = new Array(129).join("x");
  var AUTHORED_MAX = 512;
  var AUTHORED_SAFE = /^[A-Za-z0-9!$&'()*+,\-./:;=?@_~%]*$/;
  var WS = /[\s ]/;
  var FP = /^[0-9a-z]{1,6}\.[0-9a-z]{1,7}$/;
  var WAIT_MS = 6000;
  var RETRY_MS = 250;
  var HIGHLIGHT = "agnes-passage";
  var HIGHLIGHT_MS = 8000;
  var NOTICE_MS = 7000;
  var MISSING = "The linked passage is not in this version.";
  var TIED = "The linked passage appears more than once in this version, so it is not highlighted.";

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

  function collapseText(value) {
    return String(value === undefined || value === null ? "" : value).replace(/[\s ]+/g, " ");
  }

  function collapseFlat(text) {
    var out = "";
    var starts = [];
    var ends = [];
    var len = text.length;
    var i = 0;
    while (i < len) {
      if (WS.test(text.charAt(i))) {
        var run = i;
        while (i < len && WS.test(text.charAt(i))) { i += 1; }
        out += " ";
        starts.push(run);
        ends.push(i);
        continue;
      }
      out += text.charAt(i);
      starts.push(i);
      ends.push(i + 1);
      i += 1;
    }
    return { text: out, starts: starts, ends: ends };
  }

  function scan(hay, needle, prefix, suffix) {
    var best = -1;
    var bestScore = -1;
    var ties = 0;
    var from = 0;
    for (;;) {
      var at = hay.indexOf(needle, from);
      if (at < 0) { break; }
      var score = overlap(hay.slice(Math.max(0, at - CTX), at), prefix, true) +
        overlap(hay.slice(at + needle.length, at + needle.length + CTX), suffix, false);
      if (score > bestScore) { bestScore = score; best = at; ties = 1; } else if (score === bestScore) { ties += 1; }
      from = at + 1;
    }
    return { at: best, ties: ties };
  }

  function trimmed(value) {
    return value.replace(/^ +/, "").replace(/ +$/, "");
  }

  function fingerprint(value) {
    var hash = 0x811c9dc5;
    for (var i = 0; i < value.length; i++) {
      hash ^= value.charCodeAt(i);
      hash = Math.imul(hash, 0x01000193) >>> 0;
    }
    return value.length.toString(36) + "." + hash.toString(36);
  }

  function spanAt(hay, spec) {
    var from = trimmed(collapseText(spec.from));
    var to = trimmed(collapseText(spec.to));
    if (!from || !to) { return null; }
    var prefix = collapseText(spec.prefix || "");
    var suffix = collapseText(spec.suffix || "");
    var best = -1;
    var bestStop = -1;
    var bestScore = -1;
    var ties = 0;
    var at = hay.indexOf(from);
    var tail = -1;
    while (at >= 0) {
      if (tail < at + from.length) { tail = hay.indexOf(to, at + from.length); }
      if (tail < 0) { break; }
      var stop = tail + to.length;
      if (!spec.fp || (stop - at === spec.size && fingerprint(hay.slice(at, stop)) === spec.fp)) {
        var score = overlap(hay.slice(Math.max(0, at - CTX), at), prefix, true) +
          overlap(hay.slice(stop, stop + CTX), suffix, false);
        if (score > bestScore) { bestScore = score; best = at; bestStop = stop; ties = 1; } else if (score === bestScore) { ties += 1; }
      }
      at = hay.indexOf(from, at + 1);
    }
    if (best < 0) { return null; }
    return { at: best, stop: bestStop, tied: ties > 1 };
  }

  function spanIn(flat, spec) {
    var hit = spanAt(flat.text, spec);
    if (!hit) { return null; }
    return { start: flat.starts[hit.at], end: flat.ends[hit.stop - 1], tied: hit.tied };
  }

  function locate(text, spec) {
    if (spec && typeof spec.from === "string") { return spanIn(collapseFlat(text), spec); }
    var exact = String(spec && spec.exact || "");
    if (!exact.replace(/\s+/g, "")) { return null; }
    var prefix = String(spec.prefix || "");
    var suffix = String(spec.suffix || "");
    var raw = null;
    if (!spec.collapsed) {
      var hit = scan(text, exact, prefix, suffix);
      if (hit.at >= 0) { raw = { start: hit.at, end: hit.at + exact.length, tied: hit.ties > 1 }; }
      if (raw && (!raw.tied || (!prefix && !suffix))) { return raw; }
    }
    var needle = trimmed(collapseText(exact));
    var flat = collapseFlat(text);
    var loose = scan(flat.text, needle, collapseText(prefix), collapseText(suffix));
    var last = loose.at + needle.length - 1;
    if (loose.at < 0 || last >= flat.ends.length) { return raw; }
    if (loose.ties > 1 && raw) { return raw; }
    return { start: flat.starts[loose.at], end: flat.ends[last], tied: loose.ties > 1 };
  }

  function bounds(text, start, end, max) {
    if (start < 0 || end <= start || end > text.length) { return null; }
    while (start < end && WS.test(text.charAt(start))) { start += 1; }
    while (end > start && WS.test(text.charAt(end - 1))) { end -= 1; }
    if (end <= start) { return null; }
    if (end - start > max) {
      end = start + max;
      var code = text.charCodeAt(end - 1);
      if (code >= 0xd800 && code <= 0xdbff) { end -= 1; }
      while (end > start && WS.test(text.charAt(end - 1))) { end -= 1; }
      if (end <= start) { return null; }
    }
    return { start: start, end: end };
  }

  function selector(text, start, end, max) {
    var at = bounds(text, start, end, max);
    if (!at) { return null; }
    return {
      exact: text.slice(at.start, at.end),
      prefix: text.slice(Math.max(0, at.start - CTX), at.start),
      suffix: text.slice(at.end, at.end + CTX)
    };
  }

  function context(value, fromEnd) {
    var flat = collapseText(value);
    if (flat.length <= LINK_CTX) { return flat; }
    var cut = fromEnd ? flat.slice(-LINK_CTX) : flat.slice(0, LINK_CTX);
    var edge = fromEnd ? flat.charAt(flat.length - LINK_CTX - 1) : flat.charAt(LINK_CTX);
    var gap = fromEnd ? cut.indexOf(" ") : cut.lastIndexOf(" ");
    if (edge !== " " && gap > 0) { cut = fromEnd ? cut.slice(gap) : cut.slice(0, gap + 1); }
    return cut.replace(/^[\udc00-\udfff]/, "").replace(/[\ud800-\udbff]$/, "");
  }

  function specAt(text, start, end) {
    var exact = text.slice(start, end);
    var alone = locate(text, { exact: exact, prefix: "", suffix: "" });
    if (alone && !alone.tied && alone.start === start) { return { exact: exact, prefix: "", suffix: "" }; }
    return {
      exact: exact,
      prefix: context(text.slice(Math.max(0, start - CTX * 4), start), true),
      suffix: context(text.slice(end, end + CTX * 4), false)
    };
  }

  function units(body) {
    var words = body.split(" ");
    if (words.length >= WORDS_FIRST * 2 + 2) {
      return { list: words, glue: " ", first: WORDS_FIRST, step: 1, last: WORDS_LAST };
    }
    return { list: Array.from(body), glue: "", first: CHARS_FIRST, step: CHARS_STEP, last: CHARS_LAST };
  }

  function rangeAt(text, start, end) {
    var body = trimmed(collapseText(text.slice(start, end)));
    if (body.length < RANGE_MIN) { return null; }
    var hay = collapseText(text);
    var at = collapseText(text.slice(0, start)).length;
    var stop = at + body.length;
    var fp = fingerprint(body);
    var prefix = context(text.slice(Math.max(0, start - CTX * 4), start), true);
    var suffix = context(text.slice(end, end + CTX * 4), false);
    var parts = units(body);
    for (var n = parts.first; n <= parts.last && n * 2 < parts.list.length; n += parts.step) {
      var spec = {
        from: parts.list.slice(0, n).join(parts.glue),
        to: parts.list.slice(-n).join(parts.glue),
        prefix: "",
        suffix: "",
        fp: fp
      };
      for (var round = 0; round < 2; round++) {
        if (round === 1) {
          if (!prefix && !suffix) { break; }
          spec = { from: spec.from, to: spec.to, prefix: prefix, suffix: suffix, fp: fp };
        }
        var back = parsed(encoded(spec).slice(KEY.length));
        var hit = back ? spanAt(hay, back) : null;
        if (hit && !hit.tied && hit.at === at && hit.stop === stop) { return spec; }
      }
    }
    return null;
  }

  function linkSelector(text, start, end, hash) {
    var whole = bounds(text, start, end, RANGE_MAX);
    if (!whole) { return null; }
    var head = headOf(hash);
    var plain = plainSelector(text, whole, head);
    var ranged = null;
    try {
      ranged = rangeAt(text, whole.start, whole.end);
      if (ranged && !fits(head, ranged)) { ranged = null; }
    } catch (err) {
      ranged = null;
    }
    if (ranged &&
        (!plain || whole.end - whole.start > LINK_EXACT || encoded(ranged).length < encoded(plain).length)) {
      return ranged;
    }
    return plain;
  }

  function plainSelector(text, whole, head) {
    var at = bounds(text, whole.start, whole.end, LINK_EXACT);
    if (!at) { return null; }
    var stop = at.end;
    for (;;) {
      var spec = specAt(text, at.start, stop);
      if (fits(head, spec)) { return spec; }
      stop = at.start + Math.floor((stop - at.start) * 0.8);
      var code = text.charCodeAt(stop - 1);
      if (code >= 0xd800 && code <= 0xdbff) { stop -= 1; }
      while (stop > at.start && WS.test(text.charAt(stop - 1))) { stop -= 1; }
      if (stop <= at.start) { return null; }
    }
  }

  function piece(value) {
    return encodeURIComponent(value).replace(/~/g, "%7E");
  }

  function encoded(spec) {
    if (typeof spec.from === "string") {
      return KEY + [spec.prefix || "", spec.from, spec.to, spec.suffix || ""].map(piece).join("~") + "~" + spec.fp;
    }
    var exact = piece(spec.exact);
    if (!spec.prefix && !spec.suffix && !/^%7B/i.test(exact)) { return KEY + exact; }
    return KEY + piece(spec.prefix) + "~" + exact + "~" + piece(spec.suffix);
  }

  function carried(fragment) {
    return encodeURIComponent(CARRY_SHARE + "|" + fragment).length;
  }

  function fits(head, spec) {
    var envelope = encoded(spec);
    return envelope.length <= MAX_ENCODED && carried(head + envelope) <= CARRY_MAX;
  }

  function marker(body) {
    var at = body.lastIndexOf(KEY);
    while (at > 0 && body.charAt(at - 1) !== "&") { at = body.lastIndexOf(KEY, at - 1); }
    return at;
  }

  function legacy(value) {
    try {
      var data = JSON.parse(decodeURIComponent(value));
      return data && typeof data === "object" && !Array.isArray(data) && typeof data.exact === "string" ? data : null;
    } catch (err) {
      return null;
    }
  }

  function compact(value) {
    var parts = value.split("~");
    if (parts.length !== 1 && parts.length !== 3 && parts.length !== 5) { return null; }
    if (parts.length === 5 && !FP.test(parts[4])) { return null; }
    try {
      parts = parts.map(decodeURIComponent);
    } catch (err) {
      return null;
    }
    if (parts.length === 1) { return { exact: parts[0], prefix: "", suffix: "" }; }
    if (parts.length === 5) { return { from: parts[1], to: parts[2], prefix: parts[0], suffix: parts[3], fp: parts[4] }; }
    return { exact: parts[1], prefix: parts[0], suffix: parts[2], collapsed: !!(parts[0] || parts[2]) };
  }

  function parsed(value) {
    if (value.length > MAX_ENCODED) { return null; }
    var data = (/^%7B/i.test(value) ? legacy(value) : null) || compact(value);
    if (!data) { return null; }
    var prefix = typeof data.prefix === "string" ? data.prefix.slice(-CTX) : "";
    var suffix = typeof data.suffix === "string" ? data.suffix.slice(0, CTX) : "";
    if (typeof data.from === "string" && typeof data.to === "string" && typeof data.fp === "string") {
      var from = data.from.slice(0, LINK_EXACT);
      var to = data.to.slice(-LINK_EXACT);
      if (!from.replace(/\s+/g, "") || !to.replace(/\s+/g, "")) { return null; }
      if (!FP.test(data.fp)) { return null; }
      return { from: from, to: to, prefix: prefix, suffix: suffix, fp: data.fp, size: parseInt(data.fp.split(".")[0], 36) };
    }
    if (typeof data.exact !== "string") { return null; }
    var exact = data.exact.slice(0, LINK_EXACT);
    if (!exact.replace(/\s+/g, "")) { return null; }
    return {
      exact: exact,
      prefix: prefix,
      suffix: suffix,
      collapsed: data.collapsed === true
    };
  }

  function split(hash) {
    var body = String(hash || "").replace(/^#/, "");
    var at = marker(body);
    if (at < 0) { return { authored: body, found: false, spec: null }; }
    return {
      authored: at > 0 ? body.slice(0, at - 1) : "",
      found: true,
      spec: parsed(body.slice(at + KEY.length))
    };
  }

  function headOf(hash) {
    var authored = split(hash).authored;
    if (/^present(?:=\d+)?$/.test(authored) || authored.length > AUTHORED_MAX || !AUTHORED_SAFE.test(authored)) {
      authored = "";
    }
    return authored ? authored + "&" : "";
  }

  function withPassage(hash, spec) {
    var head = headOf(hash);
    if (typeof spec.from === "string") {
      if (!FP.test(String(spec.fp || ""))) { return null; }
      var span = { from: spec.from, to: String(spec.to || ""), prefix: String(spec.prefix || ""), suffix: String(spec.suffix || ""), fp: spec.fp };
      return fits(head, span) ? "#" + head + encoded(span) : null;
    }
    var current = { exact: String(spec.exact || ""), prefix: String(spec.prefix || ""), suffix: String(spec.suffix || "") };
    while (!fits(head, current)) {
      if (current.exact.length <= 1) { return null; }
      var cut = Math.floor(current.exact.length * 0.8);
      var code = current.exact.charCodeAt(cut - 1);
      if (code >= 0xd800 && code <= 0xdbff) { cut -= 1; }
      if (cut < 1) { return null; }
      current = { exact: current.exact.slice(0, cut), prefix: current.prefix, suffix: "" };
    }
    return "#" + head + encoded(current);
  }

  function linkFor(href, base, version, hash, spec) {
    if (!/^[1-9][0-9]{0,8}$/.test(String(version || ""))) { return null; }
    var url;
    try {
      url = new URL(href);
    } catch (err) {
      return null;
    }
    var fragment = withPassage(hash, spec);
    if (!fragment) { return null; }
    url.pathname = base + "/v/" + version;
    url.hash = "";
    return url.href + fragment;
  }

  var api = {
    CTX: CTX,
    LINK_EXACT: LINK_EXACT,
    locate: locate,
    selector: selector,
    linkSelector: linkSelector,
    split: split,
    withPassage: withPassage,
    linkFor: linkFor
  };

  if (typeof document === "undefined") {
    global.AgnesPassage = api;
    return;
  }

  function flatten() {
    var root = document.body || document.documentElement;
    var parts = [];
    var text = "";
    if (!root) { return { text: text, parts: parts }; }
    var walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT, null);
    var node;
    while ((node = walker.nextNode())) {
      var parent = node.parentNode;
      var tag = parent ? parent.nodeName : "";
      if (tag === "SCRIPT" || tag === "STYLE" || tag === "NOSCRIPT") { continue; }
      if (parent && parent.closest && parent.closest("[data-agnes-chrome]")) { continue; }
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

  function capture(selection) {
    if (!selection || selection.isCollapsed || selection.rangeCount === 0) { return null; }
    var range = selection.getRangeAt(0);
    var flat = flatten();
    var start = offsetOf(flat, range.startContainer, range.startOffset);
    var end = offsetOf(flat, range.endContainer, range.endOffset);
    if (start < 0 || end <= start) { return null; }
    var rects = range.getClientRects();
    return {
      text: flat.text,
      start: start,
      end: end,
      rect: rects.length ? rects[rects.length - 1] : range.getBoundingClientRect()
    };
  }

  api.capture = capture;
  try {
    Object.defineProperty(global, "AgnesPassage", { value: api, writable: false, configurable: false });
  } catch (_) {}

  var noticeNode = null;
  var noticeTimer = null;

  function notice(text) {
    if (!document.body) { return; }
    if (noticeNode && noticeNode.parentNode) { noticeNode.parentNode.removeChild(noticeNode); }
    noticeNode = document.createElement("div");
    noticeNode.setAttribute("data-agnes-chrome", "");
    noticeNode.setAttribute("role", "status");
    noticeNode.textContent = text;
    noticeNode.style.cssText = "position:fixed;left:1rem;bottom:1rem;z-index:2147483098;max-width:min(26rem,calc(100vw - 6rem));" +
      "box-sizing:border-box;padding:.6rem .85rem;border-radius:8px;border:1px solid GrayText;background:Canvas;" +
      "color:CanvasText;font:500 .85rem/1.35 system-ui,sans-serif";
    document.body.appendChild(noticeNode);
    if (noticeTimer !== null) { global.clearTimeout(noticeTimer); }
    noticeTimer = global.setTimeout(function () {
      noticeTimer = null;
      if (noticeNode && noticeNode.parentNode) { noticeNode.parentNode.removeChild(noticeNode); }
    }, NOTICE_MS);
  }

  var highlightTimer = null;

  function clearHighlight() {
    if (highlightTimer !== null) { global.clearTimeout(highlightTimer); highlightTimer = null; }
    if (global.CSS && global.CSS.highlights) { global.CSS.highlights["delete"](HIGHLIGHT); }
  }

  function centred(rect, start, size, span) {
    return rect - start - Math.max(0, (size - Math.min(span, size)) / 2);
  }

  function reveal(range) {
    var holder = range.startContainer.nodeType === 1 ? range.startContainer : range.startContainer.parentNode;
    var rect = range.getBoundingClientRect();
    if (!rect || (!rect.width && !rect.height)) {
      if (holder && holder.scrollIntoView) { holder.scrollIntoView({ block: "center" }); }
      return;
    }
    for (var box = holder; box && box !== document.body && box !== document.documentElement; box = box.parentElement) {
      var style = global.getComputedStyle ? global.getComputedStyle(box) : null;
      if (!style || !/(auto|scroll|overlay)/.test(style.overflowY + " " + style.overflowX)) { continue; }
      if (box.scrollHeight <= box.clientHeight && box.scrollWidth <= box.clientWidth) { continue; }
      var outer = box.getBoundingClientRect();
      rect = range.getBoundingClientRect();
      box.scrollTop += centred(rect.top, outer.top + box.clientTop, box.clientHeight, rect.height);
      box.scrollLeft += centred(rect.left, outer.left + box.clientLeft, box.clientWidth, rect.width);
    }
    rect = range.getBoundingClientRect();
    var view = global.visualViewport;
    var height = view ? view.height : global.innerHeight;
    var width = view ? view.width : global.innerWidth;
    var offsetTop = view ? view.offsetTop : 0;
    var offsetLeft = view ? view.offsetLeft : 0;
    var left = rect.left < offsetLeft || rect.right > offsetLeft + width ? centred(rect.left, offsetLeft, width, rect.width) : 0;
    global.scrollBy(left, centred(rect.top, offsetTop, height, rect.height));
  }

  function show(range) {
    reveal(range);
    if (global.CSS && global.CSS.highlights && typeof global.Highlight === "function") {
      if (!document.getElementById("agnes-passage-style")) {
        var style = document.createElement("style");
        style.id = "agnes-passage-style";
        style.textContent = "::highlight(" + HIGHLIGHT + "){background-color:Mark;color:MarkText}";
        (document.head || document.documentElement).appendChild(style);
      }
      clearHighlight();
      global.CSS.highlights.set(HIGHLIGHT, new global.Highlight(range));
      highlightTimer = global.setTimeout(clearHighlight, HIGHLIGHT_MS);
      return;
    }
    var selection = global.getSelection ? global.getSelection() : null;
    if (!selection) { return; }
    selection.removeAllRanges();
    selection.addRange(range);
  }

  function restore(authored) {
    var target = global.location.pathname + global.location.search + (authored ? "#" + authored : "");
    try {
      global.history.replaceState(global.history.state, "", target);
      return;
    } catch (err) {
      if (!authored) { return; }
    }
    try {
      global.location.replace("#" + authored);
    } catch (err) {
      return;
    }
  }

  var attempt = 0;

  function resolve(spec, deadline, mine) {
    if (mine !== attempt) { return; }
    var flat = flatten();
    var hit = locate(flat.text, spec);
    var range = hit && !hit.tied && hit.end > hit.start ? rangeFor(flat, hit.start, hit.end) : null;
    if (range) { show(range); return; }
    if (Date.now() < deadline) {
      global.setTimeout(function () { resolve(spec, deadline, mine); }, RETRY_MS);
      return;
    }
    notice(hit && hit.tied ? TIED : MISSING);
  }

  function begin() {
    var parts = split(global.location.hash);
    if (!parts.found) { return; }
    restore(parts.authored);
    attempt += 1;
    var mine = attempt;
    function run() {
      if (mine !== attempt) { return; }
      if (!parts.spec) { notice(MISSING); return; }
      resolve(parts.spec, Date.now() + WAIT_MS, mine);
    }
    if (document.readyState === "loading") {
      document.addEventListener("DOMContentLoaded", run);
    } else {
      run();
    }
  }

  document.addEventListener("pointerdown", clearHighlight, true);
  global.addEventListener("hashchange", begin);
  begin();
})(typeof window !== "undefined" ? window : globalThis);
