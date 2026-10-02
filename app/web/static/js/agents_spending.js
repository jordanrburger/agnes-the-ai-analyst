(function (window, document) {
  'use strict';

  var KEY = 'spending';
  var esc = function (s) { return window.BuilderShell.esc(s); };
  var S = null;
  var gen = 0;
  var hostCollapsed = function () { return true; };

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
    expires_in_the_past: 'Pick an expiry date in the future.',
    agent_not_runnable: 'You cannot run this agent, so you cannot fund it.',
    chat_access_denied: 'You do not have chat access, so you cannot fund an agent.',
    mandate_not_found: 'That budget no longer exists.',
    mandate_not_active: 'That budget is no longer active.',
    not_mandate_owner: 'Only the person who set this budget can revoke it.'
  };

  function ApiError(status, body) {
    var d = (body && body.detail) || {};
    this.status = status;
    this.code = (typeof d === 'object' && (d.code || d.kind)) || (body && body.error) || '';
    this.message = (typeof d === 'object' && d.message) || '';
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

  function enabled() { return !!readConfig(); }

  function open(a, o) {
    gen += 1;
    if (o && typeof o.isCollapsed === 'function') hostCollapsed = o.isCollapsed;
    S = null;
    if (!enabled() || !a || !a.id) return Promise.resolve();
    S = { agent: a, mandate: undefined, err: '', msg: '', busy: false, form: blankForm() };
    var g = gen;
    return loadMandate(g);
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

  function introHtml() {
    return '<div class="ag-note">This is USD spending on paid services, separate from the model token budget. ' +
      'This agent\'s agent tokens (PATs) can spend this budget. It is a standing budget: one-off, or resetting every ' +
      'month, until it expires or you revoke it.</div>';
  }

  function mandateHtml(m) {
    var expires = String(m.expires_at || '').slice(0, 10);
    return '<div class="ag-row">' +
      '<div class="ag-row-body">' +
        '<div class="ag-row-name">' + money(m.amount_usd) + ' ' + (m.period === 'monthly' ? 'per month' : 'one-off') + '</div>' +
        '<div class="ag-row-desc">' + esc(m.task) + '</div>' +
        '<div class="ag-row-desc">Expires ' + esc(expires) +
          (m.per_purchase_cap_usd ? ' · at most ' + money(m.per_purchase_cap_usd) + ' per purchase' : '') + '</div>' +
      '</div>' +
      '<button type="button" class="cc-btn ag-del-btn" data-sp-revoke="' + esc(m.id) + '"' + (S.busy ? ' disabled' : '') + '>Revoke</button>' +
    '</div>' +
    '<span class="ag-hint">To change it, revoke it and set a new one.</span>';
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
        '<input type="text" data-sp-field="task" value="' + esc(f.task) + '" maxlength="2000" placeholder="e.g. Buy market-data lookups for the weekly report" autocomplete="off"></label>' +
      '<div class="ag-sch-foot">' +
        '<button type="button" class="cc-btn cc-btn--primary" data-sp-save' + (S.busy ? ' disabled' : '') + '>' + (S.busy ? 'Saving…' : 'Set budget') + '</button>' +
      '</div>';
  }

  function bodyHtml() {
    if (!S) return '<div class="ag-note">Save the agent first, then give it a spending budget.</div>';
    var inner;
    if (S.mandate === undefined) inner = '<p class="ag-row-desc">Loading budget…</p>';
    else if (S.mandate) inner = mandateHtml(S.mandate);
    else inner = formHtml();
    return introHtml() + allowanceHtml() + inner +
      '<div class="ag-sch-err" data-sp-err' + (S.err ? '' : ' hidden') + '>' + esc(S.err) + '</div>';
  }

  function summary() {
    if (!S) return 'Save the agent first';
    if (S.mandate === undefined) return '…';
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
      sub: 'A USD budget for paid services, paid from your own spending allowance.',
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
      S.busy = false; S.mandate = m; S.form = blankForm(); refresh();
    }).catch(function (e) {
      if (g !== gen || !S) return;
      S.busy = false; S.err = errMsg(e); refresh();
    });
  }

  function revoke(id) {
    var g = gen;
    S.busy = true; S.err = ''; refresh();
    api('/api/v1/wallet/mandates/' + encodeURIComponent(id), { method: 'DELETE' }).then(function () {
      if (g !== gen || !S) return;
      S.busy = false; S.mandate = null; refresh();
    }).catch(function (e) {
      if (g !== gen || !S) return;
      S.busy = false; S.err = errMsg(e); refresh();
    });
  }

  document.addEventListener('click', function (ev) {
    if (!S || !ev.target.closest) return;
    var t = ev.target.closest('[data-sp-save],[data-sp-revoke]');
    if (!t || t.disabled) return;
    if (t.hasAttribute('data-sp-save')) save();
    else revoke(t.getAttribute('data-sp-revoke'));
  });

  function onField(ev) {
    if (!S || !ev.target.getAttribute) return;
    var field = ev.target.getAttribute('data-sp-field');
    if (field && Object.prototype.hasOwnProperty.call(S.form, field)) S.form[field] = ev.target.value;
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
