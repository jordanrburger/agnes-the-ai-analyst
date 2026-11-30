"""Execute the reader host's live-data helper (``agnes-artifact.js``) in Node
and check what it actually sends: one refresh for parallel cold panels, and
the data-token renewal (proactive, on a token refusal, and the disconnected
state when the server refuses to renew).

The helper runs in a ``vm`` context with a fake ``fetch`` (routed by
``METHOD path`` to scripted answers), a manual timer queue and a minimal
``document``; each scenario prints one JSON result.
"""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

HELPER = Path(__file__).parents[1] / "app/web/static/artifacts/agnes-artifact.js"
COMPONENTS = Path(__file__).parents[1] / "app/web/static/artifacts/agnes-components.js"

_HARNESS = r"""
const vm = require('node:vm');
const SOURCE = __SOURCE__;
const COMPONENTS = __COMPONENTS__;
const SCENARIO = __SCENARIO__;

const calls = [];
const events = [];
const docListeners = {};
const timers = [];
let routes = {};          // "METHOD path" -> array of [status, body] (last one repeats)

function answer(key) {
  const queue = routes[key];
  if (!queue) { return [404, {error: 'no_route'}]; }
  return queue.length > 1 ? queue.shift() : queue[0];
}

const fetch = async (url, init) => {
  const [bare, query] = url.split('?');
  const path = bare.replace('/p/sh1/data', '') || '/';
  const key = init.method + ' ' + path;
  calls.push({key, query: query || null, at: clock, auth: init.headers.Authorization || null, credentials: init.credentials});
  await new Promise(r => setImmediate(r));   // stay async, like the network
  let [status, body] = answer(key);
  if (status === 'defer') { [status, body] = await body; }
  if (status === 'network') { throw new TypeError('Failed to fetch'); }
  return {ok: status >= 200 && status < 300, status, json: async () => body};
};

// A manual clock: timers carry a due time, runNext() jumps to the earliest.
let clock = 1000000;
const FakeDate = {now: () => clock, parse: text => Date.parse(text)};

const attrs = {'data-share': 'sh1', 'data-token': 'tok0', 'data-token-ttl': '900'};
const document = {
  currentScript: {getAttribute: name => (name in attrs ? attrs[name] : null)},
  hidden: false,
  dispatchEvent: e => events.push(e.type),
};
class CustomEvent { constructor(type, init) { this.type = type; this.detail = init && init.detail; } }
const window = {
  setTimeout: (fn, ms) => { timers.push({fn, ms, due: clock + ms, kind: 'timeout'}); return timers.length; },
  clearTimeout: id => { if (timers[id - 1]) { timers[id - 1].cleared = true; } },
  setInterval: (fn, ms) => { timers.push({fn, ms, kind: 'interval'}); return timers.length; },
  clearInterval: id => { if (timers[id - 1]) { timers[id - 1].cleared = true; } },
};
const settle = () => new Promise(r => setTimeout(r, 20));
async function runNext() {
  const live = timers.filter(t => t.kind === 'timeout' && !t.cleared && !t.ran);
  if (!live.length) { return false; }
  live.sort((x, y) => x.due - y.due);
  const t = live[0];
  t.ran = true;
  clock = Math.max(clock, t.due);
  t.fn();
  await settle();
  return true;
}
const count = key => calls.filter(c => c.key === key).length;
const MANIFEST = [200, {mode: 'viewer', queries: [{name: 'a'}, {name: 'b'}], refresh_min_interval_s: 60}];

function load(extra) {
  const context = {window, document, fetch, CustomEvent, Promise, Date: FakeDate, Math, Number, Object, Error, encodeURIComponent, ...extra};
  window.window = window;
  window.document = document;
  vm.runInNewContext(SOURCE, context);
  return extra ? context : window.Agnes;
}

class El {
  constructor(tag) { this.tagName = tag.toUpperCase(); this.children = []; this.attrs = {}; this.className = ''; this.text = ''; this.style = {}; }
  get firstChild() { return this.children[0] || null; }
  appendChild(c) { this.children.push(c); return c; }
  removeChild(c) { this.children.splice(this.children.indexOf(c), 1); return c; }
  setAttribute(k, v) { this.attrs[k] = String(v); }
  getAttribute(k) { return k in this.attrs ? this.attrs[k] : null; }
  removeAttribute(k) { delete this.attrs[k]; }
  hasAttribute(k) { return k in this.attrs; }
  addEventListener() {}
  set textContent(v) { this.text = String(v); this.children = []; }
  get textContent() { return [this.text].concat(this.children.map(c => c.textContent)).filter(Boolean).join(' | '); }
}

function loadComponents() {
  const defined = {};
  window.customElements = {define: (name, cls) => { defined[name] = cls; }};
  window.addEventListener = () => {};
  Object.assign(document, {head: new El('head'), documentElement: new El('html'), readyState: 'complete',
    createElement: tag => new El(tag), getElementById: () => null,
    addEventListener(type, fn) { (docListeners[type] = docListeners[type] || []).push(fn); }});
  class HTMLElement extends El { constructor() { super('custom'); } }
  const context = load({HTMLElement, JSON, Map, Intl, isFinite, isNaN, String, Array, decodeURIComponent, parseInt});
  document.currentScript = null;
  vm.runInNewContext(COMPONENTS, context);
  return defined;
}

const runAnswer = ready => ({get length() { return 2; }, shift: () => {
  const elapsed = clock - 1000000;
  if (elapsed > 240000) { return [200, {run_key: 'k1', status: 'ready', columns: ['value'], rows: [[42]], ...ready}]; }
  if (elapsed > 150000 && elapsed < 160000) { return [503, {error: 'unavailable'}]; }
  return [202, {run_key: 'k1', status: 'running'}];
}});

async function followRun(Agnes) {
  let out = null;
  Agnes.run('a', {params: {from: {days_ago: 90}}}).then(r => { out = {rows: r.rows}; }, e => { out = {error: e.code}; });
  await settle();
  let guard = 0;
  while (!out && guard++ < 500 && await runNext()) { }
  return out;
}

const scenarios = {
  async audience_refusal_drops_rows() {
    const refused = [403, {error: 'audience_exceeded', reason: 'reader'}];
    routes = {'GET /': [MANIFEST], 'GET /a': [[200, {rows: [[1]], verification: {status: 'kept'}}]], 'GET /b': [refused]};
    const Agnes = load();
    await settle();
    await Agnes.data('a');
    const kept = await Agnes.verification('a');
    routes['GET /a'] = [refused];
    const bySibling = await Agnes.data('b').catch(e => e.code);
    const after = await Agnes.verification('a').then(() => 'cached', e => e.code);
    routes['GET /b'] = [[403, {error: 'audience_exceeded'}]];
    routes['GET /a'] = [[200, {rows: [[2]], verification: {status: 'kept'}}]];
    await Agnes.data('a');
    const reads = count('GET /a');
    await Agnes.data('b').catch(() => null);
    await Agnes.verification('a');
    return {kept, bySibling, after, offReads: count('GET /a') - reads};
  },

  async followed_run_after_refusal() {
    const ready = [200, {status: 'ready', run_key: 'k1', rows: [[99]]}];
    routes = {'GET /': [MANIFEST], 'GET /b': [[403, {error: 'audience_exceeded', reason: 'reader'}]],
      'POST /a/runs': [[202, {status: 'running', run_key: 'k1', max_wait_s: 600}]],
      'GET /a/runs/k1': [ready]};
    const Agnes = load();
    await settle();
    let first = null;
    Agnes.run('a', {}).then(x => { first = x.rows; }, e => { first = e.code; });
    await settle();
    await Agnes.data('b').catch(() => null);
    let guard = 0;
    while (!first && guard++ < 20 && await runNext()) { }
    const pollsForFirst = count('GET /a/runs/k1');
    let second = null;
    Agnes.run('a', {}).then(x => { second = x.rows; }, e => { second = e.code; });
    await settle();
    guard = 0;
    while (!second && guard++ < 20 && await runNext()) { }
    return {first, pollsForFirst, second};
  },

  async renewal_audience_refusal() {
    routes = {'GET /': [MANIFEST], 'GET /a': [[200, {rows: [[1]], verification: {status: 'kept'}}]],
      'POST /token': [[403, {error: 'audience_exceeded', reason: 'reader'}]]};
    const Agnes = load();
    await settle();
    const kept = (await Agnes.data('a')).rows;
    clock += 601000;
    const pending = Agnes.data('a').then(x => x.rows, e => e.code);
    const outcome = await pending;
    const after = await Agnes.verification('a').then(() => 'cached', e => e.code);
    return {kept, outcome, after, disconnected: Agnes.freshness().disconnected};
  },

  async late_answer_after_refusal() {
    routes = {'GET /': [MANIFEST], 'GET /b': [[403, {error: 'audience_exceeded', reason: 'reader'}]],
      'POST /a/runs': [[200, {status: 'ready', rows: [[9]]}]], 'GET /a': [[200, {rows: [[1]]}]]};
    const Agnes = load();
    await settle();
    const outcomes = await Promise.all([
      Agnes.data('b').catch(e => e.code),
      Agnes.data('a').then(r => r.rows, e => e.code),
      Agnes.run('a', {}).then(r => r.rows, e => e.code),
    ]);
    const again = (await Agnes.data('a')).rows;
    return {outcomes, again};
  },

  async parallel_cold_panels() {
    let refreshed = false;
    routes = {'GET /': [MANIFEST], 'POST /refresh': [[200, {refreshed: true, generation: 1}]]};
    const Agnes = load();
    await settle();
    // Both panels are cold until the ONE refresh has run.
    const snap = name => refreshed ? [200, {rows: [[name]]}] : [409, {error: 'refresh_required'}];
    routes['GET /a'] = {get length() { return 2; }, shift: () => snap('a'), 0: null};
    routes['GET /b'] = {get length() { return 2; }, shift: () => snap('b'), 0: null};
    const origRefresh = routes['POST /refresh'];
    routes['POST /refresh'] = {get length() { return 2; }, shift: () => { refreshed = true; return origRefresh[0]; }};
    const [a, b, a2, b2] = await Promise.all([Agnes.data('a'), Agnes.data('b'), Agnes.data('a'), Agnes.data('b')]);
    const first = calls.filter(c => c.key === 'POST /refresh').length;
    const reads = {a: count('GET /a'), b: count('GET /b')};
    await Agnes.refresh();   // settled -> a later refresh is a new request
    return {a: a.rows, b: b.rows, a2: a2.rows, b2: b2.rows, first, reads, after: calls.filter(c => c.key === 'POST /refresh').length};
  },

  async refresh_on_open() {
    const kept = {mode: 'viewer', can_refresh: true, refresh_min_interval_s: 3600, queries: [
      {name: 'a', own_sign_in: true, refreshed_at: '1969-12-31T23:59:00+00:00', as_of: '1969-12-31T23:58:00+00:00',
        run_date: '1969-12-31'},
      {name: 'b', own_sign_in: true, refreshed_at: null}]};
    routes = {
      'GET /': [[200, kept], [200, {...kept, can_refresh: false}]],
      'GET /a': [[200, {columns: ['v'], rows: [['old']]}]],
      'GET /b': [[409, {error: 'refresh_required'}]],
      'POST /refresh': [[200, {refreshed: true, generation: 0, omitted: [], refused: {},
        snapshots: {a: {columns: ['v'], rows: [['new']]}, b: {columns: ['v'], rows: [['b']]}}}]],
    };
    let open;
    let asked = 0;
    const gate = new Promise(r => { open = r; });
    const gated = async (url, init) => {
      if (init.method === 'POST' && url.split('?')[0].endsWith('/refresh')) { asked += 1; await gate; }
      return fetch(url, init);
    };
    load({fetch: gated});
    const Agnes = window.Agnes;
    const shown = {};
    Agnes.onData(() => { Agnes.data('a').then(r => { shown.a = r.rows[0][0]; }); });
    await settle();
    await runNext();
    const fresh = Agnes.freshness();
    const during = {a: shown.a, refreshing: fresh.refreshing, asked};
    let cold = null;
    Agnes.data('b').then(r => { cold = r.rows[0][0]; });
    await settle();
    const joined = asked;
    open();
    await settle();
    await settle();
    const firstRead = calls.findIndex(c => c.key === 'GET /a');
    return {during, oldest: fresh.oldest_as_of, due: fresh.as_of_due, notComputed: fresh.not_computed, joined, total: asked,
      after: shown.a, cold, readFirst: firstRead >= 0 && firstRead < calls.findIndex(c => c.key === 'POST /refresh')};
  },

  async late_read_after_open_refresh() {
    const kept = {mode: 'viewer', can_refresh: true, refresh_min_interval_s: 3600, queries: [
      {name: 'a', own_sign_in: true, refreshed_at: '1969-12-31T23:59:00+00:00'}]};
    let release;
    const deferred = new Promise(r => { release = r; });
    routes = {
      'GET /': [[200, kept], [200, {...kept, can_refresh: false}]],
      'GET /a': [['defer', deferred]],
      'POST /refresh': [[200, {refreshed: true, generation: 0, omitted: [], refused: {},
        snapshots: {a: {columns: ['v'], rows: [['new']], verification: {status: 'unverified', reason: 'new'}}}}]],
    };
    const Agnes = load();
    const painted = [];
    Agnes.onData(() => { Agnes.data('a').then(r => { painted.push(r.rows[0][0]); }); });
    await settle();
    await runNext();
    await settle();
    release([200, {columns: ['v'], rows: [['old']], verification: {status: 'unverified', reason: 'old'}}]);
    await settle();
    const kept_ = await Agnes.verification('a');
    return {painted, cached: kept_ && kept_.reason, reads: count('GET /a'), refreshes: count('POST /refresh')};
  },

  async refresh_seeds_rows() {
    routes = {
      'GET /': [MANIFEST],
      'POST /refresh': [[200, {refreshed: true, generation: 0, omitted: ['b'],
        snapshots: {a: {columns: ['v'], rows: [['a']]}, bad: {rows: 'x'}},
        refused: {c: {status: 409, body: {error: 'refresh_required'}}}}]],
      'GET /a': [[200, {columns: ['v'], rows: [['old']]}]],
      'GET /b': [[200, {columns: ['v'], rows: [['b']]}]],
      'GET /bad': [[200, {columns: ['v'], rows: [['bad']]}]],
    };
    const Agnes = load();
    await settle();
    await Agnes.refresh();
    const [a, b, bad] = await Promise.all([Agnes.data('a'), Agnes.data('b'), Agnes.data('bad')]);
    const firstReads = {a: count('GET /a'), b: count('GET /b'), bad: count('GET /bad'), c: count('GET /c')};
    const a2 = await Agnes.data('a');
    let c = null;
    try { await Agnes.data('c'); } catch (e) { c = e.code; }
    routes['POST /refresh'] = [[200, {refreshed: true, generation: 0, omitted: [],
      snapshots: {a: {columns: ['v'], rows: [['a']], verification: {status: 'verified'}}}, refused: {}}]];
    routes['GET /a'] = [[409, {error: 'code_review_flagged'}]];
    await Agnes.refresh();
    clock += 120000;
    let late = null;
    try { await Agnes.data('a'); late = 'served'; } catch (e) { late = e.code; }
    const expiresAt = new Date(clock + 5000).toISOString();
    routes['POST /refresh'] = [[200, {refreshed: true, generation: 0, omitted: [], refused: {},
      snapshots: {b: {columns: ['v'], rows: [['b']], verification: {status: 'verified', expires_at: expiresAt}}}}]];
    routes['GET /b'] = [[409, {error: 'code_review_flagged'}]];
    await Agnes.refresh();
    clock += 10000;
    let lapsed = null;
    try { await Agnes.data('b'); lapsed = 'served'; } catch (e) { lapsed = e.code; }
    const refreshes = count('POST /refresh');
    routes['POST /refresh'] = [[200, {refreshed: true, generation: 0, omitted: [], refused: {},
      snapshots: {d: {columns: ['v'], rows: [['d']]}}}]];
    routes['GET /d'] = [[409, {error: 'refresh_required'}], [200, {columns: ['v'], rows: [['old']]}]];
    let panel = null;
    let watching = false;
    Agnes.onData(() => { if (watching) { Agnes.data('d').then(r => { panel = r.rows; }); } });
    watching = true;
    const cold = await Agnes.data('d');
    await settle();
    return {a: a.rows, b: b.rows, bad: bad.rows, c, a2: a2.rows, late, lapsed, refreshes,
      reads: firstReads, laterReads: count('GET /a'), lapsedReads: count('GET /b'),
      cold: cold.rows, panel, coldReads: count('GET /d')};
  },

  async progressive_refresh_delivers_each_entry() {
    const running = {run_id: 'r1', status: 'running', sequence: 0, completed: [], error: null, poll_after_ms: 500};
    const first = {...running, sequence: 1, completed: ['a'], refused: {}, omitted: [],
      snapshots: {a: {columns: ['v'], rows: [['a']]}}};
    const quiet = {...running, sequence: 1, refused: {}, omitted: [], snapshots: {}};
    const second = {...running, sequence: 2, completed: ['b'], refused: {}, omitted: [],
      snapshots: {b: {columns: ['v'], rows: [['b']]}}};
    const last = {...running, status: 'done', sequence: 3, completed: [], refused: {}, omitted: [],
      snapshots: {}, refreshed: true, generation: 0};
    routes = {
      'GET /': [MANIFEST],
      'POST /refresh': [[202, running]],
      'GET /a': [[409, {error: 'refresh_required'}]],
      'GET /b': [[409, {error: 'refresh_required'}]],
      'GET /refresh/r1': [[200, first], [200, quiet], [200, second], [200, last]],
    };
    const Agnes = load();
    await settle();
    const got = {};
    let summary = null;
    let progress = 0;
    let listening = false;
    const panels = {};
    Agnes.onData((freshness, reason) => {
      if (reason === 'progress') { progress += 1; }
      if (!listening) { return; }
      ['a', 'b'].forEach(name => Agnes.data(name).then(r => { panels[name] = r.rows; }, () => {}));
    });
    listening = true;
    ['a', 'b'].forEach(name => Agnes.data(name).then(r => { got[name] = r.rows; }));
    await settle();
    Agnes.refresh().then(s => { summary = s; });
    await runNext();
    const afterFirst = Object.keys(got);
    for (let poll = 0; poll < 3; poll++) { await runNext(); await settle(); }
    return {afterFirst, a: got.a, b: got.b, progress, panels, status: summary && summary.status, run: summary && summary.run_id,
      leaked: summary ? ['snapshots', 'completed'].filter(k => k in summary) : null,
      reads: {a: count('GET /a'), b: count('GET /b')},
      posts: calls.filter(c => c.key === 'POST /refresh').map(c => c.query),
      polls: calls.filter(c => c.key === 'GET /refresh/r1').map(c => c.query)};
  },

  async progress_updates_only_completed_panels() {
    const running = {run_id: 'r1', status: 'running', sequence: 0, completed: [], error: null, poll_after_ms: 500};
    const step = (sequence, completed, snapshots) => [200, {...running, sequence, completed, refused: {}, omitted: [], snapshots}];
    routes = {
      'GET /': [[200, {mode: 'viewer', refresh_min_interval_s: 60, queries: [
        {name: 'a', parameters: [{name: 'from', type: 'date'}, {name: 'to', type: 'date'}]}, {name: 'b'}, {name: 'c'}, {name: 'd'}]}]],
      'GET /b': [[409, {error: 'refresh_required'}]],
      'GET /d': [[409, {error: 'refresh_required'}]],
      'GET /c': [[200, {columns: ['value'], rows: [[1]]}]],
      'POST /a/runs': [[200, {run_key: 'k1', status: 'ready', columns: ['value'], rows: [[42]]}]],
      'POST /refresh': [[202, running]],
      'GET /refresh/r1': [step(1, ['b'], {b: {columns: ['value'], rows: [[2]]}}), step(1, [], {}),
        step(2, ['c'], {c: {columns: ['value'], rows: [[3]]}}), [200, {...running, status: 'done', sequence: 3,
          completed: [], refused: {}, omitted: [], snapshots: {}, refreshed: true, generation: 0}]],
    };
    const defined = loadComponents();
    await settle();
    const filtered = new defined['agnes-kpi']();
    filtered.setAttribute('query', 'a');
    filtered.setAttribute('value', 'value');
    filtered.connectedCallback();
    filtered.applyRange({last_days: 90});
    const plain = new defined['agnes-kpi']();
    plain.setAttribute('query', 'b');
    plain.setAttribute('value', 'value');
    plain.connectedCallback();
    const warm = new defined['agnes-kpi']();
    warm.setAttribute('query', 'c');
    warm.setAttribute('value', 'value');
    warm.connectedCallback();
    const targeted = new defined['agnes-kpi']();
    targeted.setAttribute('query', 'b');
    targeted.setAttribute('value', 'value');
    targeted.setAttribute('target-query', 'd');
    targeted.setAttribute('target-value', 'value');
    targeted.connectedCallback();
    await settle();
    const tile = el => {
      let found = null;
      (function walk(n) { if (String(n.className || '').split(' ').includes('agnes-value')) { found = n.text; } (n.children || []).forEach(walk); })(el);
      return found;
    };
    const before = count('POST /a/runs');
    const warmBefore = count('GET /c');
    await runNext();
    await settle();
    const valueBeforeTarget = tile(targeted);
    for (let poll = 0; poll < 2; poll++) { await runNext(); await settle(); }
    const during = count('POST /a/runs');
    await runNext();
    await settle();
    return {before, during, plain: tile(plain), reads: count('GET /b'), warm: tile(warm), valueBeforeTarget,
      warmReads: [warmBefore, count('GET /c')], progressive: calls.filter(c => c.key === 'POST /refresh').map(c => c.query)};
  },

  async a_late_read_never_replaces_a_delivered_entry() {
    let release = null;
    const deferred = new Promise(resolve => { release = resolve; });
    const running = {run_id: 'r1', status: 'running', sequence: 0, completed: [], error: null, poll_after_ms: 500};
    routes = {
      'GET /': [MANIFEST],
      'GET /a': [['defer', deferred]],
      'POST /refresh': [[202, running]],
      'GET /refresh/r1': [[200, {...running, sequence: 1, completed: ['a'], refused: {}, omitted: [],
        snapshots: {a: {columns: ['v'], rows: [['new']]}}}], [200, {...running, sequence: 1, refused: {}, omitted: [], snapshots: {}}]],
    };
    const Agnes = load();
    await settle();
    let early = null;
    let listened = null;
    Agnes.data('a').then(r => { early = r.rows; });
    await settle();
    Agnes.onData((freshness, reason) => {
      if (reason === 'progress') { Agnes.data('a').then(r => { listened = r.rows; }); }
    });
    Agnes.refresh();
    await settle();
    await runNext();
    await settle();
    release([200, {columns: ['v'], rows: [['old']]}]);
    await settle();
    const later = (await Agnes.data('a')).rows;
    return {early, listened, later, reads: count('GET /a')};
  },

  async kpi_value_outlasts_the_still_running_timer() {
    routes = {
      'GET /': [[200, {mode: 'viewer', refresh_min_interval_s: 60, queries: [
        {name: 'a', parameters: [{name: 'from', type: 'date'}, {name: 'to', type: 'date'}]},
        {name: 'd', parameters: [{name: 'from', type: 'date'}, {name: 'to', type: 'date'}]}]}]],
      'POST /a/runs': [[200, {run_key: 'k1', status: 'ready', columns: ['value'], rows: [[42]]}]],
      'POST /d/runs': [[202, {run_key: 'k2', status: 'running', name: 'd', max_wait_s: 3660}]],
      'GET /d/runs/k2': [[202, {run_key: 'k2', status: 'running'}]],
    };
    const defined = loadComponents();
    await settle();
    const kpi = new defined['agnes-kpi']();
    kpi.setAttribute('query', 'a');
    kpi.setAttribute('value', 'value');
    kpi.setAttribute('target-query', 'd');
    kpi.setAttribute('target-value', 'value');
    kpi.connectedCallback();
    kpi.applyRange({last_days: 90});
    await settle();
    const tile = el => {
      let found = null;
      (function walk(n) { if (String(n.className || '').split(' ').includes('agnes-value')) { found = n.text; } (n.children || []).forEach(walk); })(el);
      return found;
    };
    const start = clock;
    const shown = tile(kpi);
    let guard = 0;
    while (clock - start < 16000 && guard++ < 200 && await runNext()) { }
    return {shown, after: tile(kpi), elapsed: clock - start};
  },

  async announce_refetches_only_changed_data() {
    const manifest = (stamp, stale) => [200, {mode: 'viewer', refresh_min_interval_s: 60, queries: [
      {name: 'a', refreshed_at: stamp, stale_seconds: stale}, {name: 'b', refreshed_at: stamp, stale_seconds: stale}]}];
    routes = {
      'GET /': [manifest('2026-11-26T17:35:55Z', 5)],
      'GET /a': [[200, {columns: ['value'], rows: [[1]]}]],
      'GET /b': [[503, {detail: 'busy'}], [200, {columns: ['value'], rows: [[2]]}]],
      'POST /refresh': [[200, {refreshed: false}]],
    };
    const defined = loadComponents();
    await settle();
    ['a', 'b'].forEach(name => {
      const kpi = new defined['agnes-kpi']();
      kpi.setAttribute('query', name);
      kpi.setAttribute('value', 'value');
      kpi.connectedCallback();
    });
    await settle();
    const reads = () => ({a: count('GET /a'), b: count('GET /b')});
    const sync = async () => { (docListeners['agnes:data-sync'] || []).forEach(fn => fn()); await settle(); };
    const initial = reads();
    routes['GET /'] = [manifest('2026-11-26T17:35:55Z', 95)];
    await sync();
    const synced = reads();
    routes['GET /'] = [manifest('2026-11-26T17:35:55Z', 156)];
    await window.Agnes.refresh();
    await settle();
    const polled = reads();
    routes['GET /'] = [manifest('2026-11-26T17:39:00Z', 1)];
    await sync();
    return {initial, synced, polled, changed: reads()};
  },

  async proactive_renewal() {
    routes = {'GET /': [MANIFEST], 'POST /token': [[200, {token: 'tok1', expires_in: 900}]], 'GET /a': [[200, {rows: [[1]]}]]};
    const Agnes = load();
    await settle();
    const start = clock;
    // Reads before the 2/3 point never renew.
    clock = start + 599000;
    await Agnes.data('a');
    const early = count('POST /token');
    await runNext();                     // the clock reaches the renewal timer
    await Agnes.data('a');
    return {
      early,
      renewed_at_s: (calls.find(c => c.key === 'POST /token').at - start) / 1000,
      renewals: calls.filter(c => c.key === 'POST /token').map(c => c.auth),
      read: calls.filter(c => c.key === 'GET /a').map(c => c.auth),
      credentials: [...new Set(calls.map(c => c.credentials))],
      rescheduled: timers.filter(t => t.kind === 'timeout' && t.ms === 600000 && !t.cleared && !t.ran).length,
    };
  },

  async renew_on_refusal_then_retry() {
    routes = {
      'GET /': [MANIFEST],
      'GET /a': [[403, {error: 'invalid_data_token'}], [200, {rows: [[2]]}]],
      'POST /token': [[200, {token: 'tok1', expires_in: 900}]],
    };
    const Agnes = load();
    await settle();
    // Two calls refused at once share ONE renewal.
    routes['GET /b'] = [[403, {error: 'invalid_data_token'}], [200, {rows: [[3]]}]];
    const [a, b] = await Promise.all([Agnes.data('a'), Agnes.data('b')]);
    return {
      a: a.rows, b: b.rows,
      renewals: calls.filter(c => c.key === 'POST /token').length,
      reads: calls.filter(c => c.key === 'GET /a').map(c => c.auth),
      disconnected: Agnes.freshness().disconnected,
    };
  },

  async renewal_refused_disconnects() {
    routes = {
      'GET /': [[200, {mode: 'shared', queries: [], can_refresh: true}]],
      'GET /a': [[403, {error: 'invalid_data_token'}]],
      'POST /token': [[403, {error: 'invalid_data_token'}]],
    };
    const Agnes = load();
    await settle();
    Agnes.live(60);
    let error = null;
    try { await Agnes.data('a'); } catch (e) { error = e.code; }
    const f = Agnes.freshness();
    let again = null, refreshError = null;
    try { await Agnes.data('a'); } catch (e) { again = e.code; }
    try { await Agnes.refresh(); } catch (e) { refreshError = e.code; }
    return {
      error, disconnected: f.disconnected, message: f.message, can_refresh: f.can_refresh,
      again, refreshError, refreshes: count('POST /refresh'),
      renewals: calls.filter(c => c.key === 'POST /token').length,
      reads: calls.filter(c => c.key === 'GET /a').length,
      polling: timers.filter(t => t.kind === 'interval' && !t.cleared).length,
      events,
    };
  },

  async password_set_disconnects() {
    routes = {
      'GET /': [MANIFEST],
      'GET /a': [[403, {error: 'password_required'}]],
    };
    const Agnes = load();
    await settle();
    let error = null;
    try { await Agnes.data('a'); } catch (e) { error = e.code; }
    return {error, disconnected: Agnes.freshness().disconnected, renewals: count('POST /token'), reads: count('GET /a')};
  },

  async bind_marks_elements() {
    routes = {'GET /': [MANIFEST]};
    const Agnes = load();
    await settle();
    class El { constructor() { this.attrs = {}; } setAttribute(k, v) { this.attrs[k] = v; } removeAttribute(k) { delete this.attrs[k]; } }
    const chart = new El(), card = new El(), plain = new El(), rebound = new El();
    const same = Agnes.bind(chart, 'revenue_by_region');
    Agnes.bind(card, '  kpis ', 42);
    Agnes.bind(plain, 'x'.repeat(100), 'k'.repeat(300));
    Agnes.bind(rebound, 'kpis', 'mrr'); Agnes.bind(rebound, 'kpis', null); Agnes.bind(rebound, '', undefined);
    const stale = new El(); Agnes.bind(stale, 'kpis', 'mrr'); Agnes.bind(stale, 'revenue_by_region');
    const nothing = Agnes.bind(null, 'kpis');
    return { chained: same === chart, chart: chart.attrs, card: card.attrs,
      plainQuery: plain.attrs['data-agnes-query'].length, plainKey: plain.attrs['data-agnes-key'].length,
      rebound: rebound.attrs, stale: stale.attrs, nothing: nothing === null };
  }
};

Object.assign(scenarios, {
  // 503 / 429 / network: retried with backoff, not a disconnect.
  async transient_renewal_retries() {
    routes = {
      'GET /': [MANIFEST],
      'POST /token': [[503, {}], ['network', null], [429, {error: 'rate_limited'}], [200, {token: 'tok1', expires_in: 900}]],
      'GET /a': [[200, {rows: [[1]]}]],
    };
    const Agnes = load();
    await settle();
    const delays = [];
    await runNext();                               // the proactive renewal (503)
    for (let i = 0; i < 3; i++) {
      const pending = timers.filter(t => t.kind === 'timeout' && !t.cleared && !t.ran);
      delays.push(pending.map(t => t.ms)[0]);
      await runNext();
    }
    await Agnes.data('a');
    return {
      delays, renewals: count('POST /token'), disconnected: Agnes.freshness().disconnected,
      read: calls.filter(c => c.key === 'GET /a').map(c => c.auth),
    };
  },

  // During the backoff, data calls do not renew on their own.
  async backoff_is_respected_by_data_calls() {
    routes = {
      'GET /': [MANIFEST],
      'POST /token': [[503, {}], [200, {token: 'tok1', expires_in: 900}]],
      'GET /a': [[200, {rows: [[1]]}]],
    };
    const Agnes = load();
    await settle();
    await runNext();                               // proactive renewal -> 503
    const afterFailure = count('POST /token');
    for (let i = 0; i < 5; i++) { await Agnes.data('a'); }   // panels keep reading
    const duringBackoff = count('POST /token');
    const readsWith = calls.filter(c => c.key === 'GET /a').map(c => c.auth);
    await runNext();                               // the ONE scheduled retry
    await Agnes.data('a');
    return {afterFailure, duringBackoff, readsWith, afterRetry: count('POST /token'),
            last: calls.filter(c => c.key === 'GET /a').pop().auth};
  },

  // A job that FAILS after the foreground wait still reaches the page.
  async late_failed_job_is_reported() {
    routes = {
      'GET /': [[200, {mode: 'shared', queries: [{name: 'a', last_error: null}], can_refresh: true}]],
      'POST /refresh': [[202, {job_id: 'j1', max_wait_s: 3300}]],
      'POST /token': [[200, {token: 'tok1', expires_in: 900}]],
    };
    routes['GET /jobs/j1'] = {get length() { return 2; }, shift: () =>
      clock - 1000000 > 120000 ? [200, {status: 'failed', error: 'boom'}] : [200, {status: 'running'}]};
    const Agnes = load();
    await settle();
    const seen = [];
    Agnes.onData(f => seen.push(f.last_error));
    let summary = null;
    Agnes.refresh().then(s => { summary = s; }, e => { summary = {status: 'rejected'}; });
    await settle();
    let guard = 0;
    while (!summary && guard++ < 200 && await runNext()) { /* foreground */ }
    routes['GET /'] = [[200, {mode: 'shared', queries: [{name: 'a', last_error: 'boom'}], can_refresh: true}]];
    guard = 0;
    while (seen[seen.length - 1] !== 'boom' && guard++ < 200 && await runNext()) { /* background */ }
    return {status: summary.status, seen};
  },

  // Failures only, until the token's own expiry: then disconnect.
  async transient_until_expiry_disconnects() {
    routes = {'GET /': [MANIFEST], 'POST /token': [[503, {}]]};
    const Agnes = load();
    await settle();
    let guard = 0;
    while (!Agnes.freshness().disconnected && guard++ < 50 && await runNext()) { /* drive the clock */ }
    return {disconnected: Agnes.freshness().disconnected, elapsed_s: (clock - 1000000) / 1000,
            renewals: count('POST /token'), events};
  },

  // A job still pending after the 60 s wait is followed until it lands.
  async pending_job_is_followed() {
    let jobPolls = 0;
    routes = {
      'GET /': [[200, {mode: 'shared', queries: [{name: 'a', refreshed_at: 'old'}], can_refresh: true}]],
      'POST /refresh': [[202, {job_id: 'j1', max_wait_s: 3300}]],
      'POST /token': [[200, {token: 'tok1', expires_in: 900}]],
    };
    routes['GET /jobs/j1'] = {get length() { return 2; }, shift: () => {
      jobPolls++;
      return clock - 1000000 > 300000 ? [200, {status: 'done', generation: 2}] : [200, {status: 'running'}];
    }};
    const Agnes = load();
    await settle();
    const seen = [];
    Agnes.onData(f => seen.push(f.refreshed_at));
    let summary = null;
    Agnes.refresh().then(s => { summary = s; }, e => { summary = {status: 'rejected:' + e.code}; });
    await settle();
    let guard = 0;
    while (!summary && guard++ < 200 && await runNext()) { /* the foreground wait */ }
    const atPending = {status: summary && summary.status, elapsed_s: (clock - 1000000) / 1000};
    routes['GET /'] = [[200, {mode: 'shared', queries: [{name: 'a', refreshed_at: 'new'}], can_refresh: true}]];
    guard = 0;
    while (seen[seen.length - 1] !== 'new' && guard++ < 200 && await runNext()) { /* the background follow */ }
    return {atPending, landed_s: (clock - 1000000) / 1000, seen, maxPollGap: (() => {
      const at = calls.filter(c => c.key === 'GET /jobs/j1').map(c => c.at);
      return Math.max(...at.slice(1).map((v, i) => v - at[i]));
    })()};
  },

  async long_filtered_run_is_followed() {
    routes = {
      'GET /': [[200, {mode: 'shared', queries: [{name: 'a'}]}]],
      'POST /a/runs': [[202, {run_key: 'k1', status: 'running', name: 'a', max_wait_s: 3660}]],
      'GET /a/runs/k1': runAnswer({}),
    };
    const Agnes = load();
    await settle();
    const out = await followRun(Agnes);
    const at = calls.filter(c => c.key === 'GET /a/runs/k1').map(c => c.at);
    return {out, landed_s: (clock - 1000000) / 1000, maxPollGap: Math.max(...at.slice(1).map((v, i) => v - at[i]))};
  },

  async filtered_run_past_its_ceiling_times_out() {
    routes = {
      'GET /': [[200, {mode: 'shared', queries: [{name: 'a'}]}]],
      'POST /a/runs': [[202, {run_key: 'k1', status: 'running', name: 'a', max_wait_s: 600}]],
      'POST /token': [[200, {token: 'tok1', expires_in: 900}]],
    };
    routes['GET /a/runs/k1'] = {get length() { return 2; }, shift: () =>
      clock - 1000000 >= 600000 ? [404, {error: 'run_not_found'}] : [202, {run_key: 'k1', status: 'running'}]};
    const Agnes = load();
    await settle();
    const out = await followRun(Agnes);
    const polls = calls.filter(c => c.key === 'GET /a/runs/k1');
    return {out, ended_s: (clock - 1000000) / 1000, lastPoll_s: (polls[polls.length - 1].at - 1000000) / 1000};
  },

  async filtered_kpi_keeps_waiting() {
    routes = {
      'GET /': [[200, {mode: 'shared', queries: [{name: 'a', parameters: [{name: 'from', type: 'date'}, {name: 'to', type: 'date'}]}]}]],
      'GET /a': [[200, {columns: ['value'], rows: [[5]]}]],
      'POST /a/runs': [[202, {run_key: 'k1', status: 'running', name: 'a', max_wait_s: 3660}]],
      'GET /a/runs/k1': runAnswer({filters: {params: {from: '2026-08-12', to: '2026-11-10'}}}),
      'POST /token': [[200, {token: 'tok1', expires_in: 900}]],
    };
    const defined = loadComponents();
    await settle();
    const kpi = new defined['agnes-kpi']();
    kpi.setAttribute('query', 'a');
    kpi.setAttribute('value', 'value');
    kpi.connectedCallback();
    await settle();
    const seen = [];
    const look = () => { const text = kpi.textContent; if (seen[seen.length - 1] !== text) { seen.push(text); } };
    look();
    kpi.applyRange({last_days: 90});
    await settle();
    look();
    let at150 = null;
    let guard = 0;
    while (guard++ < 500 && await runNext()) {
      look();
      if (at150 === null && clock - 1000000 >= 150000) { at150 = kpi.textContent; }
      if (clock - 1000000 > 300000) { break; }
    }
    return {seen, at150, final: kpi.textContent};
  },
});

scenarios[SCENARIO]().then(r => console.log(JSON.stringify(r)), e => { console.error(e); process.exit(1); });
"""


