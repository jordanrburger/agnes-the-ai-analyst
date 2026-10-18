(function (window, document) {
  'use strict';

  var KEY = 'channels';
  var esc = function (s) { return window.BuilderShell.esc(s); };
  var S = null;
  var gen = 0;
  var hostCollapsed = function () { return true; };

  var MESSAGES = {
    agent_owner_required: 'Only the agent’s owner can change this.',
    agent_not_found: 'This agent no longer exists.',
    requires_postgres_backend: 'This needs the Postgres app-state backend, which this instance does not run.'
  };

  function ApiError(status, body) {
    var d = (body && body.detail) || {};
    this.status = status;
    this.code = (typeof d === 'object' && !Array.isArray(d) && d.code) || '';
  }

  function api(url, opts) {
    opts = opts || {};
    var init = { method: opts.method || 'GET', credentials: 'same-origin', headers: {} };
    if (opts.body !== undefined) {
      init.headers['Content-Type'] = 'application/json';
      init.body = JSON.stringify(opts.body);
    }
    return window.fetch(url, init).then(function (r) {
      return r.json().catch(function () { return null; }).then(function (body) {
        if (!r.ok) throw new ApiError(r.status, body);
        return body;
      });
    });
  }

  function errMsg(e) {
    if (e instanceof ApiError) {
      if (e.status === 501) return MESSAGES.requires_postgres_backend;
      if (MESSAGES[e.code]) return MESSAGES[e.code];
    }
    return 'Something went wrong. Try again.';
  }

  function isOwner(a) { return !!a && a.mine === true; }

  function agentUrl() {
    return '/api/v1/agents/' + encodeURIComponent(S.agent.id) + '/allow-in-channels';
  }

  function open(a, o) {
    gen += 1;
    if (o && typeof o.isCollapsed === 'function') hostCollapsed = o.isCollapsed;
    S = null;
    if (!isOwner(a) || !a.id) return Promise.resolve();
    S = { agent: a, data: undefined, hidden: false, busy: false, err: '' };
    return load(gen);
  }

  function close() {
    gen += 1;
    S = null;
  }

  function load(g) {
    return api(agentUrl()).then(function (res) {
      if (g !== gen || !S) return;
      S.data = res;
      S.err = '';
      refresh();
    }).catch(function (e) {
      if (g !== gen || !S) return;
      S.data = null;
      if (e instanceof ApiError && (e.status === 404 || e.status === 501)) S.hidden = true;
      else S.err = errMsg(e);
      refresh();
    });
  }

  function summary() {
    if (!S || S.data === undefined) return '…';
    if (!S.data) return 'Unavailable';
    if (!S.data.allowed) return 'Off';
    var n = S.data.channel_count;
    return n ? 'On · ' + n + (n === 1 ? ' channel' : ' channels') : 'On';
  }

  function channelsHtml(d) {
    var mine = d.channels || [];
    var others = d.channel_count - mine.length;
    var html = '';
    if (mine.length) {
      html += '<div class="ag-rows">' + mine.map(function (c) {
        return '<div class="ag-row"><div class="ag-row-body"><div class="ag-row-name">' +
          '<a href="/chat?channel=' + encodeURIComponent(c.id) + '">' + esc(c.name) + '</a></div></div></div>';
      }).join('') + '</div>';
    }
    if (others > 0) {
      html += '<p class="ag-row-desc">' + (mine.length ? 'And ' : 'It sits in ') + others +
        (mine.length ? ' more' : '') + (others === 1 ? ' channel' : ' channels') +
        ' you are not a member of.</p>';
    } else if (!mine.length) {
      html += '<p class="ag-row-desc">It is not in any channel yet.</p>';
    }
    return html;
  }

  function body() {
    if (!S) return '';
    if (S.data === undefined) return '<p class="ag-row-desc">Loading…</p>';
    if (S.data === null) {
      return '<div class="ag-sch-err"' + (S.err ? '' : ' hidden') + '>' + esc(S.err) + '</div>';
    }
    var d = S.data;
    return '<label class="ag-sch-en"><input type="checkbox" data-ac-allow' + (d.allowed ? ' checked' : '') +
        (S.busy ? ' disabled' : '') + '> Allow this agent in team channels</label>' +
      '<span class="ag-hint">Allowing it lets a team seat this agent in a shared channel, where it answers on its members’ budgets. Turning it off stops the agent in every channel at once.</span>' +
      channelsHtml(d) +
      (d.allowed
        ? '<div class="ag-sch-foot"><a class="cc-btn" href="/channels/new?agent=' + encodeURIComponent(S.agent.id) + '">New channel with this agent</a></div>'
        : '') +
      '<div class="ag-sch-err"' + (S.err ? '' : ' hidden') + '>' + esc(S.err) + '</div>';
  }

  function visible() { return !!S && !S.hidden; }

  function sectionsHtml(a, firstNo, isNew) {
    if (isNew || !isOwner(a) || !a.id) return { html: '', count: 0 };
    if (!S || S.agent.id !== a.id) open(a);
    else S.agent = a;
    if (!visible()) return { html: '', count: 0 };
    return {
      html: window.BuilderShell.section({
        key: KEY, no: firstNo, title: 'Team channels', note: 'where it works with a team',
        sub: 'Let teams seat this agent in shared channels and see where it already sits.',
        summary: summary(),
        body: '<div data-ach-body>' + body() + '</div>',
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
    var el = document.querySelector('[data-ach-body]');
    if (el) el.innerHTML = body();
    var sum = sec && sec.querySelector('.ag-sec-sum');
    if (sum) sum.textContent = summary();
  }

  function setAllowed(allowed) {
    var g = gen;
    var count = S.data ? S.data.channel_count : 0;
    if (!allowed && count > 0 &&
        !window.confirm('Turning this off stops the agent in ' + count + (count === 1 ? ' channel' : ' channels') + ' at once, and any answer it is working on is dropped. Continue?')) {
      refresh();
      return;
    }
    S.busy = true;
    S.err = '';
    refresh();
    api(agentUrl(), { method: 'PUT', body: { allowed: allowed } }).then(function (res) {
      if (g !== gen || !S) return;
      S.busy = false;
      S.data = res;
      refresh();
    }).catch(function (e) {
      if (g !== gen || !S) return;
      S.busy = false;
      S.err = errMsg(e);
      refresh();
    });
  }

  document.addEventListener('change', function (ev) {
    if (!S || !ev.target || !ev.target.hasAttribute || !ev.target.hasAttribute('data-ac-allow')) return;
    setAllowed(!!ev.target.checked);
  });

  window.AgentChannels = {
    KEY: KEY,
    open: open,
    close: close,
    sectionsHtml: sectionsHtml
  };
})(window, document);
