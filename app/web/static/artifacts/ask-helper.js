/* The selection helper inside the companion page's frame (Ask Agnes,
 * design spec 2026-09-27 §5.6 — text selection, element pick and region
 * drag).
 *
 * WHERE THIS RUNS. Appended by the reader router to the document served at
 * `/p/{share_id}/v/{n}/embed?ask=1` (with a code minted for `ask`), which the
 * companion page on the MAIN Agnes origin embeds in
 * `<iframe sandbox="allow-scripts">`. No `allow-same-origin`, so this code
 * runs in an OPAQUE origin: it cannot read the companion page's DOM, its
 * cookies, its storage or the chat session the page holds. Its only channel
 * out is `postMessage`, and the only thing it can put on that channel is a
 * proposed selection from the document it is already in.
 *
 * WHAT THE PARENT MUST ASSUME. Everything here is untrusted: this file ships
 * with Agnes, but the document it is appended to is author-controlled and may
 * override `document.createTreeWalker`, `getSelection`, `parent` or anything
 * else before this runs. So the parent checks `event.source`, schema-validates
 * every message, caps every field again, never renders a byte of it as HTML,
 * and only STAGES the selection as a chip — nothing runs or is charged until
 * the reader presses Send in the trusted panel. The server then re-verifies
 * the text against the version and resolves every named query itself as the
 * reader (the numbers here are never used). A malicious author script can at
 * worst propose a wrong selection from its own document; it cannot send a
 * message, read the chat, or reach the parent.
 *
 * `data-origin` is why the target origin is not `"*"`: the parent's origin is
 * the main Agnes origin, the router knows it, and naming it means a nested
 * embedding cannot receive selections meant for the companion page. When the
 * attribute is absent the script stays silent rather than broadcasting.
 *
 * Messages in: `ask-mode` ({mode: "off" | "text" | "pick" | "region"}). The
 * helper starts OFF and posts nothing until the parent turns a mode on; any
 * other value turns it off again. Region mode draws a crosshair overlay
 * inside this frame (the parent cannot paint over a cross-origin frame);
 * `off` removes it.
 * Messages out, all bounded by the caps below:
 *   `ask-ready`
 *   `ask-capture-start` {id} — posted SYNCHRONOUSLY inside the click /
 *                 pointer-up handler that starts a pick or region capture;
 *                 the parent checks the reader's activation at THAT moment
 *                 and remembers the id for a bounded window, so a capture
 *                 is always the reader's. The result carries the same id
 *                 as `capture_id`.
 *   `ask-select` {exact ≤ 2000, prefix ≤ 64, suffix ≤ 64}
 *   `ask-pick`   {capture_id, text ≤ 2000, query ≤ 64 | null,
 *                 keys ≤ 20 × 200, chart: {kind, dataset?, label?, value?}
 *                 | null, section ≤ 200}
 *   `ask-region` {capture_id, rect, text ≤ 4000, queries ≤ 10 × 64 (ranked
 *                 by how much of each bound element the box covers) +
 *                 queries_omitted, keys ≤ 20 × 200}
 *
 * Data binding: an element carrying `data-agnes-query="<name>"` (optionally
 * `data-agnes-key="<row key>"`) declares which live query fed it; the
 * live-data helper's `Agnes.bind(el, name, key)` sets both. A Chart.js or
 * ECharts (cartesian) chart is hit-tested through the library so a click on
 * a bar names its dataset, label and value without any binding.
 *
 * `flatten`, `offsetOf` and `post` are copied VERBATIM from
 * `review-helper.js` (the two files run in different frames and there is no
 * shared module to load them from without a second script tag); a test pins
 * the copies equal. A text quote and a region's text are slices/joins of the
 * same flattened text nodes, so the server's anchor check — `exact in
 * text_of_html(version)` with whitespace collapsed — sees the same string.
 */
