/* =====================================================================
 * agent_boundaries.js — the /agents builder's Boundaries section.
 *
 * What a turn of this agent runs within, told truthfully. Two kinds of limit
 * live here and they have different owners, which the section used to blur
 * under "Guardrails managed by your workspace admin":
 *
 *   - the agent's OWN settings — its model and monthly token cap
 *     (`agents.token_budget_monthly`). The owner sets them, through the API;
 *     an admin cannot change them on a person's agent;
 *   - the per-person DAILY AI spend limit (`chat.daily_anthropic_spend_usd`),
 *     one value an admin sets for the whole instance. It is keyed on whoever
 *     sends the message, so it is what stops the builder's own preview and
 *     conversation — the limit people actually hit, which the section never
 *     named. A builder refused by it read "Monthly tokens: No cap" here.
 *
 * `limits` is the page's `ag-limits-data` (app/web/router.py
 * `_daily_spend_limit`): `{daily_cap_usd, spent_today_usd, limit_reached,
 * as_of}`, `null` when the process has no chat config. `daily_cap_usd: 0` is
 * "no daily limit"; `spent_today_usd: null` is "could not read it", never
 * "nothing spent". `limit_reached` is the server's verdict on the UNROUNDED
 * spend — the only thing that may say "used up", because the cents shown can
 * round up to the cap while the gate still admits a turn. The figure is a
 * page-load snapshot for the UTC day in `as_of`; once that day is over it is
 * dropped, and the page flips `limit_reached` itself when the gate refuses a
 * turn (agents.html, `agnes:daily-limit-reached`).
 *
 * A separate file so tests/test_agent_boundaries_copy.py can run the shipped
 * copy under node; agents.html only composes it into BuilderShell.section.
 * ===================================================================== */
(function () {
  'use strict';

  function esc(s) {
    return String(s == null ? '' : s)
      .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;').replace(/'/g, '&#39;');
  }

  function usd(n) { return '$' + Number(n).toFixed(2); }

  function tokens(n) { return Number(n).toLocaleString('en-US'); }

  function dailyCap(limits) {
    var cap = limits && Number(limits.daily_cap_usd);
    return cap > 0 ? cap : 0;
  }

  function utcDay(ms) { return new Date(ms).toISOString().slice(0, 10); }

  /* `{spent, reached}` as they stand for TODAY (UTC). A figure read on an
     earlier UTC day belongs to a counter that has since cleared, so it — and
     a "used up" read with it — no longer says anything about today. */
  function today(limits, nowMs) {
    var asOf = limits && limits.as_of ? Date.parse(limits.as_of) : NaN;
    var now = nowMs == null ? Date.now() : nowMs;
    if (isNaN(asOf) || utcDay(asOf) !== utcDay(now)) return { spent: null, reached: false };
    var s = limits.spent_today_usd;
    return { spent: s == null ? null : Number(s), reached: limits.limit_reached === true };
  }

  /* The value of the "Your daily AI spend" row; `null` = no row at all. */
  function dailyValue(limits, nowMs) {
    if (!limits) return null;
    var cap = dailyCap(limits);
    if (!cap) return 'No daily limit';
    var t = today(limits, nowMs);
    if (t.reached) return 'Used up — resets at midnight UTC';
    if (t.spent == null) return usd(cap) + ' a day';
    return usd(t.spent) + ' of ' + usd(cap) + ' used today';
  }

  function note() { return 'limits it runs within'; }

  function sub() {
    return 'Your admin sets one daily AI spend limit per person; ' +
      'the model and the monthly token cap are this agent’s own settings.';
  }

  /* The collapsed section's one-line answer: the limit most likely to bite. */
  function summary(agent, limits, nowMs) {
    var cap = dailyCap(limits);
    if (cap) {
      var t = today(limits, nowMs);
      if (t.reached) return 'Daily limit reached';
      if (t.spent == null) return usd(cap) + ' a day';
      return usd(t.spent) + ' of ' + usd(cap) + ' today';
    }
    var a = agent || {};
    if (a.token_budget_monthly) return tokens(a.token_budget_monthly) + ' tokens a month';
    /* Named for the two caps this section shows, never a bare "No caps": the
       send gate still enforces the per-conversation token budget and the
       hourly message rate. With no chat config the daily cap is unknown, so
       only the monthly one is claimed. */
    return limits ? 'No daily or monthly cap' : 'No monthly cap';
  }

  function row(k, v) {
    return '<div class="ag-bnd-row"><span class="ag-bnd-k">' + esc(k) + '</span>' +
      '<span class="ag-bnd-v">' + esc(v) + '</span></div>';
  }

  function body(agent, limits, nowMs) {
    var a = agent || {};
    var daily = dailyValue(limits, nowMs);
    var cap = dailyCap(limits);
    var t = today(limits, nowMs);
    /* Model and budget read from the row rather than asserted — both are
       settable through the API and were once displayed as unset whatever
       they held. */
    return '<div class="ag-bnd">' +
        row('Model', a.model || 'Workspace default') +
        row('Monthly tokens', a.token_budget_monthly ? tokens(a.token_budget_monthly) : 'No cap') +
        (daily == null ? '' : row('Your daily AI spend', daily)) +
        row('Data access', 'Your access, narrowed to what you attach above') +
        row('Sensitive actions', 'Require confirmation') +
      '</div>' +
      (cap
        ? '<div class="ag-note">Everyone who chats here — with this agent, its preview, or anything else — ' +
          'has their own daily AI spend limit of ' + esc(usd(cap)) + ', set by your admin. ' +
          'It resets at midnight UTC.' +
          (t.spent != null && !t.reached ? ' The amount used is as of when you opened this page.' : '') +
          '</div>'
        : '') +
      '<div class="ag-note">This agent reaches only what you attached under Data &amp; resources, within ' +
      '<strong>your</strong> permissions, and it loses that the moment you do. When a teammate runs it, a Slack ' +
      'mention included, it also stays within their own access.</div>' +
      scopeWarning(a);
  }

  function scopeWarning(a) {
    var tables = a.policied_tables || [];
    var collections = a.sharepoint_collections_in_scope || [];
    if (!tables.length && !collections.length) return '';
    var items = tables.map(function (t) {
      var p = t.policy || {};
      var slice = p.rows_visible != null
        ? 'only the ' + p.rows_visible + ' row' + (p.rows_visible === 1 ? '' : 's') + ' you can see'
        : 'filtered by an access policy';
      return '<li>' + esc(t.name || t.table_id) + ' (table) — ' + esc(slice) + '</li>';
    }).concat(collections.map(function (c) {
      var reach = c.documents === 'all'
        ? 'all documents in the collection'
        : 'only the documents you can open in SharePoint';
      return '<li>' + esc(c.name || c.id) + ' (SharePoint collection) — ' + reach + '</li>';
    }));
    return '<div class="ag-note ag-note--warn">A schedule, “run now” or an inbound trigger runs this agent with ' +
      '<strong>your</strong> access. For this data that means:' +
      '<ul class="ag-policy-tables">' + items.join('') + '</ul></div>';
  }

  window.AgentBoundaries = { note: note, sub: sub, summary: summary, body: body };
})();
