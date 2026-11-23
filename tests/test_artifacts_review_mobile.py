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
  click() { if (!this.disabled) this.fire('click'); }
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
let topSelection = { isCollapsed: true, rangeCount: 0, toString: () => '' };
window.getSelection = () => topSelection;
const copied = [];
Object.defineProperty(global, 'navigator', { value: { clipboard: { writeText: (t) => { copied.push(t); return Promise.resolve(); } } }, configurable: true });
function chord(init) {
  const evt = { key: 'c', metaKey: true, ctrlKey: false, shiftKey: false, altKey: false, prevented: false,
    preventDefault() { this.prevented = true; }, ...init };
  (windowListeners.keydown || []).forEach((f) => f(evt));
  return evt;
}
window.setTimeout = (f, ms) => { if (ms === 200) Promise.resolve().then(f); return 0; };
window.setInterval = () => 0;
let stored = global.SEED || [];
const posts = [];
const bodies = [];
function keyOn(node, init) {
  const evt = { key: 'Enter', metaKey: true, ctrlKey: false, shiftKey: false, altKey: false, defaultPrevented: false,
    preventDefault() { this.defaultPrevented = true; }, stopPropagation() {}, target: node, ...init };
  (node.listeners.keydown || []).forEach((f) => f(evt));
  (windowListeners.keydown || []).forEach((f) => f(evt));
  return evt;
}
global.fetch = (url, init) => {
  const method = (init && init.method) || 'GET';
  if (method === 'POST') { posts.push(url); bodies.push(init.body); }
  if (method === 'GET' && url.includes('/comments/mentionable')) {
    return Promise.resolve({ ok: true, status: 200, text: () => Promise.resolve(JSON.stringify({ data: [{ user_id: 'u2', name: 'Alice', email: 'alice@example.com' }] })) });
  }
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


def _load(path: Path) -> str:
    return f"require('vm').runInThisContext(require('fs').readFileSync({json.dumps(str(path))}, 'utf8'));\n"


def _review(body: str, flow: bool = False, seed: list | None = None) -> dict:
    flag = "script.setAttribute('data-comment-flow', '1');\n" if flow else ""
    script = f"global.SEED = {json.dumps(seed or [])};\n" + _REVIEW_HARNESS + flag + _load(REVIEW_JS) + "\n(async () => {\n" + body + "\n})();\n"
    out = subprocess.run([_node(), "-e", script], capture_output=True, text=True, timeout=30, check=False)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout.strip().splitlines()[-1])


def _helper(body: str) -> dict:
    script = _HELPER_HARNESS + _load(HELPER_JS) + "\n" + body + "\n"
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
    assert result == {"before": "Comment", "after": "Comment", "view": "reading",
                      "composerHidden": True, "focused": 0, "actionHidden": False}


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
    assert result == {"afterClear": "Comment", "view": "composing-passage", "quote": "Alternatives"}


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
    assert result == {"view": "reading", "draft": "", "label": "Comment"}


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


def test_a_repeated_anchor_report_keeps_the_threads_in_place():
    result = _review(
        """
        stored = [{ id: 'tA', mine: false, body: 'q', kind: 'passage', selector: { exact: 'Alt' }, status: 'open',
                    version_number: 3, replies: [] }];
        await settle();
        frameSays({ type: 'pub-anchored', tids: ['tA'] });
        const before = nodes['rv-thread-tA'];
        frameSays({ type: 'pub-anchored', tids: ['tA'], translated: { tA: 'en' } });
        const same = nodes['rv-thread-tA'] === before;
        frameSays({ type: 'pub-anchored', tids: [] });
        console.log(JSON.stringify({ same, redrawn: nodes['rv-thread-tA'] !== before }));
        """
    )
    assert result == {"same": True, "redrawn": True}