(function () {
  "use strict";

  var script = document.currentScript;
  var ORIGIN = script ? String(script.getAttribute("data-origin") || "") : "";
  if (!ORIGIN) { return; }

  var MAX_EXACT = 2000;
  var CTX = 64;
  var MAX_PICK_TEXT = 2000;
  var MAX_REGION_TEXT = 4000;
  var MAX_QUERY = 64;
  var MAX_KEYS = 20;
  var MAX_KEY = 200;
  var MAX_QUERIES = 10;
  var MAX_SECTION = 200;
  var MAX_CHART_FIELD = 200;
  var MAX_CHART_VALUE = 64;
  var MAX_IMAGE_BYTES = 1572864;
  var MAX_SIDE = 2048;
  var MAX_PIXELS = 4194304;
  var MAX_REGION_IMAGES = 3;
  var MAX_ENCODE_TRIES = 4;
  var PNG_PREFIX = "data:image/png;base64,";
  var IMAGE_ERRORS = ["blank", "tainted", "too_large", "failed", "svg_not_captured"];
  var MIN_DRAG = 4;                          /* px; a smaller drag is a click, not a region */
  var CAPTURE_TIMEOUT_MS = 5000;             /* the parent's capture window is this plus a margin */
  var MAX_RANGE_MEASURES = 2000;             /* word rectangles measured per region capture */
  var MODES = ["off", "text", "pick", "region"];
  var captureSeq = 0;

  var mode = "off";
  /* One capture at a time: a second click or drag while one is being
     assembled is ignored rather than queued. */
  var busy = false;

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
      mode = MODES.indexOf(next) >= 0 ? next : "off";
      setRegionOverlay(mode === "region");
    }
  });

  /* ---------------------------------------------------------------------
   * Pure helpers: bounded strings, rectangles, message builders. No DOM in
   * any of them, so they run under node in the tests.
   * ------------------------------------------------------------------- */

  function clip(s, n) {
    s = String(s === undefined || s === null ? "" : s).replace(/\s+/g, " ").trim();
    return s.length > n ? s.slice(0, n) : s;
  }

  function clipList(list, max, each) {
    var out = [];
    for (var i = 0; i < list.length && out.length < max; i++) {
      var v = clip(list[i], each);
      if (v && out.indexOf(v) < 0) { out.push(v); }
    }
    return out;
  }

  function normRect(a, b) {
    var x = Math.min(a.x, b.x), y = Math.min(a.y, b.y);
    return { x: x, y: y, width: Math.abs(a.x - b.x), height: Math.abs(a.y - b.y) };
  }

  function roundRect(r) {
    return {
      x: Math.max(0, Math.round(r.x)), y: Math.max(0, Math.round(r.y)),
      width: Math.max(0, Math.round(r.width)), height: Math.max(0, Math.round(r.height))
    };
  }

  function intersects(r, rect) {
    return r.width > 0 && r.height > 0 && r.left < rect.x + rect.width && r.right > rect.x && r.top < rect.y + rect.height && r.bottom > rect.y;
  }

  function pngBytes(dataUrl) {
    var i = dataUrl.indexOf(",");
    var b64 = i < 0 ? "" : dataUrl.slice(i + 1);
    var pad = /==$/.test(b64) ? 2 : (/=$/.test(b64) ? 1 : 0);
    return Math.floor(b64.length * 3 / 4) - pad;
  }

  function captureScale(w, h) {
    if (!(w > 0) || !(h > 0)) { return 0; }
    return Math.min(1, MAX_SIDE / Math.max(w, h), Math.sqrt(MAX_PIXELS / (w * h)));
  }

  function imageFields(img) {
    if (img && typeof img.image === "string" && img.image.indexOf(PNG_PREFIX) === 0) { return { image: img.image, image_error: null }; }
    if (!img || !img.error) { return { image: null, image_error: null }; }
    return { image: null, image_error: IMAGE_ERRORS.indexOf(img.error) >= 0 ? img.error : "failed" };
  }

  function chartField(hit) {
    if (!hit || !hit.kind) { return null; }
    var out = { kind: hit.kind };
    if (hit.dataset !== undefined && hit.dataset !== null) { out.dataset = clip(hit.dataset, MAX_CHART_FIELD); }
    if (hit.label !== undefined && hit.label !== null) { out.label = clip(hit.label, MAX_CHART_FIELD); }
    if (typeof hit.value === "number" && isFinite(hit.value)) { out.value = hit.value; }
    else if (hit.value !== undefined && hit.value !== null) { out.value = clip(hit.value, MAX_CHART_VALUE); }
    return out;
  }

  /* The `ask-pick` message from its raw parts, every field capped. */
  function pickMessage(parts) {
    var message = {
      type: "ask-pick",
      capture_id: String(parts.capture_id || ""),
      text: clip(parts.text, MAX_PICK_TEXT),
      query: parts.query ? clip(parts.query, MAX_QUERY) : null,
      keys: clipList(parts.keys || [], MAX_KEYS, MAX_KEY),
      chart: chartField(parts.chart),
      section: clip(parts.section, MAX_SECTION)
    };
    if (parts.binding && message.query && parts.binding.query === message.query) { message.binding = parts.binding; }
    var img = imageFields(parts.image);
    if (img.image) { message.image = img.image; }
    else if (img.image_error) { message.image_error = img.image_error; }
    return message;
  }

  /* The `ask-region` message from its raw parts, every field capped. */
  function regionMessage(parts) {
    var omitted = Number(parts.queries_omitted) || 0;
    var message = {
      type: "ask-region",
      capture_id: String(parts.capture_id || ""),
      rect: roundRect(parts.rect),
      text: clip(parts.text, MAX_REGION_TEXT),
      queries: clipList(parts.queries || [], MAX_QUERIES, MAX_QUERY),
      queries_omitted: Math.max(0, Math.min(10000, Math.round(omitted))),
      keys: clipList(parts.keys || [], MAX_KEYS, MAX_KEY)
    };
    var images = [], errors = [], list = parts.images || [];
    for (var i = 0; i < list.length && i < MAX_REGION_IMAGES; i++) {
      var f = imageFields(list[i]);
      if (f.image) { images.push(f.image); } else if (f.image_error) { errors.push(f.image_error); }
    }
    if (images.length) { message.images = images; }
    if (errors.length) { message.image_errors = errors; }
    return message;
  }

  function isBlank(source) {
    var c = document.createElement("canvas");
    c.width = 32; c.height = 32;
    var ctx = c.getContext("2d");
    ctx.drawImage(source, 0, 0, 32, 32);
    var px = ctx.getImageData(0, 0, 32, 32).data;
    for (var i = 3; i < px.length; i += 4) { if (px[i] !== 0) { return false; } }
    return true;
  }

  function encodeCanvas(source) {
    var w = source.width, h = source.height;
    var scale = captureScale(w, h);
    if (!scale) { return { error: "failed" }; }
    try { if (isBlank(source)) { return { error: "blank" }; } } catch (err) { return { error: "tainted" }; }
    for (var tries = 0; tries < MAX_ENCODE_TRIES; tries++) {
      var out;
      try {
        if (scale === 1) {
          out = source.toDataURL("image/png");
        } else {
          var c = document.createElement("canvas");
          c.width = Math.max(1, Math.floor(w * scale));
          c.height = Math.max(1, Math.floor(h * scale));
          c.getContext("2d").drawImage(source, 0, 0, c.width, c.height);
          out = c.toDataURL("image/png");
        }
      } catch (err) {
        return { error: "tainted" };
      }
      if (typeof out !== "string" || out.indexOf(PNG_PREFIX) !== 0) { return { error: "failed" }; }
      var bytes = pngBytes(out);
      if (bytes <= MAX_IMAGE_BYTES) { return { image: out }; }
      scale = scale * Math.sqrt(MAX_IMAGE_BYTES / bytes) * 0.9;
    }
    return { error: "too_large" };
  }

  function imageOf(el) {
    if (!el || !el.tagName) { return null; }
    if (el.tagName === "CANVAS") { return encodeCanvas(el); }
    if (el.tagName.toLowerCase() === "svg") { return { error: "svg_not_captured" }; }
    return null;
  }

  /* ---------------------------------------------------------------------
   * Pick: what the reader clicked, in words and data
   * ------------------------------------------------------------------- */

  function chartRoot(el) {
    /* The nearest chart the element belongs to: a canvas, or the OUTERMOST
       svg (a bar is an element inside it). */
    if (!el || !el.closest) { return null; }
    var c = el.closest("canvas");
    if (c) { return c; }
    var s = el.closest("svg");
    while (s && s.ownerSVGElement) { s = s.ownerSVGElement; }
    return s;
  }

  function sectionOf(el) {
    /* The last heading before `el` in document order, as the reader's
       orientation ("under 'Revenue by region'"). */
    var heads = document.querySelectorAll("h1,h2,h3,h4,h5,h6");
    var best = "";
    for (var i = 0; i < heads.length; i++) {
      var pos = el.compareDocumentPosition(heads[i]);
      if (pos & Node.DOCUMENT_POSITION_PRECEDING || heads[i].contains(el)) { best = heads[i].textContent; } else { break; }
    }
    return best;
  }

  function boundQuery(el) {
    var q = el && el.closest ? el.closest("[data-agnes-query]") : null;
    return q ? q.getAttribute("data-agnes-query") : null;
  }

  var CELL_FORMATS = { number: true, percent: true, currency: true, text: true };
  var CELL_SOURCES = { component: true, "static": true };
  var CELL_RESULT = /^[A-Za-z0-9_-]{1,64}$/;

  function cellName(value) {
    var text = typeof value === "string" ? value.trim() : "";
    return text && text.length <= 200 ? text : null;
  }

  function cellSelector(el) {
    var parts = [];
    for (var node = el; node && node.nodeType === 1; node = node.parentElement) {
      if (node.id) {
        parts.unshift("#" + (window.CSS && CSS.escape ? CSS.escape(node.id) : node.id));
        break;
      }
      var index = 1;
      for (var sib = node.previousElementSibling; sib; sib = sib.previousElementSibling) {
        if (sib.tagName === node.tagName) { index += 1; }
      }
      parts.unshift(node.tagName.toLowerCase() + (node.parentElement ? ":nth-of-type(" + index + ")" : ""));
    }
    var selector = parts.join(" > ");
    return selector.length <= 300 ? selector : "";
  }

  function cellAttr(el, root, name) {
    var holder = el.closest("[" + name + "]");
    return holder && root.contains(holder) ? holder : null;
  }

  function boundCell(el) {
    var cell = el && el.closest ? el.closest("[data-agnes-field]") : null;
    var root = cell ? cell.closest("[data-agnes-query]") : null;
    var field = cell ? cellName(cell.getAttribute("data-agnes-field")) : null;
    if (!root || !field) { return null; }
    var keyHolder = cellAttr(cell, root, "data-agnes-key");
    var key = keyHolder ? keyHolder.getAttribute("data-agnes-key") : null;
    var keyType = keyHolder ? keyHolder.getAttribute("data-agnes-key-type") : null;
    if (key !== null && keyType === "number" && key.trim() !== "" && isFinite(Number(key))) { key = Number(key); }
    else if (keyType === "boolean" && (key === "true" || key === "false")) { key = key === "true"; }
    var keyField = cellAttr(cell, root, "data-agnes-key-field");
    var format = cellAttr(cell, root, "data-agnes-format");
    var source = cellAttr(cell, root, "data-agnes-source");
    var result = cellAttr(cell, root, "data-agnes-result");
    var sourceName = source && CELL_SOURCES[source.getAttribute("data-agnes-source")] ? source.getAttribute("data-agnes-source") : "author";
    var resultId = result ? result.getAttribute("data-agnes-result") : "";
    var formatName = format ? format.getAttribute("data-agnes-format") : "";
    return {
      selector: cellSelector(cell),
      query: clip(root.getAttribute("data-agnes-query"), MAX_QUERY),
      result: sourceName !== "static" && CELL_RESULT.test(resultId) ? resultId : null,
      key_field: keyField ? cellName(keyField.getAttribute("data-agnes-key-field")) : null,
      key: typeof key === "string" ? key.slice(0, MAX_KEY) : key,
      field: field,
      format: CELL_FORMATS[formatName] ? formatName : null,
      source: sourceName,
      text: clip(cell.innerText || cell.textContent, 200)
    };
  }

  function boundKeys(el) {
    var k = el && el.closest ? el.closest("[data-agnes-key]") : null;
    return k ? [k.getAttribute("data-agnes-key")] : [];
  }

  /* Chart.js: a canvas has no DOM per bar, but the library can hit-test
     the event for us and name the label/dataset/value. */
  function chartJsHit(canvas, event) {
    var C = window.Chart;
    if (!C || typeof C.getChart !== "function") { return null; }
    var chart;
    try { chart = C.getChart(canvas); } catch (err) { return null; }
    if (!chart) { return null; }
    try {
      var hits = chart.getElementsAtEventForMode(event, "nearest", { intersect: true }, true);
      if (!hits || !hits.length) { return { kind: "chartjs" }; }
      var hit = hits[0];
      var ds = chart.data.datasets[hit.datasetIndex] || {};
      var label = chart.data.labels ? chart.data.labels[hit.index] : hit.index;
      var value = ds.data ? ds.data[hit.index] : null;
      if (value && typeof value === "object") { value = value.y !== undefined ? value.y : (value.v !== undefined ? value.v : null); }
      return { kind: "chartjs", dataset: ds.label || ("dataset " + hit.datasetIndex), label: label, value: value };
    } catch (err) { return { kind: "chartjs" }; }
  }

  /* ECharts, cartesian series only: a REAL hit or nothing. Public API
     only (`containPixel`, `convertFromPixel`, `convertToPixel`,
     `getOption`), plus — for bars — the series' own rendered layout when
     the instance exposes it (`getModel().getSeriesByIndex(i).getData()
     .getItemLayout(idx)`: the bar's rectangle, which is what makes GROUPED
     bars name the right series instead of the category's centre). An
     empty stretch of grid answers the generic descriptor; nothing is ever
     fabricated from the nearest index. Pie/map/treemap need `Agnes.bind`.
     Pure over the chart object, so it runs under node against a scripted
     chart. */
  var HIT_PX = 12;
  var MAX_PAIR_POINTS = 5000;

  function pairValue(raw) {
    var v = raw && typeof raw === "object" && !Array.isArray(raw) ? raw.value : raw;
    if (!Array.isArray(v) || v.length < 2 || typeof v[0] !== "number" || typeof v[1] !== "number") { return null; }
    return isFinite(v[0]) && isFinite(v[1]) ? v : null;
  }

  /* -> a hit for a series of coordinate pairs, `null` when the series is
     pairs but nothing is within HIT_PX, `undefined` when the series is not
     pairs at all (the category path applies). */
  function pairHit(chart, finder, s, data, px) {
    var first = data.length ? pairValue(data[0]) : null;
    if (!first) { return undefined; }
    var best = null, bestD = HIT_PX + 1;
    for (var k = 0; k < data.length && k < MAX_PAIR_POINTS; k++) {
      var v = pairValue(data[k]);
      if (!v) { continue; }
      var p;
      try { p = chart.convertToPixel(finder, [v[0], v[1]]); } catch (err) { continue; }
      if (!p) { continue; }
      var dx = px[0] - p[0], dy = px[1] - p[1];
      var d = Math.sqrt(dx * dx + dy * dy);
      if (d < bestD) { bestD = d; best = v; }
    }
    if (!best) { return null; }
    return { kind: "echarts", dataset: s.name || ("series " + finder.seriesIndex), label: best[0], value: best[1] };
  }

  /* The rendered rectangle of bar `idx` of series `i` — {x, y, width,
     height} — when the instance exposes its layout, else null. */
  function barLayout(chart, i, idx) {
    try {
      var model = chart.getModel ? chart.getModel() : null;
      var sm = model && model.getSeriesByIndex ? model.getSeriesByIndex(i) : null;
      var data = sm && sm.getData ? sm.getData() : null;
      var layout = data && data.getItemLayout ? data.getItemLayout(idx) : null;
      if (!layout || typeof layout.x !== "number" || typeof layout.width !== "number") { return null; }
      return layout;
    } catch (err) { return null; }
  }

  function echartsHitFor(chart, px) {
    var generic = { kind: "echarts" };
    var opt;
    try { opt = chart.getOption() || {}; } catch (err) { return generic; }
    var series = opt.series || [];
    var xAxis = (opt.xAxis || [])[0] || {};
    var yAxis = (opt.yAxis || [])[0] || {};
    /* Which axis carries the categories: a horizontal bar chart puts them
       on y, so the index/value roles and the pixel round-trip swap. */
    var catOnY = yAxis.type === "category" && xAxis.type !== "category";
    var axis = catOnY ? yAxis : xAxis;
    var ci = catOnY ? 1 : 0, vi = catOnY ? 0 : 1;
    function coord(idx, value) { var c = []; c[ci] = idx; c[vi] = value; return c; }
    for (var i = 0; i < series.length; i++) {
      var s = series[i] || {};
      if (s.type !== "bar" && s.type !== "line" && s.type !== "scatter") { continue; }
      var data = s.data || [];
      var finder = { seriesIndex: i };
      var pt, here, base, next;
      try {
        if (!chart.containPixel(finder, px)) { continue; }
      } catch (err) { continue; }
      /* Coordinate pairs — `[x, y]` or `{value: [x, y]}` (a scatter, a
         value-axis line): every point is converted BACK to pixels and the
         nearest within HIT_PX wins; the hit names x as the label and y as
         the value. Bounded so a dense series cannot cost the click. */
      var pair = pairHit(chart, finder, s, data, px);
      if (pair) { return pair; }
      if (pair === null) { continue; }
      try {
        pt = chart.convertFromPixel(finder, px);
      } catch (err) { continue; }
      if (!pt || typeof pt[ci] !== "number" || !isFinite(pt[ci])) { continue; }
      var idx = Math.round(pt[ci]);
      if (Math.abs(pt[ci] - idx) > 0.5 || idx < 0 || idx >= data.length) { continue; }
      var raw = data[idx];
      var value = raw && typeof raw === "object" ? (raw.value !== undefined ? raw.value : null) : raw;
      if (typeof value !== "number" || !isFinite(value)) { continue; }
      var hit = false;
      if (s.type === "bar") {
        /* The bar's OWN rectangle when the instance exposes it (grouped
           bars sit side by side inside one band); else the band around
           the category centre, from the baseline to the value. */
        var layout = barLayout(chart, i, idx);
        if (layout) {
          hit = px[0] >= layout.x - 2 && px[0] <= layout.x + layout.width + 2 &&
                px[1] >= layout.y - 2 && px[1] <= layout.y + layout.height + 2;
        } else {
          try {
            here = chart.convertToPixel(finder, coord(idx, value));
            base = chart.convertToPixel(finder, coord(idx, 0));
            next = chart.convertToPixel(finder, coord(idx + 1, 0));
          } catch (err) { continue; }
          if (!here || !base) { continue; }
          var band = next && isFinite(next[ci]) ? Math.abs(next[ci] - base[ci]) : 2 * HIT_PX;
          var lo = Math.min(here[vi], base[vi]) - 2, hi = Math.max(here[vi], base[vi]) + 2;
          hit = Math.abs(px[ci] - base[ci]) <= band * 0.4 && px[vi] >= lo && px[vi] <= hi;
        }
      } else {
        try { here = chart.convertToPixel(finder, coord(idx, value)); } catch (err) { continue; }
        if (!here) { continue; }
        var dx = px[0] - here[0], dy = px[1] - here[1];
        hit = Math.sqrt(dx * dx + dy * dy) <= HIT_PX;
      }
      if (!hit) { continue; }
      var label = axis.data && axis.data[idx] !== undefined ? axis.data[idx] : idx;
      if (label && typeof label === "object") { label = label.value !== undefined ? label.value : idx; }
      return { kind: "echarts", dataset: s.name || ("series " + i), label: label, value: value };
    }
    return generic;
  }

  /* The instance lives on the container the author passed to
     `echarts.init`, an ancestor of the canvas. */
  function echartsHit(canvas, event) {
    var E = window.echarts;
    if (!E || typeof E.getInstanceByDom !== "function") { return null; }
    var node = canvas, chart = null;
    for (var up = 0; node && up < 4 && !chart; up++) {
      try { chart = E.getInstanceByDom(node); } catch (err) { chart = null; }
      node = node.parentNode;
    }
    if (!chart) { return null; }
    try {
      var box = chart.getDom().getBoundingClientRect();
      return echartsHitFor(chart, [event.clientX - box.left, event.clientY - box.top]);
    } catch (err) { return { kind: "echarts" }; }
  }

  function svgText(el) {
    /* For an element inside an SVG: its own <title>/aria-label, then the
       text of the nearest group, then the chart's accessible name. */
    var parts = [];
    var t = el.querySelector && el.querySelector(":scope > title");
    if (t) { parts.push(t.textContent); }
    if (el.getAttribute && el.getAttribute("aria-label")) { parts.push(el.getAttribute("aria-label")); }
    var g = el.closest("g");
    if (g && g.textContent.trim()) { parts.push(g.textContent); }
    var root = chartRoot(el);
    if (root && root.getAttribute("aria-label")) { parts.push(root.getAttribute("aria-label")); }
    return parts.join(" | ");
  }

  function pickText(el) {
    var root = chartRoot(el);
    if (root && root.tagName !== "CANVAS") { return svgText(el); }
    if (root) { return root.getAttribute("aria-label") || ""; }
    /* A card, a row, a cell: the nearest "unit" of content. */
    var unit = el.closest("[data-agnes-key],[data-agnes-query],td,th,tr,li,figure,article,section,blockquote,p,div") || el;
    return unit.innerText !== undefined ? unit.innerText : unit.textContent;
  }

  function targetOf(event) {
    /* `composedPath()[0]` reaches into an open shadow root (a component
       library's cell) where `event.target` would stop at the host. */
    var path = typeof event.composedPath === "function" ? event.composedPath() : null;
    var el = path && path.length ? path[0] : event.target;
    return el && el.nodeType === 1 ? el : (el && el.parentNode && el.parentNode.nodeType === 1 ? el.parentNode : null);
  }

  /* A fresh capture id, announced to the parent NOW — inside the
     gesture's own handler — so the parent can tie the capture to the
     reader's activation. */
  function startCapture() {
    captureSeq += 1;
    var id = "c" + captureSeq + "-" + Math.random().toString(36).slice(2, 10);
    post({ type: "ask-capture-start", id: id });
    return id;
  }

  function onPick(event) {
    if (mode !== "pick") { return; }
    event.preventDefault();
    event.stopImmediatePropagation();
    if (busy) { return; }
    busy = true;
    try { pick(event); } catch (err) { /* nothing posted for a failed pick */ }
    busy = false;
  }

  function pick(event) {
    var el = targetOf(event);
    if (!el) { return; }
    var captureId = startCapture();
    var root = chartRoot(el);
    var hit = null;
    if (root && root.tagName === "CANVAS") { hit = chartJsHit(root, event) || echartsHit(root, event) || { kind: "canvas" }; }
    else if (root) { hit = { kind: "svg" }; }
    var keys = boundKeys(el);
    var text = pickText(el);
    if (hit && hit.label !== undefined) {
      if (keys.length === 0) { keys.push(String(hit.label)); }
      text = hit.dataset + ": " + hit.label + " = " + hit.value + (text ? " | " + text : "");
    }
    post(pickMessage({ capture_id: captureId, text: text, query: boundQuery(el), keys: keys, chart: hit, section: sectionOf(el), image: imageOf(root), binding: hit ? null : boundCell(el) }));
  }
  document.addEventListener("click", onPick, true);

  /* ---------------------------------------------------------------------
   * Region: the frame draws its own overlay (the parent cannot reach a
   * cross-origin frame's viewport)
   * ------------------------------------------------------------------- */
  var overlay = null, box = null, dragFrom = null;

  function cancelDrag() {
    dragFrom = null;
    if (box) { box.style.display = "none"; }
  }

  function setRegionOverlay(on) {
    if (on && !overlay) {
      overlay = document.createElement("div");
      overlay.setAttribute("data-agnes-ask-overlay", "");
      overlay.style.cssText = "position:fixed;inset:0;z-index:2147483647;cursor:crosshair;background:transparent;user-select:none;-webkit-user-select:none;touch-action:none;";
      box = document.createElement("div");
      box.style.cssText = "position:fixed;border:2px dashed #2563eb;background:rgba(37,99,235,.12);display:none;pointer-events:none;";
      overlay.appendChild(box);
      overlay.addEventListener("pointerdown", function (e) {
        if (busy) { return; }
        dragFrom = { x: e.clientX, y: e.clientY };
        try { overlay.setPointerCapture(e.pointerId); } catch (err) { /* not supported */ }
        box.style.display = "block";
        drawBox(e.clientX, e.clientY);
        e.preventDefault();
      });
      overlay.addEventListener("pointermove", function (e) { if (dragFrom) { drawBox(e.clientX, e.clientY); } });
      overlay.addEventListener("pointercancel", cancelDrag);
      overlay.addEventListener("pointerup", function (e) {
        if (!dragFrom) { return; }
        var rect = normRect(dragFrom, { x: e.clientX, y: e.clientY });
        cancelDrag();
        if (rect.width < MIN_DRAG || rect.height < MIN_DRAG) { return; }
        captureRegion(rect, startCapture());
      });
      (document.body || document.documentElement).appendChild(overlay);
    } else if (!on && overlay) {
      overlay.remove(); overlay = null; box = null; dragFrom = null;
    }
  }

  /* Escape abandons a drag in progress; nothing is posted. */
  window.addEventListener("keydown", function (e) {
    if (e.key === "Escape" && dragFrom) { cancelDrag(); }
  }, true);

  function drawBox(x, y) {
    var r = normRect(dragFrom, { x: x, y: y });
    box.style.left = r.x + "px"; box.style.top = r.y + "px"; box.style.width = r.width + "px"; box.style.height = r.height + "px";
  }

  /* The bound queries a region covers, ranked by how much of each element
     the box overlaps (intersection area, larger first; ties keep DOM
     order), the first `max` distinct names kept and the rest counted —
     a box over a dashboard with twelve panels names the ten it covers
     most, and says two were left out. `entries` are {name, rect}. */
  function rankQueries(entries, rect, max) {
    var scored = [];
    for (var i = 0; i < entries.length; i++) {
      var r = entries[i].rect;
      var name = clip(entries[i].name, MAX_QUERY);
      if (!name || !intersects(r, rect)) { continue; }
      var w = Math.min(r.right, rect.x + rect.width) - Math.max(r.left, rect.x);
      var h = Math.min(r.bottom, rect.y + rect.height) - Math.max(r.top, rect.y);
      scored.push({ name: name, area: Math.max(0, w) * Math.max(0, h), order: i });
    }
    scored.sort(function (a, b) { return b.area - a.area || a.order - b.order; });
    var names = [];
    for (var s = 0; s < scored.length; s++) {
      if (names.indexOf(scored[s].name) < 0) { names.push(scored[s].name); }
    }
    return { names: names.slice(0, max), omitted: Math.max(0, names.length - max) };
  }

  /* The words of a text node's value with their offsets. */
  function wordSpans(value) {
    var out = [];
    var re = /\S+/g;
    var m;
    while ((m = re.exec(String(value || "")))) { out.push({ start: m.index, end: m.index + m[0].length, word: m[0] }); }
    return out;
  }

  /* The words of one text node whose own rectangles intersect `rect` — a
     node that merely OVERLAPS the box (a paragraph the box clips one line
     of) contributes only the words inside it. `rectsFor(start, end)`
     measures one word; `budget.left` bounds the measurements per capture.
     A node that would need more measurements than are left is EXCLUDED
     (null) — never taken whole, and WITHOUT spending what is left, so a
     single long paragraph does not silence every node after it. */
  function wordsInRect(value, rect, rectsFor, budget) {
    var spans = wordSpans(value);
    if (!spans.length) { return ""; }
    if (spans.length > budget.left) { return null; }
    var picked = [];
    for (var w = 0; w < spans.length; w++) {
      budget.left -= 1;
      var rects = rectsFor(spans[w].start, spans[w].end);
      for (var r = 0; r < rects.length; r++) {
        if (intersects(rects[r], rect)) { picked.push(spans[w].word); break; }
      }
    }
    return picked.join(" ");
  }

  function captureRegion(rect, captureId) {
    if (busy) { return; }
    busy = true;
    try { captureRegionInner(rect, captureId); } catch (err) { /* nothing posted for a failed capture */ }
    busy = false;
  }

  function captureRegionInner(rect, captureId) {
    /* 1. text: for each flattened text node whose rendered box intersects,
          the WORDS whose own rectangles intersect (word-level ranges; a
          bounded number of measurements per capture), joined in document
          order — a subsequence of the same nodes the text mode and the
          server's anchor check use. */
    var flat = flatten();
    var text = "";
    var budget = { left: MAX_RANGE_MEASURES };
    for (var i = 0; i < flat.parts.length && text.length < MAX_REGION_TEXT; i++) {
      var node = flat.parts[i].node;
      if (overlay && overlay.contains(node)) { continue; }
      var range = document.createRange();
      range.selectNodeContents(node);
      var rects = range.getClientRects();
      var hitAny = false;
      for (var r = 0; r < rects.length; r++) { if (intersects(rects[r], rect)) { hitAny = true; break; } }
      if (!hitAny) { continue; }
      var words = wordsInRect(node.nodeValue, rect, function (start, end) {
        var wr = document.createRange();
        wr.setStart(node, start); wr.setEnd(node, end);
        return wr.getClientRects();
      }, budget);
      if (words) { text += (text && !/\s$/.test(text) ? " " : "") + words; }
    }
    /* 2. bound queries (ranked by overlap) and keys intersecting the rectangle. */
    var qEntries = [], qEls = document.querySelectorAll("[data-agnes-query]");
    for (var q = 0; q < qEls.length; q++) {
      qEntries.push({ name: qEls[q].getAttribute("data-agnes-query"), rect: qEls[q].getBoundingClientRect() });
    }
    var ranked = rankQueries(qEntries, rect, MAX_QUERIES);
    var keys = [], kEls = document.querySelectorAll("[data-agnes-key]");
    for (var k = 0; k < kEls.length && keys.length < MAX_KEYS; k++) {
      if (intersects(kEls[k].getBoundingClientRect(), rect)) { keys.push(kEls[k].getAttribute("data-agnes-key")); }
    }
    var charts = [], cEls = document.querySelectorAll("canvas, svg");
    for (var c = 0; c < cEls.length && charts.length < MAX_REGION_IMAGES; c++) {
      var ce = cEls[c];
      if (ce.ownerSVGElement || (overlay && overlay.contains(ce))) { continue; }
      if (intersects(ce.getBoundingClientRect(), rect)) { charts.push(imageOf(ce)); }
    }
    if (mode !== "region") { return; }
    post(regionMessage({ capture_id: captureId, rect: rect, text: text, queries: ranked.names, queries_omitted: ranked.omitted, keys: keys, images: charts }));
  }

  post({ type: "ask-ready" });
})();
