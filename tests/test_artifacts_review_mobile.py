from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

from app.artifacts import pages

STATIC = Path(__file__).resolve().parents[1] / "app" / "web" / "static" / "artifacts"
REVIEW_JS = STATIC / "review.js"
HELPER_JS = STATIC / "review-helper.js"

_REVIEW_HARNESS = r"""
class ClassList {
  constructor() { this.set = new Set(); }
  add(c) { this.set.add(c); }
  remove(c) { this.set.delete(c); }
  contains(c) { return this.set.has(c); }
}
const nodes = {};
class El {
  constructor(tag) { this.tagName = String(tag).toUpperCase(); this.children = []; this.listeners = {};
    this.hidden = false; this._text = ''; this.value = ''; this.classList = new ClassList(); this.attrs = {}; this.focused = 0; }
  get id() { return this._id; }
  set id(v) { this._id = v; nodes[v] = this; }
  get textContent() { return this._text; }
  set textContent(v) { this._text = String(v); if (v === '') this.children = []; }
  appendChild(c) { this.children.push(c); return c; }
  setAttribute(k, v) { this.attrs[k] = String(v); }
  getAttribute(k) { return Object.prototype.hasOwnProperty.call(this.attrs, k) ? this.attrs[k] : null; }
  addEventListener(n, f) { (this.listeners[n] ||= []).push(f); }
  fire(n) { (this.listeners[n] || []).forEach((f) => f({ stopPropagation() {}, preventDefault() {}, target: this })); }
  find(pred) { for (const c of this.children) { if (pred(c)) return c; const d = c.find(pred); if (d) return d; } return null; }
  remove() {}
  focus() { this.focused += 1; }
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
const revealed = [];
document.getElementById('rv-composer').hidden = true;
frame.contentWindow = { postMessage(m) { if (m.type === 'pub-reveal') revealed.push(m.tid); } };
global.location = { origin: 'https://reader.example.com', search: '', hash: '' };
global.window = global;
let mobile = true;
window.matchMedia = () => ({ get matches() { return mobile; }, addEventListener() {} });
const windowListeners = {};
window.addEventListener = (n, f) => { (windowListeners[n] ||= []).push(f); };
function frameSays(data) { (windowListeners.message || []).forEach((f) => f({ source: frame.contentWindow, data })); }
function press(key) { (windowListeners.keydown || []).forEach((f) => f({ key })); }
window.setTimeout = () => 0;
window.setInterval = () => 0;
let stored = [];
global.fetch = (url, init) => {
  const method = (init && init.method) || 'GET';
  let body = '{}';
  if (method === 'GET' && url.endsWith('/versions')) body = JSON.stringify({ head_version: 3 });
  else if (method === 'GET' && url.endsWith('/comments')) body = JSON.stringify({ threads: stored, may_comment: true });
  return Promise.resolve({ ok: true, status: 200, text: () => Promise.resolve(body) });
};
const flush = () => new Promise((res) => setImmediate(res));
async function settle() { for (let i = 0; i < 20; i++) await flush(); }
const view = () => nodes['rv-root'].getAttribute('data-mview');
const label = () => nodes['rv-maction'].textContent;
"""

_HELPER_HARNESS = r"""
const script = { getAttribute: (k) => (k === 'data-origin' ? 'https://reader.example.com' : null) };
const textNode = { nodeValue: 'Hello brave new world', parentNode: { nodeName: 'P' } };
const documentListeners = {};
global.document = {
  currentScript: script,
  createElement: () => ({}),
  head: { appendChild() {} },
  body: {},
  addEventListener: (n, f) => { (documentListeners[n] ||= []).push(f); },
  createTreeWalker: () => { let done = false; return { nextNode: () => { if (done) return null; done = true; return textNode; } }; },
};
global.NodeFilter = { SHOW_TEXT: 4 };
global.window = global;
const timers = [];
window.setTimeout = (f, ms) => { timers.push({ f, ms }); return timers.length; };
window.clearTimeout = (id) => { if (timers[id - 1]) timers[id - 1].f = () => {}; };
window.addEventListener = () => {};
const sent = [];
global.parent = { postMessage: (m) => { sent.push(m); } };
let current = null;
window.getSelection = () => current;
function select(start, end) {
  current = { isCollapsed: false, rangeCount: 1, toString: () => textNode.nodeValue.slice(start, end),
    getRangeAt: () => ({ startContainer: textNode, startOffset: start, endContainer: textNode, endOffset: end }) };
}
function collapse() { current = { isCollapsed: true, rangeCount: 0, toString: () => '' }; }
function runTimers() { const due = timers.splice(0); due.forEach((t) => t.f()); }
function fireDocument(name) { (documentListeners[name] || []).forEach((f) => f({})); }
"""


def _node() -> str:
    node = shutil.which("node")
    if not node:
        pytest.skip("node not available")
    return node


def _review(body: str) -> dict:
    script = _REVIEW_HARNESS + REVIEW_JS.read_text() + "\n(async () => {\n" + body + "\n})();\n"
    out = subprocess.run([_node(), "-e", script], capture_output=True, text=True, timeout=30, check=False)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout.strip().splitlines()[-1])