def test_showing_a_new_version_keeps_the_frame_language():
    result = _review(
        """
        await settle();
        nodes['rv-frame'].src = 'https://reader.example.com/p/shrA/review/frame?v=2&lang=en';
        nodes['rv-live-go'].fire('click');
        const kept = nodes['rv-frame'].src;
        nodes['rv-frame'].src = 'https://reader.example.com/p/shrA/review/frame?x=?&lang=cs';
        nodes['rv-live-go'].fire('click');
        const odd = nodes['rv-frame'].src;
        const dropped = [];
        for (const src of ['?v=2&lang=%3Cx%3E', '?v=2&lang=%', '?v=2&lang=en&lang=cs', '?v=2#x?lang=en',
                           '?lang=en?bad', '?lang=en&%6Cang=cs']) {
          nodes['rv-frame'].src = 'https://reader.example.com/p/shrA/review/frame' + src;
          nodes['rv-live-go'].fire('click');
          dropped.push(nodes['rv-frame'].src);
        }
        console.log(JSON.stringify({ kept, odd, dropped }));
        """
    )
    assert result["kept"] == "/p/shrA/review/frame?v=3&lang=en"
    assert result["odd"] == "/p/shrA/review/frame?v=3&lang=cs"
    assert result["dropped"] == ["/p/shrA/review/frame?v=3"] * 6


def test_the_count_button_reflects_the_thread_count():
    result = _review(
        """
        stored = [{ id: 'tA', body: 'q', kind: 'document', status: 'open', version_number: 3, replies: [] }];
        await settle();
        console.log(JSON.stringify({ count: nodes['rv-mcount'].textContent }));
        """
    )
    assert result == {"count": "1 comment"}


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
    assert result == {"afterDismiss": "Comment", "view": "composing-document"}


def test_reloading_the_frame_drops_a_pending_selection():
    result = _review(
        """
        await settle();
        frameSays({ type: 'pub-select', exact: 'Alternatives', pending: true });
        nodes['rv-live-go'].fire('click');
        console.log(JSON.stringify({ label: label() }));
        """
    )
    assert result == {"label": "Comment"}


def test_helper_reports_the_selected_text_up_to_the_copy_limit():
    result = _helper(
        """
        sent.length = 0;
        select(6, 11);
        fireDocument('mouseup');
        runTimers();
        const short = sent[0];
        sent.length = 0;
        current = { isCollapsed: false, rangeCount: 1, toString: () => 'x'.repeat(150000),
          getRangeAt: () => ({ startContainer: textNode, startOffset: 6, endContainer: textNode, endOffset: 11 }) };
        fireDocument('mouseup');
        runTimers();
        console.log(JSON.stringify({ short: short.text, exact: short.exact, longLength: sent[0].text.length,
          longExact: sent[0].exact }));
        """
    )
    assert result == {"short": "brave", "exact": "brave", "longLength": 100000, "longExact": "brave"}


def _flow_desktop(body: str, flow: bool = True, seed: list | None = None) -> dict:
    return _review("mobile = false;\nawait settle();\n" + body, flow=flow, seed=seed)


def test_copy_shortcut_copies_the_selected_passage():
    long_text = "word " * 1000
    result = _flow_desktop(
        f"""
        frameSays({{ type: 'pub-select', exact: {json.dumps(long_text)}, text: {json.dumps(long_text)} }});
        const evt = chord({{}});
        const ctrl = chord({{ metaKey: false, ctrlKey: true }});
        const shifted = chord({{ shiftKey: true }});
        const other = chord({{ key: 'v' }});
        await settle();
        console.log(JSON.stringify({{ copied: copied.length, same: copied[0] === {json.dumps(long_text)},
          prevented: evt.prevented, ctrl: ctrl.prevented, shifted: shifted.prevented, other: other.prevented }}));
        """
    )
    assert result == {"copied": 2, "same": True, "prevented": True, "ctrl": True, "shifted": False, "other": False}


