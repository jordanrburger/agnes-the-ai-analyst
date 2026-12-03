from __future__ import annotations

import hashlib
import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

STATIC = Path(__file__).parents[1] / "app/web/static/artifacts"

_HELPER_HARNESS = r"""
const vm = require('node:vm');
const SOURCE = __SOURCE__;
const SCENARIO = __SCENARIO__;
const fetched = [];
const opened = [];
let popup = {};
const navigator = {};
const attrs = {'data-share': 'sh1', 'data-token': '', 'data-form-responses': '1', 'data-version': '3'};
const document = {
  currentScript: {getAttribute: n => (n in attrs ? attrs[n] : null)},
  hidden: false,
  dispatchEvent: () => {},
};
const window = {
  setTimeout: () => 0, clearTimeout: () => {}, setInterval: () => 0, clearInterval: () => {},
  open: (url, target) => { opened.push([url, target]); return popup; },
  btoa: s => Buffer.from(s, 'binary').toString('base64'),
};
window.window = window;
window.document = document;
const fetch = async () => { fetched.push(1); return {ok: true, status: 200, json: async () => ({})}; };
class CustomEvent {}
const context = {window, document, navigator, fetch, CustomEvent, Promise, Date, Math, Number, Object, Error, encodeURIComponent, parseInt, isFinite, String, JSON};
vm.runInNewContext(SOURCE, context);
const settleError = p => p.then(() => null, e => e.code);

const scenarios = {
  async opens_window_with_fragment() {
    const result = await window.Agnes.respond({title: 'Q', body: 'héllo ✓'});
    const [url, target] = opened[0];
    const [path, fragment] = url.split('#');
    const b64 = fragment.replace(/-/g, '+').replace(/_/g, '/');
    const payload = JSON.parse(Buffer.from(b64, 'base64').toString('utf8'));
    return {result, path, target, payload, noPadding: !fragment.includes('='), fetched: fetched.length};
  },
  async popup_blocked() {
    popup = null;
    return {code: await settleError(window.Agnes.respond({body: 'x'}))};
  },
  async severed_opener_after_a_click() {
    popup = null;
    navigator.userActivation = {isActive: true};
    return {result: await window.Agnes.respond({body: 'x'}), opened: opened.length};
  },
  async too_large() {
    return {code: await settleError(window.Agnes.respond({body: 'x'.repeat(70000)})), opened: opened.length};
  },
  async empty_body() {
    return {code: await settleError(window.Agnes.respond({body: '  '})), opened: opened.length};
  },
  async data_calls_reject_without_a_token() {
    return {code: await settleError(window.Agnes.data('q')), fetched: fetched.length, forms: window.Agnes.formResponses()};
  },
};
scenarios[SCENARIO]().then(r => console.log(JSON.stringify(r)), e => { console.error(e); process.exit(1); });
"""

_RESPOND_HARNESS = r"""
const vm = require('node:vm');
const SOURCE = __SOURCE__;
const SCENARIO = __SCENARIO__;
const window = {
  atob: s => Buffer.from(s, 'base64').toString('binary'),
  AgnesMarkdown: {render: (text, decorate, options) => { window.rendered = [text, options]; return '<p>RENDERED</p>'; }},
};
window.window = window;
const makeNode = () => ({children: [], textContent: '', innerHTML: '', className: '', appendChild(c) { this.children.push(c); }});
const document = {getElementById: () => null, createElement: () => makeNode()};
vm.runInNewContext(SOURCE, {window, document, decodeURIComponent, JSON, String, parseInt, Object, Array});
const core = window.AgnesRespondCore;
const enc = o => Buffer.from(JSON.stringify(o), 'utf8').toString('base64url');

const scenarios = {
  async valid() {
    return core.decodePayload('#' + enc({v: 1, title: 'T é', body: 'Body ✓', version: 2}));
  },
  async null_title_and_version() {
    return core.decodePayload(enc({v: 1, title: null, body: 'b', version: null}));
  },
  async refs() {
    return [
      core.decodePayload(enc({v: 1, body: 'b', version: 2, ref: 'a'.repeat(32), page: 'pg_1', fields: {k: 'c'.repeat(32)}})),
      core.decodePayload(enc({v: 1, body: 'b', version: 2, ref: 'A'.repeat(32)})),
      core.decodePayload(enc({v: 1, body: 'b', version: 2, ref: ''})),
      core.decodePayload(enc({v: 1, body: 'b', version: null, ref: 'a'.repeat(32)})),
      core.decodePayload(enc({v: 1, body: 'b', version: 2, ref: 'a'.repeat(32), page: '../x'})),
      core.decodePayload(enc({v: 1, body: 'b', version: 2, ref: 'a'.repeat(32), fields: {k: 'short'}})),
      core.decodePayload(enc({v: 1, body: 'b', version: 2, ref: 'a'.repeat(32), fields: null})),
    ];
  },
  async bad_inputs() {
    return [
      core.decodePayload(''),
      core.decodePayload('#%%%not-base64'),
      core.decodePayload(Buffer.from('not json').toString('base64url')),
      core.decodePayload(enc({v: 2, body: 'b'})),
      core.decodePayload(enc({v: 1, body: 7})),
      core.decodePayload(enc({v: 1, body: '  '})),
      core.decodePayload(enc({v: 1, body: 'b', title: 5})),
      core.decodePayload(enc({v: 1, body: 'b', version: '1'})),
      core.decodePayload(enc({v: 1, body: 'b', version: 1.5})),
      core.decodePayload(Buffer.from([0xff, 0xfe]).toString('base64url')),
    ];
  },
  async html_goes_through_the_sanitizer_only() {
    const container = makeNode();
    core.renderPreview(container, {title: '<img src=x onerror=alert(1)>', body: '<script>alert(1)</script> **b**', version: null});
    return {
      html: container.children[1].innerHTML,
      title: container.children[0].textContent,
      titleInnerHtmlUnset: container.children[0].innerHTML === '',
      renderedInput: window.rendered[0],
    };
  },
};
scenarios[SCENARIO]().then(r => console.log(JSON.stringify(r)), e => { console.error(e); process.exit(1); });
"""


_RESPOND_PAGE_HARNESS = r"""
const vm = require('node:vm');
const SOURCE = __SOURCE__;
const SCENARIO = __SCENARIO__;
const REF = 'a'.repeat(32);
const enc = o => Buffer.from(JSON.stringify(o), 'utf8').toString('base64url');
const payloads = {
  with_a_ref: {v: 1, title: null, body: 'answer', version: 2, ref: REF, page: '', fields: {'f:n:q#0': 'b'.repeat(32)}},
  without_fields: {v: 1, title: null, body: 'answer', version: 2, ref: REF, page: ''},
  no_ref: {v: 1, title: null, body: 'answer', version: 2},
};
const scenario = SCENARIO.split(':');
const rootAttrs = {'data-share': 's1', 'data-max-bytes': '0', 'data-state': 'ready'};
if (scenario[1] === 'reader') { rootAttrs['data-reader'] = 'g:me'; }
const node = () => ({hidden: true, disabled: false, textContent: '', innerHTML: '', children: [], listeners: {},
  appendChild(c) { this.children.push(c); }, addEventListener(t, fn) { this.listeners[t] = fn; },
  getAttribute: k => (k in rootAttrs ? rootAttrs[k] : null)});
const nodes = {};
['rs-root', 'rs-cancel', 'rs-preview', 'rs-error', 'rs-lead', 'rs-send', 'rs-status', 'rs-done'].forEach(id => { nodes[id] = node(); });
const document = {getElementById: id => (nodes[id] = nodes[id] || node()), createElement: () => node()};
const window = {
  atob: s => Buffer.from(s, 'base64').toString('binary'),
  location: {hash: '#' + enc(payloads[scenario[0]]), pathname: '/p/s1/respond'},
  history: {replaceState: () => {}},
  setTimeout: () => 0, close: () => {},
};
window.window = window;
const calls = [];
const answers = (scenario[2] || '201').split(',');
const fetch = (url, init) => {
  calls.push({url, headers: init.headers, body: JSON.parse(init.body)});
  const [code, error] = answers[Math.min(calls.length - 1, answers.length - 1)].split('/');
  const status = Number(code);
  return Promise.resolve({ok: status < 300, status, json: () => Promise.resolve(error ? {error, message: 'm'} : {id: 'pct_1'})});
};
vm.runInNewContext(SOURCE, {window, document, fetch, Blob, decodeURIComponent, JSON, String, parseInt, Object, Array, Number});
const settle = async () => { for (let i = 0; i < 10; i++) { await new Promise(resolve => setImmediate(resolve)); } };
(async () => {
  const send = nodes['rs-send'];
  const clicks = Number(scenario[3] || '1');
  const states = [];
  for (let i = 0; i < clicks && send.listeners.click; i++) {
    send.listeners.click();
    await settle();
    states.push({enabled: !send.disabled, done: !nodes['rs-done'].hidden, status: !nodes['rs-status'].hidden});
  }
  console.log(JSON.stringify({calls, states, sendShown: !send.hidden, statusShown: !nodes['rs-status'].hidden}));
})().catch(e => { console.error(e); process.exit(1); });
"""


def _run(harness: str, source: Path, scenario: str):
    node = shutil.which("node")
    if not node:
        pytest.skip("Node is needed to execute the helper scripts")
    script = harness.replace("__SOURCE__", json.dumps(source.read_text())).replace("__SCENARIO__", json.dumps(scenario))
    run = subprocess.run([node, "-"], input=script, capture_output=True, text=True, timeout=20, check=False)
    assert run.returncode == 0, run.stderr
    return json.loads(run.stdout.strip().splitlines()[-1])


def _helper(scenario: str):
    return _run(_HELPER_HARNESS, STATIC / "agnes-artifact.js", scenario)


def _respond(scenario: str):
    return _run(_RESPOND_HARNESS, STATIC / "respond.js", scenario)


def _respond_page(scenario: str):
    return _run(_RESPOND_PAGE_HARNESS, STATIC / "respond.js", scenario)


def test_respond_opens_the_window_with_the_answer_in_the_fragment_only():
    result = _helper("opens_window_with_fragment")
    assert result["result"] == {"opened": True}
    assert result["path"] == "/p/sh1/respond"
    assert result["target"] == "_blank"
    assert result["payload"] == {"v": 1, "title": "Q", "body": "héllo ✓", "version": 3}
    assert result["noPadding"] is True
    assert result["fetched"] == 0


def test_respond_reports_a_click_opened_window_whose_opener_was_severed_as_opened():
    assert _helper("severed_opener_after_a_click") == {"result": {"opened": True}, "opened": 1}
    assert _helper("popup_blocked") == {"code": "popup_blocked"}


def test_window_decodes_a_valid_fragment():
    assert _respond("valid") == {"title": "T é", "body": "Body ✓", "version": 2}
    assert _respond("null_title_and_version") == {"title": None, "body": "b", "version": None}


def test_window_treats_every_malformed_fragment_as_unreadable():
    assert _respond("bad_inputs") == [None] * 10


def test_window_keeps_a_well_formed_ref_and_refuses_a_malformed_one():
    kept, *refused = _respond("refs")
    assert kept == {
        "title": None,
        "body": "b",
        "version": 2,
        "ref": "a" * 32,
        "page": "pg_1",
        "fields": {"k": "c" * 32},
    }
    assert refused == [None] * 6


def test_the_window_sends_the_ref_fields_and_reader_it_was_rendered_for_and_a_retry_reuses_the_ref():
    result = _respond_page("with_a_ref:reader:503,201:2")
    first, retry = result["calls"]
    assert first["body"] == {
        "title": None,
        "body": "answer",
        "version": 2,
        "ref": "a" * 32,
        "page": "",
        "fields": {"f:n:q#0": "b" * 32},
    }
    assert first["headers"]["x-agnes-draft-reader"] == "g:me"
    assert retry == first
    assert result["states"] == [
        {"enabled": True, "done": False, "status": True},
        {"enabled": False, "done": True, "status": False},
    ]


def test_the_window_refuses_a_ref_without_a_reader_and_omits_fields_it_was_not_given():
    unbound = _respond_page("with_a_ref:none")
    assert unbound["calls"] == [] and unbound["states"] == []
    assert (unbound["sendShown"], unbound["statusShown"]) == (False, True)
    omitted = _respond_page("without_fields:reader")["calls"][0]["body"]
    assert omitted == {"title": None, "body": "answer", "version": 2, "ref": "a" * 32, "page": ""}
    assert _respond_page("no_ref:reader")["calls"][0]["body"] == {"title": None, "body": "answer", "version": 2}


@pytest.mark.parametrize("refusal", ["409/version_unavailable", "409/ref_conflict", "409/reader_mismatch"])
def test_a_refused_answer_is_not_shown_as_saved_and_can_be_sent_again(refusal):
    result = _respond_page(f"with_a_ref:reader:{refusal}")
    assert result["states"] == [{"enabled": True, "done": False, "status": True}]


def test_window_renders_html_in_the_body_only_through_the_shared_sanitizer():
    result = _respond("html_goes_through_the_sanitizer_only")
    assert result["html"] == "<p>RENDERED</p>"
    assert result["renderedInput"] == "<script>alert(1)</script> **b**"
    assert result["title"] == "<img src=x onerror=alert(1)>"
    assert result["titleInnerHtmlUnset"] is True


