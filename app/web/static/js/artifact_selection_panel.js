/* =====================================================================
 * artifact_selection_panel.js — the trusted, parent-side half of "Ask
 * Agnes" selections (design spec 2026-09-27 §5.6), as one reusable module.
 *
 *
 *  - the MODE the reader chose — Off, Text, Pick or Region — which is the
 *    gate every frame message passes: the mode check inside the frame runs
 *    in author-controlled code, so THIS side's mode decides whether an
 *    `ask-select` / `ask-pick` / `ask-region` stages anything at all;
 *  - VALIDATION of a frame message: the shape and every cap, re-applied
 *    here because the helper's are not evidence (a document can post the
 *    same message from its own script). Over a cap is DROPPED, never
 *    trimmed — a forged message that ignores the contract gets nothing
 *    staged;
 *  - the ONE staged selection (the protocol carries one per message) and
 *    the description of it a chip shows — `textContent` material, never
 *    markup: an excerpt of what was picked, the chart hit, the bound query
 *    name(s) the document declared — plus the FULL text, because what
 *    rides with the question must be on screen before Send (an excerpt
 *    hides what author code put in the rest);
 *  - CONSENT: a pick or region is announced by the frame with
 *    `ask-capture-start {id}` synchronously inside the reader's click /
 *    pointer-up; the announcement is accepted only while the reader is
 *    acting (`navigator.userActivation.isActive`, or the page's own
 *    probe) and, with a chip already staged, only then too; its id is
 *    remembered for a bounded window and dies with any mode change, and
 *    the result is accepted only with a remembered, unused id. A text
 *    selection is checked at message time (it is synchronous). Author
 *    code posting on its own cannot swap the chip under the reader's
 *    hand. Without the activation API the fallback is stricter: a staged
 *    chip is never replaced until the reader removes it;
 *  - the `selection` PAYLOAD the reader's next `user_msg` carries. Staging
 *    never sends: nothing leaves the page until the reader presses Send.
 * ===================================================================== */

