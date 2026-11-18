from __future__ import annotations

import json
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


def _run(harness: str, source: Path, scenario: str):
    node = shutil.which("node")
    if not node:
        pytest.skip("Node is needed to execute the helper scripts")
    script = harness.replace("__SOURCE__", json.dumps(source.read_text())).replace("__SCENARIO__", json.dumps(scenario))
    run = subprocess.run([node, "-e", script], capture_output=True, text=True, timeout=20, check=False)
    assert run.returncode == 0, run.stderr
    return json.loads(run.stdout.strip().splitlines()[-1])


def _helper(scenario: str):
    return _run(_HELPER_HARNESS, STATIC / "agnes-artifact.js", scenario)


def _respond(scenario: str):
    return _run(_RESPOND_HARNESS, STATIC / "respond.js", scenario)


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
const attrs = {'data-share': 'sh1', 'data-form-responses': '1', 'data-version': '3'};
const docListeners = {};
const winListeners = {};
const posted = [];
const all = [];
const timers = [];
class El {
  constructor(tag, props) {
    Object.assign(this, {nodeType: 1, tagName: tag.toUpperCase(), attrs: {}, children: [], parentElement: null,
      value: '', checked: false, textContent: '', isContentEditable: false, options: [], multiple: false, type: '', id: ''}, props || {});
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
  dispatchEvent(event) {
    event.target = this;
    (docListeners[event.type] || []).forEach(fn => fn(event));
    return true;
  }
}
const html = new El('html');
const body = new El('body', {parentElement: html});
html.children.push(body);
function add(tag, props, attributes, parent) {
  const el = new El(tag, props);
  const holder = parent || body;
  Object.assign(el.attrs, attributes || {});
  el.parentElement = holder;
  holder.children.push(el);
  all.push(el);
  return el;
}
const document = {
  currentScript: {getAttribute: n => (n in attrs ? attrs[n] : null)},
  hidden: false,
  documentElement: html,
  dispatchEvent: () => true,
  addEventListener: (type, fn) => { (docListeners[type] = docListeners[type] || []).push(fn); },
  querySelectorAll: () => all.filter(e => ['INPUT', 'TEXTAREA', 'SELECT'].includes(e.tagName) || 'contenteditable' in e.attrs),
  getElementsByName: name => all.filter(e => e.attrs.name === name),
};
const parent = {postMessage: message => posted.push(JSON.parse(JSON.stringify(message)))};
const stranger = {postMessage: () => {}};
const window = {
  setTimeout: fn => { timers.push(fn); return timers.length; }, clearTimeout: () => {},
  setInterval: () => 0, clearInterval: () => {},
  open: () => ({}),
  btoa: s => Buffer.from(s, 'binary').toString('base64'),
  location: {protocol: 'https:', host: 'reader.example'},
  parent,
  addEventListener: (type, fn) => { (winListeners[type] = winListeners[type] || []).push(fn); },
};
window.window = window;
window.document = document;
class Event { constructor(type, options) { this.type = type; this.bubbles = !!(options && options.bubbles); } }
class CustomEvent extends Event {}
const fetch = async () => ({ok: true, status: 200, json: async () => ({})});
vm.runInNewContext(SOURCE, {window, document, navigator: {}, fetch, Event, CustomEvent, Promise, encodeURIComponent, parseInt, isFinite});
const fromParent = (data, source, origin) => (winListeners.message || []).forEach(fn => fn({source: source || parent, origin: origin || ORIGIN, data}));
const user = (el, type) => el.dispatchEvent(new Event(type || 'input', {bubbles: true}));
const sets = nonce => {
  const out = {};
  posted.filter(m => m.type === 'draft-set' && (!nonce || m.nonce === nonce)).forEach(m => { out[m.key] = m.value; });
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
    fromParent({type: 'guest-config', link: false, nonce: N1});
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
    return {sets: sets(N1), hello: posted[0]};
  },
  async restores_once_into_untouched_fields_without_echo() {
    const f = form();
    const seen = [];
    document.addEventListener('input', e => seen.push(e.target.attrs.name || e.target.id || e.target.tagName));
    fromParent({type: 'guest-config', nonce: N1});
    f.q0.value = 'mine'; user(f.q0);
    const before = posted.length;
    fromParent({type: 'draft-restore', nonce: N1, fields: {
      'f:n:q#0': 'old', 'f:n:q#1': 'kept', 'f:n:color': 'red', 'f:n:tags#0': '["y"]', 'f:n:agree#0': 'true',
      'f:p:body:0/div:0': '<img src=x onerror=alert(1)>', 'c:score': '7', 'f:i:notes': 'note',
    }});
    fromParent({type: 'draft-restore', nonce: N1, fields: {'f:n:q#1': 'second', 'c:score': '8'}});
    return {
      q0: f.q0.value, q1: f.q1.value, red: f.red.checked, blue: f.blue.checked,
      tags: f.tags.options.map(o => o.selected), agree: f.agree.checked, notes: f.notes.value,
      editorText: f.editor.textContent, editorHtml: f.editor.innerHTML === undefined,
      score: window.Agnes.draft.get('score'),
      echoed: posted.slice(before).filter(m => m.type === 'draft-set' || m.type === 'draft-clear').length,
      authorSaw: seen.length > 2,
    };
  },
  async ignores_a_stale_nonce_and_any_other_sender() {
    const f = form();
    fromParent({type: 'guest-config', nonce: 'short'});
    const noNonce = posted.length;
    fromParent({type: 'guest-config', nonce: N1});
    fromParent({type: 'draft-restore', nonce: N1, fields: {'f:n:q#0': 'stranger'}}, stranger);
    fromParent({type: 'draft-restore', nonce: N1, fields: {'f:n:q#0': 'other origin'}}, parent, 'null');
    f.notes.value = 'typed'; user(f.notes);
    fromParent({type: 'guest-config', nonce: N2});
    fromParent({type: 'draft-restore', nonce: N1, fields: {'f:n:q#0': 'stale'}});
    const afterStale = f.q0.value;
    fromParent({type: 'draft-restore', nonce: N2, fields: {'f:n:q#0': 'current'}});
    let code = null;
    try { window.Agnes.draft.set('k', 5); } catch (e) { code = e.code; }
    return {noNonce, afterStale, q0: f.q0.value, replayed: sets(N2), hellos: posted.filter(m => m.type === 'draft-hello').map(m => m.nonce), code};
  },
};
scenarios[SCENARIO]().then(r => console.log(JSON.stringify(r)), e => { console.error(e); process.exit(1); });
"""

_CHROME_HARNESS = r"""
const vm = require('node:vm');
const SOURCE = __SOURCE__;
const SCENARIO = __SCENARIO__;
const rootAttrs = {'data-share': 's1', 'data-draft-reader': 'g:me', 'data-draft-version': '2', 'data-draft-page': ''};
const store = new Map([['agnes.draft.v1:s1:2::g:other', '{"fields":{}}'], ['agnes.draft.v1:s9:1::g:me', '{"fields":{}}']]);
const localStorage = {
  get length() { return store.size; },
  key: i => Array.from(store.keys())[i] ?? null,
  getItem: k => (store.has(k) ? store.get(k) : null),
  setItem: (k, v) => { store.set(k, String(v)); },
  removeItem: k => { store.delete(k); },
};
const toFrame = [];
const winListeners = {};
const rootListeners = {};
const timers = [];
const assigned = [];
let confirmAnswer = true;
let seed = 0;
const frameWindow = {postMessage: message => toFrame.push(JSON.parse(JSON.stringify(message)))};
const stranger = {};
const frameListeners = {};
const frame = {contentWindow: frameWindow, addEventListener: (t, fn) => { frameListeners[t] = fn; }, getAttribute: () => '/p/s1/guest/frame', setAttribute: () => {}};
const status = {hidden: true};
const root = {getAttribute: k => rootAttrs[k] ?? null, querySelector: () => null, querySelectorAll: () => [], classList: {contains: () => false},
  addEventListener: (t, fn) => { (rootListeners[t] = rootListeners[t] || []).push(fn); }};
