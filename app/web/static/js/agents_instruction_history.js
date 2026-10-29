(function (window, document) {
  'use strict';

  var KEY = 'instruction-history';
  var SHOWN = 6;
  var esc = function (s) { return window.BuilderShell.esc(s); };
  var S = null;
  var gen = 0;
  var hostCollapsed = function () { return true; };
  var hostRestored = function () {};
  var hostUnsaved = function () { return false; };

  var SOURCES = {
    manual: 'Edited',
    proposal: 'Suggested change',
    rollback: 'Restored',
    'import': 'Starting point'
  };

  var MESSAGES = {
    agent_not_owned: 'Only the agent’s owner can restore its instructions.',
    agent_not_found: 'This agent no longer exists.',
    revision_not_found: 'That version no longer exists.',
    revision_already_current: 'The agent already follows this version.',
    source_owned: 'This agent’s instructions come from a template-repo file. Change them there.',
    instructions_follow_artifact: 'This agent follows an instruction artifact. Restore an earlier version of the artifact instead.',
    restore_needs_review: 'This change came from a suggested change on a shared agent, so restoring it needs the owner’s and an admin’s approval.'
  };

  function enabled() { return !!document.getElementById('ag-instruction-history-config'); }

  function ApiError(status, body) {
    var d = (body && body.detail) || {};
    this.status = status;
    this.code = (typeof d === 'object' && !Array.isArray(d) && d.code) || '';
  }

  function api(url, opts) {
    opts = opts || {};
    var init = { method: opts.method || 'GET', credentials: 'same-origin', headers: {} };
    return window.fetch(url, init).then(function (r) {
      return r.json().catch(function () { return null; }).then(function (body) {
        if (!r.ok) throw new ApiError(r.status, body);
        return body;
      });
    });
  }

  function errMsg(e) {
    if (e instanceof ApiError && MESSAGES[e.code]) return MESSAGES[e.code];
    return 'Something went wrong. Try again.';
  }

  function isOwner(a) { return !!a && a.mine === true; }

  function base() {
    return '/api/v1/agents/' + encodeURIComponent(S.agent.id) + '/instruction-revisions';
  }

  function configure(o) {
    if (o && typeof o.isCollapsed === 'function') hostCollapsed = o.isCollapsed;
    if (o && typeof o.onRestored === 'function') hostRestored = o.onRestored;
    if (o && typeof o.hasUnsaved === 'function') hostUnsaved = o.hasUnsaved;
  }

  function open(a, o) {
    gen += 1;
    configure(o);
    S = null;
    if (!enabled() || !isOwner(a) || !a.id) return Promise.resolve();
    S = { agent: a, text: a.instructions || '', data: undefined, hidden: false, busy: '', err: '', shown: {} };
    return load(gen);
  }

  function close() {
    gen += 1;
    S = null;
  }

  function load(g) {
    return api(base() + '?limit=' + SHOWN).then(function (res) {
      if (g !== gen || !S) return;
      S.data = res;
      S.err = '';
      refresh();
    }).catch(function (e) {
      if (g !== gen || !S) return;
      S.data = null;
      if (e instanceof ApiError && (e.status === 404 || e.status === 409 || e.status === 501)) S.hidden = true;
      else S.err = errMsg(e);
      refresh();
    });
  }

  function when(iso) {
    var T = window.AgnesTime;
    if (T && T.formatRelative) {
      return '<time datetime="' + esc(iso) + '" title="' + esc(T.formatDateTime(iso)) + '">' + esc(T.formatRelative(iso)) + '</time>';
    }
    return esc(iso);
  }

  function summary() {
    if (!S || S.data === undefined) return '…';
    if (!S.data) return 'Unavailable';
    var n = S.data.data.length;
    if (!n) return 'No versions yet';
    return n + (S.data.has_more ? '+' : '') + (n === 1 ? ' version' : ' versions');
  }

  function followNote(d) {
    if (d.instructions_follow === 'artifact') {
      return '<p class="ag-row-desc">This agent follows an instruction artifact. These are the instructions it keeps as a fallback; to go back to earlier instructions, restore an earlier version of the artifact.</p>';
    }
    if (d.instructions_follow === 'git') {
      return '<p class="ag-row-desc">This agent follows a file in the template repository. These are the instructions it keeps as a fallback; change the file to change what it follows.</p>';
    }
    return '';
  }

  function rowHtml(r) {
    var who = r.created_by ? (r.created_by_name || 'someone') : 'Agnes';
    var shown = S.shown[r.id];
    var actions = '<button type="button" class="cc-btn" data-aih-view="' + esc(r.id) + '">' + (shown ? 'Hide' : 'View') + '</button>';
    if (!r.current && S.data && S.data.instructions_follow === 'inline') {
      actions += ' <button type="button" class="cc-btn" data-aih-restore="' + esc(r.id) + '"' +
        (S.busy ? ' disabled' : '') + '>' + (S.busy === r.id ? 'Restoring…' : 'Restore') + '</button>';
    }
    return '<div class="ag-row"><div class="ag-row-body">' +
      '<div class="ag-row-name">' + esc(SOURCES[r.source] || r.source) + ' · ' + when(r.created_at) +
        (r.current ? ' <span class="ag-aih-current">Current</span>' : '') + '</div>' +
      '<div class="ag-row-desc">by ' + esc(who) + ' · ' + r.chars + (r.chars === 1 ? ' character' : ' characters') + '</div>' +
      (shown && typeof shown === 'string'
        ? '<pre class="ag-aih-text">' + esc(shown) + '</pre>'
        : '<div class="ag-row-desc">' + esc((r.preview || '').split('\n')[0] || '(empty)') + '</div>') +
      '</div><div class="ag-row-actions">' + actions + '</div></div>';
  }

  function body() {
    if (!S) return '';
    if (S.data === undefined) return '<p class="ag-row-desc">Loading…</p>';
    var err = '<div class="ag-sch-err"' + (S.err ? '' : ' hidden') + '>' + esc(S.err) + '</div>';
    if (S.data === null) return err;
    var d = S.data;
    var rows = d.data.length
      ? '<div class="ag-rows">' + d.data.map(rowHtml).join('') + '</div>'
      : '<p class="ag-row-desc">No versions yet. Each time its instructions change, the earlier version is kept here.</p>';
    return followNote(d) + rows +
      (d.has_more ? '<p class="ag-row-desc">The latest ' + SHOWN + ' versions are shown. List older ones with <code>agnes agent revisions list ' + esc(S.agent.slug || '') + '</code>.</p>' : '') +
      err;
  }

  function visible() { return !!S && !S.hidden; }

  function sectionsHtml(a, firstNo, isNew) {
    if (isNew || !enabled() || !isOwner(a) || !a.id) return { html: '', count: 0 };
    if (!S || S.agent.id !== a.id) open(a);
    else {
      S.agent = a;
      if ((a.instructions || '') !== S.text) {
        S.text = a.instructions || '';
        load(gen);
      }
    }
    if (!visible()) return { html: '', count: 0 };
    return {
      html: window.BuilderShell.section({
        key: KEY, no: firstNo, title: 'Instruction history', note: 'earlier versions',
        sub: 'Every change to its instructions is kept. Restore an earlier version; the restore is saved as a new version too.',
        summary: summary(),
        body: '<div data-aih-body>' + body() + '</div>',
        collapsed: !!hostCollapsed(KEY)
      }),
      count: 1
    };
  }

  function refresh() {
    var sec = document.querySelector('[data-sec="' + KEY + '"]');
    if (!visible()) {
      if (sec) sec.hidden = true;
      return;
    }
    var el = document.querySelector('[data-aih-body]');
    if (el) el.innerHTML = body();
    var sum = sec && sec.querySelector('.ag-sec-sum');
    if (sum) sum.textContent = summary();
  }

  function toggle(id) {
    if (S.shown[id]) {
      delete S.shown[id];
      refresh();
      return;
    }
    var g = gen;
    S.shown[id] = true;
    api(base() + '/' + encodeURIComponent(id)).then(function (res) {
      if (g !== gen || !S) return;
      S.shown[id] = res.text || '';
      if (!S.shown[id]) S.shown[id] = ' ';
      refresh();
    }).catch(function (e) {
      if (g !== gen || !S) return;
      delete S.shown[id];
      S.err = errMsg(e);
      refresh();
    });
  }

  function restore(id) {
    if (hostUnsaved()) {
      S.err = 'Save or discard your changes first, then restore.';
      refresh();
      return;
    }
    if (!window.confirm('Restore this version? The agent follows it from the next conversation it starts. The current version stays in the history.')) return;
    var g = gen;
    var agentId = S.agent.id;
    var before = S.agent.instructions || '';
    S.busy = id;
    S.err = '';
    refresh();
    api(base() + '/' + encodeURIComponent(id) + '/restore', { method: 'POST' }).then(function (res) {
      var text = res.text || '';
      hostRestored(agentId, text, before);
      if (window.appToast) window.appToast({ kind: 'success', msg: 'Restored. The agent follows this version from its next conversation.' });
      if (g !== gen || !S) return;
      S.busy = '';
      S.text = text;
      S.shown = {};
      return load(g);
    }).catch(function (e) {
      if (g !== gen || !S) return;
      S.busy = '';
      S.err = errMsg(e);
      refresh();
    });
  }

  document.addEventListener('click', function (ev) {
    if (!S || !ev.target || !ev.target.closest) return;
    var view = ev.target.closest('[data-aih-view]');
    if (view) { toggle(view.getAttribute('data-aih-view')); return; }
    var rest = ev.target.closest('[data-aih-restore]');
    if (rest && !S.busy) restore(rest.getAttribute('data-aih-restore'));
  });

  window.AgentInstructionHistory = {
    KEY: KEY,
    configure: configure,
    open: open,
    close: close,
    sectionsHtml: sectionsHtml
  };
})(window, document);
