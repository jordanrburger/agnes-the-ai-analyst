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
ASK_HELPER = Path(__file__).parents[1] / "app/web/static/artifacts/ask-helper.js"

_HARNESS = r"""
const vm = require('node:vm');
const SOURCE = require('node:fs').readFileSync(__SOURCE__, 'utf8');
const COMPONENTS = require('node:fs').readFileSync(__COMPONENTS__, 'utf8');
const SCENARIO = __SCENARIO__;
const TRACE_DOM = __TRACE_DOM__;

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
  calls.push({key, query: query || null, at: clock, auth: init.headers.Authorization || null, credentials: init.credentials,
    runtime: init.headers['X-Agnes-Runtime'] || null, body: init.body || null});
  await new Promise(r => setImmediate(r));   // stay async, like the network
  let [status, body] = answer(key);
  if (status === 'defer') { [status, body] = await body; }
  if (status === 'network') { throw new TypeError('Failed to fetch'); }
  if (status === 'stream') { return streamed(body); }
  return {ok: status >= 200 && status < 300, status, json: async () => body};
};

const cancelledReads = [];
function streamed(chunks) {
  const queue = chunks.slice();
  const encoder = new TextEncoder();
  return {ok: true, status: 200, json: async () => { throw new SyntaxError('ndjson'); }, body: {getReader: () => ({
    read: async () => {
      await new Promise(r => setImmediate(r));
      while (queue.length && queue[0] && queue[0].wait) { await queue.shift().wait; }
      if (!queue.length) { return {done: true, value: undefined}; }
      const item = queue.shift();
      if (item === 'BREAK') { throw new TypeError('network error'); }
      return {done: false, value: encoder.encode(typeof item === 'string' ? item : JSON.stringify(item) + '\n')};
    },
    cancel: async () => { cancelledReads.push(clock); },
  })}};
}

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
const settle = async () => { for (let turn = 0; turn < 50; turn++) { await new Promise(r => setImmediate(r)); } };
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
  const context = {window, document, fetch, CustomEvent, Promise, Date: FakeDate, Math, Number, Object, Error, encodeURIComponent,
    TextDecoder, ...extra};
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

async function kpiChips() {
  const defined = loadComponents();
  await settle();
  const kpi = new defined['agnes-kpi']();
  kpi.setAttribute('query', 'a');
  kpi.setAttribute('value', 'value');
  kpi.connectedCallback();
  await settle();
  const chips = el => (String(el.className || '').indexOf('agnes-chip-') >= 0 ? [el.className] : [])
    .concat(...el.children.map(chips));
  const before = chips(kpi);
  kpi.applyFilter('region', ['EU']);
  await settle();
  await runNext();
  await settle();
  return {before, after: chips(kpi)};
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
  async prepared_rows_are_asked_with_the_early_manifest() {
    attrs['data-prepared'] = '1';
    let release = null;
    const held = new Promise(r => { release = r; });
    const manifest = [200, {...MANIFEST[1], prepared: {available: true, consent: true, state: 'active'}}];
    routes = {'GET /': [['defer', held]],
      'GET /p/sh1/prepared': [[200, {prepared_at: '2026-12-02T06:12:00Z', expires_at: new Date(clock + 3600000).toISOString(), snapshots: {a: {columns: ['n'], rows: [[7]]}}, refused: {}}]]};
    window.__agnesDataStart = {share: 'sh1', token: 'tok0', data: fetch('/p/sh1/data', {method: 'GET', headers: {}}), prepared: null};
    const Agnes = load();
    await settle();
    const pending = {manifest: count('GET /'), prepared: count('GET /p/sh1/prepared')};
    release(manifest);
    await settle();
    const rows = (await Agnes.data('a')).rows;
    return {pending, rows, manifests: count('GET /'), prepared: count('GET /p/sh1/prepared'), reads: count('GET /a')};
  },

  async a_blocked_early_manifest_is_asked_again() {
    attrs['data-prepared'] = '1';
    const manifest = [200, {...MANIFEST[1], prepared: {available: true, consent: true, state: 'active'}}];
    routes = {'GET /': [manifest], 'GET /nope': [[404, {error: 'no_such_query'}]],
      'GET /p/sh1/prepared': [[200, {prepared_at: '2026-12-02T06:12:00Z', expires_at: new Date(clock + 3600000).toISOString(), snapshots: {a: {columns: ['n'], rows: [[7]]}}, refused: {}}]]};
    window.__agnesDataStart = {share: 'sh1', token: 'tok0', data: Promise.reject(new TypeError('Failed to fetch')),
      prepared: Promise.reject(new TypeError('Failed to fetch'))};
    const Agnes = load();
    await settle();
    const rows = (await Agnes.data('a')).rows;
    const unknown = await Agnes.data('nope').then(() => null, e => e.code);
    return {rows, unknown, manifests: count('GET /'), prepared: count('GET /p/sh1/prepared'), reads: count('GET /a') + count('GET /nope')};
  },

  async an_unlisted_query_is_refused_without_asking_the_server() {
    routes = {'GET /': [MANIFEST]};
    const Agnes = load();
    await settle();
    const refused = await Agnes.data('nope').then(() => null, e => ({code: e.code, status: e.status, body: e.detail.error}));
    return {refused, asked: count('GET /nope')};
  },

  async certified_prepared_rows_count_as_computed() {
    const manifest = [200, {...MANIFEST[1], queries: [{name: 'a', refreshed_at: '2026-12-01T05:00:00+00:00'}, {name: 'b'}],
      prepared: {available: true, consent: true, state: 'active'}}];
    const certified = {columns: ['mrr'], rows: [[918]], row_count: 1, truncated: false, error: null,
      refreshed_at: '2026-12-02T06:12:00+00:00', last_attempt_at: '2026-12-02T06:12:00+00:00',
      as_of: '2026-12-02T06:00:00+00:00', completeness: {complete: true}, state: 'ok', run_date: '2026-12-02',
      verification: {status: 'verified', expires_at: new Date(clock + 3600000).toISOString()}};
    routes = {
      'GET /': [manifest],
      'GET /p/sh1/prepared': [[200, {prepared_at: '2026-12-02T06:12:00Z', expires_at: new Date(clock + 3600000).toISOString(), snapshots: {a: certified}, refused: {}}]],
    };
    const Agnes = load();
    await settle();
    const rows = (await Agnes.data('a')).rows;
    const fresh = Agnes.freshness();
    return {rows, notComputed: fresh.not_computed, reads: count('GET /a'), shownAt: fresh.refreshed_at};
  },

  async prepared_rows_yield_to_a_query_completed_mid_refresh() {
    const running = {run_id: 'r1', status: 'running', sequence: 0, completed: [], error: null, poll_after_ms: 500};
    const manifest = [200, {...MANIFEST[1], prepared: {available: true, consent: true, state: 'active'}}];
    routes = {
      'GET /': [manifest],
      'GET /p/sh1/prepared': [[200, {prepared_at: '2026-12-02T06:12:00Z', expires_at: new Date(clock + 3600000).toISOString(), snapshots: {a: {columns: ['n'], rows: [['old']]}}, refused: {}}]],
      'POST /refresh': [[202, running]],
      'GET /refresh/r1': [[200, {...running, sequence: 1, completed: ['a'], refused: {}, omitted: [],
        snapshots: {a: {columns: ['n'], rows: [['new']]}}}], [200, {...running, sequence: 1, refused: {}, omitted: [], snapshots: {}}]],
    };
    const Agnes = load();
    await settle();
    const before = (await Agnes.data('a')).rows;
    Agnes.refresh();
    await settle();
    let guard = 0;
    while (guard++ < 3 && await runNext()) { }
    const first = (await Agnes.data('a')).rows;
    const second = (await Agnes.data('a')).rows;
    const third = (await Agnes.data('a')).rows;
    return {before, first, second, third, reads: count('GET /a')};
  },

  async expired_prepared_rows_go_back_to_live_data() {
    const manifest = [200, {...MANIFEST[1], prepared: {available: true, consent: true, state: 'active'}}];
    const expires = new Date(clock + 5000).toISOString();
    routes = {
      'GET /': [manifest],
      'GET /p/sh1/prepared': [[200, {prepared_at: '2026-12-02T06:12:00Z', expires_at: expires,
        snapshots: {a: {columns: ['n'], rows: [['kept']], verification: {status: 'prepared'}}}, refused: {}}]],
      'POST /refresh': [[500, {error: 'refresh_failed'}]],
      'GET /a': [[200, {columns: ['n'], rows: [['live']], verification: {status: 'live'}}]],
    };
    const Agnes = load();
    await settle();
    const before = (await Agnes.data('a')).rows;
    await Agnes.refresh().catch(() => null);
    await settle();
    clock += 10000;
    const verified = await Agnes.verification('a').then(v => (v && v.status) || null, e => e.code);
    const readsAfterNote = count('GET /a');
    const after = (await Agnes.data('a')).rows;
    return {before, verified, readsAfterNote, after, prepared: Agnes.freshness().prepared_at};
  },

  async a_prepared_read_settling_after_expiry_is_not_cached() {
    const manifest = [200, {...MANIFEST[1], prepared: {available: true, consent: true, state: 'active'}}];
    const expires = new Date(clock + 5000).toISOString();
    routes = {
      'GET /': [manifest],
      'GET /p/sh1/prepared': [[200, {prepared_at: '2026-12-02T06:12:00Z', expires_at: expires,
        snapshots: {a: {columns: ['n'], rows: [['kept']], verification: {status: 'prepared'}}}, refused: {}}]],
      'GET /a': [[200, {columns: ['n'], rows: [['live']], verification: {status: 'live'}}]],
      'GET /b': [[200, {columns: ['n'], rows: [['b']]}]],
    };
    const Agnes = load();
    await settle();
    clock += 4000;
    const pending = Agnes.data('a').then(r => r.rows);
    clock += 2000;
    const other = Agnes.data('b').then(r => r.rows);
    const settled = await pending;
    await other;
    const verified = await Agnes.verification('a').then(v => (v && v.status) || null, e => e.code);
    return {settled, verified, liveReads: count('GET /a'), prepared: Agnes.freshness().prepared_at};
  },

  async prepared_rows_serve_every_reader_of_a_query() {
    const refused = [403, {error: 'audience_exceeded', reason: 'reader'}];
    const manifest = [200, {...MANIFEST[1], prepared: {available: true, consent: true, state: 'active'}}];
    routes = {'GET /': [manifest], 'GET /b': [refused], 'GET /a': [refused],
      'GET /p/sh1/prepared': [[200, {prepared_at: '2026-12-02T06:12:00Z', expires_at: new Date(clock + 3600000).toISOString(), snapshots: {a: {columns: ['n'], rows: [[7]]}}, refused: {}}]]};
    const Agnes = load();
    await settle();
    const both = await Promise.all([Agnes.data('a'), Agnes.data('a')]).then(rs => rs.map(r => r.rows));
    const third = (await Agnes.data('a')).rows;
    const dataReads = count('GET /a');
    await Agnes.data('b').catch(() => null);
    const afterRefusal = await Agnes.data('a').then(r => r.rows, e => e.code);
    return {both, third, dataReads, afterRefusal};
  },

  async prepared_rows_are_dropped_on_a_refusal() {
    const refused = [403, {error: 'audience_exceeded', reason: 'reader'}];
    const manifest = [200, {...MANIFEST[1], prepared: {available: true, consent: true, state: 'active'}}];
    routes = {'GET /': [manifest], 'GET /b': [refused], 'GET /a': [refused],
      'GET /p/sh1/prepared': [[200, {prepared_at: '2026-12-02T06:12:00Z', expires_at: new Date(clock + 3600000).toISOString(), snapshots: {a: {columns: ['n'], rows: [[7]]}}, refused: {}}]],
      'POST /refresh?progressive=1': [refused], 'POST /refresh': [refused]};
    const Agnes = load();
    await settle();
    const shownAt = Agnes.freshness().prepared_at;
    const bySibling = await Agnes.data('b').catch(e => e.code);
    const after = await Agnes.data('a').then(r => r.rows, e => e.code);
    return {shownAt, bySibling, after, preparedAfter: Agnes.freshness().prepared_at};
  },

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

  async direct_open_streams_every_query_in_one_request() {
    const manifest = [200, {...MANIFEST[1], direct: true}];
    let release = null;
    const held = new Promise(r => { release = r; });
    routes = {'GET /': [manifest], 'POST /query': [['stream', [
      {name: 'b', generation: 1, columns: ['v'], rows: [['b']], row_count: 1, truncated: false, refreshed_at: '2026-12-03T08:00:00+00:00'},
      {wait: held},
      {name: 'a', generation: 7, columns: ['v'], rows: [['stale']], row_count: 1, truncated: false},
      {name: 'a', generation: 1, columns: ['v'], rows: [['a']], row_count: 1, truncated: false, refreshed_at: '2026-12-03T08:00:01+00:00'},
      {done: true, generation: 1}]]]};
    const Agnes = load();
    const order = [];
    const got = {};
    let summary = null;
    await settle();
    ['a', 'b'].forEach(name => Agnes.data(name).then(r => { order.push(name); got[name] = r.rows; }));
    Agnes.refresh().then(s => { summary = s; });
    await settle();
    const beforeLast = {order: order.slice(), refreshing: Agnes.freshness().refreshing};
    release();
    await settle();
    const again = (await Agnes.data('a')).rows;
    const post = calls.find(c => c.key === 'POST /query');
    return {beforeLast, order, got, again, summary: summary && summary.status, body: JSON.parse(post.body),
      posts: count('POST /query'), snapshots: count('GET /a') + count('GET /b'),
      refreshes: count('POST /refresh') + calls.filter(c => c.key.startsWith('GET /refresh')).length,
      notComputed: Agnes.freshness().not_computed, refreshedAt: Agnes.freshness().refreshed_at};
  },

  async direct_open_keeps_a_connection_refusal_for_the_status_bar() {
    const refusal = {kind: 'needs_connection', source: 'github', source_id: 'src-gh',
      connect_url: 'https://agnes.example/settings/connections?source=src-gh'};
    const answer = generation => ['stream', [
      {name: 'a', generation, error: {code: 'input_needs_connection', status: 403, message: 'connect',
        connection: 'github', refusal}},
      {name: 'b', generation, columns: ['v'], rows: [['b']], row_count: 1},
      {done: true, generation}]];
    routes = {'GET /': [[200, {...MANIFEST[1], direct: true}]], 'POST /query': [answer(1), answer(2)]};
    const Agnes = load();
    await settle();
    let failed = null;
    Agnes.data('a').then(() => null, e => { failed = e.code; });
    Agnes.refresh().catch(() => null);
    await settle();
    const fresh = Agnes.freshness();
    const shown = name => fresh.queries.find(q => q.name === name).refusal || null;
    return {a: shown('a'), b: shown('b'), refusals: fresh.refusals, failed, withheld: fresh.withheld,
      notComputed: fresh.not_computed, direct: Agnes.runsDirect('a'), posts: count('POST /query'),
      mode: fresh.mode, disconnected: fresh.disconnected};
  },

  async direct_open_falls_back_only_when_unavailable() {
    const outcomes = {};
    for (const [label, answerOf] of [
      ['unavailable', [404, {error: 'direct_unavailable'}]],
      ['network', ['network', null]],
      ['other404', [404, {error: 'not_found'}]],
      ['held', [409, {error: 'code_review_flagged', message: 'flagged'}]],
      ['busy', [429, {error: 'direct_open_busy'}]],
      ['brokenBeforeBytes', ['stream', ['BREAK']]],
      ['brokenAfterBytes', ['stream', [{name: 'a', generation: 1, columns: ['v'], rows: [['a']], row_count: 1}, 'BREAK']]],
    ]) {
      calls.length = 0;
      delete window.Agnes;
      routes = {'GET /': [[200, {...MANIFEST[1], direct: true}]], 'POST /query': [answerOf],
        'GET /a': [[409, {error: 'refresh_required'}]], 'GET /b': [[409, {error: 'refresh_required'}]],
        'POST /refresh': [[200, {refreshed: true, generation: 0, omitted: [], refused: {},
          snapshots: {a: {columns: ['v'], rows: [['legacy']]}, b: {columns: ['v'], rows: [['legacy']]}}}]]};
      const Agnes = load();
      await settle();
      const a = await Agnes.data('a').then(r => r.rows[0][0], e => e.code);
      await settle();
      outcomes[label] = {a, refreshes: count('POST /refresh'), posts: count('POST /query')};
    }
    return outcomes;
  },

  async direct_open_without_done_fails_the_rest_and_a_refusal_clears_kept_rows() {
    routes = {'GET /': [[200, {...MANIFEST[1], direct: true}]], 'POST /query': [
      ['stream', [{name: 'a', generation: 1, columns: ['v'], rows: [['a']], row_count: 1, truncated: false}]],
      [409, {error: 'code_review_flagged', message: 'flagged'}]]};
    const Agnes = load();
    await settle();
    const first = await Promise.all(['a', 'b'].map(n => Agnes.data(n).then(r => r.rows[0][0], e => e.code)));
    const failedRefresh = await Agnes.refresh().then(s => s.status, e => e.code);
    const afterRefusal = await Agnes.data('a').then(r => r.rows[0][0], e => e.code);
    return {first, failedRefresh, afterRefusal, posts: count('POST /query'), refreshes: count('POST /refresh')};
  },

  async direct_open_hands_an_unsupported_query_to_the_refresh() {
    routes = {'GET /': [[200, {...MANIFEST[1], direct: true}]], 'POST /query': [['stream', [
      {name: 'a', generation: 1, error: {code: 'direct_unsupported', status: 409, message: 'refresh it'}},
      {name: 'b', generation: 1, columns: ['v'], rows: [['b']], row_count: 1, truncated: false},
      {done: true, generation: 1}]]],
      'GET /a': [[409, {error: 'refresh_required'}]],
      'POST /refresh': [[200, {refreshed: true, generation: 0, omitted: [], refused: {},
        snapshots: {a: {columns: ['v'], rows: [['legacy']]}}}]]};
    const Agnes = load();
    await settle();
    const rows = await Promise.all(['a', 'b'].map(n => Agnes.data(n).then(r => r.rows[0][0], e => e.code)));
    return {rows, posts: count('POST /query'), refreshes: count('POST /refresh')};
  },

  async without_the_direct_flag_the_page_keeps_the_refresh() {
    routes = {'GET /': [MANIFEST], 'GET /a': [[200, {columns: ['v'], rows: [['snap']]}]]};
    const Agnes = load();
    await settle();
    const a = (await Agnes.data('a')).rows[0][0];
    return {a, posts: count('POST /query'), reads: count('GET /a')};
  },

  async direct_open_shows_prepared_rows_while_the_stream_runs() {
    attrs['data-prepared'] = '1';
    let release = null;
    const held = new Promise(r => { release = r; });
    routes = {'GET /': [[200, {...MANIFEST[1], direct: true, prepared: {available: true, consent: true, state: 'active'}}]],
      'GET /p/sh1/prepared': [[200, {prepared_at: '2026-12-02T06:12:00Z', expires_at: new Date(clock + 3600000).toISOString(),
        snapshots: {a: {columns: ['v'], rows: [['prepared']], refreshed_at: '2026-12-02T06:12:00Z'}}, refused: {}}]],
      'POST /query': [['stream', [{wait: held},
        {name: 'a', generation: 1, columns: ['v'], rows: [['fresh']], row_count: 1},
        {name: 'b', generation: 1, columns: ['v'], rows: [['b']], row_count: 1},
        {done: true, generation: 1}]]]};
    const Agnes = load();
    let progressed = [];
    Agnes.onData((freshness, reason, names) => { if (reason === 'progress') { progressed = progressed.concat(names); } });
    await settle();
    const before = await Agnes.data('a').then(r => r.rows[0][0], e => e.code);
    release();
    await settle();
    const after = await Agnes.data('a').then(r => r.rows[0][0], e => e.code);
    return {before, after, progressed, posts: count('POST /query'), reads: count('GET /a')};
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

  async plain_refresh_on_open() {
    const kept = {mode: 'viewer', can_refresh: true, refresh_min_interval_s: 3600, queries: [
      {name: 'a', refreshed_at: '1969-12-31T23:00:00+00:00', run_date: '1969-12-30'}]};
    routes = {
      'GET /': [[200, kept], [200, {...kept, can_refresh: false}]],
      'GET /a': [[200, {columns: ['v'], rows: [['old']]}]],
      'POST /refresh': [[200, {refreshed: true, generation: 0, omitted: [], refused: {},
        snapshots: {a: {columns: ['v'], rows: [['new']]}}}]],
    };
    const Agnes = load();
    const painted = [];
    Agnes.onData(() => { Agnes.data('a').then(r => { painted.push(r.rows[0][0]); }); });
    await settle();
    const fresh = Agnes.freshness();
    await runNext();
    await settle();
    await settle();
    return {painted, due: fresh.as_of_due, refreshes: count('POST /refresh')};
  },

  async plain_not_due_on_open() {
    const kept = {mode: 'viewer', can_refresh: false, refresh_min_interval_s: 3600, queries: [
      {name: 'a', refreshed_at: '1969-12-31T23:59:00+00:00'}]};
    routes = {'GET /': [[200, kept]], 'GET /a': [[200, {columns: ['v'], rows: [['old']]}]]};
    load();
    await settle();
    await runNext();
    await settle();
    return {refreshes: count('POST /refresh')};
  },

  async earlier_day_dropped_refreshes_once() {
    const kept = {mode: 'viewer', can_refresh: true, refresh_min_interval_s: 3600, queries: [
      {name: 'a', refreshed_at: null, last_error: null}]};
    routes = {
      'GET /': [[200, kept], [200, {...kept, can_refresh: false}]],
      'GET /a': [[409, {error: 'refresh_required'}]],
      'POST /refresh': [[200, {refreshed: true, generation: 0, omitted: [], refused: {},
        snapshots: {a: {columns: ['v'], rows: [['today']]}}}]],
    };
    const Agnes = load();
    await settle();
    const shown = (await Agnes.data('a')).rows[0][0];
    await settle();
    return {shown, refreshes: count('POST /refresh')};
  },

  async screen_tick_refreshes_a_due_viewer_result() {
    attrs['data-screen'] = '1';
    const quiet = {mode: 'viewer', can_refresh: false, refresh_min_interval_s: 60, queries: [
      {name: 'a', refreshed_at: '1969-12-31T23:59:00+00:00'}]};
    routes = {
      'GET /': [[200, quiet], [200, {...quiet, can_refresh: true}], [200, quiet]],
      'GET /a': [[200, {columns: ['v'], rows: [['old']]}]],
      'POST /refresh': [[200, {refreshed: true, generation: 0, omitted: [], refused: {},
        snapshots: {a: {columns: ['v'], rows: [['new']]}}}]],
      'POST /token': [[200, {token: 'tok1', expires_in: 900}]],
    };
    const Agnes = load();
    const painted = [];
    Agnes.onData(() => { Agnes.data('a').then(r => { painted.push(r.rows[0][0]); }); });
    await settle();
    const before = count('POST /refresh');
    await runNext();
    await settle();
    await settle();
    return {before, refreshes: count('POST /refresh'), last: painted[painted.length - 1]};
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

  async row_cap_refusal() {
    const message = "query 'a' returns more than 5 rows; live data is never shown in part";
    const capped = [422, {error: 'row_cap_exceeded', message, hint: 'aggregate in SQL'}];
    routes = {'GET /': [MANIFEST], 'GET /a': [[200, {columns: ['n'], rows: [[1]], verification: {status: 'kept'}}]],
      'GET /b': [[200, {columns: ['n'], rows: [[2]]}]]};
    const Agnes = load();
    await settle();
    await Agnes.data('a');
    await Agnes.data('b');
    routes['GET /a'] = [capped];
    const failed = await Agnes.data('a').then(() => null, e => ({code: e.code, message: e.message, status: e.status}));
    const verification = await Agnes.verification('a').then(v => v, e => e.code);
    const sibling = (await Agnes.data('b')).rows;
    routes['POST /refresh'] = [[200, {refreshed: true, generation: 0, omitted: [], snapshots: {b: {columns: ['n'], rows: [[3]]}},
      refused: {a: {status: 422, body: capped[1]}}}]];
    await Agnes.refresh();
    const reads = count('GET /a');
    const seeded = await Agnes.data('a').then(() => null, e => e.code);
    const seedReads = count('GET /a') - reads;
    const bytes = "query 'a' reached the 200 byte result limit before it was complete; live data is never shown in part";
    routes['POST /a/runs'] = [[200, {status: 'failed', error_code: 'result_too_large', error: bytes}]];
    const tooLarge = await Agnes.run('a', {}).then(() => null, e => ({code: e.code, message: e.message}));
    routes = {'GET /': [MANIFEST], 'GET /a': [capped]};
    const defined = loadComponents();
    await settle();
    const kpi = new defined['agnes-kpi']();
    kpi.setAttribute('query', 'a');
    kpi.setAttribute('value', 'n');
    kpi.connectedCallback();
    await settle();
    return {failed, verification, sibling, seeded, seedReads, tooLarge, kpi: kpi._results && kpi._results[0].rowCap,
      disconnected: Agnes.freshness().disconnected, renewals: count('POST /token')};
  },

  async refresh_seeds_rows() {
    routes = {
      'GET /': [[200, {...MANIFEST[1], queries: [...MANIFEST[1].queries, {name: 'bad'}, {name: 'c'}, {name: 'd'}]}]],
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

  async a_refusal_drops_delivered_progressive_entries() {
    const running = {run_id: 'r1', status: 'running', sequence: 0, completed: [], error: null, poll_after_ms: 500};
    const refused = [403, {error: 'audience_exceeded', reason: 'reader'}];
    routes = {
      'GET /': [MANIFEST],
      'POST /refresh': [[202, running]],
      'GET /refresh/r1': [[200, {...running, sequence: 1, completed: ['a'], refused: {}, omitted: [],
        snapshots: {a: {columns: ['v'], rows: [['new']]}}}], [200, {...running, sequence: 1, refused: {}, omitted: [], snapshots: {}}]],
      'GET /a': [refused],
      'GET /b': [refused],
    };
    const Agnes = load();
    await settle();
    let delivered = null;
    Agnes.onData((freshness, reason) => {
      if (reason === 'progress') { Agnes.data('a').then(r => { delivered = r.rows; }); }
    });
    Agnes.refresh();
    await settle();
    await runNext();
    await settle();
    let blocked = null;
    await Agnes.data('b').catch(e => { blocked = e.code; });
    const before = count('GET /a');
    let after = null;
    await Agnes.data('a').then(r => { after = r.rows; }, e => { after = e.code; });
    return {delivered, blocked, after, reads: count('GET /a') - before};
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
      'GET /': [[200, {mode: 'shared', queries: [{name: 'a'}], can_refresh: true}]],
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
      error, disconnected: f.disconnected, message: f.message, can_refresh: f.can_refresh, can_filter: f.can_filter,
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

Object.assign(scenarios, {
  async settled_waits_for_a_slow_filtered_card() {
    routes = {
      'GET /': [[200, {mode: 'shared', queries: [{name: 'a', parameters: [{name: 'from', type: 'date'}, {name: 'to', type: 'date'}]}, {name: 'b'}]}]],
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
    const pick = () => {
      const state = window.Agnes.settled();
      return {settled: state.settled, pending: state.pending, unpainted: state.unpainted, generation: state.generation,
        queries: state.queries.map(q => [q.name, q.state, q.rows])};
    };
    const snapshot = pick();
    kpi.applyRange({last_days: 90});
    await settle();
    const during = pick();
    let guard = 0;
    while (guard++ < 500 && !window.Agnes.settled().settled && await runNext()) { }
    await settle();
    return {snapshot, during, after: pick()};
  },

  async withheld_snapshot_is_not_ready() {
    const withheld = [200, {columns: [], row_count: null, last_error: 'snapshot_unavailable'}];
    routes = {'GET /': [[200, {mode: 'shared', queries: [{name: 'a'}, {name: 'b'}]}]], 'GET /a': [withheld], 'GET /b': [withheld]};
    const defined = loadComponents();
    await settle();
    await window.Agnes.data('a').catch(() => null);
    const kpi = new defined['agnes-kpi']();
    kpi.setAttribute('query', 'b');
    kpi.setAttribute('value', 'value');
    kpi.connectedCallback();
    await settle();
    const state = window.Agnes.settled();
    return {settled: state.settled, queries: state.queries.map(q => [q.name, q.state, q.reason])};
  },

  async local_refusal_is_painted_as_refused() {
    routes = {
      'GET /': [[200, {mode: 'shared', queries: [{name: 'a', parameters: []}]}]],
      'GET /a': [[200, {columns: ['value'], rows: [[5]]}]],
    };
    const defined = loadComponents();
    await settle();
    const kpi = new defined['agnes-kpi']();
    kpi.setAttribute('query', 'a');
    kpi.setAttribute('value', 'value');
    kpi.connectedCallback();
    await settle();
    const before = window.Agnes.settled().queries.map(q => [q.name, q.state, q.reason]);
    kpi.applyFilter('region', ['EU']);
    await settle();
    const state = window.Agnes.settled();
    return {before, settled: state.settled, after: state.queries.map(q => [q.name, q.state, q.reason])};
  },

  async superseded_filter_does_not_poison_the_shown_one() {
    routes = {
      'GET /': [[200, {mode: 'shared', queries: [{name: 'a', parameters: [{name: 'from', type: 'date'}, {name: 'to', type: 'date'}]}]}]],
      'GET /a': [[200, {columns: ['value'], rows: [[5]]}]],
      'POST /a/runs': [[202, {run_key: 'k1', status: 'running', name: 'a', max_wait_s: 3660}],
        [200, {run_key: 'k2', status: 'ready', columns: ['value'], rows: [[2]]}]],
      'POST /token': [[200, {token: 'tok1', expires_in: 900}]],
    };
    routes['GET /a/runs/k1'] = {get length() { return 2; }, shift: () =>
      clock - 1000000 > 100000 ? [200, {run_key: 'k1', status: 'failed', error: 'boom'}] : [202, {run_key: 'k1', status: 'running'}]};
    const defined = loadComponents();
    await settle();
    const kpi = new defined['agnes-kpi']();
    kpi.setAttribute('query', 'a');
    kpi.setAttribute('value', 'value');
    kpi.connectedCallback();
    await settle();
    kpi.applyRange({last_days: 90});
    await settle();
    kpi.applyRange({last_days: 30});
    await settle();
    const pick = () => {
      const state = window.Agnes.settled();
      return {settled: state.settled, unpainted: state.unpainted, a: state.queries.map(q => [q.name, q.state, q.rows])};
    };
    const shown = pick();
    let guard = 0;
    while (guard++ < 200 && clock - 1000000 < 200000 && await runNext()) { }
    await settle();
    return {shown, later: pick(), polls: calls.filter(c => c.key === 'GET /a/runs/k1').length};
  },

  async unpainted_binding_keeps_its_query_pending() {
    routes = {'GET /': [MANIFEST], 'GET /a': [[200, {columns: ['n'], rows: [[1]]}]]};
    window.AgnesComponents = {bindings: () => [{painted: false, queries: ['a'], outcomes: []}], unpainted: () => 1};
    const Agnes = load();
    await settle();
    await Agnes.data('a');
    const state = Agnes.settled();
    const a = state.queries.find(q => q.name === 'a');
    return {settled: state.settled, a: [a.state, a.reason]};
  },

  async a_later_direct_run_supersedes_an_earlier_one() {
    routes = {
      'GET /': [[200, {mode: 'shared', queries: [{name: 'a'}]}]],
      'POST /a/runs': [[202, {run_key: 'k1', status: 'running', name: 'a', max_wait_s: 3660}],
        [200, {run_key: 'k2', status: 'ready', columns: ['value'], rows: [[2]]}]],
      'POST /token': [[200, {token: 'tok1', expires_in: 900}]],
    };
    routes['GET /a/runs/k1'] = {get length() { return 2; }, shift: () =>
      clock - 1000000 > 100000 ? [200, {run_key: 'k1', status: 'failed', error: 'boom'}] : [202, {run_key: 'k1', status: 'running'}]};
    const Agnes = load();
    await settle();
    let slow = null;
    Agnes.run('a', {params: {month: '2026-01'}}).then(() => { slow = 'ready'; }, e => { slow = 'failed'; });
    await settle();
    await Agnes.run('a', {params: {month: '2026-02'}});
    const pick = () => {
      const state = Agnes.settled();
      return {settled: state.settled, pending: state.pending, a: state.queries.map(q => [q.name, q.state, q.rows])};
    };
    const shown = pick();
    let guard = 0;
    while (guard++ < 200 && !slow && await runNext()) { }
    await settle();
    return {shown, slow, later: pick()};
  },

  async direct_runs_key_by_variant_and_cancel_only_their_own_widget() {
    let releaseFirst = null;
    const firstHeld = new Promise(r => { releaseFirst = r; });
    const line = (item, name, generation, value, extra) =>
      ({name, generation, item, columns: ['v'], rows: [[value]], row_count: 1, truncated: false, ...extra});
    routes = {'GET /': [[200, {...MANIFEST[1], direct: true}]], 'POST /token': [[200, {token: 'tok1', expires_in: 900}]],
      'POST /query': [
        ['stream', [{done: true, generation: 1}]],
        ['stream', [{wait: firstHeld}, line(0, 'a', 2, 'a-cz'), line(1, 'b', 2, 'b-cz'), {done: true, generation: 2}]],
        ['stream', [line(0, 'a', 3, 'a-de', {filters: {filters: {c: ['DE']}, time_range: null}}), {done: true, generation: 3}]],
        ['stream', [line(0, 'a', 4, 'a-cz-again'), {done: true, generation: 4}]],
      ]};
    const Agnes = load();
    await settle();
    const seen = {};
    const keep = (label, extra) => [r => { seen[label] = r.rows; if (extra) { seen[extra] = r.filters_echo; } }, e => { seen[label] = e.code; }];
    Agnes.run('a', {filters: {c: ['CZ']}, scope: 'w1'}).then(...keep('aCz'));
    Agnes.run('b', {filters: {c: ['CZ']}, scope: 'w2'}).then(...keep('bCz'));
    await runNext();
    Agnes.run('a', {filters: {c: ['DE']}, scope: 'w1'}).then(...keep('aDe', 'aDeEcho'));
    await settle();
    const afterSupersede = {...seen};
    await runNext();
    releaseFirst();
    await settle();
    const postsBeforeRepeat = count('POST /query');
    Agnes.run('b', {filters: {c: ['CZ']}}).then(...keep('bAgain'));
    await settle();
    const postsAfterRepeat = count('POST /query');
    Agnes.run('a', {filters: {c: ['CZ']}}).then(...keep('aCzAgain'));
    await runNext();
    await settle();
    const bodies = calls.filter(c => c.key === 'POST /query').map(c => JSON.parse(c.body));
    return {afterSupersede, seen, bodies, postsBeforeRepeat, postsAfterRepeat, cancelled: cancelledReads.length};
  },

  async a_wholly_superseded_direct_run_stops_its_stream() {
    let release = null;
    const held = new Promise(r => { release = r; });
    routes = {'GET /': [[200, {...MANIFEST[1], direct: true}]], 'POST /query': [
      ['stream', [{done: true, generation: 1}]],
      ['stream', [{wait: held}, {name: 'a', generation: 2, item: 0, columns: ['v'], rows: [['old']], row_count: 1}, {done: true, generation: 2}]],
      ['stream', [{name: 'a', generation: 3, item: 0, columns: ['v'], rows: [['new']], row_count: 1}, {done: true, generation: 3}]]]};
    const Agnes = load();
    await settle();
    let first = null;
    let second = null;
    Agnes.run('a', {params: {month: '2026-01'}, scope: 'w1'}).then(r => { first = r.rows; }, e => { first = e.code; });
    await runNext();
    await settle();
    Agnes.run('a', {params: {month: '2026-02'}, scope: 'w1'}).then(r => { second = r.rows; }, e => { second = e.code; });
    await runNext();
    release();
    await settle();
    return {first, second, cancelled: cancelledReads.length, posts: count('POST /query'), legacy: count('POST /a/runs')};
  },

  async direct_runs_fall_back_only_when_the_direct_path_is_unavailable() {
    const outcomes = {};
    for (const [label, answerOf] of [
      ['unavailable', [404, {error: 'direct_unavailable'}]],
      ['network', ['network', null]],
      ['refused', [403, {error: 'filter_not_allowed', message: 'the owner does not allow it'}]],
      ['brokenAfterBytes', ['stream', [{name: 'b', generation: 2, item: 1, columns: ['v'], rows: [['b']], row_count: 1}, 'BREAK']]],
    ]) {
      calls.length = 0;
      delete window.Agnes;
      routes = {'GET /': [[200, {...MANIFEST[1], direct: true}]], 'POST /query': [['stream', [{done: true, generation: 1}]], answerOf],
        'POST /a/runs': [[200, {run_key: 'k', status: 'ready', columns: ['v'], rows: [['legacy']]}]],
        'POST /b/runs': [[200, {run_key: 'k', status: 'ready', columns: ['v'], rows: [['legacy']]}]]};
      const Agnes = load();
      await settle();
      let a = null;
      let b = null;
      Agnes.run('a', {filters: {c: ['CZ']}}).then(r => { a = r.rows[0][0]; }, e => { a = e.code; });
      Agnes.run('b', {filters: {c: ['CZ']}}).then(r => { b = r.rows[0][0]; }, e => { b = e.code; });
      await runNext();
      await settle();
      outcomes[label] = {a, b, posts: count('POST /query'), legacy: count('POST /a/runs') + count('POST /b/runs')};
    }
    return outcomes;
  },

  async direct_runs_bound_their_memory_and_forget_it_the_next_day() {
    routes = {'GET /': [[200, {...MANIFEST[1], direct: true}]], 'POST /token': [[200, {token: 'tok1', expires_in: 900}]]};
    routes['POST /query'] = {get length() { return 2; }, shift: () => {
      const body = JSON.parse(calls[calls.length - 1].body);
      const lines = [];
      body.queries.forEach((q, item) => {
        if (typeof q === 'string') { return; }
        if (q.params && q.params.n === -1) {
          lines.push({name: q.name, generation: body.generation, item, error: {code: 'row_cap_exceeded', status: 422, message: 'too many rows'}});
          return;
        }
        lines.push({name: q.name, generation: body.generation, item, columns: ['v'], rows: [[q.params.n]], row_count: 1});
      });
      return ['stream', lines.concat([{done: true, generation: body.generation}])];
    }};
    const Agnes = load();
    await settle();
    const got = {};
    const ask = (label, n) => Agnes.run('a', {params: {n}}).then(r => { got[label] = r.rows[0][0]; }, e => { got[label] = e.code; });
    const due = () => timers.some(t => t.kind === 'timeout' && !t.cleared && !t.ran && t.due <= clock);
    const drain = async () => { let guard = 0; while (guard++ < 20 && due() && await runNext()) { } await settle(); };
    ask('failed', -1);
    ask('one', 1);
    await drain();
    const batched = count('POST /query');
    ask('oneAgain', 1);
    await settle();
    const remembered = count('POST /query');
    for (let n = 100; n < 165; n++) { ask('n' + n, n); }
    await drain();
    const filled = count('POST /query');
    ask('oldest', 100);
    ask('newest', 164);
    await drain();
    const afterBound = count('POST /query');
    clock += 86400000;
    ask('nextDay', 164);
    await drain();
    const sizes = calls.filter(c => c.key === 'POST /query').map(c => JSON.parse(c.body).queries.length);
    return {got: {failed: got.failed, one: got.one, oneAgain: got.oneAgain, oldest: got.oldest, newest: got.newest, nextDay: got.nextDay},
      batched, remembered, filled, afterBound, last: count('POST /query'), largest: Math.max(...sizes)};
  },

  async direct_runs_normalise_and_forget_what_a_refusal_or_a_refresh_outdates() {
    routes = {'GET /': [[200, {...MANIFEST[1], direct: true, refresh_min_interval_s: 600}]],
      'POST /token': [[200, {token: 'tok1', expires_in: 900}]]};
    routes['POST /query'] = {get length() { return 2; }, shift: () => {
      const body = JSON.parse(calls[calls.length - 1].body);
      const lines = [];
      body.queries.forEach((q, item) => {
        if (typeof q === 'string') {
          lines.push({name: q, generation: body.generation, columns: ['v'], rows: [['open']], row_count: 1});
          return;
        }
        const c = q.filters.c;
        if (c[0] === 'FR') {
          lines.push({name: q.name, generation: body.generation, item, error: {code: 'metric_lapsed', status: 409, message: 'lapsed'}});
          return;
        }
        const value = c[0] === 'BIG' ? '一'.repeat(800000) : q.name + ':' + c.join('+');
        lines.push({name: q.name, generation: body.generation, item, columns: ['v'], rows: [[value]], row_count: 1});
      });
      return ['stream', lines.concat([{done: true, generation: body.generation}])];
    }};
    const Agnes = load();
    await settle();
    const got = {};
    const ask = (label, name, filters) => Agnes.run(name, {filters}).then(
      r => { got[label] = String(r.rows[0][0]).slice(0, 12); }, e => { got[label] = e.code; });
    const due = () => timers.some(t => t.kind === 'timeout' && !t.cleared && !t.ran && t.due <= clock);
    const drain = async () => { let guard = 0; while (guard++ < 20 && due() && await runNext()) { } await settle(); };
    const posts = () => count('POST /query');
    ask('aDeCz', 'a', {c: ['DE', 'CZ']});
    ask('aCzDe', 'a', {c: ['CZ', 'DE']});
    ask('bScalar', 'b', {c: 'CZ'});
    ask('bList', 'b', {c: ['CZ']});
    await drain();
    const firstBody = JSON.parse(calls.filter(c => c.key === 'POST /query')[1].body);
    const steps = [posts()];
    ask('aAgain', 'a', {c: ['DE', 'CZ']});
    await drain();
    steps.push(posts());
    ask('aLapsed', 'a', {c: ['FR']});
    await drain();
    ask('aAfterRefusal', 'a', {c: ['CZ', 'DE']});
    ask('bAfterRefusal', 'b', {c: ['CZ']});
    await drain();
    steps.push(posts());
    ask('big', 'a', {c: ['BIG']});
    await drain();
    ask('bigAgain', 'a', {c: ['BIG']});
    await drain();
    steps.push(posts());
    await Agnes.refresh();
    await drain();
    steps.push(posts());
    ask('bAfterRefresh', 'b', {c: ['CZ']});
    await drain();
    steps.push(posts());
    ask('bWarm', 'b', {c: ['CZ']});
    await drain();
    steps.push(posts());
    clock += 600000;
    ask('bAfterInterval', 'b', {c: ['CZ']});
    await drain();
    steps.push(posts());
    return {got, firstBody, steps};
  },

  async a_success_sent_before_a_sibling_refusal_is_neither_kept_nor_shown() {
    routes = {'GET /': [[200, {...MANIFEST[1], direct: true}]], 'POST /query': [
      ['stream', [{done: true, generation: 1}]],
      ['stream', [{name: 'a', generation: 2, item: 1, error: {code: 'metric_lapsed', status: 409, message: 'lapsed'}},
        {name: 'a', generation: 2, item: 0, columns: ['v'], rows: [['before revocation']], row_count: 1},
        {done: true, generation: 2}]],
      ['stream', [{name: 'a', generation: 3, item: 0, error: {code: 'metric_lapsed', status: 409, message: 'lapsed'}},
        {done: true, generation: 3}]]]};
    const Agnes = load();
    await settle();
    const seen = {};
    const keep = label => [r => { seen[label] = r.rows[0][0]; }, e => { seen[label] = [e.code, e.detail && e.detail.error]; }];
    Agnes.run('a', {filters: {c: ['CZ']}}).then(...keep('a'));
    Agnes.run('a', {filters: {c: ['FR']}}).then(...keep('b'));
    await runNext();
    await settle();
    Agnes.run('a', {filters: {c: ['CZ']}}).then(...keep('again'));
    await runNext();
    await settle();
    return {seen, posts: count('POST /query')};
  },

  async one_line_answers_every_position_it_names() {
    const line = {name: 'a', generation: 2, item: 0, items: [0, 1], columns: ['v'], rows: [['shared']], row_count: 1};
    routes = {'GET /': [[200, {...MANIFEST[1], direct: true}]], 'POST /query': [
      ['stream', [{done: true, generation: 1}]], ['stream', [line, {done: true, generation: 2}]]]};
    const Agnes = load();
    await settle();
    const seen = {};
    Agnes.run('a', {time_range: {last_days: 7}}).then(r => { seen.relative = r.rows[0][0]; }, e => { seen.relative = e.code; });
    Agnes.run('a', {time_range: {from: '2026-11-26', to: '2026-12-03'}}).then(r => { seen.fixed = r.rows[0][0]; }, e => { seen.fixed = e.code; });
    await runNext();
    await settle();
    Agnes.run('a', {time_range: {last_days: 7}}).then(r => { seen.again = r.rows[0][0]; });
    await settle();
    return {seen, posts: count('POST /query')};
  },

  async direct_runs_split_a_batch_under_the_body_limit() {
    const names = Array.from({length: 30}, (_, i) => ({name: 'q' + i}));
    routes = {'GET /': [[200, {mode: 'viewer', direct: true, refresh_min_interval_s: 3600, queries: names}]]};
    routes['POST /query'] = {get length() { return 2; }, shift: () => {
      const body = JSON.parse(calls[calls.length - 1].body);
      const lines = body.queries.map((q, item) => typeof q === 'string' ? null
        : {name: q.name, generation: body.generation, item, columns: ['v'], rows: [[item]], row_count: 1}).filter(Boolean);
      return ['stream', lines.concat([{done: true, generation: body.generation}])];
    }};
    const Agnes = load();
    await settle();
    const accounts = Array.from({length: 85}, (_, i) => '00000000-0000-0000-0000-' + String(i).padStart(12, '0'));
    let answered = 0;
    for (let i = 0; i < 20; i++) {
      Agnes.run('q' + i, {params: {accounts}}).then(() => { answered += 1; }, () => {});
    }
    let guard = 0;
    while (guard++ < 20 && timers.some(t => t.kind === 'timeout' && !t.cleared && !t.ran && t.due <= clock) && await runNext()) { }
    await settle();
    const bodies = calls.filter(c => c.key === 'POST /query').slice(1).map(c => c.body);
    return {answered, bodies};
  },

  async split_batches_keep_at_most_two_requests_in_flight() {
    const names = Array.from({length: 30}, (_, i) => ({name: 'q' + i}));
    routes = {'GET /': [[200, {mode: 'viewer', direct: true, refresh_min_interval_s: 3600, queries: names}]]};
    const gates = [];
    let finished = 0;
    routes['POST /query'] = {get length() { return 2; }, shift: () => {
      const body = JSON.parse(calls[calls.length - 1].body);
      const lines = body.queries.map((q, item) => typeof q === 'string' ? null
        : {name: q.name, generation: body.generation, item, columns: ['v'], rows: [[item]], row_count: 1}).filter(Boolean);
      if (body.queries.every(q => typeof q === 'string')) {
        return ['stream', lines.concat([{done: true, generation: body.generation}])];
      }
      let open = null;
      const gate = new Promise(r => { open = r; });
      gates.push(() => { open(); finished += 1; });
      return ['stream', [{wait: gate}, ...lines, {done: true, generation: body.generation}]];
    }};
    const Agnes = load();
    await settle();
    const accounts = Array.from({length: 85}, (_, i) => '00000000-0000-0000-0000-' + String(i).padStart(12, '0'));
    let answered = 0;
    for (let i = 0; i < 20; i++) {
      Agnes.run('q' + i, {params: {accounts}}).then(() => { answered += 1; }, () => {});
    }
    const due = () => timers.some(t => t.kind === 'timeout' && !t.cleared && !t.ran && t.due <= clock);
    const drain = async () => { let guard = 0; while (guard++ < 20 && due() && await runNext()) { } await settle(); };
    const started = () => count('POST /query') - 1;
    let most = 0;
    await drain();
    most = Math.max(most, started() - finished);
    let released = 0;
    while (released < gates.length && released < 20) {
      gates[released]();
      released += 1;
      await settle();
      await drain();
      most = Math.max(most, started() - finished);
    }
    return {answered, requests: started(), most};
  },

  async a_refresh_waits_for_a_free_direct_slot() {
    routes = {'GET /': [[200, {...MANIFEST[1], direct: true}]]};
    const gates = [];
    routes['POST /query'] = {get length() { return 2; }, shift: () => {
      const body = JSON.parse(calls[calls.length - 1].body);
      if (body.queries.every(q => typeof q === 'string')) {
        return ['stream', body.queries.map(name => ({name, generation: body.generation, columns: ['v'], rows: [['open']], row_count: 1}))
          .concat([{done: true, generation: body.generation}])];
      }
      let open = null;
      const gate = new Promise(r => { open = r; });
      gates.push(open);
      return ['stream', [{wait: gate}].concat(body.queries.map((q, item) =>
        ({name: q.name, generation: body.generation, item, columns: ['v'], rows: [['run']], row_count: 1})),
        [{done: true, generation: body.generation}])];
    }};
    const Agnes = load();
    await settle();
    Agnes.run('a', {filters: {c: ['CZ']}});
    await runNext();
    Agnes.run('b', {filters: {c: ['CZ']}});
    await runNext();
    await settle();
    let refreshed = null;
    Agnes.refresh().then(r => { refreshed = r.status; }, e => { refreshed = e.code; });
    await settle();
    const whileFull = {posts: count('POST /query'), refreshed};
    gates[0]();
    await settle();
    let guard = 0;
    while (guard++ < 5 && timers.some(t => t.kind === 'timeout' && !t.cleared && !t.ran && t.due <= clock) && await runNext()) { }
    await settle();
    const afterOne = {posts: count('POST /query'), refreshed};
    gates[1]();
    await settle();
    return {whileFull, afterOne, last: JSON.parse(calls.filter(c => c.key === 'POST /query').slice(-1)[0].body).queries};
  },

  async a_refused_filter_fails_only_its_own_variant() {
    routes = {'GET /': [[200, {...MANIFEST[1], direct: true}]], 'POST /query': [
      ['stream', [{done: true, generation: 1}]],
      ['stream', [{name: 'a', generation: 2, item: 1, error: {code: 'filter_not_allowed', status: 403, message: 'no region'}},
        {name: 'a', generation: 2, item: 0, columns: ['v'], rows: [['channel']], row_count: 1}, {done: true, generation: 2}]]]};
    const Agnes = load();
    await settle();
    const seen = {};
    const keep = label => [r => { seen[label] = r.rows[0][0]; }, e => { seen[label] = [e.code, e.status]; }];
    Agnes.run('a', {filters: {channel: ['web']}}).then(...keep('channel'));
    Agnes.run('a', {filters: {region: ['EU']}}).then(...keep('region'));
    await runNext();
    await settle();
    Agnes.run('a', {filters: {channel: ['web']}}).then(...keep('again'));
    await settle();
    return {seen, posts: count('POST /query')};
  },

  async a_kpi_target_refused_directly_falls_back_to_its_unfiltered_target() {
    routes = {'GET /': [[200, {mode: 'viewer', direct: true, can_refresh: true, refresh_min_interval_s: 3600,
      queries: [{name: 'a', reader_filters: ['region']}, {name: 'b', reader_filters: ['region']}]}]],
      'POST /query': [['stream', [{name: 'a', generation: 1, columns: ['value'], rows: [[5]], row_count: 1},
        {name: 'b', generation: 1, columns: ['value'], rows: [[10]], row_count: 1}, {done: true, generation: 1}]],
        ['stream', [{name: 'b', generation: 2, item: 1, error: {code: 'filter_not_allowed', status: 403, message: 'no region'}},
          {name: 'a', generation: 2, item: 0, columns: ['value'], rows: [[2]], row_count: 1}, {done: true, generation: 2}]]]};
    const defined = loadComponents();
    await settle();
    const kpi = new defined['agnes-kpi']();
    kpi.setAttribute('query', 'a');
    kpi.setAttribute('value', 'value');
    kpi.setAttribute('target-query', 'b');
    kpi.setAttribute('target-value', 'value');
    kpi.connectedCallback();
    await settle();
    kpi.applyFilter('region', ['EU']);
    await settle();
    await runNext();
    await settle();
    const results = (kpi._results || []).map(r => ({ok: r.ok, rows: r.rows, unaffected: !!r.unaffected, code: r.code || null}));
    return {results, posts: count('POST /query')};
  },

  async a_query_wide_refusal_clears_kept_variants_and_holds_back_older_successes() {
    const outcomes = {};
    const ok = (generation, item, value) => ({name: 'a', generation, item, columns: ['v'], rows: [[value]], row_count: 1});
    for (const [code, status] of [['feature_disabled', 404], ['invalid_queries', 422]]) {
      calls.length = 0;
      delete window.Agnes;
      routes = {'GET /': [[200, {...MANIFEST[1], direct: true}]], 'POST /query': [
        ['stream', [{done: true, generation: 1}]],
        ['stream', [ok(2, 0, 'cz'), {done: true, generation: 2}]],
        ['stream', [{name: 'a', generation: 3, item: 1, error: {code, status, message: 'refused'}}, ok(3, 0, 'de'),
          {done: true, generation: 3}]],
        ['stream', [ok(4, 0, 'cz fresh'), {done: true, generation: 4}]]]};
      const Agnes = load();
      await settle();
      const seen = {};
      const keep = label => [r => { seen[label] = r.rows[0][0]; }, e => { seen[label] = e.code; }];
      Agnes.run('a', {filters: {c: ['CZ']}}).then(...keep('cz'));
      await runNext();
      await settle();
      Agnes.run('a', {filters: {c: ['DE']}}).then(...keep('de'));
      Agnes.run('a', {filters: {c: ['FR']}}).then(...keep('fr'));
      await runNext();
      await settle();
      Agnes.run('a', {filters: {c: ['CZ']}}).then(...keep('again'));
      await runNext();
      await settle();
      outcomes[code] = {seen, posts: count('POST /query')};
    }
    return outcomes;
  },

  async a_refused_filter_clears_kept_variants_but_a_value_refusal_does_not() {
    const outcomes = {};
    const ok = (generation, value) => ({name: 'a', generation, item: 0, columns: ['v'], rows: [[value]], row_count: 1});
    for (const [label, code, status] of [['dimension', 'filter_not_allowed', 403], ['value', 'invalid_filters', 422]]) {
      calls.length = 0;
      delete window.Agnes;
      routes = {'GET /': [[200, {...MANIFEST[1], direct: true}]], 'POST /query': [
        ['stream', [{done: true, generation: 1}]],
        ['stream', [ok(2, 'cz'), {done: true, generation: 2}]],
        ['stream', [{name: 'a', generation: 3, item: 0, error: {code, status, message: 'refused'}}, {done: true, generation: 3}]],
        ['stream', [ok(4, 'cz fresh'), {done: true, generation: 4}]]]};
      const Agnes = load();
      await settle();
      const seen = {};
      const keep = key => [r => { seen[key] = r.rows[0][0]; }, e => { seen[key] = e.code; }];
      Agnes.run('a', {filters: {c: ['CZ']}}).then(...keep('cz'));
      await runNext();
      await settle();
      Agnes.run('a', {filters: {c: ['FR']}}).then(...keep('fr'));
      await runNext();
      await settle();
      Agnes.run('a', {filters: {c: ['CZ']}}).then(...keep('again'));
      await runNext();
      await settle();
      outcomes[label] = {seen, posts: count('POST /query')};
    }
    return outcomes;
  },

  async direct_runs_key_relative_dates_by_the_day_they_were_asked() {
    clock = 86400000 - 5000;
    let release = null;
    const held = new Promise(r => { release = r; });
    routes = {'GET /': [[200, {...MANIFEST[1], direct: true, refresh_min_interval_s: 172800}]],
      'POST /token': [[200, {token: 'tok1', expires_in: 900}]], 'POST /query': [
        ['stream', [{done: true, generation: 1}]],
        ['stream', [{wait: held}, {name: 'a', generation: 2, item: 0, columns: ['v'], rows: [['yesterday']], row_count: 1},
          {done: true, generation: 2}]],
        ['stream', [{name: 'a', generation: 3, item: 0, columns: ['v'], rows: [['today']], row_count: 1}, {done: true, generation: 3}]]]};
    const Agnes = load();
    await settle();
    let first = null;
    let second = null;
    Agnes.run('a', {params: {from: {days_ago: 1}}}).then(r => { first = r.rows[0][0]; });
    await runNext();
    clock += 10000;
    release();
    await settle();
    Agnes.run('a', {params: {from: {days_ago: 1}}}).then(r => { second = r.rows[0][0]; });
    await runNext();
    await settle();
    return {first, second, posts: count('POST /query')};
  },

  async clearing_a_widgets_filter_supersedes_its_filtered_run() {
    let release = null;
    const held = new Promise(r => { release = r; });
    routes = {'GET /': [[200, {...MANIFEST[1], direct: true}]], 'POST /query': [
      ['stream', [{name: 'a', generation: 1, columns: ['v'], rows: [['default']], row_count: 1},
        {name: 'b', generation: 1, columns: ['v'], rows: [['b']], row_count: 1}, {done: true, generation: 1}]],
      ['stream', [{wait: held}, {name: 'a', generation: 2, item: 0, columns: ['v'], rows: [['filtered']], row_count: 1},
        {done: true, generation: 2}]],
      ['stream', [{name: 'a', generation: 3, item: 0, columns: ['v'], rows: [['again']], row_count: 1}, {done: true, generation: 3}]]]};
    const Agnes = load();
    await settle();
    let filtered = null;
    Agnes.run('a', {filters: {c: ['CZ']}, scope: 'w1'}).then(r => { filtered = r.rows[0][0]; }, e => { filtered = e.code; });
    await runNext();
    const shown = (await Agnes.data('a', undefined, 'w1')).rows[0][0];
    await settle();
    release();
    await settle();
    const later = Agnes.run('a', {filters: {c: ['CZ']}});
    await runNext();
    const again = (await later).rows[0][0];
    return {filtered, shown, again, cancelled: cancelledReads.length, posts: count('POST /query')};
  },

  async a_busy_direct_run_retries_once_then_fails_without_the_runs_route() {
    const outcomes = {};
    const ok = ['stream', [{name: 'a', generation: 3, item: 0, columns: ['v'], rows: [['ok']], row_count: 1}, {done: true, generation: 3}]];
    for (const [label, answers] of [['recovers', [[429, {error: 'direct_open_busy'}], ok]], ['stays', [[429, {error: 'direct_open_busy'}]]]]) {
      calls.length = 0;
      delete window.Agnes;
      routes = {'GET /': [[200, {...MANIFEST[1], direct: true}]], 'POST /query': [['stream', [{done: true, generation: 1}]], ...answers],
        'POST /a/runs': [[200, {run_key: 'k', status: 'ready', columns: ['v'], rows: [['legacy']]}]]};
      const Agnes = load();
      await settle();
      let a = null;
      Agnes.run('a', {filters: {c: ['CZ']}}).then(r => { a = r.rows[0][0]; }, e => { a = e.code; });
      for (let i = 0; i < 3; i++) { await runNext(); }
      await settle();
      outcomes[label] = {a, posts: count('POST /query'), legacy: count('POST /a/runs')};
    }
    return outcomes;
  },

  async a_direct_kpi_draws_the_chips_its_lines_carry() {
    const verified = {status: 'verified', reason: null, kind: 'metric', data_mode: 'viewer', result_id: null};
    const narrowed = {...verified, status: 'verified_narrowed'};
    routes = {'GET /': [[200, {mode: 'viewer', direct: true, can_refresh: true, refresh_min_interval_s: 3600,
      queries: [{name: 'a', reader_filters: ['region']}]}]],
      'POST /query': [['stream', [{name: 'a', generation: 1, columns: ['value'], rows: [[5]], row_count: 1,
        verification: verified}, {done: true, generation: 1}]],
        ['stream', [{name: 'a', generation: 2, item: 0, columns: ['value'], rows: [[2]], row_count: 1,
          filters: {filters: {region: ['EU']}, time_range: null}, verification: narrowed}, {done: true, generation: 2}]]]};
    return {...await kpiChips(), posts: count('POST /query'), legacy: count('POST /a/runs')};
  },

  async a_runs_route_kpi_draws_the_chips_its_answers_carry() {
    const verified = {status: 'verified', reason: null, kind: 'metric', data_mode: 'viewer', result_id: 's1'};
    const narrowed = {...verified, status: 'verified_narrowed', result_id: 'r1'};
    routes = {'GET /': [[200, {mode: 'viewer', can_refresh: true, refresh_min_interval_s: 3600,
      queries: [{name: 'a', reader_filters: ['region']}]}]],
      'GET /a': [[200, {columns: ['value'], rows: [[5]], verification: verified}]],
      'POST /a/runs': [[200, {run_key: 'k', status: 'ready', columns: ['value'], rows: [[2]],
        filters: {filters: {region: ['EU']}, time_range: null}, verification: narrowed}]]};
    return {...await kpiChips(), posts: count('POST /query'), legacy: count('POST /a/runs')};
  },

  async without_the_direct_flag_a_run_keeps_the_runs_route() {
    routes = {'GET /': [MANIFEST], 'POST /a/runs': [[200, {run_key: 'k', status: 'ready', columns: ['v'], rows: [['legacy']]}]]};
    const Agnes = load();
    await settle();
    const rows = (await Agnes.run('a', {filters: {c: ['CZ']}, scope: 'w1'})).rows;
    return {rows, posts: count('POST /query'), legacy: count('POST /a/runs'), direct: Agnes.runsDirect('a'),
      body: JSON.parse(calls.find(c => c.key === 'POST /a/runs').body)};
  },

  async a_local_change_of_what_a_card_shows_moves_the_generation() {
    routes = {
      'GET /': [[200, {mode: 'shared', queries: [{name: 'a', parameters: []}]}]],
      'GET /a': [[200, {columns: ['value'], rows: [[5]]}]],
    };
    const defined = loadComponents();
    await settle();
    const kpi = new defined['agnes-kpi']();
    kpi.setAttribute('query', 'a');
    kpi.setAttribute('value', 'value');
    kpi.connectedCallback();
    await settle();
    const before = window.Agnes.settled().generation;
    const steady = window.Agnes.settled().generation;
    kpi.applyFilter('region', ['EU']);
    await settle();
    const after = window.Agnes.settled().generation;
    return {steady: steady === before, moved: after > before};
  },

  async filter_options_on_a_withheld_snapshot_are_a_failed_query() {
    const withheld = [200, {columns: [], row_count: null, last_error: 'snapshot_unavailable'}];
    routes = {'GET /': [[200, {mode: 'shared', queries: [{name: 'regions'}]}]], 'GET /regions': [withheld]};
    const defined = loadComponents();
    await settle();
    const filter = new defined['agnes-filter']();
    filter.setAttribute('options-query', 'regions');
    filter.setAttribute('dimension', 'region');
    filter.connectedCallback();
    await settle();
    return window.Agnes.settled().queries.map(q => [q.name, q.state, q.reason]);
  },

  async a_request_that_lands_moves_the_generation() {
    let release = null;
    routes = {
      'GET /': [[200, {mode: 'shared', queries: [{name: 'a'}]}]],
      'GET /a': [['defer', new Promise(r => { release = r; })]],
    };
    const Agnes = load();
    await settle();
    Agnes.data('a');
    await settle();
    const pending = Agnes.settled();
    release([200, {columns: ['n'], rows: [[1]]}]);
    await settle();
    const landed = Agnes.settled();
    return {pending: pending.queries[0].state, landed: landed.queries[0].state, moved: landed.generation > pending.generation};
  },

  async a_failed_manifest_resync_shows_in_the_settled_state() {
    routes = {'GET /': [[200, {mode: 'shared', queries: [{name: 'a'}]}]], 'POST /token': [[200, {token: 'tok1', expires_in: 900}]]};
    loadComponents();
    await settle();
    const first = window.Agnes.settled();
    routes['GET /'] = [[404, {error: 'no_such_artifact'}]];
    (docListeners['agnes:data-sync'] || []).forEach(fn => fn({type: 'agnes:data-sync'}));
    await settle();
    const later = window.Agnes.settled();
    return {first: first.manifest.state, later: later.manifest, moved: later.generation > first.generation,
      marked: calls.every(c => c.runtime === '1')};
  },

  async a_manifest_reload_in_flight_is_pending_and_a_stale_answer_is_ignored() {
    let releaseOld = null;
    routes = {'GET /': [[200, {mode: 'shared', queries: [{name: 'a'}]}]], 'POST /token': [[200, {token: 'tok1', expires_in: 900}]]};
    loadComponents();
    await settle();
    routes['GET /'] = [['defer', new Promise(r => { releaseOld = r; })]];
    (docListeners['agnes:data-sync'] || []).forEach(fn => fn({type: 'agnes:data-sync'}));
    await settle();
    const during = window.Agnes.settled();
    routes['GET /'] = [[404, {error: 'no_such_artifact'}]];
    routes['POST /refresh'] = [[200, {refreshed: false}]];
    window.Agnes.refresh().catch(() => null);
    await settle();
    releaseOld([200, {mode: 'shared', queries: [{name: 'a'}]}]);
    await settle();
    const later = window.Agnes.settled();
    return {during: [during.settled, during.manifest.state], later: later.manifest.state,
      progressMarked: calls.filter(c => c.key.indexOf('fetch-progress') >= 0).some(c => c.runtime === '1')};
  },

  async settled_reports_a_refused_credential() {
    const refused = [403, {error: 'principal_not_supported'}];
    routes = {'GET /': [refused], 'GET /a': [refused], 'POST /token': [refused]};
    const defined = loadComponents();
    await settle();
    const kpi = new defined['agnes-kpi']();
    kpi.setAttribute('query', 'a');
    kpi.setAttribute('value', 'value');
    kpi.connectedCallback();
    await settle();
    const state = window.Agnes.settled();
    return {settled: state.settled, manifest: state.manifest, queries: state.queries.map(q => [q.name, q.state, q.reason])};
  },

  async filtered_cards_mark_the_result_they_drew() {
    const run = (key, rows, id, month) => [200, {run_key: key, status: 'ready', columns: ['value'], rows, result_id: id,
      filters: {params: {from: month + '-01', to: month + '-28'}}}];
    routes = {
      'GET /': [[200, {mode: 'shared', queries: [{name: 'a', parameters: [{name: 'from', type: 'date'}, {name: 'to', type: 'date'}]}]}]],
      'GET /a': [[200, {columns: ['value'], rows: [[5]], result_id: 's1'}]],
      'POST /a/runs': [run('k1', [[7]], 'r1', '2026-08'), run('k2', [[9]], 'r2', '2026-09')],
      'POST /token': [[200, {token: 'tok1', expires_in: 900}]],
    };
    const defined = loadComponents();
    await settle();
    const make = () => {
      const kpi = new defined['agnes-kpi']();
      kpi.setAttribute('query', 'a');
      kpi.setAttribute('value', 'value');
      kpi.connectedCallback();
      return kpi;
    };
    const find = (el, cls) => el.className === cls ? el : el.children.map(c => find(c, cls)).find(Boolean) || null;
    const plain = make(), august = make(), september = make();
    await settle();
    august.applyRange({last_days: 30});
    await settle();
    september.applyRange({last_days: 60});
    await settle();
    const marks = kpi => {
      const value = find(kpi, 'agnes-value');
      return {query: value.attrs['data-agnes-query'], result: value.attrs['data-agnes-result'] || null,
        field: value.attrs['data-agnes-column'], format: value.attrs['data-agnes-format'],
        source: value.attrs['data-agnes-source'], keyField: value.attrs['data-agnes-key-field'] || null};
    };
    return {plain: marks(plain), august: marks(august), september: marks(september)};
  },

  async trace_lists_visible_bound_cells_without_values() {
    routes = {'GET /': [[200, {mode: 'shared', queries: [{name: 'revenue'}]}]],
      'GET /revenue': [[200, {columns: ['region', 'amount'], rows: [[42, 1200], ['EU', 800]], result_id: 's1'}]]};
    const Agnes = load();
    await settle();
    class Node {
      constructor(tag, attrs, text, shown) {
        this.tagName = tag.toUpperCase(); this.attrs = attrs || {}; this.children = []; this.parentElement = null;
        this.nodeType = 1; this.innerText = text || ''; this.shown = shown !== false; this.id = this.attrs.id || '';
      }
      add(child) { child.parentElement = this; this.children.push(child); return child; }
      get previousElementSibling() {
        const siblings = this.parentElement ? this.parentElement.children : [];
        return siblings[siblings.indexOf(this) - 1] || null;
      }
      getAttribute(k) { return k in this.attrs ? String(this.attrs[k]) : null; }
      hasAttribute(k) { return k in this.attrs; }
      setAttribute(k, v) { this.attrs[k] = String(v); }
      removeAttribute(k) { delete this.attrs[k]; }
      matches(sel) {
        return sel.split(',').some(one => one[0] === '#' ? this.id === one.slice(1) : one.trim().slice(1, -1) in this.attrs);
      }
      closest(sel) { for (let n = this; n; n = n.parentElement) { if (n.matches(sel)) { return n; } } return null; }
      contains(other) { for (let n = other; n; n = n.parentElement) { if (n === this) { return true; } } return false; }
      querySelectorAll(sel) {
        const out = [];
        const walk = n => n.children.forEach(c => { if (c.matches(sel)) { out.push(c); } walk(c); });
        walk(this);
        return out;
      }
      querySelector(sel) { return this.querySelectorAll(sel)[0] || null; }
      getClientRects() { let n = this; while (n) { if (!n.shown) { return []; } n = n.parentElement; } return [{}]; }
    }
    const body = new Node('body');
    const root = body.add(new Node('div', {id: 'rev', 'data-agnes-query': 'revenue', 'data-agnes-result': 's1',
      'data-agnes-key-field': 'region', 'data-agnes-source': 'component'}));
    const table = root.add(new Node('table'));
    const first = table.add(new Node('tr', {'data-agnes-key': '42', 'data-agnes-key-type': 'number'}));
    const priced = first.add(new Node('td', {'data-agnes-column': 'amount', 'data-agnes-format': 'number'}, '1,200'));
    const second = table.add(new Node('tr', {'data-agnes-key': 'EU'}, '', false));
    second.add(new Node('td', {'data-agnes-column': 'amount', 'data-agnes-format': 'number'}, '800'));
    const blank = table.add(new Node('tr', {'data-agnes-key': ''}, '', false));
    const unnamed = blank.add(new Node('td', {'data-agnes-column': 'amount'}, '5'));
    body.add(new Node('div', {'data-agnes-query': 'revenue'}, 'chart'));
    const card = body.add(new Node('p', {}, ''));
    Agnes.bind(card, 'revenue', null, {field: 'amount', format: 'currency', result: 'not a result id'});
    card.innerText = '$ 1,200.00';
    document.querySelectorAll = sel => body.querySelectorAll(sel);
    document.querySelector = sel => body.querySelector(sel);
    Agnes.settled();
    const all = Agnes.trace();
    const scoped = Agnes.trace({selector: '#rev'});
    const capped = Agnes.trace({max_elements: 1});
    const picked = Agnes.trace({element: priced}).elements[0];
    const roots = Agnes.trace({selector: '[data-agnes-query]'}).total;
    const empty = Agnes.trace({element: unnamed}).elements[0];
    return {all, scoped: scoped.elements.length, capped: [capped.elements.length, capped.total, capped.truncated],
      generation: all.generation === Agnes.settled().generation, picked: picked.selector, emptyKey: empty.key, roots};
  },

  async the_render_trace_skips_hidden_ancestors_and_cells_outside_the_screenshot() {
    class Node {
      constructor(tag, attrs, text, style, rect) {
        this.tagName = tag.toUpperCase(); this.attrs = attrs || {}; this.children = []; this.parentElement = null;
        this.nodeType = 1; this.innerText = text || ''; this.id = this.attrs.id || '';
        this.style = Object.assign({display: 'block', visibility: 'visible', opacity: '1'}, style || {});
        this.rect = rect || {left: 10, top: 10, width: 50, height: 20};
      }
      add(child) { child.parentElement = this; this.children.push(child); return child; }
      get previousElementSibling() { const s = this.parentElement ? this.parentElement.children : []; return s[s.indexOf(this) - 1] || null; }
      getAttribute(k) { return k in this.attrs ? String(this.attrs[k]) : null; }
      hasAttribute(k) { return k in this.attrs; }
      matches(sel) { return sel.split(',').some(one => one.trim() === '*' || one.trim().slice(1, -1) in this.attrs); }
      closest(sel) { for (let n = this; n; n = n.parentElement) { if (n.matches(sel)) { return n; } } return null; }
      contains(o) { for (let n = o; n; n = n.parentElement) { if (n === this) { return true; } } return false; }
      querySelectorAll(sel) { const out = []; const walk = n => n.children.forEach(c => { if (c.matches(sel)) { out.push(c); } walk(c); }); walk(this); return out; }
      querySelector(sel) { return this.querySelectorAll(sel)[0] || null; }
      getClientRects() { for (let n = this; n; n = n.parentElement) { if (n.style.display === 'none') { return []; } } return [this.rect]; }
      getBoundingClientRect() { return Object.assign({}, this.rect); }
    }
    const body = new Node('body');
    const cut = body.add(new Node('span', {'data-agnes-query': 'q', 'data-agnes-column': 'value', 'data-multi': ''}, '120', {overflowX: 'hidden', textOverflow: 'ellipsis'}));
    cut.scrollWidth = 200;
    cut.clientWidth = 50;
    const outer = body.add(new Node('div', {'data-multi': ''}));
    outer.add(new Node('span', {'data-multi': '', 'data-agnes-query': 'q', 'data-agnes-column': 'value'}, '7'));
    const root = body.add(new Node('div', {id: 'k', 'data-agnes-query': 'q', 'data-agnes-source': 'component', 'data-agnes-result': 'r1'}));
    root.add(new Node('div', {'data-agnes-column': 'value', 'data-agnes-format': 'number'}, '120'));
    const faded = body.add(new Node('div', {}, '', {opacity: '0'}));
    faded.add(new Node('span', {'data-agnes-query': 'q', 'data-agnes-column': 'value'}, '999'));
    body.add(new Node('span', {'data-agnes-query': 'q', 'data-agnes-column': 'value'}, '777', {}, {left: 10, top: 5000, width: 50, height: 20}));
    const decorated = body.add(new Node('span', {'data-agnes-query': 'q', 'data-agnes-column': 'value'}, '120'));
    decorated.pseudo = {'::after': {content: '"e9"'}};
    body.add(new Node('span', {'data-agnes-query': 'q', 'data-agnes-column': 'value'}, '120', {clipPath: 'inset(50%)'}));
    const clipping = body.add(new Node('div', {}, '', {clipPath: 'inset(50%)'}));
    clipping.add(new Node('span', {'data-agnes-query': 'q', 'data-agnes-column': 'value'}, '120'));
    const turned = body.add(new Node('div', {}, '', {transform: 'matrix(0, 0, -0.707107, 0.707107, 0, 0)'}));
    turned.add(new Node('span', {'data-agnes-query': 'q', 'data-agnes-column': 'value'}, '120'));
    const suffixed = body.add(new Node('span', {'data-agnes-query': 'q', 'data-agnes-column': 'value'}, '120'));
    suffixed.add(new Node('span', {id: 'suffix'})).pseudo = {'::after': {content: '"e9"'}};
    const pictured = body.add(new Node('span', {'data-agnes-query': 'q', 'data-agnes-column': 'value'}, '120'));
    pictured.add(new Node('img', {}));
    const flat = body.add(new Node('div', {}, '', {transform: 'matrix3d(1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 0, 0, 0, 0, 0, 1)'}));
    flat.add(new Node('span', {'data-agnes-query': 'q', 'data-agnes-column': 'value'}, '120'));
    const lifted = body.add(new Node('div', {}, '', {transform: 'matrix3d(1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 5, 1)'}));
    lifted.add(new Node('span', {'data-agnes-query': 'q', 'data-agnes-column': 'value'}, '120'));
    body.add(new Node('span', {'data-agnes-query': 'q', 'data-agnes-column': 'value'}, '120', {mask: '50% 50%', maskImage: 'none'}));
    const still = body.add(new Node('div', {'data-agnes-dataset': 'plan', 'data-agnes-source': 'static'}));
    still.add(new Node('b', {'data-agnes-column': 'target'}, '50'));
    const world = {
      document: {querySelectorAll: s => body.querySelectorAll(s), querySelector: s => body.querySelector(s)},
      window: {scrollX: 0, scrollY: 0, innerWidth: 1280, innerHeight: 800},
      getComputedStyle: (n, pseudo) => (pseudo ? (n.pseudo || {})[pseudo] || {content: 'none'} : n.style), CSS: {escape: v => v}, Intl, options: {max_elements: 50, clip: null, selector: null}
    };
    const all = vm.runInNewContext('(' + TRACE_DOM + ')(options)', world);
    world.options = {max_elements: 50, clip: null, selector: '[data-multi]'};
    const multi = vm.runInNewContext('(' + TRACE_DOM + ')(options)', world);
    return {all, multi: multi.elements.map(e => e.text)};
  },

  async a_keyless_table_marks_each_row_position() {
    routes = {'GET /': [[200, {mode: 'shared', queries: [{name: 'a'}]}]],
      'GET /a': [[200, {columns: ['country', 'sales'], rows: [['FR', 10], ['DE', 20]], result_id: 's1'}]]};
    const defined = loadComponents();
    await settle();
    const table = new defined['agnes-table']();
    table.setAttribute('query', 'a');
    table.connectedCallback();
    await settle();
    const rows = [];
    const walk = el => { if (el.tagName === 'TR' && el.children.some(c => c.tagName === 'TD')) { rows.push(el.attrs['data-agnes-row']); } el.children.forEach(walk); };
    walk(table);
    return rows;
  },

  async a_table_keeps_an_empty_key_apart_from_a_missing_one() {
    routes = {'GET /': [[200, {mode: 'shared', queries: [{name: 'a'}]}]],
      'GET /a': [[200, {columns: ['id', 'value'], rows: [['', 10], [null, 20]], result_id: 's1'}]]};
    const defined = loadComponents();
    await settle();
    const table = new defined['agnes-table']();
    table.setAttribute('query', 'a');
    table.setAttribute('key', 'id');
    table.connectedCallback();
    await settle();
    const rows = [];
    const walk = el => { if (el.tagName === 'TR' && el.children.some(c => c.tagName === 'TD')) { rows.push(el.attrs); } el.children.forEach(walk); };
    walk(table);
    return rows.map(attrs => ('data-agnes-key' in attrs ? attrs['data-agnes-key'] : null));
  },

  async returned_rows_are_copies_of_the_retained_result() {
    routes = {'GET /': [[200, {mode: 'shared', queries: [{name: 'a'}]}]],
      'GET /a': [[200, {columns: ['value'], rows: [[120]], result_id: 's1', verification: {status: 'unverified'}}]]};
    const Agnes = load();
    await settle();
    const first = await Agnes.data('a');
    first.rows[0][0] = 999;
    first.verification.status = 'verified';
    const kept = await Agnes.verification('a');
    kept.status = 'verified';
    const again = await Agnes.verification('a');
    return {verification: kept.status === 'verified' && again.status, reads: count('GET /a')};
  },
});

scenarios[SCENARIO]().then(r => console.log(JSON.stringify(r)), e => { console.error(e); process.exit(1); });
"""


