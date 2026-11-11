from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

SCRIPT = Path(__file__).parents[1] / "app/web/static/artifacts/presence.js"
MENU = Path(__file__).parents[1] / "app/web/static/artifacts/reader-menu.js"

_HARNESS = r"""
const vm = require('node:vm');
const SOURCE = __SOURCE__;
const MENU = __MENU__;
const SCENARIO = __SCENARIO__;

let clock = 1000;
const timers = [];
const frames = [];
const fetches = [];
const sockets = [];
const docListeners = {};
const events = [];

class ClassList {
  constructor() { this.set = new Set(); }
  add(c) { this.set.add(c); }
  toggle(c, on) { if (on) { this.set.add(c); } else { this.set.delete(c); } }
  contains(c) { return this.set.has(c); }
}

let html = null;
class El {
  constructor(tag) {
    this.localName = tag; this.children = []; this.parentElement = null; this.attrs = {};
    this.id = ''; this.className = ''; this.hidden = false; this.text = '';
    this.box = {left: 0, top: 0, width: 10, height: 10}; this.rendered = true; this.listeners = {};
    this.classList = new ClassList();
    this.style = {setProperty(k, v) { this[k] = v; }};
  }
  get nodeType() { return 1; }
  get parentNode() { return this.parentElement; }
  get previousElementSibling() { const p = this.parentElement; if (!p) { return null; } const i = p.children.indexOf(this); return i > 0 ? p.children[i - 1] : null; }
  get nextElementSibling() { const p = this.parentElement; if (!p) { return null; } return p.children[p.children.indexOf(this) + 1] || null; }
  get firstElementChild() { return this.children[0] || null; }
  get isConnected() { let n = this; while (n.parentElement) { n = n.parentElement; } return n === html; }
  appendChild(c) { if (c.parentElement) { c.parentElement.removeChild(c); } c.parentElement = this; this.children.push(c); return c; }
  removeChild(c) { this.children.splice(this.children.indexOf(c), 1); c.parentElement = null; return c; }
  setAttribute(k, v) { this.attrs[k] = String(v); if (k === 'id') { this.id = String(v); } }
  getAttribute(k) { return k in this.attrs ? this.attrs[k] : null; }
  closest(sel) { let n = this; while (n) { if ('data-agnes-chrome' in n.attrs) { return n; } n = n.parentElement; } return null; }
  contains(o) { let n = o; while (n) { if (n === this) { return true; } n = n.parentElement; } return false; }
  getClientRects() { return this.rendered ? [this.box] : []; }
  getBoundingClientRect() { return this.rendered ? Object.assign({}, this.box) : {left: 0, top: 0, width: 0, height: 0}; }
  focus() {}
  attachShadow() { const r = new El('#shadow'); this.shadow = r; return r; }
  addEventListener(t, f) { (this.listeners[t] = this.listeners[t] || []).push(f); }
  set textContent(v) { this.text = String(v); this.children = []; }
  get textContent() { return this.text + this.children.map(c => c.textContent).join(''); }
}

function all(node, out) { out.push(node); node.children.forEach(c => all(c, out)); return out; }
function make(tag, kids, id) { const e = new El(tag); if (id) { e.setAttribute('id', id); } (kids || []).forEach(k => e.appendChild(k)); return e; }

const p1 = make('p'); const p2 = make('p'); const span = make('span');
const section = make('section', [p1, p2]);
const main = make('div', [section], 'main');
const plain = make('div', [span]);
const body = make('body', [main, plain]);
html = make('html', [body]);
p2.box = {left: 100, top: 200, width: 200, height: 100};
span.box = {left: 0, top: 400, width: 50, height: 20};

const attrs = {'data-share': 'sh1', 'data-token': 'tok0'};
const document = {
  currentScript: {src: 'https://reader.example/_static/presence.js', getAttribute: n => (n in attrs ? attrs[n] : null)},
  documentElement: html, body, visibilityState: 'visible',
  createElement: t => new El(t), createElementNS: (ns, t) => new El(t),
  getElementById: id => all(html, []).find(e => e.id === id) || null,
  querySelectorAll: sel => all(html, []).filter(e => sel.charAt(0) === '#' && e.id === sel.slice(1)),
  elementsFromPoint: () => [],
  addEventListener: (t, f) => { (docListeners[t] = docListeners[t] || []).push(f); },
  dispatchEvent: e => { events.push(e.type); (docListeners[e.type] || []).forEach(f => f(e)); return true; },
  querySelector: () => null,
  createTextNode: s => { const n = new El('#text'); n.text = String(s); return n; },
};

class FakeSocket {
  constructor(url) { this.url = url; this.readyState = 0; this.sent = []; sockets.push(this); }
  send(data) { this.sent.push(JSON.parse(data)); }
  close() { this.readyState = 3; }
}

let ticketStatus = 200;
const fetch = async (url, init) => {
  fetches.push({url, auth: init.headers.Authorization, credentials: init.credentials});
  await null;
  return {status: ticketStatus, ok: ticketStatus === 200,
    json: async () => ({ticket: 'tk' + fetches.length, token: 'tok' + fetches.length, visibility: 'visible', ws: '/p/sh1/presence/ws', choice: '/p/sh1/presence/choice'})};
};

const context = {
  document, fetch, WebSocket: FakeSocket, URL, Map, Set, Promise, JSON, Math, Number, Object, Array, String,
  isFinite, parseInt, encodeURIComponent, decodeURIComponent, Date, Error, console,
  CustomEvent: class { constructor(type) { this.type = type; } },
  performance: {now: () => clock},
  CSS: {escape: s => s},
  matchMedia: q => ({matches: q.indexOf('any-pointer') !== -1}),
  location: {origin: 'https://reader.example'},
  getComputedStyle: e => ({visibility: e.vis || 'visible'}),
  requestAnimationFrame: f => { frames.push(f); return frames.length; },
  setTimeout: (f, ms) => { timers.push({f, due: clock + ms}); return timers.length; },
  clearTimeout: id => { if (timers[id - 1]) { timers[id - 1].cleared = true; } },
  addEventListener: () => {},
};
context.window = context;

const settle = () => new Promise(r => setImmediate(r));
function runFrames() { let guard = 0; while (frames.length && guard++ < 100) { frames.shift()(clock); } }
async function runTimers() {
  let guard = 0;
  for (;;) {
    const live = timers.filter(t => !t.cleared && !t.ran).sort((a, b) => a.due - b.due);
    if (!live.length || guard++ > 50) { return; }
    live[0].ran = true; clock = Math.max(clock, live[0].due); live[0].f(); await settle(); await settle();
  }
}
function move(target, x, y, type) {
  docListeners.pointermove.forEach(f => f({isTrusted: true, pointerType: type || 'mouse', target, clientX: x, clientY: y}));
}
function curFrames(ws) { return ws.sent.filter(m => m.t === 'cur'); }
function drawn() {
  const host = body.children.find(c => c.localName === 'agnes-presence');
  if (!host) { return []; }
  return host.shadow.children.filter(c => c.className === 'cur' && !c.hidden);
}

async function start(visibility) {
  vm.runInNewContext(SOURCE, context);
  await settle(); await settle(); await settle();
  const ws = sockets[sockets.length - 1];
  ws.readyState = 1;
  ws.onopen();
  ws.onmessage({data: JSON.stringify({t: 'hello', self: 'me', visibility: visibility || 'visible', peers: [], count: 1})});
  runFrames();
  return ws;
}

const scenarios = {
  async anchor_round_trip() {
    const ws = await start();
    move(p2, 150, 250);
    clock += 50;
    move(span, 25, 410);
    const sent = curFrames(ws);
    span.rendered = false;
    ws.onmessage({data: JSON.stringify({t: 'delta', count: 4, gone: [], up: [
      {p: 'a', u: 'ua', n: 'Ana', c: '#ff0000', a: sent[0].a, x: sent[0].x, y: sent[0].y},
      {p: 'b', u: 'ub', n: 'Bo', c: '#00ff00', a: sent[1].a, x: 0.5, y: 0.5},
      {p: 'c', u: 'uc', n: 'Cy', c: '#0000ff', a: 'body/div:9', x: 0.5, y: 0.5},
    ]})});
    runFrames();
    const shown = drawn();
    return {first: sent[0], second: sent[1], drawn: shown.length, label: shown.map(n => n.textContent),
      transform: shown.map(n => n.style.transform), auth: ws.sent[0], fetch: fetches[0]};
  },

  async throttle_and_min_delta() {
    const ws = await start();
    move(p2, 150, 250);
    clock += 10;
    move(p2, 160, 250);
    const within = curFrames(ws).length;
    clock += 30;
    runFrames();
    const flushed = curFrames(ws).slice(-1)[0];
    clock += 100;
    move(p2, 160.2, 250);
    const tiny = curFrames(ws).length;
    clock += 100;
    move(p2, 170, 250);
    return {within, flushed, tiny, after: curFrames(ws).length};
  },

  async touch_never_sends() {
    const ws = await start();
    move(p2, 150, 250, 'touch');
    const touch = curFrames(ws).length;
    clock += 50;
    move(p2, 150, 250, 'pen');
    clock += 50;
    move(p2, 160, 250, 'touch');
    return {touch, frames: curFrames(ws)};
  },

  async receive_only_sends_nothing() {
    const ws = await start('unset');
    move(p2, 150, 250);
    return {frames: curFrames(ws).length, state: context.AgnesPresence.state().visibility};
  },

  async stop_after_4403() {
    const ws = await start();
    ws.onclose({code: 4403});
    await runTimers();
    clock += 120000;
    move(p2, 150, 250);
    await runTimers();
    return {fetches: fetches.length, sockets: sockets.length, status: context.AgnesPresence.state().status, sent: ws.sent.length};
  },

  async reconnect_after_drain() {
    const ws = await start();
    ws.onclose({code: 4512});
    const before = fetches.length;
    await runTimers();
    return {before, after: fetches.length, sockets: sockets.length, token: fetches[1] && fetches[1].auth};
  },

  async show_needs_the_trusted_page() {
    const ws = await start('unset');
    const before = fetches.length;
    let refused = false;
    await context.AgnesPresence.setVisibility('visible').catch(() => { refused = true; });
    await settle();
    const after = fetches.length;
    const eventsBefore = events.length;
    ws.onmessage({data: JSON.stringify({t: 'vis', visibility: 'visible'})});
    const state = context.AgnesPresence.state();
    return {before, after, refused, visibility: state.visibility, choiceUrl: state.choiceUrl,
      fired: events.slice(eventsBefore).filter(e => e === 'agnes:presence').length};
  },

  async notice_opens_when_presence_loads_after_the_menu() {
    const presenceScript = document.currentScript;
    document.currentScript = {src: 'https://reader.example/_static/reader-menu.js', getAttribute: n => (n === 'data-share' ? 'sh1' : null)};
    vm.runInNewContext(MENU, context);
    document.currentScript = presenceScript;
    const early = body.children.filter(c => c.className === 'pubmenu-notice').length;
    await start('unset');
    const notice = body.children.filter(c => c.className === 'pubmenu-notice');
    const link = notice.length ? all(notice[0], []).find(c => c.localName === 'a') : null;
    return {early, shown: notice.length, href: link && link.href, label: link && link.attrs['aria-label']};
  },

  async names_are_text() {
    const ws = await start();
    const name = '<img src=x onerror=alert(1)>';
    ws.onmessage({data: JSON.stringify({t: 'delta', count: 2, gone: [], up: [
      {p: 'a', u: 'ua', n: name, c: '#123456', a: 'body/div:1', x: 0.1, y: 0.1}]})});
    runFrames();
    const node = drawn()[0];
    const tag = node.children.find(c => c.className === 'tag');
    return {text: tag.text, children: tag.children.length, people: context.AgnesPresence.state().people};
  },
};

scenarios[SCENARIO]().then(r => console.log(JSON.stringify(r)), e => { console.error(e); process.exit(1); });
"""


