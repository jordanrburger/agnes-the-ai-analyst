from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

REVIEW_JS = Path(__file__).resolve().parents[1] / "app" / "web" / "static" / "artifacts" / "review.js"

_HARNESS = r"""
class ClassList {
  constructor() { this.set = new Set(); }
  add(c) { this.set.add(c); }
  remove(c) { this.set.delete(c); }
  contains(c) { return this.set.has(c); }
}
const nodes = {};
class El {
  constructor(tag) { this.tagName = String(tag).toUpperCase(); this.children = []; this.listeners = {};
    this.hidden = false; this._text = ''; this.value = ''; this.classList = new ClassList(); this.attrs = {}; }
  get id() { return this._id; }
  set id(v) { this._id = v; nodes[v] = this; }
  get textContent() { return this._text; }
  set textContent(v) { this._text = String(v); if (v === '') this.children = []; }
  appendChild(c) { this.children.push(c); return c; }
  setAttribute(k, v) { this.attrs[k] = String(v); }
  getAttribute(k) { return Object.prototype.hasOwnProperty.call(this.attrs, k) ? this.attrs[k] : null; }
  addEventListener(n, f) { (this.listeners[n] ||= []).push(f); }
  fire(n, extra) {
    const ev = Object.assign({ stopPropagation() {}, preventDefault() {}, target: this }, extra);
    (this.listeners[n] || []).forEach((f) => f(ev));
    return ev;
  }
  contains(n) { return n === this || this.find((c) => c === n) !== null; }
  find(pred) { for (const c of this.children) { if (pred(c)) return c; const d = c.find(pred); if (d) return d; } return null; }
  remove() {}
  focus() {}
}
const script = new El('script');
script.setAttribute('data-share', 'shrA');
global.document = {
  currentScript: script,
  getElementById: (id) => { if (!nodes[id]) { const n = new El('div'); n.id = id; } return nodes[id]; },
  createElement: (t) => new El(t),
  listeners: {},
  addEventListener(n, f) { (this.listeners[n] ||= []).push(f); },
};
const frame = document.getElementById('rv-frame');
frame.contentWindow = { postMessage() {} };
global.location = { origin: 'https://reader.example.com', search: '', hash: '' };
global.window = global;
const messageListeners = [];
window.addEventListener = (n, f) => { if (n === 'message') messageListeners.push(f); };
function selectPassage(exact) { messageListeners.forEach((f) => f({ source: frame.contentWindow, data: { type: 'pub-select', exact } })); }
const timers = [];
window.setTimeout = (f, ms) => { timers.push({ f, ms }); return timers.length; };
window.setInterval = () => 0;
const posts = [];
let replies = [];
let stored = [];
function commit(url, body) {
  const m = /\/comments\/([^/]+)\/replies$/.exec(url);
  if (m) { stored.find((t) => t.id === m[1]).replies.push({ id: 'r' + posts.length, body: body.body }); return; }
  stored.push({ id: 't' + posts.length, mine: true, body: body.body, kind: body.exact ? 'passage' : 'document',
                selector: body.exact ? { exact: body.exact } : {}, status: 'open', version_number: 3, replies: [] });
}
global.fetch = (url, init) => {
  const method = (init && init.method) || 'GET';
  let r;
  if (method === 'GET' && url.endsWith('/versions')) r = { status: 200, text: JSON.stringify({ head_version: 3 }) };
  else if (method === 'GET' && url.endsWith('/comments')) r = { status: 200, text: JSON.stringify({ threads: stored, may_comment: true }) };
  else {
    posts.push({ url, method });
    r = replies.shift() || { status: 201, text: '{}' };
    if (method === 'POST' && (r.status < 400 || r.commit)) commit(url, JSON.parse(init.body));
  }
  return Promise.resolve({ ok: r.status < 400, status: r.status, text: () => Promise.resolve(r.text) });
};
const flush = () => new Promise((res) => setImmediate(res));
async function settle() { for (let i = 0; i < 20; i++) await flush(); }
async function fireTimers() { const due = timers.splice(0); due.forEach((t) => t.f()); await settle(); }
const replyButton = (tid) => nodes['rv-thread-' + tid].find((n) => n.tagName === 'BUTTON' && (n.textContent === 'Reply' || n.textContent === 'Post'));
const replyBox = (tid) => nodes['rv-thread-' + tid].find((n) => n.tagName === 'TEXTAREA');
"""

