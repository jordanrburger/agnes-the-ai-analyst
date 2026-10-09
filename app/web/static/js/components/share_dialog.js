/* =====================================================================
 * share_dialog.js — the ONE owner-facing sharing dialog.
 *
 * Groups come from GET /api/sharing/groups (the caller's memberships +
 * Everyone); the current state from GET /api/sharing/{type}/{id}; saving
 * is one idempotent PUT of the desired group set. The server preserves
 * grants to groups the caller can't share into, so an owner can never
 * revoke an admin's grant from here.
 *
 * Layout: a search to ADD a group on top, then "Who can use it" — only the
 * groups that have it, are waiting for approval, were declined, or are
 * about to be added — each with its own status and actions (Remove,
 * Withdraw, Ask again, Dismiss, Undo). Nothing changes until Save, and the
 * footer says what Save will do. A list of every group as checkboxes read
 * as a form to fill in and did not scale past a dozen groups.
 *
 * Two ways in:
 *
 *   1. Declarative — any element carrying `data-share-open` plus
 *      `data-share-type` / `data-share-id` / `data-share-title` opens the
 *      dialog on click. When that element is a visibility badge
 *      (`.detail-vis`, `.lib-vis`) it is re-rendered from the saved state,
 *      so the badge the caller clicked IS both the control and the
 *      read-out.
 *
 *   2. Programmatic — window.openShareDialog({resourceType, resourceId,
 *      title, note, onSaved}). `onSaved(state, trigger)` opts out of the
 *      default badge refresh, which is what the Library table needs: a
 *      row carries more sharing-derived state than its badge (the sort
 *      label, the ownership facet) and owns updating all of it.
 *
 * The dialog markup is built once, lazily, and appended to <body>; there
 * is no per-page copy to keep in sync. Chrome lives in
 * css/share_dialog.css.
 * ===================================================================== */