def _run(scenario: str) -> dict:
    node = shutil.which("node")
    if not node:
        pytest.skip("Node is needed to execute the live-cursor script")
    script = (
        _HARNESS.replace("__SOURCE__", json.dumps(SCRIPT.read_text()))
        .replace("__MENU__", json.dumps(MENU.read_text()))
        .replace("__SCENARIO__", json.dumps(scenario))
    )
    run = subprocess.run([node, "-e", script], capture_output=True, text=True, timeout=20, check=False)
    assert run.returncode == 0, run.stderr
    return json.loads(run.stdout.strip().splitlines()[-1])


def test_an_anchor_resolves_where_it_was_sent_and_an_unresolvable_one_is_not_drawn():
    result = _run("anchor_round_trip")
    assert result["auth"] == {"t": "auth", "ticket": "tk1"}
    assert result["fetch"]["auth"] == "Bearer tok0"
    assert result["fetch"]["credentials"] == "omit"
    assert result["first"] == {"t": "cur", "a": "#main/section:1/p:2", "x": 0.25, "y": 0.5}
    assert result["second"]["a"] == "body/div:2/span:1"
    assert result["drawn"] == 1
    assert result["label"] == ["Ana"]
    assert result["transform"] == ["translate(150.0px, 250.0px)"]