def _run(scenario: str) -> dict:
    node = shutil.which("node")
    if not node:
        pytest.skip("Node is needed to execute the live-data helper")
    script = (
        _HARNESS.replace("__SOURCE__", json.dumps(HELPER.read_text()))
        .replace("__COMPONENTS__", json.dumps(COMPONENTS.read_text()))
        .replace("__SCENARIO__", json.dumps(scenario))
    )
    run = subprocess.run([node, "-"], input=script, capture_output=True, text=True, timeout=20, check=False)
    assert run.returncode == 0, run.stderr
    return json.loads(run.stdout.strip().splitlines()[-1])


def test_parallel_cold_panels_share_one_refresh():
    kept = _run("refresh_on_open")
    assert kept["during"] == {"a": "old", "refreshing": True, "asked": 1}
    assert kept["oldest"] == "1969-12-31T23:58:00+00:00" and kept["due"] is True and kept["notComputed"] == ["b"]
    assert kept["joined"] == kept["total"] == 1 and kept["readFirst"] is True
    assert kept["after"] == "new" and kept["cold"] == "b"
    late = _run("late_read_after_open_refresh")
    assert late == {"painted": ["new", "new"], "cached": "new", "reads": 1, "refreshes": 1}

    result = _run("parallel_cold_panels")
    assert result["a"] == result["a2"] == [["a"]] and result["b"] == result["b2"] == [["b"]]
    assert result["first"] == 1
    assert result["reads"] == {"a": 2, "b": 2}
    assert result["after"] == 2

    seeded = _run("refresh_seeds_rows")
    assert seeded["a"] == [["a"]] and seeded["b"] == [["b"]] and seeded["bad"] == [["bad"]]
    assert seeded["c"] == "refresh_required" and seeded["refreshes"] == 4
    assert seeded["reads"] == {"a": 0, "b": 1, "bad": 1, "c": 0}
    assert seeded["a2"] == [["old"]] and seeded["late"] == "code_review_flagged" and seeded["laterReads"] == 2
    assert seeded["lapsed"] == "code_review_flagged" and seeded["lapsedReads"] == 2
    assert seeded["cold"] == seeded["panel"] == [["d"]] and seeded["coldReads"] == 1

    announced = _run("announce_refetches_only_changed_data")
    assert announced["initial"] == {"a": 1, "b": 1}
    assert announced["synced"] == {"a": 1, "b": 2}
    assert announced["polled"] == {"a": 2, "b": 3}
    assert announced["changed"] == {"a": 3, "b": 4}

    selective = _run("progress_updates_only_completed_panels")
    assert selective["during"] == selective["before"] and selective["reads"] == 1
    assert (selective["plain"], selective["warm"], selective["valueBeforeTarget"]) == ("2", "3", "2")
    assert selective["warmReads"] == [1, 1] and selective["progressive"] == ["progressive=1"]

    late = _run("a_late_read_never_replaces_a_delivered_entry")
    assert (late["early"], late["listened"], late["later"], late["reads"]) == ([["new"]], [["new"]], [["new"]], 1)

    kept = _run("kpi_value_outlasts_the_still_running_timer")
    assert kept["shown"] == kept["after"] == "42" and kept["elapsed"] >= 15000

    progressive = _run("progressive_refresh_delivers_each_entry")
    assert progressive["afterFirst"] == ["a"]
    assert progressive["a"] == [["a"]] and progressive["b"] == [["b"]]
    assert progressive["reads"] == {"a": 1, "b": 1}
    assert progressive["posts"] == ["progressive=1"]
    assert progressive["polls"] == ["after=0", "after=1", "after=1", "after=2"]
    assert (progressive["status"], progressive["run"], progressive["leaked"]) == ("done", "r1", [])
    assert progressive["progress"] == 2 and progressive["panels"] == {"a": [["a"]], "b": [["b"]]}