const document = {
  title: '', querySelector: s => (s === '.gr' ? root : null),
  getElementById: id => (id === 'gr-frame' ? frame : id === 'gr-draft' ? status : null),
  addEventListener: () => {},
};
const window = {
  localStorage, crypto: {getRandomValues: bytes => { seed += 1; bytes.fill(seed); return bytes; }},
  location: {hash: '', href: 'https://reader.example/p/s1', origin: 'https://reader.example', assign: u => assigned.push(u)},
  setTimeout: fn => { timers.push(fn); return timers.length; }, clearTimeout: () => {},
  confirm: () => confirmAnswer,
  addEventListener: (t, fn) => { (winListeners[t] = winListeners[t] || []).push(fn); },
  removeEventListener: (t, fn) => { winListeners[t] = (winListeners[t] || []).filter(f => f !== fn); },
};
vm.runInNewContext(SOURCE, {window, document, navigator: {}, URL, TextEncoder});
const fromFrame = (data, source) => (winListeners.message || []).forEach(fn => fn({source: source || frameWindow, data}));
const nonce = () => toFrame.filter(m => m.type === 'guest-config').slice(-1)[0].nonce;
const runTimers = () => { while (timers.length) { timers.shift()(); } };
const saved = () => JSON.parse(store.get('agnes.draft.v1:s1:2::g:me') || 'null');
const warned = () => (winListeners.beforeunload || []).length;

