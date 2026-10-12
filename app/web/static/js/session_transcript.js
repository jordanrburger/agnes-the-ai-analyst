/* session_transcript.js — DOM half of the admin session transcript viewer
 * (/admin/sessions/{user}/{file}).
 *
 * Pure logic lives in session_transcript_model.js (AgnesTranscriptModel):
 * grouping, turns, waterfall maths, content classification. Markdown renders
 * through AgnesIssueMarkdown.render() (issue_markdown.js), which builds nodes
 * with createElement and never produces an HTML string.
 *
 * Transcript content is untrusted — an uploaded JSONL is whatever the
 * analyst's Claude Code wrote — so every file-derived string reaches the DOM
 * via textContent / createElement. The only innerHTML writes below assemble
 * server counters and escapeHtml()'d values.
 */
(function () {
  'use strict';
  var M = window.AgnesTranscriptModel;
  var MD = window.AgnesIssueMarkdown;
  var root = document.getElementById('td-root');
  var username = root.dataset.username;
  var sessionFile = root.dataset.sessionFile;
  var eventsRoot = document.getElementById('td-events');
  var loading = document.getElementById('td-loading');
  var metaRoot = document.getElementById('td-meta');
  var chipsRoot = document.getElementById('td-session-chips');
  var timelineRoot = document.getElementById('td-timeline');
  var nextErrBtn = document.getElementById('td-prev-err');
  var controls = document.getElementById('td-controls');
  var hideTools = document.getElementById('td-hide-tools');
  // Every ORIGINAL event index -> the card that now renders it. A merged
  // result shares its call's card, which is what keeps #ev-N permalinks
  // shared before the merge resolving onto something.
  var cardByIdx = new Map();
  var fmtTokens = M.fmtTokens;

  function escapeHtml(s) {
    if (s == null) return '';
    return String(s).replace(/[&<>"']/g, function (c) {
      return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c];
    });
  }
  function fmtTime(iso) {
    if (!iso) return '';
    var d = new Date(iso);
    if (isNaN(d.getTime())) return iso;
    return d.toISOString().slice(11, 19) + 'Z';
  }
  function fmtDuration(s) {
    if (s == null) return '—';
    if (s < 60) return Math.round(s) + 's';
    if (s < 3600) return Math.round(s / 60) + 'm';
    return (s / 3600).toFixed(1) + 'h';
  }
  function fmtCallDuration(ms) {
    var s = ms / 1000;
    if (s < 10) return s.toFixed(1) + 's';
    if (s < 120) return Math.round(s) + 's';
    return Math.round(s / 60) + 'm';
  }
  function el(tag, cls, text) {
    var e = document.createElement(tag);
    if (cls) e.className = cls;
    if (text != null) e.textContent = text;
    return e;
  }

  // ---- Header ---------------------------------------------------------------
  function renderMeta(s, tokens, counts) {
    // `tokens` and `counts` are computed server-side from the transcript's
    // own turns (TCRD-222 pattern) — exact for the file being viewed,
    // independent of the UsageProcessor's tick (and of pre-v10 summary rows
    // whose tool_calls excluded MCP/subagent calls). tokens null = the JSONL
    // carries no usage blocks; render an honest dash, never a zero.
    var tokensHtml = tokens
      ? '<div><b>Tokens:</b> ' + escapeHtml(fmtTokens(tokens.total))
        + ' <span title="input / output / cache read / cache creation">('
        + escapeHtml(fmtTokens(tokens.input)) + ' in / '
        + escapeHtml(fmtTokens(tokens.output)) + ' out / '
        + escapeHtml(fmtTokens((tokens.cache_read || 0) + (tokens.cache_creation || 0))) + ' cache)</span></div>'
      : '<div><b>Tokens:</b> —</div>';
    var calls = counts ? counts.tool_calls : (s ? s.tool_calls : null);
    var errs = counts ? counts.tool_errors : (s ? s.tool_errors : null);
    // The MCP slice explains an MCP-heavy total at a glance; omitted at 0.
    var mcpNote = counts && counts.mcp_calls
      ? ' <span title="MCP tool calls, included in the total">(' + escapeHtml(String(counts.mcp_calls)) + ' MCP)</span>'
      : '';
    var countsHtml =
      '<div><b>Tool calls:</b> ' + escapeHtml(String(calls == null ? '—' : calls)) + mcpNote + '</div>' +
      '<div><b>Errors:</b> ' + escapeHtml(String(errs == null ? '—' : errs)) + '</div>';
    if (!s || !Object.keys(s).length) {
      metaRoot.innerHTML = countsHtml + tokensHtml +
        '<div><i>Summary not extracted yet (UsageProcessor hasn\'t run).</i></div>';
      return;
    }
    // "Tool calls" totals every agent-initiated call — native tool_use +
    // MCP tools + subagent dispatches — because `tool_errors` counts
    // `is_error` across all of them. Rendering the native count alone made
    // an MCP-heavy session read "Tool calls: 2, Errors: 15".
    var nativeCalls = s.tool_calls;
    var mcpCalls = s.mcp_calls == null ? 0 : s.mcp_calls;
    var subagentCalls = s.subagent_dispatches == null ? 0 : s.subagent_dispatches;
    var totalCalls = nativeCalls == null ? null : nativeCalls + mcpCalls + subagentCalls;
    var parts = [(nativeCalls || 0) + ' native'];
    if (mcpCalls) parts.push(mcpCalls + ' MCP');
    if (subagentCalls) parts.push(subagentCalls + ' subagent');
    var callsHtml = totalCalls == null
      ? '<div><b>Tool calls:</b> —</div>'
      : '<div><b>Tool calls:</b> ' + escapeHtml(String(totalCalls))
        + (parts.length > 1
            ? ' <span title="native tools · MCP tools · subagent dispatches">('
              + escapeHtml(parts.join(' · ')) + ')</span>'
            : '')
        + '</div>';
    var errorsHtml = '<div><b>Errors:</b> ' + escapeHtml(String(s.tool_errors == null ? '—' : s.tool_errors))
      + (totalCalls != null && s.tool_errors != null
          ? ' <span title="errored results across all call kinds">of '
            + escapeHtml(String(totalCalls)) + ' calls</span>'
          : '')
      + '</div>';
    metaRoot.innerHTML =
      '<div><b>Started:</b> ' + escapeHtml(s.started_at || '—') + '</div>' +
      '<div><b>Active:</b> ' + escapeHtml(fmtDuration(s.active_seconds)) + '</div>' +
      callsHtml +
      errorsHtml +
      '<div><b>Model:</b> ' + escapeHtml(s.primary_model || '—') + '</div>' +
      tokensHtml +
      activityLinkHtml(s);
  }

  function activityLinkHtml(s) {
    // Cross-trail pivot: the same person's audit/sync/llm timeline around
    // this session. Needs the summary's resolved users.id — absent for
    // orphaned users or a not-yet-processed file, and the link with it.
    if (!s || !s.user_id || !s.started_at) return '';
    var started = new Date(s.started_at).getTime();
    if (isNaN(started)) return '';
    var minutesBack = (Date.now() - started) / 60000;
    // Snap to the activity page's own window options so its range dropdown
    // stays in sync with what the link asked for.
    var windowMin = [60, 360, 1440, 10080, 43200].find(function (w) { return w >= minutesBack + 5; }) || 43200;
    var href = '/admin/activity?user_id=' + encodeURIComponent(s.user_id) + '&window=' + windowMin;
    return '<div><a class="td-activity-link" href="' + escapeHtml(href) + '">Activity timeline ↗</a></div>';
  }

  function renderSessionChips(meta) {
    if (!meta) return;
    [['session', meta.session_id], ['cwd', meta.cwd], ['branch', meta.git_branch],
     ['cli', meta.cli_version]].forEach(function (p) {
      if (p[1]) chipsRoot.appendChild(el('span', 'td-chip', p[0] + ': ' + p[1]));
    });
    (meta.models || []).forEach(function (m) { chipsRoot.appendChild(el('span', 'td-chip', m)); });
  }

  function renderTimeline(turns) {
    if (turns.length < 2) return;
    var timed = turns.some(function (t) { return t.wallMs > 0; });
    turns.forEach(function (t) {
      var seg = el('button', 'td-timeline-seg' + (t.errorCount ? ' is-error' : ''));
      seg.type = 'button';
      seg.style.flexGrow = String(timed ? Math.max(t.wallMs, 1) : 1);
      seg.title = turnLabel(t) + (t.wallMs > 0 ? ' · ' + M.fmtMs(t.wallMs) : '')
        + (t.errorCount ? ' · ' + t.errorCount + (t.errorCount === 1 ? ' error' : ' errors') : '');
      seg.setAttribute('aria-label', seg.title);
      seg.addEventListener('click', function () {
        var sec = document.getElementById('turn-' + t.index);
        if (sec) { setTurnCollapsed(sec, false); sec.scrollIntoView({ behavior: 'smooth', block: 'start' }); }
      });
      timelineRoot.appendChild(seg);
    });
    timelineRoot.hidden = false;
  }

  // ---- Readable content -------------------------------------------------------
  function renderJsonTree(value, depth, key) {
    var wrap = document.createDocumentFragment();
    if (key != null) {
      wrap.appendChild(el('span', 'k', JSON.stringify(String(key))));
      wrap.appendChild(document.createTextNode(': '));
    }
    if (value === null || typeof value !== 'object') {
      // An MCP result often ships its rows as a CSV string inside JSON
      // ({"query_name": …, "csv_data": "a,b\n1,2"}): show that as a table.
      if (typeof value === 'string' && key != null && /csv/i.test(String(key))) {
        var c = M.classifyContent(value);
        if (c.type === 'csv') { wrap.appendChild(renderTable(c)); return wrap; }
      }
      wrap.appendChild(el('span', typeof value === 'string' ? 's' : 'n', JSON.stringify(value)));
      return wrap;
    }
    var isArr = Array.isArray(value);
    var keys = Object.keys(value);
    var det = document.createElement('details');
    if (depth < 2) det.open = true;
    det.appendChild(el('summary', null, isArr ? '[ ' + keys.length + ' items ]' : '{ ' + keys.length + ' keys }'));
    keys.forEach(function (k) {
      var line = el('div');
      line.appendChild(renderJsonTree(value[k], depth + 1, isArr ? null : k));
      det.appendChild(line);
    });
    wrap.appendChild(det);
    return wrap;
  }

  function renderTable(c) {
    var box = el('div');
    var wrap = el('div', 'td-table-wrap');
    var table = el('table', 'td-table');
    var thead = el('thead');
    var tr = el('tr');
    c.header.forEach(function (h) { tr.appendChild(el('th', null, h)); });
    thead.appendChild(tr);
    table.appendChild(thead);
    var tbody = el('tbody');
    c.rows.forEach(function (r) {
      var row = el('tr');
      r.forEach(function (v) { row.appendChild(el('td', null, v)); });
      tbody.appendChild(row);
    });
    table.appendChild(tbody);
    wrap.appendChild(table);
    box.appendChild(wrap);
    if (c.total > c.rows.length) {
      box.appendChild(el('p', 'td-table-note', 'showing ' + c.rows.length + ' of ' + c.total + ' rows'));
    }
    return box;
  }

  // `plainCls` styles text that classifies as plain: conversation prose reads
  // as prose (`td-text`), tool output keeps the monospace block (`td-pre`).
  function renderPretty(text, plainCls) {
    // Conversation text (plainCls set) never goes through table detection.
    var c = M.classifyContent(text, plainCls ? { csv: false } : null);
    if (c.type === 'json') {
      var j = el('div', 'td-json');
      j.appendChild(renderJsonTree(c.value, 0, null));
      return j;
    }
    if (c.type === 'csv') return renderTable(c);
    if (c.type === 'markdown' && MD) {
      var md = el('div', 'td-md');
      md.appendChild(MD.render(text));
      return md;
    }
    return el('pre', plainCls || 'td-pre', text);
  }

  function renderInput(input) {
    var dl = el('dl', 'td-fields');
    M.inputFields(input).forEach(function (f) {
      dl.appendChild(el('dt', null, f.key == null ? 'input' : f.key));
      var dd = el('dd');
      if (f.kind === 'code') {
        dd.appendChild(el('pre', 'td-pre', f.value));
      } else if (f.kind === 'json') {
        var j = el('div', 'td-json');
        j.appendChild(renderJsonTree(f.value, 1, null));
        dd.appendChild(j);
      } else {
        dd.textContent = String(f.value);
      }
      dl.appendChild(dd);
    });
    return dl;
  }

  // A content block with a Pretty/Raw switch and Copy. `raw` is the exact
  // source text, so the reader can always see what the file actually holds.
  function block(pretty, raw, extraCls) {
    var wrap = el('div', 'td-block');
    var tools = el('div', 'td-block-tools');
    var toggle = el('button', null, 'Raw');
    toggle.type = 'button';
    var copy = el('button', null, 'Copy');
    copy.type = 'button';
    tools.appendChild(toggle);
    tools.appendChild(copy);
    var rawPre = el('pre', 'td-pre' + (extraCls ? ' ' + extraCls : ''), raw);
    rawPre.hidden = true;
    if (extraCls) pretty.classList.add(extraCls);
    toggle.addEventListener('click', function () {
      var showRaw = rawPre.hidden;
      rawPre.hidden = !showRaw;
      pretty.hidden = showRaw;
      toggle.textContent = showRaw ? 'Pretty' : 'Raw';
    });
    copy.addEventListener('click', function () {
      if (!navigator.clipboard) return;
      navigator.clipboard.writeText(raw).then(function () {
        copy.textContent = 'Copied';
        setTimeout(function () { copy.textContent = 'Copy'; }, 1200);
      });
    });
    wrap.appendChild(tools);
    wrap.appendChild(pretty);
    wrap.appendChild(rawPre);
    return wrap;
  }

  // ---- Attributes drawer --------------------------------------------------------
  function attrsDrawer(card) {
    var src = card.group === 'text' ? card.ev : (card.call || card.result);
    var res = card.result;
    var sections = [
      ['meta', 'Metadata', [
        ['uuid', src.uuid], ['parent_uuid', src.parent_uuid],
        ['sidechain', src.is_sidechain == null ? null : String(src.is_sidechain)],
        ['message_id', src.message_id],
        ['tool_use_id', card.call ? card.call.tool_use_id : (res && res.tool_use_id)],
        ['duration', res && typeof res.duration_ms === 'number' ? M.fmtMs(res.duration_ms) : null]
      ]],
      ['tokens', 'Tokens', src.usage ? [
        ['input', src.usage.input], ['output', src.usage.output],
        ['cache_read', src.usage.cache_read], ['cache_creation', src.usage.cache_creation]
      ] : []],
      ['model', 'Model', [['model', src.model], ['stop_reason', src.stop_reason]]]
    ];
    var det = document.createElement('details');
    det.className = 'td-attrs';
    det.appendChild(el('summary', null, 'Attributes'));
    var any = false;
    sections.forEach(function (s) {
      var rows = s[2].filter(function (r) { return r[1] != null && r[1] !== ''; });
      if (!rows.length) return;
      any = true;
      det.appendChild(el('h4', s[0], s[1]));
      var dl = el('dl', 'td-fields');
      rows.forEach(function (r) {
        dl.appendChild(el('dt', null, r[0]));
        dl.appendChild(el('dd', null, String(r[1])));
      });
      det.appendChild(dl);
    });
    return any ? det : null;
  }

  // ---- Card ---------------------------------------------------------------------
  function note(text) {
    return el('p', 'td-note', text);
  }

  function section(body, label) {
    body.appendChild(el('div', 'td-section-label', label));
  }

  function renderCard(card) {
    // A card's identity is its FIRST event's index, so a merged card keeps
    // the call's #ev-N and the result's index maps onto the same card.
    var idx = M.cardKey(card);
    var head = card.group === 'text' ? card.ev : (card.call || card.result);
    var errored = M.isError(card);

    var node = el('div', 'td-event');
    node.dataset.group = card.group;
    node.dataset.idx = idx;
    node.id = 'ev-' + idx;
    if (errored) node.classList.add('is-error');

    var tuid = (card.call && card.call.tool_use_id) || (card.result && card.result.tool_use_id);
    // Kept as the card's pairing key: several calls to the same tool in one
    // turn stay distinguishable by id, never by name.
    if (tuid) node.dataset.tuid = tuid;

    var headEl = el('div', 'td-event-head');
    function chip(cls, text) { headEl.appendChild(el('span', 'td-role-chip ' + cls, text)); }
    if (card.group === 'text') {
      // A turn always carries a role today; if one ever doesn't, say
      // "message" rather than assert a side it might not be on.
      chip(head.role || 'user', head.role || 'message');
      // Claude Code writes some user-role lines itself (slash-command
      // caveats); say so, so they never read as something the person typed.
      if (head.is_meta) chip('tool_use', 'injected');
    } else {
      // One card, so the chip says what HAPPENED rather than which JSONL
      // block this came from; a second chip carries the state worth scanning.
      chip('tool_use', 'tool');
      if (errored) chip('tool_result is-error', 'error');
      else if (card.call && !card.result) chip('tool_use', 'no result');
      else if (!card.call) chip('tool_result', 'orphan result');
      var name = (card.call && card.call.tool_name) || (card.result && card.result.tool_name) || tuid || '';
      headEl.appendChild(el('span', 'td-tool-name', name));
    }

    // Measured call->result duration, now that both live on one card.
    // Exported chat sessions stamp one time on the whole turn, so their delta
    // is 0 — omitted, never rendered as "0.0s", which would read as a
    // measurement rather than the absence of one.
    if (card.call && card.result) {
      var delta = new Date(card.result.ts).getTime() - new Date(card.call.ts).getTime();
      if (!isNaN(delta) && delta > 0) {
        var dur = el('span', 'td-duration', fmtCallDuration(delta));
        dur.title = 'Time between this call and its result';
        headEl.appendChild(dur);
      }
    }

    // The timestamp doubles as the card's permalink (#ev-N), so "look at
    // event 42 in this session" is a shareable URL.
    var ts = el('a', 'td-ts', fmtTime(head.ts) || '#');
    ts.href = '#ev-' + idx;
    ts.title = 'Link to this event';
    headEl.appendChild(ts);
    node.appendChild(headEl);

    var body = el('div', 'td-event-body');
    body.id = 'td-body-' + idx;
    if (card.group === 'text') {
      var text = head.text || '';
      body.appendChild(block(renderPretty(text, 'td-text'), text));
    } else {
      if (card.call) {
        section(body, 'Input');
        var rawInput = card.call.input == null ? '—' : JSON.stringify(card.call.input, null, 2);
        body.appendChild(block(renderInput(card.call.input), rawInput));
      } else {
        body.appendChild(note(
          'Call not in this transcript — the JSONL begins after it, or was truncated.'));
      }
      if (card.result) {
        section(body, card.result.is_error ? 'Tool output (error)' : 'Tool output');
        var out = card.result.text || '—';
        body.appendChild(block(renderPretty(out), out, card.result.is_error ? 'td-out-error' : null));
      } else {
        body.appendChild(note(
          'No result — the session ended before this call returned.'));
      }
    }

    var attrs = attrsDrawer(card);
    if (attrs) body.appendChild(attrs);

    var toggle = el('button', 'td-toggle', 'Expand');
    toggle.type = 'button';
    toggle.setAttribute('aria-expanded', 'false');
    toggle.setAttribute('aria-controls', 'td-body-' + idx);
    toggle.addEventListener('click', function () {
      node.classList.toggle('expanded');
      var expanded = node.classList.contains('expanded');
      toggle.textContent = expanded ? 'Collapse' : 'Expand';
      toggle.setAttribute('aria-expanded', expanded ? 'true' : 'false');
    });
    body.appendChild(toggle);
    node.appendChild(body);
    return node;
  }

  function registerCard(card) {
    var node = renderCard(card);
    // Register EVERY original event index this card now speaks for,
    // including that of a result merged into its call — otherwise a #ev-N
    // link shared before the merge would scroll to nothing.
    [card.idx, card.callIdx, card.resultIdx].forEach(function (i) {
      if (i != null) cardByIdx.set(i, node);
    });
    return node;
  }

  // ---- Waterfall ----------------------------------------------------------------
  function renderWaterfall(turn) {
    var wf = M.computeWaterfall(turn.cards);
    var box = el('div', 'td-wf');
    var axis = el('div', 'td-wf-axis');
    axis.appendChild(el('span', null, 'Span'));
    var ticks = el('div', 'td-wf-ticks');
    if (wf.mode === 'timed') {
      M.axisTicks(wf.totalMs).forEach(function (t) { ticks.appendChild(el('span', null, M.fmtMs(t))); });
    } else {
      // Chat exports stamp every event with one time; equal-width steps in
      // order, never zero-width bars posing as measurements.
      ticks.appendChild(el('span', 'td-wf-note', 'timing not recorded'));
    }
    axis.appendChild(ticks);
    box.appendChild(axis);
    var total = wf.totalMs || 1;
    wf.rows.forEach(function (r) {
      var row = el('button', 'td-wf-row');
      row.type = 'button';
      row.appendChild(el('span', 'td-wf-label', r.label));
      var track = el('span', 'td-wf-track');
      var bar = el('span', 'td-wf-bar ' + r.kind + (r.error ? ' is-error' : ''));
      bar.style.left = (100 * r.startMs / total) + '%';
      bar.style.width = (100 * r.durMs / total) + '%';
      if (wf.mode === 'timed') row.title = r.label + ' · ' + M.fmtMs(r.durMs);
      track.appendChild(bar);
      row.appendChild(track);
      row.addEventListener('click', function () {
        var target = cardByIdx.get(r.key);
        if (target) revealCard(target, r.error ? '--ds-accent-danger-line' : null);
      });
      box.appendChild(row);
    });
    return box;
  }

  // ---- Turn ---------------------------------------------------------------------
  function turnLabel(t) {
    return t.key === '_start' ? 'Session start' : 'Turn ' + t.index;
  }

  function renderTurn(turn, costByKey) {
    var sec = el('section', 'td-turn' + (turn.errorCount ? ' has-errors' : ''));
    sec.dataset.turnKey = turn.key;
    sec.id = 'turn-' + turn.index;
    var head = el('button', 'td-turn-head');
    head.type = 'button';
    head.setAttribute('aria-expanded', 'true');
    head.appendChild(el('span', 'td-turn-title', turnLabel(turn)));
    head.appendChild(el('p', 'td-turn-prompt', turn.prompt || ''));
    var chips = el('span', 'td-turn-chips');
    function chip(text, cls, title) {
      var c = el('span', 'td-chip' + (cls ? ' ' + cls : ''), text);
      if (title) c.title = title;
      chips.appendChild(c);
    }
    turn.models.forEach(function (m) { chip(m); });
    if (turn.usage) {
      chip(fmtTokens(turn.usage.input) + ' in / ' + fmtTokens(turn.usage.output) + ' out', null,
        'cache read ' + fmtTokens(turn.usage.cache_read) + ' · cache write ' + fmtTokens(turn.usage.cache_creation));
    }
    var cost = costByKey.get(turn.key);
    if (cost != null) chip(M.fmtUsd(cost), 'cost', 'Priced server-side from the model price table');
    if (turn.wallMs > 0) chip(M.fmtMs(turn.wallMs), null, 'Wall time from first to last event');
    if (turn.toolCount) chip(turn.toolCount + (turn.toolCount === 1 ? ' tool' : ' tools'));
    if (turn.errorCount) chip(turn.errorCount + (turn.errorCount === 1 ? ' error' : ' errors'), 'td-turn-errors');
    head.appendChild(chips);
    if (turn.reply) head.appendChild(el('p', 'td-turn-reply', turn.reply));
    head.addEventListener('click', function () {
      setTurnCollapsed(sec, !sec.classList.contains('is-collapsed'));
    });
    sec.appendChild(head);

    var body = el('div', 'td-turn-body');
    body.appendChild(renderWaterfall(turn));
    M.toolRuns(turn.cards).forEach(function (seg) {
      if (seg.type === 'card') { body.appendChild(registerCard(seg.card)); return; }
      var run = el('div', 'td-run');
      var pill = el('button', 'td-run-pill' + (seg.errors ? ' has-errors' : ''),
        seg.cards.length + (seg.cards.length === 1 ? ' tool call' : ' tool calls') +
        (seg.errors ? ' · ' + seg.errors + ' failed' : ''));
      pill.type = 'button';
      pill.addEventListener('click', function () { run.classList.add('is-open'); });
      run.appendChild(pill);
      seg.cards.forEach(function (c) { run.appendChild(registerCard(c)); });
      body.appendChild(run);
    });
    sec.appendChild(body);
    return sec;
  }

  function setTurnCollapsed(sec, collapsed) {
    sec.classList.toggle('is-collapsed', collapsed);
    sec.querySelector('.td-turn-head').setAttribute('aria-expanded', collapsed ? 'false' : 'true');
  }

  // ---- Hide tool calls ------------------------------------------------------------
  // `?tools=hidden` carries the toggle in the QUERY STRING — `#ev-N`
  // permalinks own the hash — so one link carries both. Legacy links from the
  // retired three-state filter keep working: `?view=conversation` meant "no
  // tools", anything else meant "show them".
  function toolsHiddenFromUrl() {
    var p = new URLSearchParams(location.search);
    if (p.get('tools') === 'hidden') return true;
    return p.get('view') === 'conversation';
  }

  function setToolsHidden(hidden, opts) {
    eventsRoot.dataset.tools = hidden ? 'hidden' : 'shown';
    hideTools.checked = hidden;
    if (!hidden) {
      eventsRoot.querySelectorAll('.td-run.is-open').forEach(function (r) { r.classList.remove('is-open'); });
    }
    if (opts && opts.silent) return;
    // replaceState, not pushState: flipping a toggle is not a navigation, and
    // stacking history entries would make Back mean "undo one click".
    var url = new URL(location.href);
    url.searchParams.delete('view');
    if (hidden) url.searchParams.set('tools', 'hidden');
    else url.searchParams.delete('tools');
    history.replaceState(null, '', url.toString());
  }

  // Does the current state hide this card? A closed run while tool calls are
  // hidden, or a collapsed turn — the same questions the stylesheet asks.
  function isHidden(node) {
    var run = node.closest('.td-run');
    var turn = node.closest('.td-turn');
    return !!((run && eventsRoot.dataset.tools === 'hidden' && !run.classList.contains('is-open')) ||
              (turn && turn.classList.contains('is-collapsed')));
  }

  function flashCard(node, tokenName) {
    node.scrollIntoView({ behavior: 'smooth', block: 'center' });
    // Element.animate() keyframes don't resolve CSS custom properties the
    // way inline styles do — resolve the token to its computed color first.
    var line = getComputedStyle(node).getPropertyValue(tokenName || '--ds-primary').trim();
    node.animate(
      [{ outline: '3px solid ' + line }, { outline: '3px solid transparent' }],
      { duration: 1500 }
    );
  }

  // Navigating to a card the current state hides must never scroll to
  // nothing: open its turn and its run first, then flash.
  function revealCard(node, tokenName) {
    if (isHidden(node)) {
      var turn = node.closest('.td-turn');
      if (turn) setTurnCollapsed(turn, false);
      var run = node.closest('.td-run');
      if (run) run.classList.add('is-open');
    }
    flashCard(node, tokenName);
  }

  hideTools.addEventListener('change', function () { setToolsHidden(hideTools.checked); });
  document.getElementById('td-collapse-all').addEventListener('click', function () {
    eventsRoot.querySelectorAll('.td-turn').forEach(function (s) { setTurnCollapsed(s, true); });
  });
  document.getElementById('td-expand-all').addEventListener('click', function () {
    eventsRoot.querySelectorAll('.td-turn').forEach(function (s) { setTurnCollapsed(s, false); });
  });

  // ---- Load ---------------------------------------------------------------------
  fetch('/api/admin/sessions/' + encodeURIComponent(username) + '/' +
        encodeURIComponent(sessionFile) + '/transcript', { credentials: 'same-origin' })
    .then(function (r) { return r.json().then(function (body) { return { ok: r.ok, status: r.status, body: body }; }); })
    .then(function (res) {
      loading.remove();
      if (!res.ok) {
        // A non-2xx (typically 404) must never render as "an empty
        // transcript" -- that read as "the session has nothing" when it
        // actually meant "not exported yet" or "no such session", and an
        // operator investigating a live incident couldn't tell the two
        // apart. `detail` is either a plain string (legacy path-safety
        // errors) or our structured {error, hint} body (chat-session
        // freshness -- app/api/admin_sessions.py::transcript).
        var notFoundDetail = res.body && res.body.detail;
        if (res.status === 404 && (!(notFoundDetail && notFoundDetail.hint) || notFoundDetail.error === 'session_not_found')) {
          document.getElementById('td-not-found').hidden = false;
          document.getElementById('td-download').style.display = 'none';
          eventsRoot.style.display = 'none';
          return;
        }
        var detail = res.body && res.body.detail;
        var message = (detail && typeof detail === 'object' && detail.hint)
          || (typeof detail === 'string' ? detail : null)
          || ('Failed to load transcript (HTTP ' + res.status + ')');
        eventsRoot.appendChild(el('div', 'obs-empty', message));
        return;
      }
      var d = res.body;
      renderMeta(d.summary, d.tokens, d.counts);
      renderSessionChips(d.session_meta);
      // The endpoint brings a chat export current before serving it, but it
      // cannot always confirm that it managed to -- a session store that
      // didn't answer leaves a real file on disk whose currency is unknown.
      // We still show that file (during an incident it is often the only
      // evidence there is), so the one thing we must not do is let it read
      // as the whole conversation.
      var fresh = d.freshness;
      if (fresh && fresh.verified === false) {
        var warn = el('div', 'td-unverified');
        warn.id = 'td-unverified';
        warn.appendChild(el('span', null, '⚠')).setAttribute('aria-hidden', 'true');
        var msg = el('span');
        msg.appendChild(el('b', null, 'Possibly incomplete.'));
        msg.appendChild(document.createTextNode(' ' + (fresh.hint || 'This transcript could not be confirmed current.')));
        warn.appendChild(msg);
        eventsRoot.appendChild(warn);
      }
      var events = d.events || [];
      var turns = M.buildTurns(M.buildCards(events));
      // A Map, not a plain object: turn keys are file-derived uuids, and a
      // uuid like `constructor` would resolve to an inherited property.
      var costByKey = new Map();
      (d.turn_costs || []).forEach(function (c) { costByKey.set(c.turn_key, c.cost_usd); });
      turns.forEach(function (t) { eventsRoot.appendChild(renderTurn(t, costByKey)); });
      renderTimeline(turns);
      if (turns.length) controls.hidden = false;
      // Honour the toggle carried in on the URL. Silent: reflecting the
      // state we were just handed back into the address bar is a no-op.
      setToolsHidden(toolsHiddenFromUrl(), { silent: true });
      // Deep link: /admin/sessions/…#ev-12 scrolls to (and flashes) that
      // card once the transcript has rendered — and again on every in-page
      // permalink click. Resolved through cardByIdx rather than by element
      // id, so an index whose card was merged away still lands somewhere.
      var followHash = function () {
        var m = /^#ev-(\d+)$/.exec(location.hash);
        if (!m) return;
        var target = cardByIdx.get(Number(m[1]));
        if (target) revealCard(target);
      };
      followHash();
      window.addEventListener('hashchange', followHash);
      // Count error CARDS, not error events, so the button's number is
      // exactly what it will cycle through.
      var errorCount = eventsRoot.querySelectorAll('.td-event.is-error').length;
      if (errorCount > 0) {
        nextErrBtn.hidden = false;
        nextErrBtn.textContent = '↡ Next error (' + errorCount + ')';
        var cursor = -1;
        nextErrBtn.addEventListener('click', function () {
          var errs = Array.prototype.slice.call(eventsRoot.querySelectorAll('.td-event.is-error'));
          if (!errs.length) return;
          cursor = (cursor + 1) % errs.length;
          // A failed call may sit in a collapsed turn or a hidden tool run;
          // revealCard opens both rather than scrolling to nothing.
          revealCard(errs[cursor], '--ds-accent-danger-line');
        });
      }
      if (!events.length) {
        // Append, never replace: an unverified export that is ALSO empty is
        // the case where the warning matters most ("nothing here" vs "we
        // could not check whether anything is here").
        eventsRoot.appendChild(el('div', 'obs-empty',
          'No conversational events in this JSONL (only system / summary turns).'));
      }
    })
    .catch(function (e) {
      // `loading` is already detached once rendering started, so a throw
      // there must land in the page, never in a node nobody can see.
      if (loading.isConnected) loading.remove();
      eventsRoot.appendChild(el('div', 'obs-empty', 'Failed to render transcript: ' + e.message));
    });
})();
