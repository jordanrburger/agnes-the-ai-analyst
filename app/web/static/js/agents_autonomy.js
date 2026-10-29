/* =====================================================================
 * agents_autonomy.js — the /agents builder's "runs on its own" sections.
 *
 * §H of docs/superpowers/specs/2026-09-23-autonomous-coding-agents-design.md.
 * Five owner-only configuration sections the builder composes after its own
 * Schedules section:
 *
 *   Triggers             /api/v1/agents/{slug}/triggers*          (§C)
 *   Unattended approvals /api/v1/agents/{id}/tool-approvals       (§B)
 *   Credentials          /api/v1/agents/{id}/credentials*         (§A)
 *   Execution            /api/v1/agents/{id}/execution-profile    (§E)
 *   Runs                 /api/v1/agents/{slug}/runs*              (§G)
 *
 * Why a separate file: agents.html's inline builder is already ~2 800 lines,
 * and these five panels share nothing with the rest of it except the section
 * chrome (BuilderShell.section) and the escaper (BuilderShell.esc).
 *
 * CONTRACT WITH THE HOST PAGE
 * ---------------------------
 *   AgentAutonomy.KEYS             section keys, in render order
 *   AgentAutonomy.open(agent, o)   reset state for a newly opened agent and
 *                                  load every panel; `o.isCollapsed(key)`
 *                                  answers the host's collapsed state
 *   AgentAutonomy.close()          drop state (builder closed)
 *   AgentAutonomy.sectionsHtml(a, firstNo)
 *                                  the five sections, numbered from firstNo;
 *                                  '' for an agent the caller does not own
 *   AgentAutonomy.appliesTo(a)     whether the sections render for `a`
 *
 * Every panel re-renders ONLY its own body (`[data-aa-body=<key>]`) and its
 * header summary, so typing in one form is never interrupted by a load or a
 * toggle elsewhere; form values live in module state, so a full host
 * re-render (renderBuilder) restores them.
 *
 * SECRETS
 * -------
 * Credential values and trigger secrets pass through this file exactly once:
 * a credential value is PUT and dropped from state on success (it is never
 * readable back); a trigger secret is shown once after create/rotate and
 * dropped on "Done" or when another agent is opened. Nothing here writes
 * either to the console, storage or the URL.
 * ===================================================================== */