def _run(scenario: str) -> dict:
    node = shutil.which("node")
    if not node:
        pytest.skip("Node is needed to execute the live-data helper")
    script = (
        _HARNESS.replace("__SOURCE__", json.dumps(str(HELPER)))
        .replace("__COMPONENTS__", json.dumps(str(COMPONENTS)))
        .replace("__SCENARIO__", json.dumps(scenario))
        .replace("__TRACE_DOM__", json.dumps(_trace_dom_js()))
    )
    run = subprocess.run([node, "-"], input=script, capture_output=True, text=True, timeout=20, check=False)
    assert run.returncode == 0, run.stderr
    return json.loads(run.stdout.strip().splitlines()[-1])


def _trace_dom_js() -> str:
    import importlib.util

    spec = importlib.util.spec_from_file_location(
        "render_driver_trace", Path(__file__).parents[1] / "services/render/render_driver.py"
    )
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.TRACE_DOM_JS


def test_bind_marks():
    kept = _run("refresh_on_open")
    assert kept["during"] == {"a": "old", "refreshing": True, "asked": 1}
    assert kept["oldest"] == "1969-12-31T23:58:00+00:00" and kept["due"] is True and kept["notComputed"] == ["b"]
    assert kept["joined"] == kept["total"] == 1 and kept["readFirst"] is True
    assert kept["after"] == "new" and kept["cold"] == "b"
    late = _run("late_read_after_open_refresh")
    assert late == {"painted": ["new", "new"], "cached": "new", "reads": 1, "refreshes": 1}
    plain = _run("plain_refresh_on_open")
    assert plain["refreshes"] == 1 and plain["due"] is True and plain["painted"][0] == "old"
    assert plain["painted"][-1] == "new"
    assert _run("plain_not_due_on_open") == {"refreshes": 0}
    assert _run("earlier_day_dropped_refreshes_once") == {"shown": "today", "refreshes": 1}
    assert _run("screen_tick_refreshes_a_due_viewer_result") == {"before": 0, "refreshes": 1, "last": "new"}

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

    refused = _run("a_refusal_drops_delivered_progressive_entries")
    assert refused == {"delivered": [["new"]], "blocked": "audience_exceeded", "after": "audience_exceeded", "reads": 1}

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