def test_the_token_is_renewed_before_it_expires():
    result = _run("proactive_renewal")
    assert result["early"] == 0  # nothing before two thirds of the TTL
    assert result["renewed_at_s"] == 600  # 2/3 of the 900 s token
    assert result["renewals"] == ["Bearer tok0"]  # renewed with the still-valid token
    assert result["read"] == ["Bearer tok0", "Bearer tok1"]  # and the fresh token is used afterwards
    assert result["credentials"] == ["omit"]
    assert result["rescheduled"] >= 1  # the next renewal is already scheduled


def test_a_refused_token_is_renewed_once_and_the_call_retried():
    result = _run("renew_on_refusal_then_retry")
    assert result["a"] == [[2]] and result["b"] == [[3]]
    assert result["renewals"] == 1
    assert result["reads"] == ["Bearer tok0", "Bearer tok1"]
    assert result["disconnected"] is False


def test_a_refusal_drops_rows_and_a_refused_renewal_disconnects_and_asks_for_a_reload():
    dropped = _run("audience_refusal_drops_rows")
    assert dropped["kept"] == {"status": "kept"}
    assert dropped["bySibling"] == "audience_exceeded"
    assert dropped["after"] == "audience_exceeded"
    assert dropped["offReads"] == 0
    late = _run("late_answer_after_refusal")
    assert late["outcomes"] == ["audience_exceeded", "audience_exceeded", "audience_exceeded"]
    assert late["again"] == [[1]]
    assert _run("followed_run_after_refusal") == {"first": "audience_exceeded", "pollsForFirst": 0, "second": [[99]]}
    renewal = _run("renewal_audience_refusal")
    assert renewal == {"kept": [[1]], "outcome": "disconnected", "after": "disconnected", "disconnected": True}
    result = _run("renewal_refused_disconnects")
    assert result["error"] == "invalid_data_token"
    assert result["disconnected"] is True
    assert result["message"] == "Reload this page to reconnect live data."
    assert result["renewals"] == 1  # never a loop against an auth failure
    assert result["reads"] == 1  # no retry, and nothing sent once disconnected
    assert result["again"] == "disconnected"
    assert result["refreshError"] == "disconnected" and result["refreshes"] == 0
    assert result["can_refresh"] is False
    assert result["polling"] == 0  # live() polling stopped
    assert "agnes:data-disconnected" in result["events"]
    assert _run("password_set_disconnects") == {
        "error": "password_required",
        "disconnected": True,
        "renewals": 0,
        "reads": 1,
    }