(function () {
  'use strict';

  /* One vocabulary for every surface — the same words `VISIBILITY_LABELS`
     (app/services/artefact_access.py) renders server-side, so a badge that
     said "Private" before the save and a badge re-rendered here after it
     are never two different dialects. */
  var LABELS = { private: 'Private', shared: 'Specific groups', workspace: 'Everyone' };
  var TITLES = {
    private: 'Only you can see this',
    shared: 'Shared with specific groups',
    workspace: 'Everyone in the organization can see this',
  };
  var LOCK_SVG = '<svg viewBox="0 0 24 24" fill="none" aria-hidden="true"><rect x="5" y="10.5" width="14" height="9" rx="2" stroke="currentColor" stroke-width="1.9"/><path d="M8 10.5V8a4 4 0 0 1 8 0v2.5" stroke="currentColor" stroke-width="1.9"/></svg>';
  var SHARE_SVG = '<svg viewBox="0 0 24 24" fill="none" aria-hidden="true"><circle cx="18" cy="6" r="2.6" stroke="currentColor" stroke-width="1.9"/><circle cx="6" cy="12" r="2.6" stroke="currentColor" stroke-width="1.9"/><circle cx="18" cy="18" r="2.6" stroke="currentColor" stroke-width="1.9"/><path d="M8.4 10.8l7.2-3.6M8.4 13.2l7.2 3.6" stroke="currentColor" stroke-width="1.9"/></svg>';
  var CARET_SVG = '<svg class="detail-vis__caret" viewBox="0 0 24 24" fill="none" aria-hidden="true"><path d="m6 9 6 6 6-6" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"/></svg>';
  var SEARCH_SVG = '<svg viewBox="0 0 24 24" fill="none" aria-hidden="true"><circle cx="11" cy="11" r="6.5" stroke="currentColor" stroke-width="1.9"/><path d="m16 16 4 4" stroke="currentColor" stroke-width="1.9" stroke-linecap="round"/></svg>';
  var GROUP_SVG = '<svg viewBox="0 0 24 24" fill="none" aria-hidden="true"><circle cx="9" cy="8" r="3.2" stroke="currentColor" stroke-width="1.8"/><path d="M3 19c.8-3 3.1-4.5 6-4.5s5.2 1.5 6 4.5M15.5 5a3 3 0 0 1 0 5.8M17.5 14.6c1.3.7 2.2 2.1 2.6 4.4" stroke="currentColor" stroke-width="1.8" stroke-linecap="round"/></svg>';
  var LEVELS = [['read', 'Reader'], ['contribute', 'Commenter'], ['manage', 'Editor']];

  var els = null;          // built lazily on first open
  var groupsCache = null;  // /api/sharing/groups is per-caller, not per-item
  var current = null;      // {resourceType, resourceId, title, onSaved, trigger}
  var model = null;        // what the dialog shows and what Save will write

  function build() {
    if (els) return els;
    var root = document.createElement('div');
    root.className = 'share-dialog';
    root.hidden = true;
    // This dialog owns its own Escape + backdrop handling; opt out of the
    // global handler in _app_scripts.html, which would hide it with an
    // inline `display: none` and leave `hidden` unset.
    root.dataset.noEscClose = '1';
    root.innerHTML =
      '<div class="share-dialog__backdrop" data-share-close></div>' +
      '<div class="share-dialog__card" role="dialog" aria-modal="true" aria-labelledby="share-dialog-title">' +
      '  <div class="share-dialog__head">' +
      '    <div class="share-dialog__titles">' +
      '      <h2 id="share-dialog-title">Share</h2>' +
      '      <p class="share-dialog__subject"></p>' +
      '    </div>' +
      '    <button type="button" class="share-dialog__x" data-share-close aria-label="Close">&times;</button>' +
      '  </div>' +
      '  <div class="share-dialog__loading">Loading groups…</div>' +
      '  <div class="share-dialog__body" hidden>' +
      '    <div class="share-dialog__add">' +
      '      <label class="share-dialog__label" for="share-dialog-search">Add a group</label>' +
      '      <div class="share-dialog__search">' + SEARCH_SVG +
      '        <input id="share-dialog-search" type="text" autocomplete="off" placeholder="Search groups, or Everyone"' +
      '          role="combobox" aria-autocomplete="list" aria-expanded="false" aria-controls="share-dialog-options">' +
      '      </div>' +
      '      <p class="share-dialog__scope" hidden></p>' +
      '      <ul class="share-dialog__options" id="share-dialog-options" role="listbox" aria-label="Groups" hidden></ul>' +
      '    </div>' +
      '    <div class="share-dialog__list-head">' +
      '      <h3 class="share-dialog__label">Who can use it</h3>' +
      '      <span class="share-dialog__count"></span>' +
      '    </div>' +
      '    <ul class="share-dialog__rows"></ul>' +
      '    <div class="share-dialog__note" hidden></div>' +
      '  </div>' +
      '  <div class="share-dialog__err" role="alert" hidden></div>' +
      '  <div class="share-dialog__foot">' +
      '    <span class="share-dialog__summary" aria-live="polite"></span>' +
      '    <button type="button" class="btn btn-secondary" data-share-close>Cancel</button>' +
      '    <button type="button" class="btn btn-primary" data-share-save>Save</button>' +
      '  </div>' +
      '</div>';
    document.body.appendChild(root);
    els = {
      root: root,
      subject: root.querySelector('.share-dialog__subject'),
      loading: root.querySelector('.share-dialog__loading'),
      body: root.querySelector('.share-dialog__body'),
      search: root.querySelector('#share-dialog-search'),
      options: root.querySelector('.share-dialog__options'),
      scope: root.querySelector('.share-dialog__scope'),
      listLabel: root.querySelector('.share-dialog__list-head .share-dialog__label'),
      count: root.querySelector('.share-dialog__count'),
      rows: root.querySelector('.share-dialog__rows'),
      note: root.querySelector('.share-dialog__note'),
      err: root.querySelector('.share-dialog__err'),
      summary: root.querySelector('.share-dialog__summary'),
      save: root.querySelector('[data-share-save]'),
    };
    root.querySelectorAll('[data-share-close]').forEach(function (b) {
      b.addEventListener('click', requestClose);
    });
    // Modal: Tab cycles inside the card.
    root.addEventListener('keydown', function (e) {
      if (e.key !== 'Tab') return;
      var f = Array.prototype.filter.call(
        root.querySelectorAll('button, input, select, [tabindex]:not([tabindex="-1"])'),
        function (el) { return !el.disabled && el.offsetParent !== null; });
      if (!f.length) return;
      var first = f[0], last = f[f.length - 1];
      if (e.shiftKey && document.activeElement === first) { e.preventDefault(); last.focus(); }
      else if (!e.shiftKey && document.activeElement === last) { e.preventDefault(); first.focus(); }
    });
    els.save.addEventListener('click', save);
    els.search.addEventListener('input', function () { activeOption = -1; renderOptions(true); });
    // Clicks inside the list (its scrollbar, the "no match" line) keep the
    // search focused, so its blur doesn't close the list mid-scroll.
    els.options.addEventListener('mousedown', function (e) { e.preventDefault(); });
    // Not on focus: the dialog focuses the search when it opens, and a list
    // dropping over "Who can use it" before the caller has read it hides the
    // very state they came to see. Clicking into the field, typing or the
    // down arrow opens it.
    els.search.addEventListener('click', function () { renderOptions(true); });
    els.search.addEventListener('blur', function () { setTimeout(function () { renderOptions(false); }, 120); });
    els.search.addEventListener('keydown', onSearchKey);
    return els;
  }

  // Closing returns focus to whatever opened the dialog — the badge, which is
  // where a keyboard caller was and where the state they just changed is shown.
  /* Cancel, the backdrop and Escape all land here. With changes staged, ask
     first: building a list row by row is more to lose than one checkbox. */
  function requestClose() {
    if (!els || els.root.hidden) return;
    if (!model || !changeSummary(model).dirty || els.save.dataset.busy) { close(); return; }
    var ask = typeof window.confirmModal === 'function'
      ? window.confirmModal({ title: 'Discard your changes?', message: "Nothing is saved yet. If you close now, the changes you made here are lost.",
          confirmText: 'Discard', cancelText: 'Keep editing', danger: true })
      : Promise.resolve(window.confirm('Discard your changes?'));
    ask.then(function (ok) { if (ok) close(); });
  }

  function close() {
    if (!els || els.root.hidden) return;
    els.root.hidden = true;
    var back = current && current.trigger;
    if (back && back.isConnected && typeof back.focus === 'function') back.focus();
  }
  function isOpen() { return !!els && !els.root.hidden; }
  function showErr(msg) { els.err.textContent = msg; els.err.hidden = false; }

  function loadGroups() {
    if (groupsCache) return Promise.resolve(groupsCache);
    return fetch('/api/sharing/groups', { credentials: 'same-origin' })
      .then(function (r) { if (!r.ok) throw new Error('HTTP ' + r.status); return r.json(); })
      .then(function (gs) { groupsCache = gs || []; return groupsCache; });
  }

  /* The React island (web/src/islands/share-dialog) is THE dialog wherever
     its bundle loaded; this file then only hands it the request and runs the
     page's own callbacks when it answers. Without the island — a missing
     build — the dialog below is the fallback (ADR-FE-7 rule 4). */
  var islandOpen = null;
  // The island mounts into this element; every page that loads this file
  // gets one, so a page only adds the island's script tags. It runs before
  // the island's module script (both deferred, this one first).
  (function ensureIslandMount() {
    if (document.querySelector('[data-agnes-island="share-dialog"]')) return;
    var el = document.createElement('div');
    el.setAttribute('data-agnes-island', 'share-dialog');
    el.setAttribute('data-agnes-spa-portal', '');
    el.className = 'tailwindcss-preflight';
    (document.body || document.documentElement).appendChild(el);
  })();
  function island() {
    var el = document.querySelector('[data-agnes-island="share-dialog"]');
    return el && el.dataset.ready === '1' ? el : null;
  }
  function openInIsland(opts) {
    islandOpen = opts;
    document.dispatchEvent(new CustomEvent('agnes:share-dialog-open', {
      detail: {
        resourceType: opts.resourceType,
        resourceId: opts.resourceId,
        title: opts.title || '',
        note: opts.note || '',
        approvalRequired: !!opts.approvalRequired,
        draft: !!opts.draft,
        isAdmin: !!opts.isAdmin,
      },
    }));
  }
  function isIslandRequest(e) {
    var d = e.detail || {};
    return !!islandOpen && d.resourceType === islandOpen.resourceType && d.resourceId === islandOpen.resourceId;
  }
  document.addEventListener('agnes:share-dialog-saved', function (e) {
    if (!isIslandRequest(e)) return;
    var opts = islandOpen;
    var state = (e.detail && e.detail.state) || {};
    if (typeof opts.onSaved === 'function') opts.onSaved(state, opts.trigger);
    else refreshBadge(opts.trigger, state.visibility);
  });
  document.addEventListener('agnes:share-dialog-declines-seen', function (e) {
    if (!isIslandRequest(e)) return;
    if (typeof islandOpen.onDeclinesSeen === 'function') islandOpen.onDeclinesSeen();
  });
  document.addEventListener('agnes:share-dialog-closed', function (e) {
    if (!isIslandRequest(e)) return;
    var back = islandOpen.trigger;
    islandOpen = null;
    // After the island's modal has unmounted and done its own focus restore.
    setTimeout(function () {
      if (back && back.isConnected && typeof back.focus === 'function') back.focus();
    }, 60);
  });

  function open(opts) {
    opts = opts || {};
    if (!opts.resourceType || !opts.resourceId) return;
    if (island()) { openInIsland(opts); return; }
    build();
    current = opts;
    model = null;
    activeOption = -1;
    // A running coach-mark sits on a higher layer than any dialog and would
    // paint over this one; take it down the way the chat does when the user
    // acts (not marked seen, so it can be replayed).
    if (document.querySelector('.tour-overlay')) {
      import(window._agTourUrl || '/static/js/tour.js').then(function (m) { m.dismissActiveTour(); }).catch(function () {});
    }
    els.root.hidden = false;
    els.err.hidden = true;
    els.body.hidden = true;
    els.loading.hidden = false;
    els.loading.textContent = 'Loading groups…';
    els.rows.innerHTML = '';
    els.search.value = '';
    els.save.disabled = true;
    els.save.textContent = 'Save';
    els.summary.textContent = '';
    delete els.save.dataset.busy;
    els.subject.textContent = opts.title || 'this item';
    els.subject.title = opts.title || '';

    var type = encodeURIComponent(opts.resourceType);
    var id = encodeURIComponent(opts.resourceId);
    Promise.all([
      loadGroups(),
      fetch('/api/sharing/' + type + '/' + id, { credentials: 'same-origin' })
        .then(function (r) { if (!r.ok) throw new Error('HTTP ' + r.status); return r.json(); }),
    ]).then(function (out) {
      // A later open (another item) owns the dialog now; drop this answer.
      if (current !== opts) return;
      var groups = out[0];
      var state = out[1] || {};
      opts.approvalRequired = !!(opts.approvalRequired || state.approval_required);
      opts.draft = !!(opts.draft || state.is_draft);
      els.loading.hidden = true;
      if (!groups.length) {
        els.loading.hidden = false;
        els.loading.textContent = "You're not in any groups yet, so there's nobody to share with. "
          + 'Ask an admin to add you to a group.';
        return;
      }
      model = newModel(opts, groups, state);
      opts.pendingAtOpen = toSet(state.pending_group_ids);
      opts.grantedAtOpen = toSet(state.group_ids);
      els.body.hidden = false;
      els.listLabel.textContent = isAgentType(opts) ? 'Who can use it' : 'Who can see it';
      els.scope.textContent = "You can share with groups you're in. Need another team? Ask an admin.";
      // Sharing is limited to the caller's own groups for every type; an
      // admin can share into any group, so they get no hint.
      els.scope.hidden = !!opts.isAdmin || !!state.is_admin;
      setNoteLines(isAgentType(opts) ? agentNoteLines(opts) : [opts.note]);
      render();
      // The search IS how a group gets added, so land the caller on it.
      els.search.focus();
    }).catch(function (e) {
      if (current !== opts) return;
      console.error('share: load failed', e);
      els.loading.hidden = false;
      els.loading.textContent = "Sharing couldn't be loaded. ";
      var retry = document.createElement('button');
      retry.type = 'button';
      retry.className = 'btn btn-secondary btn-sm';
      retry.textContent = 'Try again';
      retry.addEventListener('click', function () { open(opts); });
      els.loading.appendChild(retry);
      retry.focus();
    });
  }

  function isAgentType(opts) { return !!opts && opts.resourceType === 'agent'; }
  function toSet(ids) { var s = {}; (ids || []).forEach(function (g) { s[g] = true; }); return s; }

  /* Everything the dialog shows, as plain data: what is true now (`granted`,
     `pending`, `declined`, `locked`) and what Save would change (`removed`,
     `added`, `levels`). Kept separate from the DOM so `buildRows` and
     `changeSummary` are pure. */
  function newModel(opts, groups, state) {
    var shareable = {};
    groups.forEach(function (g) { shareable[g.id] = g; });
    var locked = (state.locked_groups || []).map(function (lg) {
      return { id: lg.group_id, name: lg.name };
    });
    var lockedIds = toSet(locked.map(function (l) { return l.id; }));
    var onlyShareable = function (ids) {
      return (ids || []).filter(function (g) { return shareable[g] && !lockedIds[g]; });
    };
    return {
      agent: isAgentType(opts),
      approval: !!opts.approvalRequired,
      artifact: opts.resourceType === 'artifact',
      groups: groups,
      granted: onlyShareable(state.group_ids),
      pending: onlyShareable(state.pending_group_ids),
      declined: isAgentType(opts) ? (state.declined || []).slice() : [],
      locked: locked,
      levelsAtOpen: state.levels || {},
      // Artifacts can also be shared with people one by one; while any are,
      // the item is never "only you", whatever the groups say.
      people: (state.users || []).length,
      // An artifact's own audience setting ("everyone" / "public_link") reaches
      // people without any group grant; it is shown, not edited, here.
      audience: opts.resourceType === 'artifact' ? (state.audience || null) : null,
      removed: {},
      added: [],
      levels: Object.assign({}, state.levels || {}),
    };
  }

  function groupName(m, id) {
    for (var i = 0; i < m.groups.length; i++) {
      if (m.groups[i].id === id) return m.groups[i].is_everyone ? 'Everyone' : m.groups[i].name;
    }
    return null;
  }

  /* The rows of "Who can use it", newest intent first: groups about to be
     added, then waiting, declined, those that have it, and admin-added ones
     the caller can't change. Each row says its state in words, not colour
     alone, and lists only the actions that make sense for it. */
  function buildRows(m) {
    var rows = [];
    var declinedBy = {};
    m.declined.forEach(function (d) { declinedBy[d.group_id] = d; });
    m.added.forEach(function (id) {
      var everyone = id === 'everyone' || isEveryoneId(m, id);
      var again = !!declinedBy[id];
      rows.push({
        id: id, kind: 'added', name: groupName(m, id) || (again && declinedBy[id].group_name) || 'A group',
        status: again ? 'Will ask again' : (m.approval ? 'Will ask' : 'Will get access'), tone: 'info',
        meta: m.approval
          ? (everyone ? 'Every account, now and later · an admin takes a closer look at this one' : 'An admin reviews it after you save')
          : (everyone ? 'Every account, including people who join later' : 'Gets access when you save'),
        level: m.artifact && !everyone ? (m.levels[id] || 'read') : null,
        // Asking again keeps the admin's reason in view: it is what the
        // owner is answering.
        quote: again && declinedBy[id].note ? String(declinedBy[id].note).trim() : '',
        actions: [{ act: 'undo-add', label: again ? 'Undo' : 'Remove' }],
      });
    });
    m.pending.forEach(function (id) {
      var gone = !!m.removed[id];
      rows.push({
        id: id, kind: 'pending', name: groupName(m, id) || id, removing: gone,
        status: gone ? 'Will be withdrawn' : 'Waiting for approval', tone: gone ? 'neutral' : 'warn',
        meta: gone ? 'The request is withdrawn when you save' : 'An admin reviews it',
        actions: [gone ? { act: 'undo-remove', label: 'Undo' } : { act: 'remove', label: 'Withdraw' }],
      });
    });
    var hasIt = toSet(m.granted.concat(m.locked.map(function (l) { return l.id; })));
    m.declined.forEach(function (d) {
      if (m.added.indexOf(d.group_id) >= 0 || hasIt[d.group_id]) return;
      var who = d.decided_by_name ? 'Declined by ' + d.decided_by_name : 'Declined by an admin';
      rows.push({
        id: d.group_id, kind: 'declined', name: d.group_name || groupName(m, d.group_id) || 'A group',
        status: 'Declined', tone: 'danger',
        meta: who + (d.decided_at ? ' on ' + fmtDate(d.decided_at) : ''),
        quote: d.note ? String(d.note).trim() : '',
        noReason: !d.note,
        // Asking again needs a group the owner can still share into.
        actions: (groupName(m, d.group_id) ? [{ act: 'ask', label: 'Ask again' }] : [])
          .concat([{ act: 'dismiss', label: 'Dismiss', quiet: true }]),
      });
    });
    m.granted.forEach(function (id) {
      var gone = !!m.removed[id];
      var everyone = id === 'everyone' || isEveryoneId(m, id);
      rows.push({
        id: id, kind: 'granted', name: groupName(m, id) || id, removing: gone,
        status: gone ? 'Will lose access' : (m.agent ? 'Can use' : 'Can see'), tone: gone ? 'danger' : 'neutral',
        meta: gone ? 'Removed when you save' : (everyone ? 'Every account, including people who join later' : ''),
        level: m.artifact && !everyone && !gone ? (m.levels[id] || 'read') : null,
        actions: [gone ? { act: 'undo-remove', label: 'Undo' } : { act: 'remove', label: 'Remove', quiet: true }],
      });
    });
    if (m.audience) {
      rows.push({
        id: 'audience', kind: 'locked',
        name: m.audience === 'public_link' ? 'Anyone with the link' : 'Everyone in the organization',
        status: 'Can see', tone: 'neutral',
        meta: "Set in this artifact's own settings, not here", actions: [],
      });
    }
    m.locked.forEach(function (l) {
      rows.push({
        id: l.id, kind: 'locked', name: l.name, status: m.agent ? 'Can use' : 'Can see', tone: 'neutral',
        meta: m.agent ? 'Added by an admin · only an admin can remove it'
          : "Shared by someone else · you can't change it here",
        actions: [],
      });
    });
    return rows;
  }

  function isEveryoneId(m, id) {
    for (var i = 0; i < m.groups.length; i++) if (m.groups[i].id === id) return !!m.groups[i].is_everyone;
    return false;
  }

  /* What Save would do, counted: groups asked about (agents needing
     approval), given access (everything else), access removed and requests
     withdrawn, and access levels changed (artifacts). */
  function changes(m) {
    var removedGranted = m.granted.filter(function (g) { return m.removed[g]; });
    var withdrawn = m.pending.filter(function (g) { return m.removed[g]; });
    var levelChanges = m.artifact ? m.granted.filter(function (g) {
      return !m.removed[g] && (m.levels[g] || 'read') !== (m.levelsAtOpen[g] || 'read');
    }) : [];
    return {
      asks: m.approval ? m.added.length : 0,
      gives: m.approval ? 0 : m.added.length,
      removes: removedGranted.length,
      withdraws: withdrawn.length,
      levels: levelChanges.length,
    };
  }

  function plural(n, one, many) { return n + ' ' + (n === 1 ? one : many); }

  /* The footer sentence and the Save button's label, from the same counts. */
  function changeSummary(m) {
    var c = changes(m);
    var parts = [];
    var everyoneAdded = m.added.some(function (g) { return g === 'everyone' || isEveryoneId(m, g); });
    var others = m.added.length - (everyoneAdded ? 1 : 0);
    var whom = (everyoneAdded ? ['Everyone'] : []).concat(others ? [plural(others, 'group', 'groups')] : []).join(' and ');
    if (c.asks) parts.push('asks an admin about ' + whom);
    if (c.gives) parts.push('gives ' + whom + ' access');
    if (c.removes) parts.push('removes ' + plural(c.removes, 'group', 'groups'));
    if (c.withdraws) parts.push('withdraws ' + plural(c.withdraws, 'request', 'requests'));
    if (c.levels) parts.push('changes access for ' + plural(c.levels, 'group', 'groups'));
    var any = parts.length > 0;
    var text = any ? 'Saving ' + joinNames(parts) + '.' : 'No changes yet.';
    if (c.asks) text += " You'll get a notification when an admin decides.";
    else if (c.removes && !desiredGroupIds(m).length && !m.locked.length && !m.people && !m.audience) {
      text += m.agent ? ' Only you will be able to use it.' : ' Only you will see it.';
    }
    return {
      text: text,
      dirty: any,
      saveLabel: c.asks ? (c.asks === 1 ? 'Send request' : 'Send ' + c.asks + ' requests') : 'Save',
    };
  }

  function render() {
    if (!model) return;
    var rows = buildRows(model);
    els.rows.innerHTML = '';
    if (!rows.length && !model.people && !model.audience) {
      var empty = document.createElement('li');
      empty.className = 'share-dialog__empty';
      var t = document.createElement('strong');
      t.textContent = model.agent ? 'Only you can use it' : 'Only you can see this';
      var s = document.createElement('span');
      s.textContent = model.approval
        ? 'Add a group above. An admin reviews each new group before its members can use it.'
        : 'Add a group above to share it.';
      empty.appendChild(t);
      empty.appendChild(s);
      els.rows.appendChild(empty);
    }
    rows.forEach(function (r) { els.rows.appendChild(rowEl(r)); });
    var has = model.granted.filter(function (g) { return !model.removed[g]; }).length + model.locked.length;
    var waiting = model.pending.filter(function (g) { return !model.removed[g]; }).length;
    els.count.textContent = has || waiting
      ? plural(has, 'group', 'groups') + (waiting ? ' · ' + waiting + ' waiting' : '') : '';
    var sum = changeSummary(model);
    els.summary.textContent = sum.text;
    if (!els.save.dataset.busy) {
      els.save.textContent = sum.saveLabel;
      els.save.disabled = !sum.dirty;
    }
    if (document.activeElement === els.search && !els.options.hidden) renderOptions(true);
  }

  function rowEl(r) {
    var li = document.createElement('li');
    li.className = 'share-dialog__row share-dialog__row--' + r.kind + (r.removing ? ' is-removing' : '');
    li.dataset.groupId = r.id;
    var ico = document.createElement('span');
    ico.className = 'share-dialog__ico share-dialog__ico--' + r.tone;
    ico.innerHTML = r.kind === 'locked' ? LOCK_SVG : GROUP_SVG;
    var main = document.createElement('div');
    main.className = 'share-dialog__main';
    var line = document.createElement('div');
    line.className = 'share-dialog__line';
    var name = document.createElement('span');
    name.className = 'share-dialog__name';
    name.textContent = r.name;
    line.appendChild(name);
    // An artifact group that has it says how much through its level
    // (Reader / Commenter / Editor); a "Can see" pill beside it would repeat it.
    if (!(r.level && r.kind === 'granted')) {
      var badge = document.createElement('span');
      badge.className = 'badge' + (r.tone === 'neutral' ? '' : ' badge--' + r.tone) + ' share-dialog__status';
      badge.textContent = r.status;
      line.appendChild(badge);
    }
    main.appendChild(line);
    if (r.meta) {
      var meta = document.createElement('span');
      meta.className = 'share-dialog__meta';
      meta.textContent = r.meta;
      main.appendChild(meta);
    }
    var q = null;
    if (r.quote) {
      // A sibling of the row's columns, not inside the name column, so a
      // long reason uses the full width under the name AND the actions.
      q = document.createElement('blockquote');
      q.className = 'share-dialog__quote';
      q.textContent = r.quote;
    } else if (r.noReason) {
      var nr = document.createElement('span');
      nr.className = 'share-dialog__meta';
      nr.textContent = 'No reason given.';
      main.appendChild(nr);
    }
    li.appendChild(ico);
    li.appendChild(main);
    var acts = document.createElement('div');
    acts.className = 'share-dialog__acts';
    if (r.level) {
      var sel = document.createElement('select');
      sel.className = 'share-dialog__level';
      sel.setAttribute('aria-label', 'Access for ' + r.name);
      LEVELS.forEach(function (pair) {
        var opt = document.createElement('option');
        opt.value = pair[0];
        opt.textContent = pair[1];
        sel.appendChild(opt);
      });
      sel.value = r.level;
      sel.addEventListener('change', function () {
        model.levels[r.id] = sel.value;
        render();
        var again = els.rows.querySelector('[data-group-id="' + cssEscape(r.id) + '"] select');
        if (again) again.focus();
      });
      acts.appendChild(sel);
    }
    r.actions.forEach(function (a) {
      var b = document.createElement('button');
      b.type = 'button';
      b.className = 'btn btn-sm ' + (a.quiet ? 'btn-ghost' : 'btn-secondary');
      b.textContent = a.label;
      b.setAttribute('aria-label', a.label + ' ' + r.name);
      b.addEventListener('click', function () { act(a.act, r, b); });
      acts.appendChild(b);
    });
    if (r.kind === 'locked') {
      var lock = document.createElement('span');
      lock.className = 'share-dialog__locked-note';
      lock.textContent = 'Admin only';
      acts.appendChild(lock);
    }
    li.appendChild(acts);
    if (q) li.appendChild(q);
    return li;
  }

  function act(kind, r, btn) {
    if (kind === 'remove') model.removed[r.id] = true;
    else if (kind === 'undo-remove') delete model.removed[r.id];
    else if (kind === 'undo-add') model.added = model.added.filter(function (g) { return g !== r.id; });
    else if (kind === 'ask') model.added.push(r.id);
    else if (kind === 'dismiss') { dismissDecline(current, r.id, btn); return; }
    render();
    // Keep the keyboard where it was: the same row's first action.
    var again = els.rows.querySelector('[data-group-id="' + cssEscape(r.id) + '"] button');
    (again || els.rows.querySelector('button') || els.search).focus();
  }

  function cssEscape(s) { return window.CSS && CSS.escape ? CSS.escape(s) : String(s).replace(/"/g, '\\"'); }

  /* The search: every shareable group not already listed, Everyone first. */
  function availableGroups(m, query) {
    var listed = toSet(m.granted.concat(m.pending, m.added, m.locked.map(function (l) { return l.id; }),
      m.declined.map(function (d) { return d.group_id; })));
    var q = String(query || '').trim().toLowerCase();
    return m.groups.filter(function (g) {
      return !listed[g.id] && (!q || String(g.name).toLowerCase().indexOf(q) >= 0);
    }).sort(function (a, b) { return (b.is_everyone ? 1 : 0) - (a.is_everyone ? 1 : 0); });
  }

  var activeOption = -1;
  function renderOptions(show) {
    if (!model) return;
    var list = availableGroups(model, els.search.value);
    els.options.innerHTML = '';
    if (!show) {
      els.options.hidden = true;
      els.search.setAttribute('aria-expanded', 'false');
      return;
    }
    if (activeOption >= list.length) activeOption = list.length - 1;
    list.forEach(function (g, i) {
      var li = document.createElement('li');
      li.className = 'share-dialog__option' + (i === activeOption ? ' is-active' : '');
      li.id = 'share-dialog-opt-' + i;
      li.setAttribute('role', 'option');
      li.setAttribute('aria-selected', i === activeOption ? 'true' : 'false');
      var ico = document.createElement('span');
      ico.className = 'share-dialog__ico share-dialog__ico--neutral';
      ico.innerHTML = GROUP_SVG;
      var txt = document.createElement('span');
      txt.className = 'share-dialog__option-text';
      var n = document.createElement('span');
      n.textContent = g.is_everyone ? 'Everyone' : g.name;
      txt.appendChild(n);
      if (g.is_everyone) {
        var h = document.createElement('span');
        h.className = 'share-dialog__meta';
        h.textContent = 'Every account, including people who join later';
        txt.appendChild(h);
      }
      li.appendChild(ico);
      li.appendChild(txt);
      // mousedown, not click: the search keeps focus, so its blur doesn't
      // close the list before the pick lands.
      li.addEventListener('mousedown', function (e) { e.preventDefault(); addGroup(g.id); });
      els.options.appendChild(li);
    });
    if (!list.length) {
      var none = document.createElement('li');
      none.className = 'share-dialog__option share-dialog__option--none';
      none.setAttribute('role', 'option');
      none.setAttribute('aria-disabled', 'true');
      none.textContent = els.search.value.trim()
        ? 'No group matches “' + els.search.value.trim() + '”.'
        : 'Every group you can share with is already listed.';
      els.options.appendChild(none);
    }
    els.options.hidden = false;
    els.search.setAttribute('aria-expanded', 'true');
    if (activeOption >= 0) els.search.setAttribute('aria-activedescendant', 'share-dialog-opt-' + activeOption);
    else els.search.removeAttribute('aria-activedescendant');
  }

  function addGroup(id) {
    if (model.added.indexOf(id) < 0) model.added.push(id);
    els.search.value = '';
    activeOption = -1;
    render();
    renderOptions(true);
  }

  function onSearchKey(e) {
    var list = model ? availableGroups(model, els.search.value) : [];
    if (e.key === 'ArrowDown') {
      e.preventDefault();
      if (!els.options.hidden) activeOption = Math.min(list.length - 1, activeOption + 1);
      renderOptions(true);
    }
    else if (e.key === 'ArrowUp') { e.preventDefault(); activeOption = Math.max(0, activeOption - 1); renderOptions(true); }
    else if (e.key === 'Enter') {
      e.preventDefault();
      var pick = list[activeOption >= 0 ? activeOption : 0];
      if (pick && (activeOption >= 0 || list.length === 1 || els.search.value.trim())) addGroup(pick.id);
    } else if (e.key === 'Escape' && !els.options.hidden) {
      // First Escape closes the list; the next one closes the dialog.
      e.stopPropagation();
      activeOption = -1;
      renderOptions(false);
    }
  }

  var MONTHS_LOCALE = function () { return document.documentElement.lang || 'en'; };
  function fmtDate(iso) {
    var d = new Date(iso);
    if (isNaN(d.getTime())) return '';
    return d.toLocaleDateString(MONTHS_LOCALE(), { day: 'numeric', month: 'short' });
  }

  function setNoteLines(lines) {
    els.note.textContent = '';
    lines.filter(Boolean).forEach(function (t) {
      var p = document.createElement('span');
      var warn = typeof t === 'object' && t.warn;
      p.className = 'share-dialog__note-line' + (warn ? ' share-dialog__note-line--warn' : '');
      p.textContent = typeof t === 'object' ? t.text : t;
      els.note.appendChild(p);
    });
    els.note.hidden = !els.note.childNodes.length;
  }

  function agentNoteLines(opts) {
    var lines = [];
    lines.push("People in these groups can chat with this agent and read how it's set up. They can't change it.");
    lines.push('It answers with your data access, limited to what you attached.'
      + (opts.approvalRequired ? ' Approval also covers changes you make to this agent later.' : ''));
    if (opts.draft) lines.push({ warn: true, text: 'This agent is still a draft. People you share it with will see it as a draft.' });
    return lines;
  }

  function dismissDecline(opts, groupId, btn) {
    if (btn) btn.disabled = true;
    fetch('/api/sharing/' + encodeURIComponent(opts.resourceType) + '/' + encodeURIComponent(opts.resourceId) + '/declines/seen', {
      method: 'POST', credentials: 'same-origin',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ group_id: groupId })
    }).then(function (r) {
      if (!r.ok) throw new Error('HTTP ' + r.status);
      if (model) model.declined = model.declined.filter(function (d) { return d.group_id !== groupId; });
      render();
      (els.rows.querySelector('button') || els.search).focus();
      if (typeof opts.onDeclinesSeen === 'function') opts.onDeclinesSeen();
    }).catch(function (e) {
      console.error('share: dismiss decline failed', e);
      if (btn) btn.disabled = false;
      showErr("Couldn't dismiss that. Try again.");
    });
  }

  /* `data_app` is the one resource type whose sharing endpoint can answer a
     structured 409 asking for confirmation (`_guard_data_app_broad_share`,
     `app/api/sharing.py`) — a `broad_share_needs_confirmation` or
     `recipient_missing_package_grant` error naming what's risky, with a
     `hint`. No other shareable type (`collection`, `corpus_file`, `agent`)
     has `confirm_broad_share` at all, so this is scoped to `data_app` by
     error code rather than by status alone: a plain 409 elsewhere (or a
     `data_app` 409 with a different error) falls through to the generic
     "Could not save" handling unchanged. */
  var DATA_APP_CONFIRM_ERRORS = ['broad_share_needs_confirmation', 'recipient_missing_package_grant'];

  function isDataAppConfirmable(resourceType, status, body) {
    return resourceType === 'data_app' && status === 409 && body && body.detail
      && DATA_APP_CONFIRM_ERRORS.indexOf(body.detail.error) !== -1;
  }

  function askDataAppConfirm(detail) {
    var opts = {
      title: 'This share needs confirmation',
      message: detail.hint || 'Resend with confirmation to proceed anyway.',
      confirmText: 'Share anyway',
      cancelText: 'Cancel',
      danger: true,
    };
    if (typeof window.confirmModal === 'function') return window.confirmModal(opts);
    return Promise.resolve(window.confirm(opts.title + '\n\n' + opts.message));
  }

  function putShareState(opts, body) {
    return fetch('/api/sharing/' + encodeURIComponent(opts.resourceType) + '/'
          + encodeURIComponent(opts.resourceId), {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      credentials: 'same-origin',
      body: JSON.stringify(body),
    }).then(function (r) {
      return r.json().catch(function () { return {}; }).then(function (data) {
        return { ok: r.ok, status: r.status, data: data };
      });
    });
  }

  /* The PUT body: every shareable group that should end up with it or keep
     waiting. Locked (admin-added) groups are left out on purpose — the
     server preserves grants outside the caller's shareable set. */
  function desiredGroupIds(m) {
    var keep = function (g) { return !m.removed[g]; };
    var ids = m.granted.filter(keep).concat(m.pending.filter(keep), m.added);
    return ids.filter(function (g, i) { return ids.indexOf(g) === i; });
  }

  function save() {
    if (!current || !model) return;
    var ids = desiredGroupIds(model);
    var withdrawn = model.pending.filter(function (g) { return model.removed[g]; });
    var added = model.added.slice();
    var removed = model.granted.filter(function (g) { return model.removed[g]; });
    var grantsChanged = added.length > 0 || removed.length > 0;
    els.save.disabled = true;
    els.save.dataset.busy = '1';
    els.save.textContent = 'Saving…';
    // Nothing edits the list while it is being saved; an edit now would not
    // be in this PUT and would vanish when the dialog closes.
    els.body.inert = true;
    els.err.hidden = true;
    var opts = current;
    var isAgent = opts.resourceType === 'agent';
    var names = {};
    (groupsCache || []).forEach(function (g) { names[g.id] = g.name; });
    var nameOf = function (id) { return names[id] || 'this group'; };
    var body = { group_ids: ids };
    // Artifacts only: `levels` for every kept group above plain "read" — a
    // group being removed carries no level, so un-sharing also clears any
    // contribute/manage grant it held (server "reconcile to this end
    // state" contract, app/api/sharing.py::_apply_artifact_levels).
    if (opts.resourceType === 'artifact') {
      var levels = {};
      ids.forEach(function (g) {
        var lv = model.levels[g];
        if (lv && lv !== 'read') levels[g] = lv;
      });
      body.levels = levels;
    }

    putShareState(opts, body).then(function (res) {
      if (isDataAppConfirmable(opts.resourceType, res.status, res.data)) {
        return askDataAppConfirm(res.data.detail).then(function (proceed) {
          if (!proceed) return { ok: false, status: res.status, data: res.data, cancelled: true };
          return putShareState(opts, Object.assign({}, body, { confirm_broad_share: true }));
        });
      }
      return res;
    }).then(function (res) {
      if (res.cancelled) return null;
      if (!res.ok) {
        if (isAgent) { var fe = new Error(friendlySaveError(res)); fe.friendly = true; throw fe; }
        throw new Error(window.apiDetailText ? window.apiDetailText(res.data && res.data.detail, 'HTTP ' + res.status) : ('HTTP ' + res.status));
      }
      // Track C6: 202 means at least one group was queued for admin
      // approval rather than granted — carry the status through so the
      // toast can say so instead of claiming sharing is already updated.
      return { state: res.data, queued: res.status === 202 };
    }).then(function (result) {
      if (!result) return; // cancelled — nothing changed, dialog stays open
      var state = result.state;
      if (typeof opts.onSaved === 'function') opts.onSaved(state, opts.trigger);
      else refreshBadge(opts.trigger, state.visibility);
      close();
      if (window.appToast) {
        var msg = isAgent
          ? agentToast(result, state, added, removed, withdrawn, nameOf)
          : result.queued
            ? 'Share requested — waiting for admin approval'
            : (withdrawn.length && !grantsChanged)
              ? (withdrawn.length === 1 ? 'Share request withdrawn' : 'Share requests withdrawn')
              : (state.visibility === 'private' ? 'Sharing turned off' : 'Sharing updated');
        window.appToast({ kind: 'success', msg: msg });
      }
    }).catch(function (e) {
      if (isAgent && !(e && e.friendly)) console.error('share: save failed', e);
      showErr(isAgent ? (e && e.friendly ? e.message : "Sharing couldn't be saved. Try again.")
        : 'Could not save: ' + (e && e.message ? e.message : e));
    }).then(function () {
      delete els.save.dataset.busy;
      els.body.inert = false;
      render();
    });
  }

  /* Agents: a save error says what to do, never a raw code (SA-13). The raw
     code goes to the console for whoever is debugging. */
  function friendlySaveError(res) {
    var detail = res.data && res.data.detail;
    var code = typeof detail === 'string' ? detail
      : (detail && typeof detail === 'object' && detail.error) ? detail.error : '';
    console.error('share: save failed', res.status, code || detail);
    if (code === 'group_not_shareable') return "You can only share with groups you're in.";
    if (res.status === 403) return "You can't change sharing for this agent.";
    if (res.status === 409 && typeof detail === 'string' && /\s/.test(detail) && /[a-z]/i.test(detail)) return detail;
    return "Sharing couldn't be saved. Try again.";
  }

  function joinNames(list) {
    if (list.length <= 1) return list.join('');
    return list.slice(0, -1).join(', ') + ' and ' + list[list.length - 1];
  }

  /* Agents: the toast names the outcome (SA-18). */
  function agentToast(result, state, added, removed, withdrawn, nameOf) {
    if (result.queued) {
      var queuedIds = (state && state.pending_group_ids && state.pending_group_ids.length)
        ? state.pending_group_ids.filter(function (g) { return added.indexOf(g) >= 0; }) : added;
      var qn = queuedIds.map(nameOf);
      if (qn.length > 2) qn = [qn.length + ' groups'];
      return qn.length ? 'Request sent for ' + joinNames(qn) + ". You'll be notified." : "Request sent. You'll be notified.";
    }
    if (added.length && !removed.length) {
      return added.length === 1 ? nameOf(added[0]) + ' can use it now.'
        : 'Shared with ' + added.length + ' more groups.';
    }
    if (removed.length && !added.length) {
      if (state && state.visibility === 'private') return 'Only you can use it now.';
      return removed.length === 1 ? nameOf(removed[0]) + ' can no longer use it.'
        : removed.length + ' groups can no longer use it.';
    }
    if (withdrawn.length && !added.length && !removed.length) {
      return withdrawn.length === 1 ? 'Request withdrawn.' : 'Requests withdrawn.';
    }
    return 'Sharing updated.';
  }

  /* Re-render the badge that opened the dialog, in place. The state word,
     the glyph and the tint all follow the saved visibility — a badge left
     saying "Private" after the caller shared the item is the bug this
     replaces the old page-reload with. The badge KEEPS its control nature
     (button, caret, tooltip): it is still the way to change this. */
  function refreshBadge(el, visibility) {
    if (!el) return;
    var base = el.classList.contains('lib-vis') ? 'lib-vis' : 'detail-vis';
    if (!el.classList.contains(base)) return;
    var label = LABELS[visibility] || 'Private';
    el.className = base + ' ' + base + '--' + visibility + ' ' + base + '--editable';
    el.innerHTML = (visibility === 'private' ? LOCK_SVG : SHARE_SVG) + ' ' + label
      + CARET_SVG.replace('detail-vis__caret', base + '__caret');
    var title = label + ' — ' + (TITLES[visibility] || '').toLowerCase()
      + '. Change who can see ' + (el.dataset.shareTitle || 'this item') + '.';
    el.setAttribute('title', title);
    el.setAttribute('aria-label', 'Sharing: ' + title);
  }

  // Declarative entry point. preventDefault/stopPropagation so using the
  // control never doubles as "open this item" (a badge can sit inside a link).
  document.addEventListener('click', function (ev) {
    var el = ev.target.closest ? ev.target.closest('[data-share-open]') : null;
    if (!el) return;
    ev.preventDefault();
    ev.stopPropagation();
    open({
      resourceType: el.dataset.shareType,
      resourceId: el.dataset.shareId,
      title: el.dataset.shareTitle,
      note: el.dataset.shareNote || '',
      trigger: el,
    });
  });

  document.addEventListener('keydown', function (e) {
    if (e.key === 'Escape' && isOpen() && !document.querySelector('.confirm-modal:not([hidden]), [data-confirm-modal]:not([hidden])')) requestClose();
  });

  window.openShareDialog = open;
  window.closeShareDialog = close;
})();