_DRAFT_HARNESS = r"""
const vm = require('node:vm');
const SOURCE = __SOURCE__;
const SCENARIO = __SCENARIO__;
const ORIGIN = 'https://reader.example';
const N1 = 'a'.repeat(32);
const N2 = 'b'.repeat(32);
const LOAD = 'c'.repeat(32);
const attrs = {'data-share': 'sh1', 'data-form-responses': '1', 'data-version': '3', 'data-draft-load': LOAD};
if (SCENARIO === 'no_load_token_no_drafts') { delete attrs['data-draft-load']; }
const docListeners = {};
const winListeners = {};
const posted = [];
const all = [];
const timers = [];
const observers = [];
const opens = [];
let seed = 0;
class El {
  constructor(tag, props) {
    Object.assign(this, {nodeType: 1, tagName: tag.toUpperCase(), attrs: {}, children: [], parentElement: null, form: null,
      value: '', checked: false, textContent: '', isContentEditable: false, options: [], multiple: false, type: '', id: '',
      isConnected: true}, props || {});
  }
  getAttribute(n) { return n in this.attrs ? this.attrs[n] : null; }
  hasAttribute(n) { return n in this.attrs; }
  get previousElementSibling() {
    const siblings = this.parentElement ? this.parentElement.children : [];
    const i = siblings.indexOf(this);
    return i > 0 ? siblings[i - 1] : null;
  }
  closest(selector) {
    const names = selector.split(',').map(s => s.trim().slice(1, -1));
    for (let node = this; node; node = node.parentElement) {
      if (names.some(name => node.hasAttribute(name))) { return node; }
    }
    return null;
  }
  contains(other) {
    for (let node = other; node; node = node.parentElement) { if (node === this) { return true; } }
    return false;
  }
  dispatchEvent(event) {
    event.target = this;
    (docListeners[event.type] || []).forEach(fn => fn(event));
    return true;
  }
}
const html = new El('html');
const body = new El('body', {parentElement: html});
html.children.push(body);
const forms = [];
function add(tag, props, attributes, parent) {
  const el = new El(tag, props);
  const holder = parent || body;
  Object.assign(el.attrs, attributes || {});
  el.parentElement = holder;
  if (holder.tagName === 'FORM') { el.form = holder; }
  holder.children.push(el);
  if (tag === 'form') { forms.push(el); } else { all.push(el); }
  return el;
}
function remove(el) {
  el.isConnected = false;
  el.parentElement.children.splice(el.parentElement.children.indexOf(el), 1);
  all.splice(all.indexOf(el), 1);
}
const mutate = () => observers.slice().forEach(o => o.callback([]));
class MutationObserver {
  constructor(callback) { this.callback = callback; }
  observe() { observers.push(this); }
  disconnect() { observers.splice(observers.indexOf(this), 1); }
}
const document = {
  currentScript: {getAttribute: n => (n in attrs ? attrs[n] : null)},
  hidden: false,
  documentElement: html,
  forms,
  dispatchEvent: () => true,
  addEventListener: (type, fn) => { (docListeners[type] = docListeners[type] || []).push(fn); },
  querySelectorAll: () => all.filter(e => ['INPUT', 'TEXTAREA', 'SELECT'].includes(e.tagName) || 'contenteditable' in e.attrs),
  getElementsByName: name => all.filter(e => e.attrs.name === name),
};
const parent = {postMessage: message => posted.push(JSON.parse(JSON.stringify(message)))};
const stranger = {postMessage: () => {}};
const window = {
  setTimeout: (fn, ms) => { timers.push({fn, ms: ms || 0}); return timers.length; }, clearTimeout: () => {},
  setInterval: () => 0, clearInterval: () => {},
  open: url => { opens.push(url); return {}; },
  btoa: s => Buffer.from(s, 'binary').toString('base64'),
  crypto: {getRandomValues: bytes => { seed += 1; bytes.fill(seed); return bytes; }},
  location: {protocol: 'https:', host: 'reader.example'},
  parent,
  addEventListener: (type, fn) => { (winListeners[type] = winListeners[type] || []).push(fn); },
};
window.window = window;
window.document = document;
class Event { constructor(type, options) { this.type = type; this.bubbles = !!(options && options.bubbles); } }
class CustomEvent extends Event { constructor(type, options) { super(type, options); this.detail = options && options.detail; } }
class SubmitEvent extends Event { constructor(type, options) { super(type, options); this.submitter = options.submitter; } }
const Element = {prototype: {hasAttribute(name) { return this.hasAttribute(name); }}};
const HTMLFormElement = {prototype: {reportValidity() { return true; }}};
const EventTarget = {prototype: {dispatchEvent(event) { return this.dispatchEvent(event); }}};
const fetch = async () => ({ok: true, status: 200, json: async () => ({})});
vm.runInNewContext(SOURCE, {window, document, navigator: {}, fetch, Event, CustomEvent, SubmitEvent, Element, HTMLFormElement,
  EventTarget, MutationObserver, TextEncoder, Promise, encodeURIComponent, parseInt, isFinite});
const fromParent = (data, source, origin, ports) => (winListeners.message || [])
  .forEach(fn => fn({source: source || parent, origin: origin || ORIGIN, data, ports: ports || []}));
const makePort = log => ({onmessage: null, postMessage(m) { log.push(Object.assign(JSON.parse(JSON.stringify(m)), {via: 'port'})); }});
const port = makePort(posted);
const helloDoc = () => (posted.find(m => m.type === 'draft-hello') || {}).doc;
const connect = () => fromParent({type: 'draft-bind', doc: helloDoc()}, parent, ORIGIN, [port]);
const restore = fields => {
  if (!port.onmessage) { connect(); }
  if (port.onmessage) { port.onmessage({data: {type: 'draft-restore', fields}}); }
};
const user = (el, type) => el.dispatchEvent(new Event(type || 'input', {bubbles: true}));
const bind = () => restore({});
const runZero = () => {
  for (let i = 0; i < timers.length; i++) {
    if (timers[i].ms === 0) { const [t] = timers.splice(i, 1); i -= 1; t.fn(); }
  }
};
const sets = () => {
  const out = {};
  posted.filter(m => m.type === 'draft-set' && m.via === 'port').forEach(m => { out[m.key] = m.value; });
  return out;
};

function form() {
  const q0 = add('input', {type: 'text'}, {name: 'q'});
  const q1 = add('input', {type: 'text'}, {name: 'q'});
  const notes = add('textarea', {id: 'notes'});
  const agree = add('input', {type: 'checkbox'}, {name: 'agree'});
  const red = add('input', {type: 'radio', value: 'red'}, {name: 'color'});
  const blue = add('input', {type: 'radio', value: 'blue'}, {name: 'color'});
  const tags = add('select', {multiple: true, options: [{value: 'x', selected: false}, {value: 'y', selected: false}, {value: 'z', selected: false}]}, {name: 'tags'});
  const editor = add('div', {isContentEditable: true}, {contenteditable: 'true'});
  const inner = add('span', {isContentEditable: true}, {}, editor);
  const pw = add('input', {type: 'password'}, {name: 'pw'});
  const hidden = add('input', {type: 'hidden'}, {name: 'token'});
  const wrap = add('div', {}, {'data-agnes-no-draft': ''});
  const secret = add('input', {type: 'text'}, {name: 'secret'}, wrap);
  const named = add('input', {type: 'text'}, {'data-agnes-field': 'email', name: 'q'});
  return {q0, q1, notes, agree, red, blue, tags, editor, inner, pw, hidden, secret, named};
}

const scenarios = {
  async serializes_each_kind() {
    const f = form();
    bind();
    f.q0.value = 'a'; user(f.q0);
    f.q1.value = 'b'; user(f.q1);
    f.notes.value = 'line'; user(f.notes);
    f.agree.checked = true; user(f.agree, 'change');
    f.blue.checked = true; user(f.blue, 'change');
    f.tags.options[0].selected = true; f.tags.options[2].selected = true; user(f.tags, 'change');
    f.editor.textContent = '<b>hi</b>'; user(f.inner);
    f.pw.value = 'hunter2'; user(f.pw);
    f.hidden.value = 'x'; user(f.hidden);
    f.secret.value = 'no'; user(f.secret);
    f.named.value = 'me@example.org'; user(f.named);
    const {doc, ...hello} = posted[0];
    return {sets: sets(N1), hello, doc: /^[0-9a-f]{32}$/.test(doc),
      sameDoc: posted.filter(m => m.type === 'draft-hello').every(m => m.doc === doc)};
  },
  async restores_once_into_untouched_fields_without_echo() {
    const f = form();
    const seen = [];
    document.addEventListener('input', e => seen.push(e.target.attrs.name || e.target.id || e.target.tagName));
    let editorChanged = 0;
    document.addEventListener('change', e => { if (e.target === f.editor) { editorChanged += 1; } });
    f.q0.value = 'mine'; user(f.q0);
    const before = posted.length;
    restore({
      'f:n:q#0': 'old', 'f:n:q#1': 'kept', 'f:n:color': '=red', 'f:n:tags#0': '["y"]', 'f:n:agree#0': 'true',
      'f:p:body:0/div:0': '<img src=x onerror=alert(1)>', 'c:score': '7', 'f:i:notes': 'note',
    });
    restore({'f:n:q#1': 'second', 'c:score': '8'});
    return {
      q0: f.q0.value, q1: f.q1.value, red: f.red.checked, blue: f.blue.checked,
      tags: f.tags.options.map(o => o.selected), agree: f.agree.checked, notes: f.notes.value,
      editorText: f.editor.textContent, editorHtml: f.editor.innerHTML === undefined, editorChanged,
      score: window.Agnes.draft.get('score'),
      echoed: posted.slice(before).filter(m => (m.type === 'draft-set' || m.type === 'draft-clear') && m.key !== 'f:n:q#0').length,
      authorSaw: seen.length > 2,
    };
  },
  async a_late_restore_fills_only_untouched_fields_each_time() {
    const f = form();
    restore({'f:n:q#0': 'early'});
    f.q1.value = 'typed'; user(f.q1);
    port.onmessage({data: {type: 'draft-restore-late', fields: {'f:n:q#0': 'server', 'f:n:q#1': 'server', 'f:i:notes': 'server note'}}});
    const first = f.notes.value;
    port.onmessage({data: {type: 'draft-restore-late', fields: {'f:i:notes': 'again', 'f:n:q#1': 'server again'}}});
    return {q0: f.q0.value, q1: f.q1.value, first, notes: f.notes.value};
  },
  async a_late_removal_clears_a_multi_select_and_a_checkbox() {
    const f = form();
    restore({'f:n:tags#0': '["x"]', 'f:n:agree#0': 'true'});
    const restored = {tags: f.tags.options.map(o => o.selected), agree: f.agree.checked};
    port.onmessage({data: {type: 'draft-restore-late', fields: {'f:n:tags#0': '', 'f:n:agree#0': ''}}});
    return {restored, tags: f.tags.options.map(o => o.selected), agree: f.agree.checked};
  },
  async every_late_restore_lands_in_an_untouched_field() {
    const f = form();
    restore({'f:i:notes': 'v0'});
    const seen = [];
    for (let i = 1; i <= 7; i++) {
      port.onmessage({data: {type: 'draft-restore-late', fields: {'f:i:notes': 'v' + i}}});
      seen.push(f.notes.value);
    }
    return {seen};
  },
  async a_late_restore_clears_an_untouched_field_the_server_removed() {
    const f = form();
    restore({'f:i:notes': 'old'});
    const restored = f.notes.value;
    port.onmessage({data: {type: 'draft-restore-late', fields: {'f:i:notes': ''}}});
    return {restored, notes: f.notes.value};
  },
  async binds_only_a_port_its_parent_sends() {
    const f = form();
    f.notes.value = 'typed'; user(f.notes);
    const unbound = posted.filter(m => m.type === 'draft-set').length;
    fromParent({type: 'guest-config'});
    const strangerPort = makePort([]);
    fromParent({type: 'draft-bind', doc: helloDoc()}, stranger, ORIGIN, [strangerPort]);
    const otherOriginPort = makePort([]);
    fromParent({type: 'draft-bind', doc: helloDoc()}, parent, 'null', [otherOriginPort]);
    fromParent({type: 'draft-bind', doc: helloDoc()}, parent, ORIGIN, []);
    const otherDocPort = makePort([]);
    fromParent({type: 'draft-bind', doc: 'e'.repeat(32)}, parent, ORIGIN, [otherDocPort]);
    fromParent({type: 'draft-restore', fields: {'f:n:q#0': 'window restore'}});
    const afterRefused = f.q0.value;
    restore({'f:n:q#0': 'current'});
    const latePort = makePort([]);
    fromParent({type: 'draft-bind', doc: helloDoc()}, parent, ORIGIN, [latePort]);
    fromParent({type: 'guest-config'});
    let code = null;
    try { window.Agnes.draft.set('k', 5); } catch (e) { code = e.code; }
    return {unbound, afterRefused, q0: f.q0.value, replayed: sets(),
      otherPorts: [strangerPort, otherOriginPort, otherDocPort, latePort].filter(p => p.onmessage !== null).length,
      windowDrafts: posted.filter(m => m.via !== 'port' && m.type !== 'draft-hello').length,
      hellos: posted.filter(m => m.type === 'draft-hello').map(m => m.load), code};
  },
  async no_load_token_no_drafts() {
    const notes = add('textarea', {id: 'notes'});
    fromParent({type: 'guest-config'});
    bind();
    notes.value = 'typed'; user(notes);
    return {posted: posted.length};
  },
  async limits_count_utf8_bytes() {
    const notes = add('textarea', {id: 'notes'});
    bind();
    notes.value = '€'.repeat(11000); user(notes);
    const skipped = posted.filter(m => m.type === 'draft-skip').map(m => m.key);
    notes.value = '€'.repeat(10000); user(notes);
    let code = null;
    try { window.Agnes.draft.set('k', '€'.repeat(11000)); } catch (e) { code = e.code; }
    return {skipped, kept: (sets(N1)['f:i:notes'] || '').length, code};
  },
  async radios_group_per_form() {
    const one = add('form');
    const two = add('form');
    const a1 = add('input', {type: 'radio', value: 'x'}, {name: 'pick'}, one);
    const a2 = add('input', {type: 'radio', value: 'y'}, {name: 'pick'}, one);
    const b1 = add('input', {type: 'radio', value: 'x'}, {name: 'pick'}, two);
    add('input', {type: 'radio', value: 'y'}, {name: 'pick'}, two);
    bind();
    a2.checked = true; user(a2, 'change');
    b1.checked = true; user(b1, 'change');
    a1.checked = false;
    return sets(N1);
  },
  async a_field_the_document_re_renders_is_restored_into_its_new_element() {
    const country = add('select', {options: [{value: 'cz'}]}, {name: 'country'});
    let city = add('select', {options: [{value: 'prague'}]}, {name: 'city'});
    const oldCity = city;
    document.addEventListener('change', e => {
      if (e.target !== country) { return; }
      remove(city);
      city = add('select', {options: [{value: 'prague'}]}, {name: 'city'});
      mutate();
    });
    const before = posted.length;
    restore({'f:n:country#0': 'cz', 'f:n:city#0': 'prague'});
    const oldValue = oldCity.value;
    runZero();
    return {country: country.value, city: city.value, oldValue, replaced: city !== oldCity,
      echoed: posted.slice(before).filter(m => m.type === 'draft-set').length};
  },
  async an_author_transformed_restore_is_written_once() {
    const notes = add('textarea', {id: 'notes'});
    let inputs = 0;
    let changes = 0;
    document.addEventListener('input', e => {
      if (e.target !== notes) { return; }
      inputs += 1;
      notes.value = notes.value.toUpperCase() + ' (checked)';
      mutate();
    });
    document.addEventListener('change', e => { if (e.target === notes) { changes += 1; } });
    restore({'f:i:notes': 'hi'});
    runZero();
    mutate();
    runZero();
    return {inputs, changes, value: notes.value};
  },
  async an_empty_valued_radio_is_not_no_selection() {
    const none = add('input', {type: 'radio', value: ''}, {name: 'size'});
    add('input', {type: 'radio', value: 'big'}, {name: 'size'});
    const quiet = add('input', {type: 'radio', value: ''}, {name: 'tone'});
    const loud = add('input', {type: 'radio', value: 'loud', checked: true}, {name: 'tone'});
    none.checked = true; user(none, 'change');
    restore({'f:n:tone': '='});
    return {stored: sets(N1)['f:n:size'], quiet: quiet.checked, loud: loud.checked};
  },
  async fields_inside_a_shadow_root_are_not_captured() {
    const shadowRoot = {};
    const inner = add('input', {type: 'text', getRootNode: () => shadowRoot}, {name: 'inside'});
    const outer = add('input', {type: 'text', getRootNode: () => document}, {name: 'outside'});
    bind();
    inner.value = 'x'; user(inner);
    outer.value = 'y'; user(outer);
    return sets(N1);
  },
  async a_select_whose_options_arrive_later_is_restored() {
    const city = add('select', {options: []}, {name: 'city'});
    restore({'f:n:city#0': 'prague'});
    const early = city.value;
    city.options.push({value: 'brno'}, {value: 'prague'});
    mutate();
    runZero();
    return {early, city: city.value, echoed: posted.filter(m => m.type === 'draft-set').length};
  },
  async each_respond_carries_its_own_ref_and_a_bridged_submit_the_hashes_of_its_form() {
    const box = add('form');
    const inside = add('input', {type: 'text'}, {name: 'q'}, box);
    const outside = add('input', {type: 'text'}, {name: 'z'});
    const button = add('button', {type: 'submit'}, {}, box);
    document.addEventListener('submit', () => { window.Agnes.respond({body: 'answer'}); });
    const unbound = await window.Agnes.respond({body: 'before the chrome bound'});
    bind();
    inside.value = 'héllo ✓ 😀'; user(inside);
    outside.value = 'not in the form'; user(outside);
    const direct = await window.Agnes.respond({body: 'direct'});
    (winListeners.click || []).forEach(fn => fn({composedPath: () => [button], target: button, defaultPrevented: false}));
    runZero();
    const payloads = opens.map(url => JSON.parse(Buffer.from(url.split('#')[1], 'base64url').toString('utf8')));
    let saved = null;
    document.dispatchEvent = event => { saved = event.detail; return true; };
    port.onmessage({data: {type: 'response-saved', ref: payloads[2].ref}});
    port.onmessage({data: {type: 'response-saved', ref: 'not a ref'}});
    return {unbound, direct, payloads, saved,
      opened: posted.filter(m => m.type === 'respond-opened' && m.via === 'port').map(m => m.ref),
      windowOpened: posted.filter(m => m.type === 'respond-opened' && m.via !== 'port').length};
  },
  async hashes_too_long_for_the_window_refuse_the_answer_and_open_nothing() {
    const box = add('form');
    for (let i = 0; i < 200; i++) {
      const el = add('input', {type: 'text'}, {name: 'n' + String(i).padStart(3, '0') + 'x'.repeat(226)}, box);
      el.value = 'v';
    }
    const button = add('button', {type: 'submit'}, {}, box);
    let outcome = null;
    document.addEventListener('submit', () => {
      window.Agnes.respond({body: 'answer'}).then(r => { outcome = r; }, e => { outcome = {code: e.code}; });
    });
    bind();
    (winListeners.click || []).forEach(fn => fn({composedPath: () => [button], target: button, defaultPrevented: false}));
    runZero();
    for (let i = 0; i < 5; i++) { await new Promise(resolve => setImmediate(resolve)); }
    return {outcome, opens: opens.length, opened: posted.filter(m => m.type === 'respond-opened').length};
  },
  async an_oversized_field_is_skipped_with_the_hash_of_its_value() {
    const notes = add('textarea', {id: 'notes'});
    bind();
    notes.value = 'x'.repeat(40000); user(notes);
    return posted.filter(m => m.type === 'draft-skip').map(m => ({key: m.key, h: m.h}));
  },
};
scenarios[SCENARIO]().then(r => console.log(JSON.stringify(r)), e => { console.error(e); process.exit(1); });
"""