def test_a_failed_renewal_is_retried_with_backoff_not_a_disconnect():
    result = _run("transient_renewal_retries")
    assert result["delays"] == [5000, 10000, 20000]  # 503, network, 429 each back off
    assert result["renewals"] == 4
    assert result["disconnected"] is False
    assert result["read"] == ["Bearer tok1"]


def test_data_calls_during_the_backoff_do_not_renew_on_their_own():
    result = _run("backoff_is_respected_by_data_calls")
    assert result["afterFailure"] == 1
    assert result["duringBackoff"] == 1  # five reads, no extra renewal
    assert set(result["readsWith"]) == {"Bearer tok0"}  # the still-valid token
    assert result["afterRetry"] == 2  # exactly the one scheduled retry
    assert result["last"] == "Bearer tok1"


def test_a_job_that_fails_after_the_wait_still_updates_freshness():
    result = _run("late_failed_job_is_reported")
    assert result["status"] == "pending"
    assert result["seen"][-1] == "boom"  # onData fired with the run's last_error


def test_renewal_failures_past_the_token_expiry_disconnect():
    result = _run("transient_until_expiry_disconnects")
    assert result["disconnected"] is True
    assert result["elapsed_s"] == 900  # exactly at the current token's expiry, not before
    assert "agnes:data-disconnected" in result["events"]