def test_moves_are_throttled_and_tiny_moves_are_not_sent():
    result = _run("throttle_and_min_delta")
    assert result["within"] == 1
    assert result["flushed"]["x"] == 0.3
    assert result["tiny"] == 2
    assert result["after"] == 3


def test_touch_never_sends_a_position():
    result = _run("touch_never_sends")
    assert result["touch"] == 0
    assert [frame["a"] is None for frame in result["frames"]] == [False, True]


def test_a_reader_who_has_not_chosen_sends_nothing():
    result = _run("receive_only_sends_nothing")
    assert result == {"frames": 0, "state": "unset"}


def test_a_4403_close_stops_for_the_page_load():
    result = _run("stop_after_4403")
    assert result["fetches"] == 1
    assert result["sockets"] == 1
    assert result["status"] == "off"


def test_a_drain_close_reconnects_with_the_fresh_token():
    result = _run("reconnect_after_drain")
    assert result["before"] == 1
    assert result["after"] == 2
    assert result["sockets"] == 2
    assert result["token"] == "Bearer tok1"


def test_names_are_drawn_as_text():
    result = _run("names_are_text")
    assert result["text"] == "<img src=x onerror=alert(1)>"
    assert result["children"] == 0
    assert result["people"] == [{"name": "<img src=x onerror=alert(1)>", "color": "#123456"}]
    source = SCRIPT.read_text()
    assert not re.search(r"innerHTML|outerHTML|insertAdjacentHTML|document\.write", source)


def test_show_never_calls_the_api_and_a_vis_frame_flips_the_state():
    result = _run("show_needs_the_trusted_page")
    assert result["after"] == result["before"]
    assert result["refused"] is True
    assert result["visibility"] == "visible"
    assert result["fired"] == 1
    assert result["choiceUrl"] == "https://reader.example/p/sh1/presence/choice"


def test_the_notice_opens_when_presence_connects_after_the_menu_loaded():
    result = _run("notice_opens_when_presence_loads_after_the_menu")
    assert result["early"] == 0
    assert result["shown"] == 1
    assert result["href"] == "https://reader.example/p/sh1/presence/choice"
    assert result["label"] == "Show my cursor (opens in a new tab)"