def test_copy_shortcut_keeps_a_selection_in_the_field():
    result = _flow_desktop(
        """
        frameSays({ type: 'pub-select', exact: 'whole passage', text: 'whole passage' });
        const field = nodes['rv-comment'];
        field.value = 'my own words';
        field.selectionStart = 3;
        field.selectionEnd = 6;
        document.activeElement = field;
        const inField = chord({});
        field.selectionStart = field.selectionEnd = 6;
        topSelection = { isCollapsed: false, rangeCount: 1, toString: () => 'a posted comment' };
        document.activeElement = null;
        const onPage = chord({});
        topSelection = { isCollapsed: true, rangeCount: 0, toString: () => '' };
        const collapsed = chord({});
        await settle();
        console.log(JSON.stringify({ inField: inField.prevented, onPage: onPage.prevented,
          collapsed: collapsed.prevented, copied }));
        """
    )
    assert result == {"inField": False, "onPage": False, "collapsed": True, "copied": ["whole passage"]}


@pytest.mark.parametrize(
    "setup, expected",
    [
        pytest.param(
            "frameSays({ type: 'pub-select', exact: 'whole passage' });",
            {"prevented": True, "copied": ["whole passage"]},
            id="no-text-from-the-frame-falls-back-to-the-quote",
        ),
        pytest.param(
            "frameSays({ type: 'pub-select', exact: 'whole passage', text: 'whole passage' });"
            "nodes['rv-doc-comment'].selectionStart = nodes['rv-doc-comment'].selectionEnd = 0;"
            "document.activeElement = nodes['rv-doc-comment'];",
            {"prevented": False, "copied": []},
            id="another-comment-field-keeps-its-own-copy",
        ),
        pytest.param(
            "frameSays({ type: 'pub-select', exact: 'whole passage' });frameSays({ type: 'pub-select-clear' });",
            {"prevented": False, "copied": []},
            id="a-cleared-selection-copies-nothing",
        ),
    ],
)
def test_copy_shortcut_cases(setup, expected):
    result = _flow_desktop(
        setup
        + """
        const evt = chord({});
        await settle();
        console.log(JSON.stringify({ prevented: evt.prevented, copied }));
        """
    )
    assert result == expected


@pytest.mark.parametrize(
    "steps, report, expected",
    [
        pytest.param(
            "",
            "quote: nodes['rv-quote'].textContent, offer: nodes['rv-retarget'].hidden",
            {"quote": "second passage", "offer": True},
            id="an-empty-comment-moves",
        ),
        pytest.param(
            "nodes['rv-comment'].value = 'my note';",
            "refocused: nodes['rv-comment'].focused > before",
            {"refocused": True},
            id="a-locked-passage-keeps-the-focus-in-the-field",
        ),
        pytest.param(
            "nodes['rv-comment'].value = 'my note';",
            "quote: (nodes['rv-post'].click(), nodes['rv-retarget-go'].fire('click'), nodes['rv-quote'].textContent)",
            {"quote": "first passage"},
            id="moving-is-ignored-while-sending",
        ),
    ],
)
def test_selecting_a_second_passage(steps, report, expected):
    result = _flow_desktop(
        "frameSays({ type: 'pub-select', exact: 'first passage' });"
        + steps
        + "const before = nodes['rv-comment'].focused;"
        + "frameSays({ type: 'pub-select', exact: 'second passage' });"
        + "console.log(JSON.stringify({ "
        + report
        + " }));"
    )
    assert result == expected


def test_copy_button_copies_the_passage_and_reports_a_failure():
    result = _flow_desktop(
        """
        frameSays({ type: 'pub-select', exact: 'whole passage', text: 'whole  passage' });
        nodes['rv-copy-quote'].fire('click');
        await settle();
        const ok = { copied: copied.slice(), error: nodes['rv-composer-error'].hidden };
        Object.defineProperty(global, 'navigator', { value: { clipboard: { writeText: () => Promise.reject(new Error('no')) } }, configurable: true });
        nodes['rv-copy-quote'].fire('click');
        await settle();
        console.log(JSON.stringify({ ok, failedHidden: nodes['rv-composer-error'].hidden }));
        """
    )
    assert result == {"ok": {"copied": ["whole  passage"], "error": True}, "failedHidden": False}


