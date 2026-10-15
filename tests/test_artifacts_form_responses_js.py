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
const attrs = {'data-share': 'sh1', 'data-token': '', 'data-form-responses': '1', 'data-version': '3'};
const document = {
  currentScript: {getAttribute: n => (n in attrs ? attrs[n] : null)},
  hidden: false,
  dispatchEvent: () => {},
};
const windowListeners = {};
const window = {
  setTimeout: () => 0, clearTimeout: () => {}, setInterval: () => 0, clearInterval: () => {},
  open: (url, target) => { opened.push([url, target]); return popup; },
  btoa: s => Buffer.from(s, 'binary').toString('base64'),
  addEventListener: (type, fn) => { (windowListeners[type] = windowListeners[type] || []).push(fn); },
};
window.window = window;
window.document = document;
const fetch = async () => { fetched.push(1); return {ok: true, status: 200, json: async () => ({})}; };
class CustomEvent {}
class SubmitEvent {
  constructor(type, init) { Object.assign(this, init, {type, defaultPrevented: false}); }
  preventDefault() { this.defaultPrevented = true; }
}
const context = {window, document, fetch, CustomEvent, SubmitEvent, Promise, Date, Math, Number, Object, Error, encodeURIComponent, parseInt, isFinite, String, JSON};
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
  async too_large() {
    return {code: await settleError(window.Agnes.respond({body: 'x'.repeat(70000)})), opened: opened.length};
  },
  async empty_body() {
    return {code: await settleError(window.Agnes.respond({body: '  '})), opened: opened.length};
  },
  async submit_button_click_runs_the_form_submit_handler() {
    const submitted = [];
    const form = {
      noValidate: false,
      reportValidity: () => true,
      dispatchEvent(event) {
        submitted.push({type: event.type, cancelable: event.cancelable, submitter: event.submitter.id});
        event.preventDefault();
        window.Agnes.respond({title: 'Q', body: 'answer'});
      },
    };
    const button = {id: 'send', tagName: 'BUTTON', type: 'submit', form, formNoValidate: false};
    button.closest = () => button;
    const field = {tagName: 'INPUT', type: 'text', form};
    form.elements = [field, button];
    const enter = {key: 'Enter', target: field, defaultPrevented: false, preventDefault() { this.defaultPrevented = true; }};
    windowListeners.keydown.forEach(fn => fn(enter));
    const submittedByEnter = submitted.length;
    const click = {target: button, defaultPrevented: false, preventDefault() { this.defaultPrevented = true; }};
    windowListeners.click.forEach(fn => fn(click));
    await Promise.resolve();
    return {enterCancelled: enter.defaultPrevented, submittedByEnter, nativeSubmissionCancelled: click.defaultPrevented, submitted, opened: opened.length};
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


def test_a_submit_button_reaches_the_form_submit_handler_despite_the_sandbox():
    result = _helper("submit_button_click_runs_the_form_submit_handler")
    assert result["enterCancelled"] is True
    assert result["submittedByEnter"] == 0
    assert result["nativeSubmissionCancelled"] is True
    assert result["submitted"] == [{"type": "submit", "cancelable": True, "submitter": "send"}]
    assert result["opened"] == 1