const scenarios = {
  async a_message_of_an_earlier_load_or_another_window_is_ignored() {
    const first = nonce();
    fromFrame({type: 'guest-ready'});
    const second = nonce();
    fromFrame({type: 'draft-set', nonce: first, key: 'f:n:q#0', value: 'stale'});
    fromFrame({type: 'draft-set', nonce: second, key: 'f:n:q#0', value: 'forged'}, stranger);
    fromFrame({type: 'draft-set', nonce: second, key: 'f:n:q#0', value: 'current'});
    fromFrame({type: 'draft-hello', nonce: first});
    fromFrame({type: 'draft-hello', nonce: second});
    frameListeners.load();
    const third = nonce();
    fromFrame({type: 'draft-set', nonce: second, key: 'f:n:q#1', value: 'previous load'});
    window.AgnesGuestDrafts.mayLeave();
    fromFrame({type: 'draft-set', nonce: third, key: 'f:n:q#1', value: 'after leaving'});
    runTimers();
    const restores = toFrame.filter(m => m.type === 'draft-restore');
    return {distinct: new Set([first, second, third]).size, fields: saved().fields, restores};
  },
  async limits_are_kept_by_the_chrome() {
    fromFrame({type: 'guest-ready'});
    const n = nonce();
    for (let i = 0; i < 201; i++) { fromFrame({type: 'draft-set', nonce: n, key: 'k' + i, value: 'v'}); }
    fromFrame({type: 'draft-set', nonce: n, key: 'k0', value: 'x'.repeat(32769)});
    fromFrame({type: 'draft-set', nonce: n, key: 'k'.repeat(300), value: 'v'});
    runTimers();
    const fields = saved().fields;
    return {count: Object.keys(fields).length, k0: fields.k0.v, has200: 'k200' in fields,
      states: toFrame.filter(m => m.type === 'draft-state').map(m => m.state)};
  },
  async leaving_warns_only_while_text_is_unsent_and_sign_out_wipes_this_reader() {
    fromFrame({type: 'guest-ready'});
    const n = nonce();
    const idle = warned();
    fromFrame({type: 'draft-set', nonce: n, key: 'f:i:notes', value: 'typed'});
    const typing = warned();
    const shown = !status.hidden;
    confirmAnswer = false;
    fromFrame({type: 'guest-open', path: '/p/s1/v/1'});
    const stayed = assigned.length;
    fromFrame({type: 'respond-opened', nonce: n});
    const handed = warned();
    fromFrame({type: 'draft-set', nonce: n, key: 'f:i:notes', value: 'typed more'});
    runTimers();
    const form = {hasAttribute: a => a === 'data-guest-signout', getAttribute: () => 'g:me'};
    let prevented = false;
    confirmAnswer = true;
    rootListeners.submit.forEach(fn => fn({target: form, preventDefault: () => { prevented = true; }}));
    runTimers();
    return {idle, typing, shown, stayed, handed, prevented, keys: Array.from(store.keys())};
  },
};
scenarios[SCENARIO]().then(r => console.log(JSON.stringify(r)), e => { console.error(e); process.exit(1); });
"""


def _draft_helper(scenario: str):
    return _run(_DRAFT_HARNESS, STATIC / "agnes-artifact.js", scenario)


def _chrome(scenario: str):
    return _run(_CHROME_HARNESS, STATIC / "guest-reader.js", scenario)


def test_drafts_serialize_each_kind_of_field_and_skip_secret_ones():
    result = _draft_helper("serializes_each_kind")
    assert result["hello"] == {"type": "draft-hello", "nonce": "a" * 32}
    assert result["sets"] == {
        "f:n:q#0": "a",
        "f:n:q#1": "b",
        "f:i:notes": "line",
        "f:n:agree#0": "true",
        "f:n:color": "blue",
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
    assert result["score"] == "7"
    assert result["echoed"] == 0
    assert result["authorSaw"] is True


def test_the_document_ignores_a_stale_nonce_and_other_senders_and_replays_on_a_new_load():
    result = _draft_helper("ignores_a_stale_nonce_and_any_other_sender")
    assert result["noNonce"] == 0
    assert result["afterStale"] == ""
    assert result["q0"] == "current"
    assert result["replayed"] == {"f:i:notes": "typed"}
    assert result["hellos"] == ["a" * 32, "b" * 32]
    assert result["code"] == "invalid_value"


def test_the_chrome_takes_drafts_only_from_its_frame_with_the_current_load_nonce():
    result = _chrome("a_message_of_an_earlier_load_or_another_window_is_ignored")
    assert result["distinct"] == 3
    assert {key: entry["v"] for key, entry in result["fields"].items()} == {"f:n:q#0": "current"}
    assert result["fields"]["f:n:q#0"]["rev"] == 1
    assert [r["fields"] for r in result["restores"]] == [{"f:n:q#0": "current"}]


def test_the_chrome_keeps_the_field_count_value_and_key_limits():
    result = _chrome("limits_are_kept_by_the_chrome")
    assert result["count"] == 200
    assert result["k0"] == "v"
    assert result["has200"] is False
    assert result["states"] == ["kept", "full"]


def test_the_leave_warning_follows_unsent_text_and_sign_out_wipes_only_this_reader():
    result = _chrome("leaving_warns_only_while_text_is_unsent_and_sign_out_wipes_this_reader")
    assert result["idle"] == 0
    assert result["typing"] == 1
    assert result["shown"] is True
    assert result["stayed"] == 0
    assert result["handed"] == 0
    assert result["prevented"] is False
    assert result["keys"] == ["agnes.draft.v1:s1:2::g:other"]