_CHROME_HARNESS = r"""
const vm = require('node:vm');
const SOURCE = __SOURCE__;
const SCENARIO = __SCENARIO__;
const LOAD = 'd'.repeat(32);
const rootAttrs = {'data-share': 's1', 'data-draft-reader': 'g:me', 'data-draft-version': '2', 'data-draft-page': '',
  'data-draft-load': LOAD};
const store = new Map([['agnes.draft.v1:s1:2::g:other', '{"fields":{}}'], ['agnes.draft.v1:s9:1::g:me', '{"fields":{}}']]);
if (['load_before_ready_still_restores_and_saves', 'self_navigation_before_the_first_load_gets_nothing'].includes(SCENARIO)) {
  store.set('agnes.draft.v1:s1:2::g:me', JSON.stringify({fields: {'f:i:notes': {v: 'kept', rev: 1, at: 1, deleted: false}}, opened: {}, acked: {}}));
}
let full = false;
let broken = false;
let staleKey = null;
const prompts = [];
const quotaError = () => { const error = new Error('full'); error.name = 'QuotaExceededError'; return error; };
const localStorage = {
  get length() { return store.size; },
  key: i => Array.from(store.keys())[i] ?? null,
  getItem: k => (k === staleKey ? null : store.has(k) ? store.get(k) : null),
  setItem: (k, v) => {
    if (full) { throw quotaError(); }
    if (broken) { throw new Error('nope'); }
    store.set(k, String(v));
  },
  removeItem: k => { store.delete(k); },
};
const toFrame = [];
const winListeners = {};
const rootListeners = {};
const timers = [];
const delays = [];
const assigned = [];
let confirmAnswer = true;
let seed = 0;
const portInbox = [];
const framePorts = [];
const frameWindow = {postMessage: (message, target, transfer) => {
  toFrame.push(JSON.parse(JSON.stringify(message)));
  (transfer || []).forEach(p => framePorts.push(p));
}};
class MessageChannel {
  constructor() {
    const make = () => ({onmessage: null, closed: false, other: null,
      postMessage(m) { const to = this.other; if (this.closed || to.closed) { return; }
        const data = JSON.parse(JSON.stringify(m)); if (to.inbox) { to.inbox.push(data); } if (to.onmessage) { to.onmessage({data}); } },
      close() { this.closed = true; }});
    this.port1 = make();
    this.port2 = make();
    this.port1.other = this.port2;
    this.port2.other = this.port1;
    this.port2.inbox = portInbox;
  }
}
const stranger = {};
const frameListeners = {};
const frame = {contentWindow: frameWindow, addEventListener: (t, fn) => { frameListeners[t] = fn; }, getAttribute: () => '/p/s1/guest/frame', setAttribute: () => {}};
const status = {textContent: '', attrs: {}, setAttribute(k, v) { this.attrs[k] = v; }};
const view = () => ({state: status.attrs['data-state'] || '', visible: status.textContent !== ''});
const stub = () => ({hidden: true, textContent: '', attrs: {}, listeners: {},
  setAttribute(k, v) { this.attrs[k] = v; }, addEventListener(t, fn) { this.listeners[t] = fn; }});
const elsewhere = {'gr-elsewhere': stub(), 'gr-elsewhere-text': stub(), 'gr-elsewhere-open': stub(), 'gr-elsewhere-discard': stub()};
const root = {getAttribute: k => rootAttrs[k] ?? null, querySelector: () => null, querySelectorAll: () => [], classList: {contains: () => false},
  addEventListener: (t, fn) => { (rootListeners[t] = rootListeners[t] || []).push(fn); }};
const document = {
  title: '', querySelector: s => (s === '.gr' ? root : null),
  getElementById: id => (id === 'gr-frame' ? frame : id === 'gr-draft' ? status : elsewhere[id] || null),
  addEventListener: () => {},
};
const window = {
  localStorage, crypto: {getRandomValues: bytes => { seed += 1; bytes.fill(seed); return bytes; }},
  location: {hash: '', href: 'https://reader.example/p/s1', origin: 'https://reader.example', assign: u => assigned.push(u)},
  setTimeout: (fn, ms) => { timers.push(fn); delays.push(ms || 0); return timers.length; }, clearTimeout: () => {},
  confirm: message => { prompts.push(message); return confirmAnswer; },
  addEventListener: (t, fn) => { (winListeners[t] = winListeners[t] || []).push(fn); },
  removeEventListener: (t, fn) => { winListeners[t] = (winListeners[t] || []).filter(f => f !== fn); },
};
const intervals = [];
const fetches = [];
const server = {status: {}, error: {}, held: null, hold: false, put: {acked: {}}, row: {fields: {}},
  list: {data: [], has_more: false, next_cursor: null}, receipts: {}, receiptStatus: 404};
if (SCENARIO === 'server_answers_sent_on_another_device_read_as_sent') {
  server.row = {fields: {a: {v: 'one', rev: 1, at: 1, deleted: false}, b: {v: 'two', rev: 1, at: 1, deleted: false}}, sent: {}};
}
if (SCENARIO === 'server_a_get_answered_after_a_confirmed_put_changes_nothing') {
  store.set('agnes.draft.v1:s1:2::g:me', JSON.stringify({fields: {q: {v: 'new', rev: 2, at: 2, deleted: false}}, acked: {q: 1}, opened: {}}));
  server.hold = true;
  server.row = {fields: {q: {v: 'old', rev: 1, at: 1, deleted: false}}};
  server.put = {acked: {q: 2}};
}
if (SCENARIO === 'server_a_late_server_removal_clears_the_restored_field') {
  store.set('agnes.draft.v1:s1:2::g:me', JSON.stringify({fields: {q: {v: 'old', rev: 1, at: 1, deleted: false}}, acked: {q: 1}, opened: {}}));
  server.hold = true;
}
if (SCENARIO === 'server_discarding_another_version_removes_it_here_and_on_the_server') {
  store.set('agnes.draft.v1:s1:1::g:me', JSON.stringify({fields: {q: {v: 'old version', rev: 1, at: 1, deleted: false}}}));
  server.list = {data: [{version: 1, page: '', fields: 1, updated_at: null}], has_more: false, next_cursor: null};
}
if (['server_a_late_get_keeps_what_was_typed_meanwhile', 'server_a_late_first_read_does_not_undo_a_confirmed_answer']
  .includes(SCENARIO)) {
  server.hold = true;
}
if (SCENARIO === 'server_a_late_server_copy_is_restored_into_untouched_fields') {
  server.hold = true;
  server.row = {fields: {f: {v: 'late', rev: 2, at: 2, deleted: false}}};
}
if (SCENARIO === 'server_sync_merges_and_sends_only_unacked_on_leave') {
  server.row = {fields: {f: {v: 'from another device', rev: 3, at: 1, deleted: false}}};
  server.list = {data: [{version: 1, page: '', fields: 2, updated_at: null}, {version: 2, page: '', fields: 1, updated_at: null}],
    has_more: false, next_cursor: null};
}
if (SCENARIO.startsWith('server_')) {
  window.setInterval = fn => { intervals.push(fn); return intervals.length; };
  window.fetch = (url, init) => {
    const method = (init && init.method) || 'GET';
    fetches.push({url, method, keepalive: !!(init && init.keepalive), body: init && init.body ? JSON.parse(init.body) : null,
      reader: init && init.headers ? init.headers['x-agnes-draft-reader'] : undefined});
    if (url.indexOf('/receipts/') !== -1) {
      if (server.offline) { return Promise.reject(new TypeError('Failed to fetch')); }
      const found = server.receipts[url.split('/receipts/')[1]];
      const status = found ? 200 : server.receiptStatus;
      return Promise.resolve({status, ok: status === 200, json: () => Promise.resolve(found || {error: 'not_found'})});
    }
    const code = server.status[method] || 200;
    const ok = code >= 200 && code < 300;
    const body = () => (!ok ? server.error[method] || {} : method === 'PUT' ? server.put : method === 'DELETE' ? null :
      url.indexOf('?') === -1 ? server.list : server.row);
    const response = {status: code, ok, json: () => Promise.resolve(body())};
    if (server.hold && method === 'GET' && url.indexOf('?') !== -1) {
      return new Promise(resolve => { server.held = () => resolve(response); });
    }
    return Promise.resolve(response);
  };
}
vm.runInNewContext(SOURCE, {window, document, navigator: {}, URL, TextEncoder, Date, MessageChannel});
const settle = async () => { for (let i = 0; i < 10; i++) { await new Promise(resolve => setImmediate(resolve)); } };
const pagehide = () => (winListeners.pagehide || []).forEach(fn => fn({}));
const D = window.AgnesDrafts;
const fromFrame = (data, source) => (winListeners.message || []).forEach(fn => fn({source: source || frameWindow, data}));
const DOC1 = '1'.repeat(32);
const DOC2 = '2'.repeat(32);
const hello = extra => {
  const before = framePorts.length;
  fromFrame(Object.assign({type: 'draft-hello', load: LOAD, doc: DOC1, share: 's1', version: '2', page: ''}, extra || {}));
  return framePorts.length > before ? framePorts[framePorts.length - 1] : null;
};
const runTimers = () => { while (timers.length) { timers.shift()(); } };
const saved = key => JSON.parse(store.get(key || 'agnes.draft.v1:s1:2::g:me') || 'null');
const REF1 = 'e'.repeat(32);
const REF2 = 'f'.repeat(32);
const receiptGets = () => fetches.filter(f => f.url.indexOf('/receipts/') !== -1);
const rowReads = () => fetches.filter(f => f.method === 'GET' && f.url.indexOf('?') !== -1).length;
const chip = () => ({state: view().state, warned: warned()});
const receiptFor = (ref, sent) => {
  server.receipts[ref] = {ref, version: 2, page: '', created_at: null};
  server.row = {fields: {}, sent};
};
const savedRefs = () => portInbox.filter(m => m.type === 'response-saved').map(m => m.ref);
const sendAnswer = async (n, ref) => {
  n.postMessage({type: 'respond-opened', ref});
  runTimers();
  await settle();
};
const warned = () => (winListeners.beforeunload || []).length;
const storageEvent = (key, newValue, skipLast) => (winListeners.storage || [])
  .slice(0, skipLast ? -1 : undefined).forEach(fn => fn({key, newValue}));
const refuseWith = (code, error) => {
  server.status.PUT = code;
  server.error.PUT = error ? {error} : {};
};
const refusedSync = async (code, error) => {
  await settle();
  const n = hello();
  n.postMessage({type: 'draft-set', key: 'f', value: 'typed'});
  runTimers();
  refuseWith(code, error);
  intervals[0]();
  await settle();
  n.postMessage({type: 'draft-set', key: 'f', value: 'more'});
  runTimers();
  intervals[0]();
  await settle();
  const kept = saved();
  return {keys: Array.from(store.keys()).sort(), value: kept && kept.fields.f.v,
    puts: fetches.filter(f => f.method === 'PUT').length};
};
const refusedKeepalive = async (code, error) => {
  await settle();
  const n = hello();
  n.postMessage({type: 'draft-set', key: 'f', value: 'typed'});
  runTimers();
  refuseWith(code, error);
  pagehide();
  await settle();
  n.postMessage({type: 'draft-set', key: 'f', value: 'more'});
  runTimers();
  intervals[0]();
  await settle();
  return {keepalive: fetches.filter(f => f.keepalive).length, keys: Array.from(store.keys()).sort(),
    puts: fetches.filter(f => f.method === 'PUT').length, pageshow: (winListeners.pageshow || []).length};
};

const scenarios = {
  async a_message_of_another_window_or_document_is_ignored() {
    const refused = [hello({load: 'e'.repeat(32)}), hello({load: undefined}), hello({share: 's2'}), hello({version: '3'})];
    fromFrame({type: 'draft-set', key: 'f:n:q#0', value: 'unbound'});
    const n = hello();
    fromFrame({type: 'draft-set', key: 'f:n:q#0', value: 'window'});
    fromFrame({type: 'draft-set', key: 'f:n:q#0', value: 'forged'}, stranger);
    n.postMessage({type: 'draft-set', key: 'f:n:q#0', value: 'current'});
    frameListeners.load();
    fromFrame({type: 'guest-ready'});
    n.postMessage({type: 'draft-set', key: 'f:n:q#1', value: 'after events'});
    const again = hello({doc: DOC2});
    n.postMessage({type: 'draft-set', key: 'f:n:q#1', value: 'old port'});
    window.AgnesGuestDrafts.mayLeave();
    again.postMessage({type: 'draft-set', key: 'f:n:q#1', value: 'after leaving'});
    runTimers();
    return {refused, rebound: again !== null && again !== n, fields: saved().fields,
      restores: portInbox.filter(m => m.type === 'draft-restore').map(r => r.fields),
      windowDrafts: toFrame.filter(m => m.type !== 'guest-config' && m.type !== 'draft-bind').length};
  },
  async duplicate_hellos_of_one_document_keep_one_channel() {
    const first = hello();
    const repeated = hello();
    fromFrame({type: 'guest-config'});
    const badDoc = hello({doc: 'not hex'});
    first.postMessage({type: 'draft-set', key: 'f:i:notes', value: 'one'});
    first.postMessage({type: 'respond-opened', ref: REF1});
    runTimers();
    const afterFirst = {stored: saved().fields['f:i:notes'].v, pending: Object.keys(saved().pending)};
    const reloaded = hello({doc: DOC2});
    first.postMessage({type: 'draft-set', key: 'f:i:notes', value: 'dead port'});
    reloaded.postMessage({type: 'draft-set', key: 'f:i:notes', value: 'two'});
    runTimers();
    return {repeated, badDoc, afterFirst, reloaded: reloaded !== null, stored: saved().fields['f:i:notes'].v,
      binds: toFrame.filter(m => m.type === 'draft-bind').map(m => m.doc)};
  },
  async a_replacement_after_binding_gets_no_state_and_cannot_write() {
    const n = hello();
    const windowBefore = toFrame.length;
    fromFrame({type: 'guest-ready'});
    frameListeners.load();
    fromFrame({type: 'draft-set', key: 'f:i:notes', value: 'forged'});
    fromFrame({type: 'draft-clear', key: 'f:i:notes'});
    fromFrame({type: 'respond-opened', ref: REF1});
    const key = 'agnes.draft.v1:s1:2::g:me';
    store.set(key, JSON.stringify({fields: {'f:i:notes': {v: 'from tab two', rev: 1, at: 1, deleted: false}}, opened: {}, acked: {}}));
    storageEvent(key, store.get(key));
    runTimers();
    n.postMessage({type: 'respond-opened', ref: REF2});
    runTimers();
    return {windowDrafts: toFrame.slice(windowBefore).filter(m => m.type !== 'guest-config').length,
      portStates: portInbox.filter(m => m.type === 'draft-state').map(m => m.state),
      stored: Object.fromEntries(Object.entries(saved().fields).map(([k, e]) => [k, e.v])), unsent: warned(),
      pending: Object.keys(saved().pending)};
  },
  async load_before_ready_still_restores_and_saves() {
    frameListeners.load();
    fromFrame({type: 'guest-ready'});
    frameListeners.load();
    const n = hello();
    n.postMessage({type: 'draft-set', key: 'f:i:other', value: 'new'});
    runTimers();
    return {bound: !!n, restored: portInbox.filter(m => m.type === 'draft-restore').map(r => r.fields),
      stored: Object.keys(saved().fields).sort()};
  },
  async limits_are_kept_by_the_chrome_and_shown() {
    const n = hello();
    const empty = view();
    n.postMessage({type: 'draft-set', key: 'k0', value: 'v'});
    const pending = view();
    runTimers();
    const kept = view();
    for (let i = 1; i < 201; i++) { n.postMessage({type: 'draft-set', key: 'k' + i, value: 'v'}); }
    n.postMessage({type: 'draft-set', key: 'k0', value: 'x'.repeat(32769)});
    n.postMessage({type: 'draft-set', key: 'k'.repeat(300), value: 'v'});
    runTimers();
    const fields = saved().fields;
    return {empty, pending, kept, shown: view(), count: Object.keys(fields).length, k0: fields.k0.v, has200: 'k200' in fields,
      states: portInbox.filter(m => m.type === 'draft-state').map(m => m.state)};
  },
  async bytes_quota_and_a_refused_key_reach_the_status() {
    const a = D.store('agnes.draft.v1:s1:7::g:me', 'g:me');
    const euro = [a.set('a', '€'.repeat(11000)), a.set('a', '€'.repeat(10000))];
    const b = D.store('agnes.draft.v1:s1:8::g:me', 'g:me');
    b.set('k'.repeat(300), 'v');
    b.set('ok', 'v');
    const refused = b.status();
    const c = D.store('agnes.draft.v1:s1:9::g:me', 'g:me');
    c.set('a', 'v');
    full = true;
    c.flush();
    const quota = c.status();
    full = false;
    c.flush();
    c.set('b', 'w');
    c.flush();
    return {euro, refused, quota, recovered: c.status()};
  },
  async the_record_stays_bounded() {
    const key = 'agnes.draft.v1:s1:6::g:me';
    const opened = {};
    const pending = {};
    const fields = {a: {v: '1', rev: 1, at: 1, deleted: false}};
    for (let i = 0; i < 2000; i++) { opened['gone' + i] = 3; }
    for (let i = 0; i < 9; i++) { pending[String(i).repeat(32)] = 100 + i; }
    pending['not a ref'] = 999;
    for (let i = 0; i < 500; i++) { fields['t' + i] = {v: '', rev: 2, at: i, deleted: true}; }
    store.set(key, JSON.stringify({fields, opened, acked: opened, pending, done: opened}));
    const s = D.store(key, 'g:me');
    s.pend('a'.repeat(32));
    s.pend('missing');
    s.set('b', 'v');
    s.flush();
    const record = JSON.parse(store.get(key));
    const tombs = Object.keys(record.fields).filter(k => record.fields[k].deleted);
    return {opened: record.opened === undefined, acked: Object.keys(record.acked).length, tombs: tombs.length,
      oldestKept: tombs.includes('t0'), size: store.get(key).length, pending: Object.keys(record.pending).sort(),
      done: Object.keys(record.done).length};
  },
  async two_tabs_keep_both_answers_and_tombstones() {
    const key = 'agnes.draft.v1:s1:5::g:me';
    let refreshed = 0;
    const tabA = D.store(key, 'g:me', () => { refreshed += 1; });
    const tabB = D.store(key, 'g:me');
    tabA.set('f1', 'a');
    tabA.flush();
    tabB.set('f2', 'b');
    tabB.flush();
    const afterB = Object.keys(saved(key).fields).sort();
    storageEvent(key, store.get(key));
    const seenByA = tabA.values();
    tabA.clear('f1');
    tabA.flush();
    storageEvent(key, store.get(key));
    tabB.set('f2', 'b2');
    tabB.flush();
    return {afterB, seenByA, refreshed: refreshed > 0, final: tabB.values(), stored: saved(key).fields.f1.deleted};
  },
  async concurrent_tabs_converge_after_their_storage_events() {
    const key = 'agnes.draft.v1:s1:10::g:me';
    const tabA = D.store(key, 'g:me');
    const tabB = D.store(key, 'g:me');
    tabA.set('a', '1');
    tabB.set('b', '2');
    staleKey = key;
    tabB.flush();
    const writtenByB = store.get(key);
    tabA.flush();
    const lost = Object.keys(saved(key).fields);
    staleKey = null;
    winListeners.storage[1]({key, newValue: writtenByB});
    winListeners.storage[2]({key, newValue: store.get(key)});
    runTimers();
    return {lost, final: Object.keys(saved(key).fields).sort()};
  },
  async unavailable_storage_never_reads_as_kept() {
    const real = window.localStorage;
    Object.defineProperty(window, 'localStorage', {configurable: true, get() {
      const error = new Error('denied'); error.name = 'SecurityError'; throw error;
    }});
    const s = D.store('agnes.draft.v1:s1:11::g:me', 'g:me');
    const idle = s.status();
    s.set('a', 'v');
    const typed = s.status();
    s.flush();
    const flushed = s.status();
    Object.defineProperty(window, 'localStorage', {configurable: true, writable: true, value: real});
    broken = true;
    const t = D.store('agnes.draft.v1:s1:12::g:me', 'g:me');
    t.set('a', 'v');
    t.flush();
    const thrown = t.status();
    broken = false;
    return {idle, typed, flushed, thrown};
  },
  async equal_revisions_converge_on_one_value() {
    const key = 'agnes.draft.v1:s1:13::g:me';
    const realNow = Date.now;
    Date.now = () => 5000;
    const tabA = D.store(key, 'g:me');
    const tabB = D.store(key, 'g:me');
    tabA.set('q', 'A');
    tabB.set('q', 'B');
    staleKey = key;
    tabA.flush();
    const writtenByA = store.get(key);
    tabB.flush();
    staleKey = null;
    const last = winListeners.storage.length;
    winListeners.storage[last - 2]({key, newValue: store.get(key)});
    winListeners.storage[last - 1]({key, newValue: writtenByA});
    runTimers();
    Date.now = realNow;
    return {a: tabA.values().q, b: tabB.values().q, stored: saved(key).fields.q.v};
  },
  async leaving_right_after_typing_into_refused_storage_warns_honestly() {
    const n = hello();
    broken = true;
    n.postMessage({type: 'draft-set', key: 'f:i:notes', value: 'typed'});
    const before = view();
    confirmAnswer = false;
    fromFrame({type: 'guest-open', path: '/p/s1/v/1'});
    broken = false;
    return {before, unkeptPrompt: prompts.slice(-1)[0] === D.PROMPTS.unkept, shown: view(), stayed: assigned.length};
  },
  async an_oversized_first_answer_still_counts_as_unsent() {
    const n = hello();
    n.postMessage({type: 'draft-set', key: 'f:i:notes', value: 'x'.repeat(32769)});
    const guarded = warned();
    confirmAnswer = false;
    fromFrame({type: 'guest-open', path: '/p/s1/v/1'});
    const unkeptPrompt = prompts.slice(-1)[0] === D.PROMPTS.unkept;
    const state = view().state;
    n.postMessage({type: 'respond-opened', ref: REF1});
    runTimers();
    return {guarded, unkeptPrompt, stayed: assigned.length, state, afterSend: warned()};
  },
  async sign_out_asks_when_another_page_of_this_reader_has_unsent_answers() {
    const older = 'agnes.draft.v1:s1:1::g:me';
    store.set(older, JSON.stringify({fields: {q: {v: 'old', rev: 1, at: 1, deleted: false}}, opened: {}, acked: {}}));
    hello();
    const form = {hasAttribute: a => a === 'data-guest-signout', getAttribute: () => 'g:me'};
    let prevented = false;
    confirmAnswer = false;
    rootListeners.submit.forEach(fn => fn({target: form, preventDefault: () => { prevented = true; }}));
    const asked = prompts.slice(-1)[0] === D.PROMPTS.signOut;
    const keptOlder = store.has(older);
    const reviewProceeds = D.confirmSignOut('g:me', null);
    const quietOther = D.confirmSignOut('g:other', null);
    confirmAnswer = true;
    let preventedAgain = false;
    rootListeners.submit.forEach(fn => fn({target: form, preventDefault: () => { preventedAgain = true; }}));
    return {prevented, asked, keptOlder, reviewProceeds, quietOther, preventedAgain, wiped: !store.has(older)};
  },
  async a_replacement_document_without_the_token_gets_nothing() {
    const n = hello();
    n.postMessage({type: 'draft-set', key: 'f:i:notes', value: 'mine'});
    runTimers();
    const before = portInbox.filter(m => m.type === 'draft-restore').length;
    fromFrame({type: 'guest-ready'});
    frameListeners.load();
    const replaced = [hello({load: undefined}), hello({load: ''}), hello({load: 'e'.repeat(32)})];
    fromFrame({type: 'draft-set', key: 'f:i:notes', value: 'forged'});
    runTimers();
    return {replaced, restored: portInbox.filter(m => m.type === 'draft-restore').length - before,
      stored: saved().fields['f:i:notes'].v};
  },
  async self_navigation_before_the_first_load_gets_nothing() {
    fromFrame({type: 'guest-ready'});
    frameListeners.load();
    const replaced = hello({load: undefined});
    fromFrame({type: 'draft-set', key: 'f:i:notes', value: 'forged'});
    runTimers();
    return {replaced, restores: portInbox.filter(m => m.type === 'draft-restore').length,
      configNonce: toFrame.filter(m => m.type === 'guest-config').some(m => 'nonce' in m), stored: saved().fields['f:i:notes'].v};
  },
  async the_leave_prompt_does_not_claim_unkept_answers_stay() {
    const n = hello();
    broken = true;
    n.postMessage({type: 'draft-set', key: 'f:i:notes', value: 'typed'});
    runTimers();
    const shown = view();
    confirmAnswer = false;
    fromFrame({type: 'guest-open', path: '/p/s1/v/1'});
    broken = false;
    return {shown, unkeptPrompt: prompts.slice(-1)[0] === D.PROMPTS.unkept, stayed: assigned.length};
  },
  async a_stale_tab_stops_after_sign_out_elsewhere() {
    const key = 'agnes.draft.v1:s1:4::g:me';
    const listening = D.store(key, 'g:me');
    listening.set('f', 'x');
    listening.flush();
    const missed = D.store('agnes.draft.v1:s1:3::g:me', 'g:me');
    missed.set('f', 'y');
    D.wipe('g:me');
    storageEvent('agnes.draft.signout.v1:g:me', store.get('agnes.draft.signout.v1:g:me'), true);
    const refused = listening.set('f', 'again');
    listening.flush();
    missed.flush();
    const other = D.store('agnes.draft.v1:s1:2::g:other', 'g:other');
    return {gone: listening.gone(), refused, missedGone: missed.gone(), chromeGone: !view().visible,
      keys: Array.from(store.keys()).sort(), otherAlive: !other.gone()};
  },
  async server_sync_merges_and_sends_only_unacked_on_leave() {
    await settle();
    const n = hello();
    const restored = portInbox.filter(m => m.type === 'draft-restore').map(m => m.fields);
    n.postMessage({type: 'draft-set', key: 'g', value: 'typed here'});
    runTimers();
    server.put = {acked: {g: 1}};
    intervals[0]();
    await settle();
    const sent = fetches.filter(f => f.method === 'PUT').map(f => f.body.fields);
    intervals[0]();
    await settle();
    n.postMessage({type: 'draft-set', key: 'k', value: 'short'});
    pagehide();
    n.postMessage({type: 'draft-set', key: 'h1', value: 'x'.repeat(30000)});
    n.postMessage({type: 'draft-set', key: 'h2', value: 'y'.repeat(30000)});
    pagehide();
    const puts = fetches.filter(f => f.method === 'PUT');
    const box = elsewhere['gr-elsewhere'];
    return {restored, sent, values: D.store('agnes.draft.v1:s1:2::g:me', 'g:me').values(),
      puts: puts.length, keepalive: puts.filter(f => f.keepalive).map(f => Object.keys(f.body.fields)),
      gets: fetches.filter(f => f.method === 'GET').map(f => f.url),
      readers: Array.from(new Set(fetches.map(f => f.reader))),
      elsewhere: {hidden: box.hidden, href: elsewhere['gr-elsewhere-open'].attrs.href}};
  },
  async server_sync_refused_401() { return refusedSync(401, null); },
  async server_sync_refused_sign_in_required() { return refusedSync(403, 'sign_in_required'); },
  async server_sync_refused_insufficient_level() { return refusedSync(403, 'insufficient_level'); },
  async server_sync_refused_reader_mismatch() { return refusedSync(409, 'reader_mismatch'); },
  async server_sync_refused_501() { return refusedSync(501, 'requires_postgres'); },
  async server_keepalive_refused_reader_mismatch() { return refusedKeepalive(409, 'reader_mismatch'); },
  async server_a_get_answered_after_a_confirmed_put_changes_nothing() {
    hello();
    runTimers();
    intervals[0]();
    await settle();
    const sent = fetches.filter(f => f.method === 'PUT').map(f => f.body.fields.q.v);
    server.held();
    await settle();
    runTimers();
    const kept = saved();
    return {sent, value: kept.fields.q.v, acked: kept.acked.q,
      late: portInbox.filter(m => m.type === 'draft-restore-late').length};
  },
  async server_a_late_server_removal_clears_the_restored_field() {
    hello();
    runTimers();
    const early = portInbox.filter(m => m.type === 'draft-restore').map(m => m.fields);
    server.held();
    await settle();
    return {early, late: portInbox.filter(m => m.type === 'draft-restore-late').map(m => m.fields)};
  },
  async server_keepalive_refused_401() { return refusedKeepalive(401, null); },
  async server_keepalive_refused_sign_in_required() { return refusedKeepalive(403, 'sign_in_required'); },
  async server_keepalive_refused_access_ended() { return refusedKeepalive(403, 'access_ended'); },
  async server_discarding_another_version_removes_it_here_and_on_the_server() {
    await settle();
    hello();
    const shown = elsewhere['gr-elsewhere'].hidden === false;
    elsewhere['gr-elsewhere-discard'].listeners.click();
    await settle();
    return {shown, deletes: fetches.filter(f => f.method === 'DELETE').map(f => f.url),
      hidden: elsewhere['gr-elsewhere'].hidden, keys: Array.from(store.keys()).sort()};
  },
  async server_a_late_get_keeps_what_was_typed_meanwhile() {
    const n = hello();
    runTimers();
    n.postMessage({type: 'draft-set', key: 'q', value: 'typed'});
    runTimers();
    server.row = {fields: {q: {v: 'old', rev: 3, at: 1, deleted: false}}};
    server.held();
    await settle();
    runTimers();
    const kept = saved().fields.q.v;
    intervals[0]();
    await settle();
    const put = fetches.filter(f => f.method === 'PUT').map(f => f.body.fields.q.v);
    return {kept, put, reloaded: D.store('agnes.draft.v1:s1:2::g:me', 'g:me').values().q,
      late: portInbox.filter(m => m.type === 'draft-restore-late').length};
  },
  async server_a_late_server_copy_is_restored_into_untouched_fields() {
    const n = hello();
    const waiting = portInbox.filter(m => m.type === 'draft-restore').length;
    runTimers();
    const early = portInbox.filter(m => m.type === 'draft-restore').map(m => m.fields);
    server.held();
    await settle();
    return {waiting, early, late: portInbox.filter(m => m.type === 'draft-restore-late').map(m => m.fields), bound: !!n};
  },
  async server_a_refused_draft_call_wipes_this_readers_answers() {
    await settle();
    const n = hello();
    n.postMessage({type: 'draft-set', key: 'f', value: 'typed'});
    runTimers();
    const before = Object.keys(saved().fields);
    server.status.PUT = 403;
    server.error.PUT = {error: 'access_ended'};
    intervals[0]();
    await settle();
    n.postMessage({type: 'draft-set', key: 'f', value: 'after'});
    runTimers();
    intervals[0]();
    await settle();
    return {before, keys: Array.from(store.keys()).sort(), warned: warned(),
      puts: fetches.filter(f => f.method === 'PUT').length};
  },
  async loading_the_server_copy_keeps_unsent_changes_and_takes_confirmed_ones() {
    const key = 'agnes.draft.v1:s1:21::g:me';
    store.set(key, JSON.stringify({fields: {
      a: {v: 'unsent', rev: 3, at: 1, deleted: false}, b: {v: 'confirmed', rev: 2, at: 1, deleted: false},
      c: {v: 'gone elsewhere', rev: 1, at: 1, deleted: false}, d: {v: 'same', rev: 4, at: 1, deleted: false},
      e: {v: 'never sent', rev: 1, at: 1, deleted: false}}, acked: {a: 2, b: 2, c: 1, d: 4}}));
    const tab = D.store(key, 'g:me');
    const incoming = {a: {v: 'server a', rev: 9, at: 2, deleted: false}, b: {v: 'server b', rev: 1, at: 2, deleted: false},
      d: {v: 'same', rev: 2, at: 2, deleted: false}, f: {v: 'only on the server', rev: 5, at: 2, deleted: false},
      g: {v: '', rev: 1, at: 2, deleted: false}};
    const first = tab.load(incoming);
    const values = tab.values();
    const unacked = Object.keys(tab.unacked()).sort();
    const again = tab.load(incoming);
    tab.set('b', 'edited after the load');
    return {first, again, values, unacked, afterEdit: Object.keys(tab.unacked()).sort()};
  },
  async loading_keeps_another_tabs_unsent_edit_unsent() {
    const key = 'agnes.draft.v1:s1:22::g:me';
    store.set(key, JSON.stringify({fields: {q: {v: 'old', rev: 1, at: 1, deleted: false}}, acked: {q: 1}}));
    const tabA = D.store(key, 'g:me');
    const since = tabA.since();
    store.set(key, JSON.stringify({fields: {q: {v: 'B unsent', rev: 2, at: 2, deleted: false}}, acked: {q: 1}}));
    const shown = tabA.load({q: {v: 'server', rev: 1, at: 3, deleted: false}}, since);
    tabA.flush();
    const tabC = D.store(key, 'g:me');
    return {shown, values: tabA.values(), unacked: Object.keys(tabA.unacked()), stored: Object.keys(tabC.unacked())};
  },
  async tabs_merge_keeps_the_confirmation_with_the_value_it_belongs_to() {
    const key = 'agnes.draft.v1:s1:23::g:me';
    store.set(key, JSON.stringify({fields: {q: {v: 'confirmed', rev: 2, at: 1, deleted: false}}, acked: {q: 2}}));
    const tabA = D.store(key, 'g:me');
    store.set(key, JSON.stringify({fields: {q: {v: 'unsent elsewhere', rev: 3, at: 2, deleted: false}}, acked: {}}));
    storageEvent(key, store.get(key));
    return {value: tabA.values().q, unacked: Object.keys(tabA.unacked())};
  },
  async an_answer_confirms_only_the_exact_value_that_was_sent() {
    const key = 'agnes.draft.v1:s1:25::g:me';
    const realNow = Date.now;
    Date.now = () => 7000;
    const tabA = D.store(key, 'g:me');
    const tabB = D.store(key, 'g:me');
    tabA.set('q', 'A');
    const sent = tabA.unacked();
    tabA.flush();
    tabB.set('q', 'Z');
    tabB.flush();
    storageEvent(key, store.get(key));
    tabA.ack({q: 1}, sent);
    Date.now = realNow;
    return {sent: sent.q.v, value: tabA.values().q, unacked: Object.keys(tabA.unacked())};
  },
  async server_a_keepalive_answer_confirms_what_it_sent() {
    await settle();
    const n = hello();
    n.postMessage({type: 'draft-set', key: 'k', value: 'short'});
    runTimers();
    server.put = {acked: {k: 1}};
    pagehide();
    await settle();
    runTimers();
    return {keepalive: fetches.filter(f => f.keepalive).length, acked: saved().acked.k};
  },
  async a_new_edit_and_clear_come_after_the_fields_last_edit_even_with_a_clock_behind() {
    const key = 'agnes.draft.v1:s1:26::g:me';
    store.set(key, JSON.stringify({fields: {q: {v: 'original', rev: 1, at: 5000, deleted: false}}, acked: {q: 1}}));
    const realNow = Date.now;
    Date.now = () => 4000;
    const tab = D.store(key, 'g:me');
    tab.set('q', 'later edit');
    const edited = tab.unacked().q;
    tab.clear('q');
    const cleared = tab.unacked().q;
    tab.flush();
    Date.now = realNow;
    const reloaded = D.store(key, 'g:me').unacked().q;
    return {edited, cleared, reloaded};
  },
  async an_edit_after_loading_the_same_text_from_a_faster_device_comes_after_its_time() {
    const key = 'agnes.draft.v1:s1:27::g:me';
    store.set(key, JSON.stringify({fields: {q: {v: 'same', rev: 1, at: 1000, deleted: false}}, acked: {q: 1}}));
    const realNow = Date.now;
    Date.now = () => 2000;
    const tab = D.store(key, 'g:me');
    const shown = tab.load({q: {v: 'same', rev: 3, at: 9000, deleted: false}}, tab.since());
    tab.set('q', 'slower device edit');
    const edited = tab.unacked().q;
    Date.now = realNow;
    return {shown, edited};
  },
  async loading_after_a_sign_out_marker_restores_nothing() {
    const key = 'agnes.draft.v1:s1:24::g:me';
    const tab = D.store(key, 'g:me');
    store.set('agnes.draft.signout.v1:g:me', String(Date.now() + 1000));
    const shown = tab.load({q: {v: 'private', rev: 1, at: 1, deleted: false}}, tab.since());
    return {shown, gone: tab.gone(), values: tab.values(), stored: store.has(key)};
  },
  async server_a_saved_answer_is_confirmed_by_its_receipt_and_an_edit_unsends_only_that_field() {
    await settle();
    const n = hello();
    n.postMessage({type: 'draft-set', key: 'a', value: 'one'});
    n.postMessage({type: 'draft-set', key: 'b', value: 'two'});
    runTimers();
    await sendAnswer(n, REF1);
    const waiting = {state: view().state, warned: warned(), pending: Object.keys(saved().pending), saved: savedRefs()};
    server.receipts[REF1] = {ref: REF1, version: 2, page: '', created_at: null};
    server.row = {fields: {}, sent: {a: D.hash('one'), b: D.hash('two')}};
    runTimers();
    await settle();
    runTimers();
    const confirmed = {state: view().state, warned: warned(), pending: Object.keys(saved().pending), saved: savedRefs(),
      done: Object.keys(saved().done)};
    n.postMessage({type: 'draft-set', key: 'a', value: 'one, edited'});
    runTimers();
    const edited = {state: view().state, warned: warned()};
    n.postMessage({type: 'draft-set', key: 'a', value: 'one'});
    runTimers();
    const back = {state: view().state, warned: warned()};
    return {waiting, confirmed, edited, back, readers: Array.from(new Set(receiptGets().map(f => f.reader))),
      urls: Array.from(new Set(receiptGets().map(f => f.url)))};
  },
  async server_a_receipt_leaves_a_later_oversized_edit_unsent() {
    await settle();
    const n = hello();
    n.postMessage({type: 'draft-set', key: 'a', value: 'one'});
    runTimers();
    await sendAnswer(n, REF1);
    n.postMessage({type: 'draft-set', key: 'a', value: 'x'.repeat(32769)});
    const before = chip();
    receiptFor(REF1, {a: D.hash('one')});
    runTimers(); await settle(); runTimers(); await settle();
    return {before, after: chip(), kept: saved().fields.a.v, saved: savedRefs()};
  },
  async server_an_oversized_field_sent_with_the_form_is_confirmed_by_its_hash() {
    await settle();
    const n = hello();
    const big = 'x'.repeat(40000);
    n.postMessage({type: 'draft-set', key: 'a', value: 'one'});
    n.postMessage({type: 'draft-skip', key: 'b', h: D.hash(big)});
    runTimers();
    await sendAnswer(n, REF1);
    const before = chip();
    receiptFor(REF1, {a: D.hash('one'), b: D.hash(big)});
    runTimers(); await settle(); runTimers(); await settle();
    return {before, after: chip()};
  },
  async server_a_network_failure_does_not_stop_receipt_checks() {
    await settle();
    const n = hello();
    n.postMessage({type: 'draft-set', key: 'a', value: 'one'});
    runTimers();
    server.offline = true;
    await sendAnswer(n, REF1);
    const failed = receiptGets().length;
    server.offline = false;
    receiptFor(REF1, {a: D.hash('one')});
    (winListeners.focus || []).forEach(fn => fn({}));
    runTimers(); await settle(); runTimers(); await settle();
    return {failed, after: chip(), saved: savedRefs()};
  },
  async server_a_ref_confirmed_in_another_tab_refreshes_what_was_sent() {
    await settle();
    const n = hello();
    n.postMessage({type: 'draft-set', key: 'a', value: 'one'});
    runTimers();
    await sendAnswer(n, REF1);
    const key = 'agnes.draft.v1:s1:2::g:me';
    const other = JSON.parse(store.get(key));
    other.pending = {};
    other.done = {[REF1]: Date.now()};
    delete other.sent;
    store.set(key, JSON.stringify(other));
    server.row = {fields: {}, sent: {a: D.hash('one')}};
    const reads = rowReads();
    storageEvent(key, store.get(key));
    await settle(); runTimers(); await settle();
    return {after: chip(), pending: Object.keys(saved().pending), refreshed: rowReads() - reads};
  },
  async server_a_late_first_read_does_not_undo_a_confirmed_answer() {
    const late = server.held;
    server.hold = false;
    await settle();
    const n = hello();
    n.postMessage({type: 'draft-set', key: 'a', value: 'one'});
    runTimers();
    receiptFor(REF1, {a: D.hash('one')});
    await sendAnswer(n, REF1);
    runTimers(); await settle();
    const confirmed = chip();
    server.row = {fields: {}, sent: {}};
    late();
    await settle(); runTimers(); await settle();
    return {before: confirmed, after: chip()};
  },
  async server_an_answer_saved_from_a_window_left_open_is_still_confirmed() {
    await settle();
    const n = hello();
    n.postMessage({type: 'draft-set', key: 'a', value: 'one'});
    runTimers();
    receiptFor(REF1, {a: D.hash('one')});
    await sendAnswer(n, REF1);
    runTimers(); await settle();
    n.postMessage({type: 'draft-set', key: 'a', value: 'two'});
    runTimers();
    await sendAnswer(n, REF2);
    n.postMessage({type: 'draft-set', key: 'a', value: 'one'});
    runTimers();
    const back = {...chip(), pending: Object.keys(saved().pending)};
    receiptFor(REF2, {a: D.hash('two')});
    (winListeners.focus || []).forEach(fn => fn({}));
    runTimers(); await settle(); runTimers(); await settle(); runTimers(); await settle();
    return {back, after: chip(), pending: Object.keys(saved().pending), saved: savedRefs()};
  },
  async server_focus_reads_again_what_another_tab_sent() {
    await settle();
    const n = hello();
    n.postMessage({type: 'draft-set', key: 'a', value: 'one'});
    runTimers();
    const before = chip();
    server.row = {fields: {}, sent: {a: D.hash('one')}};
    (winListeners.focus || []).forEach(fn => fn({}));
    await settle(); runTimers(); await settle();
    return {before, after: chip()};
  },
  async server_answers_all_sent_read_as_sent_whatever_other_windows_are_open() {
    await settle();
    const n = hello();
    n.postMessage({type: 'draft-set', key: 'a', value: 'one'});
    runTimers();
    await sendAnswer(n, REF1);
    await sendAnswer(n, REF2);
    const waiting = chip();
    receiptFor(REF2, {a: D.hash('one')});
    runTimers(); await settle(); runTimers(); await settle();
    return {waiting, after: chip(), pending: Object.keys(saved().pending), done: Object.keys(saved().done).sort(),
      saved: savedRefs()};
  },
  async server_many_open_answers_are_looked_up_no_faster_than_one_every_two_seconds() {
    await settle();
    const n = hello();
    n.postMessage({type: 'draft-set', key: 'a', value: 'one'});
    runTimers();
    for (const c of '12345') { n.postMessage({type: 'respond-opened', ref: c.repeat(32)}); }
    const mark = delays.length;
    const before = receiptGets().length;
    runTimers(); await settle();
    return {lookups: receiptGets().length - before, next: delays.slice(mark).filter(ms => ms >= 2000)};
  },
  async server_sign_out_asks_only_for_stored_answers_not_sent() {
    await settle();
    const n = hello();
    n.postMessage({type: 'draft-set', key: 'a', value: 'one'});
    runTimers();
    receiptFor(REF1, {a: D.hash('one')});
    await sendAnswer(n, REF1);
    runTimers(); await settle(); runTimers();
    const asked = prompts.length;
    const sentProceeds = D.confirmSignOut('g:me', null);
    const quiet = prompts.length === asked;
    n.postMessage({type: 'draft-set', key: 'a', value: 'two'});
    runTimers();
    D.confirmSignOut('g:me', null);
    return {here: chip(), sentProceeds, quiet, askedAfterEdit: prompts.length === asked + 1 &&
      prompts[prompts.length - 1] === D.PROMPTS.signOut};
  },
  async server_answers_sent_on_another_device_read_as_sent() {
    server.row.sent = {a: D.hash('one'), b: D.hash('two')};
    hello();
    await settle();
    runTimers();
    return {state: view().state, warned: warned(), hash: D.hash('héllo ✓ 😀')};
  },
  async server_a_late_receipt_after_sign_out_is_ignored() {
    await settle();
    const n = hello();
    n.postMessage({type: 'draft-set', key: 'a', value: 'one'});
    runTimers();
    await sendAnswer(n, REF1);
    const before = Object.keys(saved().pending);
    server.receipts[REF1] = {ref: REF1, version: 2, page: '', created_at: null};
    server.row = {fields: {}, sent: {a: D.hash('one')}};
    const gets = receiptGets().length;
    runTimers();
    const form = {hasAttribute: a => a === 'data-guest-signout', getAttribute: () => 'g:me'};
    rootListeners.submit.forEach(fn => fn({target: form, preventDefault: () => {}}));
    await settle();
    (winListeners.focus || []).forEach(fn => fn({}));
    runTimers();
    await settle();
    return {before, keys: Array.from(store.keys()).sort(), saved: savedRefs(), inFlight: receiptGets().length - gets,
      rowReads: fetches.filter(f => f.method === 'GET' && f.url.indexOf('?') !== -1).length};
  },
  async server_a_pending_ref_is_polled_for_ten_minutes_then_only_on_focus() {
    await settle();
    const realNow = Date.now;
    let now = 1000000;
    Date.now = () => now;
    const n = hello();
    n.postMessage({type: 'draft-set', key: 'a', value: 'one'});
    runTimers();
    await sendAnswer(n, REF1);
    const first = receiptGets().length;
    runTimers();
    await settle();
    const polled = receiptGets().length;
    now += 11 * 60 * 1000;
    runTimers();
    await settle();
    const lastPoll = receiptGets().length;
    runTimers();
    await settle();
    const quiet = receiptGets().length;
    (winListeners.focus || []).forEach(fn => fn({}));
    runTimers();
    await settle();
    Date.now = realNow;
    return {first, polled, lastPoll, quiet, onFocus: receiptGets().length, state: view().state};
  },
  async pending_refs_survive_a_reload_stay_bounded_and_a_confirmed_one_stays_confirmed_in_every_tab() {
    const key = 'agnes.draft.v1:s1:30::g:me';
    const realNow = Date.now;
    let now = 1000;
    Date.now = () => now;
    const tabA = D.store(key, 'g:me');
    const refs = [];
    for (let i = 1; i <= 7; i++) { now += 1; refs.push(String(i).repeat(32)); tabA.pend(refs[refs.length - 1]); }
    tabA.flush();
    const tabB = D.store(key, 'g:me');
    const reloaded = tabB.pending().map(item => item.ref).sort();
    now += 1;
    tabA.settle(refs[6]);
    tabA.flush();
    storageEvent(key, store.get(key));
    tabB.set('q', 'typed');
    tabB.flush();
    Date.now = realNow;
    return {reloaded, kept: refs.slice(2), afterSettle: tabB.pending().map(item => item.ref).sort(),
      stored: Object.keys(saved(key).pending).sort(), again: tabA.pend(refs[6])};
  },
  async tabs_whose_reads_straddle_a_save_both_read_as_sent_after_their_next_read() {
    const key = 'agnes.draft.v1:s1:32::g:me';
    const tabA = D.store(key, 'g:me');
    tabA.set('a', 'one');
    tabA.flush();
    const tabB = D.store(key, 'g:me');
    const sent = {a: D.hash('one')};
    tabA.known({}, 1, false);
    tabB.known(sent, 1, false);
    tabA.flush();
    tabB.flush();
    storageEvent(key, store.get(key));
    const straddled = {a: tabA.unsent(), b: tabB.unsent()};
    const reread = tabA.known(sent, 2, false);
    const stale = tabA.known({}, 1, false);
    tabA.set('b', 'two');
    tabA.flush();
    storageEvent(key, store.get(key));
    tabA.clear('b');
    tabB.clear('b');
    return {straddled, reread, stale, after: {a: tabA.unsent(), b: tabB.unsent()}, stored: saved(key).sent};
  },
  async tabs_order_edits_by_time_before_revision_like_the_server() {
    const key = 'agnes.draft.v1:s1:31::g:me';
    store.set(key, JSON.stringify({fields: {q: {v: 'many revisions earlier', rev: 9, at: 1000, deleted: false}}}));
    const tab = D.store(key, 'g:me');
    store.set(key, JSON.stringify({fields: {q: {v: 'one revision later', rev: 1, at: 2000, deleted: false}}}));
    storageEvent(key, store.get(key));
    return {value: tab.values().q};
  },
  async leaving_warns_only_while_text_is_unsent_and_sign_out_wipes_this_reader() {
    const n = hello();
    const idle = warned();
    n.postMessage({type: 'draft-set', key: 'f:i:notes', value: 'typed'});
    const typing = warned();
    runTimers();
    const shown = view();
    confirmAnswer = false;
    fromFrame({type: 'guest-open', path: '/p/s1/v/1'});
    const keptPrompt = prompts.slice(-1)[0] === D.PROMPTS.kept;
    const stayed = assigned.length;
    n.postMessage({type: 'respond-opened'});
    const unnamed = warned();
    n.postMessage({type: 'respond-opened', ref: REF1});
    const handed = warned();
    n.postMessage({type: 'draft-set', key: 'f:i:notes', value: 'typed more'});
    runTimers();
    const form = {hasAttribute: a => a === 'data-guest-signout', getAttribute: () => 'g:me'};
    let prevented = false;
    confirmAnswer = true;
    rootListeners.submit.forEach(fn => fn({target: form, preventDefault: () => { prevented = true; }}));
    runTimers();
    return {idle, typing, shown, keptPrompt, stayed, unnamed, handed, prevented, keys: Array.from(store.keys())};
  },
};
scenarios[SCENARIO]().then(r => console.log(JSON.stringify(r)), e => { console.error(e); process.exit(1); });
"""