(function (window, document) {
  'use strict';

  var KEYS = ['triggers', 'approvals', 'credentials', 'execution', 'runs'];
  var esc = function (s) { return window.BuilderShell.esc(s); };

  /* ── State ── */
  var S = null;          // per-open-agent state; null while no builder is open
  var gen = 0;           // generation token: a response for an older open is dropped
  var hostCollapsed = function () { return true; };
  var CONFIG = readConfig();

  function readConfig() {
    var el = document.getElementById('ag-autonomy-config');
    if (!el) return {};
    try { return JSON.parse(el.textContent || '{}') || {}; } catch (e) { return {}; }
  }

  function blankTrigForm() {
    return { name: '', verifier: 'agnes', secret: '', prompt: '', events: [], eventsDraft: '', when: '',
             rate: '60', enabled: true, busy: false, err: '' };
  }
  function blankCredForm() {
    return { kind: 'git', source: '', value: '', repos: [], reposDraft: '', busy: false, err: '' };
  }

  function freshState(a) {
    return {
      agent: a,
      sources: null,     // [{id, name}] MCP sources the owner can reach (null = loading)
      toolSource: {},    // passthrough tool_id -> source_id
      trig: { rows: null, err: null, form: blankTrigForm(), revealed: null, deliveries: {}, open: {} },
      appr: { data: null, err: null, working: null, busy: false, msg: '', query: '', openAreas: {}, pageByArea: {} },
      cred: { rows: null, err: null, form: blankCredForm(), replace: null },
      exec: { data: null, err: null, form: null, busy: false, msg: '', runtime: a.runtime === 'tools' ? 'tools' : 'sandbox' },
      runs: { rows: null, err: null, hasMore: false, cursor: null, loadingMore: false, moreErr: null, epoch: 0, detail: {}, cancel: {} }
    };
  }

  /* ── Fetch + errors ──
     Every error body in this surface is one of three shapes:
       {detail: {code, message|hint}}   route-level refusals
       {detail: {kind: "agent_profiles_disabled"}}  the instance toggle
       {error: "requires_postgres_backend", ...}    typed 501 on DuckDB  */
  function ApiError(status, body) {
    var d = (body && body.detail) || {};
    this.status = status;
    this.code = (typeof d === 'object' && (d.code || d.kind)) || (body && body.error) || '';
    this.message = (typeof d === 'object' && (d.message || d.hint)) || (typeof d === 'string' ? d : '') || '';
    this.detail = typeof d === 'object' ? d : {};
  }

  function api(url, opts) {
    opts = opts || {};
    var init = { method: opts.method || 'GET', credentials: 'same-origin', headers: {} };
    if (opts.body !== undefined) {
      init.headers['Content-Type'] = 'application/json';
      init.body = JSON.stringify(opts.body);
    }
    return fetch(url, init).then(function (r) {
      if (r.status === 204) return null;
      return r.json().catch(function () { return null; }).then(function (body) {
        if (!r.ok) throw new ApiError(r.status, body);
        return body;
      });
    });
  }

  /* A load failure, classified once so every panel words it the same. */
  function loadErr(e) {
    if (!(e instanceof ApiError)) return 'error';
    if (e.status === 501 || e.code === 'requires_postgres_backend') return 'pg';
    if (e.code === 'agent_profiles_disabled') return 'disabled';
    if (e.code === 'chat_access_denied') return 'chat';
    return 'error';
  }

  function loadErrHtml(kind, what) {
    if (kind === 'pg') {
      return '<div class="ag-note" data-aa-pg>This section needs the Postgres app-state backend. ' +
        'This instance still runs the DuckDB one, so it is unavailable here — an admin can migrate it.</div>';
    }
    if (kind === 'disabled') {
      return '<div class="ag-note">' + esc(what) + ' is turned off on this instance (agents are disabled) — ask an admin to enable them.</div>';
    }
    if (kind === 'chat') {
      return '<div class="ag-note">Run history needs web chat access, and none of your groups has it — ask an admin.</div>';
    }
    return '<div class="ag-note ag-note--err">Could not load ' + esc(what.toLowerCase()) + ' right now — try reloading the page.</div>';
  }

  function loadErrSummary(kind) {
    if (kind === 'pg') return 'Needs Postgres';
    if (kind === 'disabled') return 'Off for this instance';
    if (kind === 'chat') return 'No chat access';
    return '';
  }

  var MESSAGES = {
    // credentials
    mcp_source_not_found: 'That MCP source no longer exists — reload the page.',
    oauth_source_not_supported: 'This MCP source signs in per user with OAuth; an agent credential cannot stand in for it.',
    source_auth_method_not_supported: 'This MCP source does not authenticate with a bearer or basic credential, so there is nothing to store.',
    source_not_in_agent_scope: 'This agent does not use that connection yet — add it under Capabilities first.',
    unknown_git_host: 'That git host is not supported.',
    value_required: 'Paste the credential value.',
    value_too_long: 'That value is too long for a credential (16 KiB at most).',
    vault_key_not_configured: 'The server has no vault key (AGNES_VAULT_KEY), so it cannot store secrets — ask an admin.',
    vault_key_invalid: 'The server’s vault key (AGNES_VAULT_KEY) is not valid — ask an admin.',
    credential_not_found: 'That credential was already removed.',
    // triggers
    invalid_name: 'Name must be a single label — letters, digits, dashes or underscores, max 64 characters.',
    invalid_verifier: 'Pick a verifier: agnes, github or linear.',
    invalid_prompt_template: 'The prompt template does not parse',
    invalid_event_filter: 'An event filter entry is not valid',
    invalid_payload_filter: 'A payload condition is not valid',
    invalid_rate_limit: 'Rate limit must be a whole number from 1 to 10000 per hour.',
    secret_not_allowed: 'A secret can be supplied only for the github and linear verifiers — Agnes generates the agnes one.',
    invalid_secret: 'A supplied secret must be 16–512 characters.',
    trigger_limit: 'This agent already has the maximum of 20 triggers — delete one first.',
    trigger_name_taken: 'This agent already has a trigger with that name — pick another.',
    trigger_not_found: 'That trigger no longer exists — reload the page.',
    agent_not_found: 'This agent no longer exists on the server — reload the page.',
    tools_runtime_unavailable: 'Tools only is off on this instance, so this agent keeps running in a sandbox.',
    // everyone
    not_available_to_agent_session: 'This can only be changed from an interactive login.'
  };

  var WITH_DETAIL = { invalid_prompt_template: 1, invalid_event_filter: 1, invalid_payload_filter: 1 };

  function errMsg(e, fallback) {
    if (e instanceof ApiError) {
      if (e.status === 501 || e.code === 'requires_postgres_backend') {
        return 'This needs the Postgres app-state backend, which this instance does not run.';
      }
      var mapped = MESSAGES[e.code];
      // Validation codes whose server message carries the specifics (which
      // line of the template, which entry) keep that message after ours.
      if (mapped && e.message && WITH_DETAIL[e.code]) return mapped + ': ' + e.message;
      if (mapped) return mapped;
      if (e.message) return e.message;
    }
    return fallback;
  }

  function toast(kind, msg) {
    if (window.appToast) window.appToast({ kind: kind, msg: msg });
  }

  /* ── Formatting ── */
  function fmtTs(v) {
    if (!v) return '';
    return String(v).replace('T', ' ').slice(0, 16) + ' UTC';
  }
  function fmtDuration(ms) {
    if (ms == null) return '';
    var s = Math.round(ms / 1000);
    if (s < 60) return s + 's';
    var m = Math.floor(s / 60);
    if (m < 60) return m + 'm ' + (s % 60) + 's';
    return Math.floor(m / 60) + 'h ' + (m % 60) + 'm';
  }
  function fmtCost(v) {
    if (v == null) return '';
    var n = Number(v);
    if (!isFinite(n)) return '';
    return '$' + (n < 0.01 && n > 0 ? n.toFixed(4) : n.toFixed(2));
  }
  function isHttpUrl(u) { return typeof u === 'string' && /^https?:\/\//i.test(u); }

  function slugUrl(a, tail) { return '/api/v1/agents/' + encodeURIComponent(a.slug) + tail; }
  function idUrl(a, tail) { return '/api/v1/agents/' + encodeURIComponent(a.id) + tail; }

  /* ── Chip lists — allowed repos, event filter, egress hosts ──
     One editor: the values live in an array on a form object; `field` names
     it (`<panel>.<prop>`) so the delegated handlers can find it. */
  function chipTarget(field) {
    if (!S) return null;
    var parts = field.split('.');
    var holder = parts[0] === 'trig' ? S.trig.form
      : parts[0] === 'cred' ? S.cred.form
      : parts[0] === 'credrep' ? S.cred.replace
      : parts[0] === 'exec' ? S.exec.form : null;
    if (!holder) return null;
    return { holder: holder, prop: parts[1], draft: parts[1] + 'Draft' };
  }
  function chipEditor(field, values, draft, placeholder) {
    return '<div class="aa-chipset">' +
      (values || []).map(function (v, i) {
        return '<span class="aa-chip">' + esc(v) +
          '<button type="button" class="aa-chip-x" data-aa-chip-rm="' + esc(field) + '" data-aa-idx="' + i +
          '" aria-label="Remove ' + esc(v) + '">×</button></span>';
      }).join('') +
      '<input type="text" class="aa-chip-in" data-aa-chip-in="' + esc(field) + '" value="' + esc(draft || '') +
        '" placeholder="' + esc(placeholder) + '" autocomplete="off">' +
      '<button type="button" class="cc-btn aa-sm" data-aa-chip-add="' + esc(field) + '">Add</button>' +
    '</div>';
  }
  function addChip(field) {
    var t = chipTarget(field);
    if (!t) return;
    var raw = String(t.holder[t.draft] || '');
    var list = t.holder[t.prop] || (t.holder[t.prop] = []);
    raw.split(/[\s,]+/).forEach(function (v) {
      v = v.trim();
      if (v && list.indexOf(v) < 0) list.push(v);
    });
    t.holder[t.draft] = '';
    refresh(field.split('.')[0] === 'credrep' ? 'credentials' : panelOf(field));
    var input = document.querySelector('[data-aa-chip-in="' + field + '"]');
    if (input) input.focus();
  }
  function panelOf(field) {
    var p = field.split('.')[0];
    return p === 'trig' ? 'triggers' : p === 'cred' || p === 'credrep' ? 'credentials' : 'execution';
  }

  /* ── Copy to clipboard, with the select-and-execCommand fallback for a
     page served over plain http (no async clipboard there). ── */
  function copyText(text, inputId) {
    function fallback() {
      var el = inputId ? document.getElementById(inputId) : null;
      var tmp = null;
      if (!el) {
        tmp = document.createElement('textarea');
        tmp.value = text;
        tmp.setAttribute('readonly', '');
        tmp.className = 'aa-offscreen';
        document.body.appendChild(tmp);
        el = tmp;
      }
      el.focus(); el.select();
      var ok = false;
      try { ok = document.execCommand('copy'); } catch (e) { ok = false; }
      if (tmp) document.body.removeChild(tmp);
      toast(ok ? 'success' : 'info', ok ? 'Copied' : 'Selected — press Ctrl+C (⌘C) to copy');
    }
    if (navigator.clipboard && window.isSecureContext) {
      navigator.clipboard.writeText(text).then(function () { toast('success', 'Copied'); }, fallback);
    } else {
      fallback();
    }
  }

  function confirmDanger(opts) {
    if (typeof window.confirmModal === 'function') {
      return window.confirmModal({
        title: opts.title, message: opts.message,
        confirmText: opts.confirmText, cancelText: 'Cancel', danger: true
      });
    }
    return Promise.resolve(false);
  }

  /* =================================================================== */
  /* Loading                                                              */
  /* =================================================================== */

  function appliesTo(a) {
    if (!a || !a.id || !a.slug) return false;
    var card = a.card || {};
    return !(card.ownership && card.ownership.kind === 'shared');
  }

  function open(a, o) {
    gen += 1;
    if (o && typeof o.isCollapsed === 'function') hostCollapsed = o.isCollapsed;
    S = appliesTo(a) ? freshState(a) : null;
    if (!S) return Promise.resolve();
    // `&tool=` (the Schedules tab's "Allow the tool it needed"): the tool a run
    // had refused, which the approvals list opens on once it has loaded.
    if (o && o.focusTool) S.appr.focusTool = String(o.focusTool);
    var g = gen;
    return Promise.all([
      loadSources(g), loadTriggers(g), loadApprovals(g), loadCredentials(g), loadExecution(g), loadRuns(g)
    ]);
  }
  function close() { gen += 1; S = null; }
  function live(g) { return S && g === gen; }

  function loadSources(g) {
    return api('/api/mcp/passthrough/tools').then(function (tools) {
      if (!live(g)) return;
      var seen = {}, out = [], map = {};
      (tools || []).forEach(function (t) {
        map[t.tool_id] = t.source_id;
        if (!seen[t.source_id]) { seen[t.source_id] = 1; out.push({ id: t.source_id, name: t.source_name || t.source_id }); }
      });
      out.sort(function (x, y) { return String(x.name).localeCompare(String(y.name)); });
      S.sources = out; S.toolSource = map;
      refresh('approvals');
    }).catch(function () {
      if (!live(g)) return;
      S.sources = [];
    });
  }

  function loadTriggers(g) {
    return api(slugUrl(S.agent, '/triggers')).then(function (d) {
      if (!live(g)) return;
      S.trig.rows = (d && d.data) || [];
      refresh('triggers');
    }).catch(function (e) {
      if (!live(g)) return;
      S.trig.err = loadErr(e); refresh('triggers');
    });
  }

  function loadApprovals(g) {
    var seq = S.apprSeq = (S.apprSeq || 0) + 1;
    return api(idUrl(S.agent, '/tool-approvals')).then(function (d) {
      if (!live(g) || S.apprSeq !== seq) return;
      var prev = S.appr.data;
      var dirty = prev && S.appr.working &&
        JSON.stringify(S.appr.working.slice().sort()) !== JSON.stringify((prev.approvals || []).slice().sort());
      S.appr.data = d || { approvals: [], available: [] };
      if (!dirty) S.appr.working = (S.appr.data.approvals || []).slice();
      var focused = applyFocusTool();
      refresh('approvals');
      if (focused) revealFocusedTool();
    }).catch(function (e) {
      if (!live(g) || S.apprSeq !== seq) return;
      S.appr.err = loadErr(e); refresh('approvals');
    });
  }

  function loadCredentials(g) {
    return api(idUrl(S.agent, '/credentials')).then(function (d) {
      if (!live(g)) return;
      S.cred.rows = (d && d.data) || [];
      refresh('credentials');
    }).catch(function (e) {
      if (!live(g)) return;
      S.cred.err = loadErr(e); refresh('credentials');
    });
  }

  function execFormFrom(profile, runtime) {
    var p = profile || {};
    var n = function (v) { return v == null ? '' : String(v); };
    return {
      runtime: runtime,
      template: p.sandbox_template || '',
      hosts: (p.egress_allow || []).slice(), hostsDraft: '',
      maxTurns: n(p.max_turns), toolTimeout: n(p.tool_timeout_s), budget: n(p.run_budget_usd),
      runMinutes: n(p.max_run_minutes)
    };
  }

  function loadExecution(g) {
    return api(idUrl(S.agent, '/execution-profile')).then(function (d) {
      if (!live(g)) return;
      S.exec.data = d;
      S.exec.form = execFormFrom(d && d.profile, S.exec.runtime);
      refresh('execution');
    }).catch(function (e) {
      if (!live(g)) return;
      S.exec.err = loadErr(e); refresh('execution');
    });
  }

  var RUNS_PAGE = 20;
  function loadRuns(g, more) {
    var url = '/runs?limit=' + RUNS_PAGE;
    if (more && S.runs.cursor) url += '&cursor=' + encodeURIComponent(S.runs.cursor);
    /* A first-page load (initial or Refresh) starts a new epoch, so a
       still-pending older-page response from the previous list is dropped
       instead of appending stale rows or restoring an old cursor. */
    if (!more) { S.runs.epoch += 1; S.runs.loadingMore = false; }
    var epoch = S.runs.epoch;
    if (more) { S.runs.loadingMore = true; refresh('runs'); }
    return api(slugUrl(S.agent, url)).then(function (d) {
      if (!live(g) || epoch !== S.runs.epoch) return;
      var rows = (d && d.data) || [];
      S.runs.rows = more && S.runs.rows ? S.runs.rows.concat(rows) : rows;
      S.runs.hasMore = !!(d && d.has_more);
      S.runs.cursor = (d && d.next_cursor) || null;
      S.runs.loadingMore = false;
      S.runs.moreErr = null;
      S.runs.err = null;
      refresh('runs');
    }).catch(function (e) {
      if (!live(g) || epoch !== S.runs.epoch) return;
      S.runs.loadingMore = false;
      /* An older page failing keeps the rows already shown and offers the
         same button again; only a first-page failure replaces the panel. */
      if (more) S.runs.moreErr = 'Could not load older runs. Try again.';
      else S.runs.err = loadErr(e);
      refresh('runs');
    });
  }


  /* =================================================================== */
  /* Rendering                                                            */
  /* =================================================================== */

  var DEFS = {
    triggers: { title: 'Triggers', note: 'when something happens',
      sub: 'Signed webhooks from another system — GitHub, Linear, a script — that start one unattended run each. Changes here apply right away.' },
    approvals: { title: 'Unattended approvals', note: 'what it may do alone',
      sub: 'A run nobody is watching cannot answer an approval card, so it is denied. Pre-approve the tools it may use without asking.' },
    credentials: { title: 'Git access', note: 'which repositories it may clone and push',
      sub: 'A GitHub token the agent clones and pushes with, limited to the repositories you list. Without one it has no git access at all. A token is stored the moment you add it.' },
    execution: { title: 'Execution', note: CONFIG.tools_runtime ? 'where its runs execute and how they are bounded' : 'how its runs are bounded',
      sub: (CONFIG.tools_runtime ? 'Runtime, sandbox' : 'Sandbox') + ' image, extra network egress and per-run limits — always inside the bounds your admin sets.' },
    runs: { title: 'Runs', note: 'what it did',
      sub: 'Every run of this agent, whatever started it — newest first.' }
  };

  function sectionsHtml(a, firstNo, extra) {
    if (!S || !appliesTo(a) || S.agent.id !== a.id) return '';
    S.agent = a;   // the host may have refreshed the row (slug after a rename)
    var no = firstNo;
    return KEYS.map(function (key) {
      var d = DEFS[key];
      var html = window.BuilderShell.section({
        key: key, no: no, title: d.title, note: d.note, sub: d.sub,
        summary: summaryOf(key),
        body: '<div data-aa-body="' + key + '">' + bodyOf(key) + '</div>',
        collapsed: !!hostCollapsed(key)
      });
      no += 1;
      if (extra && extra.after === key) {
        var more = extra.render(no);
        if (more) { html += more; no += 1; }
      }
      return html;
    }).join('');
  }

  function bodyOf(key) {
    if (!S) return '';
    if (key === 'triggers') return triggersBody();
    if (key === 'approvals') return approvalsBody();
    if (key === 'credentials') return credentialsBody();
    if (key === 'execution') return executionBody();
    return runsBody();
  }

  function summaryOf(key) {
    if (!S) return '';
    var p = { triggers: S.trig, approvals: S.appr, credentials: S.cred, execution: S.exec, runs: S.runs }[key];
    if (p.err) return loadErrSummary(p.err);
    if (key === 'triggers') {
      if (S.trig.rows === null) return '…';
      if (!S.trig.rows.length) return 'None yet';
      var on = S.trig.rows.filter(function (t) { return t.enabled; }).length;
      return on + ' of ' + S.trig.rows.length + ' on';
    }
    if (key === 'approvals') {
      if (!S.appr.data) return '…';
      var n = (S.appr.working || []).length;
      var label = n ? n + ' approved' : 'Always asks';
      return approvalsPending() ? label + ' · not saved' : label;
    }
    if (key === 'credentials') {
      if (S.cred.rows === null) return '…';
      var held = S.cred.rows.filter(function (r) { return r.kind === 'git'; }).length;
      return held ? held + ' held' : 'None';
    }
    if (key === 'execution') {
      if (!S.exec.data) return '…';
      var shown = CONFIG.tools_runtime && S.exec.runtime === 'tools'
        ? 'Tools only'
        : S.exec.data.profile ? 'Customized' : 'Defaults';
      return execPending() ? shown + ' · not saved' : shown;
    }
    if (S.runs.rows === null) return '…';
    if (!S.runs.rows.length) return 'None yet';
    // The same rule as the rows' "needs you" mark and Dismiss (`asks_owner`),
    // so the collapsed count can never promise rows the list does not mark.
    var att = S.runs.rows.filter(function (r) { return r.asks_owner; }).length;
    return att ? att + ' need' + (att === 1 ? 's' : '') + ' you' : S.runs.rows.length + (S.runs.hasMore ? '+' : '') + ' recent';
  }

  /* A re-render replaces the panel's markup wholesale, which drops keyboard
     focus to <body>: a keyboard user who pressed Enter on a group summary, an
     approval toggle or "+ Add to scope" was thrown back to the top of the
     page, and a second Space did nothing. So `refresh` remembers the focused
     control by its own first `data-aa-*` attribute — plus the nearest
     `[data-aa-ctx]` container, because an approval key renders twice (its
     group row and the Approved block) — and focuses its replacement. A
     control that comes back disabled (a scope edit shows "Saving…") cannot
     take focus, so the memo is parked and retried on the panel's next
     re-render, as long as focus has not gone anywhere else meanwhile. */
  function focusMemo(body) {
    var el = document.activeElement;
    if (!el || el === body || !el.attributes || typeof body.contains !== 'function' || !body.contains(el)) return null;
    for (var i = 0; i < el.attributes.length; i++) {
      var a = el.attributes[i];
      if (a.name.indexOf('data-aa-') === 0) {
        var ctx = el.closest ? el.closest('[data-aa-ctx]') : null;
        return { name: a.name, value: a.value, ctx: ctx ? ctx.getAttribute('data-aa-ctx') : null };
      }
    }
    return null;
  }
  function focusRestore(body, m) {
    var find = function (root, name, value) {
      var all = root.querySelectorAll('[' + name + ']');
      for (var i = 0; i < all.length; i++) { if (all[i].getAttribute(name) === value) return all[i]; }
      return null;
    };
    var scope = m.ctx ? find(body, 'data-aa-ctx', m.ctx) : null;
    var el = (scope && find(scope, m.name, m.value)) || find(body, m.name, m.value);
    if (!el || typeof el.focus !== 'function') return 'gone';
    if (el.disabled) return 'disabled';
    el.focus();
    return 'ok';
  }

  function refresh(key) {
    if (!S) return;
    var body = document.querySelector('[data-aa-body="' + key + '"]');
    if (body) {
      var pending = S.focusPending || (S.focusPending = {});
      var idle = !document.activeElement || document.activeElement === document.body;
      var memo = focusMemo(body) || (idle ? pending[key] : null);
      body.innerHTML = bodyOf(key);
      delete pending[key];
      if (memo && typeof body.querySelectorAll === 'function' && focusRestore(body, memo) === 'disabled') pending[key] = memo;
    }
    var sum = document.querySelector('[data-sec="' + key + '"] .ag-sec-sum');
    if (sum) sum.textContent = summaryOf(key);
  }

  var MARK_TONE = { ok: 'ready', bad: 'failed', warn: 'needs-you', info: 'running', muted: 'stopped', pending: 'draft' };

  function sentence(text) {
    var word = String(text || '').replace(/_/g, ' ').trim();
    return word.charAt(0).toUpperCase() + word.slice(1);
  }

  function statusMark(tone, word, title) {
    if (typeof window !== 'undefined' && window.runStatus) {
      return window.runStatus.mark(tone, word, { klass: 'ag-sch-status', title: title });
    }
    return '<span class="ag-sch-status"' + (title ? ' title="' + esc(title) + '"' : '') + '>' + esc(word) + '</span>';
  }

  function statusChip(text, tone, title) {
    return statusMark(MARK_TONE[tone] || 'stopped', sentence(text), title);
  }

  function runMark(r) {
    var o = (typeof window !== 'undefined' && window.runStatus)
      ? window.runStatus.outcome(r.status, r.report_kind)
      : { tone: 'stopped', label: String(r.status || '') };
    return statusMark(o.tone, o.label);
  }

  /* ── Triggers ── */
  var DELIVERY_TONE = { accepted: 'ok', ignored: 'muted', rate_limited: 'warn', render_failed: 'bad', failed: 'bad', duplicate: 'muted' };

  function triggersBody() {
    var t = S.trig;
    if (t.err) return loadErrHtml(t.err, 'Triggers');
    if (t.rows === null) return '<p class="ag-row-desc aa-loading">Loading triggers…</p>';
    var flagOff = CONFIG.inbound_triggers_enabled === false
      ? '<div class="ag-note ag-note--warn" data-aa-inbound-off>Inbound triggers are off on this instance: every fire URL answers ' +
        '<code>404</code> until an admin sets <code>agents.inbound_triggers.enabled</code>. You can still create and edit triggers ahead of time.</div>'
      : '';
    return flagOff + revealedHtml() +
      '<div class="ag-rows">' + (t.rows.length ? t.rows.map(triggerRow).join('')
        : '<p class="ag-emptyrows">No triggers yet — add one below to let another system start this agent.</p>') + '</div>' +
      triggerFormHtml() +
      '<div class="ag-note">Each delivery runs as <strong>you</strong>, like a scheduled run. The sender never gets the answer back — only a run id; you read the result under Runs.</div>';
  }

  function revealedHtml() {
    var r = S.trig.revealed;
    if (!r) return '';
    return '<div class="aa-reveal" role="status">' +
      '<p class="aa-reveal-h">Signing secret for <strong>' + esc(r.name) + '</strong> — shown once</p>' +
      '<p class="aa-reveal-b">Store it in the sender now. Agnes keeps it encrypted and will not show it again; rotate the secret if it is lost.</p>' +
      '<div class="aa-copyrow"><input type="text" readonly id="aa-secret-val" class="aa-mono" value="' + esc(r.secret) + '" aria-label="Signing secret">' +
        '<button type="button" class="cc-btn aa-sm" data-aa-copy-secret>Copy secret</button></div>' +
      '<div class="aa-copyrow"><input type="text" readonly id="aa-reveal-url" class="aa-mono" value="' + esc(r.fire_url) + '" aria-label="Fire URL">' +
        '<button type="button" class="cc-btn aa-sm" data-aa-copy-url="' + esc(r.fire_url) + '">Copy URL</button></div>' +
      '<button type="button" class="cc-btn cc-btn--primary aa-sm" data-aa-reveal-done>I have stored it</button>' +
    '</div>';
  }

  function conditionText(c) {
    if (!('value' in c)) return c.path + ' ' + c.op;
    var v = c.value, text;
    if (typeof v === 'string') {
      try { JSON.parse(v); text = JSON.stringify(v); } catch (e) { text = v; }
    } else {
      text = JSON.stringify(v);
    }
    return c.path + ' ' + c.op + ' ' + text;
  }

  function whenLines(text) {
    return String(text || '').split('\n').map(function (l) { return l.trim(); }).filter(Boolean);
  }

  function triggerRow(t) {
    var events = (t.event_filter || []).length
      ? (t.event_filter || []).map(function (e) { return '<code class="ag-sch-cadence">' + esc(e) + '</code>'; }).join(' ')
      : '<span class="aa-muted">every event</span>';
    var fired = t.last_fired_at
      ? 'Last fired ' + esc(fmtTs(t.last_fired_at)) + (t.last_status ? ' · ' + statusChip(t.last_status, DELIVERY_TONE[t.last_status] || 'muted') : '')
      : 'Has not fired yet';
    var open = !!S.trig.open[t.id];
    return '<div class="ag-row aa-row-col' + (t.enabled ? '' : ' ag-row--sch-off') + '">' +
      '<div class="aa-row-top">' +
        '<div class="ag-row-body">' +
          '<div class="ag-row-name">' + esc(t.name) + ' <span class="ag-kind ag-kind--agent">' + esc(t.verifier) + '</span></div>' +
          '<div class="ag-row-desc">Events: ' + events + ' · ' + esc(String(t.rate_limit_per_hour)) + '/hour</div>' +
          ((t.payload_filter || []).length
            ? '<div class="ag-row-desc">Only when: ' + t.payload_filter.map(function (c) { return '<code class="ag-sch-cadence">' + esc(conditionText(c)) + '</code>'; }).join(' ') + '</div>'
            : '') +
          '<div class="ag-sch-last">' + fired + '</div>' +
        '</div>' +
        '<span class="ag-sch-acts">' +
          '<button type="button" class="ag-tglbtn' + (t.enabled ? ' on' : '') + '" data-aa-trig-toggle="' + esc(t.id) + '" aria-pressed="' + (t.enabled ? 'true' : 'false') + '">' + (t.enabled ? '✓ On' : 'Off') + '</button>' +
          '<button type="button" class="ag-del" data-aa-trig-del="' + esc(t.id) + '">Delete</button>' +
        '</span>' +
      '</div>' +
      '<div class="aa-row-acts">' +
        '<button type="button" class="cc-btn aa-sm" data-aa-copy-url="' + esc(t.fire_url) + '">Copy fire URL</button>' +
        '<button type="button" class="cc-btn aa-sm" data-aa-trig-rotate="' + esc(t.id) + '">Rotate secret</button>' +
        '<button type="button" class="cc-btn aa-sm" data-aa-trig-deliv="' + esc(t.id) + '" aria-expanded="' + open + '">' + (open ? 'Hide deliveries' : 'Recent deliveries') + '</button>' +
      '</div>' +
      (open ? deliveriesHtml(t.id) : '') +
    '</div>';
  }

  function deliveriesHtml(id) {
    var d = S.trig.deliveries[id];
    if (d === undefined || d === 'loading') return '<p class="ag-row-desc aa-loading">Loading deliveries…</p>';
    if (d === 'error') return '<div class="ag-note ag-note--err">Could not load deliveries.</div>';
    if (!d.length) return '<p class="ag-emptyrows">Nothing has arrived yet (deliveries are kept 30 days).</p>';
    return '<table class="aa-table"><thead><tr><th>Received</th><th>Status</th><th>Delivery</th><th>Run</th></tr></thead><tbody>' +
      d.map(function (x) {
        return '<tr><td>' + esc(fmtTs(x.received_at)) + '</td><td>' + statusChip(x.status, DELIVERY_TONE[x.status] || 'muted') +
          '</td><td><code class="aa-mono">' + esc(String(x.delivery_id || '').slice(0, 16)) + '</code></td><td>' +
          (x.run_id ? '<code class="aa-mono">' + esc(String(x.run_id).slice(0, 8)) + '</code>' : '—') + '</td></tr>';
      }).join('') + '</tbody></table>';
  }

  function triggerFormHtml() {
    var f = S.trig.form;
    var atLimit = S.trig.rows.length >= 20;
    var supplies = f.verifier === 'github' || f.verifier === 'linear';
    var opt = function (v, label) { return '<option value="' + v + '"' + (f.verifier === v ? ' selected' : '') + '>' + label + '</option>'; };
    return '<div class="ag-sch-form">' +
      '<h4>Add a trigger</h4>' +
      '<label class="ag-field"><span>Name <em>— unique per agent</em></span>' +
        '<input type="text" data-aa-trig-field="name" value="' + esc(f.name) + '" placeholder="e.g. pr-review" maxlength="64" autocomplete="off"></label>' +
      '<label class="ag-field"><span>Verifier <em>— how a delivery proves it came from the sender</em></span>' +
        '<select data-aa-trig-field="verifier">' + opt('agnes', 'Agnes signature (any script)') + opt('github', 'GitHub webhook') + opt('linear', 'Linear webhook') + '</select></label>' +
      (supplies
        ? '<label class="ag-field"><span>Signing secret <em>— optional; the one you typed into ' + (f.verifier === 'github' ? 'GitHub' : 'Linear') + '</em></span>' +
            '<input type="password" data-aa-trig-field="secret" value="' + esc(f.secret) + '" autocomplete="new-password" placeholder="Leave empty and Agnes generates one to paste there">' +
          '</label>'
        : '') +
      '<label class="ag-field"><span>Prompt template <em>— what the agent is asked on every delivery</em></span>' +
        '<textarea rows="4" class="aa-mono" data-aa-trig-field="prompt" placeholder="e.g. Review pull request {{ payload.pull_request.html_url }} and comment with findings.">' + esc(f.prompt) + '</textarea>' +
        '<span class="ag-hint">Jinja2, sandboxed. Variables: <code>{{ payload... }}</code> (the JSON body), <code>{{ event }}</code>, <code>{{ delivery_id }}</code>, <code>{{ trigger }}</code>. Every value is fenced as untrusted content before the agent sees it.</span></label>' +
      '<div class="ag-field"><span>Event filter <em>— empty accepts every event</em></span>' +
        chipEditor('trig.events', f.events, f.eventsDraft, f.verifier === 'linear' ? 'e.g. Comment.create' : f.verifier === 'github' ? 'e.g. pull_request.opened' : 'e.g. ticket.created') +
        '<span class="ag-hint">An entry without a dot matches every action of that type (<code>Comment</code> matches <code>Comment.create</code>).</span></div>' +
      '<label class="ag-field"><span>Run only when <em>— one condition per line, all must hold; empty runs on every matching event</em></span>' +
        '<textarea rows="3" class="aa-mono" data-aa-trig-field="when" placeholder="e.g. data.labels[].name contains bot">' + esc(f.when) + '</textarea>' +
        '<span class="ag-hint">Each line is <code>path op value</code>. Ops: <code>eq</code>, <code>ne</code>, <code>in</code>, <code>contains</code>, <code>not_contains</code>, <code>exists</code>, <code>missing</code>. Use <code>[]</code> to look through a list (<code>data.labels[].name</code>).</span></label>' +
      '<label class="ag-field"><span>Rate limit <em>— deliveries per hour, 1–10000</em></span>' +
        '<input type="text" inputmode="numeric" data-aa-trig-field="rate" value="' + esc(f.rate) + '" autocomplete="off"></label>' +
      '<label class="ag-sch-en"><input type="checkbox" data-aa-trig-enabled' + (f.enabled ? ' checked' : '') + '> Enabled</label>' +
      '<div class="ag-sch-err" data-aa-err="triggers"' + (f.err ? '' : ' hidden') + '>' + esc(f.err) + '</div>' +
      '<div class="ag-sch-foot">' +
        '<button type="button" class="cc-btn cc-btn--primary" data-aa-trig-create' + (f.busy || atLimit ? ' disabled' : '') + '>' +
          (atLimit ? 'Limit reached (20)' : f.busy ? 'Creating…' : 'Add trigger') + '</button>' +
        '<p class="ag-sch-fine">The signing secret is shown once, right after you add it.</p>' +
      '</div>' +
    '</div>';
  }

  /* ── Unattended approvals ──
     MCP-source groups (short: one per connected source) render exactly as
     before, above everything. What follows is the Agnes tools group, which
     used to be one flat list: an "Approved" summary (every currently-
     approved key of ANY kind — tool:/source:/agnes: — so the owner sees the
     whole "what may it do alone" picture without piecing it together group
     by group), a name filter, and the tools bucketed into named areas, each
     a collapsible <details> paged 10-at-a-time so a large area does not
     itself become the flat list this replaced. */
  var APPR_PAGE = 10;

  var APPR_AREAS = [
    { name: 'Agents', test: function (n) { return /^agent_/.test(n); } },
    { name: 'Semantic layer & metrics', test: function (n) { return /semantic|glossary|metric/i.test(n); } },
    { name: 'Issues', test: function (n) { return /^issue_/.test(n) || n === 'report_issue'; } },
    {
      name: 'Library, store & skills',
      test: function (n) {
        return /^store_/.test(n) || /^library_/.test(n) || /^marketplace_/.test(n) ||
          ['skills', 'chat_skills', 'contribute_skill', 'delete_contributed_skill', 'list_contributed_skills'].indexOf(n) >= 0;
      }
    },
    { name: 'Stack', test: function (n) { return /^stack_/.test(n); } }
  ];
  // A single lookup, so a newly-added tool nobody has classified yet lands
  // in "Other" and is still visible — never silently dropped.
  function apprAreaOf(name) {
    for (var i = 0; i < APPR_AREAS.length; i++) { if (APPR_AREAS[i].test(name)) return APPR_AREAS[i].name; }
    return 'Other';
  }
  var APPR_AREA_ORDER = APPR_AREAS.map(function (a) { return a.name; }).concat(['Other']);

  function approvalGroups() {
    var groups = [], byName = {};
    (S.appr.data.available || []).forEach(function (item) {
      var g = byName[item.source];
      if (!g) {
        g = byName[item.source] = { name: item.source, kind: item.kind, sourceId: null, items: [] };
        groups.push(g);
      }
      if (item.kind === 'passthrough' && !g.sourceId) {
        var toolId = item.key.slice('tool:'.length);
        g.sourceId = S.toolSource[toolId] || null;
      }
      g.items.push(item);
    });
    return groups;
  }

  /* Resolve `S.appr.focusTool` against the list, once: the engine can name a
     tool with its server prefix (`mcp__agnes__artifact_comment`) where the list
     says `artifact_comment`, so the last `__` segment is compared too. A match
     narrows the Agnes-tools search to it and marks its row; no match is said
     in words rather than left as an empty search. Returns whether a row is
     marked. */
  function applyFocusTool() {
    var want = S.appr.focusTool;
    if (!want) return false;
    S.appr.focusTool = null;
    var name = want.toLowerCase();
    var tail = name.split('__').pop();
    var hit = (S.appr.data.available || []).filter(function (i) {
      var label = String(i.label || '').toLowerCase();
      var key = String(i.key || '').toLowerCase();
      return label === name || label === tail || key === name || key.slice(key.lastIndexOf(':') + 1) === tail;
    })[0];
    if (!hit) { S.appr.focusMissing = want; return false; }
    S.appr.focusKey = hit.key;
    if (hit.kind === 'agnes') S.appr.query = hit.label;
    return true;
  }
  function revealFocusedTool() {
    setTimeout(function () {
      var row = document.querySelector('.aa-appr--focus');
      if (row) row.scrollIntoView({ block: 'center', behavior: 'auto' });
    }, 60);
  }

  function apprItemRow(item, has, covered) {
    var on = has(item.key);
    var focus = S.appr.focusKey === item.key;
    return '<div class="ag-row' + (focus ? ' aa-appr--focus' : '') + '">' +
      '<div class="ag-row-body"><div class="ag-row-name">' + esc(item.label) +
        (item.mutating ? ' <span class="badge badge--warn" title="Can change state">Mutating</span>' : '') +
      '</div></div>' +
      '<button type="button" class="ag-tglbtn' + (on || covered ? ' on' : '') + '" data-aa-appr="' + esc(item.key) + '"' +
        (covered ? ' disabled title="Covered by the source-wide approval"' : '') +
        ' aria-pressed="' + (on || covered ? 'true' : 'false') + '" aria-label="Run ' + esc(item.label) + ' without asking in unattended runs">' +
        (covered ? '✓ Via source' : on ? '✓ Without asking' : 'Asks') + '</button>' +
    '</div>';
  }

  function mcpGroupHtml(g, has) {
    var srcKey = g.sourceId ? 'source:' + g.sourceId : null;
    var srcOn = srcKey && has(srcKey);
    return '<div class="aa-group" data-aa-ctx="src:' + esc(g.name) + '">' +
      '<div class="aa-group-h"><span class="aa-group-name">' + esc(g.name) + '</span>' +
        (srcKey
          ? '<button type="button" class="ag-tglbtn' + (srcOn ? ' on' : '') + '" data-aa-appr="' + esc(srcKey) + '" aria-pressed="' + (srcOn ? 'true' : 'false') + '">' +
              (srcOn ? '✓ All tools of this source' : 'All tools of this source') + '</button>'
          : '') +
      '</div>' +
      g.items.map(function (item) { return apprItemRow(item, has, srcOn && item.kind === 'passthrough'); }).join('') +
    '</div>';
  }

  /* Every key currently in `working` that resolves to something real and
     reachable — an MCP tool, a whole MCP source, or an Agnes tool — so nothing
     here needs its own group expanded to be seen. A key `working` still
     carries but nothing resolves any more is stale and stays out of this
     block (see the "N earlier approval(s)" note in `approvalsBody`). */
  function apprApprovedBlock(groups, has) {
    var resolved = {};
    groups.forEach(function (g) {
      g.items.forEach(function (item) {
        resolved[item.key] = { label: item.label, source: g.kind === 'agnes' ? '' : g.name, mutating: !!item.mutating };
      });
      if (g.sourceId) resolved['source:' + g.sourceId] = { label: 'All tools of ' + g.name, source: '', mutating: false };
    });
    var items = [];
    (S.appr.working || []).forEach(function (k) { if (resolved[k]) items.push({ key: k, r: resolved[k] }); });
    if (!items.length) return '';
    return '<div class="ag-sch-form aa-appr-approved" data-aa-ctx="approved">' +
      '<h4>Approved (' + items.length + ')</h4>' +
      items.map(function (it) {
        return '<div class="ag-row">' +
          '<div class="ag-row-body"><div class="ag-row-name">' + esc(it.r.label) +
            (it.r.source ? ' <span class="ag-row-meta">' + esc(it.r.source) + '</span>' : '') +
            (it.r.mutating ? ' <span class="badge badge--warn" title="Can change state">Mutating</span>' : '') +
          '</div></div>' +
          '<button type="button" class="ag-tglbtn on" data-aa-appr="' + esc(it.key) + '" aria-pressed="true" ' +
            'aria-label="Stop running ' + esc(it.r.label) + ' without asking">✓ Without asking</button>' +
        '</div>';
      }).join('') +
    '</div>';
  }

  function apprAreaBlock(area, items, has, open, paged) {
    var approved = items.filter(function (i) { return has(i.key); }).length;
    var shown = paged ? items.slice(0, S.appr.pageByArea[area] || APPR_PAGE) : items;
    var remaining = items.length - shown.length;
    return '<details class="aa-appr-group" data-aa-ctx="area:' + esc(area) + '"' + (open ? ' open' : '') + '>' +
      '<summary data-aa-appr-area="' + esc(area) + '">' +
        '<span class="aa-group-name">' + esc(area) + '</span>' +
        '<span class="aa-appr-area-meta">' + items.length + ' tool' + (items.length === 1 ? '' : 's') +
          (approved ? ' · ' + approved + ' approved' : '') + '</span>' +
      '</summary>' +
      '<div class="ag-rows">' +
        shown.map(function (item) { return apprItemRow(item, has, false); }).join('') +
        (remaining > 0 ? '<div class="aa-appr-more"><button type="button" class="cc-btn aa-sm" data-aa-appr-more="' + esc(area) + '">Show more (' + remaining + ' left)</button></div>' : '') +
      '</div>' +
    '</details>';
  }

  function apprAgnesToolsHtml(agnesGroup, has) {
    if (!agnesGroup || !agnesGroup.items.length) return '';
    var q = (S.appr.query || '').trim().toLowerCase();
    var buckets = {};
    agnesGroup.items.forEach(function (item) {
      var area = apprAreaOf(item.label);
      (buckets[area] || (buckets[area] = [])).push(item);
    });
    var order = APPR_AREA_ORDER.filter(function (a) { return buckets[a]; });

    var total = agnesGroup.items.length;
    var shownCount = q
      ? agnesGroup.items.filter(function (i) { return i.label.toLowerCase().indexOf(q) >= 0; }).length
      : total;
    // The builder's own search row (`builder_shell.js::toolbar`): the input
    // and a live "N of M" count on one line, no separate visible label.
    var search = '<div class="ag-toolbar aa-appr-search">' +
      '<input type="search" class="ag-search" data-aa-appr-query value="' + esc(S.appr.query || '') +
      '" placeholder="Search Agnes tools by name…" autocomplete="off" aria-label="Search Agnes tools by name">' +
      '<span class="ag-toolcount">' + shownCount + ' of ' + total + '</span></div>';

    var groupsHtml;
    if (q) {
      var matches = order.map(function (area) {
        return { area: area, items: buckets[area].filter(function (i) { return i.label.toLowerCase().indexOf(q) >= 0; }) };
      }).filter(function (m) { return m.items.length; });
      groupsHtml = matches.length
        ? matches.map(function (m) { return apprAreaBlock(m.area, m.items, has, true, false); }).join('')
        : '<p class="ag-emptyrows">Nothing matches “' + esc(S.appr.query) + '”.</p>';
    } else {
      groupsHtml = order.map(function (area) { return apprAreaBlock(area, buckets[area], has, !!S.appr.openAreas[area], true); }).join('');
    }
    return '<div class="ag-sch-form aa-appr-agnes"><h4>Agnes tools</h4>' + search + groupsHtml + '</div>';
  }

  function approvalsBody() {
    var p = S.appr;
    if (p.err) return loadErrHtml(p.err, 'Unattended approvals');
    if (!p.data) return '<p class="ag-row-desc aa-loading">Loading tools…</p>';
    var working = p.working || [];
    var has = function (k) { return working.indexOf(k) >= 0; };
    var groups = approvalGroups();
    var mcpGroups = groups.filter(function (g) { return g.kind !== 'agnes'; });
    var agnesGroup = groups.filter(function (g) { return g.kind === 'agnes'; })[0] || null;
    var known = {};
    (p.data.available || []).forEach(function (i) { known[i.key] = 1; });
    groups.forEach(function (g) { if (g.sourceId) known['source:' + g.sourceId] = 1; });
    var stale = working.filter(function (k) { return !known[k]; });
    var dirty = JSON.stringify(working.slice().sort()) !== JSON.stringify((p.data.approvals || []).slice().sort());

    // Which tool the run that sent the reader here had refused.
    var focusNote = '';
    if (p.focusKey) {
      var fi = (p.data.available || []).filter(function (i) { return i.key === p.focusKey; })[0];
      var saved = (p.data.approvals || []).indexOf(fi && fi.key) >= 0;
      if (fi && saved) {
        // Done: say so, and what happens to the run that asked.
        focusNote = '<p class="ag-hint aa-appr-focusnote aa-appr-focusnote--done"><strong>' + esc(fi.label) +
          '</strong> can now run without asking in unattended runs. The flagged run stays on the ' +
          '<a href="/agents/schedules?show=attention">Schedules tab</a> until you dismiss it or a later run succeeds.</p>';
      } else if (fi) focusNote = '<p class="ag-hint aa-appr-focusnote">A scheduled run was refused <strong>' + esc(fi.label) +
        '</strong> because nobody was there to approve it. Switch it to <em>Without asking</em> below, then press Save at the top.</p>';
    } else if (p.focusMissing) {
      focusNote = '<p class="ag-hint aa-appr-focusnote">This agent can’t use <strong>' + esc(p.focusMissing) +
        '</strong>: none of its connections offers it, or an admin hasn’t allowed it yet, so it isn’t in this list. Ask an admin to add or allow it.</p>';
    }
    var body = (!mcpGroups.length && (!agnesGroup || !agnesGroup.items.length))
      ? '<p class="ag-emptyrows">Nothing this agent can reach asks for approval.</p>'
      : mcpGroups.map(function (g) { return mcpGroupHtml(g, has); }).join('') +
        apprApprovedBlock(groups, has) +
        apprAgnesToolsHtml(agnesGroup, has);

    return (dirty
        ? '<div class="ag-sch-foot"><span class="ag-hint">Not saved yet. Use Save at the top.</span>' +
          '<button type="button" class="cc-btn" data-aa-appr-revert' + (p.busy ? ' disabled' : '') + '>Revert</button></div>'
        : '') +
      focusNote + body +
      (stale.length
        ? '<p class="ag-hint aa-stale">' + stale.length + ' earlier approval' + (stale.length === 1 ? ' is' : 's are') +
          ' for tools this agent can no longer reach. They stay inert and are kept unless you clear them. ' +
          '<button type="button" class="aa-link" data-aa-appr-clear-stale>Clear them</button></p>'
        : '') +
      '<div class="ag-sch-err" data-aa-err="approvals"' + (p.msg ? '' : ' hidden') + '>' + esc(p.msg) + '</div>' +
      '<div class="ag-note">Approving never widens what the agent can reach — only whether an unattended run may use it without a card. ' +
        'A <strong>mutating</strong> MCP tool also needs an admin’s <code>allow_mutating</code> grant for this agent; without it the call is still refused.</div>';
  }

  function toggleApprArea(area) {
    S.appr.openAreas[area] = !S.appr.openAreas[area];
    refresh('approvals');
  }

  /* The "Show more" button is gone (or moved) after the re-render, so focus
     lands on the first row it revealed instead of falling back to <body>. */
  function showMoreApprArea(area) {
    var prev = S.appr.pageByArea[area] || APPR_PAGE;
    S.appr.pageByArea[area] = prev + APPR_PAGE;
    refresh('approvals');
    var groups = document.querySelectorAll('[data-aa-body="approvals"] [data-aa-ctx]');
    for (var i = 0; i < groups.length; i++) {
      if (groups[i].getAttribute('data-aa-ctx') !== 'area:' + area) continue;
      var rows = groups[i].querySelectorAll('.ag-row [data-aa-appr]');
      if (rows[prev] && typeof rows[prev].focus === 'function') rows[prev].focus();
    }
  }

  /* Typing re-renders the whole panel (grouping/paging depend on the query),
     so the search input would otherwise lose focus and caret on every
     keystroke — restore both across the refresh, the way a native control
     never has to. */
  function refreshApprovalsSearch() {
    var el = document.querySelector('[data-aa-appr-query]');
    var hadFocus = el && document.activeElement === el;
    var pos = hadFocus && typeof el.selectionStart === 'number' ? el.selectionStart : null;
    refresh('approvals');
    if (!hadFocus) return;
    var el2 = document.querySelector('[data-aa-appr-query]');
    if (el2 && typeof el2.focus === 'function') {
      el2.focus();
      if (pos != null && typeof el2.setSelectionRange === 'function') el2.setSelectionRange(pos, pos);
    }
  }

  /* ── Credentials ── */
  function credentialsBody() {
    var c = S.cred;
    if (c.err) return loadErrHtml(c.err, 'Credentials');
    if (c.rows === null) return '<p class="ag-row-desc aa-loading">Loading credentials…</p>';
    var git = c.rows.filter(function (r) { return r.kind === 'git'; });
    var rows = git.length ? git.map(credRow).join('')
      : '<p class="ag-emptyrows">No token — this agent cannot reach any repository.</p>';
    return '<div class="ag-rows" data-aa-cred-rows>' + rows + '</div>' + credFormHtml() +
      '<div class="ag-note">Values are write-only: stored encrypted, never shown again, not even to you. Remove it and the agent loses access to those repositories.</div>';
  }

  function credKey(r) { return r.kind + ':' + r.ref; }

  function credRow(r) {
    var isGit = r.kind === 'git';
    var repos = isGit && r.config && r.config.allowed_repos ? r.config.allowed_repos : [];
    var by = r.updated_by && S.agent.owner_user_id && r.updated_by === S.agent.owner_user_id ? ' by you' : '';
    var rep = S.cred.replace && S.cred.replace.key === credKey(r) ? S.cred.replace : null;
    return '<div class="ag-row aa-row-col">' +
      '<div class="aa-row-top">' +
        '<div class="ag-row-body">' +
          '<div class="ag-row-name">' + esc(r.label || r.ref) + ' <span class="ag-kind ag-kind--' + (isGit ? 'file' : 'plugin') + '">' + (isGit ? 'Git host' : 'MCP source') + '</span></div>' +
          (isGit ? '<div class="ag-row-desc">Repositories: ' + repos.map(function (x) { return '<code class="ag-sch-cadence">' + esc(x) + '</code>'; }).join(' ') + '</div>' : '') +
          '<div class="ag-sch-last">Updated ' + esc(fmtTs(r.updated_at || r.created_at)) + by + '</div>' +
        '</div>' +
        '<span class="ag-sch-acts">' +
          '<button type="button" class="cc-btn aa-sm" data-aa-cred-replace="' + esc(credKey(r)) + '">' + (rep ? 'Cancel' : 'Replace') + '</button>' +
          '<button type="button" class="ag-del" data-aa-cred-del="' + esc(credKey(r)) + '">Remove</button>' +
        '</span>' +
      '</div>' +
      (rep ? replaceFormHtml(r, rep) : '') +
    '</div>';
  }

  function replaceFormHtml(r, rep) {
    return '<div class="aa-inline-form">' +
      '<label class="ag-field"><span>New value <em>— replaces the stored one</em></span>' +
        '<input type="password" data-aa-rep-field="value" value="' + esc(rep.value) + '" autocomplete="new-password"></label>' +
      (r.kind === 'git'
        ? '<div class="ag-field"><span>Allowed repositories <em>— owner/repo or owner/*</em></span>' +
            chipEditor('credrep.repos', rep.repos, rep.reposDraft, 'e.g. acme/api') + '</div>' +
          '<span class="ag-hint">Changing the repositories needs the token again — the stored one is never read back.</span>'
        : '') +
      '<div class="ag-sch-err" data-aa-err="credrep"' + (rep.err ? '' : ' hidden') + '>' + esc(rep.err) + '</div>' +
      '<div class="ag-sch-foot"><button type="button" class="cc-btn cc-btn--primary aa-sm" data-aa-rep-save' + (rep.busy ? ' disabled' : '') + '>' + (rep.busy ? 'Replacing…' : 'Replace token') + '</button></div>' +
    '</div>';
  }

  function credFormHtml() {
    var f = S.cred.form;
    var bound = {};
    S.cred.rows.forEach(function (r) { bound[credKey(r)] = 1; });
    return '<div class="ag-sch-form">' +
      '<h4>Add a git token</h4>' +
      '<label class="ag-field"><span>Host</span><select data-aa-cred-field="host"><option value="github.com" selected>github.com</option></select></label>' +
      (bound['git:github.com'] ? '<p class="ag-hint">This agent already holds a github.com token — use Replace above to change it.</p>' : '') +
      '<div class="ag-field"><span>Allowed repositories <em>— owner/repo or owner/*; at least one</em></span>' +
        chipEditor('cred.repos', f.repos, f.reposDraft, 'e.g. acme/api') + '</div>' +
      '<label class="ag-field"><span>Token <em>— write-only</em></span>' +
        '<input type="password" data-aa-cred-field="value" value="' + esc(f.value) + '" autocomplete="new-password" placeholder="A fine-grained token for these repositories"></label>' +
      '<div class="ag-sch-err" data-aa-err="credentials"' + (f.err ? '' : ' hidden') + '>' + esc(f.err) + '</div>' +
      '<div class="ag-sch-foot"><button type="button" class="cc-btn cc-btn--primary" data-aa-cred-save' + (f.busy ? ' disabled' : '') + '>' + (f.busy ? 'Saving…' : 'Store token') + '</button></div>' +
    '</div>';
  }

  /* ── Execution ── */
  function runtimeField() {
    var e = S.exec, f = e.form;
    if (!CONFIG.tools_runtime) {
      if (e.runtime !== 'tools') return '';
      return '<div class="ag-field"><span>Runtime</span><div class="ag-readonly">Sandbox</div>' +
        '<span class="ag-hint">It is set to tools only, which is off on this instance, so its unattended runs use a sandbox.</span></div>';
    }
    var opt = function (v, label) {
      return '<option value="' + v + '"' + (f.runtime === v ? ' selected' : '') + '>' + esc(label) + '</option>';
    };
    var hint = f.runtime === 'tools'
      ? 'Scheduled, triggered, API and delegated runs skip the sandbox: they start at once and can use only the tools this agent can reach, with no shell or files. Chats still use a sandbox. The sandbox template and egress hosts do not apply to these runs.'
      : 'Each scheduled, triggered, API and delegated run starts a sandbox with a shell, files, skills and plugins, like a chat.';
    return '<label class="ag-field"><span>Runtime <em>— unattended runs</em></span><select data-aa-exec-field="runtime">' +
      opt('sandbox', 'Sandbox (shell and files)') + opt('tools', 'Tools only (no sandbox)') + '</select>' +
      '<span class="ag-hint">' + esc(hint) + '</span></label>';
  }

  function executionBody() {
    var e = S.exec;
    if (e.err) return loadErrHtml(e.err, 'Execution settings');
    if (!e.data) return '<p class="ag-row-desc aa-loading">Loading execution settings…</p>';
    var pol = e.data.policy || {};
    var f = e.form;
    var templates = pol.allowed_templates || [];
    var hostsAllowed = pol.allowed_egress_hosts || [];
    var tpl = templates.length
      ? '<label class="ag-field"><span>Sandbox template</span><select data-aa-exec-field="template">' +
          '<option value="">Default image</option>' +
          templates.map(function (t) { return '<option value="' + esc(t) + '"' + (f.template === t ? ' selected' : '') + '>' + esc(t) + '</option>'; }).join('') +
        '</select></label>'
      : '<div class="ag-field"><span>Sandbox template</span><div class="ag-readonly">Default image</div>' +
          '<span class="ag-hint">Your admin has not allowed any other template.</span></div>';
    var hosts = hostsAllowed.length
      ? '<div class="ag-field"><span>Extra egress hosts <em>— kai engine only</em></span>' +
          chipEditor('exec.hosts', f.hosts, f.hostsDraft, 'e.g. api.github.com') +
          '<span class="ag-hint">Each host must match one your admin allows: ' +
            hostsAllowed.map(function (h) { return '<code>' + esc(h) + '</code>'; }).join(' ') + '</span></div>'
      : '<div class="ag-field"><span>Extra egress hosts</span><div class="ag-readonly">None</div>' +
          '<span class="ag-hint">Your admin allows no extra egress.</span></div>';
    var num = function (field, label, value, ceiling, unit, hint) {
      return '<label class="ag-field"><span>' + esc(label) + ' <em>— at most ' + esc(String(ceiling)) + (unit ? ' ' + esc(unit) : '') + '</em></span>' +
        '<input type="text" inputmode="decimal" data-aa-exec-field="' + field + '" value="' + esc(value) + '" placeholder="Instance default" autocomplete="off">' +
        (hint ? '<span class="ag-hint">' + esc(hint) + '</span>' : '') + '</label>';
    };
    return runtimeField() + tpl + hosts +
      num('maxTurns', 'Max turns per message', f.maxTurns, pol.max_turns_ceiling, '') +
      // The native runner's SDK cannot time one tool call, so there the value
      // becomes a per-turn wall-clock allowance (value x tool-call budget).
      num('toolTimeout', 'Tool timeout', f.toolTimeout, pol.tool_timeout_s_ceiling, 'seconds',
        CONFIG.tools_runtime
          ? 'Per tool call on the kai engine and on tools only; a per-turn allowance on the native runner.'
          : 'Per tool call on the kai engine; a per-turn allowance on the native runner.') +
      num('budget', 'Run budget', f.budget, pol.run_budget_usd_ceiling, 'USD',
        'Per session: a scheduled or triggered run is one session; a chat shares it across its messages.') +
      num('runMinutes', 'Run duration', f.runMinutes || '', pol.max_run_minutes_ceiling, 'minutes',
        'How long one agent API, schedule or trigger run may take. Applies only while the agent runtime that enforces it is on.') +
      effectiveHtml() +
      '<div class="ag-sch-err" data-aa-err="execution"' + (e.msg ? '' : ' hidden') + '>' + esc(e.msg) + '</div>' +
      '<div data-aa-exec-foot>' + execFootHtml() + '</div>';
  }

  function syncExecFoot() {
    var foot = document.querySelector('[data-aa-exec-foot]');
    if (foot) foot.innerHTML = execFootHtml();
    var sum = document.querySelector('[data-sec="execution"] .ag-sec-sum');
    if (sum) sum.textContent = summaryOf('execution');
  }

  function execFootHtml() {
    var e = S.exec;
    var changed = execPending();
    var canReset = (!!e.data.profile && !execIsBlank(e.form)) || (e.form.runtime || e.runtime) === 'tools';
    if (!changed && !canReset) return '';
    return '<div class="ag-sch-foot">' +
      (changed ? '<span class="ag-hint">Not saved yet. Use Save at the top.</span>' : '') +
      (canReset ? '<button type="button" class="cc-btn" data-aa-exec-clear' + (e.busy ? ' disabled' : '') + '>Reset to defaults</button>' : '') +
      (changed ? '<button type="button" class="cc-btn" data-aa-exec-revert' + (e.busy ? ' disabled' : '') + '>Revert</button>' : '') +
    '</div>';
  }

  function execIsBlank(f) {
    return !f.template && !f.hosts.length && !(f.hostsDraft || '').trim() && !f.maxTurns.trim() && !f.toolTimeout.trim() && !f.budget.trim() && !(f.runMinutes || '').trim();
  }

  function execPending() {
    var e = S && S.exec;
    if (!e || !e.data || !e.form || e.err) return false;
    var saved = execFormFrom(e.data.profile, e.runtime);
    var f = e.form;
    if ((f.hostsDraft || '').trim()) return true;
    if ((f.runtime || e.runtime) !== e.runtime) return true;
    return f.template !== saved.template || f.maxTurns.trim() !== saved.maxTurns ||
      f.toolTimeout.trim() !== saved.toolTimeout || f.budget.trim() !== saved.budget ||
      (f.runMinutes || '').trim() !== saved.runMinutes ||
      JSON.stringify(f.hosts) !== JSON.stringify(saved.hosts);
  }

  function approvalsPending() {
    var p = S && S.appr;
    if (!p || !p.data || !p.working || p.err) return false;
    return JSON.stringify(p.working.slice().sort()) !== JSON.stringify((p.data.approvals || []).slice().sort());
  }

  /* A ceiling lowered (or a template withdrawn) since the save quietly
     narrows what a run gets — say so instead of showing the stale number. */
  function effectiveHtml() {
    var d = S.exec.data;
    if (!d.profile || !d.effective) return '';
    var p = d.profile, eff = d.effective, diffs = [];
    if ((p.sandbox_template || null) !== (eff.sandbox_template || null)) diffs.push('template → ' + (eff.sandbox_template || 'default image'));
    if ((p.egress_allow || []).length !== (eff.egress_allow || []).length) diffs.push('egress → ' + ((eff.egress_allow || []).join(', ') || 'none'));
    if (p.max_turns !== eff.max_turns) diffs.push('max turns → ' + eff.max_turns);
    if ((p.max_run_minutes || null) !== (eff.max_run_minutes || null)) diffs.push('run duration → ' + eff.max_run_minutes + ' min');
    if (p.tool_timeout_s !== eff.tool_timeout_s) diffs.push('tool timeout → ' + eff.tool_timeout_s + 's');
    if (p.run_budget_usd != null && Number(p.run_budget_usd) !== Number(eff.run_budget_usd)) diffs.push('budget → ' + fmtCost(eff.run_budget_usd));
    if (!diffs.length) return '';
    return '<div class="ag-note ag-note--warn">Your admin has tightened the bounds since this was saved. Runs get: ' + esc(diffs.join(' · ')) + '.</div>';
  }

  /* ── Runs ── */
  function runsBody() {
    var r = S.runs;
    if (r.err) return loadErrHtml(r.err, 'Runs');
    if (r.rows === null) return '<p class="ag-row-desc aa-loading">Loading runs…</p>';
    var list = r.rows.length ? r.rows.map(runRow).join('')
      : '<p class="ag-emptyrows">No runs yet. Schedules, triggers, the agent API and chat all land here.</p>';
    return '<div class="aa-runs-bar"><button type="button" class="cc-btn aa-sm" data-aa-runs-refresh>Refresh</button></div>' +
      '<div class="ag-rows">' + list + '</div>' +
      (r.moreErr ? '<p class="ag-hint" role="alert">' + esc(r.moreErr) + '</p>' : '') +
      (r.hasMore && r.cursor ? '<div class="aa-runs-bar"><button type="button" class="cc-btn aa-sm" data-aa-runs-more' +
        (r.loadingMore ? ' disabled' : '') + '>' + (r.loadingMore ? 'Loading…' : 'Show older runs') + '</button></div>' : '');
  }

  function runLabel(status) {
    return (typeof window !== 'undefined' && window.runStatus) ? window.runStatus.label(status) : String(status || '');
  }

  function runRow(r) {
    var open = S.runs.detail[r.id];
    var meta = [r.trigger_kind ? '<span class="ag-kind ag-kind--agent">' + esc(r.trigger_kind) + '</span>' : '',
      esc(fmtTs(r.started_at)),
      r.duration_ms != null ? esc(fmtDuration(r.duration_ms)) : '',
      r.cost_usd != null ? esc(fmtCost(r.cost_usd)) : ''].filter(Boolean).join(' · ');
    /* "needs you" only for a run in the set the badge counts (`asks_owner`),
       never merely an unresolved one: a chat turn that failed in front of
       its typist, or a Run now someone watched, is not news — and a mark the
       badge does not count sends the reader hunting for a number that is not
       there. The same rule gives the Dismiss below. */
    var attn = r.asks_owner && runLabel(r.status) !== 'Needs you'
      ? ' ' + statusChip('Needs you', 'warn', r.attention_reason || 'Needs your attention') : '';
    var stop = r.cancel_status === 'stopped' && r.status !== 'cancelled' ? ' ' + statusChip('stopped', 'muted', 'A stop was requested and confirmed.')
      : r.cancel_status === 'requested' ? ' ' + statusChip('stop requested', 'pending', CANCEL_PENDING_NOTE) : '';
    var cancel = S.runs.cancel[r.id] || {};
    var cleared = !r.asks_owner && r.cleared_by === 'later_success'
      ? '<span class="aa-muted" title="A later run of this schedule succeeded, so this one stopped asking for attention.">Cleared by a later run</span>' : '';
    return '<div class="ag-row aa-row-col">' +
      '<div class="aa-row-top">' +
        '<div class="ag-row-body">' +
          '<div class="ag-row-name">' + runMark(r) + attn + stop + '</div>' +
          (r.summary ? '<div class="ag-row-desc" title="' + esc(r.summary) + '">' + esc(r.summary) + '</div>' : '') +
          (r.error_message ? '<div class="ag-row-desc aa-err-text">' + esc(r.error_code ? r.error_code + ': ' : '') + esc(r.error_message) + '</div>' : '') +
          (!r.summary && !r.error_message && r.attention_reason ? '<div class="ag-row-desc">' + esc(r.attention_reason) + '</div>' : '') +
          '<div class="ag-sch-last">' + meta + '</div>' +
        '</div>' +
        '<span class="ag-sch-acts">' +
          cleared +
          (r.asks_owner ? '<button type="button" class="cc-btn aa-sm" data-aa-run-dismiss="' + esc(r.id) + '" title="Stop this run asking for attention. It keeps its status.">Dismiss</button>' : '') +
          (r.can_cancel ? '<button type="button" class="cc-btn aa-sm" data-aa-run-cancel="' + esc(r.id) + '"' +
            (cancel.busy ? ' disabled' : '') + ' title="' + esc(CANCEL_BUTTON_NOTE) + '">' + (cancel.busy ? 'Stopping…' : 'Cancel run') + '</button>' : '') +
          (r.session_id ? '<a class="cc-btn aa-sm" href="/chat?session=' + encodeURIComponent(r.session_id) + '">Transcript</a>' : '') +
          '<button type="button" class="cc-btn aa-sm" data-aa-run-detail="' + esc(r.id) + '" aria-expanded="' + !!open + '">' + (open ? 'Hide' : 'Details') + '</button>' +
        '</span>' +
      '</div>' +
      (cancel.err ? '<div class="ag-note ag-note--err" role="alert">' + esc(cancel.err) + '</div>' : '') +
      (cancel.result ? cancelResultHtml(cancel.result) : '') +
      (open ? runDetailHtml(open) : '') +
    '</div>';
  }

  var CANCEL_BUTTON_NOTE = 'Requests a stop. A run that has already started counts as stopped only once the stop is confirmed; its further purchases are refused straight away.';
  var CANCEL_PENDING_NOTE = 'The stop was sent and is not confirmed yet. Its further purchases are refused.';
  var CANCEL_TERMINAL = { succeeded: 1, failed: 1, needs_attention: 1, expired: 1 };

  function cancelHeadline(res) {
    var run = res.run || {};
    if (res.state === 'stopped') return 'Stopped — it had not started, so nothing ran.';
    if (res.state === 'already_cancelled') return 'Already stopped.';
    if (res.state === 'finished') return 'Already finished — it ended on its own before the stop.';
    if (CANCEL_TERMINAL[run.status] && run.completion_verified === false) {
      return 'Finished without confirmed completion — stop requested. Its further purchases are refused.';
    }
    return 'Stop requested — it was already running, so it counts as stopped only once that is confirmed. Its further purchases are refused.';
  }

  function paymentPart(label, b) {
    if (!b || !b.count) return '';
    return label + ' ' + b.count + (b.amount_usd != null ? ' ($' + b.amount_usd + ')' : '');
  }

  function cancelResultHtml(res) {
    var p = res.payments || {};
    var parts = [
      paymentPart('paid', p.paid),
      paymentPart('signed, not yet settled', p.remaining_exposure),
      paymentPart('reserved', p.reserved),
      p.refused ? 'refused ' + p.refused : ''
    ].filter(Boolean);
    return '<div class="ag-note" data-aa-cancel-result="' + esc(res.state || '') + '">' + esc(cancelHeadline(res)) +
      (parts.length ? '<div class="aa-muted" data-aa-cancel-payments>Purchases: ' + esc(parts.join(' · ')) + '</div>' : '') +
    '</div>';
  }

  function cancelRun(id) {
    var g = gen;
    confirmDanger({
      title: 'Request a stop of this run?',
      message: CANCEL_BUTTON_NOTE,
      confirmText: 'Request stop'
    }).then(function (ok) {
      if (!ok || !live(g)) return;
      S.runs.cancel[id] = { busy: true };
      refresh('runs');
      return api('/api/v1/agent-runs/' + encodeURIComponent(id) + '/cancel', { method: 'POST' }).then(function (body) {
        if (!live(g)) return;
        S.runs.cancel[id] = { result: body };
        markCancelled(id, body.state === 'requested' ? 'requested' : 'stopped', body.run && body.run.status);
        refresh('runs');
      }).catch(function (e) {
        if (!live(g)) return;
        if (e instanceof ApiError && e.status === 409 && e.code === 'run_already_finished') {
          S.runs.cancel[id] = { result: { state: 'finished' } };
          markCancelled(id, null, e.detail.run && e.detail.run.status);
        } else {
          S.runs.cancel[id] = { err: errMsg(e, 'Could not request the stop — try again.') };
        }
        refresh('runs');
      });
    });
  }

  function markCancelled(id, cancelStatus, status) {
    S.runs.rows = (S.runs.rows || []).map(function (r) {
      if (r.id !== id) return r;
      var next = Object.assign({}, r, { can_cancel: false });
      if (cancelStatus) next.cancel_status = cancelStatus;
      if (status) next.status = status;
      return next;
    });
  }

  /* Dismiss one run from the builder's history — the same acknowledgement the
     Schedules tab makes, and the same badge afterwards: the shared
     `runStatus.refreshAttentionCount` re-reads the number the rail shows, so
     the rail, the Schedules tab and the agent card cannot disagree. */
  function dismissRun(id, btn) {
    btn.disabled = true;
    api(slugUrl(S.agent, '/runs/' + encodeURIComponent(id) + '/acknowledge'), { method: 'POST' }).then(function (updated) {
      S.runs.rows = (S.runs.rows || []).map(function (r) { return r.id === id ? (updated || r) : r; });
      refresh('runs');
      if (window.runStatus) window.runStatus.refreshAttentionCount();
    }).catch(function () {
      btn.disabled = false;
      btn.textContent = 'Couldn’t dismiss — try again';
    });
  }

  function runDetailHtml(d) {
    if (d === 'loading') return '<p class="ag-row-desc aa-loading">Loading…</p>';
    if (d === 'error') return '<div class="ag-note ag-note--err">Could not load this run.</div>';
    var out = (d.outcome && d.outcome.external_outcome) || null;
    var outcome = out
      ? '<div class="aa-kv"><span>Outcome</span><span>' +
          statusMark(out.result === 'success' ? 'ready' : 'failed', out.kind + ' · ' + out.result) +
          (isHttpUrl(out.url) ? ' <a href="' + esc(out.url) + '" target="_blank" rel="noopener noreferrer">' + esc(out.url) + '</a>' : '') +
          (out.recorded_at ? ' <span class="aa-muted">recorded ' + esc(fmtTs(out.recorded_at)) + '</span>' : '') +
        '</span></div>'
      : '<div class="aa-kv"><span>Outcome</span><span class="aa-muted">None reported</span></div>';
    return '<div class="aa-detail">' + outcome +
      (d.prompt ? '<div class="aa-kv aa-kv--block"><span>Prompt</span><pre class="aa-pre">' + esc(d.prompt) + '</pre></div>' : '') +
    '</div>';
  }

  /* =================================================================== */
  /* Mutations                                                            */
  /* =================================================================== */

  function findTrigger(id) { return (S.trig.rows || []).find(function (t) { return t.id === id; }); }

  function createTrigger() {
    var f = S.trig.form, g = gen;
    var name = f.name.trim(), prompt = f.prompt.trim();
    if (!name || !prompt) { f.err = 'Name and prompt template are required.'; refresh('triggers'); return; }
    var rate = parseInt(f.rate, 10);
    if (String(f.rate).trim() && (!isFinite(rate) || String(rate) !== String(f.rate).trim())) {
      f.err = MESSAGES.invalid_rate_limit; refresh('triggers'); return;
    }
    if (f.eventsDraft && f.eventsDraft.trim()) { addChipSilently('trig.events'); }
    var body = { name: name, verifier: f.verifier, prompt_template: f.prompt, event_filter: f.events.slice(), enabled: !!f.enabled };
    var conditions = whenLines(f.when);
    if (conditions.length) body.payload_filter = conditions;
    if (String(f.rate).trim()) body.rate_limit_per_hour = rate;
    if ((f.verifier === 'github' || f.verifier === 'linear') && f.secret.trim()) body.secret = f.secret.trim();
    f.busy = true; f.err = ''; refresh('triggers');
    api(slugUrl(S.agent, '/triggers'), { method: 'POST', body: body }).then(function (created) {
      if (!live(g)) return;
      var secret = created.secret;
      delete created.secret;
      S.trig.rows.push(created);
      S.trig.form = blankTrigForm();
      S.trig.revealed = { name: created.name, secret: secret, fire_url: created.fire_url };
      refresh('triggers');
    }).catch(function (e) {
      if (!live(g)) return;
      f.busy = false; f.err = errMsg(e, 'Could not add the trigger — try again.'); refresh('triggers');
    });
  }

  function addChipSilently(field) {
    var t = chipTarget(field);
    if (!t) return;
    var list = t.holder[t.prop] || (t.holder[t.prop] = []);
    String(t.holder[t.draft] || '').split(/[\s,]+/).forEach(function (v) {
      v = v.trim(); if (v && list.indexOf(v) < 0) list.push(v);
    });
    t.holder[t.draft] = '';
  }

  function toggleTrigger(id) {
    var t = findTrigger(id), g = gen;
    if (!t) return;
    api(slugUrl(S.agent, '/triggers/' + encodeURIComponent(id)), { method: 'PATCH', body: { enabled: !t.enabled } })
      .then(function (updated) {
        if (!live(g)) return;
        S.trig.rows = S.trig.rows.map(function (x) { return x.id === id ? updated : x; });
        refresh('triggers');
      }).catch(function (e) {
        if (live(g)) toast('error', 'Could not update the trigger: ' + errMsg(e, 'try again'));
      });
  }

  function deleteTrigger(id) {
    var t = findTrigger(id), g = gen;
    if (!t) return;
    confirmDanger({
      title: 'Delete trigger “' + t.name + '”?',
      message: 'Its fire URL answers 404 from now on. Runs it already started are unaffected.',
      confirmText: 'Delete trigger'
    }).then(function (ok) {
      if (!ok || !live(g)) return;
      return api(slugUrl(S.agent, '/triggers/' + encodeURIComponent(id)), { method: 'DELETE' }).then(function () {
        if (!live(g)) return;
        S.trig.rows = S.trig.rows.filter(function (x) { return x.id !== id; });
        refresh('triggers');
      });
    }).catch(function (e) {
      if (live(g)) toast('error', 'Could not delete the trigger: ' + errMsg(e, 'try again'));
    });
  }

  function rotateTrigger(id) {
    var t = findTrigger(id), g = gen;
    if (!t) return;
    confirmDanger({
      title: 'Rotate the secret of “' + t.name + '”?',
      message: 'The current secret stops verifying immediately — deliveries fail until the sender has the new one.',
      confirmText: 'Rotate secret'
    }).then(function (ok) {
      if (!ok || !live(g)) return;
      return api(slugUrl(S.agent, '/triggers/' + encodeURIComponent(id) + '/rotate-secret'), { method: 'POST' }).then(function (fresh) {
        if (!live(g)) return;
        var secret = fresh.secret;
        delete fresh.secret;
        S.trig.rows = S.trig.rows.map(function (x) { return x.id === id ? fresh : x; });
        S.trig.revealed = { name: fresh.name, secret: secret, fire_url: fresh.fire_url };
        refresh('triggers');
      });
    }).catch(function (e) {
      if (live(g)) toast('error', 'Could not rotate the secret: ' + errMsg(e, 'try again'));
    });
  }

  function toggleDeliveries(id) {
    var g = gen;
    S.trig.open[id] = !S.trig.open[id];
    if (S.trig.open[id]) {
      S.trig.deliveries[id] = 'loading';
      api(slugUrl(S.agent, '/triggers/' + encodeURIComponent(id) + '/deliveries?limit=20')).then(function (d) {
        if (!live(g)) return;
        S.trig.deliveries[id] = (d && d.data) || [];
        refresh('triggers');
      }).catch(function () {
        if (!live(g)) return;
        S.trig.deliveries[id] = 'error'; refresh('triggers');
      });
    }
    refresh('triggers');
  }

  function toggleApproval(key) {
    var w = S.appr.working || (S.appr.working = []);
    var i = w.indexOf(key);
    if (i >= 0) w.splice(i, 1); else w.push(key);
    S.appr.msg = '';
    refresh('approvals');
  }

  function saveApprovals() {
    var p = S.appr, g = gen;
    p.busy = true; p.msg = ''; refresh('approvals');
    return api(idUrl(S.agent, '/tool-approvals'), { method: 'PUT', body: { approvals: p.working.slice() } }).then(function (d) {
      if (!live(g)) return false;
      p.data = d; p.working = (d.approvals || []).slice(); p.busy = false;
      refresh('approvals');
      return true;
    }).catch(function (e) {
      if (!live(g)) return false;
      p.busy = false; p.msg = errMsg(e, 'Could not save the approvals — try again.'); refresh('approvals');
      return false;
    });
  }

  function splitKey(k) {
    var i = k.indexOf(':');
    return { kind: k.slice(0, i), ref: k.slice(i + 1) };
  }
  function credUrl(kind, ref) {
    return idUrl(S.agent, '/credentials/' + encodeURIComponent(kind) + '/' + encodeURIComponent(ref));
  }

  function putCredential(kind, ref, value, config) {
    var body = { value: value };
    if (config) body.config = config;
    return api(credUrl(kind, ref), { method: 'PUT', body: body });
  }

  function saveNewCredential() {
    var f = S.cred.form, g = gen;
    var ref = 'github.com';
    if (f.kind === 'git' && f.reposDraft && f.reposDraft.trim()) addChipSilently('cred.repos');
    if (!f.value) { f.err = MESSAGES.value_required; refresh('credentials'); return; }
    if (f.kind === 'git' && !f.repos.length) { f.err = 'Add at least one repository the token may be used for.'; refresh('credentials'); return; }
    f.busy = true; f.err = ''; refresh('credentials');
    putCredential(f.kind, ref, f.value, f.kind === 'git' ? { allowed_repos: f.repos.slice() } : null).then(function () {
      if (!live(g)) return;
      S.cred.form = blankCredForm();
      S.cred.form.kind = f.kind;
      toast('success', 'Credential stored');
      return loadCredentials(g);
    }).catch(function (e) {
      if (!live(g)) return;
      f.busy = false; f.value = ''; f.err = errMsg(e, 'Could not store the credential — try again.'); refresh('credentials');
    });
  }

  function toggleReplace(key) {
    if (S.cred.replace && S.cred.replace.key === key) { S.cred.replace = null; refresh('credentials'); return; }
    var row = (S.cred.rows || []).find(function (r) { return credKey(r) === key; });
    if (!row) return;
    S.cred.replace = {
      key: key, value: '', busy: false, err: '',
      repos: row.kind === 'git' ? ((row.config && row.config.allowed_repos) || []).slice() : [], reposDraft: ''
    };
    refresh('credentials');
    var input = document.querySelector('[data-aa-rep-field="value"]');
    if (input) input.focus();
  }

  function saveReplace() {
    var rep = S.cred.replace, g = gen;
    if (!rep) return;
    var k = splitKey(rep.key);
    if (k.kind === 'git' && rep.reposDraft && rep.reposDraft.trim()) addChipSilently('credrep.repos');
    if (!rep.value) { rep.err = MESSAGES.value_required; refresh('credentials'); return; }
    if (k.kind === 'git' && !rep.repos.length) { rep.err = 'Keep at least one repository.'; refresh('credentials'); return; }
    rep.busy = true; rep.err = ''; refresh('credentials');
    putCredential(k.kind, k.ref, rep.value, k.kind === 'git' ? { allowed_repos: rep.repos.slice() } : null).then(function () {
      if (!live(g)) return;
      S.cred.replace = null;
      toast('success', 'Credential replaced');
      return loadCredentials(g);
    }).catch(function (e) {
      if (!live(g)) return;
      rep.busy = false; rep.value = ''; rep.err = errMsg(e, 'Could not replace the credential — try again.'); refresh('credentials');
    });
  }

  function removeCredential(key) {
    var row = (S.cred.rows || []).find(function (r) { return credKey(r) === key; });
    var g = gen;
    if (!row) return;
    confirmDanger({
      title: 'Remove the token for “' + (row.label || row.ref) + '”?',
      message: 'The stored token is deleted. From the next run the agent cannot clone or push these repositories.',
      confirmText: 'Remove token'
    }).then(function (ok) {
      if (!ok || !live(g)) return;
      var k = splitKey(key);
      return api(credUrl(k.kind, k.ref), { method: 'DELETE' }).then(function () {
        if (!live(g)) return;
        S.cred.rows = S.cred.rows.filter(function (r) { return credKey(r) !== key; });
        if (S.cred.replace && S.cred.replace.key === key) S.cred.replace = null;
        refresh('credentials');
      });
    }).catch(function (e) {
      if (live(g)) toast('error', 'Could not remove the credential: ' + errMsg(e, 'try again'));
    });
  }

  function parseOptionalNumber(raw, integer, label) {
    var s = String(raw == null ? '' : raw).trim();
    if (!s) return { value: null };
    var n = Number(s);
    if (!isFinite(n) || n <= 0 || (integer && Math.floor(n) !== n)) {
      return { error: label + ' must be a positive ' + (integer ? 'whole number' : 'number') + ', or empty for the default.' };
    }
    return { value: n };
  }

  function saveExecution() {
    var e = S.exec, f = e.form, g = gen;
    var runtime = f.runtime || e.runtime;
    var body = {};
    if (f.hostsDraft && f.hostsDraft.trim()) addChipSilently('exec.hosts');
    if (!execIsBlank(f)) {
      var mt = parseOptionalNumber(f.maxTurns, true, 'Max turns');
      var tt = parseOptionalNumber(f.toolTimeout, true, 'Tool timeout');
      var rb = parseOptionalNumber(f.budget, false, 'Run budget');
      var rm = parseOptionalNumber(f.runMinutes || '', true, 'Run duration');
      var bad = mt.error || tt.error || rb.error || rm.error;
      if (bad) { e.msg = bad; refresh('execution'); return Promise.resolve(false); }
      body = {
        sandbox_template: f.template || null, egress_allow: f.hosts.slice(),
        max_turns: mt.value, tool_timeout_s: tt.value, run_budget_usd: rb.value,
        max_run_minutes: rm.value
      };
    }
    e.busy = true; e.msg = ''; refresh('execution');
    return api(idUrl(S.agent, '/execution-profile'), { method: 'PUT', body: body }).then(function (d) {
      if (!live(g)) return false;
      e.data = d;
      return saveRuntime(runtime).then(function () {
        if (!live(g)) return false;
        e.form = execFormFrom(d.profile, e.runtime); e.busy = false;
        refresh('execution');
        return true;
      }, function (err) {
        if (!live(g)) return false;
        e.form.runtime = e.runtime; e.busy = false;
        e.msg = errMsg(err, 'The limits were saved, but the runtime could not be changed — try again.');
        refresh('execution');
        return false;
      });
    }).catch(function (err) {
      if (!live(g)) return false;
      e.busy = false; e.msg = errMsg(err, 'Could not save the execution settings — try again.'); refresh('execution');
      return false;
    });
  }

  function pending() {
    if (!S) return [];
    var out = [];
    if (approvalsPending()) out.push({ key: 'approvals', title: DEFS.approvals.title });
    if (execPending()) out.push({ key: 'execution', title: DEFS.execution.title });
    return out;
  }

  function commit() {
    if (!S) return Promise.resolve([]);
    var failed = [];
    var g = gen;
    var step = function (key, run) {
      return function () {
        if (!live(g)) return null;
        return run().then(function (ok) { if (!ok && live(g)) failed.push(key); });
      };
    };
    var chain = Promise.resolve();
    if (approvalsPending()) chain = chain.then(step('approvals', saveApprovals));
    if (execPending()) chain = chain.then(step('execution', saveExecution));
    return chain.then(function () { return failed; });
  }

  function saveRuntime(runtime) {
    if (runtime === S.exec.runtime) return Promise.resolve();
    return api(idUrl(S.agent, ''), { method: 'PUT', body: { runtime: runtime } }).then(function (row) {
      S.exec.runtime = row && row.runtime === 'tools' ? 'tools' : 'sandbox';
    });
  }

  function toggleRunDetail(id) {
    var g = gen;
    if (S.runs.detail[id]) { delete S.runs.detail[id]; refresh('runs'); return; }
    S.runs.detail[id] = 'loading';
    refresh('runs');
    api(slugUrl(S.agent, '/runs/' + encodeURIComponent(id))).then(function (d) {
      if (!live(g) || !S.runs.detail[id]) return;
      S.runs.detail[id] = d; refresh('runs');
    }).catch(function () {
      if (!live(g) || !S.runs.detail[id]) return;
      S.runs.detail[id] = 'error'; refresh('runs');
    });
  }

  /* =================================================================== */
  /* Event delegation — only `[data-aa-*]` targets; the host page owns     */
  /* everything else, including the section-header toggle.               */
  /* =================================================================== */

  var CLICK_SEL = '[data-aa-trig-create],[data-aa-trig-toggle],[data-aa-trig-del],[data-aa-trig-rotate],' +
    '[data-aa-trig-deliv],[data-aa-copy-url],[data-aa-copy-secret],[data-aa-reveal-done],[data-aa-chip-add],' +
    '[data-aa-chip-rm],[data-aa-appr],[data-aa-appr-revert],[data-aa-appr-clear-stale],' +
    '[data-aa-appr-area],[data-aa-appr-more],' +
    '[data-aa-cred-save],[data-aa-cred-replace],[data-aa-cred-del],[data-aa-rep-save],' +
    '[data-aa-exec-revert],[data-aa-exec-clear],[data-aa-runs-refresh],[data-aa-runs-more],[data-aa-run-detail],[data-aa-run-dismiss],[data-aa-run-cancel]';

  document.addEventListener('click', function (ev) {
    if (!S || !ev.target.closest) return;
    var t = ev.target.closest(CLICK_SEL);
    if (!t || t.disabled) return;
    var at = function (n) { return t.getAttribute(n); };
    if (t.hasAttribute('data-aa-trig-create')) createTrigger();
    else if (t.hasAttribute('data-aa-trig-toggle')) toggleTrigger(at('data-aa-trig-toggle'));
    else if (t.hasAttribute('data-aa-trig-del')) deleteTrigger(at('data-aa-trig-del'));
    else if (t.hasAttribute('data-aa-trig-rotate')) rotateTrigger(at('data-aa-trig-rotate'));
    else if (t.hasAttribute('data-aa-trig-deliv')) toggleDeliveries(at('data-aa-trig-deliv'));
    else if (t.hasAttribute('data-aa-copy-url')) copyText(at('data-aa-copy-url'), t.previousElementSibling && t.previousElementSibling.id === 'aa-reveal-url' ? 'aa-reveal-url' : null);
    else if (t.hasAttribute('data-aa-copy-secret')) { if (S.trig.revealed) copyText(S.trig.revealed.secret, 'aa-secret-val'); }
    else if (t.hasAttribute('data-aa-reveal-done')) { S.trig.revealed = null; refresh('triggers'); }
    else if (t.hasAttribute('data-aa-chip-add')) addChip(at('data-aa-chip-add'));
    else if (t.hasAttribute('data-aa-chip-rm')) {
      var ct = chipTarget(at('data-aa-chip-rm'));
      if (ct && ct.holder[ct.prop]) { ct.holder[ct.prop].splice(parseInt(at('data-aa-idx'), 10), 1); refresh(panelOf(at('data-aa-chip-rm'))); }
    }
    else if (t.hasAttribute('data-aa-appr')) toggleApproval(at('data-aa-appr'));
    else if (t.hasAttribute('data-aa-appr-revert')) { S.appr.working = (S.appr.data.approvals || []).slice(); S.appr.msg = ''; refresh('approvals'); }
    else if (t.hasAttribute('data-aa-appr-clear-stale')) {
      var known = {};
      (S.appr.data.available || []).forEach(function (i) { known[i.key] = 1; });
      approvalGroups().forEach(function (gr) { if (gr.sourceId) known['source:' + gr.sourceId] = 1; });
      S.appr.working = (S.appr.working || []).filter(function (k) { return known[k]; });
      refresh('approvals');
    }
    else if (t.hasAttribute('data-aa-appr-area')) { ev.preventDefault(); toggleApprArea(at('data-aa-appr-area')); }
    else if (t.hasAttribute('data-aa-appr-more')) showMoreApprArea(at('data-aa-appr-more'));
    else if (t.hasAttribute('data-aa-cred-save')) saveNewCredential();
    else if (t.hasAttribute('data-aa-cred-replace')) toggleReplace(at('data-aa-cred-replace'));
    else if (t.hasAttribute('data-aa-cred-del')) removeCredential(at('data-aa-cred-del'));
    else if (t.hasAttribute('data-aa-rep-save')) saveReplace();
    else if (t.hasAttribute('data-aa-exec-revert')) { S.exec.form = execFormFrom(S.exec.data.profile, S.exec.runtime); S.exec.msg = ''; refresh('execution'); }
    else if (t.hasAttribute('data-aa-exec-clear')) { S.exec.form = execFormFrom(null, 'sandbox'); S.exec.msg = ''; refresh('execution'); }
    else if (t.hasAttribute('data-aa-runs-refresh')) { S.runs.rows = null; S.runs.cursor = null; S.runs.moreErr = null; S.runs.detail = {}; S.runs.cancel = {}; refresh('runs'); loadRuns(gen); }
    else if (t.hasAttribute('data-aa-runs-more')) { if (!S.runs.loadingMore) loadRuns(gen, true); }
    else if (t.hasAttribute('data-aa-run-detail')) toggleRunDetail(at('data-aa-run-detail'));
    else if (t.hasAttribute('data-aa-run-dismiss')) dismissRun(at('data-aa-run-dismiss'), t);
    else if (t.hasAttribute('data-aa-run-cancel')) cancelRun(at('data-aa-run-cancel'));
  });

  /* Typing only updates state — no re-render, so the caret never moves. */
  document.addEventListener('input', function (ev) {
    if (!S || !ev.target.getAttribute) return;
    var el = ev.target, v;
    if ((v = el.getAttribute('data-aa-trig-field'))) { S.trig.form[v] = el.value; return; }
    if ((v = el.getAttribute('data-aa-cred-field'))) { if (v !== 'host') S.cred.form[v] = el.value; return; }
    if ((v = el.getAttribute('data-aa-rep-field'))) { if (S.cred.replace) S.cred.replace[v] = el.value; return; }
    if ((v = el.getAttribute('data-aa-exec-field'))) { if (S.exec.form) { S.exec.form[v] = el.value; syncExecFoot(); } return; }
    if (el.hasAttribute('data-aa-appr-query')) { S.appr.query = el.value; refreshApprovalsSearch(); return; }
    if ((v = el.getAttribute('data-aa-chip-in'))) {
      var ct = chipTarget(v);
      if (ct) ct.holder[ct.draft] = el.value;
      if (v.indexOf('exec.') === 0) syncExecFoot();
    }
  });

  document.addEventListener('change', function (ev) {
    if (!S || !ev.target.getAttribute) return;
    var el = ev.target;
    if (el.getAttribute('data-aa-trig-field') === 'verifier') {
      S.trig.form.verifier = el.value;
      if (el.value === 'agnes') S.trig.form.secret = '';
      refresh('triggers');
    } else if (el.hasAttribute('data-aa-trig-enabled')) {
      S.trig.form.enabled = !!el.checked;
    } else if (el.getAttribute('data-aa-cred-field') === 'source') {
      S.cred.form.source = el.value;
    } else if (el.getAttribute('data-aa-exec-field') === 'template') {
      if (S.exec.form) { S.exec.form.template = el.value; syncExecFoot(); }
    } else if (el.getAttribute('data-aa-exec-field') === 'runtime') {
      if (S.exec.form) { S.exec.form.runtime = el.value; refresh('execution'); }
    }
  });

  /* Enter in a chip input adds the chip instead of doing nothing. */
  document.addEventListener('keydown', function (ev) {
    if (!S || ev.key !== 'Enter' || !ev.target.getAttribute) return;
    var field = ev.target.getAttribute('data-aa-chip-in');
    if (!field) return;
    ev.preventDefault();
    addChip(field);
  });

  function customized() {
    if (!S) return false;
    return !!((S.trig.rows && S.trig.rows.length) ||
      (S.appr.working && S.appr.working.length) ||
      (S.cred.rows && S.cred.rows.length) ||
      (S.exec.data && S.exec.data.profile) ||
      S.exec.runtime === 'tools');
  }

  window.AgentAutonomy = {
    KEYS: KEYS.slice(),
    open: open,
    close: close,
    appliesTo: appliesTo,
    sectionsHtml: sectionsHtml,
    customized: customized,
    pending: pending,
    commit: commit,
    // Exposed for the node-level render test only — not part of the host contract.
    _test: {
      state: function () { return S; },
      setState: function (s) { S = s; },
      freshState: freshState,
      bodyOf: bodyOf,
      summaryOf: summaryOf,
      ApiError: ApiError,
      errMsg: errMsg,
      loadErr: loadErr,
      gen: function () { return gen; },
      loadSources: loadSources,
      loadApprovals: loadApprovals,
      cancelRun: cancelRun
    }
  };
})(window, document);