_UPGRADE_PAGE = "<!DOCTYPE html><html><head><title>Agnes is upgrading</title></head></html>"


def _run(body: str) -> dict:
    node = shutil.which("node")
    if not node:
        pytest.skip("node not available")
    script = _HARNESS + REVIEW_JS.read_text() + "\n(async () => {\n" + body + "\n})();\n"
    out = subprocess.run([node, "-e", script], capture_output=True, text=True, timeout=30, check=False)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout.strip().splitlines()[-1])


def _state() -> str:
    return (
        "const box = nodes['rv-doc-error'];"
        "console.log(JSON.stringify({ posts: posts.length, text: box.textContent, hidden: box.hidden,"
        " waiting: box.classList.contains('wait'), draft: nodes['rv-doc-comment'].value,"
        " disabled: !!nodes['rv-doc-post'].disabled, timers: timers.map((t) => t.ms) }));"
    )


def test_document_comment_waits_through_a_restart_and_is_sent_once_agnes_is_back():
    result = _run(
        f"""
        await settle();
        replies = [{{ status: 502, text: {json.dumps(_UPGRADE_PAGE)} }}, {{ status: 503, text: '' }},
                   {{ status: 201, text: '{{}}' }}];
        nodes['rv-doc-comment'].value = 'Why not the whole Dockerfile?';
        nodes['rv-doc-post'].fire('click');
        await settle();
        const during = {{ text: nodes['rv-doc-error'].textContent, waiting: nodes['rv-doc-error'].classList.contains('wait'),
                         disabled: !!nodes['rv-doc-post'].disabled, draft: nodes['rv-doc-comment'].value }};
        await fireTimers();
        await fireTimers();
        const box = nodes['rv-doc-error'];
        console.log(JSON.stringify({{ during, posts: posts.length, hidden: box.hidden, draft: nodes['rv-doc-comment'].value,
                                     disabled: !!nodes['rv-doc-post'].disabled }}));
        """
    )
    assert "sent automatically" in result["during"]["text"]
    assert "<" not in result["during"]["text"]
    assert result["during"]["waiting"] is True
    assert result["during"]["disabled"] is True
    assert result["during"]["draft"] == "Why not the whole Dockerfile?"
    assert result["posts"] == 3
    assert result["hidden"] is True
    assert result["draft"] == ""
    assert result["disabled"] is False


def test_a_gateway_timeout_is_not_resent_because_the_write_may_have_landed():
    result = _run(
        f"""
        await settle();
        replies = [{{ status: 504, text: {json.dumps(_UPGRADE_PAGE)} }}];
        nodes['rv-doc-comment'].value = 'hello';
        nodes['rv-doc-post'].fire('click');
        await settle();
        {_state()}
        """
    )
    assert result["posts"] == 1
    assert result["timers"] == []
    assert "restarting" in result["text"]
    assert "<" not in result["text"]
    assert result["waiting"] is False
    assert result["draft"] == "hello"
    assert result["disabled"] is False


def test_a_real_refusal_is_shown_at_once_and_never_retried():
    result = _run(
        """
        await settle();
        replies = [{ status: 422, text: JSON.stringify({ detail: 'anchor_not_found' }) }];
        nodes['rv-doc-comment'].value = 'hello';
        nodes['rv-doc-post'].fire('click');
        await settle();
        """
        + _state()
    )
    assert result["posts"] == 1
    assert result["timers"] == []
    assert result["text"] == "anchor_not_found"
    assert result["waiting"] is False