def test_a_pending_refresh_job_or_filtered_run_is_followed_until_it_lands():
    result = _run("pending_job_is_followed")
    assert result["atPending"]["status"] == "pending"
    assert 55 <= result["atPending"]["elapsed_s"] <= 60
    assert result["landed_s"] > 300  # followed well past the 60 s wait
    assert result["seen"][-1] == "new"  # onData fired with the landed snapshot
    assert result["maxPollGap"] <= 30000

    run = _run("long_filtered_run_is_followed")
    assert run["out"] == {"rows": [[42]]}
    assert 240 < run["landed_s"] <= 300

    capped = _run("filtered_run_past_its_ceiling_times_out")
    assert capped["out"] == {"error": "run_timeout"}
    assert capped["ended_s"] == 600
    assert capped["lastPoll_s"] == 600

    shown = _run("filtered_kpi_keeps_waiting")
    assert not any("unavailable" in text for text in shown["seen"]), shown["seen"]
    assert "Still running" in shown["at150"]
    assert shown["final"].startswith("42")
    assert "Filtered by period: 2026-08-12 to 2026-11-10" in shown["final"]


# -- the always-present chrome says so ----------------------------------------

STATUS_BAR = Path(__file__).parents[1] / "app/web/static/artifacts/status-bar.js"