def _run_sources(harness: str, sources: list[Path], scenario: str):
    node = shutil.which("node")
    if not node:
        pytest.skip("Node is needed to execute the helper scripts")
    source = "\n".join(path.read_text() for path in sources)
    script = harness.replace("__SOURCE__", json.dumps(source)).replace("__SCENARIO__", json.dumps(scenario))
    run = subprocess.run([node, "-"], input=script, capture_output=True, text=True, timeout=20, check=False)
    assert run.returncode == 0, run.stderr
    return json.loads(run.stdout.strip().splitlines()[-1])


def _draft_helper(scenario: str):
    return _run(_DRAFT_HARNESS, STATIC / "agnes-artifact.js", scenario)


def _chrome(scenario: str):
    return _run_sources(_CHROME_HARNESS, [STATIC / "guest-drafts.js", STATIC / "guest-reader.js"], scenario)


def test_drafts_serialize_each_kind_of_field_and_skip_secret_ones():
    result = _draft_helper("serializes_each_kind")
    assert result["hello"] == {"type": "draft-hello", "load": "c" * 32, "share": "sh1", "version": "3", "page": ""}
    assert result["doc"] is True
    assert result["sameDoc"] is True
    assert result["sets"] == {
        "f:n:q#0": "a",
        "f:n:q#1": "b",
        "f:i:notes": "line",
        "f:n:agree#0": "true",
        "f:n:color": "=blue",
        "f:n:tags#0": '["x","z"]',
        "f:p:body:0/div:0": "<b>hi</b>",
        "f:a:email": "me@example.org",
    }