def _helper(body: str) -> dict:
    script = _HELPER_HARNESS + HELPER_JS.read_text() + "\n" + body + "\n"
    out = subprocess.run([_node(), "-e", script], capture_output=True, text=True, timeout=30, check=False)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout.strip().splitlines()[-1])


def test_review_page_ships_the_mobile_bottom_bar_and_dialog_hooks():
    html = pages.review_page("shr1", "Doc", version=2, comments_open=True, signed_in=True)
    for needle in ('id="rv-mbar"', 'id="rv-mcount"', 'id="rv-maction"', 'id="rv-mback"', 'id="rv-mclose"', 'id="rv-root"'):
        assert needle in html
    assert 'id="rv-maction" hidden' not in html
    closed = pages.review_page("shr1", "Doc", version=2, comments_open=False, signed_in=False)
    assert 'id="rv-maction" hidden' in closed


def test_mobile_pending_selection_neither_opens_the_composer_nor_focuses():
    result = _review(
        """
        await settle();
        const before = label();
        frameSays({ type: 'pub-select', exact: 'Alternatives', pending: true });
        console.log(JSON.stringify({ before, after: label(), view: view(), composerHidden: nodes['rv-composer'].hidden,
          focused: nodes['rv-comment'].focused, actionHidden: nodes['rv-maction'].hidden }));
        """
    )
    assert result == {"before": "Add comment", "after": "Comment on selection", "view": "reading",
                      "composerHidden": True, "focused": 0, "actionHidden": False}


def test_mobile_selection_clear_reverts_the_label():
    result = _review(
        """
        await settle();
        frameSays({ type: 'pub-select', exact: 'Alternatives', pending: true });
        frameSays({ type: 'pub-select-clear' });
        console.log(JSON.stringify({ label: label() }));
        """
    )
    assert result == {"label": "Add comment"}


def test_a_clear_caused_by_pressing_the_action_keeps_the_selection():
    result = _review(
        """
        await settle();
        frameSays({ type: 'pub-select', exact: 'Alternatives', pending: true });
        nodes['rv-maction'].fire('pointerdown');
        frameSays({ type: 'pub-select-clear' });
        const afterClear = label();
        nodes['rv-maction'].fire('click');
        console.log(JSON.stringify({ afterClear, view: view(), quote: nodes['rv-quote'].textContent }));
        """
    )
    assert result == {"afterClear": "Comment on selection", "view": "composing-passage", "quote": "Alternatives"}


def test_tapping_the_action_opens_the_passage_composer_and_focuses_it():
    result = _review(
        """
        await settle();
        frameSays({ type: 'pub-select', exact: 'Alternatives considered', pending: true });
        nodes['rv-maction'].fire('click');
        console.log(JSON.stringify({ view: view(), quote: nodes['rv-quote'].textContent,
          composerHidden: nodes['rv-composer'].hidden, focused: nodes['rv-comment'].focused,
          role: nodes['rv-side'].getAttribute('role'), modal: nodes['rv-side'].getAttribute('aria-modal') }));
        """
    )
    assert result == {"view": "composing-passage", "quote": "Alternatives considered", "composerHidden": False,
                      "focused": 1, "role": "dialog", "modal": "true"}


def test_tapping_the_action_without_a_selection_opens_the_document_composer():
    result = _review(
        """
        await settle();
        nodes['rv-maction'].fire('click');
        console.log(JSON.stringify({ view: view(), focused: nodes['rv-doc-comment'].focused }));
        """
    )
    assert result == {"view": "composing-document", "focused": 1}


def test_dismissing_the_composer_keeps_the_draft_and_returns_focus():
    result = _review(
        """
        await settle();
        nodes['rv-maction'].fire('click');
        nodes['rv-doc-comment'].value = 'half written';
        press('Escape');
        console.log(JSON.stringify({ view: view(), draft: nodes['rv-doc-comment'].value,
          focused: nodes['rv-maction'].focused }));
        """
    )
    assert result == {"view": "reading", "draft": "half written", "focused": 1}


def test_cancel_on_the_passage_composer_clears_it_and_returns_to_reading():
    result = _review(
        """
        await settle();
        frameSays({ type: 'pub-select', exact: 'Alternatives', pending: true });
        nodes['rv-maction'].fire('click');
        nodes['rv-comment'].value = 'drop me';
        nodes['rv-cancel'].fire('click');
        console.log(JSON.stringify({ view: view(), draft: nodes['rv-comment'].value, label: label() }));
        """
    )
    assert result == {"view": "reading", "draft": "", "label": "Add comment"}