def test_retrying_stops_after_the_limit_and_keeps_the_text():
    result = _run(
        f"""
        await settle();
        replies = Array.from({{ length: 40 }}, () => ({{ status: 502, text: {json.dumps(_UPGRADE_PAGE)} }}));
        nodes['rv-doc-comment'].value = 'hello';
        const realNow = Date.now;
        let now = realNow();
        Date.now = () => now;
        nodes['rv-doc-post'].fire('click');
        await settle();
        for (let i = 0; i < 30 && timers.length; i++) {{ now += 10000; await fireTimers(); }}
        {_state()}
        """
    )
    assert 2 < result["posts"] < 40
    assert result["timers"] == []
    assert "send it again" in result["text"]
    assert result["waiting"] is False
    assert result["draft"] == "hello"
    assert result["disabled"] is False


def test_a_comment_that_landed_behind_a_502_is_not_posted_twice():
    result = _run(
        f"""
        await settle();
        replies = [{{ status: 502, text: {json.dumps(_UPGRADE_PAGE)}, commit: true }}];
        nodes['rv-doc-comment'].value = 'hello';
        nodes['rv-doc-post'].fire('click');
        await settle();
        await fireTimers();
        console.log(JSON.stringify({{ posts: posts.length, stored: stored.length, hidden: nodes['rv-doc-error'].hidden,
                                     draft: nodes['rv-doc-comment'].value }}));
        """
    )
    assert result == {"posts": 1, "stored": 1, "hidden": True, "draft": ""}


def test_a_waiting_reply_keeps_its_notice_and_locked_button_across_a_refresh():
    result = _run(
        """
        stored = [{ id: 'tA', mine: false, body: 'question', kind: 'document', status: 'open', version_number: 3, replies: [] }];
        await settle();
        replyButton('tA').fire('click');
        replyBox('tA').value = 'answer';
        replyBox('tA').fire('input');
        replies = [{ status: 503, text: '' }];
        replyButton('tA').fire('click');
        await settle();
        nodes['rv-thread-tA'].fire('click');
        const err = nodes['rv-thread-err-tA'];
        const during = { waiting: err.classList.contains('wait'), hidden: err.hidden, locked: !!replyButton('tA').disabled };
        await fireTimers();
        console.log(JSON.stringify({ during, posts: posts.length, replies: stored[0].replies.length,
                                     locked: !!replyButton('tA').disabled }));
        """
    )
    assert result["during"] == {"waiting": True, "hidden": False, "locked": True}
    assert result["posts"] == 2
    assert result["replies"] == 1
    assert result["locked"] is False


def test_a_cancelled_passage_comment_is_not_sent_when_agnes_comes_back():
    result = _run(
        """
        await settle();
        selectPassage('Alternatives considered');
        nodes['rv-comment'].value = 'drop this';
        replies = [{ status: 503, text: '' }];
        nodes['rv-post'].fire('click');
        await settle();
        nodes['rv-cancel'].fire('click');
        const afterCancel = !!nodes['rv-post'].disabled;
        await fireTimers();
        await fireTimers();
        console.log(JSON.stringify({ posts: posts.length, stored: stored.length, afterCancel,
                                     locked: !!nodes['rv-post'].disabled }));
        """
    )
    assert result == {"posts": 1, "stored": 0, "afterCancel": False, "locked": False}


def test_no_resend_once_the_landed_check_returns_after_the_limit():
    result = _run(
        f"""
        await settle();
        let now = Date.now();
        Date.now = () => now;
        const realFetch = global.fetch;
        global.fetch = (url, init) => {{
          if ((!init || !init.method || init.method === 'GET') && url.endsWith('/comments') && posts.length) now += 200000;
          return realFetch(url, init);
        }};
        replies = [{{ status: 502, text: {json.dumps(_UPGRADE_PAGE)} }}];
        nodes['rv-doc-comment'].value = 'hello';
        nodes['rv-doc-post'].fire('click');
        await settle();
        await fireTimers();
        {_state()}
        """
    )
    assert result["posts"] == 1
    assert "send it again" in result["text"]
    assert result["draft"] == "hello"
    assert result["disabled"] is False