def test_a_direct_open_streams_every_query_in_one_request_and_falls_back_only_when_unavailable():
    opened = _run("direct_open_streams_every_query_in_one_request")
    assert opened["beforeLast"] == {"order": ["b"], "refreshing": True}
    assert (
        opened["order"] == ["b", "a"] and opened["got"] == {"a": [["a"]], "b": [["b"]]} and opened["again"] == [["a"]]
    )
    assert opened["body"] == {"queries": ["a", "b"], "generation": 1} and opened["summary"] == "done"
    assert (opened["posts"], opened["snapshots"], opened["refreshes"]) == (1, 0, 0)
    assert opened["notComputed"] == [] and opened["refreshedAt"] == "2026-12-03T08:00:01+00:00"

    fallback = _run("direct_open_falls_back_only_when_unavailable")
    assert fallback["unavailable"] == {"a": "legacy", "refreshes": 1, "posts": 1}
    assert fallback["network"] == {"a": "legacy", "refreshes": 1, "posts": 1}
    assert fallback["other404"] == {"a": "not_found", "refreshes": 0, "posts": 1}
    assert fallback["held"] == {"a": "code_review_flagged", "refreshes": 0, "posts": 1}
    assert fallback["busy"] == {"a": "legacy", "refreshes": 1, "posts": 1}
    assert fallback["brokenBeforeBytes"] == {"a": "legacy", "refreshes": 1, "posts": 1}
    assert fallback["brokenAfterBytes"] == {"a": "a", "refreshes": 0, "posts": 1}

    broken = _run("direct_open_without_done_fails_the_rest_and_a_refusal_clears_kept_rows")
    assert broken["first"] == ["a", "live_data_stream_broken"]
    assert broken["failedRefresh"] == "code_review_flagged" and broken["afterRefusal"] == "code_review_flagged"
    assert (broken["posts"], broken["refreshes"]) == (2, 0)

    unsupported = _run("direct_open_hands_an_unsupported_query_to_the_refresh")
    assert unsupported == {"rows": ["legacy", "b"], "posts": 1, "refreshes": 1}

    assert _run("without_the_direct_flag_the_page_keeps_the_refresh") == {"a": "snap", "posts": 0, "reads": 1}

    prepared = _run("direct_open_shows_prepared_rows_while_the_stream_runs")
    assert prepared == {"before": "prepared", "after": "fresh", "progressed": ["a", "b"], "posts": 1, "reads": 0}

    refused = _run("direct_open_keeps_a_connection_refusal_for_the_status_bar")
    assert (refused["failed"], refused["withheld"]) == ("input_needs_connection", ["a"]), refused
    assert (refused["a"]["kind"], refused["a"]["source_id"], refused["b"]) == ("needs_connection", "src-gh", None)
    assert [(r["query"], r["kind"], r["connect_url"]) for r in refused["refusals"]] == [
        ("a", "needs_connection", refused["a"]["connect_url"])
    ]