def test_desktop_ignores_pending_selections_and_still_opens_on_mouseup_ones():
    result = _review(
        """
        mobile = false;
        await settle();
        frameSays({ type: 'pub-select', exact: 'Alternatives', pending: true });
        const afterPending = { composerHidden: nodes['rv-composer'].hidden, focused: nodes['rv-comment'].focused };
        frameSays({ type: 'pub-select-clear' });
        frameSays({ type: 'pub-select', exact: 'Alternatives' });
        console.log(JSON.stringify({ afterPending, composerHidden: nodes['rv-composer'].hidden,
          focused: nodes['rv-comment'].focused, view: view() }));
        """
    )
    assert result["afterPending"]["focused"] == 0
    assert result["focused"] == 1
    assert result["composerHidden"] is False
    assert result["view"] == "reading"


def test_tapping_a_thread_on_mobile_closes_the_view_and_offers_the_way_back():
    result = _review(
        """
        stored = [{ id: 'tA', mine: false, body: 'q', kind: 'passage', selector: { exact: 'Alt' }, status: 'open',
                    version_number: 3, replies: [] }];
        await settle();
        frameSays({ type: 'pub-anchored', tids: ['tA'] });
        nodes['rv-mcount'].fire('click');
        const opened = view();
        nodes['rv-thread-tA'].fire('click');
        const afterTap = { view: view(), revealed: revealed.slice(), back: nodes['rv-mback'].hidden };
        nodes['rv-mback'].fire('click');
        console.log(JSON.stringify({ opened, afterTap, reopened: view(), backHidden: nodes['rv-mback'].hidden,
          active: nodes['rv-thread-tA'].classList.contains('is-active') }));
        """
    )
    assert result["opened"] == "comments"
    assert result["afterTap"] == {"view": "reading", "revealed": ["tA"], "back": False}
    assert result["reopened"] == "comments"
    assert result["backHidden"] is True
    assert result["active"] is True


def test_the_count_button_reflects_the_thread_count():
    result = _review(
        """
        stored = [{ id: 'tA', body: 'q', kind: 'document', status: 'open', version_number: 3, replies: [] }];
        await settle();
        console.log(JSON.stringify({ count: nodes['rv-mcount'].textContent }));
        """
    )
    assert result == {"count": "1 thread"}


def test_opening_a_highlighted_passage_shows_the_comments_view_on_mobile():
    result = _review(
        """
        stored = [{ id: 'tA', body: 'q', kind: 'document', status: 'open', version_number: 3, replies: [] }];
        await settle();
        frameSays({ type: 'pub-open', tid: 'tA' });
        console.log(JSON.stringify({ view: view(), label: nodes['rv-side'].getAttribute('aria-label') }));
        """
    )
    assert result == {"view": "comments", "label": "Comments"}


def test_helper_posts_a_pending_selection_on_selectionchange_and_a_clear_on_collapse():
    result = _helper(
        """
        sent.length = 0;
        select(0, 5);
        fireDocument('selectionchange');
        fireDocument('selectionchange');
        const timersBefore = timers.length;
        runTimers();
        const pending = sent.slice();
        sent.length = 0;
        collapse();
        fireDocument('selectionchange');
        runTimers();
        const cleared = sent.slice();
        sent.length = 0;
        fireDocument('selectionchange');
        runTimers();
        console.log(JSON.stringify({ pending, cleared, again: sent.slice(), debounce: timers.length === 0 }));
        """
    )
    assert len(result["pending"]) == 1
    assert result["pending"][0]["type"] == "pub-select"
    assert result["pending"][0]["exact"] == "Hello"
    assert result["pending"][0]["pending"] is True
    assert result["cleared"] == [{"type": "pub-select-clear"}]
    assert result["again"] == []


def test_helper_mouseup_selection_is_not_marked_pending():
    result = _helper(
        """
        sent.length = 0;
        select(6, 11);
        fireDocument('mouseup');
        runTimers();
        console.log(JSON.stringify(sent));
        """
    )
    assert len(result) == 1
    assert result[0]["exact"] == "brave"
    assert "pending" not in result[0]


def test_mobile_comments_view_shows_an_aside_hidden_on_desktop():
    result = _review(
        """
        await settle();
        nodes['rv-side'].hidden = true;
        nodes['rv-mcount'].fire('click');
        console.log(JSON.stringify({ view: view(), hidden: nodes['rv-side'].hidden }));
        """
    )
    assert result == {"view": "comments", "hidden": False}


def test_dismissing_an_empty_passage_composer_frees_the_action_for_a_document_comment():
    result = _review(
        """
        await settle();
        frameSays({ type: 'pub-select', exact: 'Alternatives', pending: true });
        nodes['rv-maction'].fire('click');
        frameSays({ type: 'pub-select-clear' });
        press('Escape');
        const afterDismiss = label();
        nodes['rv-maction'].fire('click');
        console.log(JSON.stringify({ afterDismiss, view: view() }));
        """
    )
    assert result == {"afterDismiss": "Add comment", "view": "composing-document"}


def test_reloading_the_frame_drops_a_pending_selection():
    result = _review(
        """
        await settle();
        frameSays({ type: 'pub-select', exact: 'Alternatives', pending: true });
        nodes['rv-live-go'].fire('click');
        console.log(JSON.stringify({ label: label() }));
        """
    )
    assert result == {"label": "Add comment"}