def test_a_restore_fills_only_untouched_fields_once_as_text_and_sends_nothing_back():
    result = _draft_helper("restores_once_into_untouched_fields_without_echo")
    assert result["q0"] == "mine"
    assert result["q1"] == "kept"
    assert (result["red"], result["blue"]) == (True, False)
    assert result["tags"] == [False, True, False]
    assert result["agree"] is True
    assert result["notes"] == "note"
    assert result["editorText"] == "<img src=x onerror=alert(1)>"
    assert result["editorHtml"] is True
    assert result["editorChanged"] == 1
    assert result["score"] == "7"
    assert result["echoed"] == 0
    assert result["authorSaw"] is True


def test_the_document_binds_only_its_parents_first_port_and_replays_over_it():
    result = _draft_helper("binds_only_a_port_its_parent_sends")
    assert result["unbound"] == 0
    assert result["afterRefused"] == ""
    assert result["q0"] == "current"
    assert result["replayed"] == {"f:i:notes": "typed"}
    assert result["otherPorts"] == 0
    assert result["windowDrafts"] == 0
    assert result["hellos"] == ["c" * 32, "c" * 32]
    assert result["code"] == "invalid_value"


@pytest.mark.parametrize(
    ("scenario", "expected"),
    [
        ("no_load_token_no_drafts", {"posted": 0}),
        ("radios_group_per_form", {"f:n:pick@0": "=y", "f:n:pick@1": "=x"}),
        ("an_empty_valued_radio_is_not_no_selection", {"stored": "=", "quiet": True, "loud": False}),
        ("fields_inside_a_shadow_root_are_not_captured", {"f:n:outside#0": "y"}),
    ],
    ids=["no_load_token", "radios_per_form", "empty_valued_radio", "shadow_root"],
)
def test_the_document_keeps_answers_by_field_rules(scenario, expected):
    assert _draft_helper(scenario) == expected


