/* =====================================================================
 * artifact_selection_panel.js — the trusted, parent-side half of "Ask
 * Agnes" selections (design spec 2026-09-27 §5.6), as one reusable module.
 *
 * The companion page (`artifact_ask.js`) uses it today; the unified /chat
 * page with a docked artifact pane will use the same object, so nothing
 * here touches a specific page's DOM. What it owns:
 *
 *  - the MODE the reader chose — Off, Text, Pick or Region — which is the
 *    gate every frame message passes: the mode check inside the frame runs
 *    in author-controlled code, so THIS side's mode decides whether an
 *    `ask-select` / `ask-pick` / `ask-region` stages anything at all;
 *  - VALIDATION of a frame message: the shape and every cap, re-applied
 *    here because the helper's are not evidence (a document can post the
 *    same message from its own script). Over a cap is DROPPED, never
 *    trimmed — a forged message that ignores the contract gets nothing
 *    staged. Images are only shape-checked (the PNG data-URL prefix and a
 *    string cap); the server decodes and re-encodes them;
 *  - the ONE staged selection (the protocol carries one per message) and
 *    the description of it a chip shows — `textContent` material, never
 *    markup: an excerpt of what was picked, the bound query name(s),
 *    "chart image attached" or "image unavailable" — plus the FULL text
 *    and every staged image data URL, because what rides with the question
 *    must be on screen before Send (an excerpt hides what author code put
 *    in the rest, an unseen image is an image the reader did not choose);
 *  - CONSENT: a frame message stages — and replaces a staged chip — only
 *    while the reader is acting (`navigator.userActivation.isActive`, the
 *    click or drag that produced it). Author code posting on its own
 *    cannot swap the chip under the reader's hand. Without the API the
 *    fallback is stricter: a staged chip is never replaced until the
 *    reader removes it;
 *  - the `selection` PAYLOAD the reader's next `user_msg` carries. Staging
 *    never sends: images sit in this page's memory until the reader
 *    presses Send, and a cleared chip drops them.
 *
 * A text selection is sent in the phase-2 shape ({exact, prefix, suffix})
 * so a companion server of either phase grounds it; a pick or a region
 * carries its `kind`. Classic script (no module syntax): the companion page
 * loads plain scripts and reads `window.ArtifactSelectionPanel`.
 * ===================================================================== */