(function (window) {
  "use strict";

  var MODES = ["off", "text", "pick", "region"];

  /* The caps the helper (ask-helper.js) applies and the server re-applies
     (app/chat/artifact_selection.py, artifact_selection_rich.py). */
  var CAPS = {
    exact: 2000, context: 64,
    pickText: 2000, regionText: 4000, query: 64, queries: 10, keys: 20, key: 200, section: 200,
    chartField: 200, chartValue: 64, rect: 65535, queriesOmitted: 10000, regionImages: 3, imageChars: 2100000
  };
  var IMAGE_PREFIX = "data:image/png;base64,";
  var IMAGE_ERRORS = ["blank", "tainted", "too_large", "failed", "svg_not_captured"];
  var CHART_KINDS = ["chartjs", "echarts", "svg", "canvas"];
  var EXCERPT = 160;
  /* How long a capture announced by `ask-capture-start` stays acceptable:
     the helper's capture timeout (5 s) plus a margin. The gesture check
     happens when the capture STARTS — synchronously inside the click /
     pointer-up — because a slow capture outlives the activation window
     and would otherwise be dropped as if the reader had not acted. */
  var CAPTURE_WINDOW_MS = 6000;
  var MAX_PENDING_CAPTURES = 8;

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

  function isImage(v) {
    return typeof v === "string" && v.indexOf(IMAGE_PREFIX) === 0 && v.length <= CAPS.imageChars;
  }

  function isImageError(v) {
    return typeof v === "string" && IMAGE_ERRORS.indexOf(v) >= 0;
  }

  function boundedList(v, ok) {
    if (v === undefined || v === null) return [];
    if (!Array.isArray(v) || v.length > CAPS.regionImages) return null;
    for (var i = 0; i < v.length; i++) { if (!ok(v[i])) return null; }
    return v.slice();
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
      if (typeof v.label === "number" && isFinite(v.label)) out.label = v.label;
      else if (isText(v.label, CAPS.chartField, true)) out.label = v.label;
      else return { ok: false };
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
    var section = data.section === undefined || data.section === null ? "" : data.section;
    if (!isText(section, CAPS.section, true)) return null;
    var image = data.image === undefined ? null : data.image;
    var imageError = data.image_error === undefined ? null : data.image_error;
    if (image !== null && !isImage(image)) return null;
    if (imageError !== null && !isImageError(imageError)) return null;
    if (image !== null && imageError !== null) return null;
    /* Words are optional when something else was selected — a canvas
       chart has none. Keys or a section alone are not a selection. Same
       rule as the server's parser. */
    if (!text.replace(/\s+/g, "") && !query && !chart.value && !image && !imageError) return null;
    var sel = { kind: "pick", text: text, query: query, keys: keys, chart: chart.value, section: section };
    if (image) sel.image = image;
    if (imageError) sel.image_error = imageError;
    return sel;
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
    var omitted = data.queries_omitted === undefined || data.queries_omitted === null ? 0 : data.queries_omitted;
    if (typeof omitted !== "number" || !isFinite(omitted) || omitted < 0 || omitted > CAPS.queriesOmitted || Math.floor(omitted) !== omitted) return null;
    var images = boundedList(data.images, isImage);
    var imageErrors = boundedList(data.image_errors, isImageError);
    if (images === null || imageErrors === null) return null;
    if (!text.replace(/\s+/g, "") && !queries.length && !images.length && !imageErrors.length) return null;
    var sel = { kind: "region", rect: rect, text: text, queries: queries, queries_omitted: omitted, keys: keys };
    if (images.length) sel.images = images;
    if (imageErrors.length) sel.image_errors = imageErrors;
    return sel;
  }

  /* The mode a message kind needs — the gate. */
  var KIND_MODE = { "ask-select": "text", "ask-pick": "pick", "ask-region": "region" };
  var READERS = { "ask-select": readSelect, "ask-pick": readPick, "ask-region": readRegion };

  function excerpt(text) {
    var one = String(text || "").replace(/\s+/g, " ").trim();
    return one.length > EXCERPT ? one.slice(0, EXCERPT - 1) + "…" : one;
  }

  /* What a selection without words is: the description that stands in
     for its text (the server renders the same as the block's `quote`). */
  function charts(n) { return n + (n === 1 ? " chart" : " charts"); }

  function wordless(sel) {
    if (sel.kind === "pick") {
      if (sel.image) return "chart image";
      if (sel.chart && sel.chart.kind) return "chart element";
      return sel.image_error ? "chart image (not captured)" : "picked element";
    }
    var images = sel.images || [], errors = sel.image_errors || [];
    if (images.length) return "region with " + charts(images.length);
    if (!sel.queries.length && errors.length) return "region with " + charts(errors.length) + " (not captured)";
    var n = sel.queries.length;
    return "region with " + n + (n === 1 ? " query" : " queries");
  }

  /* The chip's label, its text-only body (an excerpt) and the FULL text
     behind it — `textContent` material, never markup. The bound query
     names are the document's own declarations and are shown before Send. */
  function overExcerpt(text) {
    return String(text || "").replace(/\s+/g, " ").trim().length > EXCERPT;
  }

  function describe(sel) {
    var d = describeParts(sel);
    d.truncated = !!sel && overExcerpt(d.full);
    return d;
  }

  function describeParts(sel) {
    if (!sel) return { label: "", text: "", full: "" };
    if (sel.kind === "pick") {
      var parts = [excerpt(sel.text) || wordless(sel)];
      if (sel.chart && sel.chart.dataset !== undefined) parts.push("chart: " + excerpt(sel.chart.dataset));
      if (sel.query) parts.push("query: " + sel.query);
      if (sel.section) parts.push("under “" + excerpt(sel.section) + "”");
      if (sel.image) parts.push("chart image attached");
      else if (sel.image_error) parts.push("image unavailable (" + sel.image_error + ")");
      var picked = { label: "Picked", text: parts.join(" · "), full: sel.text };
      if (sel.image) picked.images = [sel.image];
      return picked;
    }
    if (sel.kind === "region") {
      var bits = [excerpt(sel.text) || wordless(sel)];
      if (sel.queries.length) bits.push("queries: " + sel.queries.join(", ") + (sel.queries_omitted ? " (+" + sel.queries_omitted + " more " + (sel.queries_omitted === 1 ? "query" : "queries") + " omitted)" : ""));
      var shots = sel.images || [], missing = sel.image_errors || [];
      if (shots.length) bits.push(shots.length + (shots.length === 1 ? " chart image" : " chart images") + " attached");
      if (missing.length) bits.push(missing.length + (missing.length === 1 ? " image" : " images") + " unavailable");
      var described = { label: "Region", text: bits.join(" · "), full: sel.text };
      if (shots.length) described.images = shots.slice();
      return described;
    }
    return { label: "Selected", text: excerpt(sel.exact), full: sel.exact || "" };
  }

  /* Whether the reader is acting right now — the click or drag that made
     the frame post. `navigator.userActivation` where the browser has it;
     without it nothing can be known and the first staging is allowed. */
  function readerActing() {
    var nav = typeof navigator !== "undefined" ? navigator : null;
    if (nav && nav.userActivation && typeof nav.userActivation.isActive === "boolean") {
      return nav.userActivation.isActive;
    }
    return true;
  }

  /* What the `user_msg` frame carries as `selection`. */
  function payloadOf(sel) {
    if (!sel) return undefined;
    if (sel.kind === "text") return { exact: sel.exact, prefix: sel.prefix, suffix: sel.suffix };
    if (sel.kind === "pick") {
      var picked = { kind: "pick", text: sel.text, query: sel.query, keys: sel.keys.slice(), chart: sel.chart, section: sel.section };
      if (sel.image) picked.image = sel.image;
      if (sel.image_error) picked.image_error = sel.image_error;
      return picked;
    }
    var region = { kind: "region", rect: sel.rect, text: sel.text, queries: sel.queries.slice(), queries_omitted: sel.queries_omitted || 0,
      keys: sel.keys.slice() };
    if (sel.images && sel.images.length) region.images = sel.images.slice();
    if (sel.image_errors && sel.image_errors.length) region.image_errors = sel.image_errors.slice();
    return region;
  }

  function create(options) {
    var opts = options || {};
    var mode = MODES.indexOf(opts.mode) >= 0 ? opts.mode : "off";
    var staged = null;
    var onChange = typeof opts.onChange === "function" ? opts.onChange : function () {};
    /* The page may supply its own activation probe (the companion page's
       `userActivationState`: true / false / null for unknown); the module's
       default reads `navigator.userActivation` the same way. */
    var probe = typeof opts.readerActing === "function" ? opts.readerActing : null;
    var now = typeof opts.now === "function" ? opts.now : function () { return Date.now(); };
    /* Captures the frame announced during a gesture: id -> start time. */
    var pending = [];
    function acting() {
      if (!probe) return readerActing();
      var state = probe();
      if (state === true || state === false) return state;
      return true;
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

    function notify(what) { try { onChange(what, panel); } catch (_) { /* a page's handler is its own problem */ } }

    var panel = {
      mode: function () { return mode; },
      /* -> the mode in force after the call (an unknown value means Off). */
      setMode: function (next) {
        mode = MODES.indexOf(next) >= 0 ? next : "off";
        /* A capture announced under the previous mode is not this mode's:
           its id must not admit a result that arrives after the switch. */
        pending = [];
        notify("mode");
        return mode;
      },
      /* A frame message, already checked by the page for its source and
         origin. -> the selection it staged, or null (wrong kind for the
         mode, bad shape, over a cap, no announced capture). Staging
         replaces what was staged. */
      accept: function (data) {
        if (!data || typeof data !== "object") return null;
        if (data.type === "ask-capture-start") {
          /* The gesture check for a pick/region happens HERE, at gesture
             time; the capture's result may arrive later. Only a mode that
             captures, only while the reader is acting, and never over a
             staged chip. */
          if ((mode !== "pick" && mode !== "region") || typeof data.id !== "string" || !data.id || data.id.length > 64) return null;
          if (staged || !acting()) return null;
          rememberCapture(data.id);
          return null;
        }
        var need = KIND_MODE[data.type];
        if (!need || need !== mode) return null;
        if (data.type === "ask-select") {
          /* Consent: only while the reader is acting; never a swap of a
             staged chip behind their back. */
          if (staged || !acting()) return null;
        } else if (typeof data.capture_id !== "string" || !takeCapture(data.capture_id)) {
          /* A pick/region is accepted only with the id of a capture the
             reader started (announced during their gesture, within the
             window, under this mode, not yet used). */
          return null;
        }
        if (staged) return null;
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
