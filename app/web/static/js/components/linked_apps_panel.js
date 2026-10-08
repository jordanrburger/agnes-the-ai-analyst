/*
 * linked_apps_panel.js — cataloguing the apps an MCP server lists, once.
 *
 * Two surfaces need this and they are not the same errand:
 *
 *   • The MCP builder, while you are connecting a server that happens to list
 *     apps. Publishing them there is the obvious next move and asking you to
 *     go somewhere else for it is a round trip nobody wanted.
 *   • /admin/linked-apps, when the server was connected last month and today's
 *     job is "put those apps in front of the finance team". That errand starts
 *     from the app list, not from a connection form.
 *
 * The failure mode this file exists to prevent is the two drifting: the old
 * standalone builder and the section that replaced it would each have their
 * own idea of what "read the list" writes, and only one of them would be
 * right. So the state, the requests and the markup live here, and each host
 * supplies a source id, the groups to grant to, and a repaint callback.
 *
 * What a host still owns: where the panel sits, when it is shown, and what
 * happens after publishing.
 */
(function (window) {
  'use strict';

  var SOURCES_API = '/api/admin/mcp-sources';
  var TOOLS_API = '/api/admin/mcp-tools';
  var APPS_API = '/api/data-apps';
  var GRANTS_API = '/api/admin/grants';
  /* Thrown by a read that finds its context gone (the source or the lister changed
     under it), and swallowed by that same read's own catch. */
  var STALE = { stale: true };

  function esc(s) {
    return String(s == null ? '' : s).replace(/[&<>"']/g, function (c) {
      return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c];
    });
  }

  function api(url, opts) {
    return fetch(url, Object.assign({ credentials: 'same-origin' }, opts || {})).then(function (r) {
      if (r.status === 204) return null;
      return r.json().catch(function () { return null; }).then(function (body) {
        if (!r.ok) {
          var detail = body && (body.detail || body.error);
          var msg = (detail && (detail.message || detail.code)) || detail || ('HTTP ' + r.status);
          var e = new Error(String(msg));
          e.status = r.status;
          e.detail = detail;
          throw e;
        }
        return body;
      });
    });
  }

  function sendJson(url, body, method) {
    return api(url, {
      method: method || 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body),
    });
  }

  /* ── Which tool lists the apps ────────────────────────────────────────
     Nothing in the MCP protocol says "this one lists apps", so it has to be
     guessed — the same guess the projection endpoint makes when it is told
     `lister: true`.

     The guess used to be one substring test, name carries both "data" and
     "app", first match wins. On the connector this was built around that
     match is `create_python_js_data_app_git_credential` and the real lister,
     `get_data_apps`, is fifteenth: "Read the app list", offered as a read,
     put a WRITE tool into materialize mode and invoked it with `{}` (#2154).

     So the guess is ranked, and three things disqualify a tool outright rather
     than merely ranking it low — because a fallback that can still reach a
     write tool is the bug itself:

       * a write-shaped verb in front of the name. `create_…`, `deploy_…`,
         `modify_…` do not list, whatever the rest of the name says.
       * required arguments. The lister is called with `{}`, so a schema
         demanding `configuration_id` cannot answer that call however it is
         named. This is the one hard FACT here; the rest is a name.
       * a disabled registry row. The materialize step skips it, so a read
         through it runs nothing and reports a source with no apps.

     `readOnlyHint` deliberately does NOT gate this. It is a tri-state, most
     public servers still send nothing, and registration stores that as
     `mutating: true` — so "candidates must be declared read-only" would leave
     no lister at all on exactly the servers this feature exists for. It ranks
     a candidate up when present; it never removes one. */

  var WRITE_VERB = /^(create|delete|remove|drop|deploy|modify|update|patch|set|add|put|post|write|rename|move|copy|start|stop|restart|enable|disable|install|uninstall|run|execute|trigger|publish|unpublish|share|revoke|grant|import|upload)(_|$)/;
  var READ_VERB = /^(get|list|read|search|fetch|describe|show|find|query)(_|$)/;

  /* Both shapes reach here: a registry row (`original_name` + `mutating`,
     from a registered source) and a probe row (`name` + the upstream's own
     tri-state `read_only`, from the builder before anything is registered).
     A registry row cannot tell "declared write" from "server said nothing" —
     both are `mutating: true` — so it reports `null`, which ranks rather
     than disqualifies. */
  function normalizeTool(t) {
    if (!t) return null;
    var name = String(t.original_name || t.exposed_name || t.name || '');
    if (!name) return null;
    var required = t.input_schema && t.input_schema.required;
    return {
      name: name,
      toolId: t.tool_id ? String(t.tool_id) : '',
      /* A registry row carries `enabled`; a probe row or a draft row does not, and
         absent is not disabled. The materialize step skips a disabled row, so a read
         through one runs nothing and reports a source with no apps. */
      enabled: t.enabled !== false,
      declaredReadOnly: typeof t.read_only === 'boolean'
        ? t.read_only
        : (t.mutating === false ? true : null),
      requiresArgs: !!(required && required.length),
    };
  }

  /* -1 = not a candidate. Lower is better. */
  function listerRank(t) {
    if (!t) return -1;
    var n = t.name.toLowerCase();
    if (n.indexOf('data') < 0 || n.indexOf('app') < 0) return -1;
    if (!t.enabled) return -1;
    if (WRITE_VERB.test(n)) return -1;
    if (t.requiresArgs) return -1;
    var reads = READ_VERB.test(n);
    if (t.declaredReadOnly === true && reads) return 0;
    if (reads) return 1;
    if (t.declaredReadOnly === true) return 2;
    return 3;
  }

  /* Best first. Ties hold the server's own order, so the pick is stable
     across reads rather than depending on how the list arrived. */
  function listerCandidates(tools) {
    return (tools || [])
      .map(function (t, i) { return { t: normalizeTool(t), i: i }; })
      .map(function (c) { c.rank = listerRank(c.t); return c; })
      .filter(function (c) { return c.rank >= 0; })
      .sort(function (a, b) { return a.rank - b.rank || a.i - b.i; })
      .map(function (c) { return { name: c.t.name, tool_id: c.t.toolId, rank: c.rank }; });
  }

  /**
   * @param {object} o
   *   sourceId   — the registered source to read from (may be null until one exists)
   *   toolId     — the lister tool's registry id
   *   groups     — () => [{id, name}] the apps are granted to
   *   onChange   — () => void, called when the panel needs repainting
   *   idlePrompt — {head, body} shown when there is no source yet
   */
  function create(o) {
    var st = {
      fetching: false, fetched: false, err: null,
      apps: [], chosen: {}, skipped: 0, linked: 0, columns: [],
      map: {}, mapDraft: {}, savingMap: false,
      /* The projection ran for the last read (`linked_projection` came back). Without
         it there is nothing to say about what the upstream listed. */
      projected: false,
      /* Bumped whenever the source or the lister changes. A read or a save that
         started under an older generation is dead: `o` is live, and a chain that
         re-read it at each stage listed the NEW source's apps under the OLD one's
         columns, so Save could send one server's column to another server's tool. */
      gen: 0,
      /* The generation each request STARTED under. A request whose generation is not
         the current one is dead but still running, which is what `draining` reports. */
      readGen: 0, saveGen: 0,
    };
    var repaint = o.onChange || function () {};

    function chosen() {
      return st.apps.filter(function (a) { return st.chosen[a.id] !== false; });
    }

    /* Reading the list needs the tool in materialize mode — the projection
       reads a table the run writes — and the registry refuses that mode
       without a schedule string (`tool_registry.upsert`).
       
       So the schedule is sent, and the UI does NOT dress it up as a refresh
       job: nothing in the scheduler reads a tool_registry row, so the
       `daily 03:00` the old wizard wrote never fired. Offering "keep this
       list current" would be promising a refresh the product does not
       perform. What is true is that the catalogue is a snapshot, and reading
       again is what updates it — which is what the panel says. */
    function fetchApps() {
      /* A read and a mapping save exclude each other. A read started while the
         PUT is on its way would show the OLD mapping's list under a fresh save,
         and a save landing mid-read had its "read again" swallowed right here. */
      if (st.fetching || st.savingMap || !o.sourceId || !o.toolId) return;
      var gen = st.gen, sourceId = o.sourceId, toolId = o.toolId;
      st.readGen = gen;
      st.fetching = true; st.err = null;
      repaint();
      var mode = { mode: 'materialize', schedule: 'daily 03:00' };
      sendJson(TOOLS_API + '/' + encodeURIComponent(toolId), mode, 'PUT')
        .catch(function (e) { if (!e || e.status !== 409) throw e; })
        .then(function () {
          alive(gen);
          return sendJson(SOURCES_API + '/' + encodeURIComponent(sourceId) + '/materialize',
                          { tool_id: toolId, lister: true });
        })
        .then(function (res) {
          alive(gen);
          st.skipped = (res && res.linked_projection && res.linked_projection.skipped) || 0;
          /* The columns the tool emitted, carried out with the count: a
             skipped row is a column-naming problem, and the admin cannot
             fix a naming problem without seeing the names. */
          st.columns = (res && res.linked_projection && res.linked_projection.columns) || [];
          /* What THIS read linked. `st.apps` below is the CATALOGUE, and the
             projection's safety valve keeps existing linked rows when a run
             links nothing, so the listing after a fully skipped re-read is not
             empty. Only the projection result says how this read went. */
          st.projected = !!(res && res.linked_projection);
          var lp = (res && res.linked_projection) || {};
          st.linked = (lp.created || 0) + (lp.updated || 0);
          st.map = (res && res.linked_projection && res.linked_projection.projection_map) || {};
          st.mapDraft = Object.assign({}, st.map);
          /* `/materialize` answers 200 with an `errors[]` body when the run
             itself failed — an upstream validation error, a missing argument.
             Without this the list below simply comes back empty and the panel
             renders "none listed", which reads as "this server has no apps"
             rather than "the read failed". Carried over from the inline
             wizard this component replaced, where the same response was
             reported as "Materialized, but this tool wrote no table to
             project from" for exactly the same reason. */
          var errs = (res && res.errors) || [];
          if (errs.length) {
            st.err = 'Materialize failed: ' + errs.map(function (e) {
              return (e.tool ? e.tool + ': ' : '') + (e.error || e.code || 'unknown error');
            }).join(' · ');
          }
          return api(APPS_API + '?kind=linked&source=' + encodeURIComponent(sourceId));
        })
        .then(function (body) {
          alive(gen);
          var rows = Array.isArray(body) ? body : (body && body.apps) || (body && body.items) || [];
          st.apps = rows.map(function (a) {
            return {
              id: String(a.id), name: String(a.name || a.slug || a.id),
              /* Kept alongside `id` because the two are used for different
                 things and are NOT interchangeable: `id` is this panel's own
                 per-app key (`st.chosen`), while a `data_app` grant is keyed
                 by SLUG — `id_format="<slug>"` on the ResourceTypeSpec, and
                 `_can_view` looks up `can_access(…, row["slug"])`. */
              slug: String(a.slug || a.id),
              url: String(a.external_url || a.url || ''),
              description: String(a.description || ''),
            };
          });
          st.apps.forEach(function (a) { if (st.chosen[a.id] === undefined) st.chosen[a.id] = true; });
          st.fetched = true;
        })
        .catch(function (e) {
          if (e === STALE || gen !== st.gen) return;
          st.err = (e && e.message) === 'data_apps_disabled'
            ? 'Data apps are switched off on this instance, so its apps cannot be cataloged.'
            : ((e && e.message) || 'Could not read the app list.');
        })
        // Dead or alive: the request has settled, and that is what the flag tracks.
        .then(function () { st.fetching = false; repaint(); });
    }

    function alive(gen) { if (gen !== st.gen) throw STALE; }

    /* ── Which columns carry what ──────────────────────────────────────
       #1373 gave the projection a per-tool `projection_map` and the retired
       wizard a step to set it after a fetch. The panel that replaced the
       wizard carried the map through the API and dropped the step, so the
       only way to name a column became a hand-written PUT — while the note
       above ("the columns did not match") pointed at a fix the page could
       not perform. The columns come back with every read, so the choice is
       made where its effect is seen: save, then read again.

       `null` is how the panel says "back to the guesses". The endpoint turns
       an empty object into the same thing, but null states the intent. */
    var MAP_FIELDS = [
      { key: 'id', label: 'App id', note: 'what the app is keyed by' },
      { key: 'url', label: 'URL', note: 'where it opens' },
      { key: 'name', label: 'Name', note: 'what it is called' },
      { key: 'description', label: 'Description', note: 'optional' },
    ];
    function mapDraftOrNull() {
      var out = {};
      Object.keys(st.mapDraft).forEach(function (k) { if (st.mapDraft[k]) out[k] = st.mapDraft[k]; });
      return Object.keys(out).length ? out : null;
    }
    function saveMap() {
      if (st.savingMap || st.fetching || !o.toolId) return;
      var gen = st.gen, toolId = o.toolId;
      st.saveGen = gen;
      st.savingMap = true; st.err = null;
      repaint();
      sendJson(TOOLS_API + '/' + encodeURIComponent(toolId) + '/projection-map',
               { projection_map: mapDraftOrNull() }, 'PUT')
        .then(function () {
          st.savingMap = false;
          if (gen !== st.gen) { repaint(); return; }   // dead: its result is not wanted
          fetchApps();
        })
        .catch(function (e) {
          st.savingMap = false;
          if (gen !== st.gen) { repaint(); return; }
          st.err = 'Could not save the column mapping: ' + ((e && e.message) || 'unknown error');
          repaint();
        });
    }
    function mappingHtml() {
      /* An escape hatch, not a step (ac47eff79): "the mapping fields appear ONLY
         when the fetch reports rows the aliases could not read — the one case
         they exist for". A read that linked everything, with nothing stored, has
         nothing to map, and four selects after every successful read is a step
         nobody asked for.

         But "skipped rows" alone is stateless, and the builder this rule comes
         from was not: it latched the controls open on the first skipped read. A
         mapping that reads clean has to stay reachable too — one that is wrong
         but links SOME rows (an id pointed at a column that is not an id) or one
         that is stale for a field whose emptiness is not "skipped" (a mapped
         name naming a missing column yields an empty name, not a skipped row)
         could otherwise be neither seen nor undone. So: skipped rows, or a
         stored mapping. Clearing it and reading clean puts the controls away. */
      var hasMap = Object.keys(st.map).length > 0;
      if (!st.fetched || !st.columns.length || !(st.skipped || hasMap)) return '';
      var selects = MAP_FIELDS.map(function (f) {
        var cur = st.mapDraft[f.key] || '';
        /* A stored column the tool no longer emits has no <option> to select, so
           the browser would draw the first one — "auto" — while Save re-sent the
           stale name: a clean slate shown over the very mapping keeping every row
           skipped. Show it, and say what is wrong with it. */
        var stale = cur && st.columns.indexOf(cur) < 0;
        return '<label class="ag-field"><span>' + esc(f.label) + ' <em>— ' + esc(f.note) + '</em></span>' +
          '<select data-la-map="' + esc(f.key) + '" aria-label="Column that carries the app ' + esc(f.key) + '">' +
            '<option value=""' + (cur ? '' : ' selected') + '>auto — let Agnes guess</option>' +
            (stale ? '<option value="' + esc(cur) + '" selected>' + esc(cur) + ' — not emitted by this tool</option>' : '') +
            st.columns.map(function (c) {
              return '<option value="' + esc(c) + '"' + (c === cur ? ' selected' : '') + '>' + esc(c) + '</option>';
            }).join('') +
          '</select></label>';
      }).join('');
      return '<div class="ag-slot">' +
          '<p class="ag-slot-head">Which columns carry what</p>' +
          '<p class="ag-slot-body">Agnes guesses which of the columns this tool emits hold an app\'s id, URL ' +
            'and name. Name them here when the guess is wrong; the list above is read again with your choice.</p>' +
        '</div>' + selects +
        /* Grants are keyed by the app's slug and the slug is derived from its id, so
           moving the id to another column is not a relabel: it hides every cataloged
           row with its grants and creates new rows with none. */
        '<div class="ag-note">Moving the app id to another column re-keys the apps. So does choosing auto, when ' +
          'Agnes would guess a different column than the one stored: the rows already cataloged are hidden ' +
          'together with their grants, and the new ones need granting again.</div>' +
        '<button type="button" class="ag-addrow" data-la-map-save' + (st.savingMap || st.fetching ? ' disabled' : '') + '>' +
          (st.savingMap ? 'Saving…' : 'Save the mapping and read again') + '</button>';
    }

    /* One grant per (app × group). A 409 is the end state it asked for, and a
       real failure is RETURNED rather than thrown: "shared with Finance" and
       "shared with nobody" look identical on the next page, so the caller has
       to be able to say which happened. */
    /* `resource_id` is the app's SLUG, not its row id. Every reader of a
       `data_app` grant looks it up by slug — `_can_view` calls
       `can_access(…, row["slug"])`, the Library's apps band tests
       `da["slug"] in granted_ids`, and the ResourceTypeSpec declares
       `id_format="<slug>"`. Sending `a.id` wrote grant rows that nothing ever
       reads: publishing reported success, redirected to the Library, and the
       granted group still could not see the apps. */
    /* A read or a mapping save is on its way. */
    function busy() { return st.fetching || st.savingMap; }

    /* Busy, but not with anything the CURRENT source or lister asked for: the
       context changed under a request that is still running (see `resetContext`).
       Nothing new may start, but telling the new source it is being "read" would be
       false, because the pending request is the old one's. */
    function draining() {
      return (st.fetching && st.readGen !== st.gen) || (st.savingMap && st.saveGen !== st.gen);
    }
    /* A read for the current context is running. */
    function liveFetching() { return st.fetching && st.readGen === st.gen; }

    function publish() {
      /* Refused while the catalogue is being rewritten. A mapping save can re-key
         the apps — grants are keyed by slug, the slug comes from the id — so the rows
         `chosen()` holds are the PREVIOUS read's, and a grant for one the re-read is
         about to hide reports success for an app nobody was given. Here, and not
         only on the hosts' buttons, so a stale-DOM or programmatic call cannot get
         round a disabled one. */
      if (busy()) return Promise.resolve(['the app list is still being read, try again when it has finished']);
      var groups = (o.groups && o.groups()) || [];
      var calls = [];
      chosen().forEach(function (a) {
        groups.forEach(function (g) {
          calls.push(
            sendJson(GRANTS_API, { group_id: g.id, resource_type: 'data_app', resource_id: a.slug })
              .then(function () { return null; })
              .catch(function (e) {
                if (e && e.status === 409) return null;
                return a.name + ' → ' + g.name + ': ' + ((e && e.message) || 'unknown error');
              })
          );
        });
      });
      return Promise.all(calls).then(function (results) { return results.filter(Boolean); });
    }

    /* This read listed rows and linked none of them. Keyed on the projection
       result, never on how many rows the catalogue holds. */
    function fullySkipped() { return st.skipped > 0 && st.linked === 0; }

    /* The lister answered with nothing at all while the catalogue still holds rows:
       the projection's safety valve kept them, and they are an earlier read's, not
       this one's. `projected` says the projection ran and saw no rows; without it
       there is no such claim to make. */
    function emptied() { return st.projected && st.linked === 0 && st.skipped === 0 && st.apps.length > 0; }

    function summary() {
      if (!st.fetched) return 'not read yet';
      if (fullySkipped()) return st.skipped + ' listed, none readable';
      if (emptied()) return 'none listed, ' + st.apps.length + ' kept';
      if (!st.apps.length) return 'none listed';
      return chosen().length + ' of ' + st.apps.length;
    }

    function html() {
      var fetchBtn = '<button type="button" class="ag-addrow" data-la-read' +
        (st.fetching || st.savingMap || !o.sourceId ? ' disabled' : '') + '>' +
        (liveFetching() ? 'Reading…' : (draining() ? 'Finishing the previous request…'
          : (st.fetched ? 'Read again' : '+ Read the app list'))) + '</button>';
      /* Said, not offered: there is no refresh switch because there is no
         refresher. Reading again is the whole update mechanism. */
      var refresh = st.fetched
        ? '<p class="ag-note">This is what the server listed when you read it. Read again to pick up ' +
          'anything added since.</p>'
        : '';
      if (st.err) fetchBtn += '<div class="ag-note ag-note--err">' + esc(st.err) + '</div>';
      /* WHICH tool reads the list is worth stating either way: a plausible
         tool that answers with the wrong list looks exactly like a server
         with odd apps, so the failure it guards is a silent one.

         One candidate is a fact, and says so in a line. Several is a choice,
         and takes a select — not a row of buttons. This is configuration,
         not a view switch, so the tab vocabulary would mis-signal it; and
         real tool names run past 40 characters, which a button row cannot
         hold. The select also keeps the ranking honest: Agnes made a pick and
         it is shown as the chosen VALUE, not as one of N equal options. */
      var cands = o.candidates || [];
      var current = cands.filter(function (c) { return c.tool_id === o.toolId; })[0];
      var chooser = '';
      if (cands.length === 1) {
        chooser = '<p class="ag-note">Reading with <code>' + esc(cands[0].name) + '</code>.</p>';
      } else if (cands.length > 1) {
        chooser = '<label class="ag-field"><span>Tool that reads the list' +
          '<em> — Agnes picked the one most likely to list apps</em></span>' +
          '<select data-la-lister aria-label="Tool that reads the app list">' +
          cands.map(function (c) {
            return '<option value="' + esc(c.tool_id) + '"' +
              (c.tool_id === o.toolId ? ' selected' : '') + '>' + esc(c.name) + '</option>';
          }).join('') + '</select></label>';
      }
      if (cands.length > 1 && !current) {
        chooser += '<div class="ag-note ag-note--warn">The chosen tool is no longer offered by this ' +
          'server. Pick another before reading.</div>';
      }
      if (!o.sourceId) {
        var idle = o.idlePrompt || {};
        return '<div class="ag-slot">' +
            '<p class="ag-slot-head">' + esc(idle.head || 'No server chosen yet.') + '</p>' +
            '<p class="ag-slot-body">' + esc(idle.body || 'Pick one to read its app list.') + '</p>' +
          '</div>';
      }
      if (!st.fetched) {
        return '<div class="ag-slot">' +
            '<p class="ag-slot-head">This server lists apps.</p>' +
            '<p class="ag-slot-body">Agnes can read the list and catalog it here, so the apps show up in the ' +
            'Library for the groups you grant. Reading it writes the catalog; nothing is shared until you grant.</p>' +
          '</div>' + chooser + refresh + fetchBtn;
      }
      /* Skipped rows are the one thing these branches must not hide. The count
         exists so that "0 new, 0 updated" over N dropped rows sends the reader at
         the columns rather than upstream (#1373) — and with EVERY row dropped
         there is no row list for a note to hang under, so the live case (a
         project with one running app, read through a lister that names its id
         column its own way) rendered as an empty upstream. Say what was listed,
         what could not be read, and which columns were on offer to map instead.
         When an earlier read left rows in the catalogue, say that too: they are
         not this read's result. */
      function skippedVerdict(withEarlier) {
        var n = st.skipped;
        var cols = st.columns.length
          ? ' Columns offered: ' + st.columns.map(function (c) { return '<code>' + esc(c) + '</code>'; }).join(', ') + '.'
          : '';
        return '<div class="ag-slot">' +
            '<p class="ag-slot-head">The server listed ' + n + ' app' + (n > 1 ? 's' : '') +
              ', but none could be read.</p>' +
            '<p class="ag-slot-body">' + n + ' row' + (n > 1 ? 's' : '') + ' could not be read — the columns ' +
              'did not match what Agnes expects of an app (an id and a URL).' + cols +
              (withEarlier ? ' What is listed below was cataloged by an earlier read and left as it was.' : '') +
            '</p>' +
          '</div>';
      }
      function emptiedVerdict() {
        return '<div class="ag-slot">' +
            '<p class="ag-slot-head">The server listed no apps.</p>' +
            '<p class="ag-slot-body">It answered, and the list was empty. What is listed below was cataloged ' +
              'by an earlier read and left as it was.</p>' +
          '</div>';
      }
      var fully = fullySkipped(), gone = emptied();
      /* "This is what the server listed when you read it" describes a read that
         PRODUCED the rows below it. When the read did not, it says the opposite of
         the verdict above it. */
      var note = (fully || gone) ? '' : refresh;
      if (!st.apps.length) {
        if (st.skipped) return skippedVerdict(false) + chooser + note + fetchBtn + mappingHtml();
        return '<div class="ag-slot">' +
            '<p class="ag-slot-head">The server listed no apps.</p>' +
            '<p class="ag-slot-body">It answered, and the list was empty.</p>' +
          '</div>' + chooser + refresh + fetchBtn;
      }
      var rows = st.apps.map(function (a) {
        var on = st.chosen[a.id] !== false;
        return '<div class="ag-row">' +
          '<div class="ag-row-body"><div class="ag-row-name">' + esc(a.name) + '</div>' +
            (a.description ? '<div class="ag-row-desc">' + esc(a.description) + '</div>' : '') + '</div>' +
          '<button type="button" class="ag-tglbtn' + (on ? ' on' : '') + '" data-la-app="' + esc(a.id) + '">' +
            (on ? '✓ On' : 'Off') + '</button>' +
        '</div>';
      }).join('');
      /* Fully skipped: the verdict, above rows that belong to an earlier read.
         Partly skipped: the ordinary note under the rows this read did link. */
      var skipped = (!fully && st.skipped)
        ? '<div class="ag-note ag-note--warn">' + st.skipped + ' row' + (st.skipped > 1 ? 's' : '') +
          ' could not be read — the columns did not match what Agnes expects of an app.</div>'
        : '';
      var head = fully ? skippedVerdict(true) : (gone ? emptiedVerdict() : '');
      return head + '<div class="ag-rows">' + rows + '</div>' + skipped +
        chooser + note + fetchBtn + mappingHtml();
    }

    /* One click handler for the whole panel. Returns true when it acted, so a
       host can fall through to its own targets. */
    function handle(t) {
      if (!t || !t.hasAttribute) return false;
      if (t.hasAttribute('data-la-read')) { fetchApps(); return true; }
      if (t.hasAttribute('data-la-map-save')) { saveMap(); return true; }

      if (t.hasAttribute('data-la-app')) {
        var id = t.getAttribute('data-la-app');
        st.chosen[id] = st.chosen[id] === false;
        repaint();
        return true;
      }
      return false;
    }

    /* The select's counterpart to `handle`. A host routes its existing
       `input` listener here the way it routes clicks — the panel still owns
       what the change MEANS, which is the rule both hosts are held to. */
    /* The source or the lister changed: everything read so far belongs to the old
       one, and so does any read or save still on its way. Bumping `gen` kills those
       chains — their RESULTS are discarded.

       `fetching` and `savingMap` are deliberately NOT cleared. They describe
       requests, not the context, and a dead read is still a request that is running
       on the server. The extractor writes one fixed temp file per source and then
       unlinks and renames it, so a second read of the same source started on top of
       the first destroys the extract both were refreshing. The flags stay up until
       the dead chain settles, which is what keeps the read a single-flight. */
    function resetContext() {
      st.gen++;
      st.apps = []; st.chosen = {}; st.fetched = false; st.err = null;
      st.skipped = 0; st.linked = 0; st.projected = false; st.columns = [];
      st.map = {}; st.mapDraft = {};
    }

    function handleInput(t) {
      if (!t || !t.hasAttribute) return false;
      if (t.hasAttribute('data-la-map')) {
        var field = t.getAttribute('data-la-map');
        if (t.value) st.mapDraft[field] = t.value; else delete st.mapDraft[field];
        return true;
      }
      if (!t.hasAttribute('data-la-lister')) return false;
      var tid = t.value;
      if (tid && tid !== o.toolId) {
        /* Re-pointing at another lister drops what was read, for the same
           reason `setSource` does: a list read through one tool, shown under
           another tool's name, is the bug that would replace this one. */
        o.toolId = tid;
        resetContext();
        repaint();
      }
      return true;
    }

    return {
      html: html,
      handle: handle,
      handleInput: handleInput,
      summary: summary,
      publish: publish,
      chosen: chosen,
      /* Re-point at another source. The catalogue belongs to the source it
         came from, so everything read so far is dropped — showing one
         server's apps under another's name is the bug this prevents. */
      setSource: function (sourceId, toolId, candidates) {
        o.sourceId = sourceId || null;
        o.toolId = toolId || null;
        o.candidates = candidates || [];
        resetContext();
      },
      /* The host's current answer to "what may this panel read through", for a
         host whose candidates move under it — the builder's tool toggles, a fresh
         connection check. `setSource` is for a context that changed on purpose;
         calling it on every change would also throw away a read that is still good.

         The tool the panel is reading through stays while it is still offered,
         including one the admin picked in the chooser, and so does what was
         read. When it is not offered any more (switched off, no longer listed)
         the read moves to the best candidate and what was read is dropped, for
         the reason `setSource` drops it: a list read through one tool must not
         sit under another tool's name. Offered nothing, there is nothing to read
         through. The candidate list is refreshed either way. */
      sync: function (sourceId, candidates) {
        var cands = candidates || [];
        var src = sourceId || null;
        var next = cands.some(function (c) { return c.tool_id === o.toolId; })
          ? o.toolId
          : (cands.length ? cands[0].tool_id : null);
        o.candidates = cands;
        if (o.sourceId === src && o.toolId === next) return;
        o.sourceId = src;
        o.toolId = next;
        resetContext();
      },
      sourceId: function () { return o.sourceId; },
      /* Read-only view of the panel's progress, for a host that renders
         something ABOUT the catalogue rather than the catalogue itself (the
         standalone page's Library preview). `chosen()` alone cannot tell "not
         read yet" from "read, and everything switched off" — both are an empty
         array — and those need different things said about them. A fresh
         object each call: the internals stay the panel's. */
      state: function () {
        return { fetched: st.fetched, fetching: liveFetching(), total: st.apps.length, skipped: st.skipped,
                 linked: st.linked, busy: busy(), draining: draining(), emptied: emptied(), err: st.err };
      },
    };
  }

  window.LinkedAppsPanel = { create: create, listerCandidates: listerCandidates,
    SELECTOR: '[data-la-read],[data-la-app],[data-la-map-save]',
    INPUT_SELECTOR: '[data-la-lister],[data-la-map]' };
})(window);