def test_new_selection_keeps_the_passage_of_a_written_comment():
    result = _flow_desktop(
        """
        frameSays({ type: 'pub-select', exact: 'first passage' });
        nodes['rv-comment'].value = 'my note';
        frameSays({ type: 'pub-select', exact: 'second passage' });
        const kept = { quote: nodes['rv-quote'].textContent, offer: nodes['rv-retarget'].hidden,
          text: nodes['rv-comment'].value };
        const focusedBefore = nodes['rv-comment'].focused;
        nodes['rv-retarget-go'].fire('click');
        console.log(JSON.stringify({ kept, quote: nodes['rv-quote'].textContent, offer: nodes['rv-retarget'].hidden,
          text: nodes['rv-comment'].value, refocused: nodes['rv-comment'].focused > focusedBefore }));
        """
    )
    assert result == {
        "kept": {"quote": "first passage", "offer": False, "text": "my note"},
        "quote": "second passage",
        "offer": True,
        "text": "my note",
        "refocused": True,
    }


def test_clearing_the_selection_withdraws_the_offer_to_move_the_comment():
    result = _flow_desktop(
        """
        frameSays({ type: 'pub-select', exact: 'first passage' });
        nodes['rv-comment'].value = 'my note';
        frameSays({ type: 'pub-select', exact: 'second passage' });
        frameSays({ type: 'pub-select-clear' });
        console.log(JSON.stringify({ quote: nodes['rv-quote'].textContent, offer: nodes['rv-retarget'].hidden }));
        """
    )
    assert result == {"quote": "first passage", "offer": True}


def test_flow_off_leaves_selection_unchanged():
    result = _flow_desktop(
        """
        frameSays({ type: 'pub-select', exact: 'first passage', text: 'first passage' });
        nodes['rv-comment'].value = 'my note';
        frameSays({ type: 'pub-select', exact: 'second passage' });
        const evt = chord({});
        console.log(JSON.stringify({ quote: nodes['rv-quote'].textContent, prevented: evt.prevented, copied }));
        """,
        flow=False,
    )
    assert result == {"quote": "second passage", "prevented": False, "copied": []}


def test_copy_button_copies_the_shown_passage_after_the_selection_is_cleared():
    result = _flow_desktop(
        """
        frameSays({ type: 'pub-select', exact: 'whole passage', text: 'whole  passage' });
        frameSays({ type: 'pub-select-clear' });
        nodes['rv-copy-quote'].fire('click');
        await settle();
        console.log(JSON.stringify({ copied }));
        """
    )
    assert result == {"copied": ["whole  passage"]}


def test_copy_button_copies_the_shown_passage_not_the_offered_one():
    result = _flow_desktop(
        """
        frameSays({ type: 'pub-select', exact: 'first passage', text: 'first passage' });
        nodes['rv-comment'].value = 'my note';
        frameSays({ type: 'pub-select', exact: 'second passage', text: 'second passage' });
        nodes['rv-copy-quote'].fire('click');
        const shortcut = chord({});
        await settle();
        console.log(JSON.stringify({ copied, shortcut: shortcut.prevented }));
        """
    )
    assert result == {"copied": ["first passage", "second passage"], "shortcut": True}


def test_closing_the_composer_forgets_the_passage_for_the_shortcut():
    result = _flow_desktop(
        """
        frameSays({ type: 'pub-select', exact: 'whole passage' });
        nodes['rv-cancel'].fire('click');
        const evt = chord({});
        console.log(JSON.stringify({ prevented: evt.prevented, copied }));
        """
    )
    assert result == {"prevented": False, "copied": []}


