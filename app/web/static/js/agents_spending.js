(function (window, document) {
  'use strict';

  var KEY = 'spending';
  var esc = function (s) { return window.BuilderShell.esc(s); };
  var S = null;
  var gen = 0;
  var hostCollapsed = function () { return true; };

  var TASK_EXAMPLE = 'Buy hourly weather data for Prague from weather.example to feed the flood-risk dashboard';

  var MESSAGES = {
    standing_mandate_exists: 'This agent already has a standing budget. Revoke it first to set a new one.',
    allowance_missing: 'You have no spending allowance yet. Ask your wallet admin to set one.',
    allowance_frozen: 'Your spending allowance is frozen.',
    wallet_frozen: 'The company wallet is frozen.',
    wallet_not_provisioned: 'The company wallet is not set up yet.',
    wallet_disabled: 'Agent spending is switched off on this instance.',
    invalid_amount: 'Enter a valid USD amount; the per-purchase cap cannot exceed the budget.',
    invalid_period: 'Choose one-off or monthly.',
    task_required: 'Describe what the budget is for.',
    task_is_placeholder: 'That is interface text, not a task. Say what is bought and from whom or why, for example: ' + TASK_EXAMPLE,
    task_too_long: 'The task is too long. Keep it under 2000 characters.',
    mandate_revision_conflict: 'This budget changed while you were editing; review and save again.',
    purchase_in_flight: 'A purchase is in progress; try again in a moment.',
    spenders_owner_only: 'Only the agent\'s owner can choose who spends from this budget.',
    too_many_spenders: 'A budget can be shared with at most 50 people and groups.',
    spender_cannot_run_agent: 'That person or group cannot run this agent, so they cannot spend for it.',
    spender_not_found: 'No account matches that email.',
    spender_group_not_found: 'That group no longer exists.',
    amount_below_usage: 'The budget cannot be set below what has already been spent or is on its way to being paid.',
    no_changes: 'Nothing differs from the current budget.',
    expires_in_the_past: 'Pick an expiry date in the future.',
    agent_not_runnable: 'You cannot run this agent, so you cannot fund it.',
    chat_access_denied: 'You do not have chat access, so you cannot fund an agent.',
    mandate_not_found: 'That budget no longer exists.',
    mandate_not_active: 'That budget is no longer active.',
    not_mandate_owner: 'Only the person who set this budget can revoke it.',
    agent_not_selected_mode: 'This agent can reach everything you can, so it cannot get an agent token. Only an agent with its own scope can.',
    invalid_name: 'Give the token a name.',
    invalid_expiry: 'Choose an expiry between 1 day and 10 years.',
    agent_not_owned: 'Only the agent\'s owner can create its tokens.',
    agent_not_found: 'This agent no longer exists.'
  };

  var SCOPE_FIELDS = ['plugins_mode', 'connections_mode', 'tables_mode', 'memory_mode'];
  var TOKEN_DAYS = [['30', '30 days'], ['90', '90 days'], ['365', '1 year']];

  function ApiError(status, body) {
    var d = (body && body.detail) || {};
    this.status = status;
    this.code = (typeof d === 'object' && (d.code || d.kind)) || (body && body.error) || '';
    this.message = (typeof d === 'object' && d.message) || (typeof d === 'string' ? d : '');
    this.mandate = (typeof d === 'object' && d.mandate) || null;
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

  function errMsg(e) {
    if (e instanceof ApiError) {
      if (e.status === 501 || e.code === 'requires_postgres_backend') {
        return 'Agent spending needs the Postgres app-state backend, which this instance does not run.';
      }
      if (MESSAGES[e.code]) return MESSAGES[e.code];
      if (e.message) return e.message;
    }
    return 'Something went wrong. Try again.';
  }

  function readConfig() {
    var el = document.getElementById('ag-wallet-data');
    if (!el) return null;
    try { return JSON.parse(el.textContent); } catch (_e) { return null; }
  }

  function isoDay(offsetDays) {
    var d = new Date();
    d.setUTCDate(d.getUTCDate() + offsetDays);
    return d.toISOString().slice(0, 10);
  }

  function blankForm() {
    return { amount: '', period: 'none', expires: isoDay(30), cap: '', task: '' };
  }

  function editForm(m) {
    return {
      amount: String(m.amount_usd || ''),
      cap: m.per_purchase_cap_usd ? String(m.per_purchase_cap_usd) : '',
      expires: String(m.expires_at || '').slice(0, 10),
      task: String(m.task || '')
    };
  }

  function blankToken() {
    return { name: 'desktop', days: '90', busy: false, err: '', issued: null, copied: false };
  }

  function blankShare() { return { email: '', group: '', groups: null }; }

  function isOwner(a) { return !!a && a.mine === true; }

  function sharedFunding() {
    return !!S && !isOwner(S.agent) && !!S.funding && S.funding.source === 'shared' && !S.useOwn;
  }

  function payerName() {
    return (S.funding && S.funding.payer_name) || 'the agent owner';
  }

  function amountText(v) {
    if (v === null || v === undefined) return '';
    var t = String(v).trim();
    return /^\d+(\.\d+)?$/.test(t) ? '$' + t : '';
  }

  function scoped(a) {
    return SCOPE_FIELDS.every(function (f) { return a[f] === 'selected'; });
  }

  function enabled() { return !!readConfig(); }

  function open(a, o) {
    gen += 1;
    if (o && typeof o.isCollapsed === 'function') hostCollapsed = o.isCollapsed;
    S = null;
    if (!enabled() || !a || !a.id) return Promise.resolve();
    S = {
      agent: a, mandate: undefined, edit: null, err: '', msg: '', busy: false, form: blankForm(), tok: blankToken(),
      funding: isOwner(a) ? null : undefined, purchases: null, useOwn: false, share: blankShare()
    };
    var g = gen;
    if (isOwner(a)) return Promise.all([loadMandate(g), loadGroups(g)]);
    return Promise.all([loadMandate(g), loadFunding(g)]);
  }

  function loadGroups(g) {
    return api('/api/sharing/groups').then(function (rows) {
      if (g !== gen || !S) return;
      S.share.groups = (Array.isArray(rows) ? rows : []).filter(function (t) { return t && !t.is_everyone; });
      refresh();
    }).catch(function () {
      if (g !== gen || !S) return;
      S.share.groups = [];
      refresh();
    });
  }

  function loadFunding(g) {
    var agentId = S.agent.id;
    return api('/api/v1/wallet/funding?agent_id=' + encodeURIComponent(agentId)).then(function (res) {
      if (g !== gen || !S) return;
      S.funding = res && res.source ? res : null;
      refresh();
      if (S.funding && S.funding.source === 'shared') return loadPurchases(g);
    }).catch(function () {
      if (g !== gen || !S) return;
      S.funding = null;
      refresh();
    });
  }

  function loadPurchases(g) {
    var found = [];
    var pages = 0;
    function next(cursor) {
      var url = '/api/v1/wallet/my/purchases?limit=50&agent=' + encodeURIComponent(S.agent.id) +
        (cursor ? '&cursor=' + encodeURIComponent(cursor) : '');
      return api(url).then(function (res) {
        if (g !== gen || !S) return;
        pages += 1;
        found = found.concat(((res && res.purchases) || []).filter(function (p) {
          return p.payer && p.spent_by && p.payer.id !== p.spent_by.id;
        }));
        if (found.length < 10 && res && res.next_cursor && !res.last_page && pages < 10) return next(res.next_cursor);
        S.purchases = { rows: found.slice(0, 10), incomplete: found.length < 10 && !!(res && res.next_cursor && !res.last_page) };
        refresh();
      });
    }
    return next(null).catch(function () {
      if (g !== gen || !S) return;
      S.purchases = { rows: found.slice(0, 10), incomplete: true };
      refresh();
    });
  }
  function close() { gen += 1; S = null; }

  function loadMandate(g) {
    var url = '/api/v1/wallet/mandates?status=active&limit=500&agent_id=' + encodeURIComponent(S.agent.id);
    return api(url).then(function (rows) {
      if (g !== gen || !S) return;
      var hit = (rows || []).filter(function (m) { return m.agent_id === S.agent.id && !m.session_id && m.status === 'active'; })[0];
      S.mandate = hit || null;
      S.err = '';
      refresh();
    }).catch(function (e) {
      if (g !== gen || !S) return;
      S.mandate = null;
      S.err = errMsg(e);
      refresh();
    });
  }

  function money(v) { return '$' + esc(v); }

  function allowanceHtml() {
    var cfg = readConfig() || {};
    var al = cfg.allowance;
    if (cfg.available === false) {
      return '<div class="ag-note ag-note--warn">Agent spending needs the Postgres app-state backend, which this instance does not run.</div>';
    }
    if (!al) {
      return '<div class="ag-note ag-note--warn">You have no spending allowance yet. Ask your wallet admin to set one before you give an agent a budget.</div>';
    }
    var left = function (cap, spent) {
      var n = Math.max(0, Number(cap) - Number(spent));
      return n.toFixed(2);
    };
    return '<div class="ag-note' + (al.frozen ? ' ag-note--warn' : '') + '">You pay from your own spending allowance: ' +
      money(left(al.daily_usd, al.spent_today_usd)) + ' of ' + money(al.daily_usd) + ' left today, ' +
      money(left(al.monthly_usd, al.spent_month_usd)) + ' of ' + money(al.monthly_usd) + ' left this month.' +
      (al.frozen ? ' Your allowance is frozen.' : '') + '</div>';
  }

  function sharedHtml() {
    var who = payerName();
    var notice = S.funding.switched_from && S.funding.notice
      ? '<div class="ag-note ag-note--warn" data-sp-switched>' + esc(S.funding.notice) + '</div>' : '';
    return '<div class="ag-note" data-sp-shared>Paid from ' + esc(who) + '\'s budget. Your runs of this agent are paid from ' +
        esc(who) + '\'s budget. You see your own purchases, not its balance.</div>' +
      notice +
      purchasesHtml() +
      '<div class="ag-sch-foot">' +
        '<button type="button" class="cc-btn" data-sp-use-own>Use my own budget instead</button>' +
      '</div>';
  }

  function purchaseRowHtml(p) {
    var merchant = p.merchant ? (p.merchant.display_name || p.merchant.origin || '') : '';
    var amount = amountText(p.amount_usd);
    return '<div class="ag-row-desc" data-sp-purchase>' + esc(merchant || p.resource_url || 'Purchase') +
      (amount ? ' · ' + esc(amount) : '') +
      (p.payment_state ? ' · ' + esc(p.payment_state) : '') +
      (p.reserved_at ? ' · ' + esc(String(p.reserved_at).slice(0, 10)) : '') + '</div>';
  }

  function purchasesHtml() {
    var pu = S.purchases;
    if (!pu) return '<p class="ag-row-desc">Loading your purchases…</p>';
    return '<div class="ag-row-name">Your purchases from this budget</div>' +
      (pu.rows.length ? pu.rows.map(purchaseRowHtml).join('') : (pu.incomplete ? '' : '<div class="ag-row-desc">Nothing bought yet.</div>')) +
      (pu.incomplete ? '<div class="ag-row-desc ag-row-desc--warn" data-sp-incomplete>Some of your purchases could not be loaded. Reload to try again.</div>' : '');
  }

  function noBudgetHtml() {
    if (isOwner(S.agent) || !S.funding || S.funding.source !== 'none') return '';
    return '<div class="ag-note" data-sp-none>No budget pays for your runs of this agent yet. ' +
      'Set your own below, or ask the agent\'s owner to share theirs. Without one, a purchase is refused with <code>no_active_mandate</code>.</div>';
  }

  function backToSharedHtml() {
    if (isOwner(S.agent) || !S.funding || S.funding.source !== 'shared' || !S.useOwn) return '';
    return '<div class="ag-sch-foot"><button type="button" class="cc-btn" data-sp-use-shared>Keep using ' +
      esc(payerName()) + '\'s budget</button></div>';
  }

  function spenderLabel(sp) {
    var name = sp.name || sp.email || sp.id;
    return (sp.type === 'group' ? 'Group ' : '') + name + (sp.type === 'user' && sp.email && sp.name ? ' (' + sp.email + ')' : '');
  }

  function ownerShareHtml(m) {
    if (!isOwner(S.agent) || !m || S.edit) return '';
    var list = m.spenders || [];
    var rows = list.length ? list.map(function (sp) {
      return '<div class="ag-row" data-sp-spender>' +
        '<div class="ag-row-body"><div class="ag-row-name">' + esc(spenderLabel(sp)) + '</div></div>' +
        '<button type="button" class="cc-btn ag-del-btn" data-sp-spender-remove="' + esc(sp.type + ':' + sp.id) + '"' +
          (S.busy ? ' disabled' : '') + '>Remove</button></div>';
    }).join('') : '<div class="ag-row-desc" data-sp-no-spenders>Only you can spend from this budget.</div>';
    var groups = S.share.groups || [];
    var groupOptions = '<option value="">Choose a group</option>' + groups.map(function (t) {
      return '<option value="' + esc(t.id) + '"' + (S.share.group === t.id ? ' selected' : '') + '>' + esc(t.name) + '</option>';
    }).join('');
    return '<div class="ag-row-name" data-sp-share-title>Others who may spend from this budget</div>' +
      '<span class="ag-hint">Everything they buy counts against your allowance and this budget. A group includes people who join it later. Their own budget for this agent is used first.</span>' +
      rows +
      '<label class="ag-field"><span>Add a person <em>— by email</em></span>' +
        '<input type="text" data-sp-share="email" value="' + esc(S.share.email) + '" placeholder="name@example.com" autocomplete="off" maxlength="200"></label>' +
      '<div class="ag-sch-foot"><button type="button" class="cc-btn" data-sp-spender-add-user' + (S.busy ? ' disabled' : '') + '>Add person</button></div>' +
      '<label class="ag-field"><span>Add a group</span><select data-sp-share="group">' + groupOptions + '</select></label>' +
      '<div class="ag-sch-foot"><button type="button" class="cc-btn" data-sp-spender-add-group' + (S.busy ? ' disabled' : '') + '>Add group</button></div>';
  }

  function introHtml() {
    if (!isOwner(S.agent)) {
      return '<div class="ag-note">This is USD spending on paid services, separate from the model token budget. ' +
        'This is your own budget for your runs of this agent. It is a standing budget: one-off, or resetting every ' +
        'month, until it expires or you revoke it.</div>';
    }
    return '<div class="ag-note">This is USD spending on paid services, separate from the model token budget. ' +
      'This agent\'s agent tokens (PATs) can spend this budget. It is a standing budget: one-off, or resetting every ' +
      'month, until it expires or you revoke it.</div>';
  }

  function editHtml(m) {
    var f = S.edit;
    return '<label class="ag-field"><span>Budget <em>— USD</em></span>' +
        '<input type="text" inputmode="decimal" data-sp-edit-field="amount" value="' + esc(f.amount) + '" autocomplete="off"></label>' +
      '<label class="ag-field"><span>Expires</span>' +
        '<input type="date" data-sp-edit-field="expires" value="' + esc(f.expires) + '"></label>' +
      '<label class="ag-field"><span>Per-purchase cap <em>— optional, USD</em></span>' +
        '<input type="text" inputmode="decimal" data-sp-edit-field="cap" value="' + esc(f.cap) + '" placeholder="No cap" autocomplete="off"></label>' +
      '<label class="ag-field"><span>What it is for</span>' +
        '<input type="text" data-sp-edit-field="task" value="' + esc(f.task) + '" maxlength="2000" autocomplete="off"></label>' +
      '<span class="ag-hint">Name what is bought and from whom or why. Purchases already being paid are not affected; a purchase the agent started before you update is refused and the agent retries it. Updating applies right away.</span>' +
      '<div class="ag-sch-foot">' +
        '<button type="button" class="cc-btn cc-btn--primary" data-sp-edit-save' + (S.busy ? ' disabled' : '') + '>' + (S.busy ? 'Updating…' : 'Update budget') + '</button>' +
        '<button type="button" class="cc-btn" data-sp-edit-cancel' + (S.busy ? ' disabled' : '') + '>Cancel</button>' +
      '</div>';
  }

  function duration(s) {
    if (s % 3600 === 0) return (s / 3600) + ' h';
    if (s % 60 === 0) return (s / 60) + ' min';
    return s + ' s';
  }

  function windowHtml(m) {
    var s = m.authorization_ceiling_seconds;
    if (typeof s === 'number') {
      return '<span class="ag-hint" data-sp-window>Payment window for newly signed payments: up to ' + esc(duration(s)) + '. ' +
        'A merchant can collect a signed payment until its window ends. Until it is collected, or confirmed unused after the window, ' +
        'the amount counts as outstanding. Revoking stops new payments and re-sends, not a payment the merchant already holds.</span>';
    }
    if (m.authorization_ceiling_error) {
      return '<span class="ag-hint" data-sp-window>Payment window: misconfigured on this instance, so no new payment is signed. Ask an admin.</span>';
    }
    return '';
  }

  function mandateHtml(m) {
    if (S.edit) return editHtml(m);
    var expires = String(m.expires_at || '').slice(0, 10);
    return '<div class="ag-row">' +
      '<div class="ag-row-body">' +
        '<div class="ag-row-name">' + money(m.amount_usd) + ' ' + (m.period === 'monthly' ? 'per month' : 'one-off') + '</div>' +
        '<div class="ag-row-desc">' + esc(m.task) + '</div>' +
        '<div class="ag-row-desc">Expires ' + esc(expires) +
          (m.per_purchase_cap_usd ? ' · at most ' + money(m.per_purchase_cap_usd) + ' per purchase' : '') + '</div>' +
      '</div>' +
      '<button type="button" class="cc-btn" data-sp-edit-open' + (S.busy ? ' disabled' : '') + '>Edit</button>' +
      '<button type="button" class="cc-btn ag-del-btn" data-sp-revoke="' + esc(m.id) + '"' + (S.busy ? ' disabled' : '') + '>Revoke</button>' +
    '</div>' +
    '<span class="ag-hint">Edit the budget, cap, expiry or task, or revoke it to stop all spending.</span>' +
    windowHtml(m);
  }

  function formHtml() {
    var f = S.form;
    var opt = function (v, label) { return '<option value="' + v + '"' + (f.period === v ? ' selected' : '') + '>' + label + '</option>'; };
    return '<label class="ag-field"><span>Budget <em>— USD</em></span>' +
        '<input type="text" inputmode="decimal" data-sp-field="amount" value="' + esc(f.amount) + '" placeholder="e.g. 5.00" autocomplete="off"></label>' +
      '<label class="ag-field"><span>Period</span><select data-sp-field="period">' +
        opt('none', 'One-off') + opt('monthly', 'Monthly, resets each month') + '</select></label>' +
      '<label class="ag-field"><span>Expires</span>' +
        '<input type="date" data-sp-field="expires" value="' + esc(f.expires) + '"></label>' +
      '<label class="ag-field"><span>Per-purchase cap <em>— optional, USD</em></span>' +
        '<input type="text" inputmode="decimal" data-sp-field="cap" value="' + esc(f.cap) + '" placeholder="No cap" autocomplete="off"></label>' +
      '<label class="ag-field"><span>What it is for</span>' +
        '<input type="text" data-sp-field="task" value="' + esc(f.task) + '" maxlength="2000" placeholder="e.g. ' + esc(TASK_EXAMPLE) + '" autocomplete="off"></label>' +
      '<span class="ag-hint">Name what is bought and from whom or why. The agent can only spend on what this describes.</span>' +
      '<div class="ag-sch-foot">' +
        '<button type="button" class="cc-btn cc-btn--primary" data-sp-save' + (S.busy ? ' disabled' : '') + '>' + (S.busy ? 'Saving…' : 'Set budget') + '</button>' +
      '</div>';
  }

  function issuedHtml(issued) {
    var server = window.location.origin;
    var dir = '~/.config/agnes-' + (S.agent.slug || S.agent.id);
    var commands = 'export AGNES_CONFIG_DIR=' + dir + '\n' +
      'agnes auth import-token --server ' + server + ' --skip-verify\n' +
      'agnes wallet status';
    return '<div class="ag-note ag-note--warn">Copy the token now. It is shown once and cannot be retrieved again.</div>' +
      '<pre class="aa-pre">' + esc(issued.token) + '</pre>' +
      '<div class="ag-sch-foot">' +
        '<button type="button" class="cc-btn" data-sp-tok-copy>' + (S.tok.copied ? 'Copied' : 'Copy token') + '</button>' +
        '<button type="button" class="cc-btn" data-sp-tok-done>Done</button>' +
      '</div>' +
      '<span class="ag-hint">On the desktop, in a terminal, run:</span>' +
      '<pre class="aa-pre">' + esc(commands) + '</pre>' +
      '<span class="ag-hint">' + (issued.expires_at ? 'It expires on ' + esc(String(issued.expires_at).slice(0, 10)) + '. ' : '') +
        'The token acts as this agent, never as you, and spends the budget above.</span>';
  }

  function tokenFormHtml() {
    var t = S.tok;
    var opt = function (pair) {
      return '<option value="' + esc(pair[0]) + '"' + (t.days === pair[0] ? ' selected' : '') + '>' + esc(pair[1]) + '</option>';
    };
    return '<label class="ag-field"><span>Token name</span>' +
        '<input type="text" data-sp-tok="name" value="' + esc(t.name) + '" maxlength="200" autocomplete="off"></label>' +
      '<label class="ag-field"><span>Expires after</span><select data-sp-tok="days">' +
        TOKEN_DAYS.map(opt).join('') + '</select></label>' +
      '<div class="ag-sch-foot">' +
        '<button type="button" class="cc-btn" data-sp-tok-create' + (t.busy ? ' disabled' : '') + '>' +
          (t.busy ? 'Creating…' : 'Create token') + '</button>' +
      '</div>';
  }

  function tokenHtml() {
    if (!isOwner(S.agent)) return '';
    var t = S.tok;
    var inner;
    if (!scoped(S.agent)) inner = '<div class="ag-note ag-note--warn">' + esc(MESSAGES.agent_not_selected_mode) + '</div>';
    else if (t.issued) inner = issuedHtml(t.issued);
    else inner = tokenFormHtml();
    return '<div class="ag-row-name">Create agent token for desktop use</div>' +
      '<span class="ag-hint">A desktop coding agent such as Claude Code uses it with <code>agnes wallet</code> to spend this agent\'s budget.</span>' +
      inner +
      '<div class="ag-sch-err"' + (t.err ? '' : ' hidden') + '>' + esc(t.err) + '</div>';
  }

  function bodyHtml() {
    if (!S) return '<div class="ag-note">Save the agent first, then give it a spending budget.</div>';
    var inner;
    if (S.mandate === undefined || S.funding === undefined) inner = '<p class="ag-row-desc">Loading budget…</p>';
    else if (sharedFunding()) {
      return sharedHtml() + '<div class="ag-sch-err" data-sp-err' + (S.err ? '' : ' hidden') + '>' + esc(S.err) + '</div>';
    }
    else if (S.mandate) inner = mandateHtml(S.mandate) + ownerShareHtml(S.mandate);
    else inner = noBudgetHtml() + backToSharedHtml() + formHtml();
    return introHtml() + allowanceHtml() + inner +
      '<div class="ag-sch-err" data-sp-err' + (S.err ? '' : ' hidden') + '>' + esc(S.err) + '</div>' +
      tokenHtml();
  }

  function summary() {
    if (!S) return 'Save the agent first';
    if (S.mandate === undefined || S.funding === undefined) return '…';
    if (sharedFunding()) return 'Paid from ' + payerName();
    if (!S.mandate) return 'No budget';
    return '$' + S.mandate.amount_usd + (S.mandate.period === 'monthly' ? ' / month' : '');
  }

  function sectionHtml(a, no, isNew) {
    if (!enabled()) return '';
    if (isNew || !a || !a.id) S = null;
    else if (!S || S.agent.id !== a.id) open(a);
    else S.agent = a;
    return window.BuilderShell.section({
      key: KEY, no: no, title: 'Spending', note: 'what it may buy',
      sub: isOwner(a) ? 'A USD budget for paid services, paid from your own spending allowance.' : 'What pays for your runs of this agent: your own USD budget, or the owner\'s if they shared it.',
      summary: summary(),
      body: '<div data-sp-body>' + bodyHtml() + '</div>',
      collapsed: !!hostCollapsed(KEY)
    });
  }

  function refresh() {
    var body = document.querySelector('[data-sp-body]');
    if (body) body.innerHTML = bodyHtml();
    var sum = document.querySelector('[data-sec="' + KEY + '"] .ag-sec-sum');
    if (sum) sum.textContent = summary();
  }

  function parseUsd(raw) {
    var t = String(raw || '').trim();
    return /^\d+(\.\d{1,6})?$/.test(t) ? t : null;
  }

  function save() {
    var f = S.form;
    var amount = parseUsd(f.amount);
    var cap = f.cap.trim() ? parseUsd(f.cap) : null;
    if (!amount || Number(amount) <= 0) { S.err = MESSAGES.invalid_amount; refresh(); return; }
    if (f.cap.trim() && !cap) { S.err = MESSAGES.invalid_amount; refresh(); return; }
    if (!f.task.trim()) { S.err = MESSAGES.task_required; refresh(); return; }
    if (!f.expires) { S.err = MESSAGES.expires_in_the_past; refresh(); return; }
    var body = {
      agent_id: S.agent.id, session_id: null, amount_usd: amount, period: f.period,
      task: f.task.trim(), expires_at: f.expires + 'T23:59:59Z'
    };
    if (cap) body.per_purchase_cap_usd = cap;
    var g = gen;
    S.busy = true; S.err = ''; refresh();
    api('/api/v1/wallet/mandates', { method: 'POST', body: body }).then(function (m) {
      if (g !== gen || !S) return;
      S.busy = false; S.mandate = m; S.form = blankForm(); S.useOwn = false;
      if (!isOwner(S.agent)) S.funding = { source: 'own', mandate_id: m.id };
      refresh();
    }).catch(function (e) {
      if (g !== gen || !S) return;
      S.busy = false; S.err = errMsg(e); refresh();
    });
  }

  function saveEdit() {
    var f = S.edit;
    var m = S.mandate;
    var amount = parseUsd(f.amount);
    var cap = f.cap.trim() ? parseUsd(f.cap) : null;
    if (!amount || Number(amount) <= 0) { S.err = MESSAGES.invalid_amount; refresh(); return; }
    if (f.cap.trim() && !cap) { S.err = MESSAGES.invalid_amount; refresh(); return; }
    if (!f.task.trim()) { S.err = MESSAGES.task_required; refresh(); return; }
    if (!f.expires) { S.err = MESSAGES.expires_in_the_past; refresh(); return; }
    var body = { expected_revision: m.revision };
    if (f.task.trim() !== m.task) body.task = f.task.trim();
    if (amount !== String(m.amount_usd)) body.amount_usd = amount;
    if (cap !== (m.per_purchase_cap_usd ? String(m.per_purchase_cap_usd) : null)) body.per_purchase_cap_usd = cap;
    if (f.expires !== String(m.expires_at || '').slice(0, 10)) body.expires_at = f.expires + 'T23:59:59Z';
    if (Object.keys(body).length === 1) { S.err = MESSAGES.no_changes; refresh(); return; }
    var g = gen;
    S.busy = true; S.err = ''; refresh();
    api('/api/v1/wallet/mandates/' + encodeURIComponent(m.id), { method: 'PATCH', body: body }).then(function (updated) {
      if (g !== gen || !S) return;
      S.busy = false; S.mandate = updated; S.edit = null; refresh();
    }).catch(function (e) {
      if (g !== gen || !S) return;
      S.busy = false; S.err = errMsg(e);
      if (recoverConflict(e, g)) return;
      refresh();
    });
  }

  function recoverConflict(e, g) {
    if (!(e instanceof ApiError) || e.code !== 'mandate_revision_conflict') return false;
    var message = MESSAGES.mandate_revision_conflict;
    S.edit = null;
    if (e.mandate && Array.isArray(e.mandate.spenders)) {
      S.mandate = e.mandate;
      S.err = message;
      refresh();
      return true;
    }
    loadMandate(g).then(function () { if (g === gen && S) { S.err = message; refresh(); } });
    return true;
  }

  function currentRefs() {
    return ((S.mandate && S.mandate.spenders) || []).map(function (sp) { return { type: sp.type, id: sp.id }; });
  }

  function saveSpenders(refs, onDone) {
    var m = S.mandate;
    if (!m || !isOwner(S.agent)) return;
    var g = gen;
    S.busy = true; S.err = ''; refresh();
    api('/api/v1/wallet/mandates/' + encodeURIComponent(m.id), {
      method: 'PATCH', body: { expected_revision: m.revision, spenders: refs }
    }).then(function (updated) {
      if (g !== gen || !S) return;
      S.busy = false; S.mandate = updated;
      if (onDone) onDone();
      refresh();
    }).catch(function (e) {
      if (g !== gen || !S) return;
      S.busy = false; S.err = errMsg(e);
      if (recoverConflict(e, g)) return;
      refresh();
    });
  }

  function addSpender(type) {
    var value = type === 'user' ? String(S.share.email || '').trim() : String(S.share.group || '').trim();
    if (!value) return;
    var refs = currentRefs();
    var lower = value.toLowerCase();
    var listed = ((S.mandate && S.mandate.spenders) || []).some(function (sp) {
      return sp.type === type && (String(sp.id).toLowerCase() === lower || String(sp.email || '').toLowerCase() === lower);
    });
    if (listed) { S.err = ''; S.share.email = ''; S.share.group = ''; refresh(); return; }
    refs.push({ type: type, id: value });
    saveSpenders(refs, function () { if (type === 'user') S.share.email = ''; else S.share.group = ''; });
  }

  function removeSpender(key) {
    var refs = currentRefs().filter(function (r) { return r.type + ':' + r.id !== key; });
    saveSpenders(refs);
  }

  function revoke(id) {
    var g = gen;
    S.busy = true; S.err = ''; refresh();
    api('/api/v1/wallet/mandates/' + encodeURIComponent(id), { method: 'DELETE' }).then(function () {
      if (g !== gen || !S) return;
      S.busy = false; S.mandate = null;
      if (isOwner(S.agent)) { refresh(); return; }
      S.funding = undefined; S.purchases = null; S.useOwn = false; refresh();
      return loadFunding(g);
    }).catch(function (e) {
      if (g !== gen || !S) return;
      S.busy = false; S.err = errMsg(e); refresh();
    });
  }

  function createToken() {
    var t = S.tok;
    var name = String(t.name || '').trim();
    if (!name) { t.err = MESSAGES.invalid_name; refresh(); return; }
    var days = parseInt(t.days, 10);
    if (!(days > 0)) { t.err = MESSAGES.invalid_expiry; refresh(); return; }
    var g = gen;
    t.busy = true; t.err = ''; refresh();
    api('/api/v1/agents/' + encodeURIComponent(S.agent.id) + '/tokens', {
      method: 'POST', body: { name: name, expires_in_days: days }
    }).then(function (res) {
      if (g !== gen || !S) return;
      S.tok.busy = false;
      S.tok.issued = res && res.token ? { token: res.token, expires_at: res.expires_at } : null;
      if (!S.tok.issued) S.tok.err = errMsg(null);
      refresh();
    }).catch(function (e) {
      if (g !== gen || !S) return;
      S.tok.busy = false; S.tok.err = errMsg(e); refresh();
    });
  }

  function copyToken() {
    var issued = S.tok.issued;
    if (!issued || !window.navigator || !window.navigator.clipboard) return;
    window.navigator.clipboard.writeText(issued.token).then(function () {
      if (!S || S.tok.issued !== issued) return;
      S.tok.copied = true; refresh();
    }).catch(function () {
      if (!S || S.tok.issued !== issued) return;
      S.tok.err = 'Copy failed. Select the token and copy it by hand.'; refresh();
    });
  }

  document.addEventListener('click', function (ev) {
    if (!S || !ev.target.closest) return;
    var t = ev.target.closest('[data-sp-save],[data-sp-edit-open],[data-sp-edit-save],[data-sp-edit-cancel],[data-sp-revoke],[data-sp-tok-create],[data-sp-tok-copy],[data-sp-tok-done],[data-sp-spender-remove],[data-sp-spender-add-user],[data-sp-spender-add-group],[data-sp-use-own],[data-sp-use-shared]');
    if (!t || t.disabled) return;
    if (t.hasAttribute('data-sp-save')) save();
    else if (t.hasAttribute('data-sp-edit-open')) { S.edit = editForm(S.mandate); S.err = ''; refresh(); }
    else if (t.hasAttribute('data-sp-edit-save')) saveEdit();
    else if (t.hasAttribute('data-sp-edit-cancel')) { S.edit = null; S.err = ''; refresh(); }
    else if (t.hasAttribute('data-sp-tok-create')) createToken();
    else if (t.hasAttribute('data-sp-tok-copy')) copyToken();
    else if (t.hasAttribute('data-sp-tok-done')) { S.tok = blankToken(); refresh(); }
    else if (t.hasAttribute('data-sp-spender-add-user')) addSpender('user');
    else if (t.hasAttribute('data-sp-spender-add-group')) addSpender('group');
    else if (t.hasAttribute('data-sp-use-own')) { S.useOwn = true; S.err = ''; refresh(); }
    else if (t.hasAttribute('data-sp-use-shared')) { S.useOwn = false; S.err = ''; refresh(); }
    else if (t.hasAttribute('data-sp-spender-remove')) removeSpender(t.getAttribute('data-sp-spender-remove'));
    else revoke(t.getAttribute('data-sp-revoke'));
  });

  function onField(ev) {
    if (!S || !ev.target.getAttribute) return;
    var field = ev.target.getAttribute('data-sp-field');
    if (field && Object.prototype.hasOwnProperty.call(S.form, field)) S.form[field] = ev.target.value;
    var editField = ev.target.getAttribute('data-sp-edit-field');
    if (editField && S.edit && Object.prototype.hasOwnProperty.call(S.edit, editField)) S.edit[editField] = ev.target.value;
    var share = ev.target.getAttribute('data-sp-share');
    if (share === 'email' || share === 'group') S.share[share] = ev.target.value;
    var tok = ev.target.getAttribute('data-sp-tok');
    if (tok === 'name' || tok === 'days') S.tok[tok] = ev.target.value;
  }
  document.addEventListener('input', onField);
  document.addEventListener('change', onField);

  window.AgentSpending = {
    KEY: KEY,
    enabled: enabled,
    open: open,
    close: close,
    sectionHtml: sectionHtml
  };
})(window, document);