_CHROME_HARNESS = r"""
const vm = require('node:vm');
const STATUS = __STATUS__;
const HELPER = __HELPER__;

function node(tag) {
  return {
    tag, className: '', textContent: '', hidden: false, children: [], attrs: {},
    style: {removeProperty() {}}, type: '',
    appendChild(c) { this.children.push(c); return c; },
    insertBefore(c, ref) { const i = this.children.indexOf(ref); this.children.splice(i < 0 ? this.children.length : i, 0, c); return c; },
    setAttribute(k, v) { this.attrs[k] = v; },
    addEventListener() {},
    getBoundingClientRect() { return {height: 0}; },
  };
}
const listeners = {};
const body = node('body');
const timers = [];
const document = {
  head: node('head'), body, documentElement: node('html'), hidden: false,
  createElement: node,
  addEventListener: (type, fn) => { (listeners[type] ||= []).push(fn); },
  dispatchEvent: e => { (listeners[e.type] || []).forEach(fn => fn(e)); },
  currentScript: null,
};
class CustomEvent { constructor(type, init) { this.type = type; this.detail = init && init.detail; } }
const window = {
  getComputedStyle: () => ({paddingTop: '0px'}), addEventListener() {},
  setTimeout: (fn, ms) => { timers.push(fn); return timers.length; }, clearTimeout() {},
  setInterval: () => 0, clearInterval() {},
};
window.window = window; window.document = document;
const context = {window, document, CustomEvent, Promise, Date, Math, Number, Object, Error, JSON,
  encodeURIComponent, parseInt, parseFloat, isNaN, String};

// The status bar first (``_tail``'s order), with no menu on the page at all.
document.currentScript = {getAttribute: n => ({'data-status': 'final'})[n] || null};
vm.runInNewContext(STATUS, context);

// Then the helper, whose token the server will not renew.
context.fetch = async (url, init) => {
  await new Promise(r => setImmediate(r));
  const refused = url.endsWith('/token') || url.endsWith('/a');
  return {ok: !refused, status: refused ? 403 : 200,
          json: async () => refused ? {error: 'invalid_data_token'} : {mode: 'viewer', queries: [
            {name: 'mrr', complete: true, completeness: {complete: true}, missing_columns: {sales: ['<b>amount']}},
            {name: 'both', missing_columns: {sales: ['amount'], crm: ['amount']}}]}};
};
const attrs = {'data-share': 'sh1', 'data-token': 'tok0', 'data-token-ttl': '900'};
document.currentScript = {getAttribute: n => (n in attrs ? attrs[n] : null)};
vm.runInNewContext(HELPER, context);

function texts(n, out) { if (n.className && n.className.indexOf('pubstatus-bar--disconnected') >= 0) { out.push(n); } n.children.forEach(c => texts(c, out)); return out; }
function flat(n) { return (n.textContent || '') + n.children.map(flat).join(''); }

(async () => {
  await new Promise(r => setTimeout(r, 20));
  try { await window.Agnes.data('a'); } catch (e) { /* refused */ }
  try { await window.Agnes.data('a'); } catch (e) { /* still refused, no second bar */ }
  const bars = texts(body, []);
  timers.slice().forEach(fn => fn());
  const named = [];
  (function walk(n) { if ((n.className || '').indexOf('pubstatus-bar--held') >= 0) { named.push(flat(n)); } n.children.forEach(walk); })(body);
  console.log(JSON.stringify({bars: bars.length, text: bars.map(flat), role: bars.map(b => b.attrs.role),
    named, missing: window.Agnes.freshness().missing_columns}));
})().catch(e => { console.error(e); process.exit(1); });
"""


