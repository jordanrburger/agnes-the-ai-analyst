/* =====================================================================
 * share_dialog.js — the ONE owner-facing sharing dialog.
 *
 * Groups come from GET /api/sharing/groups (the caller's memberships +
 * Everyone); the current state from GET /api/sharing/{type}/{id}; saving
 * is one idempotent PUT of the desired group set. The server preserves
 * grants to groups the caller can't share into, so an owner can never
 * revoke an admin's grant from here.
 *
 * Two ways in:
 *
 *   1. Declarative — any element carrying `data-share-open` plus
 *      `data-share-type` / `data-share-id` / `data-share-title` opens the
 *      dialog on click. When that element is a visibility badge
 *      (`.detail-vis`, `.lib-vis`) it is re-rendered from the saved state,
 *      so the badge the caller clicked IS both the control and the
 *      read-out. This is what makes the badge on a detail page work:
 *      before this, the badge was inert and the sharing control was a
 *      "Manage sharing" button that navigated to a dead URL.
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

  var els = null;          // built lazily on first open
  var groupsCache = null;  // /api/sharing/groups is per-caller, not per-item
  var current = null;      // {resourceType, resourceId, title, onSaved, trigger}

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
      '    <h2 id="share-dialog-title">Share</h2>' +
      '    <button type="button" class="share-dialog__x" data-share-close aria-label="Close">&times;</button>' +
      '  </div>' +
      '  <p class="share-dialog__subject"></p>' +
      '  <p class="share-dialog__expect" hidden></p>' +
      '  <div class="share-dialog__loading">Loading groups…</div>' +
      '  <div class="share-dialog__groups"></div>' +
      '  <p class="share-dialog__note" hidden></p>' +
      '  <div class="share-dialog__err" hidden></div>' +
      '  <div class="share-dialog__foot">' +
      '    <button type="button" class="btn btn-secondary" data-share-close>Cancel</button>' +
      '    <button type="button" class="btn btn-primary" data-share-save>Save</button>' +
      '  </div>' +
      '</div>';
    document.body.appendChild(root);
    els = {
      root: root,
      subject: root.querySelector('.share-dialog__subject'),
      expect: root.querySelector('.share-dialog__expect'),
      loading: root.querySelector('.share-dialog__loading'),
      groups: root.querySelector('.share-dialog__groups'),
      note: root.querySelector('.share-dialog__note'),
      err: root.querySelector('.share-dialog__err'),
      save: root.querySelector('[data-share-save]'),
    };
    root.querySelectorAll('[data-share-close]').forEach(function (b) {
      b.addEventListener('click', close);
    });
    els.save.addEventListener('click', save);
    return els;
  }

  // Closing returns focus to whatever opened the dialog — the badge, which is
  // where a keyboard caller was and where the state they just changed is shown.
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

  function open(opts) {
    opts = opts || {};
    if (!opts.resourceType || !opts.resourceId) return;
    build();
    current = opts;
    // A running coach-mark sits on a higher layer than any dialog and would
    // paint over this one; take it down the way the chat does when the user
    // acts (not marked seen, so it can be replayed).
    if (document.querySelector('.tour-overlay')) {
      import(window._agTourUrl || '/static/js/tour.js').then(function (m) { m.dismissActiveTour(); }).catch(function () {});
    }
    els.root.hidden = false;
    els.err.hidden = true;
    els.note.hidden = true;
    els.groups.innerHTML = '';
    els.loading.hidden = false;
    els.save.disabled = true;
    els.save.textContent = 'Save';
    delete els.save.dataset.busy;
    els.expect.hidden = true;
    els.subject.innerHTML = 'Choose who can use <b></b>.';
    els.subject.querySelector('b').textContent = opts.title || 'this item';

    var type = encodeURIComponent(opts.resourceType);
    var id = encodeURIComponent(opts.resourceId);
    Promise.all([
      loadGroups(),
      fetch('/api/sharing/' + type + '/' + id, { credentials: 'same-origin' })
        .then(function (r) { if (!r.ok) throw new Error('HTTP ' + r.status); return r.json(); }),
    ]).then(function (out) {
      var groups = out[0];
      var selected = {};
      (out[1].group_ids || []).forEach(function (g) { selected[g] = true; });
      // Track C6: an agent share an owner requested may be queued rather
      // than granted yet — checked (it reflects what the owner asked for)
      // but flagged, so the dialog never silently implies access exists.
      var pending = {};
      (out[1].pending_group_ids || []).forEach(function (g) { pending[g] = true; });
      opts.pendingAtOpen = pending;
      opts.grantedAtOpen = selected;
      var declined = {};
      (out[1].declined || []).forEach(function (d) { declined[d.group_id] = d; });
      var isAgent = opts.resourceType === 'agent';
      if (isAgent) {
        els.expect.textContent = 'An admin reviews each new group. Approval also covers changes you make to this agent later.';
        els.expect.hidden = false;
      }
      // Agent-only: an admin approves each NEW group (the caller says so via
      // `approvalRequired`, or the sharing state does). A draft is flagged
      // because recipients see it as one.
      opts.approvalRequired = !!(opts.approvalRequired || out[1].approval_required);
      opts.draft = !!(opts.draft || out[1].is_draft);
      // Artifacts only (spec §7): group_id -> "contribute"|"manage" ON
      // TOP OF the plain read grant above. `out[1].levels` is `null` for
      // every other resource type.
      var isArtifact = opts.resourceType === 'artifact';
      var levels = out[1].levels || {};
      els.loading.hidden = true;
      if (!groups.length) {
        els.note.textContent = "You're not in any groups yet, so there's nobody to share with. "
          + 'Ask an admin to add you to a group.';
        els.note.hidden = false;
        return;
      }
      groups.forEach(function (g) {
        var label = document.createElement('label');
        label.className = 'share-dialog__grp';
        var cb = document.createElement('input');
        cb.type = 'checkbox';
        cb.value = g.id;
        cb.checked = !!selected[g.id] || !!pending[g.id];
        var name = document.createElement('span');
        name.textContent = g.name;
        label.appendChild(cb);
        // The mark says GROUP. This list sits beside "Everyone" and the
        // item's own name, and a bare word here read as neither.
        if (window.AgnesKindGlyph) {
          var mark = document.createElement('span');
          mark.innerHTML = window.AgnesKindGlyph.groupGlyph();
          label.appendChild(mark.firstChild);
        }
        label.appendChild(name);
        var rowHint = document.createElement('span');
        rowHint.className = 'share-dialog__grp-hint';
        // A pending row says so even when it is Everyone (SA-03): the
        // "everyone here" gloss must not hide that nothing is granted yet.
        var baseHint = pending[g.id]
          ? 'waiting for approval · untick to withdraw'
          : (g.is_everyone ? 'everyone here' : '');
        rowHint.textContent = baseHint;
        rowHint.dataset.baseHint = baseHint;
        if (baseHint) label.appendChild(rowHint);
        else rowHint.hidden = true;
        // Agents: say what ticking/unticking will do, as it happens.
        if (isAgent) {
          label.appendChild(rowHint);
          cb.addEventListener('change', function () {
            var live = baseHint;
            if (pending[g.id] && !cb.checked) live = 'Will be withdrawn';
            else if (declined[g.id] && cb.checked) live = 'Will ask again';
            rowHint.textContent = live;
            rowHint.hidden = !live;
            var dl = els.groups.querySelector('.share-dialog__declined[data-group-id="' + g.id + '"]');
            if (dl) dl.hidden = cb.checked;
            updateSaveLabel();
          });
        }
        // Artifacts: a level select next to the checkbox, above the
        // plain read grant it rides on (app/artifacts/access.py::
        // LEVEL_ORDER). Not `is_everyone` — a level is a per-group
        // refinement, and "everyone" already carries only plain read.
        if (isArtifact && !g.is_everyone) {
          var levelSelect = document.createElement('select');
          levelSelect.className = 'share-dialog__level';
          levelSelect.dataset.groupId = g.id;
          [['read', 'Reader'], ['contribute', 'Commenter'], ['manage', 'Editor']].forEach(function (pair) {
            var opt = document.createElement('option');
            opt.value = pair[0];
            opt.textContent = pair[1];
            levelSelect.appendChild(opt);
          });
          levelSelect.value = levels[g.id] || 'read';
          label.appendChild(levelSelect);
        }
        els.groups.appendChild(label);
        // A decline stays until the owner asks again or dismisses it — opening
        // the dialog no longer clears it (SA-04).
        if (isAgent && declined[g.id] && !cb.checked) els.groups.appendChild(declinedLine(declined[g.id], g.id, opts));
      });
      // Groups an admin added that this caller is not in: shown, never
      // editable. They carry no checkbox, so a save leaves them as they are.
      // They already hold the agent, so they sit with the groups that have
      // access: right after the last ticked/waiting row (or first when none).
      if (isAgent) {
        var anchor = null;
        Array.prototype.forEach.call(els.groups.querySelectorAll('label.share-dialog__grp'), function (l) {
          var c = l.querySelector('input[type=checkbox]');
          if (c && c.checked) anchor = l;
        });
        var ref = anchor ? anchor.nextSibling : els.groups.firstChild;
        (out[1].locked_groups || []).forEach(function (lg) { els.groups.insertBefore(lockedRow(lg), ref); });
      }
      if (isAgent && !opts.isAdmin) {
        var scope = document.createElement('p');
        scope.className = 'share-dialog__scope';
        scope.textContent = "You can share with groups you're in. Need another team? Ask an admin.";
        els.groups.appendChild(scope);
      }
      // The item's own sentence when the caller passed one (a file's sharing
      // is not its folder's), otherwise the rule that always applies.
      if (isAgent) setNoteLines(agentNoteLines(opts));
      else setNoteLines([opts.note || 'Unchecking every group makes this private to you again.']);
      els.note.hidden = false;
      els.save.disabled = false;
      updateSaveLabel();
      // The checklist IS the dialog, so land the caller on it rather than
      // leaving focus behind on the badge they opened it from.
      var first = els.groups.querySelector('input[type=checkbox]');
      if (first) first.focus();
    }).catch(function (e) {
      els.loading.hidden = true;
      showErr('Could not load sharing: ' + (e && e.message ? e.message : e));
    });
  }

  function lockedRow(lg) {
    var row = document.createElement('div');
    row.className = 'share-dialog__grp share-dialog__grp--locked';
    row.dataset.lockedGroupId = lg.group_id;
    var ico = document.createElement('span');
    ico.className = 'share-dialog__lock';
    ico.innerHTML = LOCK_SVG;
    var name = document.createElement('span');
    name.textContent = lg.name;
    var hint = document.createElement('span');
    hint.className = 'share-dialog__grp-hint';
    hint.textContent = 'Added by an admin \u00b7 only an admin can remove it';
    row.appendChild(ico);
    row.appendChild(name);
    row.appendChild(hint);
    return row;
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
  }

  function agentNoteLines(opts) {
    var lines = [];
    if (opts.approvalRequired) lines.push("You'll get a notification when an admin decides.");
    lines.push("People in these groups can chat with this agent and read how it's set up. They can't change it.");
    lines.push('It answers with your data access, limited to what you attached.');
    if (opts.draft) lines.push({ warn: true, text: 'This agent is still a draft. People you share it with will see it as a draft.' });
    return lines;
  }

  // Primary button: "Send request" when this save would queue a NEW group for
  // approval (agents only), "Save" otherwise.
  function savingWouldQueue() {
    if (!current || current.resourceType !== 'agent' || !current.approvalRequired) return false;
    var granted = current.grantedAtOpen || {};
    var pend = current.pendingAtOpen || {};
    return Array.prototype.some.call(els.groups.querySelectorAll('input[type=checkbox]'), function (cb) {
      return cb.checked && !granted[cb.value] && !pend[cb.value];
    });
  }
  function updateSaveLabel() {
    if (els.save.dataset.busy) return;
    els.save.textContent = savingWouldQueue() ? 'Send request' : 'Save';
  }

  function declinedLine(d, groupId, opts) {
    var line = document.createElement('p');
    line.className = 'share-dialog__declined';
    line.dataset.groupId = groupId;
    var who = d.decided_by_name ? 'Declined by ' + d.decided_by_name : 'Declined by an admin';
    var date = d.decided_at ? fmtDate(d.decided_at) : '';
    var note = d.note ? String(d.note).trim() : '';
    var text = who + (date ? ' on ' + date : '') +
      (note ? ': \u201c' + note + '\u201d' + (/[.!?]$/.test(note) ? '' : '.') : '.') + ' ';
    line.appendChild(document.createTextNode(text));
    var btn = document.createElement('button');
    btn.type = 'button';
    btn.className = 'share-dialog__link';
    btn.textContent = 'Dismiss';
    btn.addEventListener('click', function () { dismissDecline(opts, groupId, line, btn); });
    line.appendChild(btn);
    return line;
  }

  function dismissDecline(opts, groupId, line, btn) {
    btn.disabled = true;
    fetch('/api/sharing/' + encodeURIComponent(opts.resourceType) + '/' + encodeURIComponent(opts.resourceId) + '/declines/seen', {
      method: 'POST', credentials: 'same-origin',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ group_id: groupId })
    }).then(function (r) {
      if (!r.ok) throw new Error('HTTP ' + r.status);
      if (line.parentNode) line.parentNode.removeChild(line);
      if (typeof opts.onDeclinesSeen === 'function') opts.onDeclinesSeen();
    }).catch(function (e) {
      console.error('share: dismiss decline failed', e);
      btn.disabled = false;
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

  function save() {
    if (!current) return;
    var checkboxes = Array.prototype.slice.call(els.groups.querySelectorAll('input[type=checkbox]'));
    var ids = checkboxes.filter(function (cb) { return cb.checked; }).map(function (cb) { return cb.value; });
    var withdrawn = Object.keys(current.pendingAtOpen || {}).filter(function (g) { return ids.indexOf(g) < 0; });
    var granted = current.grantedAtOpen || {};
    var grantsChanged = Object.keys(granted).some(function (g) { return ids.indexOf(g) < 0; }) ||
      ids.some(function (g) { return !granted[g] && !(current.pendingAtOpen || {})[g]; });
    els.save.disabled = true;
    els.save.dataset.busy = '1';
    els.save.textContent = 'Saving…';
    els.err.hidden = true;
    var opts = current;
    var isAgent = opts.resourceType === 'agent';
    var names = {};
    (groupsCache || []).forEach(function (g) { names[g.id] = g.name; });
    var nameOf = function (id) { return names[id] || 'this group'; };
    var added = ids.filter(function (g) { return !granted[g] && !(opts.pendingAtOpen || {})[g]; });
    var removed = Object.keys(granted).filter(function (g) { return ids.indexOf(g) < 0; });
    var body = { group_ids: ids };
    // Artifacts only: `levels` for every CHECKED group whose select
    // reads above plain "read" — an unchecked group carries no level even
    // if its select was left elevated, so un-sharing also clears any
    // contribute/manage grant it held (server "reconcile to this end
    // state" contract, app/api/sharing.py::_apply_artifact_levels).
    if (opts.resourceType === 'artifact') {
      var levels = {};
      checkboxes.forEach(function (cb) {
        if (!cb.checked) return;
        var sel = els.groups.querySelector('select.share-dialog__level[data-group-id="' + cb.value + '"]');
        if (sel && sel.value && sel.value !== 'read') levels[cb.value] = sel.value;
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
      els.save.disabled = false;
      delete els.save.dataset.busy;
      els.save.textContent = 'Save';
      updateSaveLabel();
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
    if (e.key === 'Escape' && isOpen()) close();
  });

  window.openShareDialog = open;
  window.closeShareDialog = close;
})();