(function (window) {
  "use strict";

  var MODES = ["off", "text", "pick", "region"];

  /* The caps the helper (ask-helper.js) applies and the server re-applies
     (app/chat/artifact_selection.py, artifact_selection_rich.py). */
  var CAPS = {
    exact: 2000, context: 64,
    pickText: 2000, regionText: 4000, query: 64, queries: 10, keys: 20, key: 200, section: 200,
    chartField: 200, chartValue: 64, regionImages: 3, imageChars: 2100000, rect: 65535, queriesOmitted: 10000
  };
  var IMAGE_PREFIX = "data:image/png;base64,";
  /* How long a capture announced by `ask-capture-start` stays acceptable:
     the helper's SVG rasterisation timeout (5 s) plus a margin. The
     gesture check happens when the capture STARTS — synchronously inside
     the click / pointer-up — because a slow capture outlives the
     activation window and would otherwise be dropped as if the reader had
     not acted. */
  var CAPTURE_WINDOW_MS = 6000;
  var MAX_PENDING_CAPTURES = 8;
  var IMAGE_ERRORS = ["blank", "tainted", "too_large", "failed", "svg_not_captured"];
  var CHART_KINDS = ["chartjs", "echarts", "svg", "canvas"];
  var EXCERPT = 160;

  function isText(v, max, allowEmpty) {
    if (typeof v !== "string" || v.length > max) return false;
    return allowEmpty || !!v.replace(/\s+/g, "");
  }

  function textList(v, maxItems, maxLen) {
    /* -> the list, or null when it is not a bounded list of bounded strings. */
    if (v === undefined || v === null) return [];
    if (!Array.isArray(v) || v.length > maxItems) return null;
    var out = [];
    for (var i = 0; i < v.length; i++) {
      if (typeof v[i] !== "string" || v[i].length > maxLen) return null;
      if (v[i].replace(/\s+/g, "")) out.push(v[i]);
    }
    return out;
  }

  function imageShape(v) {
    /* -> true for null, or a PNG-shaped data URL under the string cap. */
    if (v === null || v === undefined) return true;
    return typeof v === "string" && v.indexOf(IMAGE_PREFIX) === 0 && v.length <= CAPS.imageChars;
  }

  function errorShape(v) {
    return v === null || v === undefined || IMAGE_ERRORS.indexOf(v) >= 0;
  }

  function readChart(v) {
    /* -> {ok, value}: null passes through; anything malformed fails. */
    if (v === null || v === undefined) return { ok: true, value: null };
    if (!v || typeof v !== "object" || Array.isArray(v)) return { ok: false };
    if (CHART_KINDS.indexOf(v.kind) < 0) return { ok: false };
    var keys = Object.keys(v);
    for (var i = 0; i < keys.length; i++) {
      if (["kind", "dataset", "label", "value"].indexOf(keys[i]) < 0) return { ok: false };
    }
    var out = { kind: v.kind };
    if (v.dataset !== undefined && v.dataset !== null) {
      if (!isText(v.dataset, CAPS.chartField, true)) return { ok: false };
      out.dataset = v.dataset;
    }
    if (v.label !== undefined && v.label !== null) {
      if (!isText(v.label, CAPS.chartField, true)) return { ok: false };
      out.label = v.label;
    }
    if (v.value !== undefined && v.value !== null) {
      if (typeof v.value === "number") {
        if (!isFinite(v.value)) return { ok: false };
        out.value = v.value;
      } else if (isText(v.value, CAPS.chartValue, true)) {
        out.value = v.value;
      } else {
        return { ok: false };
      }
    }
    return { ok: true, value: out };
  }

  function readRect(v) {
    if (!v || typeof v !== "object" || Array.isArray(v)) return null;
    var names = ["x", "y", "width", "height"];
    if (Object.keys(v).length !== 4) return null;
    var out = {};
    for (var i = 0; i < names.length; i++) {
      var n = v[names[i]];
      if (typeof n !== "number" || !isFinite(n) || n < 0 || n > CAPS.rect || Math.floor(n) !== n) return null;
      out[names[i]] = n;
    }
    return out;
  }

  /* ---- the three readers: a frame message -> a staged selection, or null */

  function readSelect(data) {
    if (!isText(data.exact, CAPS.exact, false)) return null;
    var prefix = typeof data.prefix === "string" ? data.prefix : "";
    var suffix = typeof data.suffix === "string" ? data.suffix : "";
    if (prefix.length > CAPS.context || suffix.length > CAPS.context) return null;
    return { kind: "text", exact: data.exact, prefix: prefix, suffix: suffix };
  }

  function readPick(data) {
    if (data.capture_id !== undefined && typeof data.capture_id !== "string") return null;
    var text = data.text === undefined || data.text === null ? "" : data.text;
    if (!isText(text, CAPS.pickText, true)) return null;
    var query = data.query === undefined ? null : data.query;
    if (query !== null && !isText(query, CAPS.query, false)) return null;
    var keys = textList(data.keys, CAPS.keys, CAPS.key);
    if (keys === null) return null;
    var chart = readChart(data.chart);
    if (!chart.ok) return null;
    var image = data.image === undefined ? null : data.image;
    if (!imageShape(image)) return null;
    var error = data.image_error === undefined ? null : data.image_error;
    if (!errorShape(error)) return null;
    var section = data.section === undefined || data.section === null ? "" : data.section;
    if (!isText(section, CAPS.section, true)) return null;
    /* Words are optional when something else was selected — a canvas
       chart has none. Keys, a section or an image ERROR alone are not a
       selection. Same rule as the server's parser. */
    /* A chart that could not be captured is still a selection: the chip
       says so ("image unavailable") and the server renders the error. */
    if (!text.replace(/\s+/g, "") && !image && !query && !chart.value && !error) return null;
    return {
      kind: "pick", text: text, query: query, keys: keys, chart: chart.value,
      image: image, image_error: image ? null : error, section: section
    };
  }

  function readRegion(data) {
    if (data.capture_id !== undefined && typeof data.capture_id !== "string") return null;
    var rect = readRect(data.rect);
    if (!rect) return null;
    var text = data.text === undefined || data.text === null ? "" : data.text;
    if (!isText(text, CAPS.regionText, true)) return null;
    var queries = textList(data.queries, CAPS.queries, CAPS.query);
    var keys = textList(data.keys, CAPS.keys, CAPS.key);
    if (queries === null || keys === null) return null;
    var images = data.images === undefined || data.images === null ? [] : data.images;
    if (!Array.isArray(images) || images.length > CAPS.regionImages) return null;
    for (var i = 0; i < images.length; i++) { if (typeof images[i] !== "string" || !imageShape(images[i])) return null; }
    var errors = data.image_errors === undefined || data.image_errors === null ? [] : data.image_errors;
    if (!Array.isArray(errors) || errors.length > CAPS.regionImages) return null;
    for (var e = 0; e < errors.length; e++) { if (IMAGE_ERRORS.indexOf(errors[e]) < 0) return null; }
    var omitted = data.queries_omitted === undefined || data.queries_omitted === null ? 0 : data.queries_omitted;
    if (typeof omitted !== "number" || !isFinite(omitted) || omitted < 0 || omitted > CAPS.queriesOmitted || Math.floor(omitted) !== omitted) return null;
    if (!text.replace(/\s+/g, "") && !images.length && !queries.length && !errors.length) return null;
    return { kind: "region", rect: rect, text: text, queries: queries, queries_omitted: omitted, keys: keys, images: images.slice(), image_errors: errors.slice() };
  }

  /* The mode a message kind needs — the gate. */
  var KIND_MODE = { "ask-select": "text", "ask-pick": "pick", "ask-region": "region" };
  var READERS = { "ask-select": readSelect, "ask-pick": readPick, "ask-region": readRegion };

  function excerpt(text) {
    var one = String(text || "").replace(/\s+/g, " ").trim();
    return one.length > EXCERPT ? one.slice(0, EXCERPT - 1) + "…" : one;
  }

  function plural(n, word) { return n + " " + word + (n === 1 ? "" : "s"); }

  /* What a selection without words is: the description that stands in
     for its text (the server renders the same as the block's `quote`). */
  function wordless(sel) {
    if (sel.kind === "pick") {
      if (sel.image || (sel.chart && sel.chart.kind)) return "chart image";
      return sel.image_error ? "chart image (not captured)" : "picked element";
    }
    if (sel.images.length) return "region with " + plural(sel.images.length, "chart");
    if (!sel.queries.length && sel.image_errors.length) return "region with " + plural(sel.image_errors.length, "chart") + " (not captured)";
    var n = sel.queries.length;
    return "region with " + n + (n === 1 ? " query" : " queries");
  }

  /* The chip's label, its text-only body (an excerpt), the FULL text
     behind it and every staged image data URL — all `textContent` / `src`
     material, never markup. */
  function describe(sel) {
    if (!sel) return { label: "", text: "", full: "", images: [] };
    if (sel.kind === "pick") {
      var parts = [excerpt(sel.text) || wordless(sel)];
      if (sel.query) parts.push("query: " + sel.query);
      if (sel.image) parts.push("chart image attached");
      else if (sel.image_error) parts.push("image unavailable (" + sel.image_error + ")");
      if (sel.section) parts.push("under \u201C" + excerpt(sel.section) + "\u201D");
      return { label: "Picked", text: parts.join(" \u00B7 "), full: sel.text, images: sel.image ? [sel.image] : [] };
    }
    if (sel.kind === "region") {
      var bits = [excerpt(sel.text) || wordless(sel)];
      if (sel.queries.length) bits.push("queries: " + sel.queries.join(", ") + (sel.queries_omitted ? " (+" + sel.queries_omitted + " more " + (sel.queries_omitted === 1 ? "query" : "queries") + " omitted)" : ""));
      if (sel.images.length) bits.push(plural(sel.images.length, "chart image") + " attached");
      if (sel.image_errors.length) bits.push(plural(sel.image_errors.length, "image") + " unavailable");
      return { label: "Region", text: bits.join(" \u00B7 "), full: sel.text, images: sel.images.slice() };
    }
    return { label: "Selected", text: sel.exact || "", full: sel.exact || "", images: [] };
  }

  /* Whether the reader is acting right now — the click or drag that made
     the frame post. `navigator.userActivation` where the browser has it;
     without it nothing can be known, so `replacing` decides (see above). */
  function readerActing(replacing) {
    var nav = typeof navigator !== "undefined" ? navigator : null;
    if (nav && nav.userActivation && typeof nav.userActivation.isActive === "boolean") {
      return nav.userActivation.isActive;
    }
    return !replacing;
  }

  /* What the `user_msg` frame carries as `selection`. */
  function payloadOf(sel) {
    if (!sel) return undefined;
    if (sel.kind === "text") return { exact: sel.exact, prefix: sel.prefix, suffix: sel.suffix };
    if (sel.kind === "pick") {
      return { kind: "pick", text: sel.text, query: sel.query, keys: sel.keys.slice(), chart: sel.chart,
        image: sel.image, image_error: sel.image_error, section: sel.section };
    }
    return { kind: "region", rect: sel.rect, text: sel.text, queries: sel.queries.slice(), queries_omitted: sel.queries_omitted || 0,
      keys: sel.keys.slice(), images: sel.images.slice(), image_errors: sel.image_errors.slice() };
  }

  function create(options) {
    var opts = options || {};
    var mode = MODES.indexOf(opts.mode) >= 0 ? opts.mode : "off";
    /* The page may supply its own activation probe (the companion page's
       `userActivationState`: true / false / null for unknown); the module's
       default reads `navigator.userActivation` the same way. */
    var probe = typeof opts.readerActing === "function" ? opts.readerActing : null;
    var now = typeof opts.now === "function" ? opts.now : function () { return Date.now(); };
    /* Captures the frame announced during a gesture: id -> start time. */
    var pending = [];
    function acting(replacing) {
      if (!probe) return readerActing(replacing);
      var state = probe();
      if (state === true || state === false) return state;
      return !replacing;
    }
    function rememberCapture(id) {
      var t = now();
      pending = pending.filter(function (c) { return t - c.at <= CAPTURE_WINDOW_MS && c.id !== id; });
      pending.push({ id: id, at: t });
      if (pending.length > MAX_PENDING_CAPTURES) pending.shift();
    }
    /* -> true when `id` was announced within the window; consumed either way. */
    function takeCapture(id) {
      var t = now();
      var found = false;
      pending = pending.filter(function (c) {
        if (c.id === id) { found = t - c.at <= CAPTURE_WINDOW_MS; return false; }
        return t - c.at <= CAPTURE_WINDOW_MS;
      });
      return found;
    }
    var staged = null;
    var onChange = typeof opts.onChange === "function" ? opts.onChange : function () {};

    function notify(what) { try { onChange(what, panel); } catch (_) { /* a page's handler is its own problem */ } }

    var panel = {
      mode: function () { return mode; },
      /* -> the mode in force after the call (an unknown value means Off). */
      setMode: function (next) {
        mode = MODES.indexOf(next) >= 0 ? next : "off";
        notify("mode");
        return mode;
      },
      /* A frame message, already checked by the page for its source and
         origin. -> the selection it staged, or null (wrong kind for the
         mode, bad shape, over a cap). Staging replaces what was staged. */
      accept: function (data) {
        if (!data || typeof data !== "object") return null;
        if (data.type === "ask-capture-start") {
          /* The gesture check for a pick/region happens HERE, at gesture
             time; the capture's result may arrive seconds later. Only a
             mode that captures, only while the reader is acting, and —
             replacing a staged chip — only then too. */
          if ((mode !== "pick" && mode !== "region") || typeof data.id !== "string" || !data.id || data.id.length > 64) return null;
          if (!acting(!!staged)) return null;
          rememberCapture(data.id);
          return null;
        }
        var need = KIND_MODE[data.type];
        if (!need || need !== mode) return null;
        if (data.type === "ask-select") {
          /* Consent: only while the reader is acting; never a swap of a
             staged chip behind their back. */
          if (!acting(!!staged)) return null;
        } else if (typeof data.capture_id !== "string" || !takeCapture(data.capture_id)) {
          /* A pick/region is accepted only with the id of a capture the
             reader started (announced during their gesture, within the
             window, not yet used). */
          return null;
        }
        var sel = READERS[data.type](data);
        if (!sel) return null;
        staged = sel;
        notify("staged");
        return sel;
      },
      stage: function (sel) { staged = sel || null; notify("staged"); return staged; },
      staged: function () { return staged; },
      clear: function () { staged = null; notify("cleared"); },
      describe: function (sel) { return describe(sel === undefined ? staged : sel); },
      payload: function () { return payloadOf(staged); }
    };
    return panel;
  }

  window.ArtifactSelectionPanel = {
    create: create,
    describe: describe,
    payloadOf: payloadOf,
    MODES: MODES.slice(),
    CAPS: CAPS,
    IMAGE_ERRORS: IMAGE_ERRORS.slice(),
    CAPTURE_WINDOW_MS: CAPTURE_WINDOW_MS
  };
})(window);