def test_cmd_enter_posts_a_comment():
    result = _flow_desktop(
        """
        frameSays({ type: 'pub-select', exact: 'passage' });
        nodes['rv-comment'].value = 'one';
        keyOn(nodes['rv-comment'], {});
        await settle();
        const afterMeta = posts.length;
        frameSays({ type: 'pub-select', exact: 'passage' });
        nodes['rv-comment'].value = 'two';
        keyOn(nodes['rv-comment'], { metaKey: false, ctrlKey: true });
        await settle();
        const plain = keyOn(nodes['rv-comment'], { metaKey: false });
        nodes['rv-doc-comment'].value = 'doc';
        keyOn(nodes['rv-doc-comment'], {});
        await settle();
        console.log(JSON.stringify({ afterMeta, total: posts.length, plain: plain.defaultPrevented }));
        """
    )
    assert result == {"afterMeta": 1, "total": 3, "plain": False}


def test_cmd_enter_posts_a_reply():
    thread = {"id": "t1", "kind": "document", "status": "open", "body": "hi", "author": {"id": "u", "name": "U"},
              "created_at": "2026-01-01T00:00:00Z", "replies": [], "version_number": 3}
    result = _flow_desktop(
        """
        const box = nodes['rv-threads'].find((c) => c.tagName === 'TEXTAREA');
        box.hidden = false;
        box.value = 'a reply';
        keyOn(box, {});
        keyOn(box, {});
        await settle();
        console.log(JSON.stringify({ posts: posts.filter((u) => u.endsWith('/replies')).length }));
        """,
        seed=[thread],
    )
    assert result == {"posts": 1}


_OPEN_MENTIONS = """
        frameSays({ type: 'pub-select', exact: 'passage' });
        const box = nodes['rv-comment'];
        const popup = { removed: 0, remove() { this.removed += 1; } };
        let inserted = 0;
        box.parentNode = { insertBefore(node) { inserted += 1; node.remove = () => { popup.removed += 1; }; } };
        box.value = 'hello @a';
        box.selectionStart = box.selectionEnd = 8;
        box.fire('input');
        await settle();
"""


def test_cmd_enter_with_mentions_open_posts():
    result = _flow_desktop(
        _OPEN_MENTIONS
        + """
        const opened = inserted;
        keyOn(box, {});
        await settle();
        console.log(JSON.stringify({ opened, closed: popup.removed, posts: posts.length,
          sent: JSON.parse(bodies[0]) }));
        """
    )
    assert result["opened"] == 1 and result["closed"] == 1 and result["posts"] == 1
    assert result["sent"]["body"] == "hello @a" and result["sent"]["mentions"] == []


def test_cmd_enter_twice_posts_once():
    result = _flow_desktop(
        """
        frameSays({ type: 'pub-select', exact: 'passage' });
        nodes['rv-comment'].value = 'once';
        keyOn(nodes['rv-comment'], {});
        keyOn(nodes['rv-comment'], {});
        nodes['rv-doc-comment'].value = 'doc once';
        keyOn(nodes['rv-doc-comment'], {});
        keyOn(nodes['rv-doc-comment'], {});
        await settle();
        console.log(JSON.stringify({ posts: posts.length }));
        """
    )
    assert result == {"posts": 2}


def test_cmd_enter_does_nothing_with_the_flow_off():
    result = _flow_desktop(
        """
        frameSays({ type: 'pub-select', exact: 'passage' });
        nodes['rv-comment'].value = 'x';
        keyOn(nodes['rv-comment'], {});
        await settle();
        console.log(JSON.stringify({ posts: posts.length }));
        """,
        flow=False,
    )
    assert result == {"posts": 0}


def test_escape_closes_an_empty_composer():
    result = _flow_desktop(
        """
        frameSays({ type: 'pub-select', exact: 'passage' });
        const open = !nodes['rv-composer'].hidden;
        keyOn(nodes['rv-comment'], { key: 'Escape', metaKey: false });
        console.log(JSON.stringify({ open, closed: nodes['rv-composer'].hidden }));
        """
    )
    assert result == {"open": True, "closed": True}