def test_the_status_bar_says_disconnected_and_names_missing_columns_without_a_reader_menu():
    """The reader menu is optional; the status bar is appended on every
    document route, so it is where a refused renewal is always visible."""
    node = shutil.which("node")
    if not node:
        pytest.skip("Node is needed to execute the reader chrome")
    script = _CHROME_HARNESS.replace("__STATUS__", json.dumps(STATUS_BAR.read_text())).replace(
        "__HELPER__", json.dumps(HELPER.read_text())
    )
    run = subprocess.run([node, "-e", script], capture_output=True, text=True, timeout=20, check=False)
    assert run.returncode == 0, run.stderr
    result = json.loads(run.stdout.strip().splitlines()[-1])
    assert result["bars"] == 1
    assert result["text"] == ["Live data disconnected. Reload this page to reconnect live data."]
    assert result["role"] == ["status"]
    (named,) = result["named"]
    assert all(text in named for text in ("mrr: ", "sales.<b>amount", "both: ", "sales.amount", "crm.amount"))
    assert [m["column"] for m in result["missing"]] == ["sales.<b>amount", "sales.amount", "crm.amount"]


def test_bind_marks_an_element_with_its_query_and_row_key():
    """``Agnes.bind(el, name, key?)`` (Ask Agnes pick/region binding): sets
    ``data-agnes-query`` and, when given, ``data-agnes-key``, bounded like
    the messages that carry them; no key clears any earlier key, a blank
    name clears the binding; returns the element; a missing element is a
    no-op."""
    result = _run("bind_marks_elements")
    assert result["chained"] is True
    assert result["chart"] == {"data-agnes-query": "revenue_by_region"}
    assert result["card"] == {"data-agnes-query": "kpis", "data-agnes-key": "42"}
    assert (result["plainQuery"], result["plainKey"]) == (64, 200)
    assert result["rebound"] == {}
    # A rebind to another query without a key drops the earlier key.
    assert result["stale"] == {"data-agnes-query": "revenue_by_region"}
    assert result["nothing"] is True
