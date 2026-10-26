/* =====================================================================
 * mcp_builder.js — connecting a tool server, in the builder shell.
 *
 * /admin/mcp-sources is a LIST with a create modal, and the modal is only the
 * first of five steps: register, store a secret, introspect, curate the tools,
 * grant them. An admin was expected to know that order, do it across two
 * pages, and find out whether the server was even reachable at step three.
 *
 * This is the same five things as one build. What makes an MCP source suit the
 * shell better than it looks: the procedure is FIXED, so the conversation is
 * not inventing content — it sequences work and reports what the server said.
 * The exact values still arrive by paste, into fields, because a URL and an
 * env var name are values from another system (the criterion in
 * docs/superpowers/specs/2026-08-26-conversational-entity-builder-design.md).
 *
 * Nothing is written until Save. Check connection dials through
 * POST /mcp-sources/preview-introspect, which builds a row-shaped dict and
 * throws it away — so the admin sees the real tool list before agreeing to
 * create anything. Save then does the whole sequence in order and reports
 * which step failed if one does.
 * ===================================================================== */
(function (window) {
  'use strict';

  var esc = window.BuilderShell.esc;

  var SOURCES_API = '/api/admin/mcp-sources';
  var GROUPS_API = '/api/admin/groups';
  var TURN_API = '/api/admin/mcp-sources/builder/turn';
  var TOOLS_API = '/api/admin/mcp-tools';

  var TRANSPORTS = [
    { id: 'http', label: 'HTTP', hint: 'streamable' },
    { id: 'sse', label: 'SSE', hint: 'server-sent events' },
    { id: 'stdio', label: 'stdio', hint: 'subprocess' },
  ];
  var AUTH = [
    { id: '', label: 'None' },
    { id: 'bearer', label: 'Bearer token' },
    { id: 'oauth', label: 'OAuth' },
  ];

  var mount = null, draft = null, groups = null, groupsErr = false;
  var backTarget = (function () {
    var fallback = { href: '/library', label: 'Library' };
    var ref = document.referrer;
    if (!ref) return fallback;
    try {
      var url = new URL(ref);
      if (url.origin !== window.location.origin) return fallback;
      if (url.pathname === window.location.pathname) return fallback;
      if (url.pathname === '/library') return fallback;
      return { href: url.pathname + url.search, label: 'Back' };
    } catch (e) {
      return fallback;
    }
  })();
  var conv = [], convBusy = false, convErr = null, convDraft = '';
  /* STARTERS. This builder used to show the model's follow-up suggestions
     instead — "It needs a bearer token", against a source already half
     registered — and fire the turn on click. A chip is a command whose effect
     cannot be known until after the click, so the follow-ups are gone; these
     are page-authored examples of what to CONNECT, shown only before the
     admin has said anything, and clicking one fills the box rather than
     sending it. Same rule on every builder — see skills.html. */
  var STARTERS = [
    'A Jira server over HTTPS with a bearer token',
    'Our internal docs server, read-only',
    'A command-line server the data team runs locally'
  ];
  function startersApply() {
    return !editing && !conv.some(function (m) { return m.role === 'user'; });
  }
  var convEngine = null, opened = false;
  var convPatchNote = null;    // what the last reply wrote, and what it left alone
  var llmUnavailable = false;  // latched when a turn says this instance has no model

  /* This builder held EVERYTHING in module scope: a pasted endpoint, the auth
     env-var name, the introspected tool list and its curation, the group
     picks. A reload or a stray Back discarded all of it with no warning —
     /agents guards with beforeunload because its drafts are server rows,
     /skills persists per type. This does what /skills does. */
  var DRAFT_KEY = 'agnes_mcp_builder_draft_v1';
  function persistDraft() {
    if (!draft) return;
    // An edit is not a draft: parking it here would overwrite whatever new
    // source the admin had half-entered, and offer to "resume" one that is
    // already registered.
    if (editing) return;
    try {
      var keep = JSON.parse(JSON.stringify(draft));
      delete keep.secret_value;   // a credential does not belong in localStorage
      /* The ENGINE travels with the transcript it produced. Without it a
         restored conversation came back with `convEngine = null`, so a
         transcript of canned replies rendered with no scripted-stand-in
         notice above it at all — the one state the notice exists to prevent,
         reached by nothing more exotic than reloading the page. */
      window.localStorage.setItem(DRAFT_KEY,
        JSON.stringify({ draft: keep, conv: conv, engine: convEngine }));
    } catch (e) { /* quota or private mode — soft-fail, same as /skills */ }
  }
  function restoreDraft() {
    try {
      var raw = window.localStorage.getItem(DRAFT_KEY);
      if (!raw) return null;
      var parsed = JSON.parse(raw);
      return parsed && parsed.draft ? parsed : null;
    } catch (e) { return null; }
  }
  function discardDraft() {
    try { window.localStorage.removeItem(DRAFT_KEY); } catch (e) { /* ignore */ }
  }

  /* What a turn changed, in the admin's vocabulary — the reply's prose is the
     model's account of itself; this is the page's. */
  var FIELD_WORDS = {
    name: 'the name', url: 'the endpoint', command: 'the command', args: 'the arguments',
    transport: 'the transport', auth_method: 'the auth method',
    auth_secret_env: 'the credential variable', scope: 'the scope',
  };
  function fieldWords(keys) {
    var w = keys.map(function (k) { return FIELD_WORDS[k] || k; });
    if (w.length < 2) return w[0] || '';
    return w.slice(0, -1).join(', ') + ' and ' + w[w.length - 1];
  }
  function patchNote(applied, kept) {
    if (!applied.length && !kept.length) return 'Nothing changed in the configuration.';
    var parts = [];
    if (applied.length) parts.push('Wrote ' + fieldWords(applied) + '.');
    if (kept.length) parts.push('Left ' + fieldWords(kept) + ' as you had ' + (kept.length > 1 ? 'them' : 'it') + '.');
    return parts.join(' ');
  }
  var collapsed = {};
  var checking = false, checkErr = null;
  var saving = false, saveErr = null;
  var pickerOpen = false, pickerQuery = '';

  function newDraft() {
    return {
      name: '', transport: 'http', url: '', command: '', args: [],
      auth_method: '', auth_secret_env: '', scope: 'shared',
      // "not asked yet" is distinguishable from "decided: none" — otherwise the
      // auth slot settles itself before the admin has chosen anything.
      auth_decided: false,
      secret_value: '',
      introspected: false,
      tools: [],          // [{name, description, input_schema}] from the server
      enabled: {},        // tool name -> true; every tool starts on
      groups: [],         // [{id, name}] to grant after create
    };
  }

  /* ── Server calls ──────────────────────────────────────────────────── */

  var CHECK_REASONS = [
    [/\b401\b|unauthori[sz]ed/i, 'The server rejected the credentials (401 Unauthorized).'],
    [/\b403\b|forbidden/i, 'The server refused access (403 Forbidden).'],
    [/\b404\b|not found/i, 'The server has nothing at that address (404 Not Found). Check the URL.'],
    [/nodename nor servname|name or service not known|getaddrinfo|temporary failure in name resolution/i,
      'That host name does not resolve. Check the URL for typos.'],
    [/ConnectError|connection refused|ConnectTimeout|timed out/i,
      'Could not reach the server. Check the URL and that the server is running.'],
  ];

  function checkFailure(raw) {
    if (!raw) return 'Could not reach the server.';
    var detail = String(raw).replace(/^introspect_failed:\s*/, '');
    for (var i = 0; i < CHECK_REASONS.length; i++) {
      if (CHECK_REASONS[i][0].test(detail)) return CHECK_REASONS[i][1] + ' (' + detail + ')';
    }
    return detail;
  }

  function readJson(r) {
    return r.json().catch(function () { return {}; }).then(function (j) {
      if (!r.ok) {
        var d = j && j.detail;
        var msg = typeof d === 'string' ? d : (d && (d.message || d.hint || d.kind)) || ('HTTP ' + r.status);
        var e = new Error(msg);
        e.status = r.status;
        // The structured half, kept: a caller has to be able to tell WHICH
        // 409 it got. `grantGroup` reads `error` to separate "already granted"
        // from "there is nothing to grant" — swallowing both as done is how a
        // Save reported success over an access change that never happened.
        e.detail = d;
        throw e;
      }
      return j;
    });
  }
  function api(url, opts) {
    return fetch(url, Object.assign({ credentials: 'same-origin' }, opts || {})).then(readJson);
  }
  function postJson(url, body, method) {
    return api(url, {
      method: method || 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body),
    });
  }

  /* The connection as the server takes it. One shape, three consumers (the
     turn, the check, the create), so they cannot disagree about what the
     admin typed. */
  function connectionPayload() {
    var p = { transport: draft.transport };
    if (draft.transport === 'stdio') {
      p.command = draft.command;
      p.args = draft.args;
    } else {
      p.url = draft.url;
    }
    if (draft.auth_method) p.auth_method = draft.auth_method;
    if (draft.auth_secret_env) p.auth_secret_env = draft.auth_secret_env;
    return p;
  }

  function signsInPerUser() {
    return draft.auth_method === 'oauth';
  }

  function everyoneByDefault() {
    return !editing && signsInPerUser();
  }

  function sourceScope() {
    return signsInPerUser() ? 'per_user' : draft.scope;
  }

  function chooseSegment(key, value) {
    var previous = draft[key];
    draft[key] = value;
    if (key === 'auth_method') draft.auth_decided = true;
    if ((key === 'transport' || key === 'auth_method') && draft[key] !== previous) {
      draft.introspected = false; draft.tools = [];
    }
  }

  /* A stable host, so a landed turn or a keystroke can repaint the progress
     line alone — re-rendering the panel would rebuild the form under whatever
     field has focus. */
  function syncProgress() {
    var host = document.getElementById('mcp-prog-host');
    if (host) host.innerHTML = progressHtml();
  }

  /* The interview's slots, as the PANEL can evaluate them.
     `convSlots` — the server's answer — arrived only on a turn, and the input
     handler deliberately skips repainting to protect the caret, so filling the
     form by hand left the line reading "0 of 4 · still to settle" beside a lit
     Register source. These mirror `_SLOTS` in app/api/mcp_builder.py, including
     `_endpoint_known` (transport decides which address counts) and
     `_auth_settled` ("decided: none" is a real answer, so the draft carries
     `auth_decided` rather than inferring it from a blank field).
     tests/test_mcp_builder_progress_mirror.py fails if the two drift. */
  function localSlots() {
    var endpoint = draft.transport === 'stdio'
      ? !!(draft.command || '').trim()
      : !!(draft.url || '').trim();
    var auth = !!draft.auth_decided &&
      (draft.auth_method === 'bearer' ? !!(draft.auth_secret_env || '').trim() : true);
    return [
      { key: 'endpoint', label: 'where it lives', known: endpoint },
      { key: 'auth', label: 'how it authenticates', known: auth },
      { key: 'name', label: 'a name', known: !!(draft.name || '').trim() },
      { key: 'tools', label: 'which tools to expose', known: !!draft.introspected || signsInPerUser() },
    ];
  }

  /* ── The conversation ──────────────────────────────────────────────── */

  /* Mirrors the caps the endpoint enforces (app/api/builder_core.py). The
     transcript is replayed on every turn, so one over-long reply used to make
     every later turn 422 — a conversation with no way out. */

  function sendTurn(text) {
    if (convBusy) return;
    var opening = !text && !conv.length;
    if (!text && !opening) return;
    if (!opening) conv = conv.concat([{ role: 'user', text: text }]);
    convBusy = true; convErr = null; convDraft = '';
    /* The panel as it stood when this turn was dispatched: a field the admin
       edits while it is in flight belongs to them, not to the reply. */
    var sentDraft = JSON.parse(JSON.stringify(draft));
    render();
    /* Through the shell — one implementation of the caps, the deadline and
       the typed failure, shared with every other builder. */
    BuilderShell.turn({
      url: TURN_API,
      message: text || '',
      body: {
        message: text || '',
        history: opening ? [] : conv.slice(0, -1),
        draft: {
          name: draft.name, transport: draft.transport, url: draft.url,
          command: draft.command, args: draft.args,
          auth_method: draft.auth_method, auth_secret_env: draft.auth_secret_env,
          scope: draft.scope, auth_decided: !!draft.auth_decided,
          introspected: !!draft.introspected,
          tool_names: (draft.tools || []).map(function (t) { return t.name; }),
        },
      },
    }).then(function (body) {
      conv = BuilderShell.trimHistory(
        conv.concat([{ role: 'assistant', text: BuilderShell.clipMsg(body.reply || '') }]));
      convEngine = body.engine || null;
      /* Applying a patch used to be a blind merge followed by a full repaint,
         so a reply landing while the author typed took their caret and, if it
         touched that field, their text. */
      var patch = body.patch || {};
      var applied = [], kept = [];
      Object.keys(patch).forEach(function (k) {
        var el = document.querySelector('[data-mcp-field="' + k + '"]');
        var mine = (el && document.activeElement === el) ||
          JSON.stringify(draft[k] === undefined ? null : draft[k]) !==
          JSON.stringify(sentDraft[k] === undefined ? null : sentDraft[k]);
        if (mine) { kept.push(k); return; }
        draft[k] = patch[k];
        applied.push(k);
      });
      convPatchNote = opening ? null : patchNote(applied, kept);
      persistDraft();
      syncProgress();
    }).catch(function (e) {
      if (e.kind === 'llm_unavailable') llmUnavailable = true;
      convErr = e.message || 'The assistant could not answer.';
      /* The author's own doing, not a failure to report back at them — the
         composer coming alive with their work in it says everything. */
      if (e.kind === 'stopped') convErr = null;
      // Hand the message back — it was cleared optimistically and, on a
      // failure, existed nowhere the author could retrieve it.
      if (text) {
        convDraft = text;
        if (conv.length && conv[conv.length - 1].role === 'user') conv = conv.slice(0, -1);
      }
    }).then(function () {
      // The shell clears its own timer.
      convBusy = false;
      render();
    });
  }

  /* ── Apps this server lists ─────────────────────────────────────────
     Linked apps used to be its own builder, and it was entirely downstream of
     this one: its empty state said "connect a source first, then come back",
     and its first step DETECTED the source rather than asking — falling back
     to "if there is exactly one, use that", which rendered "✓ Using" for a
     source it had picked by elimination.

     So it is offered HERE, where the source is being connected. It is not
     only here: /admin/linked-apps is the same panel over an already-connected
     source, for the day the job starts from the app list rather than from a
     connection form. Both hosts drive one implementation
     (`linked_apps_panel.js`) so "what does reading the list write" cannot
     have two answers.

     The section appears only when the server actually exposes a lister tool,
     so a source that lists no apps never sees it. */
  var appsPanel = null;

  /* The registry id a lister is read through, or '' when it has no row that a
     read can go through.

     A tool THIS builder registers carries `<source>__<name>` — `registerTool`
     supplies it. Editing a source registered another way is different: the id
     is whatever its registrar chose (the `agnes admin mcp` CLI writes
     `<source>.<exposed name>`, the API mints one when none is given), so an
     edit reads it off the row `openEdit` loaded. Rebuilding it from the name
     answered `mcp_tool_not_found` for every such source, on a button labelled
     "Read the app list".

     '' is also the answer for a tool that has no row YET — one the edit is only
     adding, or one switched on in Tools after Register, since the Tools section
     stays editable and `draft.enabled` no longer says what Save registered —
     and for a row that is disabled, which the materialize step skips (the read
     would report an upstream with no apps). */
  function listerToolId(name) {
    if (editing) {
      var row = editing.tools.filter(function (t) { return t.name === name; })[0];
      return row && row.enabled ? row.tool_id : '';
    }
    return savedId && registeredNames[name] ? builderToolId(savedId, name) : '';
  }

  /* The registry id THIS builder gives a tool it registers. Defined once because
     `registerTool` sends it and a create page's apps section reads through it. */
  function builderToolId(sourceId, name) { return sourceId + '__' + name; }

  function listerTools() {
    // A tool switched off in the Tools section is the admin's choice not to
    // use it, so it is not offered as the lister either.
    var on = (draft.tools || []).filter(function (t) {
      return draft.enabled[t.name] !== false;
    });
    // Ranked best-first, and a tool that writes is not in the list at all —
    // the panel owns that judgement so both hosts make the same one (#2154).
    var found = window.LinkedAppsPanel.listerCandidates(on);
    /* Once the source exists, only a lister with a row to read through is
       offered; offering the section for one that has none would fail on the
       first click. Before Register nothing is registered and the section shows
       its "register first" prompt instead. */
    return (editing || savedId)
      ? found.filter(function (c) { return listerToolId(c.name); })
      : found;
  }
  function hasLister() { return DATA_APPS_ENABLED && listerTools().length > 0; }

  function panel() {
    if (!appsPanel) {
      appsPanel = window.LinkedAppsPanel.create({
        sourceId: null,
        toolId: null,
        groups: function () { return draft.groups; },
        onChange: function () { render(); },
        idlePrompt: {
          head: 'Register the source first.',
          body: 'Reading the list needs the source to exist. Register it above and this section carries '
              + 'on from here — you stay on this page.',
        },
      });
    }
    /* Known here without a round trip: the id `registerTool` sent for a tool
       this builder created, the loaded row's own id for an edit. Stated on
       every call rather than once, because the Tools toggles and a fresh
       connection check change which listers are eligible after the panel was
       pointed — and a lister the admin switched off must not stay the one that
       Read goes through. The panel keeps its tool, and what it read, while the
       tool is still offered. */
    if (savedId) {
      appsPanel.sync(savedId, listerTools().map(function (c) {
        return { name: c.name, tool_id: listerToolId(c.name) };
      }));
    }
    return appsPanel;
  }

  /* ── Check connection ──────────────────────────────────────────────── */

  var secretRev = 0;

  function checkConnection() {
    if (checking) return;
    checking = true; checkErr = null;
    render();
    // The connection this probe goes over — what the switches below are decided
    // against. Whitespace is not part of it (fixing a trailing space in the URL is
    // not a different server), and it holds only fields the draft already persists,
    // never the secret value.
    var probedOver = JSON.stringify(connectionPayload(), function (k, v) {
      return typeof v === 'string' ? v.trim() : v;
    }) + '|secret-rev:' + secretRev;
    var probeBody = connectionPayload();
    if (draft.secret_value && draft.secret_value.trim()) probeBody.secret_value = draft.secret_value;
    postJson(SOURCES_API + '/preview-introspect', probeBody)
      .then(function (body) {
        var tools = (body && body.tools) || [];
        draft.tools = tools.map(function (t) {
          return {
            name: String(t.name || t),
            description: String(t.description || ''),
            // Kept, not dropped: this is what a passthrough row stores so an
            // agent knows the tool's arguments. The mapper used to keep only
            // name + description, which was fine while nothing here was
            // written and wrong the moment Save started registering tools.
            input_schema: (t && typeof t.input_schema === 'object' && t.input_schema) || null,
            // `readOnlyHint` as the server gave it: true, false, or absent.
            // Absent stays absent — it is not a claim of safety.
            read_only: (t && typeof t.read_only === 'boolean') ? t.read_only : null,
            /* Where that reading came from, which decides what the row is
               entitled to SAY. A live connection can tell "the server
               declared a write" from "the server declared nothing"; the
               stored `mutating` boolean the edit path reads back cannot. */
            read_only_origin: 'server',
          };
        });
        /* Read-only tools arrive ON; anything else arrives OFF and has to be
           chosen.

           Every tool used to arrive on, under a section that says "Turn off
           anything agents should not call" — so the sentence described a
           review nobody performs and the default did the opposite. The grant
           below is source-wide, and on a real instance the realistic group is
           Everyone, which made the fast path hand every user's agents every
           destructive tool the server offers. An unannotated tool arrives off
           for the same reason it registers as mutating: the server saying
           nothing is not the server saying it is safe.

           `=== true` and not `!== false`, so the default keeps its nerve on
           an absent annotation. Off is where an unmarked tool belongs; being
           CALLED a write is a separate claim, and `toolMark` below does not
           make it. */
        var before = draft.enabled || {};
        draft.enabled = {};
        draft.tools.forEach(function (t) { draft.enabled[t.name] = t.read_only === true; });
        /* A re-probe says what the server offers, not what anyone decided, so a
           tool keeps the switch it had. Rebuilding it from the probe turned every
           registered tool Off on a server that sends no read-only hints and Save
           then disabled them, and on any page it reverted the admin's own Off to
           On before Register granted it. Two things decide whether a switch is
           still theirs to keep:

             * the tool is one the source already has a row for (an edit page) — the
               switch is about that row, whichever connection is being probed;
             * the connection is the one the switch was decided against. Another
               server's tool of the same name was never marked read-only by THIS
               one, so it starts from the default above instead.

           Only a tool that is new gets the default. */
        var same = draft.probedKey === probedOver;
        var rowFor = function (name) {
          return editing && editing.tools.filter(function (r) { return r.name === name; })[0];
        };
        var shown = {};
        draft.tools.forEach(function (t) {
          shown[t.name] = true;
          var row = rowFor(t.name);
          if (before[t.name] !== undefined && (same || row)) draft.enabled[t.name] = before[t.name];
        });
        // The choice about a tool this probe did not list is not forgotten: it is
        // still there if a later probe lists the tool again. Nothing reads it while
        // the tool is not in `draft.tools`.
        Object.keys(before).forEach(function (name) {
          if (!shown[name] && (same || rowFor(name))) draft.enabled[name] = before[name];
        });
        draft.probedKey = probedOver;
        draft.introspected = true;
        // Nothing to call it yet? The host is the honest first guess, and the
        // admin is standing right here to correct it.
        if (!nameOk(draft.name) && draft.url) {
          // Through the identifier rule — the raw host ("mcp.example.com") is
          // exactly the value the API refuses.
          draft.name = toIdentifier(String(draft.url).replace(/^https?:\/\//, '').split('/')[0]);
        }
      })
      .catch(function (e) { checkErr = checkFailure(e.message); })
      .then(function () { checking = false; render(); });
  }

  /* ── Save ───────────────────────────────────────────────────────────
     The five steps, in the order they depend on each other, with the step
     named if one fails — "it didn't save" over a five-call sequence tells an
     admin nothing about which half of it happened.

     RESUMABLE, which is the part that is easy to get wrong: three of the steps
     run AFTER the source row exists, so a failure in one of them leaves a
     registered source and an error on screen. If Save then re-ran the whole
     sequence it would register a SECOND source — the admin's only recovery
     from "stored the secret but the grant failed" would be to create a
     duplicate. `savedId` remembers the row, so pressing Save again resumes
     from the step that failed.

     A grant that already exists answers 409, and for this sequence that is
     success: the end state Save is asking for is "this group can reach the
     source", and a 409 says it can. Treating it as a failure is what made the
     retry above unreachable even once the row was correct. */

  var savedId = null;
  /* The tool names that have a registry row because Save POSTed them on this
     page, recorded one by one as each registration succeeds. On a create page
     they are the only listers the apps section can read through once the source
     exists. */
  var registeredNames = {};
  /* True once the row exists. The builder used to leave the page the instant
     it did; it now stays when there are apps to catalogue, because that work
     needs the registered source and used to be a second builder. */
  var registered = false;
  var DATA_APPS_ENABLED = false;
  /* Set when this page opened on a source that already exists
     (`/admin/mcp-sources/<id>/edit`). Registering was a builder and revising
     was the detail page's own form, so the connection, the tool curation and
     the grants were entered in one vocabulary and changed in another. What
     `editing` holds is the state as the SERVER had it, so save can send the
     difference — a tool turned off has to be deleted, a group unpicked has to
     be revoked, and neither is expressible as "post everything again". */
  var editing = null;

  /* 409 from the source-wide grant is not one thing.
     `no_tools_registered` means the source has no ENABLED tool row to grant,
     so nothing was granted and the group has no access — a failure, and the
     one this builder can actually cause: turn every tool off, pick a group,
     Save. A blanket "409 means already granted" reported that as success, and
     re-enabling the tools later does not go back and grant anyone.
     (Already-granted is not a 409 on this endpoint at all — it answers 200
     with an `already` count. The swallow stays narrowed rather than deleted so
     an endpoint that later adds one does not break the resumable Save.) */
  function grantGroup(sourceId, group) {
    return postJson(SOURCES_API + '/' + encodeURIComponent(sourceId) + '/grants', { group_id: group.id })
      .catch(function (e) {
        var kind = e && e.detail && e.detail.error;
        if (e && e.status === 409 && kind !== 'no_tools_registered') return null;  // already granted
        throw e;
      });
  }

  function sourcePath(sourceId) {
    return SOURCES_API + '/' + encodeURIComponent(sourceId);
  }

  function setMemberAccess(sourceId, allowWrites) {
    return postJson(sourcePath(sourceId) + '/member-access', {
      group_ids: draft.groups.map(function (g) { return g.id; }),
      allow_writes: !!allowWrites,
    }, 'PUT');
  }

  function saveMemberAccess(sourceId) {
    var held = editing.memberAccess;
    var have = held.group_ids.slice().sort().join('\n');
    var want = draft.groups.map(function (g) { return g.id; }).sort().join('\n');
    if (held.enabled && have === want) return Promise.resolve(null);
    return setMemberAccess(sourceId, held.allow_writes);
  }

  function clientStillHeld() {
    return !!editing.hasOAuthClient && editing.url === draft.url.trim();
  }

  function needsSignIn() {
    return signsInPerUser() && !draft.introspected;
  }

  function signInUrl(sourceId) {
    return '/api/mcp/sources/' + encodeURIComponent(sourceId) + '/oauth/authorize?origin=admin';
  }

  function readyForSignIn(sourceId, hasClient) {
    if (!needsSignIn()) return Promise.resolve(false);
    if (hasClient) return Promise.resolve(true);
    return postJson(sourcePath(sourceId) + '/oauth/register', {})
      .then(function () { return true; })
      .catch(function () { return false; });
  }

  function leaveTo(sourceId, signIn) {
    window.location.href = signIn ? signInUrl(sourceId) : '/admin/mcp-sources/' + encodeURIComponent(sourceId);
  }

  /* Register one introspected tool so agents can actually call it.

     A source with no `tool_registry` rows exposes NOTHING: the MCP server
     builds its tool list from `list_by_mode('passthrough', enabled_only=True)`
     (app/api/mcp/tools_generator.py), so Save used to hand back a registered
     source with zero callable tools — while the Tools panel said "turn off
     anything agents should not call" and counted "N of M" on. The toggles
     described an outcome Save did not produce, in both directions.

     `tool_id` is deterministic (`<source>__<original name>`, the same
     composite the source detail page uses) so pressing Save twice cannot
     create a second row for one tool, and the 409 a re-register answers reads
     as done — the same end-state-not-error rule the grant step follows.

     `mode` is passthrough: the mode the toggle is ABOUT (callable by an
     agent). Materialize needs a schedule and a table, which this panel does
     not ask for; the source's own page still offers it. */
  function registerTool(sourceId, tool) {
    return postJson(TOOLS_API, {
      tool_id: builderToolId(sourceId, tool.name),
      source_id: sourceId,
      original_name: tool.name,
      exposed_name: tool.name,
      mode: 'passthrough',
      description: tool.description || null,
      input_schema: tool.input_schema || null,
      /* The server's own `readOnlyHint`, mapped onto `mutating`. Sending
         nothing meant every tool registered as non-mutating and the
         group-grant handed out write tools — the sibling registration path
         has always honoured this. An UNANNOTATED tool counts as mutating:
         "the server said nothing" is not "this is safe". */
      mutating: tool.read_only !== true,
      enabled: true,
    }).catch(function (e) {
      if (e && e.status === 409) return null;  // already registered — the end state we wanted
      throw e;
    });
  }

  function enabledTools() {
    return draft.tools.filter(function (t) { return draft.enabled[t.name] !== false; });
  }

  /* Revise an existing source. Every step is a diff against what the server
     had, because the create path's "post it all" would duplicate tool rows
     and could never remove anything. */
  function saveEdit() {
    saving = true; saveErr = null;
    render();
    var id = editing.id;
    var wanted = enabledTools();
    var wantedNames = {};
    wanted.forEach(function (t) { wantedNames[t.name] = true; });
    var haveNames = {};
    editing.tools.forEach(function (t) { haveNames[t.name] = t.tool_id; });
    // What the admin can see. A registered tool that a re-check no longer lists
    // is not on screen, so nothing was decided about it and Save leaves it alone.
    var shownNames = {};
    (draft.tools || []).forEach(function (t) { shownNames[t.name] = true; });

    postJson(SOURCES_API + '/' + encodeURIComponent(id), {
      name: draft.name.trim(), scope: sourceScope(),
      transport: draft.transport,
      url: draft.transport === 'stdio' ? null : draft.url.trim(),
      command: draft.transport === 'stdio' ? draft.command.trim() : null,
      args: draft.transport === 'stdio' ? draft.args : [],
      auth_method: draft.auth_method || null,
      auth_secret_env: draft.auth_secret_env || null,
    }, 'PUT')
      .then(function () {
        if (!draft.secret_value.trim()) return null;
        return postJson(SOURCES_API + '/' + encodeURIComponent(id) + '/secret',
                        { value: draft.secret_value }, 'PUT');
      })
      .then(function () {
        // Tools the admin turned on that the server does not have AT ALL. A
        // registered-but-disabled one is re-enabled below, not re-created.
        var added = wanted.filter(function (t) { return haveNames[t.name] === undefined; });
        if (!added.length) return null;
        return Promise.all(added.map(function (t) { return registerTool(id, t); }));
      })
      .then(function () {
        /* Tools the admin turned OFF are DISABLED, not deleted.
           
           The toggle reads "✓ On / Off", which is the vocabulary of a
           reversible switch — and the detail page offers exactly that for the
           same row. Deleting instead threw away the exposed-name override,
           the description and the input schema, with no confirmation and no
           undo, for someone doing the cautious thing. Disabling takes the
           tool out of the callable set just as completely. */
        var off = editing.tools.filter(function (t) { return t.enabled && shownNames[t.name] && !wantedNames[t.name]; });
        var on = editing.tools.filter(function (t) { return !t.enabled && wantedNames[t.name]; });
        if (!off.length && !on.length) return null;
        return Promise.all(off.map(function (t) {
          return postJson(TOOLS_API + '/' + encodeURIComponent(t.tool_id), { enabled: false }, 'PUT')
            .catch(function (e) { if (e && e.status === 404) return null; throw e; });
        }).concat(on.map(function (t) {
          return postJson(TOOLS_API + '/' + encodeURIComponent(t.tool_id), { enabled: true }, 'PUT')
            .catch(function (e) { if (e && e.status === 404) return null; throw e; });
        })));
      })
      .then(function () {
        if (signsInPerUser() && draft.groups.length) return saveMemberAccess(id);
        var have = {};
        editing.groups.forEach(function (g) { have[g.id] = true; });
        var add = draft.groups.filter(function (g) { return !have[g.id]; });
        if (!add.length) return null;
        return Promise.all(add.map(function (g) { return grantGroup(id, g); }));
      })
      .then(function () {
        var wantG = {};
        draft.groups.forEach(function (g) { wantG[g.id] = true; });
        var revoke = editing.groups.filter(function (g) { return !wantG[g.id]; });
        if (!revoke.length) return null;
        return Promise.all(revoke.map(function (g) {
          return api(SOURCES_API + '/' + encodeURIComponent(id) + '/grants/' + encodeURIComponent(g.id),
                     { method: 'DELETE' })
            .catch(function (e) { if (e && e.status === 404) return null; throw e; });
        }));
      })
      .then(function () {
        if (draft.groups.length || !editing.memberAccess.enabled) return null;
        return api(sourcePath(id) + '/member-access', { method: 'DELETE' });
      })
      .then(function () { return readyForSignIn(id, clientStillHeld()); })
      .then(function (signIn) { leaveTo(id, signIn); })
      .catch(function (e) {
        saveErr = (e && e.message) || 'Could not save the changes.';
        saving = false;
        render();
      });
  }

  /* What pressing the primary will actually do, on the primary.

     It said "Register source" while the act was "register, and let every
     agent these groups' members build call these tools" — the widest thing
     the page does, named nowhere in the moment of doing it. The counts come
     from the same two selections the button commits, so it cannot describe a
     different registration than the one it performs. */
  function registerLabel() {
    var tools = enabledTools();
    if (needsSignIn()) return 'Register and sign in';
    if (!draft.groups.length || !tools.length) return 'Register source';
    /* Declared writes and unmarked tools are counted apart, because they are
       different facts and the button used to merge them into one. A server
       that publishes no annotations at all — the common case — had every one
       of its tools counted under "can write", so the button asserted
       something the server never said, at the moment of committing it. */
    var writes = tools.filter(function (t) { return t.read_only === false; }).length;
    var unmarked = tools.filter(function (t) { return t.read_only !== true && t.read_only !== false; }).length;
    var who = draft.groups.length === 1 ? draft.groups[0].name : draft.groups.length + ' groups';
    var notes = [];
    if (writes) notes.push(writes + ' can write');
    if (unmarked) notes.push(unmarked + ' unmarked');
    return 'Register and give ' + who + ' ' + tools.length + ' tool' + (tools.length === 1 ? '' : 's') +
      (notes.length ? ' (' + notes.join(', ') + ')' : '');
  }

  function save() {
    if (saving || !canSave()) return;
    if (editing) return saveEdit();
    saving = true; saveErr = null;
    render();
    var body = Object.assign({ name: draft.name.trim(), enabled: true, scope: sourceScope() },
                             connectionPayload());
    if (signsInPerUser() && draft.groups.length) {
      body.member_access_group_ids = draft.groups.map(function (g) { return g.id; });
    }
    var resumed = !!savedId;
    var step = savedId
      ? Promise.resolve({ id: savedId })
      : postJson(SOURCES_API, body).then(function (res) { savedId = res.id; return res; });
    step
      .then(function (res) {
        if (!draft.secret_value.trim()) return null;
        return api(SOURCES_API + '/' + encodeURIComponent(res.id) + '/secret', {
          method: 'PUT', headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ value: draft.secret_value }),
        }).catch(function (e) { throw new Error('Registered, but storing the secret failed: ' + e.message); });
      })
      .then(function () {
        // Before the grants: a group pointed at a source with no callable
        // tools has been given nothing.
        var wanted = enabledTools();
        if (!wanted.length) return null;
        /* Every registration is waited for before a failure is reported. Promise.all
           rejects on the first one, and the others keep running: a success that
           landed after the failure repaint would not be drawn until something else
           repainted, leaving a lister that has a row hidden. So each outcome is
           captured, and the first failure is thrown once they have all settled. */
        return Promise.all(wanted.map(function (t) {
          return registerTool(savedId, t)
            .then(function () { registeredNames[t.name] = true; return null; })
            .catch(function (e) { return e || new Error('unknown error'); });
        })).then(function (outcomes) {
          var failure = outcomes.filter(Boolean)[0];
          if (failure) throw new Error('Registered, but adding the tools failed: ' + failure.message);
        });
      })
      .then(function () {
        if (!draft.groups.length || (signsInPerUser() && !resumed)) return null;
        var granting = signsInPerUser()
          ? setMemberAccess(savedId, false)
          : Promise.all(draft.groups.map(function (g) { return grantGroup(savedId, g); }));
        return granting.catch(function (e) {
          throw new Error('Registered, but granting access failed: ' + e.message);
        });
      })
      .then(function () { return readyForSignIn(savedId, false); })
      .then(function (signIn) {
        /* Clear the draft on the same tick it commits, BEFORE the redirect.
           Persisting without this meant the next "+ Add → Connect an MCP
           source" resumed a source that was already registered — endpoint and
           tool curation prefilled — and Save then attempted a duplicate
           registration. A builder that keeps a draft owns discarding it. */
        discardDraft();
        registered = true;
        if (hasLister()) {
          // There is a second thing to do here and it needs the row that was
          // just created. Staying is the whole point of folding the linked-apps
          // builder in: no redirect, no "now go to the other page".
          saving = false;
          collapsed.apps = false;
          render();
          var host = mount.querySelector('[data-sec="apps"]');
          if (host && host.scrollIntoView) host.scrollIntoView({ block: 'center' });
          return;
        }
        leaveTo(savedId, signIn);
      })
      .catch(function (e) {
        saveErr = (e.message || 'Could not register the source.') +
                  (savedId ? ' The source is registered — press Save again to finish the rest.' : '');
        saving = false;
        render();
      });
  }

  function done() {
    // Not while the apps panel is reading or saving a mapping: its rows are the
    // previous read's and a save can re-key them. `publish()` refuses too.
    if (saving || panel().state().busy) return;
    var leave = function () {
      window.location.href = '/admin/mcp-sources/' + encodeURIComponent(savedId);
    };
    if (!panel().chosen().length) return leave();
    saving = true; saveErr = null;
    render();
    panel().publish().then(function (failures) {
      if (failures.length) {
        /* Named, on this page, instead of carried silently through a redirect:
           a grant that did not land is the difference between "shared" and
           "invisible", and the admin is the only one who can retry it. */
        saveErr = 'The source is registered. These grants did not land: ' + failures.join('; ');
        saving = false;
        render();
        return;
      }
      leave();
    });
  }

  /* Mirrors `is_safe_identifier` in src/sql_safe.py — the source name becomes
     a DuckDB identifier, so the API refuses anything else. The page did not
     know that: the placeholder read "Acme CRM", the post-check auto-fill used
     the URL host, and both are refused AFTER the click, in the sync engine's
     vocabulary. tests/test_mcp_builder_name_rule.py keeps the two in step. */
  var NAME_RE = /^[A-Za-z_][A-Za-z0-9_]{0,63}$/;
  function nameOk(n) { return NAME_RE.test((n || '').trim()); }
  /* Turn anything into a name the API will take: lowercase, non-alphanumerics
     to underscores, digits pushed off the front. */
  function toIdentifier(raw) {
    var v = String(raw || '').toLowerCase().replace(/[^a-z0-9]+/g, '_').replace(/^_+|_+$/g, '');
    if (!v) return '';
    if (/^[0-9]/.test(v)) v = 'mcp_' + v;
    return v.slice(0, 64);
  }

  function canSave() {
    if (!nameOk(draft.name)) return false;
    if (signsInPerUser()) return draft.transport !== 'stdio' && !!draft.url.trim();
    if (!draft.introspected) return false;   // a source with no tools exposes nothing
    return draft.transport === 'stdio' ? !!draft.command.trim() : !!draft.url.trim();
  }
  /* What Register source is waiting for, from the same predicates that
     disable it — so the button and its explanation cannot name different
     things. The button rendered `disabled` from first paint with nothing
     saying why. */
  function saveBlocker() {
    if (!draft.name.trim()) return 'Add a name first — letters, digits and underscores.';
    if (!nameOk(draft.name)) {
      return 'The name becomes a database identifier: letters, digits and underscores only, ' +
        'starting with a letter. Try "' + (toIdentifier(draft.name) || 'acme_crm') + '".';
    }
    if (signsInPerUser() && draft.transport === 'stdio') {
      return 'OAuth sign-in needs an HTTP or SSE endpoint — a stdio server cannot redirect a browser.';
    }
    if (draft.transport === 'stdio') {
      if (!draft.command.trim()) return 'Add the command to run first.';
    } else if (!draft.url.trim()) {
      return 'Add the endpoint URL first.';
    }
    /* Registering before checking produced a source with no tools: enabled,
       granted, and unable to answer anything. */
    if (!draft.introspected && !signsInPerUser()) {
      return 'Check the connection first — until Agnes has read the tool list there is nothing to register.';
    }
    return '';
  }

  /* ── Groups picker ─────────────────────────────────────────────────── */

  function loadGroups() {
    if (groups !== null) return Promise.resolve();
    return api(GROUPS_API).then(function (body) {
      groups = (Array.isArray(body) ? body : (body && body.groups) || []).map(function (g) {
        return { id: String(g.id || g.name), name: String(g.name || g.id), members: g.member_count };
      });
      groupsErr = false;
    }).catch(function () { groups = null; groupsErr = true; });
  }

  function groupPicked(id) {
    return draft.groups.some(function (g) { return g.id === id; });
  }

  function toggleGroup(id) {
    if (groupPicked(id)) {
      draft.groups = draft.groups.filter(function (g) { return g.id !== id; });
    } else {
      var found = (groups || []).filter(function (g) { return g.id === id; })[0];
      if (found) draft.groups = draft.groups.concat([{ id: found.id, name: found.name }]);
    }
    renderPickerRows();
  }

  function pickerMatches() {
    var q = (pickerQuery || '').trim().toLowerCase();
    if (!q) return groups || [];
    return (groups || []).filter(function (g) { return g.name.toLowerCase().indexOf(q) >= 0; });
  }

  function pickerRowsHtml() {
    if (groupsErr) return '<p class="ag-emptyrows">Could not load the groups — try reloading.</p>';
    if (groups === null) return '<p class="ag-emptyrows">Loading…</p>';
    var rows = pickerMatches();
    if (!rows.length) {
      return '<p class="ag-emptyrows">' + (groups.length
        ? 'Nothing matches that.'
        : 'No groups yet — make one in <a href="/admin/access">Access</a>.') + '</p>';
    }
    return rows.map(function (g) {
      var on = groupPicked(g.id);
      return '<div class="ag-row">' +
        '<div class="ag-row-body">' +
          '<div class="ag-row-name">' + esc(g.name) + '</div>' +
          (typeof g.members === 'number'
            ? '<div class="ag-row-desc">' + g.members + (g.members === 1 ? ' member' : ' members') + '</div>'
            : '') +
        '</div>' +
        '<button type="button" class="ag-tglbtn' + (on ? ' on' : '') + '" data-mcp-pick="' + esc(g.id) + '">' +
          (on ? '✓ Added' : '+ Add') + '</button>' +
      '</div>';
    }).join('');
  }

  function pickerHtml() {
    if (!pickerOpen) return '';
    return window.BuilderShell.picker({
      key: 'mcp-groups',
      title: 'Who can use these tools',
      sub: 'Granting a group means every agent its members build can call this server. That is the widest thing you do here.',
      searchPlaceholder: 'Search groups…',
      query: pickerQuery,
      shown: groups === null ? 0 : pickerMatches().length,
      total: groups === null ? 0 : groups.length,
      rows: pickerRowsHtml(),
      foot: 'Groups are managed in <a href="/admin/access">Access</a>.',
    });
  }

  function renderPicker() {
    var host = document.getElementById('mcp-picker');
    if (host) host.innerHTML = pickerHtml();
  }
  function renderPickerRows() {
    var el = document.querySelector('[data-rows="mcp-groups"]');
    if (!el) { renderPicker(); return; }
    el.innerHTML = pickerRowsHtml();
    var cnt = document.querySelector('[data-count="mcp-groups"]');
    if (cnt && groups !== null) cnt.textContent = pickerMatches().length + ' of ' + groups.length;
  }
  function openPicker() {
    pickerOpen = true; pickerQuery = '';
    renderPicker();
    loadGroups().then(function () { if (pickerOpen) renderPickerRows(); });
    var box = document.querySelector('[data-ag-search="mcp-groups"]');
    if (box) box.focus();
  }
  function closePicker() {
    if (!pickerOpen) return;
    pickerOpen = false;
    render();
  }

  /* ── Panel sections ────────────────────────────────────────────────── */

  function segHtml(name, items, current) {
    return '<div class="ag-chips" role="group">' + items.map(function (it) {
      var on = it.id === current;
      return '<button type="button" class="ag-chip' + (on ? ' on' : '') + '" ' +
        'data-mcp-seg="' + esc(name) + '" data-mcp-val="' + esc(it.id) + '" ' +
        'aria-pressed="' + on + '">' + esc(it.label) +
        (it.hint ? ' <span class="ag-sec-note">' + esc(it.hint) + '</span>' : '') + '</button>';
    }).join('') + '</div>';
  }

  function field(label, key, placeholder, note) {
    return '<label class="ag-field"><span>' + esc(label) +
        (note ? ' <em>— ' + esc(note) + '</em>' : '') + '</span>' +
      '<input type="text" data-mcp-field="' + esc(key) + '" value="' + esc(draft[key] || '') + '" ' +
        'placeholder="' + esc(placeholder || '') + '" autocomplete="off" spellcheck="false"></label>';
  }

  function connectionBody() {
    var addr = draft.transport === 'stdio'
      ? field('Command', 'command', 'npx', 'the executable the subprocess runs') +
        '<label class="ag-field"><span>Arguments <em>— one per line</em></span>' +
          '<textarea rows="3" data-mcp-field="args" placeholder="-y&#10;@acme/crm-mcp">' +
          esc((draft.args || []).join('\n')) + '</textarea></label>'
      : field('Endpoint URL', 'url', 'https://mcp.example.com/sse');
    return segHtml('transport', TRANSPORTS, draft.transport) + addr +
      field('Name', 'name', 'acme_crm', 'what it is called in the source list');
  }

  function authBody() {
    var body = segHtml('auth_method', AUTH, draft.auth_method);
    if (draft.auth_method === 'bearer') {
      body += field('Token variable', 'auth_secret_env', 'DATABRICKS_TOKEN',
                    'the NAME of the variable, never the token') +
        '<label class="ag-field"><span>Token <em>— stored in the vault, never shown again</em></span>' +
          '<input type="password" data-mcp-field="secret_value" value="' + esc(draft.secret_value) + '" ' +
            'placeholder="paste the token" autocomplete="off"></label>' +
        '<div class="ag-note">The token goes to the vault on Save and is never rendered back. ' +
        'The variable name is what the source stores and what you will see afterwards.</div>';
    } else if (draft.auth_method === 'oauth') {
      body += '<div class="ag-note">Each analyst connects their own account in the browser. ' +
        'Saving registers the OAuth client and takes you to the sign-in page. A server that does not ' +
        'register clients on its own is set up by hand on the source page.</div>';
    } else {
      body += '<div class="ag-note">Nothing is sent with the connection. Fine for a server ' +
        'that is already reachable only from inside your network.</div>';
    }
    return body;
  }

  /* What the row may say about a tool, and on whose authority.

     The whole safety decision used to rest on an admin eyeballing an unmarked
     list, so the row was given a badge — and the badge then said "writes"
     about every tool that had not declared itself read-only. Most public MCP
     servers publish no `annotations` at all, so the common case was Agnes
     asserting a write the server never mentioned, right next to a tooltip
     admitting it ("Unmarked tools count as writes"). An admin who reads
     `read_wiki_contents · writes` either stops believing the badge or turns
     the tool off for a reason that is not true.

     Three states, because the annotation has three:

       read_only === true    the server vouches for it     no badge,   arrives on
       read_only === false   the server declares a write   "writes",   arrives off
       read_only absent      the server said nothing       "unmarked", arrives off

     Only the LABEL is three-valued. Unmarked stays off, and registers as
     `mutating`, exactly as before — the third state is not a third permission,
     and treating silence as safety is the bug this must not introduce.

     `read_only_origin` is the honest asterisk. On the edit path `read_only` is
     reconstructed from the stored `mutating` boolean, which cannot tell a
     declared write from an unmarked tool, so that path says "writes" — the
     conservative reading — and its tooltip admits which of the two it is
     unable to distinguish. */
  function toolMark(t) {
    if (t.read_only === true) return null;
    // The origin is read BEFORE the value, because on the edit path the value
    // is a reconstruction: `false` there means "stored as write-capable", not
    // "the server declared a write", and only this branch knows the difference.
    if (t.read_only_origin === 'registered') {
      return {
        cls: 'mcp-writes', text: 'writes',
        title: 'Registered as write-capable. What is stored is one flag, so it cannot say whether the ' +
          'server declared a write or declared nothing at all — Agnes took the safer reading.',
      };
    }
    if (t.read_only === false) {
      return {
        cls: 'mcp-writes', text: 'writes',
        title: 'The server declares this tool can change data on it (readOnlyHint is false).',
      };
    }
    return {
      cls: 'mcp-unmarked', text: 'unmarked',
      title: 'The server said nothing about this tool — it declares no readOnlyHint. Agnes does not ' +
        'read silence as safety, so it starts off. Turn it on if you know what it does.',
    };
  }

  function toolsBody() {
    if (signsInPerUser() && !draft.introspected) {
      return '<div class="ag-slot">' +
          '<p class="ag-slot-head">Listed after you sign in.</p>' +
          '<p class="ag-slot-body">This server answers only to a signed-in account, so Agnes cannot read ' +
          'its tools before you sign in. Saving takes you to its sign-in page; when you come back, Agnes ' +
          'lists its tools and gives them to the groups below.</p>' +
        '</div>';
    }
    var check = '<button type="button" class="ag-addrow" data-mcp-check' +
      (checking ? ' disabled' : '') + '>' +
      (checking ? 'Connecting…' : (draft.introspected ? 'Check again' : '+ Check connection')) + '</button>';
    if (checkErr) {
      check += '<div class="ag-note ag-note--err">' + esc(checkErr) + '</div>';
    }
    if (!draft.introspected) {
      return '<div class="ag-slot">' +
          '<p class="ag-slot-head">Nothing checked yet.</p>' +
          '<p class="ag-slot-body">Agnes dials the server and lists what it exposes. ' +
          'Nothing is saved by checking — it is how you see the tools before agreeing to any of them.</p>' +
        '</div>' + check;
    }
    if (!draft.tools.length) {
      return '<div class="ag-slot">' +
          '<p class="ag-slot-head">Connected, but it exposes no tools.</p>' +
          '<p class="ag-slot-body">The server answered and listed nothing. Registering it is allowed ' +
          'and gives agents nothing to call.</p>' +
        '</div>' + check;
    }
    var rows = draft.tools.map(function (t) {
      var on = draft.enabled[t.name] !== false;
      var m = toolMark(t);
      var mark = m
        ? ' <span class="' + m.cls + '" title="' + esc(m.title) + '">' + esc(m.text) + '</span>'
        : '';
      return '<div class="ag-row">' +
        '<div class="ag-row-body">' +
          '<div class="ag-row-name">' + esc(t.name) + mark + '</div>' +
          (t.description ? '<div class="ag-row-desc">' + esc(t.description) + '</div>' : '') +
        '</div>' +
        '<button type="button" class="ag-tglbtn' + (on ? ' on' : '') + '" ' +
          'data-mcp-tool="' + esc(t.name) + '">' + (on ? '✓ On' : 'Off') + '</button>' +
      '</div>';
    }).join('');
    return '<div class="ag-rows">' + rows + '</div>' + check;
  }

  /* Groups holding SOME of this source's tools but not all.

     They were excluded from the list entirely, so the section printed its
     categorical "Nobody yet — registered and unreachable" over a source a
     group could already reach, six inches under a progress line saying so.
     They are shown, and not removable from here: this builder grants and
     revokes source-wide, and offering a Remove that would silently widen its
     meaning to "revoke the tools they do have" is worse than not offering it. */
  function partialRows() {
    if (!editing || !editing.partialGroups.length) return '';
    var byId = {};
    (groups || []).forEach(function (g) { byId[g.id] = g.name; });
    return '<div class="ag-rows">' + editing.partialGroups.map(function (gid) {
      return '<div class="ag-row">' +
        '<div class="ag-row-body">' +
          '<div class="ag-row-name">' + esc(byId[gid] || gid) + '</div>' +
          '<div class="ag-row-desc">Has some of this source\'s tools, not all — granted per tool. ' +
            'Change it on the source page.</div>' +
        '</div>' +
      '</div>';
    }).join('') + '</div>';
  }

  function accessBody() {
    var later = needsSignIn()
      ? '<p class="ag-slot-body">These groups get the source\'s tools as soon as they are listed after ' +
        'sign-in, and can connect their own accounts from Settings › Connections. Tools that change data are ' +
        'allowed per tool on the source page.</p>'
      : '';
    var rows = draft.groups.length
      ? '<div class="ag-rows">' + draft.groups.map(function (g) {
          return '<div class="ag-row">' +
            '<div class="ag-row-body"><div class="ag-row-name">' + (window.AgnesKindGlyph ? window.AgnesKindGlyph.groupGlyph() : '') + esc(g.name) + '</div></div>' +
            '<button type="button" class="ag-tglbtn ag-tglbtn--rm" data-mcp-unpick="' + esc(g.id) + '">Remove</button>' +
          '</div>';
        }).join('') + '</div>'
      : (editing && editing.partialGroups.length)
      ? ''
      : everyoneByDefault()
      ? '<div class="ag-slot">' +
          '<p class="ag-slot-head">Everyone, unless you choose groups.</p>' +
          '<p class="ag-slot-body">A source that signs people in is shared with everyone when it is registered: ' +
          'they see it under Settings › Connections, connect their own accounts and get its read-only tools. Tools ' +
          'that change data stay off until you allow them on the source page. Add groups to share it with ' +
          'them instead.</p>' +
        '</div>'
      : '<div class="ag-slot">' +
          '<p class="ag-slot-head">Nobody yet.</p>' +
          '<p class="ag-slot-body">Until you grant a group, this source is registered and unreachable — ' +
          'which is the safe state to save in if you are not sure.</p>' +
        '</div>';
    return later + rows + partialRows() + '<button type="button" class="ag-addrow" data-mcp-openpick>+ Add groups</button>';
  }

  function toolSummary() {
    if (!draft.introspected) return signsInPerUser() ? 'after sign-in' : 'not checked';
    return enabledTools().length + ' of ' + draft.tools.length;
  }

  function progressHtml() {
    /* Once the row exists the slots are history: an admin looking at a
       registered source does not need to be told what is "still to settle",
       and the line would sit there naming fields that are now saved. */
    if (editing) {
      var extra = editing.partialGroups.length
        ? editing.partialGroups.length + ' group' + (editing.partialGroups.length > 1 ? 's have' : ' has') +
          ' access to some of its tools but not all — saving leaves those alone'
        : 'change what you need and save';
      return '<div class="ag-prog">' +
        '<span class="ag-prog-n">Registered</span>' +
        '<span class="ag-prog-t">' + esc(extra) + '</span>' +
      '</div>';
    }
    if (registered) {
      return '<div class="ag-prog">' +
        '<span class="ag-prog-n">Registered</span>' +
        '<span class="ag-prog-t">the source is live — finish below, then press Done</span>' +
      '</div>';
    }
    var slots = localSlots();
    if (!slots.length) return '';
    var known = slots.filter(function (s) { return s.known; }).length;
    var open = slots.filter(function (s) { return !s.known; });
    /* The NEXT thing, not every open thing. Spelled out in full this line
       read "still to settle: where it lives, how it authenticates, a name,
       which tools to expose" — which does not fit the pane, so it truncated
       mid-word and lost the sentence. The full list is the tooltip. And DONE
       gets its own state: a count that has run out is not the same claim as
       "this is ready to register". */
    var done = !open.length;
    var full = open.length
      ? 'Still open: ' + open.map(function (s) { return s.label; }).join(', ')
      : 'Nothing left to settle.';
    return '<div class="ag-prog' + (done ? ' ag-prog--done' : '') + '" title="' + esc(full) + '">' +
      (done ? window.BuilderShell.TICK_SVG : '') +
      '<span class="ag-prog-n">' + (done ? 'Ready' : known + ' of ' + slots.length) + '</span>' +
      '<span class="ag-prog-t">' + (done
        ? 'nothing left to settle'
        : 'next: ' + esc(open[0].label)) + '</span>' +
    '</div>';
  }

  function panelHtml() {
    var sec = window.BuilderShell.section;
    return (saveErr ? '<div class="ag-note ag-note--err">' + esc(saveErr) + '</div>' : '') +
      sec({
        key: 'connection', no: 1, title: 'Connection', note: 'where it lives',
        collapsed: !!collapsed.connection,
        sub: 'How Agnes reaches the server. Paste these from wherever the server is documented — nothing here is guessable.',
        summary: (draft.transport === 'stdio' ? draft.command : draft.url) || 'not set',
        body: connectionBody(),
      }) +
      sec({
        key: 'auth', no: 2, title: 'Authentication', note: 'how it proves who we are',
        collapsed: !!collapsed.auth,
        sub: 'What the connection carries. A token is stored in the vault; the source keeps only the variable name.',
        summary: draft.auth_method ? (draft.auth_method === 'bearer' ? 'bearer' : 'oauth') : 'none',
        body: authBody(),
      }) +
      sec({
        key: 'tools', no: 3, title: 'Tools', note: 'what it exposes',
        collapsed: !!collapsed.tools,
        sub: editing
          ? 'What this source exposes. A tool marked "writes" is registered as write-capable — either the ' +
            'server declared that, or it declared nothing and Agnes took the safer reading.'
          : 'What the server actually offers, read from the server itself. Tools the server vouches for as ' +
            'read-only are on. Tools it declares can write, and tools it says nothing about, are off until ' +
            'you turn them on.',
        summary: toolSummary(),
        body: toolsBody(),
      }) +
      sec({
        key: 'access', no: 4, title: 'Access', note: 'who may call them',
        collapsed: !!collapsed.access,
        sub: 'Granting a group means every agent its members build can call these tools.',
        summary: draft.groups.length ? draft.groups.length + ' group' + (draft.groups.length === 1 ? '' : 's')
          : everyoneByDefault() ? 'Everyone' : 'nobody',
        body: accessBody(),
      }) +
      (hasLister() ? sec({
        key: 'apps', no: 5, title: 'Apps this server lists', note: 'what it can publish',
        collapsed: !!collapsed.apps,
        sub: 'This server exposes a tool that lists apps hosted elsewhere. Agnes can catalog them and ' +
             'publish them into the Library for the groups you granted above. You can also come back to ' +
             'this later from Publish apps, without reopening the connection.',
        summary: panel().summary(),
        body: panel().html(),
      }) : '');
  }

  /* What an MCP source IS, at the head of the transcript — the same block in
     the same position as /skills, /agents and the package builder. It was a
     four-line paragraph in the configuration header, under a title, a
     subtitle and a progress line. */
  /* `tools` from the canonical set (macros/_icon.html) — the glyph this UI
     already uses for the tool-server idea, in the rail's "Take Agnes to your
     tools" and on /profile. Transcribed rather than imported because this is
     a JS component; keep it byte-equal to the macro. */
  var ABOUT_ICO = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" ' +
    'stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">' +
    '<path d="M14.7 6.3a4 4 0 0 0-5.4 5.4L3 18l3 3 6.3-6.3a4 4 0 0 0 5.4-5.4l-2.6 2.6-2.4-.6-.6-2.4z"/></svg>';

  function aboutHtml() {
    return window.BuilderShell.about({
      iconSvg: ABOUT_ICO,
      html: '<p>An <strong>MCP source</strong> is an outside tool server Agnes dials on your behalf — a CRM, ' +
        'a ticket tracker, a docs search. The tools you approve become callable by agents, and by analysts ' +
        'in Claude Code, for the groups you grant.</p>',
    });
  }

  function leftHtml() {
    var opening = editing
      // Editing: the four things are already answered, and repeating the
      // registration script here would read as though nothing had been done.
      ? 'This source is registered. Change the endpoint, its authentication, which tools are ' +
        'exposed or who may call them — tell me what should be different, or edit the panel directly.'
      : 'Connecting a tool server takes four things: where it lives, how it authenticates, ' +
        'which of its tools to expose, and who may call them. Tell me what you are connecting.';
    var rows = conv.length ? conv : (convBusy ? [] : [{ role: 'assistant', text: opening }]);
    /* With no model configured the page used to render a greeting, a red
       error under it, and a live composer + chips — every one of which failed
       identically. One standing notice instead. */
    var notice = llmUnavailable
      ? '<div class="ag-note ag-note--warn">No AI credential is configured, so the assistant cannot ' +
        'draft anything. Fill the configuration on the right by hand — Register source works normally.</div>'
      : window.BuilderShell.engineNotice(convEngine);
    return notice +
      window.BuilderShell.conversation({
        // Replies as markdown, the author's own rows as typed.
        id: 'mcp-conv', rows: window.BuilderShell.replies(llmUnavailable && !conv.length ? [] : rows), busy: convBusy,
        busyText: conv.length ? 'Thinking…' : 'Getting started…',
        about: aboutHtml(),
        err: llmUnavailable ? null : convErr,
      }) +
      (convPatchNote && !convBusy ? '<p class="sk-patch-note">' + esc(convPatchNote) + '</p>' : '') +
      window.BuilderShell.composer({
        kind: 'create', value: convDraft,
        /* `busy` while a turn runs — Send becomes Stop (every builder routes
           through BuilderShell.turn, so every one of them can be got out
           of). `readonly`, not `locked`, with no model: a disabled textarea
           is unselectable in Chrome, so a restored message would be visible
           and uncopyable. */
        state: convBusy ? 'busy' : (llmUnavailable ? 'readonly' : 'idle'),
        placeholder: llmUnavailable
          ? 'No AI is configured here — fill the configuration on the right by hand.'
          : (editing ? 'Tell me what should change…' : 'Tell me what you are connecting…'),
        chips: (convBusy || llmUnavailable || !startersApply()) ? [] : STARTERS,
        prefillChips: true,
      });
  }

  function render() {
    if (!mount) return;
    /* See BuilderShell.keepCfgScroll — a full rebuild would otherwise send
       the configuration column back to the top on every re-render. */
    window.BuilderShell.keepCfgScroll('mcp-steps', function () {
    mount.innerHTML =
      window.BuilderShell.head({
        backLabel: backTarget.label,
        title: editing ? (draft.name || 'MCP source') : (draft.name || 'New MCP source'),
        titleHtml: editing
          ? '<h2 id="mcp-title">' + esc(draft.name || 'MCP source') +
            ' <span class="ag-title-mode">— editing</span></h2>'
          : null,
        titleId: 'mcp-title',
        actionsId: 'mcp-actions',
        actions: editing
          ? '<a class="cc-btn" href="/admin/mcp-sources/' + esc(editing.id) + '">Cancel</a>' +
            '<button type="button" class="cc-btn cc-btn--primary" id="mcp-save"' +
            (canSave() && !saving ? '' : ' disabled title="' + esc(saveBlocker() || 'Saving…') + '"') + '>' +
            (saving ? 'Saving…' : (needsSignIn() ? 'Save and sign in' : 'Save changes')) + '</button>'
          : registered
          ? '<button type="button" class="cc-btn cc-btn--primary" id="mcp-done"' +
            (saving || panel().state().busy ? ' disabled' : '') + '>' + (saving ? 'Sharing…' : 'Done') + '</button>'
          : '<button type="button" class="cc-btn cc-btn--primary" id="mcp-save"' +
            (canSave() && !saving ? '' : ' disabled title="' + esc(saveBlocker() || 'Saving…') + '"') + '>' +
            (saving ? 'Registering…' : esc(registerLabel())) + '</button>',
      }) +
      window.BuilderShell.workspace({
        left: leftHtml(),
        cfgTitle: 'Configuration',
        cfgSub: 'everything this source is, editable by hand',
        /* How much of the source is still unsettled. The definition that
           used to sit under it is at the head of the transcript now — see
           aboutHtml. */
        cfgAside: '<div id="mcp-prog-host">' + progressHtml() + '</div>',
        cfgBodyId: 'mcp-steps',
        cfg: panelHtml(),
      }) +
      '<div id="mcp-picker"></div>';
    });
    renderPicker();
    document.body.classList.add('ag-building');
  }

  /* ── Events ────────────────────────────────────────────────────────── */

  function wire() {
    document.addEventListener('click', function (e) {
      var t = e.target.closest('[data-mcp-seg],[data-mcp-field],[data-mcp-check],[data-mcp-tool],' +
        '[data-mcp-openpick],[data-mcp-pick],[data-mcp-unpick],[data-ag-pick-close],' +
        '[data-ag-toggle-sec],[data-ag-send],[data-ag-stop],[data-ag-chip],[data-ag-back],#mcp-save,#mcp-done,' +
        window.LinkedAppsPanel.SELECTOR);
      if (!t) {
        if (pickerOpen && e.target.hasAttribute && e.target.hasAttribute('data-ag-pick-backdrop')) closePicker();
        return;
      }
      if (t.hasAttribute('data-mcp-seg')) {
        chooseSegment(t.getAttribute('data-mcp-seg'), t.getAttribute('data-mcp-val'));
        render();
      }
      else if (t.hasAttribute('data-mcp-check')) { checkConnection(); }
      else if (t.hasAttribute('data-mcp-tool')) {
        var n = t.getAttribute('data-mcp-tool');
        draft.enabled[n] = draft.enabled[n] === false;
        render();
      }
      else if (t.hasAttribute('data-mcp-openpick')) { openPicker(); }
      else if (t.hasAttribute('data-mcp-pick')) { toggleGroup(t.getAttribute('data-mcp-pick')); }
      else if (t.hasAttribute('data-mcp-unpick')) {
        draft.groups = draft.groups.filter(function (g) { return g.id !== t.getAttribute('data-mcp-unpick'); });
        render();
      }
      else if (t.hasAttribute('data-ag-pick-close')) { closePicker(); }
      else if (t.hasAttribute('data-ag-toggle-sec')) {
        var sk = t.getAttribute('data-ag-toggle-sec');
        collapsed[sk] = !collapsed[sk];
        var el = mount.querySelector('[data-sec="' + sk + '"]');
        if (el) { el.classList.toggle('collapsed', collapsed[sk]); t.setAttribute('aria-expanded', String(!collapsed[sk])); }
        else render();
      }
      else if (t.hasAttribute('data-ag-send')) {
        var box = mount.querySelector('[data-ag-comp]');
        var text = box ? box.value.trim() : '';
        if (text) sendTurn(text);
      }
      else if (t.hasAttribute('data-ag-stop')) { BuilderShell.abortTurn(); }
      else if (t.hasAttribute('data-ag-chip')) {
        /* Pre-fills, never sends — same as every other builder. */
        convDraft = BuilderShell.prefillComposer(mount, 'create', t.getAttribute('data-ag-chip'));
      }
      else if (t.hasAttribute('data-ag-back')) { window.location.href = backTarget.href; }
      else if (panel().handle(t)) { /* the apps panel owns its own targets */ }
      else if (t.id === 'mcp-save') { save(); }
      else if (t.id === 'mcp-done') { done(); }
    });

    document.addEventListener('input', function (e) {
      var el = e.target;
      // The apps panel owns its own value-carrying targets, as it owns its
      // clicks — the host routes, the panel decides.
      var li = el.closest && el.closest(window.LinkedAppsPanel.INPUT_SELECTOR);
      if (li && panel().handleInput(li)) return;
      if (el.getAttribute && el.getAttribute('data-ag-search') === 'mcp-groups') {
        pickerQuery = el.value; renderPickerRows(); return;
      }
      var f = el.getAttribute && el.getAttribute('data-mcp-field');
      if (f) {
        if (f === 'secret_value') secretRev += 1;
        draft[f] = f === 'args' ? el.value.split('\n').map(function (s) { return s.trim(); }).filter(Boolean)
                                : el.value;
        // Typed values change what Save would do, not what the panel looks
        // like — repainting here would take the caret with it. These two
        // hosts are the exceptions: they report the form, so they have to
        // answer to typing, and neither contains an input.
        var save = document.getElementById('mcp-save');
        if (save) {
          save.disabled = !(canSave() && !saving);
          var why = saveBlocker();
          if (why) save.setAttribute('title', why); else save.removeAttribute('title');
        }
        persistDraft();
        syncProgress();
        return;
      }
      var comp = el.getAttribute && el.getAttribute('data-ag-comp');
      if (comp) {
        convDraft = el.value;
        el.style.height = 'auto';
        el.style.height = Math.min(el.scrollHeight, 140) + 'px';
      }
    });

    document.addEventListener('keydown', function (e) {
      if (e.key === 'Escape' && pickerOpen) { closePicker(); return; }
      if (!e.target.getAttribute || !e.target.getAttribute('data-ag-comp')) return;
      if (e.key !== 'Enter' || e.shiftKey) return;
      e.preventDefault();
      var text = e.target.value.trim();
      if (text) sendTurn(text);
    });
  }

  function loadMemberAccess(src) {
    var none = { enabled: false, group_ids: [], allow_writes: false };
    if (String(src.auth_method || '') !== 'oauth') return Promise.resolve(none);
    return api(sourcePath(src.id) + '/member-access')
      .then(function (a) {
        return {
          enabled: !!(a && a.enabled),
          group_ids: ((a && a.group_ids) || []).map(String),
          allow_writes: !!(a && a.allow_writes),
        };
      })
      .catch(function () { return none; });
  }

  /* Open a source that already exists. What the server has becomes both the
     panel's starting state AND `editing`, the baseline save diffs against. */
  function openEdit(id) {
    // Groups first: a grant is stored as an id, and a chip reading
    // "f3a1c2…" is not access an admin can check at a glance.
    return loadGroups()
      .then(function () { return api(sourcePath(id)); })
      .then(function (src) {
        return loadMemberAccess(src).then(function (access) { return [src, access]; });
      })
      .then(function (loaded) {
        var src = loaded[0];
        var access = loaded[1];
        var byId = {};
        (groups || []).forEach(function (g) { byId[g.id] = g.name; });
        var grantIds = (src.grants || []).map(String);
        access.group_ids.forEach(function (gid) {
          if (grantIds.indexOf(gid) < 0) grantIds.push(gid);
        });
        var granted = grantIds.map(function (gid) {
          return { id: gid, name: byId[gid] || gid };
        });
        draft = newDraft();
        draft.name = String(src.name || '');
        draft.transport = String(src.transport || 'http');
        draft.url = String(src.url || '');
        draft.command = String(src.command || '');
        draft.args = src.args || [];
        draft.scope = String(src.scope || 'shared');
        draft.auth_method = String(src.auth_method || '');
        draft.auth_secret_env = String(src.auth_secret_env || '');
        draft.auth_decided = true;   // whatever it is, it was decided once
        draft.tools = (src.tools || []).map(function (t) {
          return {
            name: String(t.original_name || t.exposed_name || ''),
            description: String(t.description || ''),
            input_schema: t.input_schema || null,
            // `mutating` is what registration wrote from the upstream's
            // readOnlyHint; reading it back the same way keeps the "writes"
            // marker honest instead of re-guessing it. One boolean cannot
            // carry three states, so `read_only_origin` says so out loud
            // rather than letting the badge claim the server declared a write
            // — or, worse the other way, call a declared destructive tool
            // "unmarked" because the distinction was lost in the row.
            read_only: t.mutating === false,
            read_only_origin: 'registered',
          };
        });
        /* The STORED flag, not `true`. Marking every returned tool enabled
           made the panel misreport a tool an admin had deliberately switched
           off — a write-capable one rendered "✓ On" with a "writes" badge
           beside it, which is the opposite of what its owner decided. */
        draft.enabled = {};
        (src.tools || []).forEach(function (t) {
          draft.enabled[String(t.original_name || t.exposed_name || '')] = t.enabled !== false;
        });
        draft.groups = granted;
        // A registered source has been reached at least once; requiring a
        // fresh check to edit its name would be theatre.
        draft.introspected = draft.tools.length > 0;
        editing = {
          id: String(src.id),
          tools: (src.tools || []).map(function (t) {
            return {
              tool_id: String(t.tool_id),
              name: String(t.original_name || t.exposed_name || ''),
              enabled: t.enabled !== false,
            };
          }),
          groups: granted,
          url: String(src.url || ''),
          partialGroups: (src.partial_grants || []).map(String),
          memberAccess: access,
          hasOAuthClient: !!src.oauth_client,
        };
        savedId = editing.id;
        render();
      })
      .catch(function (e) {
        saveErr = 'Could not open this source for editing: ' + ((e && e.message) || 'unknown error');
        render();
      });
  }

  window.AgnesMcpBuilder = {
    open: function (opts) {
      mount = opts.mount;
      DATA_APPS_ENABLED = !!opts.dataAppsEnabled;
      if (opts.editSourceId) {
        // No greeting, no draft resume: this page is about one source that
        // already exists, and restoring an unrelated half-typed one over it
        // is how an edit turns into somebody else's connection.
        draft = newDraft();
        wire();
        render();
        openEdit(String(opts.editSourceId));
        return;
      }
      var saved = restoreDraft();
      draft = saved ? Object.assign(newDraft(), saved.draft) : newDraft();
      conv = (saved && Array.isArray(saved.conv)) ? saved.conv : [];
      // Restore the transcript's provenance with it — see persistDraft.
      if (saved && saved.engine) convEngine = saved.engine;
      wire();
      render();
      /* Greet only a blank page. A resumed draft already answers "what are you
         connecting", and the opening turn's own prompt says the author has not
         said anything yet. */
      if (!opened && !conv.length && !draft.name.trim() && !draft.url.trim() && !draft.command.trim()) {
        opened = true;
        sendTurn('');
      }
    },
  };
})(window);
