/* session_transcript_model.js — the DOM-free half of the admin session
 * transcript viewer (/admin/sessions/{user}/{file}).
 *
 * Grouping, turns, waterfall maths and content classification live here so
 * tests/test_session_transcript_model.py can run the SHIPPED functions under
 * node. session_transcript.js is the DOM half and the only caller.
 *
 * isTurnStart MIRRORS app/api/admin_sessions.py::_is_turn_start_line — the
 * server prices turns by the same boundary, and a test asserts the two agree.
 */
(function (global) {
  'use strict';

  var MAX_CLASSIFY = 262144;
  var MAX_TABLE_ROWS = 200;
  var CODE_KEYS = ['sql', 'query', 'sql_query', 'command', 'code', 'content',
                   'new_string', 'old_string', 'prompt'];
  var MD_RE = /(^|\n) {0,3}(#{1,6}\s|[-*+]\s|\d+\.\s|```|>\s|\|.+\|)|\[[^\]\n]+\]\([^)\s]+\)|\*\*[^*\n]+\*\*/;
  // A header cell is a short label — at most three words, no sentence
  // punctuation at the end — so a paragraph that happens to repeat its comma
  // count line to line never renders as a table.
  var HEADER_CELL_RE = /^(?=.{1,64}$)[\w#()\/%.-]+( [\w#()\/%.-]+){0,2}$/;
  var SENTENCE_END_RE = /[.!?:;]$/;

  // A loop, not Math.min.apply: spreading a very long turn's timestamps as
  // call arguments overflows the stack (reproduced past ~100k events).
  function minMax(xs) {
    if (!xs.length) return null;
    var lo = xs[0], hi = xs[0];
    for (var i = 1; i < xs.length; i++) {
      if (xs[i] < lo) lo = xs[i];
      if (xs[i] > hi) hi = xs[i];
    }
    return [lo, hi];
  }

  function tsMs(iso) {
    if (!iso) return null;
    var t = Date.parse(iso);
    return isNaN(t) ? null : t;
  }

  // ---- Grouping (moved verbatim from the template) ------------------------
  // The payload is a FLAT chronological event list, and a call is never
  // adjacent to its answer: an assistant turn emits all of its tool_use
  // blocks before any tool_result arrives. So: one card per tool CALL,
  // carrying its own result. Three shapes must survive, because each is
  // evidence: a call with no result (interrupted), a result with no call
  // (truncated JSONL), a duplicate result echo (first merges, later stand
  // alone). Nothing is ever dropped for lack of a partner.
  function buildCards(events) {
    var firstResultIdx = Object.create(null);
    events.forEach(function (ev, i) {
      if (ev.kind === 'tool_result' && ev.tool_use_id && !(ev.tool_use_id in firstResultIdx)) {
        firstResultIdx[ev.tool_use_id] = i;
      }
    });
    var consumed = new Set();
    var cards = [];
    events.forEach(function (ev, i) {
      if (ev.kind === 'tool_use') {
        var ri = ev.tool_use_id ? firstResultIdx[ev.tool_use_id] : undefined;
        // Only a result that arrives AFTER the call can be this call's answer.
        var merged = ri !== undefined && ri > i;
        if (merged) consumed.add(ri);
        cards.push({
          group: 'tool', call: ev, callIdx: i,
          result: merged ? events[ri] : null, resultIdx: merged ? ri : null, idx: null
        });
      } else if (ev.kind === 'tool_result') {
        // Already merged into its call above; its index resolves there too.
        if (consumed.has(i)) return;
        cards.push({ group: 'tool', call: null, callIdx: null, result: ev, resultIdx: i, idx: null });
      } else {
        cards.push({ group: 'text', ev: ev, callIdx: null, resultIdx: null, idx: i });
      }
    });
    return cards;
  }

  function cardKey(card) {
    return card.group === 'text' ? card.idx : (card.callIdx != null ? card.callIdx : card.resultIdx);
  }

  function cardEvents(card) {
    return card.group === 'text' ? [card.ev] : [card.call, card.result].filter(Boolean);
  }

  function isTurnStart(card) {
    return card.group === 'text' && card.ev.role === 'user' && !card.ev.is_meta;
  }

  // Claude Code's own injected user lines (slash-command caveats, `isMeta`).
  function isInjected(card) {
    return card.group === 'text' && !!card.ev.is_meta;
  }

  function isError(card) {
    return !!(card.result && card.result.is_error);
  }

  // ---- Turns --------------------------------------------------------------
  function buildTurns(cards) {
    var turns = [];
    var cur = null;
    cards.forEach(function (card) {
      // Two text blocks on ONE user line share its uuid and stay one turn.
      var startsNew = isTurnStart(card) && !(cur && card.ev.uuid && cur.key === card.ev.uuid);
      if (startsNew) {
        cur = { key: card.ev.uuid || ('_idx' + card.idx), cards: [] };
        turns.push(cur);
      } else if (!cur) {
        cur = { key: '_start', cards: [] };
        turns.push(cur);
      }
      cur.cards.push(card);
    });
    turns.forEach(function (t, i) { summarizeTurn(t, i, turns); });
    return turns;
  }

  function summarizeTurn(t, i, turns) {
    // "_start" is Turn 0; real turns count from 1 whether or not it exists.
    t.index = t.key === '_start' ? 0 : i + (turns[0].key === '_start' ? 0 : 1);
    t.models = [];
    t.usage = null;
    t.toolCount = 0;
    t.errorCount = 0;
    t.prompt = null;
    t.reply = null;
    var times = [];
    t.cards.forEach(function (card) {
      if (card.group === 'tool') {
        if (card.call) t.toolCount++;
        if (isError(card)) t.errorCount++;
      } else if (card.ev.role === 'user' && t.key !== '_start' && card.ev.uuid === t.key) {
        t.prompt = t.prompt == null ? card.ev.text : t.prompt + '\n' + card.ev.text;
      } else if (card.ev.role === 'assistant') {
        t.reply = card.ev.text;
      }
      cardEvents(card).forEach(function (ev) {
        var ms = isInjected(card) ? null : tsMs(ev.ts);
        if (ms != null) times.push(ms);
        if (ev.model && t.models.indexOf(ev.model) < 0) t.models.push(ev.model);
        if (ev.usage) {
          if (!t.usage) t.usage = { input: 0, output: 0, cache_read: 0, cache_creation: 0 };
          ['input', 'output', 'cache_read', 'cache_creation'].forEach(function (k) {
            t.usage[k] += ev.usage[k] || 0;
          });
        }
      });
    });
    var span = minMax(times);
    t.startMs = span ? span[0] : null;
    t.endMs = span ? span[1] : null;
    t.wallMs = times.length ? t.endMs - t.startMs : 0;
  }
  // ---- Waterfall ----------------------------------------------------------
  function rowFor(card) {
    if (card.group === 'text') {
      return { kind: card.ev.role === 'user' ? 'user' : 'assistant', label: card.ev.role || 'message' };
    }
    var name = (card.call && card.call.tool_name) || (card.result && card.result.tool_name) || 'tool';
    return { kind: 'tool', label: name };
  }

  function computeWaterfall(cards) {
    // An injected line is shown as a card but has no place on the timeline:
    // its timestamp is when the user typed a slash command, not a step.
    cards = cards.filter(function (c) { return !isInjected(c); });
    var times = [];
    cards.forEach(function (c) {
      cardEvents(c).forEach(function (ev) { var ms = tsMs(ev.ts); if (ms != null) times.push(ms); });
    });
    var span = minMax(times);
    var t0 = span ? span[0] : null;
    var wall = span ? span[1] - t0 : 0;
    if (!(wall > 0)) {
      return {
        mode: 'sequence',
        totalMs: cards.length,
        rows: cards.map(function (c, i) {
          var r = rowFor(c);
          return { key: cardKey(c), kind: r.kind, label: r.label, error: isError(c), startMs: i, durMs: 1 };
        })
      };
    }
    var prevEnd = 0;
    var rows = cards.map(function (c) {
      var r = rowFor(c);
      var start, dur;
      if (c.group === 'tool') {
        var callMs = c.call ? tsMs(c.call.ts) : null;
        var resMs = c.result ? tsMs(c.result.ts) : null;
        start = (callMs != null ? callMs : (resMs != null ? resMs : t0)) - t0;
        if (c.result && typeof c.result.duration_ms === 'number') dur = c.result.duration_ms;
        else if (callMs != null && resMs != null) dur = Math.max(0, resMs - callMs);
        else dur = 0;
      } else {
        var ms = tsMs(c.ev.ts);
        var at = (ms != null ? ms : t0) - t0;
        if (r.kind === 'assistant') {
          start = Math.min(prevEnd, at);
          dur = Math.max(0, at - start);
        } else {
          start = at;
          dur = 0;
        }
      }
      prevEnd = Math.max(prevEnd, start + dur);
      return { key: cardKey(c), kind: r.kind, label: r.label, error: isError(c), startMs: start, durMs: dur };
    });
    // A measured `duration_ms` can outrun the call->result timestamp gap;
    // grow the axis to the furthest bar so no bar overflows the chart.
    var total = wall;
    rows.forEach(function (r) { if (r.startMs + r.durMs > total) total = r.startMs + r.durMs; });
    return { mode: 'timed', totalMs: total, rows: rows };
  }

  function axisTicks(totalMs) {
    return [0, 1, 2, 3, 4].map(function (i) { return Math.round((totalMs * i) / 4); });
  }

  // ---- Tool runs (for "Hide tool calls") ----------------------------------
  function toolRuns(cards) {
    var segs = [];
    var run = null;
    cards.forEach(function (c) {
      if (c.group === 'tool') {
        if (!run) { run = { type: 'run', cards: [], errors: 0 }; segs.push(run); }
        run.cards.push(c);
        if (isError(c)) run.errors++;
      } else {
        run = null;
        segs.push({ type: 'card', card: c });
      }
    });
    return segs;
  }

  // ---- Content classification ---------------------------------------------
  function parseCsv(text, delim) {
    var rows = [];
    var row = [];
    var field = '';
    var q = false;
    for (var i = 0; i < text.length; i++) {
      var ch = text[i];
      if (q) {
        if (ch === '"') {
          if (text[i + 1] === '"') { field += '"'; i++; } else { q = false; }
        } else {
          field += ch;
        }
      } else if (ch === '"' && field === '') {
        q = true;
      } else if (ch === delim) {
        row.push(field); field = '';
      } else if (ch === '\n' || ch === '\r') {
        if (ch === '\r' && text[i + 1] === '\n') i++;
        row.push(field); field = '';
        rows.push(row); row = [];
      } else {
        field += ch;
      }
    }
    if (field !== '' || row.length) { row.push(field); rows.push(row); }
    return rows.filter(function (r) { return !(r.length === 1 && r[0] === ''); });
  }

  function detectCsv(t) {
    var delims = ['\t', ','];
    for (var d = 0; d < delims.length; d++) {
      if (t.indexOf(delims[d]) < 0) continue;
      var rows = parseCsv(t, delims[d]);
      if (rows.length < 2) continue;
      var width = rows[0].length;
      if (width < 2) continue;
      if (!rows.every(function (r) { return r.length === width; })) continue;
      if (!rows[0].every(function (h) { var c = h.trim(); return HEADER_CELL_RE.test(c) && !SENTENCE_END_RE.test(c); })) continue;
      var body = rows.slice(1);
      return { type: 'csv', header: rows[0], rows: body.slice(0, MAX_TABLE_ROWS), total: body.length };
    }
    return null;
  }

  // `opts.csv === false` skips table detection: conversation prose (a
  // two-line reply with a comma on each line) must never become a table.
  function classifyContent(text, opts) {
    if (typeof text !== 'string' || !text.trim()) return { type: 'text' };
    if (text.length > MAX_CLASSIFY) return { type: 'text', oversized: true };
    var t = text.trim();
    var first = t[0], last = t[t.length - 1];
    if ((first === '{' && last === '}') || (first === '[' && last === ']')) {
      try {
        var v = JSON.parse(t);
        if (v !== null && typeof v === 'object') return { type: 'json', value: v };
      } catch (e) { /* not JSON — fall through */ }
    }
    var csv = opts && opts.csv === false ? null : detectCsv(t);
    if (csv) return csv;
    if (MD_RE.test(t)) return { type: 'markdown' };
    return { type: 'text' };
  }

  function inputFields(input) {
    if (input === null || typeof input !== 'object' || Array.isArray(input)) {
      return [{ key: null, kind: 'json', value: input }];
    }
    return Object.keys(input).map(function (k) {
      var v = input[k];
      var kind;
      if (v !== null && typeof v === 'object') kind = 'json';
      else if (typeof v === 'string' && (v.length > 80 || v.indexOf('\n') >= 0 || CODE_KEYS.indexOf(k) >= 0)) kind = 'code';
      else kind = 'value';
      return { key: k, kind: kind, value: v };
    });
  }

  // ---- Formatters ---------------------------------------------------------
  function fmtMs(ms) {
    if (ms == null || isNaN(ms)) return '';
    if (ms < 1000) return Math.round(ms) + 'ms';
    if (ms < 60000) return (ms / 1000).toFixed(1) + 's';
    return (ms / 60000).toFixed(1) + 'm';
  }
  function fmtTokens(n) {
    if (n == null) return '—';
    if (n >= 1e6) return (n / 1e6).toFixed(1) + 'M';
    if (n >= 1e3) return (n / 1e3).toFixed(1) + 'k';
    return String(n);
  }
  function fmtUsd(n) {
    if (n == null) return '';
    if (n < 0.01) return '<$0.01';
    return '$' + n.toFixed(2);
  }

  global.AgnesTranscriptModel = {
    MAX_CLASSIFY: MAX_CLASSIFY, MAX_TABLE_ROWS: MAX_TABLE_ROWS,
    buildCards: buildCards, cardKey: cardKey, isTurnStart: isTurnStart, isError: isError,
    isInjected: isInjected,
    buildTurns: buildTurns, computeWaterfall: computeWaterfall, axisTicks: axisTicks,
    toolRuns: toolRuns, classifyContent: classifyContent, parseCsv: parseCsv,
    inputFields: inputFields, fmtMs: fmtMs, fmtTokens: fmtTokens, fmtUsd: fmtUsd
  };
})(typeof window !== 'undefined' ? window : globalThis);