def test_the_document_counts_value_limits_in_utf8_bytes():
    result = _draft_helper("limits_count_utf8_bytes")
    assert result["skipped"] == ["f:i:notes"]
    assert result["kept"] == 10000
    assert result["code"] == "too_large"


def test_a_restored_field_the_document_re_renders_is_filled_in_its_new_element():
    result = _draft_helper("a_field_the_document_re_renders_is_restored_into_its_new_element")
    assert result["country"] == "cz"
    assert result["replaced"] is True
    assert result["city"] == "prague"
    assert result["echoed"] == 0


def test_a_restore_the_author_transforms_fires_its_events_once():
    assert _draft_helper("an_author_transformed_restore_is_written_once") == {
        "inputs": 1,
        "changes": 1,
        "value": "HI (checked)",
    }


def test_a_select_whose_options_arrive_later_is_restored_once_they_do():
    result = _draft_helper("a_select_whose_options_arrive_later_is_restored")
    assert result["early"] == ""
    assert result["city"] == "prague"
    assert result["echoed"] == 0


def _sha(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()[:32]


def test_hashes_too_long_for_the_window_refuse_the_answer_and_open_nothing():
    result = _draft_helper("hashes_too_long_for_the_window_refuse_the_answer_and_open_nothing")
    assert result == {"outcome": {"code": "too_large"}, "opens": 0, "opened": 0}


def test_each_respond_call_makes_its_own_ref_and_a_bridged_submit_sends_the_hashes_of_its_form():
    result = _draft_helper("each_respond_carries_its_own_ref_and_a_bridged_submit_the_hashes_of_its_form")
    unbound, direct, submitted = result["payloads"]
    assert result["unbound"] == {"opened": True} and "ref" not in unbound
    refs = [direct["ref"], submitted["ref"]]
    assert all(re.fullmatch(r"[0-9a-f]{32}", ref) for ref in refs) and refs[0] != refs[1]
    assert result["direct"] == {"opened": True, "ref": refs[0]}
    assert result["opened"] == refs and result["windowOpened"] == 0
    assert "fields" not in direct
    assert submitted["fields"] == {"f:n:q#0": _sha("héllo ✓ 😀")}
    assert (submitted["version"], submitted["page"]) == (3, "")
    assert result["saved"] == {"ref": refs[1]}


def test_the_chrome_binds_a_load_only_to_its_own_token_and_document_over_a_port():
    result = _chrome("a_message_of_another_window_or_document_is_ignored")
    assert result["refused"] == [None, None, None, None]
    assert result["rebound"] is True
    assert {key: entry["v"] for key, entry in result["fields"].items()} == {
        "f:n:q#0": "current",
        "f:n:q#1": "after events",
    }
    assert result["restores"] == [{}, {"f:n:q#0": "current", "f:n:q#1": "after events"}]
    assert result["windowDrafts"] == 0


def test_repeated_hellos_of_one_document_keep_one_channel_and_a_reload_rebinds():
    result = _chrome("duplicate_hellos_of_one_document_keep_one_channel")
    assert result["repeated"] is None
    assert result["badDoc"] is None
    assert result["afterFirst"] == {"stored": "one", "pending": ["e" * 32]}
    assert result["reloaded"] is True
    assert result["stored"] == "two"
    assert result["binds"] == ["1" * 32, "2" * 32]


def test_a_replacement_document_after_binding_gets_no_state_and_cannot_write():
    result = _chrome("a_replacement_after_binding_gets_no_state_and_cannot_write")
    assert result["windowDrafts"] == 0
    assert result["portStates"] == ["kept", "unconfirmed"]
    assert result["stored"] == {"f:i:notes": "from tab two"}
    assert result["unsent"] == 1
    assert result["pending"] == ["f" * 32]


def test_a_load_event_before_the_ready_message_still_restores_and_saves():
    result = _chrome("load_before_ready_still_restores_and_saves")
    assert result["bound"] is True
    assert result["restored"] == [{"f:i:notes": "kept"}]
    assert result["stored"] == ["f:i:notes", "f:i:other"]


def test_the_chrome_keeps_the_field_count_value_and_key_limits_and_says_so():
    result = _chrome("limits_are_kept_by_the_chrome_and_shown")
    assert result["empty"] == {"state": "", "visible": False}
    assert result["pending"] == {"state": "", "visible": False}
    assert result["kept"] == {"state": "kept", "visible": True}
    assert result["shown"] == {"state": "full", "visible": True}
    assert result["count"] == 200
    assert result["k0"] == "v"
    assert result["has200"] is False
    assert result["states"] == ["kept", "full"]


def test_bytes_a_quota_error_and_a_refused_key_reach_the_status():
    result = _chrome("bytes_quota_and_a_refused_key_reach_the_status")
    assert result["euro"] == ["full", "kept"]
    assert result["refused"] == "refused"
    assert result["quota"] == "quota"
    assert result["recovered"] == "kept"


def test_the_stored_record_prunes_metadata_and_tombstones():
    result = _chrome("the_record_stays_bounded")
    assert result["opened"] is True
    assert result["acked"] == 0
    assert result["pending"] == [c * 32 for c in "5678a"]
    assert result["done"] == 0
    assert result["tombs"] == 200
    assert result["oldestKept"] is False
    assert result["size"] < 20000


def test_two_tabs_merge_per_field_and_respect_tombstones():
    result = _chrome("two_tabs_keep_both_answers_and_tombstones")
    assert result["afterB"] == ["f1", "f2"]
    assert result["seenByA"] == {"f1": "a", "f2": "b"}
    assert result["refreshed"] is True
    assert result["final"] == {"f2": "b2"}
    assert result["stored"] is True


def test_tabs_that_read_before_either_wrote_converge_on_both_answers():
    result = _chrome("concurrent_tabs_converge_after_their_storage_events")
    assert result["lost"] == ["a"]
    assert result["final"] == ["a", "b"]


def test_storage_the_browser_refuses_never_reads_as_kept():
    result = _chrome("unavailable_storage_never_reads_as_kept")
    assert result == {"idle": "", "typed": "blocked", "flushed": "blocked", "thrown": "blocked"}


def test_equal_revisions_and_times_converge_on_one_value_in_every_tab():
    assert _chrome("equal_revisions_converge_on_one_value") == {"a": "B", "b": "B", "stored": "B"}


def test_leaving_right_after_typing_flushes_first_and_never_promises_unkept_answers():
    result = _chrome("leaving_right_after_typing_into_refused_storage_warns_honestly")
    assert result["before"] == {"state": "", "visible": False}
    assert result["unkeptPrompt"] is True
    assert result["shown"] == {"state": "blocked", "visible": True}
    assert result["stayed"] == 0


def test_an_answer_refused_on_its_first_paste_still_guards_leaving():
    result = _chrome("an_oversized_first_answer_still_counts_as_unsent")
    assert result == {"guarded": 1, "unkeptPrompt": True, "stayed": 0, "state": "full", "afterSend": 1}


def test_sign_out_asks_first_when_any_stored_page_of_the_reader_is_unsent():
    result = _chrome("sign_out_asks_when_another_page_of_this_reader_has_unsent_answers")
    assert result["prevented"] is True
    assert result["asked"] is True
    assert result["keptOlder"] is True
    assert result["reviewProceeds"] is False
    assert result["quietOther"] is True
    assert result["preventedAgain"] is False
    assert result["wiped"] is True


def test_a_replacement_document_without_the_load_token_gets_no_answers():
    result = _chrome("a_replacement_document_without_the_token_gets_nothing")
    assert result == {"replaced": [None, None, None], "restored": 0, "stored": "mine"}


def test_a_document_that_navigates_itself_before_its_first_load_gets_nothing():
    result = _chrome("self_navigation_before_the_first_load_gets_nothing")
    assert result == {"replaced": None, "restores": 0, "configNonce": False, "stored": "kept"}


def test_the_leave_prompt_does_not_claim_answers_stay_when_they_were_not_kept():
    result = _chrome("the_leave_prompt_does_not_claim_unkept_answers_stay")
    assert result["shown"] == {"state": "blocked", "visible": True}
    assert result["unkeptPrompt"] is True
    assert result["stayed"] == 0


def test_a_stale_tab_drops_its_answers_after_a_sign_out_in_another_tab():
    result = _chrome("a_stale_tab_stops_after_sign_out_elsewhere")
    assert result["gone"] is True
    assert result["refused"] == "refused"
    assert result["missedGone"] is True
    assert result["chromeGone"] is True
    assert result["keys"] == ["agnes.draft.signout.v1:g:me", "agnes.draft.v1:s1:2::g:other"]
    assert result["otherAlive"] is True


def test_the_leave_warning_follows_unsent_text_and_sign_out_wipes_only_this_reader():
    result = _chrome("leaving_warns_only_while_text_is_unsent_and_sign_out_wipes_this_reader")
    assert result["idle"] == 0
    assert result["typing"] == 1
    assert result["shown"] == {"state": "kept", "visible": True}
    assert result["keptPrompt"] is True
    assert result["stayed"] == 0
    assert result["unnamed"] == 1
    assert result["handed"] == 1
    assert result["prevented"] is False
    assert result["keys"] == ["agnes.draft.v1:s1:2::g:other", "agnes.draft.signout.v1:g:me"]


def test_the_chrome_keeps_answers_for_the_account_and_sends_only_small_unsent_ones_on_leave():
    result = _chrome("server_sync_merges_and_sends_only_unacked_on_leave")
    assert result["restored"] == [{"f": "from another device"}]
    assert result["sent"] == [
        {"g": {"v": "typed here", "rev": 1, "at": result["sent"][0]["g"]["at"], "deleted": False}}
    ]
    assert result["values"] == {
        "f": "from another device",
        "g": "typed here",
        "k": "short",
        "h1": "x" * 30000,
        "h2": "y" * 30000,
    }
    assert result["puts"] == 2
    assert result["keepalive"] == [["k"]]
    assert result["gets"] == ["/p/s1/drafts/2?page=", "/p/s1/drafts"]
    assert result["readers"] == ["g:me"]
    assert result["elsewhere"] == {
        "hidden": False,
        "href": "/p/s1/v/1",
    }


def test_a_refused_draft_call_wipes_this_readers_answers_from_the_browser():
    result = _chrome("server_a_refused_draft_call_wipes_this_readers_answers")
    assert result["before"] == ["f"]
    assert result["keys"] == ["agnes.draft.signout.v1:g:me", "agnes.draft.v1:s1:2::g:other"]
    assert result["warned"] == 0
    assert result["puts"] == 1


@pytest.mark.parametrize(
    "scenario",
    [
        "server_sync_refused_401",
        "server_sync_refused_sign_in_required",
        "server_sync_refused_insufficient_level",
        "server_sync_refused_reader_mismatch",
        "server_sync_refused_501",
    ],
)
def test_an_expired_session_or_a_refusal_that_does_not_end_access_keeps_the_answers_and_stops_syncing(scenario):
    result = _chrome(scenario)
    assert "agnes.draft.v1:s1:2::g:me" in result["keys"] and "agnes.draft.v1:s9:1::g:me" in result["keys"]
    assert "agnes.draft.signout.v1:g:me" not in result["keys"]
    assert result["value"] == "more"
    assert result["puts"] == 1


@pytest.mark.parametrize(
    ("scenario", "wiped"),
    [
        ("server_keepalive_refused_401", False),
        ("server_keepalive_refused_sign_in_required", False),
        ("server_keepalive_refused_reader_mismatch", False),
        ("server_keepalive_refused_access_ended", True),
    ],
)
def test_a_refused_keepalive_goes_through_the_same_refusal_handling(scenario, wiped):
    result = _chrome(scenario)
    assert result["keepalive"] == 1
    assert result["puts"] == 1
    assert result["pageshow"] == 1
    if wiped:
        assert result["keys"] == ["agnes.draft.signout.v1:g:me", "agnes.draft.v1:s1:2::g:other"]
    else:
        assert "agnes.draft.v1:s1:2::g:me" in result["keys"]
        assert "agnes.draft.signout.v1:g:me" not in result["keys"]


def test_loading_the_server_copy_keeps_unsent_changes_takes_confirmed_ones_and_drops_removed_ones():
    result = _chrome("loading_the_server_copy_keeps_unsent_changes_and_takes_confirmed_ones")
    assert result["first"] == {"b": "server b", "c": "", "f": "only on the server", "g": ""}
    assert result["again"] is None
    assert result["values"] == {
        "a": "unsent",
        "b": "server b",
        "d": "same",
        "e": "never sent",
        "f": "only on the server",
        "g": "",
    }
    assert result["unacked"] == ["a", "e"]
    assert result["afterEdit"] == ["a", "b", "e"]


def test_loading_the_server_copy_never_confirms_another_tabs_unsent_edit():
    result = _chrome("loading_keeps_another_tabs_unsent_edit_unsent")
    assert result["shown"] is None
    assert result["values"] == {"q": "B unsent"}
    assert result["unacked"] == ["q"]
    assert result["stored"] == ["q"]


@pytest.mark.parametrize(
    ("scenario", "expected"),
    [
        (
            "tabs_merge_keeps_the_confirmation_with_the_value_it_belongs_to",
            {"value": "unsent elsewhere", "unacked": ["q"]},
        ),
        (
            "server_many_open_answers_are_looked_up_no_faster_than_one_every_two_seconds",
            {"lookups": 5, "next": [10000]},
        ),
    ],
    ids=["tabs_merge_keeps_a_confirmation_with_its_value", "many_open_answers_are_looked_up_one_every_two_seconds"],
)
def test_a_chrome_scenario_ends_as_expected(scenario, expected):
    assert _chrome(scenario) == expected


def test_an_answer_confirms_only_the_exact_value_that_was_sent():
    result = _chrome("an_answer_confirms_only_the_exact_value_that_was_sent")
    assert result == {"sent": "A", "value": "Z", "unacked": ["q"]}


def test_a_keepalive_answer_confirms_what_it_sent():
    result = _chrome("server_a_keepalive_answer_confirms_what_it_sent")
    assert result == {"keepalive": 1, "acked": 1}


def test_a_new_edit_and_clear_come_after_the_fields_last_edit_even_with_a_clock_behind():
    result = _chrome("a_new_edit_and_clear_come_after_the_fields_last_edit_even_with_a_clock_behind")
    assert result["edited"]["v"] == "later edit" and result["edited"]["at"] > 5000
    assert result["cleared"]["deleted"] is True and result["cleared"]["at"] > result["edited"]["at"]
    assert result["reloaded"] == result["cleared"]


def test_an_edit_after_loading_the_same_text_from_a_faster_device_comes_after_its_time():
    result = _chrome("an_edit_after_loading_the_same_text_from_a_faster_device_comes_after_its_time")
    assert result["shown"] is None
    assert result["edited"]["v"] == "slower device edit" and result["edited"]["at"] > 9000


def test_loading_the_server_copy_after_a_sign_out_restores_nothing():
    result = _chrome("loading_after_a_sign_out_marker_restores_nothing")
    assert result == {"shown": None, "gone": True, "values": {}, "stored": False}


def test_a_server_copy_answered_after_a_confirmed_put_changes_nothing():
    result = _chrome("server_a_get_answered_after_a_confirmed_put_changes_nothing")
    assert result == {"sent": ["new"], "value": "new", "acked": 2, "late": 0}


def test_a_late_server_removal_clears_the_field_restored_from_this_device():
    result = _chrome("server_a_late_server_removal_clears_the_restored_field")
    assert result["early"] == [{"q": "old"}]
    assert result["late"] == [{"q": ""}]


def test_discarding_unsent_answers_of_another_version_removes_them_here_and_on_the_server():
    result = _chrome("server_discarding_another_version_removes_it_here_and_on_the_server")
    assert result["shown"] is True
    assert result["deletes"] == ["/p/s1/drafts/1?page="]
    assert result["hidden"] is True
    assert "agnes.draft.v1:s1:1::g:me" not in result["keys"]


def test_a_late_server_copy_never_replaces_what_was_typed_meanwhile():
    result = _chrome("server_a_late_get_keeps_what_was_typed_meanwhile")
    assert result["kept"] == "typed"
    assert result["put"] == ["typed"]
    assert result["reloaded"] == "typed"
    assert result["late"] == 0


def test_a_late_server_copy_is_restored_again_after_the_wait():
    result = _chrome("server_a_late_server_copy_is_restored_into_untouched_fields")
    assert result["bound"] is True and result["waiting"] == 0
    assert result["early"] == [{}]
    assert result["late"] == [{"f": "late"}]


def test_each_late_restore_fills_only_untouched_fields():
    result = _draft_helper("a_late_restore_fills_only_untouched_fields_each_time")
    assert (result["q0"], result["q1"], result["first"]) == ("server", "typed", "server note")
    assert result["notes"] == "again"


def test_a_late_removal_clears_a_multi_select_and_a_checkbox():
    result = _draft_helper("a_late_removal_clears_a_multi_select_and_a_checkbox")
    assert result["restored"] == {"tags": [True, False, False], "agree": True}
    assert result["tags"] == [False, False, False]
    assert result["agree"] is False


def test_seven_late_restores_in_a_row_all_land_in_an_untouched_field():
    result = _draft_helper("every_late_restore_lands_in_an_untouched_field")
    assert result["seen"] == [f"v{i}" for i in range(1, 8)]


def test_a_late_restore_clears_an_untouched_field_the_server_removed():
    result = _draft_helper("a_late_restore_clears_an_untouched_field_the_server_removed")
    assert result == {"restored": "old", "notes": ""}


def test_a_saved_answer_reads_as_sent_only_once_its_receipt_arrives_and_an_edit_unsends_that_field():
    result = _chrome("server_a_saved_answer_is_confirmed_by_its_receipt_and_an_edit_unsends_only_that_field")
    assert result["waiting"] == {"state": "unconfirmed", "warned": 1, "pending": ["e" * 32], "saved": []}
    assert result["confirmed"] == {
        "state": "sent",
        "warned": 0,
        "pending": [],
        "saved": ["e" * 32],
        "done": ["e" * 32],
    }
    assert result["edited"] == {"state": "kept", "warned": 1}
    assert result["back"] == {"state": "sent", "warned": 0}
    assert result["readers"] == ["g:me"]
    assert result["urls"] == ["/p/s1/receipts/" + "e" * 32]


def test_answers_sent_on_another_device_read_as_sent_and_hash_like_the_server():
    result = _chrome("server_answers_sent_on_another_device_read_as_sent")
    assert result == {"state": "sent", "warned": 0, "hash": _sha("héllo ✓ 😀")}


def test_a_receipt_answered_after_sign_out_changes_nothing_and_no_ref_is_kept():
    result = _chrome("server_a_late_receipt_after_sign_out_is_ignored")
    assert result["before"] == ["e" * 32]
    assert result["keys"] == ["agnes.draft.signout.v1:g:me", "agnes.draft.v1:s1:2::g:other"]
    assert result["saved"] == []
    assert result["inFlight"] == 1
    assert result["rowReads"] == 1


def test_a_pending_answer_is_checked_for_ten_minutes_then_only_when_the_tab_gets_focus():
    result = _chrome("server_a_pending_ref_is_polled_for_ten_minutes_then_only_on_focus")
    assert (result["first"], result["polled"], result["lastPoll"], result["quiet"]) == (1, 2, 2, 2)
    assert result["onFocus"] == 3
    assert result["state"] == "unconfirmed"


def test_a_receipt_does_not_clear_the_warning_of_a_later_edit_that_could_not_be_kept():
    result = _chrome("server_a_receipt_leaves_a_later_oversized_edit_unsent")
    assert result["before"] == {"state": "full", "warned": 1}
    assert result["after"] == {"state": "full", "warned": 1}
    assert result["kept"] == "one" and result["saved"] == ["e" * 32]


def test_an_oversized_field_sent_with_the_form_reads_as_sent_once_its_hash_is_in_the_receipt():
    assert _draft_helper("an_oversized_field_is_skipped_with_the_hash_of_its_value") == [
        {"key": "f:i:notes", "h": _sha("x" * 40000)}
    ]
    result = _chrome("server_an_oversized_field_sent_with_the_form_is_confirmed_by_its_hash")
    assert result["before"] == {"state": "full", "warned": 1}
    assert result["after"] == {"state": "sent", "warned": 0}


def test_receipt_checks_go_on_after_a_network_failure():
    result = _chrome("server_a_network_failure_does_not_stop_receipt_checks")
    assert result["failed"] == 1
    assert result["after"] == {"state": "sent", "warned": 0}
    assert result["saved"] == ["e" * 32]


def test_a_ref_confirmed_in_another_tab_reads_what_was_sent_from_the_server():
    result = _chrome("server_a_ref_confirmed_in_another_tab_refreshes_what_was_sent")
    assert result == {"after": {"state": "sent", "warned": 0}, "pending": [], "refreshed": 1}


@pytest.mark.parametrize(
    ("scenario", "before"),
    [
        ("server_a_late_first_read_does_not_undo_a_confirmed_answer", {"state": "sent", "warned": 0}),
        ("server_focus_reads_again_what_another_tab_sent", {"state": "kept", "warned": 1}),
    ],
    ids=["a_late_first_read_does_not_undo_a_confirmed_answer", "focus_reads_again_what_another_tab_sent"],
)
def test_the_tab_reads_what_was_sent_in_the_order_it_asked(scenario, before):
    result = _chrome(scenario)
    assert result["before"] == before
    assert result["after"] == {"state": "sent", "warned": 0}


def test_answers_all_sent_read_as_sent_while_another_window_is_still_open():
    result = _chrome("server_answers_all_sent_read_as_sent_whatever_other_windows_are_open")
    assert result["waiting"] == {"state": "unconfirmed", "warned": 1}
    assert result["after"] == {"state": "sent", "warned": 0}
    assert result["pending"] == ["e" * 32]
    assert result["done"] == ["f" * 32]
    assert result["saved"] == ["f" * 32]


def test_an_answer_saved_from_a_window_left_open_is_confirmed_even_after_the_field_went_back():
    result = _chrome("server_an_answer_saved_from_a_window_left_open_is_still_confirmed")
    assert result["back"] == {"state": "sent", "warned": 0, "pending": ["f" * 32]}
    assert result["after"] == {"state": "kept", "warned": 1}
    assert result["pending"] == []
    assert result["saved"] == ["e" * 32, "f" * 32]


def test_tabs_whose_reads_straddle_a_save_both_read_as_sent_after_their_next_read():
    result = _chrome("tabs_whose_reads_straddle_a_save_both_read_as_sent_after_their_next_read")
    assert result["straddled"] == {"a": True, "b": False}
    assert (result["reread"], result["stale"]) == (True, False)
    assert result["after"] == {"a": False, "b": False}
    assert result["stored"] == {"map": {"a": _sha("one")}}


def test_sign_out_asks_only_for_stored_answers_that_were_not_sent():
    result = _chrome("server_sign_out_asks_only_for_stored_answers_not_sent")
    assert result["sentProceeds"] is True and result["quiet"] is True
    assert result["askedAfterEdit"] is True
    assert result["here"] == {"state": "kept", "warned": 1}


def test_pending_answers_survive_a_reload_stay_bounded_and_stay_confirmed_in_every_tab():
    result = _chrome("pending_refs_survive_a_reload_stay_bounded_and_a_confirmed_one_stays_confirmed_in_every_tab")
    assert result["reloaded"] == result["kept"]
    assert result["afterSettle"] == result["kept"][:-1]
    assert result["stored"] == result["kept"][:-1]
    assert result["again"] is False


def test_tabs_order_edits_by_their_time_before_their_revision_like_the_server():
    assert _chrome("tabs_order_edits_by_time_before_revision_like_the_server") == {"value": "one revision later"}
