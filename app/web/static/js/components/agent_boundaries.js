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
 * `_daily_spend_limit`): `{daily_cap_usd, spent_today_usd}`, `null` when the
 * process has no chat config. `daily_cap_usd: 0` is "no daily limit";
 * `spent_today_usd: null` is "could not read it", never "nothing spent".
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

  function spentToday(limits) {
    var s = limits ? limits.spent_today_usd : null;
    return s == null ? null : Number(s);
  }

  /* The value of the "Your daily AI spend" row; `null` = no row at all. */
  function dailyValue(limits) {
    if (!limits) return null;
    var cap = dailyCap(limits);
    if (!cap) return 'No daily limit';
    var spent = spentToday(limits);
    if (spent == null) return usd(cap) + ' a day';
    if (spent >= cap) return 'Used up — resets at midnight UTC';
    return usd(spent) + ' of ' + usd(cap) + ' used today';
  }

  function note() { return 'limits it runs within'; }

  function sub() {
    return 'Your admin sets one daily AI spend limit per person; ' +
      'the model and the monthly token cap are this agent’s own settings.';
  }

  /* The collapsed section's one-line answer: the limit most likely to bite. */
  function summary(agent, limits) {
    var cap = dailyCap(limits);
    if (cap) {
      var spent = spentToday(limits);
      if (spent == null) return usd(cap) + ' a day';
      if (spent >= cap) return 'Daily limit reached';
      return usd(spent) + ' of ' + usd(cap) + ' today';
    }
    var a = agent || {};
    return a.token_budget_monthly ? tokens(a.token_budget_monthly) + ' tokens a month' : 'No caps';
  }

  function row(k, v) {
    return '<div class="ag-bnd-row"><span class="ag-bnd-k">' + esc(k) + '</span>' +
      '<span class="ag-bnd-v">' + esc(v) + '</span></div>';
  }

  function body(agent, limits) {
    var a = agent || {};
    var daily = dailyValue(limits);
    var cap = dailyCap(limits);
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
          'It resets at midnight UTC.</div>'
        : '') +
      /* "Scoped to each user's permissions" was false, and false in the
         direction that matters: scope resolves against the GRANTER's access,
         defaulting to the owner, and the broker deliberately runs a turn under
         the owner-derived principal "regardless of who mentioned the bot". */
      '<div class="ag-note">This agent runs on <strong>your</strong> permissions, never anyone else’s — including ' +
      'when a teammate talks to it. It reaches only what you attached under Data &amp; resources, and it loses that ' +
      'the moment you do.</div>';
  }

  window.AgentBoundaries = { note: note, sub: sub, summary: summary, body: body };
})();
