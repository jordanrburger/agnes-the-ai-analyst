(function (window, document) {
  'use strict';

  var KEY = 'actionpolicy';
  var FILTER_FROM = 6;
  var esc = function (s) { return window.BuilderShell.esc(s); };
  var S = null;
  var gen = 0;
  var hostCollapsed = function () { return true; };

  var MESSAGES = {
    requires_postgres_backend: 'Action policies need the Postgres app-state backend, which this instance does not run.',
    unknown_action_tool: 'One of the tools is no longer available. Reload the page and pick again.'
  };

  function ApiError(status, body) {
    var d = (body && body.detail) || {};
    var obj = typeof d === 'object' && !Array.isArray(d);
    this.status = status;
    this.code = (obj && (d.error || d.code)) || (body && body.error) || '';
    this.message = (obj && d.message) || (typeof d === 'string' ? d : '');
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
      if (e.status === 501 || e.code === 'requires_postgres_backend') return MESSAGES.requires_postgres_backend;
      if (e.message) return e.message;
      if (MESSAGES[e.code]) return MESSAGES[e.code];
    }
    return 'Something went wrong. Try again.';
  }

  function readConfig() {
    var el = document.getElementById('ag-action-config');
    if (!el) return {};
    try { return JSON.parse(el.textContent) || {}; } catch (_e) { return {}; }
  }

  function isOwner(a) { return !!a && a.mine === true; }

  function agentUrl(suffix) { return '/api/v1/agents/' + encodeURIComponent(S.agent.id) + suffix; }

  function scalarType(spec) {
    if (!spec || typeof spec !== 'object') return null;
    var t = spec.type;
    if (Array.isArray(spec.enum) && spec.enum.length && spec.enum.every(isScalar)) {
      if (typeof t === 'string' && ['string', 'integer', 'number', 'boolean'].indexOf(t) < 0) return null;
      return 'enum';
    }
    if (typeof t === 'string' && ['string', 'integer', 'number', 'boolean'].indexOf(t) >= 0) return t;
    return null;
  }

  function isScalar(v) { return typeof v === 'string' || typeof v === 'number' || typeof v === 'boolean'; }

  function fits(spec, kind, value) {
    if (kind === 'enum') {
      return spec.enum.some(function (o) { return o === value; });
    }
    if (kind === 'string') return typeof value === 'string';
    if (kind === 'boolean') return typeof value === 'boolean';
    if (kind === 'integer') return Number.isSafeInteger(value);
    return typeof value === 'number' && (!Number.isInteger(value) || Number.isSafeInteger(value));
  }

  function ruleFits(spec, kind, rule) {
    var values = rule.fixed !== undefined ? [rule.fixed] : (rule.allowed || []);
    return values.every(function (v) { return fits(spec, kind, v); });
  }

  function rawOf(v) { return String(v); }

  function encode(spec, kind, v) {
    return kind === 'enum' ? String(spec.enum.indexOf(v)) : rawOf(v);
  }

  function dis() { return S && S.busy ? ' disabled' : ''; }

  function optionLabel(v) { return typeof v === 'string' ? JSON.stringify(v) : rawOf(v); }

  function buildTool(tool, saved) {
    var props = (tool.input_schema && tool.input_schema.properties) || null;
    var args = [];
    var kept = {};
    var drafts = {};
    var savedRules = saved || {};
    if (props && typeof props === 'object') {
      Object.keys(props).sort().forEach(function (name) {
        var kind = scalarType(props[name]);
        args.push({ name: name, spec: props[name], kind: kind });
        var rule = savedRules[name];
        if (kind && rule && ruleFits(props[name], kind, rule)) {
          drafts[name] = rule.fixed !== undefined
            ? { mode: 'fixed', fixed: encode(props[name], kind, rule.fixed), allowed: [] }
            : { mode: 'allowed', fixed: '', allowed: rule.allowed.map(function (v) { return encode(props[name], kind, v); }) };
        } else if (kind) {
          drafts[name] = { mode: 'none', fixed: '', allowed: [] };
          if (rule) kept[name] = rule;
        }
      });
    }
    Object.keys(savedRules).forEach(function (name) {
      if (!drafts[name] && !kept[name]) kept[name] = savedRules[name];
    });
    return { tool: tool, args: args, drafts: drafts, kept: kept };
  }

  function buildState(policy, tools) {
    var byId = {};
    var models = [];
    tools.forEach(function (t) {
      var m = buildTool(t, policy[t.tool_id]);
      byId[t.tool_id] = m;
      models.push(m);
    });
    var on = {};
    Object.keys(policy).forEach(function (id) { on[id] = true; });
    var orphans = Object.keys(policy).filter(function (id) { return !byId[id]; }).sort();
    return { models: models, byId: byId, on: on, orphans: orphans, saved: policy };
  }

  function open(a, o) {
    gen += 1;
    if (o && typeof o.isCollapsed === 'function') hostCollapsed = o.isCollapsed;
    S = null;
    if (!isOwner(a) || !a.id) return Promise.resolve();
    S = { agent: a, state: 'loading', err: '', msg: '', warnings: [], busy: false, view: null, policy: null, q: '' };
    var g = gen;
    return Promise.all([api(agentUrl('')), api(agentUrl('/action-tools'))]).then(function (res) {
      if (g !== gen || !S) return;
      var policy = (res[0] && res[0].action_policy) || {};
      S.policy = policy;
      S.view = buildState(policy, (res[1] && res[1].tools) || []);
      S.baseline = viewShape(S.view);
      S.state = 'ready';
      refresh();
    }).catch(function (e) {
      if (g !== gen || !S) return;
      S.state = 'error';
      S.err = errMsg(e);
      refresh();
    });
  }

  function reloadTools(a) {
    if (!S || S.state !== 'ready' || S.busy || S.agent.id !== a.id) return Promise.resolve();
    var g = gen;
    var pending = null;
    try { pending = compose(); } catch (_e) { pending = null; }
    S.busy = true;
    refresh();
    var wasClean = viewShape(S.view) === S.baseline;
    S.reloading = api(agentUrl('/action-tools')).then(function (res) {
      if (g !== gen || !S) return;
      var tools = (res && res.tools) || [];
      var next = buildState(pending || S.policy, tools);
      if (!pending) carryDrafts(S.view, next);
      S.view = next;
      S.baseline = wasClean ? viewShape(next) : viewShape(buildState(S.policy, tools));
      S.busy = false;
      S.reloading = null;
      refresh();
    }).catch(function () {
      if (g !== gen || !S) return;
      S.busy = false;
      S.reloading = null;
      refresh();
    });
    return S.reloading;
  }

  function carryDrafts(prev, next) {
    next.models.forEach(function (m) {
      var old = prev.byId[m.tool.tool_id];
      if (!old) return;
      Object.keys(m.drafts).forEach(function (name) {
        if (old.drafts[name]) m.drafts[name] = old.drafts[name];
      });
    });
    next.on = {};
    Object.keys(prev.on).forEach(function (id) {
      if (prev.on[id] && (next.byId[id] || S.policy[id])) next.on[id] = true;
    });
  }

  function close() {
    gen += 1;
    S = null;
  }

  function summary() {
    if (!S || S.state === 'loading') return '…';
    if (S.state === 'error') return 'Unavailable';
    var n = Object.keys(S.view.on).filter(function (k) { return S.view.on[k]; }).length;
    return n ? n + (n === 1 ? ' tool' : ' tools') : 'Off';
  }

  function optionHtml(value, label, selected) {
    return '<option value="' + esc(value) + '"' + (selected ? ' selected' : '') + '>' + esc(label) + '</option>';
  }

  function valueInputHtml(arg, attrs, current) {
    if (arg.kind === 'enum') {
      return '<select ' + attrs + dis() + '>' + arg.spec.enum.map(function (v, i) {
        return optionHtml(String(i), optionLabel(v), current === String(i));
      }).join('') + '</select>';
    }
    if (arg.kind === 'boolean') {
      return '<select ' + attrs + dis() + '>' + optionHtml('true', 'true', current === 'true') +
        optionHtml('false', 'false', current === 'false') + '</select>';
    }
    if (arg.kind === 'integer' || arg.kind === 'number') {
      return '<input type="number" step="' + (arg.kind === 'integer' ? '1' : 'any') + '" ' + attrs + dis() +
        ' value="' + esc(current) + '" autocomplete="off">';
    }
    return '<input type="text" maxlength="512" ' + attrs + dis() + ' value="' + esc(current) + '" autocomplete="off">';
  }

  function allowedInputHtml(arg, base, draft) {
    if (arg.kind === 'enum' || arg.kind === 'boolean') {
      var options = arg.kind === 'boolean' ? [true, false] : arg.spec.enum;
      return '<div class="ag-row-desc">' + options.map(function (v, i) {
        var raw = arg.kind === 'boolean' ? rawOf(v) : String(i);
        return '<label class="ag-sch-en"><input type="checkbox" ' + base + ' data-ap-opt="' + esc(raw) + '"' + dis() +
          (draft.allowed.indexOf(raw) >= 0 ? ' checked' : '') + '> ' + esc(optionLabel(v)) + '</label>';
      }).join(' ') + '</div>';
    }
    return '<textarea rows="3" ' + base + dis() + ' data-ap-list placeholder="One value per line">' +
      esc(draft.allowed.join('\n')) + '</textarea>';
  }

  function argHtml(model, arg) {
    var tid = esc(model.tool.tool_id);
    var label = '<strong>' + esc(arg.name) + '</strong> <span class="ag-hint">' +
      esc(arg.kind === 'enum' ? 'one of a fixed list' : arg.kind || (arg.spec && arg.spec.type) || 'any') + '</span>' +
      (arg.spec && arg.spec.description ? '<div class="ag-row-desc">' + esc(arg.spec.description) + '</div>' : '');
    var base = 'data-ap-tool="' + tid + '" data-ap-arg="' + esc(arg.name) + '"';
    if (model.kept[arg.name]) return '<div class="ag-field">' + label + lockedHtml(model, arg.name, base) + '</div>';
    if (!arg.kind) {
      return '<div class="ag-field">' + label +
        '<span class="ag-hint">Not constrainable here: only text, number, yes/no and fixed-list arguments can be limited.</span></div>';
    }
    var draft = model.drafts[arg.name];
    var body = '<select ' + base + dis() + ' data-ap-mode>' +
      optionHtml('none', 'Anything the agent decides', draft.mode === 'none') +
      optionHtml('fixed', 'Always this value', draft.mode === 'fixed') +
      optionHtml('allowed', 'One of these values', draft.mode === 'allowed') + '</select>';
    if (draft.mode === 'fixed') body += valueInputHtml(arg, base + ' data-ap-fixed', draft.fixed);
    if (draft.mode === 'allowed') body += allowedInputHtml(arg, base, draft);
    return '<div class="ag-field">' + label + body + '</div>';
  }

  function lockedHtml(model, name, base) {
    return '<div class="ag-note ag-note--warn">Kept as saved: ' + esc(JSON.stringify(model.kept[name])) +
      '. This form cannot edit it.</div>' +
      '<button type="button" class="cc-btn" ' + base + ' data-ap-drop' + dis() + '>Remove this restriction</button>';
  }

  function toolHtml(model) {
    var t = model.tool;
    var on = !!S.view.on[t.tool_id];
    var base = 'data-ap-tool="' + esc(t.tool_id) + '"';
    var usable = t.usable_in_action_mode !== false;
    var head = '<div class="ag-row"><div class="ag-row-body">' +
      '<label class="ag-sch-en"><input type="checkbox" ' + base + ' data-ap-toggle' + (on ? ' checked' : '') +
      (S.busy || (!usable && !on) ? ' disabled' : '') + '> ' +
      '<strong>' + esc(t.name) + '</strong></label>' +
      (t.mutating ? ' <span class="ag-hint">changes data</span>' : '') +
      (usable ? '' : '<div class="ag-note ag-note--warn">Not usable in an action: this connection uses one shared login, and an action always signs in as the reader.' +
        (on ? ' Untick it to save.' : '') + '</div>') +
      (t.description ? '<div class="ag-row-desc">' + esc(t.description) + '</div>' : '') +
      '</div></div>';
    if (!on) return head;
    var body = '';
    if (!model.args.length) {
      body = '<div class="ag-row-desc">This tool publishes no argument list, so its values cannot be limited here.' +
        (Object.keys(model.kept).length ? ' Existing limits stay as saved.' : '') + '</div>';
    } else {
      body = model.args.map(function (arg) { return argHtml(model, arg); }).join('');
    }
    var extra = Object.keys(model.kept).filter(function (n) {
      return !model.args.some(function (arg) { return arg.name === n; });
    });
    if (extra.length) {
      body += '<div class="ag-note ag-note--warn">Saved limits this form cannot show, kept as they are: ' +
        extra.map(function (n) { return esc(n + ' ' + JSON.stringify(model.kept[n])); }).join('; ') + '</div>' +
        extra.map(function (n) {
          return '<button type="button" class="cc-btn" data-ap-tool="' + esc(t.tool_id) + '" data-ap-arg="' + esc(n) + '" data-ap-drop' + dis() + '>Remove ' + esc(n) + '</button>';
        }).join(' ');
    }
    return head + '<div class="ag-sch-form">' + body + '</div>';
  }

  function orphanHtml(id) {
    var base = 'data-ap-tool="' + esc(id) + '"';
    return '<div class="ag-row"><div class="ag-row-body">' +
      '<label class="ag-sch-en"><input type="checkbox" ' + base + ' data-ap-toggle' + (S.view.on[id] ? ' checked' : '') + dis() + '> ' +
      '<strong>' + esc(id) + '</strong></label>' +
      '<div class="ag-row-desc">Saved, but the agent cannot reach this tool right now. Its limits are kept as they are; untick to remove it.</div>' +
      '</div></div>';
  }

  function toolsHtml() {
    var q = S.q.trim().toLowerCase();
    var models = S.view.models.filter(function (m) {
      if (!q) return true;
      return [m.tool.name, m.tool.description, m.tool.source_name].join(' ').toLowerCase().indexOf(q) >= 0;
    });
    var groups = {};
    var order = [];
    models.forEach(function (m) {
      var name = m.tool.source_name;
      if (!groups[name]) { groups[name] = []; order.push(name); }
      groups[name].push(m);
    });
    if (order.length) {
      return order.map(function (name) {
        return '<h4 class="ag-row-name">' + esc(name) + '</h4>' + groups[name].map(toolHtml).join('');
      }).join('');
    }
    return S.view.models.length
      ? '<p class="ag-row-desc">No tool matches the filter.</p>'
      : '<p class="ag-row-desc">This agent reaches no connected tools. Connect an MCP server and give the agent access to it first.</p>';
  }

  function body() {
    if (!S) return '';
    var intro = '<div class="ag-note">In a report, this agent can run as an action: a reader prepares it, checks the exact task, ' +
      'and approves it, and the agent then makes one write using only the tools you allow here, with the reader\'s own sign-in. ' +
      'Without an allowed tool the agent cannot be used as an action.</div>';
    if (!readConfig().report_actions) {
      intro += '<div class="ag-note ag-note--warn">Report actions are switched off on this instance, so a saved policy has no effect yet. Ask an admin to turn on the Report actions switch.</div>';
    }
    if (S.state === 'loading') return intro + '<p class="ag-row-desc">Loading…</p>';
    if (S.state === 'error') return intro + '<div class="ag-sch-err">' + esc(S.err) + '</div>';
    var filter = S.view.models.length > FILTER_FROM
      ? '<input type="text" class="ag-search" data-ap-q placeholder="Filter tools" value="' + esc(S.q) + '" autocomplete="off"' + dis() + '>'
      : '';
    var list = filter + '<div data-ap-tools>' + toolsHtml() + '</div>';
    var orphans = S.view.orphans.map(orphanHtml).join('');
    var warnings = S.warnings.length
      ? '<div class="ag-note ag-note--warn">' + S.warnings.map(esc).join('<br>') + '</div>' : '';
    return intro + list + orphans + warnings +
      (pending().length
        ? '<div class="ag-sch-foot"><span class="ag-hint">Not saved yet. Use Save at the top.</span>' +
          '<button type="button" class="cc-btn" data-ap-revert' + dis() + '>Revert</button></div>'
        : '') +
      '<div class="ag-sch-err" data-ap-err' + (S.err ? '' : ' hidden') + '>' + esc(S.err) + '</div>';
  }

  function sectionsHtml(a, firstNo, isNew) {
    if (isNew || !isOwner(a) || !a.id) return { html: '', count: 0 };
    if (!S || S.agent.id !== a.id) open(a);
    else S.agent = a;
    return {
      html: window.BuilderShell.section({
        key: KEY, no: firstNo, title: 'Action policy', note: 'what it may do as a report action',
        sub: 'Choose the tools this agent may call when a reader runs it from a report, and limit the values it may use.',
        summary: summary(),
        body: '<div data-ap-body>' + body() + '</div>',
        collapsed: !!hostCollapsed(KEY)
      }),
      count: 1
    };
  }

  function refresh() {
    var host = document.querySelector('[data-ap-body]');
    if (host && S) host.innerHTML = body();
    var sec = document.querySelector('[data-sec="' + KEY + '"]');
    var sum = sec && sec.querySelector('.ag-sec-sum');
    if (sum) sum.textContent = summary();
  }

  function modelOf(el) {
    var id = el.getAttribute('data-ap-tool');
    return S && S.view && S.view.byId[id];
  }

  function typed(arg, raw) {
    if (arg.kind === 'boolean') return raw === 'true';
    if (arg.kind === 'string') return raw;
    if (arg.kind === 'integer' || arg.kind === 'number') {
      var n = Number(raw);
      if (raw.trim() === '' || !isFinite(n) || (arg.kind === 'integer' && Math.floor(n) !== n)) throw new Error(arg.name + ': enter a ' + (arg.kind === 'integer' ? 'whole number' : 'number'));
      return n;
    }
    var idx = Number(raw);
    if (!Number.isInteger(idx) || idx < 0 || idx >= arg.spec.enum.length) throw new Error(arg.name + ': choose one of the listed values');
    return arg.spec.enum[idx];
  }

  function compose() {
    var policy = {};
    Object.keys(S.view.on).forEach(function (id) {
      if (!S.view.on[id]) return;
      var model = S.view.byId[id];
      if (!model) { policy[id] = S.policy[id] || {}; return; }
      var rules = {};
      Object.keys(model.kept).forEach(function (n) {
        var d = model.drafts[n];
        if (!d || d.mode === 'none') rules[n] = model.kept[n];
      });
      model.args.forEach(function (arg) {
        var d = model.drafts[arg.name];
        if (!d || d.mode === 'none') return;
        if (d.mode === 'fixed') {
          if (d.fixed === '' && arg.kind !== 'boolean') throw new Error(model.tool.name + ' / ' + arg.name + ': enter the value');
          rules[arg.name] = { fixed: typed(arg, d.fixed) };
          return;
        }
        var lines = (arg.kind === 'enum' || arg.kind === 'boolean')
          ? d.allowed
          : d.allowed.filter(function (s) { return s.trim() !== ''; });
        if (!lines.length) throw new Error(model.tool.name + ' / ' + arg.name + ': give at least one allowed value');
        rules[arg.name] = { allowed: lines.map(function (raw) { return typed(arg, raw); }) };
      });
      if (!model.args.length) {
        Object.keys(model.kept).forEach(function (n) { rules[n] = model.kept[n]; });
      }
      policy[id] = rules;
    });
    return policy;
  }

  function stable(v) {
    if (Array.isArray(v)) return '[' + v.map(stable).join(',') + ']';
    if (v && typeof v === 'object') {
      return '{' + Object.keys(v).sort().map(function (k) { return JSON.stringify(k) + ':' + stable(v[k]); }).join(',') + '}';
    }
    return JSON.stringify(v);
  }

  function viewShape(view) {
    return stable({
      on: Object.keys(view.on).filter(function (id) { return view.on[id]; }).sort(),
      models: view.models
        .filter(function (m) { return view.on[m.tool.tool_id]; })
        .map(function (m) { return { id: m.tool.tool_id, drafts: m.drafts, kept: m.kept }; })
    });
  }

  function pending() {
    if (!S || S.state !== 'ready' || !S.view) return [];
    return viewShape(S.view) !== S.baseline ? [{ key: KEY, title: 'Action policy' }] : [];
  }

  function revert() {
    var tools = S.view.models.map(function (m) { return m.tool; });
    S.view = buildState(S.policy || {}, tools);
    S.baseline = viewShape(S.view);
    S.err = ''; S.msg = '';
    refresh();
  }

  function save() {
    var policy;
    try { policy = compose(); } catch (e) { S.err = e.message; S.msg = ''; refresh(); return Promise.resolve(false); }
    var g = gen;
    S.busy = true; S.err = ''; S.msg = ''; S.warnings = []; refresh();
    return api(agentUrl(''), { method: 'PUT', body: { action_policy: policy } }).then(function (res) {
      if (g !== gen || !S) return false;
      var saved = (res && res.action_policy) || {};
      var tools = S.view.models.map(function (m) { return m.tool; });
      S.policy = saved;
      S.view = buildState(saved, tools);
      S.baseline = viewShape(S.view);
      S.warnings = (res && res.action_policy_warnings) || [];
      S.busy = false;
      refresh();
      return true;
    }).catch(function (e) {
      if (g !== gen || !S) return false;
      S.busy = false; S.err = errMsg(e); refresh();
      return false;
    });
  }

  function commit() {
    var g = gen;
    return (S && S.reloading ? S.reloading : Promise.resolve()).then(function () {
      if (g !== gen || !pending().length) return [];
      return save().then(function (ok) { return ok ? [] : [KEY]; });
    });
  }

  function clearMessages() {
    if (!S) return;
    S.msg = ''; S.err = '';
    var msg = document.querySelector('[data-ap-msg]');
    if (msg) msg.hidden = true;
    var err = document.querySelector('[data-ap-err]');
    if (err) err.hidden = true;
  }

  document.addEventListener('click', function (ev) {
    if (!S || !ev.target.closest) return;
    var drop = ev.target.closest('[data-ap-drop]');
    if (drop && !drop.disabled && !S.busy) { onDrop(drop); return; }
    var t = ev.target.closest('[data-ap-revert]');
    if (t && !t.disabled) revert();
  });

  function onDrop(el) {
    var model = modelOf(el);
    var name = el.getAttribute('data-ap-arg');
    if (!model || !name) return;
    delete model.kept[name];
    clearMessages();
    refresh();
  }

  function onChange(ev) {
    var el = ev.target;
    if (!S || S.busy || !S.view || !el.hasAttribute || !el.hasAttribute('data-ap-tool')) return;
    clearMessages();
    if (el.hasAttribute('data-ap-toggle')) {
      S.view.on[el.getAttribute('data-ap-tool')] = !!el.checked;
      refresh();
      return;
    }
    var model = modelOf(el);
    var draft = model && model.drafts[el.getAttribute('data-ap-arg')];
    if (!draft) return;
    if (el.hasAttribute('data-ap-mode')) {
      draft.mode = el.value;
      var arg = model.args.filter(function (x) { return x.name === el.getAttribute('data-ap-arg'); })[0];
      if (draft.mode === 'fixed' && draft.fixed === '' && (arg.kind === 'boolean' || arg.kind === 'enum')) {
        draft.fixed = arg.kind === 'boolean' ? 'true' : '0';
      }
      refresh();
    } else if (el.hasAttribute('data-ap-fixed')) {
      draft.fixed = el.value;
    } else if (el.hasAttribute('data-ap-opt')) {
      var raw = el.getAttribute('data-ap-opt');
      draft.allowed = draft.allowed.filter(function (v) { return v !== raw; });
      if (el.checked) draft.allowed.push(raw);
    }
  }

  function onInput(ev) {
    var el = ev.target;
    if (S && !S.busy && S.view && el.hasAttribute && el.hasAttribute('data-ap-q')) {
      S.q = el.value;
      var host = document.querySelector('[data-ap-tools]');
      if (host) host.innerHTML = toolsHtml();
      return;
    }
    if (!S || S.busy || !S.view || !el.hasAttribute || !el.hasAttribute('data-ap-tool')) return;
    var model = modelOf(el);
    var draft = model && model.drafts[el.getAttribute('data-ap-arg')];
    if (!draft) return;
    clearMessages();
    if (el.hasAttribute('data-ap-fixed')) draft.fixed = el.value;
    else if (el.hasAttribute('data-ap-list')) draft.allowed = el.value.split('\n');
  }

  document.addEventListener('change', onChange);
  document.addEventListener('input', onInput);

  window.AgentActionPolicy = {
    KEY: KEY,
    open: open,
    close: close,
    reloadTools: reloadTools,
    sectionsHtml: sectionsHtml,
    pending: pending,
    commit: commit
  };
})(window, document);