def test_a_query_over_its_row_cap_rejects_alone_with_its_message_and_drops_its_cached_numbers():
    message = "query 'a' returns more than 5 rows; live data is never shown in part"
    bytes_message = (
        "query 'a' reached the 200 byte result limit before it was complete; live data is never shown in part"
    )
    expected = {
        "failed": {"code": "row_cap_exceeded", "message": message, "status": 422},
        "verification": "row_cap_exceeded",
        "sibling": [[2]],
        "seeded": "row_cap_exceeded",
        "seedReads": 0,
        "tooLarge": {"code": "result_too_large", "message": bytes_message},
        "kpi": True,
        "disconnected": False,
        "renewals": 0,
    }
    result = _run("row_cap_refusal")
    assert result == expected
    assert _run("an_unlisted_query_is_refused_without_asking_the_server") == {
        "refused": {"code": "no_such_query", "status": 404, "body": "no_such_query"},
        "asked": 0,
    }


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
    assert result["can_refresh"] is False and result["can_filter"] is False
    assert result["polling"] == 0  # live() polling stopped
    assert "agnes:data-disconnected" in result["events"]
    assert _run("password_set_disconnects") == {
        "error": "password_required",
        "disconnected": True,
        "renewals": 0,
        "reads": 1,
    }


def test_prepared_rows_are_never_served_after_an_audience_refusal():
    early = _run("prepared_rows_are_asked_with_the_early_manifest")
    assert early == {
        "pending": {"manifest": 1, "prepared": 1},
        "rows": [[7]],
        "manifests": 1,
        "prepared": 1,
        "reads": 0,
    }
    assert _run("a_blocked_early_manifest_is_asked_again") == {
        "rows": [[7]],
        "unknown": "no_such_query",
        "manifests": 1,
        "prepared": 1,
        "reads": 0,
    }
    result = _run("prepared_rows_are_dropped_on_a_refusal")
    assert result["shownAt"] == "2026-12-02T06:12:00Z"
    assert result["bySibling"] == "audience_exceeded"
    assert result["after"] == "audience_exceeded"
    assert result["preparedAfter"] is None
    reused = _run("prepared_rows_serve_every_reader_of_a_query")
    assert reused == {
        "both": [[[7]], [[7]]],
        "third": [[7]],
        "dataReads": 0,
        "afterRefusal": "audience_exceeded",
    }
    completed = _run("prepared_rows_yield_to_a_query_completed_mid_refresh")
    assert completed == {
        "before": [["old"]],
        "first": [["new"]],
        "second": [["new"]],
        "third": [["new"]],
        "reads": 0,
    }
    expired = _run("expired_prepared_rows_go_back_to_live_data")
    assert expired["before"] == [["kept"]]
    assert expired["verified"] == "live"
    assert expired["readsAfterNote"] == 1
    assert expired["after"] == [["live"]]
    assert expired["prepared"] is None
    raced = _run("a_prepared_read_settling_after_expiry_is_not_cached")
    assert raced["settled"] == [["live"]]
    assert raced["verified"] == "live"
    assert raced["liveReads"] >= 1
    assert raced["prepared"] is None
    certified = _run("certified_prepared_rows_count_as_computed")
    assert certified == {
        "rows": [[918]],
        "notComputed": ["b"],
        "reads": 0,
        "shownAt": "2026-12-02T06:12:00+00:00",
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
const STATUS = require('node:fs').readFileSync(__STATUS__, 'utf8');
const HELPER = require('node:fs').readFileSync(__HELPER__, 'utf8');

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
            {name: 'both', missing_columns: {sales: ['amount'], crm: ['amount']}}, {name: 'a'}]}};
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
    script = _CHROME_HARNESS.replace("__STATUS__", json.dumps(str(STATUS_BAR))).replace(
        "__HELPER__", json.dumps(str(HELPER))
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

    direct = _direct_missing_columns(node)
    assert direct["bars"] == 0
    (named,) = direct["named"]
    assert all(text in named for text in ("mrr: ", "issues.id"))
    assert direct["missing"] == [{"query": "mrr", "column": "issues.id"}]


_DIRECT_FETCH = r"""
const encoder = new TextEncoder();
context.TextDecoder = TextDecoder;
context.fetch = async (url, init) => {
  await new Promise(r => setImmediate(r));
  if (url.endsWith('/token')) { return new Promise(() => {}); }
  if (url.endsWith('/query')) {
    const generation = JSON.parse(init.body).generation;
    const verification = {status: 'unverified', reason: 'input_column_missing', missing_columns: {issues: ['id']}};
    const lines = [{name: 'mrr', generation, columns: ['v'], rows: [[1]], row_count: 1, verification},
      {done: true, generation}].map(line => encoder.encode(JSON.stringify(line) + '\n'));
    return {ok: true, status: 200, json: async () => { throw new SyntaxError('ndjson'); }, body: {getReader: () => ({
      read: async () => (lines.length ? {done: false, value: lines.shift()} : {done: true, value: undefined}),
      cancel: async () => {},
    })}};
  }
  return {ok: true, status: 200, json: async () => ({mode: 'viewer', direct: true, queries: [{name: 'mrr'}]})};
};
"""


def _direct_missing_columns(node: str) -> dict:
    start = _CHROME_HARNESS.index("context.fetch = async")
    end = _CHROME_HARNESS.index("const attrs = ")
    script = (_CHROME_HARNESS[:start] + _DIRECT_FETCH + _CHROME_HARNESS[end:]).replace(
        "try { await window.Agnes.data('a'); } catch (e) { /* refused */ }\n"
        "  try { await window.Agnes.data('a'); } catch (e) { /* still refused, no second bar */ }",
        "await window.Agnes.refresh();\n  await window.Agnes.data('mrr');\n  await new Promise(r => setTimeout(r, 20));",
    )
    script = script.replace("__STATUS__", json.dumps(str(STATUS_BAR))).replace("__HELPER__", json.dumps(str(HELPER)))
    script = script.replace(
        "appendChild(c) { this.children.push(c); return c; },",
        "appendChild(c) { c.parentNode = this; this.children.push(c); return c; },\n"
        "    removeChild(c) { this.children.splice(this.children.indexOf(c), 1); return c; },",
    ).replace("insertBefore(c, ref) {", "insertBefore(c, ref) { c.parentNode = this;")
    assert "Agnes.data('mrr')" in script and "removeChild(c)" in script
    run = subprocess.run([node, "-e", script], capture_output=True, text=True, timeout=20, check=False)
    assert run.returncode == 0, run.stderr
    return json.loads(run.stdout.strip().splitlines()[-1])


def test_bind_marks_an_element_with_its_query_and_row_key():
    """``Agnes.bind(el, name, key?)`` (Ask Agnes pick/region binding): sets
    ``data-agnes-query`` and, when given, ``data-agnes-key``, bounded like
    the messages that carry them; no key clears any earlier key, a blank
    name clears the binding; returns the element; a missing element is a
    no-op."""
    result = _run("bind_marks_elements")
    assert result["chained"] is True
    assert result["chart"] == {"data-agnes-query": "revenue_by_region"}
    assert result["card"] == {"data-agnes-query": "kpis", "data-agnes-key": "42", "data-agnes-key-type": "number"}
    assert (result["plainQuery"], result["plainKey"]) == (64, 200)
    assert result["rebound"] == {}
    # A rebind to another query without a key drops the earlier key.
    assert result["stale"] == {"data-agnes-query": "revenue_by_region"}
    assert result["nothing"] is True


_FILTER_HARNESS = r"""
const vm = require('node:vm');
const COMPONENTS = require('node:fs').readFileSync(__COMPONENTS__, 'utf8');
const ASK = require('node:fs').readFileSync(__ASK__, 'utf8');
const SCENARIO = __SCENARIO__;
const DATA = __DATA__;

class El {
  constructor(tag) {
    this.tagName = tag.toUpperCase(); this.children = []; this.attrs = {}; this.listeners = {};
    this.className = ''; this.text = ''; this.value = ''; this.checked = false; this.disabled = false;
    this.title = ''; this.type = ''; this.isConnected = true; this.style = {}; this.nodeType = 1;
  }
  get firstChild() { return this.children[0] || null; }
  appendChild(c) { this.children.push(c); c.parentNode = this; return c; }
  removeChild(c) { this.children.splice(this.children.indexOf(c), 1); c.parentNode = null; return c; }
  focus() { document.activeElement = this; (docListeners.focusin || []).forEach(fn => fn({type: 'focusin', target: this})); }
  contains(n) { for (let at = n; at; at = at.parentNode) { if (at === this) { return true; } } return false; }
  setAttribute(k, v) { this.attrs[k] = String(v); }
  getAttribute(k) { return k in this.attrs ? this.attrs[k] : null; }
  removeAttribute(k) { delete this.attrs[k]; }
  hasAttribute(k) { return k in this.attrs; }
  addEventListener(type, fn) { (this.listeners[type] = this.listeners[type] || []).push(fn); }
  fire(type, extra) {
    const event = Object.assign({type, target: this, defaultPrevented: false, stopped: false,
      preventDefault() { this.defaultPrevented = true; }, stopPropagation() { this.stopped = true; },
      stopImmediatePropagation() { this.stopped = true; }}, extra || {});
    if (type === 'click') { (docListeners.click || []).forEach(fn => { if (!event.stopped) { fn(event); } }); }
    let at = event.stopped ? null : this;
    while (at) {
      (at.listeners && at.listeners[type] || []).forEach(fn => fn(event));
      at = type === 'click' ? at.parentNode : null;
    }
  }
  set textContent(v) { this.text = String(v); this.children = []; }
  get textContent() { return [this.text].concat(this.children.map(c => c.textContent)).filter(Boolean).join(' | '); }
}

const byId = {};
const docListeners = {};
const windowListeners = {};
const defined = {};
const runs = [];
const reads = [];
const dataListeners = [];
let entries = {};
let tables = {};
const document = {
  head: new El('head'), documentElement: new El('html'), readyState: 'complete',
  createElement: tag => new El(tag), getElementById: id => byId[id] || null,
  addEventListener: (type, fn) => { (docListeners[type] = docListeners[type] || []).push(fn); },
};
const timers = [];
const charts = [];
const schemeListeners = [];
let selectedLine = 'line-light';
const window = {
  document, addEventListener: (type, fn) => { (windowListeners[type] = windowListeners[type] || []).push(fn); },
  setTimeout: (fn, ms) => { timers.push({fn, ms, live: true}); return timers.length; },
  clearTimeout: id => { if (timers[id - 1]) { timers[id - 1].live = false; } },
  getComputedStyle: () => ({getPropertyValue: name => (name === '--agnes-selected-line' ? selectedLine : ''), color: 'ink'}),
  matchMedia: () => ({addEventListener: (type, fn) => schemeListeners.push(fn)}),
  customElements: {define: (name, cls) => { defined[name] = cls; }},
  Chart: class {
    constructor(canvas, config) { this.canvas = canvas; this.data = config.data; this.options = config.options; charts.push(this); }
    destroy() {}
    update() {}
    getElementsAtEventForMode(event) { return event.index === undefined ? [] : [{index: event.index, datasetIndex: 0}]; }
  },
};
window.window = window;
window.Agnes = {
  query: name => entries[name] || null,
  data: name => { reads.push(name); return Promise.resolve(tables[name] || {columns: ['value'], rows: [[1]]}); },
  run: (name, options) => {
    runs.push({name, options: JSON.parse(JSON.stringify(options))});
    const params = Object.assign({}, options.params || {});
    if (params.from) { params.from = '2026-11-23'; params.to = '2026-11-29'; }
    return Promise.resolve({columns: ['value'], rows: [[2]], filters_echo: {params}});
  },
  onData: fn => { dataListeners.push(fn); fn({}); },
};
class HTMLElement extends El { constructor() { super('custom'); } }
vm.runInNewContext(COMPONENTS, {window, document, HTMLElement, JSON, Map, Promise, Object, Array, String, Number,
  Math, Date, Intl, isFinite, isNaN, encodeURIComponent, decodeURIComponent, parseInt});

const pause = () => new Promise(r => setTimeout(r, 10));
const settle = async () => {
  await pause();
  timers.forEach(t => { if (t.live && t.ms < 1000) { t.live = false; t.fn(); } });
  await pause();
};
function make(tag, attrs, id) {
  const el = new defined[tag]();
  el.tagName = tag.toUpperCase();
  Object.keys(attrs).forEach(k => el.setAttribute(k, attrs[k]));
  if (id) { byId[id] = el; el.setAttribute('id', id); }
  el.connectedCallback();
  return el;
}
const walk = (el, out = []) => { out.push(el); el.children.forEach(c => walk(c, out)); return out; };
const find = (el, pred) => walk(el).filter(pred);
const selectOf = el => find(el, n => n.tagName === 'SELECT')[0];
const optionTexts = el => find(selectOf(el), n => n.tagName === 'OPTION').map(n => n.text);
const rows = el => find(el, n => n.className === 'agnes-filter-option');
const rowTexts = el => rows(el).map(r => r.children[1].text);
const tick = (el, text) => { const box = rows(el).find(r => r.children[1].text === text).children[0]; box.checked = !box.checked; box.fire('change'); };
const button = (el, text) => find(el, n => n.tagName === 'BUTTON' && n.text === text)[0];
const pick = async (el, text) => {
  const select = selectOf(el);
  select.value = find(select, n => n.tagName === 'OPTION' && n.text === text)[0].value;
  select.fire('change');
  await settle();
};
const click = async (el, text) => { button(el, text).fire('click'); await settle(); };
const last = () => runs[runs.length - 1];
const picks = el => find(el, n => n.tagName === 'BUTTON' && n.className === 'agnes-drill-pick');
const pickOf = (el, text) => picks(el).find(b => b.text === text);
const tap = async (el, text, extra) => { pickOf(el, text).fire('click', extra); await settle(); };
const barOf = el => find(el, n => n.className === 'agnes-drill-bar')[0];
const stateOf = el => barOf(el).children[0].text;
const noteOf = el => find(barOf(el), n => n.className === 'agnes-note' && !n.attrs.role).pop().text;
const statusOf = el => find(barOf(el), n => n.attrs.role === 'status')[0].text;
const resetOf = el => find(barOf(el), n => n.tagName === 'BUTTON' && n.text === 'Reset')[0];
const sent = (from, name) => runs.slice(from).filter(r => !name || r.name === name).map(r => r.options.params || {});
const LIST = {name: 'accounts', type: 'string[]', default: [], all: true};
const DATES = [{name: 'from', type: 'date', default: '2026-01-01'}, {name: 'to', type: 'date', default: '2026-01-31'}];

const scenarios = {
  async param_with_period() {
    entries = {a: {parameters: DATES.concat([LIST])}};
    const kpi = make('agnes-kpi', {query: 'a', value: 'value'}, 'k1');
    const filter = make('agnes-filter', {param: 'accounts', for: 'k1', options: 'A,B'});
    await settle();
    kpi.applyRange({last_days: 7});
    await settle();
    await pick(filter, 'A');
    return {offered: optionTexts(filter), sent: last().options, shown: kpi.textContent};
  },

  async report_period_keeps_params() {
    entries = {b: {parameters: [LIST]}};
    const kpi = make('agnes-kpi', {query: 'b', value: 'value'}, 'k1');
    const filter = make('agnes-filter', {param: 'accounts', scope: 'report', options: 'A,B'});
    await settle();
    await pick(filter, 'A');
    const before = {runs: runs.length, reads: reads.length};
    kpi.applyRange({last_days: 7, report: true});
    await settle();
    return {sent: last().options, newRuns: runs.length - before.runs, newReads: reads.length - before.reads};
  },

  async reset_and_empty_list() {
    entries = {c: {parameters: DATES.concat([LIST, {name: 'region', type: 'string', default: 'EU'}])}, d: {parameters: [LIST]}};
    const kpi = make('agnes-kpi', {query: 'c', value: 'value'}, 'k1');
    make('agnes-kpi', {query: 'd', value: 'value'}, 'k2');
    const accounts = make('agnes-filter', {param: 'accounts', for: 'k1', options: 'A,B,C', multiple: ''});
    const region = make('agnes-filter', {param: 'region', for: 'k1', options: 'EU,US'});
    const plain = make('agnes-filter', {param: 'accounts', for: 'k2', options: 'A,B', multiple: ''});
    await settle();
    const initialRegion = selectOf(region).value;
    kpi.applyRange({from: '2026-01-01', to: '2026-01-15'});
    await settle();
    await click(accounts, 'Apply');
    const empty = last().options.params;
    await pick(region, 'US');
    const both = last().options.params;
    await click(accounts, 'Reset');
    const afterReset = last().options.params;
    await click(plain, 'Apply');
    const plainEmpty = last();
    const before = {runs: runs.length, reads: reads.filter(n => n === 'd').length};
    await click(plain, 'Reset');
    return {initialRegion, empty, both, afterReset, plainEmpty,
      resetRuns: runs.length - before.runs, resetReads: reads.filter(n => n === 'd').length - before.reads};
  },

  async disagreeing_targets() {
    entries = {s: {parameters: [LIST]}, i: {parameters: [{name: 'accounts', type: 'int', default: 1}]}};
    make('agnes-kpi', {query: 's', value: 'value'}, 'k1');
    make('agnes-kpi', {query: 'i', value: 'value'}, 'k2');
    const filter = make('agnes-filter', {param: 'accounts', scope: 'report', options: '1,2'});
    const multi = make('agnes-filter', {param: 'accounts', for: 'k2', options: '1,2', multiple: ''});
    const both = make('agnes-filter', {param: 'accounts', dimension: 'account', for: 'k1', options: '1'});
    await settle();
    return {text: filter.textContent, disabled: selectOf(filter).disabled, why: selectOf(filter).title,
      multi: multi.textContent, both: both.textContent, runs: runs.length};
  },

  async all_needs_every_target() {
    entries = {s: {parameters: [LIST]}, t: {parameters: [{name: 'accounts', type: 'string[]', default: [], all: false}]}};
    make('agnes-kpi', {query: 's', value: 'value'}, 'k1');
    make('agnes-kpi', {query: 't', value: 'value'}, 'k2');
    const report = make('agnes-filter', {param: 'accounts', scope: 'report', options: 'A,B'});
    const one = make('agnes-filter', {param: 'accounts', for: 'k1', options: 'A,B'});
    const multi = make('agnes-filter', {param: 'accounts', scope: 'report', options: 'A,B', multiple: ''});
    await settle();
    const apply = button(multi, 'Apply');
    return {report: optionTexts(report), one: optionTexts(one), applyDisabled: apply.disabled, applyWhy: apply.title};
  },

  async limits_before_apply() {
    entries = {e: {parameters: [LIST]}};
    const values = Array.from({length: 150}, (_, i) => ['v' + String(i).padStart(3, '0') + 'x'.repeat(96)]);
    values.push(['back\\slash']);
    tables = {opts: {columns: ['acc'], rows: values}};
    make('agnes-kpi', {query: 'e', value: 'value'}, 'k1');
    const filter = make('agnes-filter', {param: 'accounts', for: 'k1', 'options-query': 'opts', 'options-column': 'acc', multiple: ''});
    await settle();
    const apply = button(filter, 'Apply');
    const labels = rowTexts(filter);
    const state = () => ({disabled: apply.disabled, why: apply.title});
    labels.slice(0, 101).forEach(t => tick(filter, t));
    const over = state();
    labels.slice(40, 101).forEach(t => tick(filter, t));
    const long = state();
    labels.slice(30, 40).forEach(t => tick(filter, t));
    const fine = state();
    labels.slice(0, 30).forEach(t => tick(filter, t));
    tick(filter, 'back\\slash');
    const slash = state();
    return {over, long, fine, slash, runs: runs.length};
  },

  async typed_options_survive_refresh() {
    entries = {n: {parameters: [{name: 'ids', type: 'int[]', default: [], all: true}]}, s: {parameters: [LIST]}};
    tables = {ids: {columns: ['id'], rows: [[3], [1], [3], [null], ['7']]}, names: {columns: ['name'], rows: [['A'], [{x: 1}]]}};
    make('agnes-kpi', {query: 'n', value: 'value'}, 'k1');
    make('agnes-kpi', {query: 's', value: 'value'}, 'k2');
    const filter = make('agnes-filter', {param: 'ids', for: 'k1', 'options-query': 'ids', 'options-column': 'id', multiple: ''});
    const names = make('agnes-filter', {param: 'accounts', for: 'k2', 'options-query': 'names', 'options-column': 'name'});
    await settle();
    const offered = rowTexts(filter);
    tick(filter, '1');
    await click(filter, 'Apply');
    const sent = last().options.params;
    tables.ids = {columns: ['id'], rows: [[3]]};
    dataListeners.slice().forEach(fn => fn({}));
    await settle();
    const kept = rows(filter).map(r => [r.children[1].text, r.children[0].checked]);
    tables.ids = {columns: ['id'], rows: [[3], [9007199254740993]]};
    dataListeners.slice().forEach(fn => fn({}));
    await settle();
    return {offered, sent, kept, unsafe: filter.textContent, objects: names.textContent};
  },

  async search_narrows_options() {
    entries = {s: {parameters: [LIST]}};
    make('agnes-kpi', {query: 's', value: 'value'}, 'k1');
    const filter = make('agnes-filter', {param: 'accounts', for: 'k1', multiple: '',
      options: '\u0160koda Auto,skoda parts,Tesla,Tatra,Ford,Fiat,Opel'});
    await settle();
    tick(filter, 'Tesla');
    const search = find(filter, n => n.tagName === 'INPUT' && n.type === 'search')[0];
    search.value = 'SKODA  auto';
    search.fire('input');
    const narrowed = rowTexts(filter);
    tick(filter, '\u0160koda Auto');
    await click(filter, 'Apply');
    search.value = 'zzz';
    search.fire('input');
    return {narrowed, sent: last().options.params, none: filter.textContent};
  },

  async encoded_like_the_server() {
    const sets = {
      ascii: Array.from({length: 90}, (_, i) => ('v' + i).padEnd(42, 'x')),
      pairs32: Array.from({length: 32}, (_, i) => '\ud83d\ude00'.repeat(10) + String(i).padStart(2, '0')),
      pairs33: Array.from({length: 33}, (_, i) => '\ud83d\ude00'.repeat(10) + String(i).padStart(2, '0')),
    };
    entries = {s: {parameters: [LIST]}};
    const filters = {};
    Object.keys(sets).forEach(key => {
      make('agnes-kpi', {query: 's', value: 'value'}, 'k_' + key);
      filters[key] = make('agnes-filter', {param: 'accounts', for: 'k_' + key, multiple: '', options: sets[key].join(',')});
    });
    await settle();
    const out = {};
    Object.keys(sets).forEach(key => {
      sets[key].forEach(o => tick(filters[key], o));
      out[key] = button(filters[key], 'Apply').disabled;
    });
    return out;
  },

  async late_component_of_another_type() {
    entries = {s: {parameters: [LIST]}, i: {parameters: [{name: 'accounts', type: 'int[]', default: [], all: true}]}};
    make('agnes-kpi', {query: 's', value: 'value'}, 'k1');
    const filter = make('agnes-filter', {param: 'accounts', scope: 'report', options: 'A,B'});
    await settle();
    await pick(filter, 'A');
    const before = runs.length;
    const late = make('agnes-kpi', {query: 'i', value: 'value'}, 'k2');
    await settle();
    return {newRuns: runs.slice(before), late: late.textContent};
  },

  async late_date_target() {
    entries = {s: {parameters: [{name: 'accounts', type: 'string', default: 'Z'}]}, d: {parameters: [{name: 'accounts', type: 'date', default: '2026-01-01'}]}};
    make('agnes-kpi', {query: 's', value: 'value'}, 'k1');
    const filter = make('agnes-filter', {param: 'accounts', scope: 'report', options: 'A,B'});
    await settle();
    await pick(filter, 'A');
    const before = runs.length;
    const late = make('agnes-kpi', {query: 'd', value: 'value'}, 'k2');
    await settle();
    return {newRuns: runs.slice(before), late: late.textContent};
  },

  async late_date_target_impossible_day() {
    entries = {s: {parameters: [{name: 'accounts', type: 'string', default: 'Z'}]}, d: {parameters: [{name: 'accounts', type: 'date', default: '2026-01-01'}]}};
    make('agnes-kpi', {query: 's', value: 'value'}, 'k1');
    const filter = make('agnes-filter', {param: 'accounts', scope: 'report', options: '2026-02-30,2026-02-28'});
    await settle();
    await pick(filter, '2026-02-30');
    const before = runs.length;
    const late = make('agnes-kpi', {query: 'd', value: 'value'}, 'k2');
    await settle();
    return {newRuns: runs.slice(before), late: late.textContent};
  },

  async kpi_target_keeps_its_period() {
    entries = {v: {parameters: [LIST]}, t: {parameters: DATES}};
    make('agnes-kpi', {query: 'v', value: 'value', 'target-query': 't'}, 'k1');
    const filter = make('agnes-filter', {param: 'accounts', scope: 'report', options: 'A,B'});
    const period = make('agnes-time-filter', {scope: 'report', presets: '7'});
    await settle();
    await pick(filter, 'A');
    await pick(period, 'Last 7 days');
    const target = runs.filter(r => r.name === 't');
    const value = runs.filter(r => r.name === 'v');
    return {pickerHidden: !!period.hidden, target: target.length ? target[target.length - 1].options : null,
      value: value[value.length - 1].options};
  },

  async size_check_counts_each_real_request() {
    entries = {v: {parameters: [LIST]}, t: {parameters: DATES}};
    make('agnes-kpi', {query: 'v', value: 'value', 'target-query': 't'}, 'k1');
    const period = make('agnes-time-filter', {scope: 'report', presets: '7'});
    const ids = Array.from({length: 99}, (_, i) => 'id' + String(i).padStart(2, '0') + 'x'.repeat(34));
    const filter = make('agnes-filter', {param: 'accounts', scope: 'report', options: ids.join(','), multiple: ''});
    await settle();
    await pick(period, 'Last 7 days');
    ids.forEach(id => tick(filter, id));
    const apply = button(filter, 'Apply');
    const state = {disabled: apply.disabled, why: apply.title};
    const before = runs.length;
    await click(filter, 'Apply');
    const sent = runs.slice(before).map(r => ({name: r.name, params: r.options.params}));
    return Object.assign(state, {sent});
  },

  async explicit_picker_follows_the_value_query() {
    entries = {v: {parameters: [LIST]}, t: {parameters: DATES}};
    make('agnes-kpi', {query: 'v', value: 'value', 'target-query': 't'}, 'k1');
    const period = make('agnes-time-filter', {for: 'k1', presets: '7'});
    await settle();
    return {pickerHidden: !!period.hidden};
  },

  async reattached_panel_follows_the_report() {
    entries = {s: {parameters: [LIST]}};
    const kpi = make('agnes-kpi', {query: 's', value: 'value'}, 'k1');
    const filter = make('agnes-filter', {param: 'accounts', scope: 'report', options: 'A,B'});
    await settle();
    await pick(filter, 'A');
    kpi.isConnected = false;
    kpi.disconnectedCallback();
    await pick(filter, 'B');
    kpi.isConnected = true;
    kpi.connectedCallback();
    await settle();
    return {sent: last().options, shown: kpi.textContent};
  },

  async late_panel_declares_another_type() {
    entries = {s: {parameters: [{name: 'cutoff', type: 'date', default: '2026-01-01'}]}, n: {parameters: [{name: 'cutoff', type: 'string', default: 'current'}]}};
    make('agnes-kpi', {query: 's', value: 'value'}, 'k1');
    const filter = make('agnes-filter', {param: 'cutoff', scope: 'report', options: '2026-11-30'});
    await settle();
    await pick(filter, '2026-11-30');
    const before = runs.length;
    const late = make('agnes-kpi', {query: 'n', value: 'value'}, 'k2');
    await settle();
    return {newRuns: runs.slice(before), late: late.textContent};
  },

  async all_needs_the_kpi_target_query() {
    entries = {v: {parameters: [LIST]}, t: {parameters: [{name: 'accounts', type: 'string[]', default: ['A'], all: false}]}};
    make('agnes-kpi', {query: 'v', value: 'value', 'target-query': 't'}, 'k1');
    const filter = make('agnes-filter', {param: 'accounts', for: 'k1', options: 'A,B'});
    await settle();
    return {offered: optionTexts(filter)};
  },

  async one_data_listener_for_all_param_filters() {
    entries = {s: {parameters: [LIST]}};
    make('agnes-kpi', {query: 's', value: 'value'}, 'k1');
    await settle();
    const before = dataListeners.length;
    const first = make('agnes-filter', {param: 'accounts', for: 'k1', options: 'A,B'});
    await settle();
    first.isConnected = false;
    first.disconnectedCallback();
    make('agnes-filter', {param: 'accounts', for: 'k1', options: 'A,B'});
    make('agnes-filter', {param: 'accounts', for: 'k1', options: 'A,B', multiple: ''});
    await settle();
    return {added: dataListeners.length - before};
  },

  async filter_wakes_when_its_panel_mounts() {
    entries = {s: {parameters: [LIST]}};
    const filter = make('agnes-filter', {param: 'accounts', scope: 'report', options: 'A,B'});
    await settle();
    const early = filter.textContent;
    make('agnes-kpi', {query: 's', value: 'value'}, 'k1');
    await settle();
    return {early, disabled: selectOf(filter).disabled, offered: optionTexts(filter)};
  },

  async float_bytes() {
    DATA.forEach((c, i) => {
      entries['q' + i] = {parameters: [{name: 'f', type: 'float', default: 0.5}, {name: 'p', type: 'string[]', default: [], all: true}]};
      tables['f' + i] = {columns: ['v'], rows: [[c.x]]};
    });
    const pairs = DATA.map((c, i) => {
      make('agnes-kpi', {query: 'q' + i, value: 'value'}, 'k' + i);
      const f = make('agnes-filter', {param: 'f', for: 'k' + i, 'options-query': 'f' + i, 'options-column': 'v'});
      const p = make('agnes-filter', {param: 'p', for: 'k' + i, options: c.members.join(','), multiple: ''});
      return {f, p, c};
    });
    await settle();
    const out = [];
    for (const {f, p, c} of pairs) {
      await pick(f, String(c.x));
      c.members.forEach(m => tick(p, m));
      out.push(button(p, 'Apply').disabled);
    }
    return out;
  },

  async default_outside_options() {
    entries = {s: {parameters: [{name: 'accounts', type: 'string[]', default: ['A'], all: true}]}};
    make('agnes-kpi', {query: 's', value: 'value'}, 'k1');
    const multi = make('agnes-filter', {param: 'accounts', for: 'k1', options: 'B', multiple: ''});
    const single = make('agnes-filter', {param: 'accounts', for: 'k1', options: 'B'});
    await settle();
    const listed = rows(multi).map(r => [r.children[1].text, r.children[0].checked]);
    const shown = find(selectOf(single), n => n.tagName === 'OPTION' && n.value === selectOf(single).value)[0].text;
    await click(multi, 'Apply');
    return {listed, shown, sent: last().options.params};
  },

  async sync_keeps_the_control() {
    entries = {s: {parameters: [LIST]}};
    make('agnes-kpi', {query: 's', value: 'value'}, 'k1');
    const filter = make('agnes-filter', {param: 'accounts', for: 'k1', multiple: '', options: 'a,b,c,d,e,f,g,h'});
    await settle();
    const first = find(filter, n => n.tagName === 'INPUT' && n.type === 'search')[0];
    first.value = 'a';
    first.fire('input');
    tick(filter, 'a');
    dataListeners.slice().forEach(fn => fn({}, 'sync'));
    await settle();
    const second = find(filter, n => n.tagName === 'INPUT' && n.type === 'search')[0];
    return {same: first === second, checked: rows(filter).map(r => [r.children[1].text, r.children[0].checked])};
  },

  async single_select_stays_within_the_cap() {
    entries = {s: {parameters: [LIST]}};
    make('agnes-kpi', {query: 's', value: 'value'}, 'k1');
    const options = Array.from({length: 250}, (_, i) => 'v' + String(i).padStart(3, '0'));
    const filter = make('agnes-filter', {param: 'accounts', for: 'k1', options: options.join(',')});
    await settle();
    const search = find(filter, n => n.tagName === 'INPUT' && n.type === 'search')[0];
    search.value = 'v240';
    search.fire('input');
    await pick(filter, 'v240');
    search.value = '';
    search.fire('input');
    const texts = optionTexts(filter).filter(t => t !== 'All' && t !== 'Default');
    return {count: texts.length, kept: texts.indexOf('v240') >= 0};
  },

  async drill_table_filters_the_others_not_itself() {
    entries = {src: {parameters: [LIST]}, kq: {parameters: [LIST]}};
    tables = {src: {columns: ['account', 'spend'], rows: [['A', 1], ['B', 2], [null, 3], ['back\\slash', 4], ['', 5]]}};
    const kpi = make('agnes-kpi', {query: 'kq', value: 'value'}, 'k1');
    const table = make('agnes-table', {query: 'src', drill: 'accounts', 'drill-column': 'account'}, 't1');
    await settle();
    const offered = picks(table).map(b => b.text);
    const idle = stateOf(table);
    let from = runs.length;
    await tap(table, 'A', {defaultPrevented: true});
    const askPick = runs.length - from;
    await tap(table, 'A');
    const one = {sent: sent(from), state: stateOf(table), pressed: picks(table).map(b => b.attrs['aria-pressed']), shown: kpi.textContent};
    from = runs.length;
    await tap(table, 'B', {ctrlKey: true});
    const both = sent(from);
    from = runs.length;
    const readFrom = reads.length;
    await tap(table, 'A', {metaKey: true});
    await tap(table, 'B', {ctrlKey: true});
    const emptied = {sent: sent(from), reads: reads.slice(readFrom), state: stateOf(table)};
    await tap(table, '(empty)');
    const empty = last().options.params;
    return {offered, idle, askPick, one, both, emptied, empty, own: runs.filter(r => r.name === 'src').length};
  },

  async rapid_clicks_and_late_answers() {
    entries = {src: {parameters: []}, kq: {parameters: [LIST]}};
    tables = {src: {columns: ['account'], rows: [['A'], ['B'], ['C']]}};
    const answers = [];
    window.Agnes.run = (name, options) => {
      runs.push({name, options: JSON.parse(JSON.stringify(options))});
      return new Promise(resolve => answers.push({params: options.params, resolve}));
    };
    const answer = (i, value) => answers[i].resolve({columns: ['value'], rows: [[value]], filters_echo: {params: answers[i].params}});
    const kpi = make('agnes-kpi', {query: 'kq', value: 'value'}, 'k1');
    const table = make('agnes-table', {query: 'src', drill: 'accounts'}, 't1');
    await settle();
    pickOf(table, 'A').fire('click');
    pickOf(table, 'B').fire('click');
    await settle();
    const burst = sent(0);
    answer(0, 11);
    await settle();
    await tap(table, 'C');
    await tap(table, 'A');
    answer(2, 33);
    await settle();
    const newest = kpi.textContent;
    answer(1, 22);
    await settle();
    return {burst, newest, after: kpi.textContent, sent: sent(0)};
  },

  async cascade_clears_the_child_before_any_request() {
    const ACC = {name: 'account_ids', type: 'string[]', default: [], all: true};
    const CAMP = {name: 'campaign_ids', type: 'string[]', default: [], all: true};
    entries = {acc: {parameters: []}, camp: {parameters: [ACC]}, ad: {parameters: [ACC, CAMP]}};
    tables = {acc: {columns: ['account_id'], rows: [['a1'], ['a2']]}, camp: {columns: ['campaign_id'], rows: [['c1'], ['c2']]},
      ad: {columns: ['ad_group'], rows: [['g1']]}};
    window.Agnes.run = (name, options) => {
      runs.push({name, options: JSON.parse(JSON.stringify(options))});
      return Promise.resolve(Object.assign({}, tables[name], {filters_echo: {params: options.params || {}}}));
    };
    const account = make('agnes-table', {query: 'acc', drill: 'account_ids', 'drill-clears': 'campaign_ids'}, 'acc');
    const campaign = make('agnes-table', {query: 'camp', drill: 'campaign_ids'}, 'camp');
    make('agnes-table', {query: 'ad'}, 'ad');
    await settle();
    await tap(account, 'a1');
    await tap(campaign, 'c1');
    const narrowed = sent(0, 'ad');
    let from = runs.length;
    await tap(account, 'a2');
    const switched = {ad: sent(from, 'ad'), camp: sent(from, 'camp'), campaign: stateOf(campaign), campaignStatus: statusOf(campaign),
      campaignPicked: picks(campaign).filter(b => b.attrs['aria-pressed'] === 'true').length};
    from = runs.length;
    const readFrom = reads.length;
    resetOf(account).fire('click');
    await settle();
    return {narrowed, switched, cleared: sent(from), clearedReads: reads.slice(readFrom).sort(), account: stateOf(account)};
  },

  async author_mistakes_turn_the_click_off() {
    entries = {x: {parameters: [{name: 'b', type: 'string', default: 'z'}]}, y: {parameters: [{name: 'a', type: 'string', default: 'z'}]},
      z: {parameters: [LIST, DATES[0], DATES[1]]}, w: {parameters: []}};
    tables = {x: {columns: ['v'], rows: [['p']]}, y: {columns: ['v'], rows: [['q']]}, w: {columns: ['v', 'n'], rows: [['A', 1]]}};
    const loopA = make('agnes-table', {query: 'x', drill: 'a', 'drill-column': 'v', 'drill-clears': 'b'}, 'la');
    const loopB = make('agnes-table', {query: 'y', drill: 'b', 'drill-column': 'v', 'drill-clears': 'a'}, 'lb');
    make('agnes-kpi', {query: 'z', value: 'value'}, 'k1');
    const unknown = make('agnes-table', {query: 'w', drill: 'accounts', 'drill-clears': 'nothing'}, 'u');
    const period = make('agnes-table', {query: 'w', drill: 'from'}, 'p');
    const line = make('agnes-chart', {query: 'w', x: 'v', y: 'n', drill: 'accounts'}, 'l');
    const missing = make('agnes-table', {query: 'w', drill: 'accounts', 'drill-column': 'gone'}, 'm');
    const untaken = make('agnes-table', {query: 'w', drill: 'regions'}, 'n');
    await settle();
    const all = {loopA, loopB, unknown, period, line, missing, untaken};
    const out = {};
    Object.keys(all).forEach(key => { out[key] = {note: noteOf(all[key]), buttons: picks(all[key]).filter(b => !b.disabled).length}; });
    out.runs = runs.length;
    return out;
  },

  async a_source_never_filters_itself_whoever_writes() {
    entries = {src: {parameters: [LIST]}, src2: {parameters: [LIST]}, kq: {parameters: [LIST]}};
    tables = {src: {columns: ['account'], rows: [['A'], ['B']]}, src2: {columns: ['account', 'n'], rows: [['A', 1], ['B', 2]]}};
    make('agnes-kpi', {query: 'kq', value: 'value'}, 'k1');
    const filter = make('agnes-filter', {param: 'accounts', scope: 'report', label: 'Account', options: 'A,B'});
    const table = make('agnes-table', {query: 'src', drill: 'accounts'}, 't1');
    const chart = make('agnes-chart', {query: 'src2', type: 'bar', x: 'account', y: 'n', drill: 'accounts'}, 'c1');
    await settle();
    await pick(filter, 'B');
    const fromFilter = {table: stateOf(table), chart: stateOf(chart),
      pressed: picks(table).filter(b => b.attrs['aria-pressed'] === 'true').map(b => b.text),
      bars: charts[charts.length - 1].data.datasets[0].borderWidth};
    table.isConnected = false;
    table.disconnectedCallback();
    table.isConnected = true;
    table.connectedCallback();
    await settle();
    pickOf(chart, 'A').fire('click', {ctrlKey: true});
    await settle();
    const select = selectOf(filter);
    const many = find(select, n => n.tagName === 'OPTION' && n.value === select.value)[0].text;
    return {fromFilter, many, kpi: sent(0, 'kq'), own: runs.filter(r => r.name !== 'kq').length, table: stateOf(table)};
  },

  async a_drill_and_a_filter_cover_the_same_numbers_or_none() {
    const REGIONS = {name: 'regions', type: 'string[]', default: [], all: true};
    entries = {src: {parameters: []}, kq: {parameters: [LIST, REGIONS]}};
    tables = {src: {columns: ['account'], rows: [['A']]}};
    make('agnes-kpi', {query: 'kq', value: 'value'}, 'k1');
    make('agnes-kpi', {query: 'kq', value: 'value'}, 'k2');
    make('agnes-filter', {param: 'accounts', for: 'k1', label: 'Account', options: 'A,B'});
    make('agnes-filter', {param: 'regions', for: 'k1', label: 'Region', options: 'A,B'});
    const overlap = make('agnes-table', {query: 'src', drill: 'accounts'}, 't1');
    const apart = make('agnes-table', {query: 'src', drill: 'regions', 'drill-for': 'k2'}, 't2');
    await settle();
    const refused = {note: noteOf(overlap), buttons: picks(overlap).filter(b => !b.disabled).length, runs: runs.length};
    await tap(apart, 'A');
    return {refused, apart: runs.map(r => [r.name, r.options.params])};
  },

  async unapplied_filter_ticks_block_a_click() {
    const ACC = {name: 'account_ids', type: 'string[]', default: [], all: true};
    const CAMP = {name: 'campaign_ids', type: 'string[]', default: [], all: true};
    entries = {acc: {parameters: []}, camp: {parameters: [ACC]}, ad: {parameters: [ACC, CAMP]}};
    tables = {acc: {columns: ['account_id'], rows: [['a1'], ['a2']]}};
    const account = make('agnes-table', {query: 'acc', drill: 'account_ids', 'drill-clears': 'campaign_ids'}, 'acc');
    make('agnes-kpi', {query: 'camp', value: 'value'}, 'camp');
    make('agnes-kpi', {query: 'ad', value: 'value'}, 'ad');
    const accounts = make('agnes-filter', {param: 'account_ids', scope: 'report', label: 'Account', options: 'a1,a2', multiple: ''});
    const campaigns = make('agnes-filter', {param: 'campaign_ids', scope: 'report', label: 'Campaign', options: 'c1,c2', multiple: ''});
    await settle();
    const ticked = el => rows(el).filter(r => r.children[0].checked).map(r => r.children[1].text);
    tick(accounts, 'a2');
    await tap(account, 'a1');
    const own = {status: statusOf(account), runs: runs.length, ticked: ticked(accounts)};
    tick(accounts, 'a2');
    tick(campaigns, 'c1');
    await click(campaigns, 'Apply');
    const applied = runs.length;
    tick(campaigns, 'c2');
    await tap(account, 'a1');
    const cascade = {status: statusOf(account), runs: runs.length - applied, ticked: ticked(campaigns)};
    await click(campaigns, 'Reset');
    const from = runs.length;
    await tap(account, 'a1');
    return {own, cascade, after: runs.slice(from).map(r => [r.name, r.options.params]), shown: ticked(accounts)};
  },

  async only_values_every_number_accepts_are_clickable() {
    entries = {
      kq: {parameters: [{name: 'region', type: 'string', default: 'EU', allowed: ['EU', 'US']},
        {name: 'day', type: 'date', default: '2026-01-10', min: '2026-01-01', max: '2026-01-31'}]},
      regions: {parameters: []}, days: {parameters: []},
    };
    tables = {regions: {columns: ['region'], rows: [['EU'], ['APAC'], [null], ['US']]},
      days: {columns: ['day'], rows: [['2026-01-05'], ['2025-12-31'], ['2026-02-30'], ['2026-01-31'], ['soon']]}};
    make('agnes-kpi', {query: 'kq', value: 'value'}, 'k1');
    const regions = make('agnes-table', {query: 'regions', drill: 'region'}, 'r');
    const days = make('agnes-table', {query: 'days', drill: 'day'}, 'd');
    await settle();
    const offered = {regions: picks(regions).map(b => b.text), days: picks(days).map(b => b.text)};
    await tap(regions, 'US');
    const scalar = last().options.params;
    const readFrom = reads.length;
    await tap(regions, 'US');
    return {offered, scalar, again: reads.slice(readFrom), idle: stateOf(regions)};
  },

  async a_bar_label_hiding_two_values_is_not_clickable() {
    entries = {src: {parameters: []}, kq: {parameters: [LIST]}};
    tables = {src: {columns: ['name', 'id', 'n'], rows: [['Acme', 'id1', 5], ['Acme', 'id2', 3], ['Beta', 'id3', 2]]}};
    make('agnes-kpi', {query: 'kq', value: 'value'}, 'k1');
    const chart = make('agnes-chart', {query: 'src', type: 'bar', x: 'name', y: 'n', drill: 'accounts', 'drill-column': 'id'}, 'c1');
    await settle();
    const choices = picks(chart).map(b => [b.text, b.disabled, b.title]);
    const canvas = find(chart, n => n.tagName === 'CANVAS')[0];
    canvas.fire('click', {index: 0});
    await settle();
    const ambiguous = runs.length;
    canvas.fire('click', {index: 1});
    await settle();
    const dataset = charts[charts.length - 1].data.datasets[0];
    const light = dataset.borderColor[1];
    selectedLine = 'line-dark';
    schemeListeners.forEach(fn => fn({}));
    return {choices, ambiguous, sent: sent(0), outline: dataset.borderWidth, light, dark: dataset.borderColor[1],
      state: stateOf(chart), status: statusOf(chart)};
  },

  async clear_stays_reachable_when_the_source_empties_or_fails() {
    entries = {src: {parameters: []}, kq: {parameters: [LIST]}};
    tables = {src: {columns: ['account'], rows: [['A'], ['B']]}};
    make('agnes-kpi', {query: 'kq', value: 'value'}, 'k1');
    const table = make('agnes-table', {query: 'src', drill: 'accounts'}, 't1');
    await settle();
    await tap(table, 'A');
    const state = () => ({state: stateOf(table), clear: !resetOf(table).hidden, buttons: picks(table).length});
    tables.src = {columns: ['account'], rows: []};
    dataListeners.slice().forEach(fn => fn({}));
    await settle();
    const empty = state();
    tables.src = {columns: [], rows: [], last_error: 'warehouse_down'};
    dataListeners.slice().forEach(fn => fn({}));
    await settle();
    const failed = Object.assign(state(), {reason: table.textContent.indexOf('Warehouse down') >= 0});
    const runFrom = runs.length;
    const readFrom = reads.length;
    resetOf(table).fire('click');
    await settle();
    return {empty, failed, cleared: {runs: runs.length - runFrom, reads: reads.slice(readFrom), state: stateOf(table)}};
  },

  async a_filter_choice_outside_a_declaration_is_refused_before_sending() {
    entries = {kq: {parameters: [{name: 'region', type: 'string', default: 'EU', allowed: ['EU', 'US']},
      {name: 'day', type: 'date', default: '2026-01-10', min: '2026-01-01', max: '2026-01-31'}]}};
    make('agnes-kpi', {query: 'kq', value: 'value'}, 'k1');
    const region = make('agnes-filter', {param: 'region', for: 'k1', options: 'EU,ZZ'});
    const day = make('agnes-filter', {param: 'day', for: 'k1', options: '2026-01-05,2026-03-01'});
    await settle();
    const before = runs.length;
    await pick(region, 'ZZ');
    await pick(day, '2026-03-01');
    const refused = {runs: runs.length - before, region: selectOf(region).value, why: !!find(region, n => n.className === 'agnes-note' && n.text).length};
    await pick(day, '2026-01-05');
    return {refused, accepted: sent(before)};
  },

  async a_cascade_into_overlapping_controls_is_refused_whole() {
    const CAMP = {name: 'campaigns', type: 'string[]', default: [], all: true};
    entries = {acc: {parameters: []}, kq: {parameters: [LIST, CAMP]}};
    tables = {acc: {columns: ['account'], rows: [['A']]}};
    make('agnes-kpi', {query: 'kq', value: 'value'}, 'k1');
    make('agnes-kpi', {query: 'kq', value: 'value'}, 'k2');
    make('agnes-filter', {param: 'campaigns', for: 'k1', options: 'c1'});
    make('agnes-filter', {param: 'campaigns', for: 'k1,k2', options: 'c1'});
    const account = make('agnes-table', {query: 'acc', drill: 'accounts', 'drill-clears': 'campaigns'}, 't1');
    await settle();
    await tap(account, 'A');
    return {runs: runs.length, refused: statusOf(account) !== '', picked: picks(account).filter(b => b.attrs['aria-pressed'] === 'true').length};
  },

  async a_single_select_keeps_default_for_a_published_list() {
    entries = {kq: {parameters: [{name: 'accounts', type: 'string[]', default: ['A', 'B'], all: true}]}};
    make('agnes-kpi', {query: 'kq', value: 'value'}, 'k1');
    const filter = make('agnes-filter', {param: 'accounts', scope: 'report', label: 'Account', options: 'A,B,C'});
    await settle();
    const select = selectOf(filter);
    return {options: optionTexts(filter), selected: find(select, n => n.tagName === 'OPTION' && n.value === select.value)[0].text};
  },

  async an_invalid_drill_behaves_like_any_number() {
    entries = {src: {parameters: [LIST]}, kq: {parameters: [LIST]}, acc: {parameters: []}};
    tables = {src: {columns: ['account', 'n'], rows: [['A', 1]]}, acc: {columns: ['account'], rows: [['A'], ['B']]}};
    make('agnes-kpi', {query: 'kq', value: 'value'}, 'k1');
    make('agnes-kpi', {query: 'kq', value: 'value'}, 'k2');
    const filter = make('agnes-filter', {param: 'accounts', scope: 'report', options: 'A,B'});
    const line = make('agnes-chart', {query: 'src', x: 'account', y: 'n', drill: 'accounts'}, 'l1');
    const table = make('agnes-table', {query: 'acc', drill: 'accounts'}, 't1');
    await settle();
    await tap(table, 'A');
    const from = runs.length;
    make('agnes-filter', {param: 'accounts', for: 'k1', options: 'A,B'});
    await settle();
    await pick(filter, 'B');
    return {line: {sent: sent(0, 'src'), state: stateOf(line)}, table: {state: stateOf(table), reset: !resetOf(table).hidden,
      note: noteOf(table) !== ''}, afterOverlap: sent(from, 'kq').length > 0};
  },

  async two_unapplied_filters_can_each_be_reset() {
    entries = {kq: {parameters: [LIST]}};
    make('agnes-kpi', {query: 'kq', value: 'value'}, 'k1');
    const first = make('agnes-filter', {param: 'accounts', scope: 'report', label: 'First', options: 'A,B', multiple: ''});
    const second = make('agnes-filter', {param: 'accounts', scope: 'report', label: 'Second', options: 'A,B', multiple: ''});
    await settle();
    const ticked = el => rows(el).filter(r => r.children[0].checked).map(r => r.children[1].text);
    tick(first, 'A');
    tick(second, 'B');
    await click(first, 'Reset');
    await click(second, 'Reset');
    return {first: ticked(first), second: ticked(second), runs: runs.length};
  },

  async late_and_reattached_controls_show_the_current_choice() {
    entries = {src: {parameters: []}, kq: {parameters: [LIST]}};
    tables = {src: {columns: ['account'], rows: [['A'], ['B']]}};
    make('agnes-kpi', {query: 'kq', value: 'value'}, 'k1');
    const table = make('agnes-table', {query: 'src', drill: 'accounts'}, 't1');
    await settle();
    await tap(table, 'A');
    const late = make('agnes-filter', {param: 'accounts', scope: 'report', options: 'A,B'});
    await settle();
    const select = selectOf(late);
    const lateShows = find(select, n => n.tagName === 'OPTION' && n.value === select.value)[0].text;
    table.isConnected = false;
    table.disconnectedCallback();
    await pick(late, 'B');
    table.isConnected = true;
    table.connectedCallback();
    await settle();
    return {lateShows, reattached: picks(table).filter(b => b.attrs['aria-pressed'] === 'true').map(b => b.text),
      status: statusOf(table)};
  },

  async focus_stays_in_the_source_when_its_result_or_reset_goes_away() {
    const REGION = {name: 'region', type: 'string', default: 'EU'};
    entries = {src: {parameters: [REGION]}, kq: {parameters: [LIST]}};
    tables = {src: {columns: ['account'], rows: [['A'], ['B']]}};
    window.Agnes.run = (name, options) => {
      runs.push({name, options: JSON.parse(JSON.stringify(options))});
      return Promise.resolve(Object.assign({columns: ['value'], rows: [[2]]}, tables[name], {filters_echo: {params: options.params || {}}}));
    };
    make('agnes-kpi', {query: 'kq', value: 'value'}, 'k1');
    const region = make('agnes-filter', {param: 'region', for: 't1', options: 'EU,US'});
    const table = make('agnes-table', {query: 'src', drill: 'accounts'}, 't1');
    await settle();
    pickOf(table, 'A').focus();
    const select = selectOf(region);
    select.value = find(select, n => n.tagName === 'OPTION' && n.text === 'US')[0].value;
    select.fire('change');
    const pending = table.contains(document.activeElement);
    await settle();
    await tap(table, 'B');
    resetOf(table).focus();
    resetOf(table).fire('click');
    await settle();
    return {pending, afterReset: table.contains(document.activeElement) && document.activeElement !== resetOf(table)};
  },

  async a_period_change_during_a_click_burst_waits_for_the_same_flush() {
    entries = {src: {parameters: []}, kq: {parameters: [LIST].concat(DATES)}};
    tables = {src: {columns: ['account'], rows: [['A'], ['B']]}};
    const kpi = make('agnes-kpi', {query: 'kq', value: 'value'}, 'k1');
    const table = make('agnes-table', {query: 'src', drill: 'accounts'}, 't1');
    await settle();
    pickOf(table, 'A').fire('click');
    kpi.applyRange({last_days: 7});
    pickOf(table, 'B').fire('click');
    await settle();
    return {sent: sent(0, 'kq')};
  },

  async every_bar_is_reachable_from_choose_values() {
    entries = {src: {parameters: []}, kq: {parameters: [LIST]}};
    tables = {src: {columns: ['account', 'n'], rows: Array.from({length: 450}, (_, i) => ['v' + String(i).padStart(3, '0'), i])}};
    make('agnes-kpi', {query: 'kq', value: 'value'}, 'k1');
    const chart = make('agnes-chart', {query: 'src', type: 'bar', x: 'account', y: 'n', drill: 'accounts'}, 'c1');
    await settle();
    const more = () => find(chart, n => n.tagName === 'BUTTON' && n.text === 'Show more')[0];
    const counts = [picks(chart).length];
    more().fire('click');
    counts.push(picks(chart).length);
    more().fire('click');
    counts.push(picks(chart).length);
    return {counts, moreHidden: !!more().hidden, last: picks(chart).pop().text};
  },

  async a_drill_source_connecting_before_the_helper_does_not_throw() {
    entries = {src: {parameters: []}, kq: {parameters: [LIST]}};
    tables = {src: {columns: ['account'], rows: [['A']]}};
    const Agnes = window.Agnes;
    make('agnes-table', {query: 'src', drill: 'accounts'}, 't1');
    delete window.Agnes;
    make('agnes-kpi', {query: 'kq', value: 'value'}, 'k1');
    window.Agnes = Agnes;
    await settle();
    return {ok: true};
  },

  async two_drills_on_overlapping_numbers_both_stay_off() {
    entries = {src: {parameters: []}, kq: {parameters: [LIST]}};
    tables = {src: {columns: ['account'], rows: [['A'], ['B']]}};
    make('agnes-kpi', {query: 'kq', value: 'value'}, 'k1');
    make('agnes-kpi', {query: 'kq', value: 'value'}, 'k2');
    const narrow = make('agnes-table', {query: 'src', drill: 'accounts', 'drill-for': 'k1'}, 't1');
    const wide = make('agnes-table', {query: 'src', drill: 'accounts', 'drill-for': 'k1,k2'}, 't2');
    await settle();
    const enabled = el => picks(el).filter(b => !b.disabled);
    const before = {narrow: enabled(narrow).length, wide: enabled(wide).length};
    for (const el of [narrow, wide]) {
      const button = enabled(el)[0];
      if (button) { button.fire('click'); await settle(); }
    }
    return {before, after: {narrow: enabled(narrow).length, wide: enabled(wide).length},
      notes: [noteOf(narrow) !== '', noteOf(wide) !== ''], runs: runs.length};
  },

  async a_parent_click_cannot_clear_a_child_that_lost_its_numbers() {
    const CAMP = {name: 'campaigns', type: 'string[]', default: [], all: true};
    entries = {acc: {parameters: []}, camp: {parameters: []}, kq: {parameters: [LIST, CAMP]}};
    tables = {acc: {columns: ['account'], rows: [['A']]}, camp: {columns: ['campaign'], rows: [['c1']]}};
    make('agnes-kpi', {query: 'kq', value: 'value'}, 'k1');
    make('agnes-kpi', {query: 'kq', value: 'value'}, 'k2');
    const parent = make('agnes-table', {query: 'acc', drill: 'accounts', 'drill-clears': 'campaigns'}, 'p1');
    const child = make('agnes-table', {query: 'camp', drill: 'campaigns'}, 'c1');
    await settle();
    await tap(child, 'c1');
    make('agnes-filter', {param: 'campaigns', for: 'k1', options: 'c1'});
    await settle();
    const from = runs.length;
    await tap(parent, 'A');
    return {childOff: noteOf(child) !== '', runs: runs.length - from, refused: statusOf(parent) !== '' && statusOf(parent).indexOf('Filtering') < 0,
      picked: picks(parent).filter(b => b.attrs['aria-pressed'] === 'true').length};
  },

  async a_parent_click_cannot_clear_a_child_whose_column_went_missing() {
    const CAMP = {name: 'campaigns', type: 'string[]', default: [], all: true};
    entries = {acc: {parameters: []}, camp: {parameters: []}, kq: {parameters: [LIST, CAMP]}};
    tables = {acc: {columns: ['account'], rows: [['A']]}, camp: {columns: ['campaign'], rows: [['c1']]}};
    make('agnes-kpi', {query: 'kq', value: 'value'}, 'k1');
    const parent = make('agnes-table', {query: 'acc', drill: 'accounts', 'drill-clears': 'campaigns'}, 'p1');
    const child = make('agnes-table', {query: 'camp', drill: 'campaigns', 'drill-column': 'campaign'}, 'c1');
    await settle();
    await tap(child, 'c1');
    tables.camp = {columns: ['other'], rows: [['x']]};
    dataListeners.slice().forEach(fn => fn({}));
    await settle();
    const from = runs.length;
    await tap(parent, 'A');
    return {childOff: noteOf(child) !== '', runs: sent(from),
      picked: picks(parent).filter(b => b.attrs['aria-pressed'] === 'true').length};
  },

  async focus_returns_to_the_same_row_when_its_result_comes_back() {
    const REGION = {name: 'region', type: 'string', default: 'EU'};
    entries = {src: {parameters: [REGION]}, kq: {parameters: [LIST]}};
    tables = {src: {columns: ['account'], rows: [['A'], ['B']]}};
    window.Agnes.run = (name, options) => {
      runs.push({name, options: JSON.parse(JSON.stringify(options))});
      return Promise.resolve(Object.assign({columns: ['value'], rows: [[2]]}, tables[name], {filters_echo: {params: options.params || {}}}));
    };
    make('agnes-kpi', {query: 'kq', value: 'value'}, 'k1');
    const region = make('agnes-filter', {param: 'region', for: 't1', options: 'EU,US,APAC'});
    const table = make('agnes-table', {query: 'src', drill: 'accounts'}, 't1');
    await settle();
    const choose = text => {
      const select = selectOf(region);
      select.value = find(select, n => n.tagName === 'OPTION' && n.text === text)[0].value;
      select.fire('change');
    };
    pickOf(table, 'B').focus();
    choose('US');
    const pending = document.activeElement !== pickOf(table, 'B');
    await settle();
    const back = document.activeElement === pickOf(table, 'B');
    pickOf(table, 'B').focus();
    choose('APAC');
    selectOf(region).focus();
    await settle();
    return {pending, back, moved: document.activeElement === selectOf(region)};
  },

  async focus_memory_ends_when_the_reader_moves_or_the_query_changes() {
    const REGION = {name: 'region', type: 'string', default: 'EU'};
    entries = {src: {parameters: [REGION]}, other: {parameters: [REGION]}, kq: {parameters: [LIST]}};
    tables = {src: {columns: ['account'], rows: [['A'], ['B']]}, other: {columns: ['account'], rows: [['A'], ['B']]}};
    window.Agnes.run = (name, options) => {
      runs.push({name, options: JSON.parse(JSON.stringify(options))});
      return Promise.resolve(Object.assign({columns: ['value'], rows: [[2]]}, tables[name], {filters_echo: {params: options.params || {}}}));
    };
    make('agnes-kpi', {query: 'kq', value: 'value'}, 'k1');
    const region = make('agnes-filter', {param: 'region', for: 't1', options: 'EU,US,APAC'});
    const table = make('agnes-table', {query: 'src', drill: 'accounts'}, 't1');
    await settle();
    const choose = text => {
      const select = selectOf(region);
      select.value = find(select, n => n.tagName === 'OPTION' && n.text === text)[0].value;
      select.fire('change');
    };
    await tap(table, 'A');
    pickOf(table, 'B').focus();
    choose('US');
    const fallback = document.activeElement;
    selectOf(region).focus();
    fallback.focus();
    await settle();
    const returned = document.activeElement === fallback;
    pickOf(table, 'B').focus();
    choose('APAC');
    const second = document.activeElement;
    table.setAttribute('query', 'other');
    table.update();
    await settle();
    return {returned, requeried: document.activeElement === second};
  },

  async choose_values_offer_only_the_current_result() {
    const CAMP = {name: 'campaigns', type: 'string[]', default: [], all: true};
    entries = {acc: {parameters: []}, camp: {parameters: [LIST]}, ad: {parameters: [LIST, CAMP]}};
    tables = {acc: {columns: ['account'], rows: [['A'], ['B']]}, camp: {columns: ['campaign', 'n'], rows: [['c1', 1], ['c2', 2]]}};
    const parent = make('agnes-table', {query: 'acc', drill: 'accounts', 'drill-clears': 'campaigns'}, 'p1');
    const chart = make('agnes-chart', {query: 'camp', type: 'bar', x: 'campaign', y: 'n', drill: 'campaigns'}, 'c1');
    make('agnes-kpi', {query: 'ad', value: 'value'}, 'k1');
    await settle();
    const before = picks(chart).filter(b => !b.disabled).length;
    const answers = [];
    window.Agnes.run = (name, options) => {
      runs.push({name, options: JSON.parse(JSON.stringify(options))});
      if (name !== 'camp') { return Promise.resolve({columns: ['value'], rows: [[2]], filters_echo: {params: options.params}}); }
      return new Promise(resolve => answers.push({params: options.params, resolve}));
    };
    await tap(parent, 'A');
    const pending = picks(chart).filter(b => !b.disabled).length;
    answers.forEach(a => a.resolve({columns: ['campaign', 'n'], rows: [['c9', 1]], filters_echo: {params: a.params}}));
    await settle();
    return {before, pending, after: picks(chart).filter(b => !b.disabled).map(b => b.text), reset: !!resetOf(parent) && !resetOf(parent).hidden};
  },

  async a_signed_out_snapshot_keeps_its_numbers_and_says_why() {
    window.Agnes.freshness = () => ({mode: 'viewer', queries: [{name: 'kq'}], can_filter: false});
    entries = {src: {parameters: []}, kq: {parameters: [LIST]}};
    tables = {src: {columns: ['account'], rows: [['A'], ['B']]}};
    const kpi = make('agnes-kpi', {query: 'kq', value: 'value'}, 'k1');
    const table = make('agnes-table', {query: 'src', drill: 'accounts'}, 't1');
    await settle();
    const enabled = picks(table).filter(b => !b.disabled);
    if (enabled.length) { enabled[0].fire('click'); await settle(); }
    return {buttons: enabled.length, off: table.getAttribute('data-agnes-filter-off'), runs: runs.length, shown: kpi.textContent};
  },

  async an_explicit_target_reattached_later_takes_the_current_choice() {
    entries = {src: {parameters: []}, kq: {parameters: [LIST]}};
    tables = {src: {columns: ['account'], rows: [['A'], ['B']]}};
    make('agnes-kpi', {query: 'kq', value: 'value'}, 'k1');
    const second = make('agnes-kpi', {query: 'kq', value: 'value'}, 'k2');
    const table = make('agnes-table', {query: 'src', drill: 'accounts', 'drill-for': 'k1,k2'}, 't1');
    await settle();
    await tap(table, 'A');
    const detach = () => { second.isConnected = false; delete byId.k2; second.disconnectedCallback(); };
    const attach = async () => { second.isConnected = true; byId.k2 = second; second.connectedCallback(); await settle(); };
    detach();
    await tap(table, 'B');
    await attach();
    const changed = second.textContent;
    detach();
    resetOf(table).fire('click');
    await settle();
    await attach();
    const cleared = second.textContent;
    detach();
    await tap(table, 'A');
    const fresh = make('agnes-kpi', {query: 'kq', value: 'value'}, 'k2');
    await settle();
    return {changed: changed.indexOf('Filtered by accounts: B') >= 0, cleared: cleared.indexOf('Filtered by') < 0,
      fresh: fresh.textContent.indexOf('Filtered by accounts: A') >= 0};
  },

  async two_plain_filters_apply_independently() {
    entries = {kq: {parameters: [LIST]}};
    make('agnes-kpi', {query: 'kq', value: 'value'}, 'k1');
    const first = make('agnes-filter', {param: 'accounts', scope: 'report', options: 'A,B', multiple: ''});
    const second = make('agnes-filter', {param: 'accounts', scope: 'report', options: 'A,B', multiple: ''});
    await settle();
    const ticked = el => rows(el).filter(r => r.children[0].checked).map(r => r.children[1].text);
    tick(first, 'A');
    tick(second, 'B');
    await click(first, 'Apply');
    const afterFirst = {sent: sent(0), second: ticked(second)};
    await click(second, 'Apply');
    return {afterFirst, last: last().options.params};
  },

  async an_ask_agnes_pick_click_never_filters() {
    entries = {src: {parameters: []}, kq: {parameters: [LIST]}};
    tables = {src: {columns: ['account'], rows: [['A'], ['B']]}};
    make('agnes-kpi', {query: 'kq', value: 'value'}, 'k1');
    const table = make('agnes-table', {query: 'src', drill: 'accounts'}, 't1');
    await settle();
    document.currentScript = {getAttribute: name => (name === 'data-origin' ? 'https://agnes.example' : null)};
    const posted = [];
    vm.runInNewContext(ASK, {window, document, parent: {postMessage: m => posted.push(m.type)}, Math, String, Object, Array,
      JSON, Number, Promise, Date, isFinite, isNaN, parseInt});
    const mode = next => (windowListeners.message || []).forEach(fn => fn({data: {type: 'ask-mode', mode: next}}));
    mode('pick');
    await tap(table, 'A');
    const during = {runs: runs.length, pressed: picks(table).filter(b => b.attrs['aria-pressed'] === 'true').length, posted: posted.slice()};
    mode('off');
    await tap(table, 'A');
    return {during, after: sent(0)};
  },

  async plain_explicit_filters_keep_a_reattached_panel_as_before() {
    entries = {kq: {parameters: [LIST]}, kr: {parameters: [LIST]}};
    const kpi = make('agnes-kpi', {query: 'kq', value: 'value'}, 'k1');
    const other = make('agnes-kpi', {query: 'kr', value: 'value'}, 'k2');
    const first = make('agnes-filter', {param: 'accounts', for: 'k1', options: 'A,B'});
    const second = make('agnes-filter', {param: 'accounts', for: 'k1', options: 'A,B'});
    const lone = make('agnes-filter', {param: 'accounts', for: 'k2', options: 'A,B'});
    make('agnes-filter', {param: 'accounts', for: 'k2', options: 'A,B'});
    await settle();
    const cycle = async (el, id) => {
      el.isConnected = false; delete byId[id]; el.disconnectedCallback();
      el.isConnected = true; byId[id] = el; el.connectedCallback();
      await settle();
    };
    await pick(second, 'B');
    await pick(first, 'A');
    await cycle(kpi, 'k1');
    await pick(lone, 'A');
    await cycle(other, 'k2');
    return {latest: kpi.textContent.indexOf('Filtered by accounts: A') >= 0, untouched: other.textContent.indexOf('Filtered by accounts: A') >= 0};
  },

  async a_report_reset_clears_a_remembered_explicit_choice() {
    entries = {src: {parameters: []}, kq: {parameters: [LIST]}};
    tables = {src: {columns: ['account'], rows: [['A'], ['B']]}};
    const panel = make('agnes-kpi', {query: 'kq', value: 'value'}, 'k1');
    make('agnes-kpi', {query: 'kq', value: 'value'}, 'k2');
    const table = make('agnes-table', {query: 'src', drill: 'accounts', 'drill-for': 'k1'}, 't1');
    await settle();
    await tap(table, 'A');
    panel.isConnected = false;
    delete byId.k1;
    panel.disconnectedCallback();
    const filter = make('agnes-filter', {param: 'accounts', scope: 'report', options: 'A,B'});
    await settle();
    await click(filter, 'Reset');
    const from = runs.length;
    panel.isConnected = true;
    byId.k1 = panel;
    panel.connectedCallback();
    await settle();
    return {sent: sent(from, 'kq'), shown: panel.textContent.indexOf('Filtered by') < 0};
  },

  async a_param_filter_on_a_signed_out_snapshot() {
    window.Agnes.freshness = () => ({mode: 'viewer', queries: [{name: 'kq'}], can_filter: DATA.can});
    entries = {kq: {parameters: [LIST]}};
    const kpi = make('agnes-kpi', {query: 'kq', value: 'value'}, 'k1');
    const filter = make('agnes-filter', {param: 'accounts', scope: 'report', options: 'A,B'});
    await settle();
    return {disabled: !!selectOf(filter).disabled, off: filter.getAttribute('data-agnes-filter-off'), runs: runs.length,
      shown: kpi.textContent.indexOf('Filtered by') < 0};
  },

  async a_dimension_filter_on_a_signed_out_snapshot() {
    window.Agnes.freshness = () => ({mode: 'viewer', queries: [{name: 'kq'}], can_filter: DATA.can});
    entries = {kq: {reader_filters: ['region']}};
    make('agnes-kpi', {query: 'kq', value: 'value'}, 'k1');
    const filter = make('agnes-filter', {dimension: 'region', for: 'k1', options: 'EU,US'});
    await settle();
    return {disabled: !!selectOf(filter).disabled, off: filter.getAttribute('data-agnes-filter-off'),
      reset: !!button(filter, 'Reset').disabled};
  },

  async a_time_filter_on_a_signed_out_snapshot() {
    window.Agnes.freshness = () => ({mode: 'viewer', queries: [{name: 'kq'}], can_filter: DATA.can});
    entries = {kq: {parameters: DATES}};
    make('agnes-kpi', {query: 'kq', value: 'value'}, 'k1');
    const period = make('agnes-time-filter', {scope: 'report', presets: '7'});
    await settle();
    return {disabled: !!selectOf(period).disabled, off: period.getAttribute('data-agnes-filter-off'),
      reset: !!button(period, 'Reset').disabled};
  },

  async a_stale_filter_reset_still_clears_the_drilled_child() {
    const CAMP = {name: 'campaigns', type: 'string[]', default: [], all: true};
    entries = {acc: {parameters: []}, camp: {parameters: [LIST]}, ad: {parameters: [LIST, CAMP]}};
    tables = {acc: {columns: ['account'], rows: [['a1'], ['a2']]}, camp: {columns: ['campaign'], rows: [['c1'], ['c2']]}};
    window.Agnes.run = (name, options) => {
      runs.push({name, options: JSON.parse(JSON.stringify(options))});
      return Promise.resolve(Object.assign({columns: ['value'], rows: [[2]]}, tables[name], {filters_echo: {params: options.params || {}}}));
    };
    make('agnes-table', {query: 'acc', drill: 'accounts', 'drill-clears': 'campaigns'}, 'p1');
    const campaign = make('agnes-table', {query: 'camp', drill: 'campaigns'}, 'c1');
    const ad = make('agnes-kpi', {query: 'ad', value: 'value'}, 'k1');
    const first = make('agnes-filter', {param: 'accounts', scope: 'report', options: 'a1,a2'});
    const second = make('agnes-filter', {param: 'accounts', scope: 'report', options: 'a1,a2'});
    await settle();
    await pick(first, 'a1');
    const select = selectOf(second);
    const follows = find(select, n => n.tagName === 'OPTION' && n.value === select.value)[0].text;
    await tap(campaign, 'c1');
    await click(second, 'Reset');
    return {follows, ad: ad.textContent.indexOf('Filtered by') < 0};
  },

  async resetting_one_drill_group_keeps_the_other_groups_choice() {
    entries = {src: {parameters: []}, kq: {parameters: [LIST]}};
    tables = {src: {columns: ['account'], rows: [['A'], ['B']]}};
    make('agnes-kpi', {query: 'kq', value: 'value'}, 'k1');
    const panel = make('agnes-kpi', {query: 'kq', value: 'value'}, 'k2');
    make('agnes-kpi', {query: 'kq', value: 'value'}, 'k3');
    const one = make('agnes-table', {query: 'src', drill: 'accounts', 'drill-for': 'k1'}, 't1');
    const two = make('agnes-table', {query: 'src', drill: 'accounts', 'drill-for': 'k2,k3'}, 't2');
    await settle();
    await tap(one, 'A');
    await tap(two, 'B');
    panel.isConnected = false;
    delete byId.k2;
    panel.disconnectedCallback();
    resetOf(one).fire('click');
    await settle();
    panel.isConnected = true;
    byId.k2 = panel;
    panel.connectedCallback();
    await settle();
    const kept = panel.textContent.indexOf('Filtered by accounts: B') >= 0;
    const reset = picks(one).filter(b => b.attrs['aria-pressed'] === 'true').length;
    ['k2', 'k3'].forEach(id => { const el = byId[id]; el.isConnected = false; delete byId[id]; el.disconnectedCallback(); });
    const from = runs.length;
    await tap(one, 'A');
    return {kept, reset, alone: sent(from)};
  },

  async controls_turn_off_when_the_page_disconnects() {
    let lost = false;
    window.Agnes.freshness = () => ({mode: 'viewer', queries: [{name: 'kq'}], can_filter: !lost, disconnected: lost});
    entries = {kq: {parameters: [LIST].concat(DATES), reader_filters: ['region']}, src: {parameters: []}};
    tables = {src: {columns: ['account'], rows: [['A']]}};
    make('agnes-kpi', {query: 'kq', value: 'value'}, 'k1');
    const param = make('agnes-filter', {param: 'accounts', scope: 'report', options: 'A,B'});
    const dimension = make('agnes-filter', {dimension: 'region', for: 'k1', options: 'EU,US'});
    const period = make('agnes-time-filter', {scope: 'report', presets: '7'});
    const table = make('agnes-table', {query: 'src', drill: 'accounts'}, 't1');
    await settle();
    const before = [param, dimension, period].map(el => !!selectOf(el).disabled).concat([picks(table).filter(b => !b.disabled).length]);
    lost = true;
    (docListeners['agnes:data-disconnected'] || []).forEach(fn => fn({type: 'agnes:data-disconnected'}));
    await settle();
    const after = [param, dimension, period].map(el => !!selectOf(el).disabled).concat([picks(table).filter(b => !b.disabled).length]);
    const reasons = [param, dimension, period, table].map(el => el.getAttribute('data-agnes-filter-off'));
    return {before, after, reasons, runs: runs.length};
  },

  async a_cascade_retires_the_choice_of_a_detached_child_target() {
    const CAMP = {name: 'campaigns', type: 'string[]', default: [], all: true};
    entries = {acc: {parameters: []}, camp: {parameters: [LIST]}, kq: {parameters: [LIST, CAMP]}};
    tables = {acc: {columns: ['account'], rows: [['a1'], ['a2']]}, camp: {columns: ['campaign'], rows: [['c1'], ['c2']]}};
    window.Agnes.run = (name, options) => {
      runs.push({name, options: JSON.parse(JSON.stringify(options))});
      return Promise.resolve(Object.assign({columns: ['value'], rows: [[2]]}, tables[name], {filters_echo: {params: options.params || {}}}));
    };
    const parent = make('agnes-table', {query: 'acc', drill: 'accounts', 'drill-clears': 'campaigns'}, 'p1');
    const child = make('agnes-table', {query: 'camp', drill: 'campaigns', 'drill-for': 'k1'}, 'c1');
    const panel = make('agnes-kpi', {query: 'kq', value: 'value'}, 'k1');
    await settle();
    await tap(parent, 'a1');
    await tap(child, 'c1');
    panel.isConnected = false;
    delete byId.k1;
    panel.disconnectedCallback();
    await tap(parent, 'a2');
    const from = runs.length;
    panel.isConnected = true;
    byId.k1 = panel;
    panel.connectedCallback();
    await settle();
    return {sent: sent(from, 'kq'), childPicked: picks(child).filter(b => b.attrs['aria-pressed'] === 'true').length};
  },

  async a_cascade_passes_through_a_drill_with_detached_targets() {
    const CAMP = {name: 'campaigns', type: 'string[]', default: [], all: true};
    const GROUPS = {name: 'groups', type: 'string[]', default: [], all: true};
    entries = {acc: {parameters: []}, camp: {parameters: [LIST]}, grp: {parameters: [LIST]},
      kc: {parameters: [LIST, CAMP]}, kg: {parameters: [LIST, GROUPS]}};
    tables = {acc: {columns: ['account'], rows: [['a1'], ['a2']]}, camp: {columns: ['campaign'], rows: [['c1']]},
      grp: {columns: ['group'], rows: [['g1']]}};
    window.Agnes.run = (name, options) => {
      runs.push({name, options: JSON.parse(JSON.stringify(options))});
      return Promise.resolve(Object.assign({columns: ['value'], rows: [[2]]}, tables[name], {filters_echo: {params: options.params || {}}}));
    };
    const parent = make('agnes-table', {query: 'acc', drill: 'accounts', 'drill-clears': 'campaigns'}, 'p1');
    const campaign = make('agnes-table', {query: 'camp', drill: 'campaigns', 'drill-for': 'k1', 'drill-clears': 'groups'}, 'c1');
    const group = make('agnes-table', {query: 'grp', drill: 'groups'}, 'g1');
    const hidden = make('agnes-kpi', {query: 'kc', value: 'value'}, 'k1');
    make('agnes-kpi', {query: 'kg', value: 'value'}, 'k2');
    await settle();
    await tap(parent, 'a1');
    await tap(campaign, 'c1');
    await tap(group, 'g1');
    hidden.isConnected = false;
    delete byId.k1;
    hidden.disconnectedCallback();
    const from = runs.length;
    await tap(parent, 'a2');
    return {visible: sent(from, 'kg'), groupPicked: picks(group).filter(b => b.attrs['aria-pressed'] === 'true').length};
  },

  async a_filter_waits_for_the_report_before_saying_nothing_takes_it() {
    let loaded = false;
    window.Agnes.freshness = () => (loaded ? {mode: 'viewer', queries: [{name: 's'}]} : {mode: 'none', queries: []});
    const known = window.Agnes.query;
    window.Agnes.query = name => (loaded ? known(name) : null);
    entries = {s: {parameters: [LIST]}};
    make('agnes-kpi', {query: 's', value: 'value'}, 'k1');
    const filter = make('agnes-filter', {param: 'accounts', scope: 'report', options: 'A,B'});
    await settle();
    const early = filter.textContent;
    const busy = filter.attrs['aria-busy'];
    loaded = true;
    dataListeners.slice().forEach(fn => fn({}));
    await settle();
    return {early, busy, settled: filter.hasAttribute('aria-busy'), offered: optionTexts(filter)};
  },
};

scenarios[SCENARIO]().then(r => console.log(JSON.stringify(r)), e => { console.error(e); process.exit(1); });
"""


def _filter(scenario: str, data: object = None) -> dict:
    node = shutil.which("node")
    if not node:
        pytest.skip("Node is needed to execute the report components")
    script = (
        _FILTER_HARNESS.replace("__DATA__", json.dumps(data))
        .replace("__COMPONENTS__", json.dumps(str(COMPONENTS)))
        .replace("__ASK__", json.dumps(str(ASK_HELPER)))
        .replace("__SCENARIO__", json.dumps(scenario))
    )
    run = subprocess.run([node, "-"], input=script, capture_output=True, encoding="utf-8", timeout=20, check=False)
    assert run.returncode == 0, run.stderr
    return json.loads(run.stdout.strip().splitlines()[-1])


def test_a_param_filter_sends_its_values_with_the_period_in_one_params_object():
    result = _filter("param_with_period")
    assert result["offered"] == ["All", "A", "B"]
    assert result["sent"] == {"params": {"from": {"days_ago": 7}, "to": {"days_ago": 1}, "accounts": ["A"]}}
    assert "Filtered by accounts: A; period: 2026-11-23 to 2026-11-29" in result["shown"]


def test_a_report_period_change_keeps_param_choices_on_a_query_without_dates():
    result = _filter("report_period_keeps_params")
    assert result["sent"] == {"params": {"accounts": ["A"]}}
    assert result["newRuns"] == 1 and result["newReads"] == 0


def test_reset_clears_only_its_param_and_an_empty_list_is_its_own_choice():
    result = _filter("reset_and_empty_list")
    assert result["initialRegion"] == "o0"
    period = {"from": "2026-01-01", "to": "2026-01-15"}
    assert result["empty"] == {**period, "accounts": []}
    assert result["both"] == {**period, "accounts": [], "region": "US"}
    assert result["afterReset"] == {**period, "region": "US"}
    assert result["plainEmpty"] == {"name": "d", "options": {"params": {"accounts": []}}}
    assert result["resetRuns"] == 0 and result["resetReads"] == 1


def test_targets_must_agree_on_the_param_and_all_needs_every_target():
    clash = _filter("disagreeing_targets")
    assert "This filter's targets disagree on accounts" in clash["text"]
    assert clash["disabled"] is True and clash["why"] == "This filter's targets disagree on accounts"
    assert "multiple needs a list parameter" in clash["multi"]
    assert "Use either param or dimension, not both" in clash["both"]
    assert clash["runs"] == 0

    mixed = _filter("all_needs_every_target")
    assert mixed["report"] == ["Default", "A", "B"]
    assert mixed["one"] == ["All", "A", "B"]
    assert mixed["applyDisabled"] is True and mixed["applyWhy"] == "Pick at least one value"


def test_a_selection_the_server_would_refuse_cannot_be_applied():
    result = _filter("limits_before_apply")
    assert result["over"] == {"disabled": True, "why": "Pick at most 100 values (101 picked)"}
    assert result["long"]["disabled"] is True and "too long" in result["long"]["why"]
    assert result["fine"] == {"disabled": False, "why": ""}
    assert result["slash"]["disabled"] is True and "backslash" in result["slash"]["why"]
    assert result["runs"] == 0


def test_options_from_a_query_are_typed_and_applied_values_survive_a_refresh():
    result = _filter("typed_options_survive_refresh")
    assert result["offered"] == ["3", "1", "7"]
    assert result["sent"] == {"ids": [1]}
    assert result["kept"] == [["3", False], ["1", True]]
    assert "Options unavailable" in result["unsafe"]
    assert "Options unavailable" in result["objects"]


def test_search_narrows_options_ignoring_case_and_accents_and_keeps_hidden_choices():
    result = _filter("search_narrows_options")
    assert result["narrowed"] == ["Škoda Auto"]
    assert result["sent"] == {"accounts": ["Škoda Auto", "Tesla"]}
    assert "No option matches" in result["none"]


def _server_bytes(values):
    return len(json.dumps({"accounts": sorted(values)}, sort_keys=True, separators=(",", ":")))


def test_the_size_check_encodes_params_exactly_like_the_server():
    result = _filter("encoded_like_the_server")
    sets = {
        "ascii": [f"v{i}".ljust(42, "x") for i in range(90)],
        "pairs32": ["\U0001f600" * 10 + f"{i:02d}" for i in range(32)],
        "pairs33": ["\U0001f600" * 10 + f"{i:02d}" for i in range(33)],
    }
    assert {key: _server_bytes(values) > 4096 for key, values in sets.items()} == {
        "ascii": False,
        "pairs32": False,
        "pairs33": True,
    }
    assert result == {"ascii": False, "pairs32": False, "pairs33": True}


@pytest.mark.parametrize(
    ("scenario", "refusal"),
    [
        ("late_component_of_another_type", "This number does not support Accounts filtering"),
        ("late_date_target", "This number does not support Accounts filtering"),
        ("late_panel_declares_another_type", "This number does not support Cutoff filtering"),
        ("late_date_target_impossible_day", "This number does not support Accounts filtering"),
    ],
)
def test_a_late_panel_refuses_a_report_value_that_does_not_fit_its_declaration(scenario, refusal):
    result = _filter(scenario)
    assert result["newRuns"] == []
    assert refusal in result["late"]


def test_a_published_default_missing_from_the_options_is_shown_and_kept_on_apply():
    result = _filter("default_outside_options")
    assert result["listed"] == [["B", False], ["A", True]]
    assert result["shown"] == "A"
    assert result["sent"] == {"accounts": ["A"]}


def test_a_data_sync_with_the_same_options_keeps_the_control_and_its_focus():
    result = _filter("sync_keeps_the_control")
    assert result["same"] is True
    assert result["checked"] == [["a", True]]


def test_a_single_select_never_lists_more_than_the_cap():
    result = _filter("single_select_stays_within_the_cap")
    assert result == {"count": 200, "kept": True}


def test_a_kpi_target_keeps_the_period_its_value_query_does_not_take():
    result = _filter("kpi_target_keeps_its_period")
    assert result["pickerHidden"] is False
    assert result["target"] == {"params": {"from": {"days_ago": 7}, "to": {"days_ago": 1}}}
    assert result["value"] == {"params": {"accounts": ["A"]}}


def test_the_size_check_measures_each_request_a_query_would_really_get():
    ids = [f"id{i:02d}" + "x" * 34 for i in range(99)]
    value = len(json.dumps({"accounts": ids}, separators=(",", ":")))
    combined = len(json.dumps({"accounts": ids, "from": {"days_ago": 7}, "to": {"days_ago": 1}}, separators=(",", ":")))
    assert value <= 4096 < combined
    result = _filter("size_check_counts_each_real_request")
    assert (result["disabled"], result["why"]) == (False, "")
    sent = {request["name"]: request["params"] for request in result["sent"]}
    assert sent == {"v": {"accounts": sorted(ids)}, "t": {"from": {"days_ago": 7}, "to": {"days_ago": 1}}}
    for params in sent.values():
        assert len(json.dumps(params, sort_keys=True, separators=(",", ":"))) <= 4096


def test_a_reattached_panel_follows_the_current_report_choice():
    result = _filter("reattached_panel_follows_the_report")
    assert result["sent"] == {"params": {"accounts": ["B"]}}
    assert "Filtered by accounts: B" in result["shown"]


def test_all_is_offered_only_when_the_kpi_target_query_reads_all_too():
    assert _filter("all_needs_the_kpi_target_query")["offered"] == ["Default", "A", "B"]


def test_param_filters_share_one_data_subscription():
    assert _filter("one_data_listener_for_all_param_filters")["added"] == 1


def test_a_filter_enables_itself_when_its_first_panel_mounts():
    result = _filter("filter_wakes_when_its_panel_mounts")
    assert "No number on this page takes accounts" in result["early"]
    assert result["disabled"] is False and result["offered"] == ["All", "A", "B"]


def test_the_size_check_encodes_numbers_exactly_like_the_server():
    cases = []
    expected = []
    for x in (1e-7, 1e16, 2.5, 0.1, 123456789.123, 1.5e-5, 1e21, 0.0001):
        sent = int(x) if x.is_integer() and abs(x) < 1e21 else x
        base = ["a" * 1000, "b" * 1000, "c" * 1000, "d" * 1000]

        def size(k, sent=sent, base=base):
            return len(json.dumps({"f": sent, "p": [*base, "e" * k]}, sort_keys=True, separators=(",", ":")))

        k = next(k for k in range(1, 1000) if size(k) == 4096)
        for extra in (0, 1):
            cases.append({"x": x, "members": [*base, "e" * (k + extra)]})
            expected.append(size(k + extra) > 4096)
    assert _filter("float_bytes", cases) == expected


def test_a_clicked_row_filters_the_other_numbers_never_its_own_table():
    result = _filter("drill_table_filters_the_others_not_itself")
    assert result["offered"] == ["A", "B", "(empty)"]
    assert "All" in result["idle"]
    assert result["askPick"] == 0
    assert result["one"]["sent"] == [{"accounts": ["A"]}]
    assert result["one"]["pressed"] == ["true", "false", "false"]
    assert "Filtered by accounts: A" in result["one"]["shown"]
    assert result["both"] == [{"accounts": ["A", "B"]}]
    assert result["emptied"] == {"sent": [{"accounts": ["B"]}], "reads": ["kq"], "state": result["idle"]}
    assert result["empty"] == {"accounts": [""]}
    assert result["own"] == 0


def test_rapid_clicks_send_only_the_last_choice_and_a_late_answer_never_overwrites_it():
    result = _filter("rapid_clicks_and_late_answers")
    assert result["burst"] == [{"accounts": ["B"]}]
    assert result["sent"] == [{"accounts": ["B"]}, {"accounts": ["C"]}, {"accounts": ["A"]}]
    assert "33" in result["newest"] and "Filtered by accounts: A" in result["newest"]
    assert "22" not in result["after"] and "33" in result["after"]


def test_drill_clears_resets_the_child_in_the_same_change_so_no_mixed_request_is_sent():
    result = _filter("cascade_clears_the_child_before_any_request")
    assert result["narrowed"] == [{"account_ids": ["a1"]}, {"account_ids": ["a1"], "campaign_ids": ["c1"]}]
    switched = result["switched"]
    assert switched["ad"] == [{"account_ids": ["a2"]}] and switched["camp"] == [{"account_ids": ["a2"]}]
    assert switched["campaignPicked"] == 0 and switched["campaignStatus"] == ""
    assert result["cleared"] == [] and result["clearedReads"] == ["ad", "camp"]


def test_author_mistakes_name_the_problem_and_leave_the_source_not_clickable():
    result = _filter("author_mistakes_turn_the_click_off")
    assert result.pop("runs") == 0
    assert all(case["buttons"] == 0 and case["note"] for case in result.values())
    assert "loops back" in result["loopA"]["note"] and "loops back" in result["loopB"]["note"]


def test_a_source_keeps_its_own_numbers_when_a_filter_or_a_reconnect_sets_its_parameter():
    result = _filter("a_source_never_filters_itself_whoever_writes")
    assert result["fromFilter"]["pressed"] == ["B"] and result["fromFilter"]["bars"] == [0, 3]
    assert result["fromFilter"]["table"] == result["fromFilter"]["chart"]
    assert result["many"] == "2 selected"
    assert result["kpi"] == [{"accounts": ["B"]}, {"accounts": ["B", "A"]}]
    assert result["own"] == 0


def test_a_drill_whose_numbers_partly_overlap_a_filter_is_refused_and_a_disjoint_one_works():
    result = _filter("a_drill_and_a_filter_cover_the_same_numbers_or_none")
    assert result["refused"]["note"] and result["refused"]["buttons"] == 0 and result["refused"]["runs"] == 0
    assert result["apart"] == [["kq", {"regions": ["A"]}]]


def test_unapplied_filter_ticks_block_a_click_that_would_change_or_clear_them():
    result = _filter("unapplied_filter_ticks_block_a_click")
    assert result["own"]["runs"] == 0 and result["own"]["ticked"] == ["a2"] and "Account" in result["own"]["status"]
    assert result["cascade"]["runs"] == 0 and result["cascade"]["ticked"] == ["c1", "c2"]
    assert "Campaign" in result["cascade"]["status"]
    assert sorted(result["after"]) == [["ad", {"account_ids": ["a1"]}], ["camp", {"account_ids": ["a1"]}]]
    assert result["shown"] == ["a1"]


def test_only_values_every_target_accepts_are_clickable_and_a_second_click_restores_the_default():
    result = _filter("only_values_every_number_accepts_are_clickable")
    assert result["offered"] == {"regions": ["EU", "US"], "days": ["2026-01-05", "2026-01-31"]}
    assert result["scalar"] == {"region": "US"}
    assert result["again"] == ["kq"]
    assert "Report default" in result["idle"]


def test_a_bar_shows_its_label_sends_its_id_and_a_label_hiding_two_ids_is_not_clickable():
    result = _filter("a_bar_label_hiding_two_values_is_not_clickable")
    assert [choice[:2] for choice in result["choices"]] == [["Acme", True], ["Beta", False]]
    assert result["ambiguous"] == 0
    assert result["sent"] == [{"accounts": ["id3"]}]
    assert result["outline"] == [0, 3]
    assert (result["light"], result["dark"]) == ("line-light", "line-dark")
    assert "Beta" in result["state"] and "id3" not in result["state"] + result["status"]


def test_reset_stays_reachable_when_the_source_empties_or_fails():
    result = _filter("clear_stays_reachable_when_the_source_empties_or_fails")
    assert result["empty"]["clear"] is True and result["empty"]["buttons"] == 0
    assert result["failed"]["clear"] is True and result["failed"]["reason"] is True
    assert result["cleared"]["runs"] == 0 and result["cleared"]["reads"] == ["kq"]


def test_a_filter_says_loading_until_the_report_arrives_then_offers_its_choices():
    result = _filter("a_filter_waits_for_the_report_before_saying_nothing_takes_it")
    assert "Loading options" in result["early"] and "No number" not in result["early"]
    assert result["busy"] == "true" and result["settled"] is False
    assert result["offered"] == ["All", "A", "B"]


def test_a_filter_choice_outside_a_target_declaration_is_refused_before_sending():
    result = _filter("a_filter_choice_outside_a_declaration_is_refused_before_sending")
    assert result["refused"] == {"runs": 0, "region": "o0", "why": True}
    assert result["accepted"] == [{"day": "2026-01-05"}]


def test_a_cascade_into_controls_with_overlapping_numbers_is_refused_whole():
    assert _filter("a_cascade_into_overlapping_controls_is_refused_whole") == {"runs": 0, "refused": True, "picked": 0}


def test_a_single_select_on_a_published_list_default_still_offers_default():
    result = _filter("a_single_select_keeps_default_for_a_published_list")
    assert result == {"options": ["All", "Default", "A", "B", "C"], "selected": "Default"}


def test_an_invalid_drill_follows_filters_and_shows_only_its_note():
    result = _filter("an_invalid_drill_behaves_like_any_number")
    assert result["line"] == {"sent": [{"accounts": ["A"]}, {"accounts": ["B"]}], "state": ""}
    assert result["table"] == {"state": "", "reset": False, "note": True}


def test_two_filters_with_unapplied_ticks_can_each_be_reset():
    assert _filter("two_unapplied_filters_can_each_be_reset") == {"first": [], "second": [], "runs": 0}


def test_late_and_reattached_controls_show_the_current_choice():
    assert _filter("late_and_reattached_controls_show_the_current_choice") == {
        "lateShows": "A",
        "reattached": ["B"],
        "status": "",
    }


def test_focus_stays_in_the_source_when_its_result_or_reset_goes_away():
    assert _filter("focus_stays_in_the_source_when_its_result_or_reset_goes_away") == {
        "pending": True,
        "afterReset": True,
    }


def test_a_period_change_during_a_click_burst_joins_the_same_run():
    result = _filter("a_period_change_during_a_click_burst_waits_for_the_same_flush")
    assert result["sent"] == [{"from": {"days_ago": 7}, "to": {"days_ago": 1}, "accounts": ["B"]}]


def test_every_bar_is_reachable_from_choose_values():
    result = _filter("every_bar_is_reachable_from_choose_values")
    assert result == {"counts": [200, 400, 450], "moreHidden": True, "last": "v449"}


def test_two_drills_on_partly_overlapping_numbers_both_stay_off():
    result = _filter("two_drills_on_overlapping_numbers_both_stay_off")
    assert result["before"] == result["after"] == {"narrow": 0, "wide": 0}
    assert result["notes"] == [True, True] and result["runs"] == 0


def test_a_parent_click_cannot_clear_a_child_that_lost_its_numbers():
    result = _filter("a_parent_click_cannot_clear_a_child_that_lost_its_numbers")
    assert result == {"childOff": True, "runs": 0, "refused": True, "picked": 0}


def test_a_parent_click_cannot_clear_a_child_whose_column_went_missing():
    result = _filter("a_parent_click_cannot_clear_a_child_whose_column_went_missing")
    assert result == {"childOff": True, "runs": [], "picked": 0}


def test_choose_values_offer_only_the_current_result():
    result = _filter("choose_values_offer_only_the_current_result")
    assert result == {"before": 2, "pending": 0, "after": ["c9"], "reset": True}


def test_a_signed_out_snapshot_keeps_its_numbers_and_says_why():
    result = _filter("a_signed_out_snapshot_keeps_its_numbers_and_says_why")
    assert (result["buttons"], result["off"], result["runs"]) == (0, "sign_in", 0)
    assert "Filtered by" not in result["shown"]


def test_two_plain_filters_apply_independently():
    result = _filter("two_plain_filters_apply_independently")
    assert result["afterFirst"] == {"sent": [{"accounts": ["A"]}], "second": ["B"]}
    assert result["last"] == {"accounts": ["B"]}


def test_an_ask_agnes_pick_click_never_filters():
    result = _filter("an_ask_agnes_pick_click_never_filters")
    assert result["during"] == {"runs": 0, "pressed": 0, "posted": ["ask-ready", "ask-capture-start"]}
    assert result["after"] == [{"accounts": ["A"]}]


def test_a_report_reset_clears_a_remembered_explicit_choice():
    result = _filter("a_report_reset_clears_a_remembered_explicit_choice")
    assert result == {"sent": [], "shown": True}


def test_every_filter_on_a_signed_out_snapshot_is_off_and_keeps_the_numbers():
    off = {"disabled": True, "off": "sign_in"}
    on = {"disabled": False, "off": None}
    param = _filter("a_param_filter_on_a_signed_out_snapshot", {"can": False})
    assert param == {**off, "runs": 0, "shown": True}
    assert _filter("a_param_filter_on_a_signed_out_snapshot", {"can": True}) == {**on, "runs": 0, "shown": True}
    for scenario in ("a_dimension_filter_on_a_signed_out_snapshot", "a_time_filter_on_a_signed_out_snapshot"):
        assert _filter(scenario, {"can": False}) == {**off, "reset": True}
        assert _filter(scenario, {"can": True}) == {**on, "reset": False}


@pytest.mark.parametrize(
    ("scenario", "expected"),
    [
        ("explicit_picker_follows_the_value_query", {"pickerHidden": True}),
        ("a_drill_source_connecting_before_the_helper_does_not_throw", {"ok": True}),
        (
            "an_explicit_target_reattached_later_takes_the_current_choice",
            {"changed": True, "cleared": True, "fresh": True},
        ),
        ("focus_returns_to_the_same_row_when_its_result_comes_back", {"pending": True, "back": True, "moved": True}),
        ("focus_memory_ends_when_the_reader_moves_or_the_query_changes", {"returned": True, "requeried": True}),
        ("plain_explicit_filters_keep_a_reattached_panel_as_before", {"latest": True, "untouched": True}),
        ("a_cascade_retires_the_choice_of_a_detached_child_target", {"sent": [{"accounts": ["a2"]}], "childPicked": 0}),
        (
            "a_cascade_passes_through_a_drill_with_detached_targets",
            {"visible": [{"accounts": ["a2"]}], "groupPicked": 0},
        ),
    ],
)
def test_a_component_scenario_reaches_its_expected_state(scenario, expected):
    assert _filter(scenario) == expected


def test_a_stale_filter_reset_still_clears_the_drilled_child():
    result = _filter("a_stale_filter_reset_still_clears_the_drilled_child")
    assert result["follows"] == "a1"
    assert result["ad"] is True


def test_resetting_one_drill_group_keeps_the_other_groups_choice():
    result = _filter("resetting_one_drill_group_keeps_the_other_groups_choice")
    assert result == {"kept": True, "reset": 0, "alone": [{"accounts": ["A"]}]}


def test_controls_turn_off_when_the_page_disconnects():
    result = _filter("controls_turn_off_when_the_page_disconnects")
    assert result["before"] == [False, False, False, 1]
    assert result["after"] == [True, True, True, 0]
    assert result["reasons"] == ["disconnected"] * 4 and result["runs"] == 0


def test_a_render_is_not_settled_while_a_displayed_filtered_run_is_still_running():
    result = _run("settled_waits_for_a_slow_filtered_card")
    assert result["snapshot"]["settled"] is True
    assert result["snapshot"]["queries"] == [["a", "ready", 1], ["b", "not_requested", None]]
    assert result["during"]["settled"] is False
    assert result["during"]["pending"] == 0 and result["during"]["unpainted"] == 1
    assert ["a", "pending", None] in result["during"]["queries"]
    assert result["after"]["settled"] is True and result["after"]["unpainted"] == 0
    assert result["after"]["generation"] > result["snapshot"]["generation"]
    assert ["a", "ready", 1] in result["after"]["queries"]


def test_a_refused_credential_settles_as_refused_not_as_ready():
    result = _run("settled_reports_a_refused_credential")
    assert result["settled"] is True
    assert result["manifest"] == {"state": "refused", "reason": "principal_not_supported"}
    assert result["queries"] == [["a", "refused", "principal_not_supported"]]


def test_a_withheld_snapshot_is_failed_not_ready():
    result = _run("withheld_snapshot_is_not_ready")
    assert result["queries"] == [["a", "failed", "snapshot_unavailable"], ["b", "failed", "snapshot_unavailable"]]


def test_a_filter_the_query_refuses_locally_is_painted_as_refused():
    result = _run("local_refusal_is_painted_as_refused")
    assert result["before"] == [["a", "ready", None]]
    assert result["settled"] is True
    assert result["after"] == [["a", "refused", "filter_not_allowed"]]


def test_a_superseded_slow_filter_neither_blocks_nor_fails_the_shown_one():
    result = _run("superseded_filter_does_not_poison_the_shown_one")
    assert result["shown"] == {"settled": True, "unpainted": 0, "a": [["a", "ready", 1]]}
    assert result["polls"] > 0
    assert result["later"] == {"settled": True, "unpainted": 0, "a": [["a", "ready", 1]]}


def test_a_binding_that_has_not_painted_keeps_its_query_not_ready():
    result = _run("unpainted_binding_keeps_its_query_pending")
    assert result == {"settled": False, "a": ["pending", "not_painted"]}


def test_a_later_direct_run_of_a_query_supersedes_a_slow_earlier_one():
    result = _run("a_later_direct_run_supersedes_an_earlier_one")
    assert result["shown"] == {"settled": True, "pending": 0, "a": [["a", "ready", 1]]}
    assert result["slow"] == "failed"
    assert result["later"] == {"settled": True, "pending": 0, "a": [["a", "ready", 1]]}


def test_direct_runs_key_by_variant_serve_repeats_from_memory_and_cancel_only_their_own_widget():
    result = _run("direct_runs_key_by_variant_and_cancel_only_their_own_widget")
    assert result["afterSupersede"] == {"aCz": "superseded"}
    assert result["bodies"][1] == {
        "queries": [{"name": "a", "filters": {"c": ["CZ"]}}, {"name": "b", "filters": {"c": ["CZ"]}}],
        "generation": 2,
    }
    assert result["bodies"][2] == {"queries": [{"name": "a", "filters": {"c": ["DE"]}}], "generation": 3}
    assert result["seen"] == {
        "aCz": "superseded",
        "bCz": [["b-cz"]],
        "aDe": [["a-de"]],
        "aDeEcho": {"filters": {"c": ["DE"]}, "time_range": None},
        "bAgain": [["b-cz"]],
        "aCzAgain": [["a-cz-again"]],
    }
    assert (result["postsBeforeRepeat"], result["postsAfterRepeat"]) == (3, 3)
    assert len(result["bodies"]) == 4 and result["cancelled"] == 0

    stopped = _run("a_wholly_superseded_direct_run_stops_its_stream")
    assert stopped == {"first": "superseded", "second": [["new"]], "cancelled": 1, "posts": 3, "legacy": 0}


def test_direct_runs_fall_back_only_when_the_direct_path_is_unavailable():
    outcomes = _run("direct_runs_fall_back_only_when_the_direct_path_is_unavailable")
    assert outcomes["unavailable"] == {"a": "legacy", "b": "legacy", "posts": 2, "legacy": 2}
    assert outcomes["network"] == {"a": "legacy", "b": "legacy", "posts": 2, "legacy": 2}
    assert outcomes["refused"] == {"a": "filter_not_allowed", "b": "filter_not_allowed", "posts": 2, "legacy": 0}
    assert outcomes["brokenAfterBytes"] == {"a": "live_data_stream_broken", "b": "b", "posts": 2, "legacy": 0}


def test_direct_runs_bound_their_memory_and_forget_it_the_next_day():
    result = _run("direct_runs_bound_their_memory_and_forget_it_the_next_day")
    assert result["got"] == {
        "failed": "row_cap_exceeded",
        "one": 1,
        "oneAgain": 1,
        "oldest": 100,
        "newest": 164,
        "nextDay": 164,
    }
    assert (result["batched"], result["remembered"]) == (2, 2)
    assert result["afterBound"] == result["filled"] + 1
    assert result["last"] == result["afterBound"] + 1
    assert result["largest"] == 10


def test_direct_runs_normalise_their_values_and_forget_what_a_refusal_a_refresh_or_the_interval_outdates():
    result = _run("direct_runs_normalise_and_forget_what_a_refusal_or_a_refresh_outdates")
    assert result["firstBody"]["queries"] == [
        {"name": "a", "filters": {"c": ["CZ", "DE"]}},
        {"name": "b", "filters": {"c": ["CZ"]}},
    ]
    got = result["got"]
    assert (got["aDeCz"], got["aCzDe"], got["bScalar"], got["bList"]) == ("a:CZ+DE", "a:CZ+DE", "b:CZ", "b:CZ")
    assert (got["aLapsed"], got["aAfterRefusal"], got["bAfterRefusal"]) == ("metric_lapsed", "a:CZ+DE", "b:CZ")
    assert got["bigAgain"] == "\u4e00" * 12
    assert result["steps"] == [2, 2, 4, 6, 7, 8, 8, 9]


def test_a_success_line_sent_before_a_sibling_refusal_is_neither_kept_nor_shown():
    assert _run("a_success_sent_before_a_sibling_refusal_is_neither_kept_nor_shown") == {
        "seen": {
            "a": ["metric_lapsed", "metric_lapsed"],
            "b": ["metric_lapsed", "metric_lapsed"],
            "again": ["metric_lapsed", "metric_lapsed"],
        },
        "posts": 3,
    }


def test_one_line_answers_every_position_it_names_and_each_is_kept():
    assert _run("one_line_answers_every_position_it_names") == {
        "seen": {"relative": "shared", "fixed": "shared", "again": "shared"},
        "posts": 2,
    }


def test_direct_runs_split_a_batch_so_no_request_passes_the_body_limit():
    result = _run("direct_runs_split_a_batch_under_the_body_limit")
    sizes = [len(body.encode("utf-8")) for body in result["bodies"]]
    assert result["answered"] == 20
    assert len(sizes) > 1 and max(sizes) < 65536
    assert sum(len(json.loads(body)["queries"]) for body in result["bodies"]) == 20


def test_split_batches_of_one_selection_keep_at_most_two_requests_in_flight():
    result = _run("split_batches_keep_at_most_two_requests_in_flight")
    assert result["answered"] == 20
    assert result["requests"] >= 4
    assert result["most"] == 2


def test_a_refresh_waits_for_a_free_direct_slot_while_two_requests_run():
    result = _run("a_refresh_waits_for_a_free_direct_slot")
    assert result["whileFull"] == {"posts": 3, "refreshed": None}
    assert result["afterOne"] == {"posts": 4, "refreshed": "done"}
    assert result["last"] == ["a", "b"]


def test_a_refused_filter_fails_only_its_own_variant_and_keeps_its_server_code():
    assert _run("a_refused_filter_fails_only_its_own_variant") == {
        "seen": {"channel": "channel", "region": ["filter_not_allowed", 403], "again": "channel"},
        "posts": 2,
    }


def test_a_kpi_target_refused_directly_falls_back_to_its_unfiltered_target():
    result = _run("a_kpi_target_refused_directly_falls_back_to_its_unfiltered_target")
    assert result["results"] == [
        {"ok": True, "rows": [[2]], "unaffected": False, "code": None},
        {"ok": True, "rows": [[10]], "unaffected": True, "code": None},
    ]
    assert result["posts"] == 2


def test_a_query_wide_refusal_clears_kept_variants_and_holds_back_older_successes():
    outcomes = _run("a_query_wide_refusal_clears_kept_variants_and_holds_back_older_successes")
    for code in ("feature_disabled", "invalid_queries"):
        assert outcomes[code] == {
            "seen": {"cz": "cz", "fr": code, "de": code, "again": "cz fresh"},
            "posts": 4,
        }


def test_a_refused_filter_clears_kept_variants_but_a_value_refusal_keeps_them():
    outcomes = _run("a_refused_filter_clears_kept_variants_but_a_value_refusal_does_not")
    assert outcomes["dimension"] == {
        "seen": {"cz": "cz", "fr": "filter_not_allowed", "again": "cz fresh"},
        "posts": 4,
    }
    assert outcomes["value"] == {"seen": {"cz": "cz", "fr": "invalid_filters", "again": "cz"}, "posts": 3}


def test_a_direct_run_asked_before_midnight_is_not_served_the_next_day():
    assert _run("direct_runs_key_relative_dates_by_the_day_they_were_asked") == {
        "first": "yesterday",
        "second": "today",
        "posts": 3,
    }


def test_clearing_a_widgets_filter_supersedes_its_filtered_run_and_keeps_none_of_it():
    assert _run("clearing_a_widgets_filter_supersedes_its_filtered_run") == {
        "filtered": "superseded",
        "shown": "default",
        "again": "again",
        "cancelled": 1,
        "posts": 3,
    }


def test_a_busy_direct_run_retries_once_and_never_falls_back_to_the_runs_route():
    assert _run("a_busy_direct_run_retries_once_then_fails_without_the_runs_route") == {
        "recovers": {"a": "ok", "posts": 3, "legacy": 0},
        "stays": {"a": "direct_open_busy", "posts": 3, "legacy": 0},
    }


def test_a_direct_kpi_draws_the_chip_a_refresh_and_the_runs_route_draw():
    direct = _run("a_direct_kpi_draws_the_chips_its_lines_carry")
    legacy = _run("a_runs_route_kpi_draws_the_chips_its_answers_carry")
    assert direct["before"] == legacy["before"] == ["agnes-badge agnes-chip-verified"]
    assert direct["after"] == legacy["after"] == ["agnes-badge agnes-chip-verified-narrowed"]
    assert (direct["posts"], direct["legacy"], legacy["posts"], legacy["legacy"]) == (2, 0, 0, 1)


def test_without_the_direct_flag_a_run_keeps_the_runs_route_and_sends_no_scope():
    result = _run("without_the_direct_flag_a_run_keeps_the_runs_route")
    assert result == {
        "rows": [["legacy"]],
        "posts": 0,
        "legacy": 1,
        "direct": False,
        "body": {"filters": {"c": ["CZ"]}},
    }


def test_a_local_change_of_what_a_card_shows_moves_the_generation():
    assert _run("a_local_change_of_what_a_card_shows_moves_the_generation") == {"steady": True, "moved": True}


def test_filter_options_read_from_a_withheld_snapshot_are_reported_as_failed():
    assert _run("filter_options_on_a_withheld_snapshot_are_a_failed_query") == [
        ["regions", "failed", "snapshot_unavailable"]
    ]


def test_a_request_that_lands_after_it_was_observed_moves_the_generation():
    assert _run("a_request_that_lands_moves_the_generation") == {"pending": "pending", "landed": "ready", "moved": True}


def test_a_failed_manifest_reload_is_recorded_and_every_runtime_request_is_marked():
    result = _run("a_failed_manifest_resync_shows_in_the_settled_state")
    assert result["first"] == "ready"
    assert result["later"] == {"state": "failed", "reason": "no_such_artifact"}
    assert result["moved"] is True and result["marked"] is True


def test_a_manifest_reload_in_flight_is_pending_and_an_older_answer_never_overwrites_a_newer_one():
    result = _run("a_manifest_reload_in_flight_is_pending_and_a_stale_answer_is_ignored")
    assert result["during"] == [False, "pending"]
    assert result["later"] == "failed"
    assert result["progressMarked"] is False


def test_r2_cards_of_one_query_mark_the_result_each_one_drew():
    result = _run("filtered_cards_mark_the_result_they_drew")
    common = {"query": "a", "field": "value", "format": "number", "source": "component", "keyField": None}
    assert result["plain"] == {**common, "result": "s1"}
    assert result["august"] == {**common, "result": "r1"}
    assert result["september"] == {**common, "result": "r2"}


def test_trace_lists_each_visible_bound_cell_with_its_typed_key_and_never_a_value():
    result = _run("trace_lists_visible_bound_cells_without_values")
    trace = result["all"]
    assert trace["elements"] == [
        {
            "selector": "#rev > table:nth-of-type(1) > tr:nth-of-type(1) > td:nth-of-type(1)",
            "query": "revenue",
            "result": "s1",
            "key_field": "region",
            "key": 42,
            "field": "amount",
            "format": "number",
            "text": "1,200",
            "source": "component",
            "separators": ",.",
            "row": None,
        },
        {
            "selector": "body > p:nth-of-type(1)",
            "query": "revenue",
            "result": None,
            "key_field": None,
            "key": None,
            "field": "amount",
            "format": "currency",
            "text": "$ 1,200.00",
            "source": "author",
            "separators": ",.",
            "row": None,
        },
    ]
    assert (trace["hidden"], trace["untraced"], trace["total"], trace["truncated"]) == (2, 1, 2, False)
    assert result["picked"] == trace["elements"][0]["selector"] and result["emptyKey"] == ""
    assert result["roots"] == 2
    assert result["scoped"] == 1
    assert result["capped"] == [1, 2, True]
    assert result["generation"] is True


def test_r5_author_changes_to_returned_rows_never_reach_the_retained_result():
    result = _run("returned_rows_are_copies_of_the_retained_result")
    assert result == {"verification": "unverified", "reads": 1}


def test_an_empty_table_key_stays_apart_from_a_missing_one():
    assert _run("a_table_keeps_an_empty_key_apart_from_a_missing_one") == ["", None]


def test_the_render_trace_skips_hidden_ancestors_and_cells_outside_the_screenshot():
    result = _run("the_render_trace_skips_hidden_ancestors_and_cells_outside_the_screenshot")
    out = result["all"]
    assert result["multi"] == ["120", "7"]
    assert [(e["query"], e["text"], e["source"], e["result"], e["unverifiable"]) for e in out["elements"]] == [
        ("q", "120", "author", None, "truncated_text"),
        ("q", "7", "author", None, None),
        ("q", "120", "component", "r1", None),
        ("q", "120", "author", None, "styled_content"),
        ("q", "120", "author", None, "obscured"),
        ("q", "120", "author", None, "obscured"),
        ("q", "120", "author", None, "obscured"),
        ("q", "120", "author", None, "styled_content"),
        ("q", "120", "author", None, "styled_content"),
        ("q", "120", "author", None, "obscured"),
        ("q", "120", "author", None, None),
        ("q", "120", "author", None, None),
        ("plan", "50", "static", None, None),
    ]
    assert out["hidden"] == 2 and out["elements"][2]["selector"] == "#k > div:nth-of-type(1)"


def test_a_keyless_table_binds_each_row_to_its_position_in_the_drawn_result():
    assert _run("a_keyless_table_marks_each_row_position") == ["0", "1"]