def test_escape_keeps_a_written_comment():
    result = _flow_desktop(
        """
        frameSays({ type: 'pub-select', exact: 'passage' });
        nodes['rv-comment'].value = 'precious words';
        keyOn(nodes['rv-comment'], { key: 'Escape', metaKey: false });
        console.log(JSON.stringify({ open: !nodes['rv-composer'].hidden, text: nodes['rv-comment'].value }));
        """
    )
    assert result == {"open": True, "text": "precious words"}


def test_escape_with_mentions_open_only_closes_them():
    result = _flow_desktop(
        _OPEN_MENTIONS
        + """
        const opened = inserted;
        const evt = keyOn(box, { key: 'Escape', metaKey: false });
        console.log(JSON.stringify({ opened, closed: popup.removed, prevented: evt.defaultPrevented,
          open: !nodes['rv-composer'].hidden, text: box.value }));
        """
    )
    assert result == {"opened": 1, "closed": 1, "prevented": True, "open": True, "text": "hello @a"}


def test_escape_still_dismisses_the_mobile_view_and_keeps_the_draft():
    result = _review(
        """
        await settle();
        nodes['rv-maction'].fire('click');
        nodes['rv-doc-comment'].value = 'draft';
        const before = view();
        keyOn(nodes['rv-doc-comment'], { key: 'Escape', metaKey: false });
        console.log(JSON.stringify({ before, after: view(), text: nodes['rv-doc-comment'].value }));
        """,
        flow=True,
    )
    assert result == {"before": "composing-document", "after": "reading", "text": "draft"}


def test_a_clipboard_text_that_is_not_the_quote_is_not_copied():
    result = _flow_desktop(
        """
        frameSays({ type: 'pub-select', exact: 'whole passage', text: 'something else entirely' });
        chord({});
        nodes['rv-copy-quote'].fire('click');
        await settle();
        console.log(JSON.stringify({ copied }));
        """
    )
    assert result == {"copied": ["whole passage", "whole passage"]}


def test_a_long_quote_may_be_copied_as_its_longer_text_only_when_it_starts_with_it():
    long_text = "word " * 1000
    result = _flow_desktop(
        f"""
        frameSays({{ type: 'pub-select', exact: {json.dumps(long_text)}, text: {json.dumps(long_text + 'tail')} }});
        chord({{}});
        frameSays({{ type: 'pub-select', exact: {json.dumps(long_text)}, text: {json.dumps('x' + long_text)} }});
        chord({{}});
        await settle();
        console.log(JSON.stringify({{ lengths: copied.map((c) => c.length) }}));
        """
    )
    assert result == {"lengths": [5004, 2000]}


def test_copy_button_returns_the_focus_to_the_comment_field():
    result = _flow_desktop(
        """
        frameSays({ type: 'pub-select', exact: 'first passage' });
        nodes['rv-composer'].hidden = false;
        const before = nodes['rv-comment'].focused;
        nodes['rv-copy-quote'].fire('click');
        await settle();
        console.log(JSON.stringify({ refocused: nodes['rv-comment'].focused > before }));
        """
    )
    assert result == {"refocused": True}


def test_send_shortcut_ignores_an_empty_box_and_composition():
    result = _flow_desktop(
        """
        frameSays({ type: 'pub-select', exact: 'passage' });
        nodes['rv-comment'].value = '   ';
        const empty = keyOn(nodes['rv-comment'], {});
        nodes['rv-comment'].value = 'typing';
        const composing = keyOn(nodes['rv-comment'], { isComposing: true });
        await settle();
        console.log(JSON.stringify({ empty: empty.defaultPrevented, composing: composing.defaultPrevented,
          posts: posts.length }));
        """
    )
    assert result == {"empty": False, "composing": False, "posts": 0}
