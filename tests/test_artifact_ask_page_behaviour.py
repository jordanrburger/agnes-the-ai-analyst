"""`artifact_ask.js` driven under node against a scripted DOM, service and
fetch — behaviour, not source substrings (review round on PR C).

The page is an IIFE over `document.getElementById` and a `BuilderPreview`
service; the harness below fakes exactly that surface: elements that keep
children, classes, listeners and text; a `fetch` routed by URL; a preview
stub that records every call and exposes its pane state. What is pinned:
a frame message stages nothing while the page's Select mode is Off (the
mode check inside the frame runs in author-controlled code); messages from
another window or origin are ignored; a multi-select question keeps every
picked option and serialises them comma-joined; a companion refused by the
server offers "Start a new conversation", which drops the adoption; a
restore asks for THIS version's conversation, skips a row the server flags
`refused`, and reconnects an adopted session without sending.
"""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
PAGE = ROOT / "app" / "web" / "static" / "js" / "artifact_ask.js"
SPLITTER = ROOT / "app" / "web" / "static" / "js" / "grounded_selection.js"
PANEL = ROOT / "app" / "web" / "static" / "js" / "artifact_selection_panel.js"
HELPER = ROOT / "app" / "web" / "static" / "artifacts" / "ask-helper.js"


def _node(script: str) -> dict:
    node = shutil.which("node")
    if not node:
        pytest.skip("node not available")
    out = subprocess.run([node, "-"], input=script, capture_output=True, text=True, check=False)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout.strip().splitlines()[-1])


_HARNESS = r"""
global.window = global;
/* Node >= 21 ships a read-only `navigator`; define our own over it. */
Object.defineProperty(globalThis, 'navigator', { value: { userActivation: { isActive: true } }, configurable: true, writable: true });
global.location = { protocol: 'https:', host: 'agnes.test', assign(url) { NAV.push(url); } };
const NAV = [];
class El {
  constructor(tag) {
    this.tagName = String(tag).toUpperCase(); this.children = []; this.listeners = {}; this.attrs = {};
    this.dataset = {}; this.hidden = false; this.textContent = ''; this.className = ''; this.value = '';
    this.disabled = false; this.parentNode = null; this.scrollHeight = 0; this.scrollTop = 0; this.clientHeight = 0;
    const self = this;
    this.classList = {
      add(c) { if (!self.has(c)) self.className = (self.className + ' ' + c).trim(); },
      remove(c) { self.className = self.className.split(/\s+/).filter((x) => x && x !== c).join(' '); },
      toggle(c, on) { if (on === undefined) on = !self.has(c); on ? this.add(c) : this.remove(c); return on; },
      contains(c) { return self.has(c); },
    };
  }
  has(c) { return this.className.split(/\s+/).includes(c); }
  appendChild(c) { c.parentNode = this; this.children.push(c); return c; }
  replaceChildren() { this.children = []; }
  setAttribute(k, v) { this.attrs[k] = String(v); if (k === 'src') this.src = String(v); }
  getAttribute(k) { return this.attrs[k]; }
  addEventListener(t, f) { (this.listeners[t] || (this.listeners[t] = [])).push(f); }
  click() { (this.listeners.click || []).forEach((f) => f({ target: this })); }
  all() { return this.children.flatMap((c) => c instanceof El ? [c, ...c.all()] : []); }
  querySelectorAll(sel) { const cls = sel.replace(/^\./, ''); return this.all().filter((e) => e.has(cls)); }
  querySelector(sel) { return this.querySelectorAll(sel)[0] || null; }
  text() { return this.children.map((c) => c instanceof El ? c.text() : c.textContent).join('') || this.textContent; }
}
const IDS = {};
function el(id, tag) { const e = new El(tag || 'div'); e.id = id; IDS[id] = e; return e; }
const page = el('ask-page');
page.dataset = { artifactId: 'art1', ref: 'shr_cur', version: '2', readerUrl: 'https://hub.example.com/p/shr_cur',
  readerOrigin: 'https://hub.example.com', brand: 'Agnes', backUrl: '/artifacts/art1' };
const layout = new El('div'); layout.className = 'ask-layout'; page.appendChild(layout);
const toolbar = new El('div'); toolbar.className = 'ask-toolbar'; page.appendChild(toolbar);
const frame = el('ask-frame', 'iframe'); const POSTED = [];
frame.contentWindow = { postMessage(m) { POSTED.push(m); } };
['ask-frame-status', 'ask-transcript', 'ask-error', 'ask-selection', 'ask-selection-label', 'ask-selection-text', 'ask-selection-clear',
 'ask-selection-more', 'ask-selection-full', 'ask-selection-images',
 'ask-form', 'ask-composer', 'ask-send', 'ask-mode', 'ask-open-full', 'ask-open-full-btn', 'ask-new-conversation'].forEach((id) => el(id));
/* As the template ships them: the chip and the full-chat slot start hidden. */
IDS['ask-selection'].hidden = true; IDS['ask-open-full'].hidden = true;
global.document = {
  getElementById: (id) => IDS[id] || null,
  createElement: (tag) => new El(tag),
  createTextNode: (t) => ({ nodeType: 3, textContent: String(t) }),
  addEventListener() {},
};
const LISTENERS = {};
global.addEventListener = (t, f) => { (LISTENERS[t] || (LISTENERS[t] = [])).push(f); };
function message(data, over) {
  const ev = Object.assign({ source: frame.contentWindow, origin: 'null', data }, over || {});
  (LISTENERS.message || []).forEach((f) => f(ev));
}
/* A pick/region as the frame sends it: `ask-capture-start` during the
   gesture, then the result with the same capture_id. */
let CAP = 0;
function capture(data, over) {
  const id = 'cap' + (++CAP);
  message({ type: 'ask-capture-start', id }, over);
  message(Object.assign({ capture_id: id }, data), over);
}
function setMode(v) { IDS['ask-mode'].listeners.change.forEach((f) => f({ target: { name: 'ask-mode', value: v } })); }
/* The fetch surface the page uses, routed by URL; tests override ROUTES. */
const ROUTES = { sessions: [], messages: [], openFull: { status: 201, body: { id: 'new1', url: '/chat?session=new1' } },
  /* The paged messages route: `pages` maps a cursor ('' = first page) to
     {messages, next_cursor}; unset, ROUTES.messages is the single page. */
  pages: null, create: { status: 201, body: { id: 'fresh1', ws_url: '/api/chat/sessions/fresh1/stream?ticket=t1' } } };
const FETCHES = [];
global.fetch = async (url, init) => {
  FETCHES.push({ url, method: (init && init.method) || 'GET' });
  const reply = (status, body) => ({ ok: status >= 200 && status < 300, status, json: async () => body });
  if (url.indexOf('/embed-codes') >= 0) return reply(200, { codes: { '2': 'code-2' } });
  if (url.indexOf('/ticket') >= 0) return reply(201, { ws_url: '/api/chat/sessions/old1/stream?ticket=t2' });
  if (url.indexOf('/api/chat/sessions?profile=') === 0) return reply(200, ROUTES.sessions);
  if (url.indexOf('/open-in-full-chat') >= 0) return reply(ROUTES.openFull.status, ROUTES.openFull.body);
  if (url.indexOf('/messages') >= 0) {
    const m = /cursor=([^&]*)/.exec(url); const cursor = m ? decodeURIComponent(m[1]) : '';
    if (ROUTES.pages) return reply(200, ROUTES.pages[cursor] || { messages: [], next_cursor: null });
    return reply(200, { messages: ROUTES.messages, next_cursor: null });
  }
  if (url === '/api/chat/sessions' && init && init.method === 'POST') return reply(ROUTES.create.status, ROUTES.create.body);
  return reply(404, {});
};
/* The service, as the page sees it: state + recorded calls. */
const CALLS = [];
let previewOpts = null;
function blank() { return { session: null, msgs: [], busy: false, err: null, errKind: null, stream: '', question: null, approval: null }; }
global.BuilderPreview = function (opts) {
  previewOpts = opts;
  let state = blank();
  return {
    get state() { return state; },
    send(text, extra) { CALLS.push(['send', text, extra || null]); if (!state.session) state.session = { id: 'fresh1' }; state.msgs.push({ role: 'user', text }); return Promise.resolve(true); },
    adopt(s) { CALLS.push(['adopt', s.id]); state.session = s; },
    connect() { CALLS.push(['connect']); return Promise.resolve(true); },
    reset() { CALLS.push(['reset']); state = blank(); },
    answerQuestion(id, payload) { CALLS.push(['answerQuestion', id, payload]); state.question = null; return true; },
    decideApproval(id, d) { CALLS.push(['decideApproval', id, d]); return true; },
    close() { CALLS.push(['close']); },
  };
};
global.AgnesIssueMarkdown = { render: (t) => { const e = new El('div'); e.textContent = t; return e; } };
const tick = () => new Promise((r) => setTimeout(r, 0));
async function settle() { for (let i = 0; i < 6; i++) await tick(); }
function transcriptText() { return IDS['ask-transcript'].children.map((c) => c.text()).join('|'); }
"""


def _run(body: str, *, before: str = "") -> dict:
    return _node(
        _HARNESS + before + SPLITTER.read_text() + "\n" + PANEL.read_text() + "\n" + PAGE.read_text() + "\n" + body
    )


def test_a_frame_selection_is_staged_only_while_select_mode_is_on():
    """Select: Text is the DEFAULT (the PM found a page where highlighting
    did nothing until a toggle was flipped odd) — the frame is told so on
    `ask-ready` and a highlight stages a chip at once. Off still ignores
    every frame message, and the toggle turns it off and on again."""
    out = _run(
        r"""
(async () => {
  await settle();
  message({ type: 'ask-ready' });
  message({ type: 'ask-select', exact: 'grew 12 %', prefix: 'the US ', suffix: ' year' });
  const defaultStaged = { hidden: IDS['ask-selection'].hidden, text: IDS['ask-selection-text'].textContent };
  IDS['ask-selection-clear'].listeners.click[0]({});
  setMode('off');
  message({ type: 'ask-select', exact: 'something else' });
  const offStaged = !IDS['ask-selection'].hidden || IDS['ask-selection-text'].textContent !== '';
  setMode('text');
  message({ type: 'ask-select', exact: 'grew 12 %', prefix: 'the US ', suffix: ' year' });
  const onStaged = { hidden: IDS['ask-selection'].hidden, text: IDS['ask-selection-text'].textContent };
  setMode('off');
  message({ type: 'ask-select', exact: 'something else' });
  console.log(JSON.stringify({ defaultStaged, offStaged, onStaged, afterOff: IDS['ask-selection-text'].textContent,
    modes: POSTED.filter((m) => m.type === 'ask-mode').map((m) => m.mode) }));
})();
"""
    )
    assert out["defaultStaged"] == {"hidden": False, "text": "grew 12 %"}, "Text is the default"
    assert out["offStaged"] is False, "Select: Off must stage nothing, whatever the frame posts"
    assert out["onStaged"] == {"hidden": False, "text": "grew 12 %"}
    # Off again: the frame's message is ignored, the earlier chip stays as staged.
    assert out["afterOff"] == "grew 12 %"
    # The `ask-ready` reply carries the default; then each toggle.
    assert out["modes"] == ["text", "off", "text", "off"]


def test_an_over_cap_text_selection_is_dropped_whole_never_trimmed():
    out = _run(
        r"""
(async () => {
  await settle(); setMode('text');
  message({ type: 'ask-select', exact: 'x'.repeat(2001) });
  const overExact = IDS['ask-selection-text'].textContent;
  message({ type: 'ask-select', exact: 'fine', prefix: 'p'.repeat(65) });
  const overPrefix = IDS['ask-selection-text'].textContent;
  message({ type: 'ask-select', exact: 'fine', suffix: 's'.repeat(65) });
  const overSuffix = IDS['ask-selection-text'].textContent;
  message({ type: 'ask-select', exact: '   ' });
  const blank = IDS['ask-selection-text'].textContent;
  message({ type: 'ask-select', exact: 'x'.repeat(2000), prefix: 'p'.repeat(64), suffix: 's'.repeat(64) });
  console.log(JSON.stringify({ overExact, overPrefix, overSuffix, blank, atCap: IDS['ask-selection-text'].textContent.length }));
})();
"""
    )
    assert out["overExact"] == "" and out["overPrefix"] == "" and out["overSuffix"] == "" and out["blank"] == ""
    assert out["atCap"] == 2000


def test_a_message_from_another_window_or_origin_is_ignored():
    out = _run(
        r"""
(async () => {
  await settle(); setMode('text');
  message({ type: 'ask-select', exact: 'forged' }, { source: {} });
  const otherSource = IDS['ask-selection-text'].textContent;
  message({ type: 'ask-select', exact: 'forged' }, { origin: 'https://evil.example.com' });
  const otherOrigin = IDS['ask-selection-text'].textContent;
  message({ type: 'ask-select', exact: 'real' }, { origin: 'https://hub.example.com' });
  console.log(JSON.stringify({ otherSource, otherOrigin, readerOrigin: IDS['ask-selection-text'].textContent }));
})();
"""
    )
    assert out["otherSource"] == "" and out["otherOrigin"] == ""
    assert out["readerOrigin"] == "real"


def test_a_staged_selection_rides_on_the_next_send_only():
    out = _run(
        r"""
(async () => {
  await settle(); setMode('text');
  message({ type: 'ask-select', exact: 'grew 12 %', prefix: 'a', suffix: 'b' });
  IDS['ask-composer'].value = 'Why?';
  IDS['ask-form'].listeners.submit[0]({ preventDefault() {} });
  await settle();
  IDS['ask-composer'].value = 'And then?';
  IDS['ask-form'].listeners.submit[0]({ preventDefault() {} });
  await settle();
  console.log(JSON.stringify({ sends: CALLS.filter((c) => c[0] === 'send'), chip: IDS['ask-selection'].hidden }));
})();
"""
    )
    assert out["sends"] == [
        ["send", "Why?", {"selection": {"exact": "grew 12 %", "prefix": "a", "suffix": "b"}}],
        ["send", "And then?", None],
    ]
    assert out["chip"] is True


def test_a_pick_or_region_is_staged_only_in_its_own_mode_as_a_text_only_chip():
    """Phase 3: the page's mode gates the KIND too — a pick while Select is
    Text stages nothing — and the chip is the panel's text-only description
    (excerpt, query, "chart image attached"), never the image itself."""
    out = _run(
        r"""
(async () => {
  await settle();
  const png = 'data:image/png;base64,' + 'A'.repeat(40);
  const pick = { type: 'ask-pick', text: 'Revenue ($k): DE = 210', query: 'revenue_by_region', keys: ['DE'],
    chart: { kind: 'chartjs', dataset: 'Revenue ($k)', label: 'DE', value: 210 }, image: png, image_error: null, section: 'Revenue' };
  const region = { type: 'ask-region', rect: { x: 1, y: 2, width: 300, height: 200 }, text: 'Costs stayed flat.',
    queries: ['kpis'], keys: [], images: [png], image_errors: ['blank'] };
  setMode('text');
  capture(pick); capture(region);
  const whileText = IDS['ask-selection-text'].textContent;
  setMode('pick');
  capture(region);
  const regionWhilePick = IDS['ask-selection-text'].textContent;
  capture(pick);
  const picked = { hidden: IDS['ask-selection'].hidden, label: IDS['ask-selection-label'].textContent, text: IDS['ask-selection-text'].textContent };
  capture(Object.assign({}, pick, { text: 'x'.repeat(2001) }));
  const overCap = IDS['ask-selection-text'].textContent;
  setMode('region');
  capture(region);
  const regioned = { label: IDS['ask-selection-label'].textContent, text: IDS['ask-selection-text'].textContent };
  IDS['ask-selection-clear'].click();
  console.log(JSON.stringify({ whileText, regionWhilePick, picked, overCap, regioned, cleared: IDS['ask-selection'].hidden,
    modes: POSTED.filter((m) => m.type === 'ask-mode').map((m) => m.mode) }));
})();
"""
    )
    assert out["whileText"] == "" and out["regionWhilePick"] == ""
    assert out["picked"] == {
        "hidden": False,
        "label": "Picked",
        "text": "Revenue ($k): DE = 210 · query: revenue_by_region · chart image attached · under “Revenue”",
    }
    # Over a cap: dropped whole, the earlier chip stays.
    assert out["overCap"] == out["picked"]["text"]
    assert out["regioned"] == {
        "label": "Region",
        "text": "Costs stayed flat. · queries: kpis · 1 chart image attached · 1 image unavailable",
    }
    assert "data:image" not in out["picked"]["text"] and "data:image" not in out["regioned"]["text"]
    assert out["cleared"] is True
    assert out["modes"] == ["text", "pick", "region"]


def test_the_chip_shows_the_staged_image_as_a_thumbnail_and_the_full_text_behind_a_toggle():
    """Consent: what rides with the question is on screen before Send — a
    thumbnail of every staged image (a data URL; the page CSP allows
    `img-src data:`) and, when the excerpt cuts the text, a toggle that
    reveals all of it. A message arriving while the reader is not acting
    cannot replace the chip."""
    out = _run(
        r"""
(async () => {
  await settle(); setMode('pick');
  const png = 'data:image/png;base64,' + 'A'.repeat(40);
  capture({ type: 'ask-pick', text: 'T'.repeat(500), query: null, keys: [], chart: null, image: png, image_error: null, section: '' });
  const imgs = IDS['ask-selection-images'].children.map((c) => ({ tag: c.tagName, src: c.src, alt: c.attrs.alt }));
  const more = { hidden: IDS['ask-selection-more'].hidden, label: IDS['ask-selection-more'].textContent };
  const fullHidden = IDS['ask-selection-full'].hidden;
  IDS['ask-selection-more'].click();
  const expanded = { fullHidden: IDS['ask-selection-full'].hidden, full: IDS['ask-selection-full'].textContent.length, label: IDS['ask-selection-more'].textContent };
  IDS['ask-selection-more'].click();
  const collapsed = IDS['ask-selection-full'].hidden;
  navigator.userActivation.isActive = false;
  capture({ type: 'ask-pick', text: 'swapped', query: null, keys: [], chart: null, image: null, image_error: null, section: '' });
  const idleSwap = IDS['ask-selection-text'].textContent.slice(0, 5);
  navigator.userActivation.isActive = true;
  /* A result without a capture the reader started is refused outright. */
  message({ type: 'ask-pick', text: 'unannounced', query: null, keys: [], chart: null, image: null, image_error: null, section: '' });
  const unannounced = IDS['ask-selection-text'].textContent.slice(0, 5);
  capture({ type: 'ask-pick', text: 'short', query: null, keys: [], chart: null, image: null, image_error: null, section: '' });
  const shortMore = IDS['ask-selection-more'].hidden;
  const shortImgs = IDS['ask-selection-images'].children.length;
  console.log(JSON.stringify({ imgs, more, fullHidden, expanded, collapsed, idleSwap, unannounced, shortMore, shortImgs }));
})();
"""
    )
    assert out["imgs"] == [{"tag": "IMG", "src": "data:image/png;base64," + "A" * 40, "alt": "Staged chart image 1"}]
    assert out["more"] == {"hidden": False, "label": "Show all"} and out["fullHidden"] is True
    assert out["expanded"] == {"fullHidden": False, "full": 500, "label": "Show less"}
    assert out["collapsed"] is True
    assert out["idleSwap"] == "TTTTT" and out["unannounced"] == "TTTTT"
    assert out["shortMore"] is True and out["shortImgs"] == 0


def test_a_staged_pick_rides_on_send_with_its_kind_and_image_then_shows_as_a_quote():
    out = _run(
        r"""
(async () => {
  await settle(); setMode('pick');
  const png = 'data:image/png;base64,' + 'A'.repeat(40);
  capture({ type: 'ask-pick', text: 'Plain card', query: null, keys: [], chart: null, image: png, image_error: null, section: '' });
  IDS['ask-composer'].value = 'What is this?';
  IDS['ask-form'].listeners.submit[0]({ preventDefault() {} });
  await settle();
  const quotes = IDS['ask-transcript'].all().filter((e) => e.has('ask-msg__quote')).map((e) => e.textContent);
  console.log(JSON.stringify({ sends: CALLS.filter((c) => c[0] === 'send'), chip: IDS['ask-selection'].hidden, quotes }));
})();
"""
    )
    assert out["sends"] == [
        [
            "send",
            "What is this?",
            {
                "selection": {
                    "kind": "pick",
                    "text": "Plain card",
                    "query": None,
                    "keys": [],
                    "chart": None,
                    "image": "data:image/png;base64," + "A" * 40,
                    "image_error": None,
                    "section": "",
                }
            },
        ]
    ]
    assert out["chip"] is True
    assert out["quotes"] == ["Plain card · chart image attached"]


_SVC_BEFORE = r"""
/* Reach the page's pane state through the one thing it hands out: the
   service factory's return value. */
const _BP = global.BuilderPreview; let _svc = null;
global.BuilderPreview = function (opts) { _svc = _BP(opts); return _svc; };
function STATE() { return _svc.state; }
"""


def test_a_multi_select_question_keeps_every_picked_option():
    out = _run(
        r"""
(async () => {
  await settle();
  const st = STATE();
  st.question = { request_id: 'q1', questions: [
    { question: 'Which regions?', multiSelect: true, options: [{ label: 'US' }, { label: 'EU' }, { label: 'APAC' }] },
    { question: 'Which year?', options: [{ label: '2025' }, { label: '2026' }] },
  ] };
  previewOpts.onUpdate();
  const card = IDS['ask-transcript'].querySelector('.ask-card');
  const groups = card.querySelectorAll('.ask-card__opts');
  const opt = (g, label) => groups[g].querySelectorAll('.ask-card__opt').find((b) => b.textContent === label);
  opt(0, 'US').click(); opt(0, 'APAC').click(); opt(0, 'EU').click(); opt(0, 'APAC').click();
  opt(1, '2025').click(); opt(1, '2026').click();
  const pressed = groups.map((g) => g.querySelectorAll('.ask-card__opt').filter((b) => b.has('is-on')).map((b) => b.textContent));
  card.querySelectorAll('.btn-primary')[0].click();
  console.log(JSON.stringify({ pressed, answers: CALLS.filter((c) => c[0] === 'answerQuestion') }));
})();
""",
        before=_SVC_BEFORE,
    )
    assert out["pressed"] == [["US", "EU"], ["2026"]]
    assert out["answers"] == [
        ["answerQuestion", "q1", {"answers": {"Which regions?": "US, EU", "Which year?": "2026"}}]
    ]


def test_a_companion_refusal_offers_a_fresh_start_that_drops_the_adoption():
    out = _run(
        r"""
(async () => {
  await settle();
  const adopted = CALLS.filter((c) => c[0] === 'adopt' || c[0] === 'connect');
  const before = transcriptText();
  // A retryable failure: no fresh-start offer.
  const st = STATE(); st.err = 'The chat engine did not start in time.'; st.errKind = 'runner_not_ready';
  previewOpts.onUpdate();
  const plainOffer = IDS['ask-error'].querySelectorAll('.ask-start-over').length;
  // The server closed the conversation: the offer appears, and takes effect.
  st.err = 'This conversation is closed — you no longer have access, or chat was turned off.'; st.errKind = 'companion_access';
  previewOpts.onUpdate();
  const offer = IDS['ask-error'].querySelector('.ask-start-over');
  offer.click();
  const after = { transcript: transcriptText(), session: STATE().session, err: STATE().err, resets: CALLS.filter((c) => c[0] === 'reset').length };
  IDS['ask-composer'].value = 'fresh question';
  IDS['ask-form'].listeners.submit[0]({ preventDefault() {} });
  await settle();
  console.log(JSON.stringify({ adopted, before, plainOffer, offered: !!offer, after, session: STATE().session }));
})();
""",
        before=_SVC_BEFORE
        + r"""
ROUTES.sessions = [{ id: 'old1', profile_context: { version: 2 } }];
ROUTES.messages = [{ role: 'user', content: 'earlier question' }, { role: 'assistant', content: 'earlier answer' }];
""",
    )
    assert out["adopted"] == [["adopt", "old1"], ["connect"]]
    assert "earlier question" in out["before"] and "earlier answer" in out["before"]
    assert out["plainOffer"] == 0
    assert out["offered"] is True
    assert out["after"] == {"transcript": "", "session": None, "err": None, "resets": 1} or (
        out["after"]["session"] is None and out["after"]["resets"] == 1 and "earlier" not in out["after"]["transcript"]
    )
    # The next send starts a fresh session rather than the refused one.
    assert out["session"] == {"id": "fresh1"}


def test_restore_asks_for_this_versions_conversation_and_skips_a_refused_row():
    out = _run(
        r"""
(async () => {
  await settle();
  console.log(JSON.stringify({ finder: FETCHES.filter((f) => f.url.indexOf('/api/chat/sessions?profile=') === 0).map((f) => f.url),
    adopted: CALLS.filter((c) => c[0] === 'adopt'), transcript: transcriptText() }));
})();
""",
        before=_SVC_BEFORE
        + r"""
ROUTES.sessions = [{ id: 'old1', profile_context: { version: 2, refused: 'companion_pin_changed' } }];
ROUTES.messages = [{ role: 'user', content: 'earlier question' }];
""",
    )
    assert out["finder"] == ["/api/chat/sessions?profile=artifact-companion&subject=shr_cur&version=2"]
    assert out["adopted"] == []
    assert "earlier question" not in out["transcript"]


def test_a_restored_grounded_row_shows_the_quote_chip_and_the_question():
    from app.chat.artifact_selection import GroundedSelection, Selection, render_grounded

    block = render_grounded(
        GroundedSelection(Selection("grew 12 %", "the US ", " year"), version=2, verified=True, occurrences=1),
        "Why did it grow?",
    )
    out = _run(
        r"""
(async () => {
  await settle();
  const rows = IDS['ask-transcript'].children.map((c) => ({ cls: c.className, quote: (c.querySelector('.ask-msg__quote') || {}).textContent || null, text: c.text() }));
  console.log(JSON.stringify(rows));
})();
""",
        before="const BLOCK = "
        + json.dumps(block)
        + ";\n"
        + r"""
ROUTES.sessions = [{ id: 'old1', profile_context: { version: 2 } }];
ROUTES.messages = [{ role: 'user', content: BLOCK }, { role: 'assistant', content: 'Because.' }];
""",
    )
    assert out[0]["quote"] == "grew 12 %"
    assert "Why did it grow?" in out[0]["text"] and "UNTRUSTED" not in out[0]["text"]
    assert out[1]["quote"] is None and "Because." in out[1]["text"]


def test_open_in_full_chat_navigates_in_the_same_tab():
    out = _run(
        r"""
(async () => {
  await settle();
  IDS['ask-open-full-btn'].click();
  await settle();
  console.log(JSON.stringify({ posted: FETCHES.filter((f) => f.url.indexOf('/open-in-full-chat') >= 0), nav: NAV, slotHidden: IDS['ask-open-full'].hidden }));
})();
""",
        before=_SVC_BEFORE
        + r"""
ROUTES.sessions = [{ id: 'old1', profile_context: { version: 2 } }];
""",
    )
    assert out["posted"] == [{"url": "/api/chat/sessions/old1/open-in-full-chat", "method": "POST"}]
    assert out["nav"] == ["/chat?session=new1"]
    assert out["slotHidden"] is False


def test_open_in_full_chat_refusals_read_as_plain_copy_never_the_raw_kind():
    """Found live: "Could not open this conversation in full chat
    (concurrency_cap)." A known kind gets a sentence the reader can act on;
    the raw kind in parentheses is kept only for an unknown one."""
    out = _run(
        r"""
(async () => {
  await settle();
  const seen = [];
  for (const [status, body] of [
    [429, { detail: { kind: 'concurrency_cap', hint: 'user x has 3 active sessions; cap = 3', open: 3, cap: 3 } }],
    [409, { detail: { error: 'companion_busy' } }],
    [409, { detail: { error: 'artifact_chat_disabled' } }],
    [500, { detail: { error: 'something_else' } }],
  ]) {
    ROUTES.openFull = { status, body };
    IDS['ask-open-full-btn'].click();
    await settle();
    seen.push({ text: IDS['ask-error'].text(), hidden: IDS['ask-error'].hidden, btn: IDS['ask-open-full-btn'].disabled });
  }
  console.log(JSON.stringify({ seen, nav: NAV }));
})();
""",
        before=_SVC_BEFORE
        + r"""
ROUTES.sessions = [{ id: 'old1', profile_context: { version: 2 } }];
""",
    )
    assert out["nav"] == []
    texts = [s["text"] for s in out["seen"]]
    assert texts[0] == "You have too many conversations running at once. Close one (or wait a minute) and try again."
    assert "concurrency_cap" not in texts[0]
    assert "still being written" in texts[1] and "companion_busy" not in texts[1]
    assert texts[2].startswith("This conversation is closed")
    assert "(something_else)" in texts[3]
    assert all(not s["hidden"] and not s["btn"] for s in out["seen"])


# ---------------------------------------------------------------------------
# ask-helper.js: a selection across table cells still gets its context
# ---------------------------------------------------------------------------


def _locate_loose() -> str:
    src = HELPER.read_text()
    start = src.index("  function locateLoose(text, needle) {")
    end = src.index('  document.addEventListener("mouseup"')
    return src[start:end]


def test_the_helper_locates_a_cell_selection_ignoring_whitespace():
    """`selection.toString()` puts a tab between cells and a newline between
    rows where the flattened text nodes have nothing; the loose locate maps
    the browser's string back onto the flattened text so the quote AND its
    prefix/suffix are sliced from the string the server checks."""
    out = _node(
        _locate_loose()
        + r"""
const flat = "RegionRevenueUS1,200EU800Total: 2,000";
const hit = locateLoose(flat, "US\t1,200\nEU\t800\n");
const miss = locateLoose(flat, "nowhere");
const blank = locateLoose(flat, " \n\t");
console.log(JSON.stringify({ hit, sliced: hit && flat.slice(hit.start, hit.end), prefix: hit && flat.slice(Math.max(0, hit.start - 5), hit.start), miss, blank }));
"""
    )
    assert out["sliced"] == "US1,200EU800"
    assert out["prefix"] == "venue"
    assert out["miss"] is None and out["blank"] is None


# ---------------------------------------------------------------------------
# The REAL service under the page: what the reader sees after a reload
# ---------------------------------------------------------------------------

PREVIEW = ROOT / "app" / "web" / "static" / "js" / "components" / "builder_preview.js"

#: A scripted socket in place of the stub service: the page runs over the
#: real `builder_preview.js`, whose `open()` mints a ticket and attaches.
_REAL_SERVICE = r"""
const SOCKETS = [];
class FakeSocket {
  constructor(url) { this.url = url; this.readyState = 0; this.sent = []; SOCKETS.push(this); }
  send(s) { this.sent.push(JSON.parse(s)); }
  close() { this.readyState = 3; }
  open() { this.readyState = 1; this.onopen && this.onopen(); }
  frame(f) { this.onmessage && this.onmessage({ data: JSON.stringify(f) }); }
}
FakeSocket.OPEN = 1;
global.WebSocket = FakeSocket;
ROUTES.sessions = [{ id: 'old1', profile_context: { version: 2 } }];
ROUTES.messages = [{ role: 'user', content: 'earlier question' }, { role: 'assistant', content: 'earlier answer' }];
function controls() {
  return { composer: IDS['ask-composer'].disabled, send: IDS['ask-send'].disabled,
           openFull: IDS['ask-open-full-btn'].disabled, slotHidden: IDS['ask-open-full'].hidden };
}
"""


def _run_real(body: str, *, before: str = "") -> dict:
    return _node(
        _HARNESS
        + _REAL_SERVICE
        + PREVIEW.read_text()
        + "\n"
        + before
        + SPLITTER.read_text()
        + "\n"
        + PANEL.read_text()
        + "\n"
        + PAGE.read_text()
        + "\n"
        + body
    )


def test_reopening_a_completed_conversation_leaves_the_composer_usable():
    """The restore-only connection set `busy`
    while connecting and cleared it on `onopen` WITHOUT repainting, and the
    idle seat's `ready` repainted nothing either — so a reload after an
    answer left the composer, Send and "Open in full chat" disabled for
    good. Pinned on the RENDERED controls, not on the state."""
    out = _run_real(
        r"""
(async () => {
  await settle();
  const whileConnecting = controls();
  const ws = SOCKETS[0];
  ws.open(); await settle();
  const afterOpen = controls();
  ws.frame({ type: 'ready', turn_in_flight: false }); await settle();
  const afterReady = controls();
  console.log(JSON.stringify({ reconnected: !!ws && ws.url, sent: ws.sent, whileConnecting, afterOpen, afterReady,
    transcript: transcriptText() }));
})();
"""
    )
    assert out["reconnected"] == "wss://agnes.test/api/chat/sessions/old1/stream?ticket=t2"
    assert out["sent"] == [], "a restore-only connection sends no turn"
    assert out["whileConnecting"] == {"composer": True, "send": True, "openFull": True, "slotHidden": False}
    idle = {"composer": False, "send": False, "openFull": False, "slotHidden": False}
    assert out["afterOpen"] == idle, "the socket opening must repaint the idle controls"
    assert out["afterReady"] == idle
    assert "earlier question" in out["transcript"] and "earlier answer" in out["transcript"]


def test_a_mid_answer_reconnect_keeps_the_tokens_replayed_before_ready():
    """P2: `ChatManager._seat_sink` replays the turn's buffered token
    frames BEFORE the seat's `ready`; marking the restored turn busy must
    not discard that replayed prefix. Server ordering reproduced here:
    tokens, then `ready {turn_in_flight: true}`, then the rest of the
    answer."""
    out = _run_real(
        r"""
(async () => {
  await settle();
  const ws = SOCKETS[0]; ws.open(); await settle();
  ws.frame({ type: 'token', text: 'Beca' });
  ws.frame({ type: 'token', text: 'use ' });
  ws.frame({ type: 'ready', turn_in_flight: true }); await settle();
  const busyControls = controls();
  const streaming = transcriptText();
  ws.frame({ type: 'token', text: 'enterprise closed.' });
  ws.frame({ type: 'assistant_message', content: 'Because enterprise closed.' });
  ws.frame({ type: 'done' }); await settle();
  console.log(JSON.stringify({ busyControls, streaming, afterDone: controls(), transcript: transcriptText() }));
})();
"""
    )
    assert out["busyControls"] == {"composer": True, "send": True, "openFull": True, "slotHidden": False}
    assert "Because " in out["streaming"], "the replayed prefix must survive the ready frame"
    assert "Because enterprise closed." in out["transcript"]
    assert out["afterDone"] == {"composer": False, "send": False, "openFull": False, "slotHidden": False}


# ---------------------------------------------------------------------------
# The whole transcript is restored, and a failed send keeps
# the draft
# ---------------------------------------------------------------------------


def test_restore_walks_the_paged_messages_route_to_the_end():
    """The bare messages route answers the OLDEST rows of a long conversation
    and stops (500), so a companion past that bound restored its beginning
    and lost its tail. The page pages with `limit` + `next_cursor`."""
    out = _run(
        r"""
(async () => {
  await settle();
  console.log(JSON.stringify({ urls: FETCHES.filter((f) => f.url.indexOf('/messages') >= 0).map((f) => f.url),
    transcript: transcriptText() }));
})();
""",
        before=_SVC_BEFORE
        + r"""
ROUTES.sessions = [{ id: 'old1', profile_context: { version: 2 } }];
ROUTES.pages = {
  '': { messages: [{ role: 'user', content: 'first' }, { role: 'assistant', content: 'one' }], next_cursor: 'c1' },
  'c1': { messages: [{ role: 'user', content: 'second' }, { role: 'assistant', content: 'two' }], next_cursor: 'c2' },
  'c2': { messages: [{ role: 'user', content: 'third' }], next_cursor: null },
};
""",
    )
    assert out["urls"] == [
        "/api/chat/sessions/old1/messages?limit=500",
        "/api/chat/sessions/old1/messages?limit=500&cursor=c1",
        "/api/chat/sessions/old1/messages?limit=500&cursor=c2",
    ]
    assert out["transcript"].split("|") == ["first", "one", "second", "two", "third"]


def test_restore_is_bounded_and_says_so_when_it_stops_early():
    out = _run(
        r"""
(async () => {
  await settle();
  const rows = transcriptText().split('|');
  console.log(JSON.stringify({ pages: FETCHES.filter((f) => f.url.indexOf('/messages') >= 0).length, first: rows[0], count: rows.length, last: rows[rows.length - 1] }));
})();
""",
        before=_SVC_BEFORE
        + r"""
ROUTES.sessions = [{ id: 'old1', profile_context: { version: 2 } }];
/* An endless conversation: every page has a next one. */
ROUTES.pages = new Proxy({}, { get: (_, cursor) => ({ messages: [{ role: 'user', content: 'page ' + (cursor || '0') }], next_cursor: 'c' + ((parseInt(String(cursor).slice(1) || '0', 10)) + 1) }) });
""",
    )
    assert out["pages"] == 20, "bounded at MAX_RESTORE_PAGES"
    assert "longer than what can be shown" in out["first"]
    assert out["count"] == 21 and out["last"] == "page c19"


def test_a_send_that_cannot_start_a_session_keeps_the_draft_and_the_chip():
    """The composer used to be cleared the moment Send was pressed; a
    session creation the server refused (or a ticket that failed) then
    lost the question and the staged selection. Real service, scripted
    fetch: the creation answers 409."""
    out = _run_real(
        r"""
(async () => {
  await settle();
  setMode('text');
  message({ type: 'ask-select', exact: 'grew 12 %' });
  IDS['ask-composer'].value = 'Why did it grow?';
  IDS['ask-form'].listeners.submit[0]({ preventDefault() {} });
  await settle();
  const failed = { composer: IDS['ask-composer'].value, chip: IDS['ask-selection-text'].textContent, chipHidden: IDS['ask-selection'].hidden,
    err: STATE().err, busy: STATE().busy, sockets: SOCKETS.length };
  ROUTES.create.status = 201;
  IDS['ask-form'].listeners.submit[0]({ preventDefault() {} });
  await settle();
  const ws = SOCKETS[0]; ws.open(); await settle();
  console.log(JSON.stringify({ failed, sent: ws.sent, composer: IDS['ask-composer'].value, chipHidden: IDS['ask-selection'].hidden }));
})();
""",
        before=_SVC_BEFORE
        + r"""
ROUTES.sessions = [];
ROUTES.create = { status: 409, body: { detail: { error: 'artifact_chat_disabled' } } };
""",
    )
    assert out["failed"]["composer"] == "Why did it grow?"
    assert out["failed"]["chip"] == "grew 12 %" and out["failed"]["chipHidden"] is False
    assert out["failed"]["busy"] is False and out["failed"]["err"] and out["failed"]["sockets"] == 0
    # Once the creation works, the same draft and chip go out, and are cleared.
    assert len(out["sent"]) == 1 and isinstance(out["sent"][0].pop("client_msg_id"), str)
    assert out["sent"] == [
        {
            "type": "user_msg",
            "text": "Why did it grow?",
            "selection": {"exact": "grew 12 %", "prefix": "", "suffix": ""},
        }
    ]
    assert out["composer"] == "" and out["chipHidden"] is True


# ---------------------------------------------------------------------------
# provenance under an answer (#2983)
# ---------------------------------------------------------------------------
# The companion drew the raw ```sources fence as a code block and showed
# nothing about which artifact an answer was built from. The server's
# `sources` (per row on /messages, per frame live) now draws a "Sources:"
# line — the artifact's TITLE linked to the reader host, its version, and
# for live data the query and its "data as of" — and a bare id in the text
# that is one of those sources becomes the same titled link. The title is
# author text and is set as text only.

_ARTIFACT_CLAIM = {
    "kind": "artifact",
    "ref": "PuPZvpKxgXUJ6EZCa7TnM3O5",
    "verified": True,
    "title": '<img src=x onerror=alert(1)> "Infra cost"',
    "url": "https://hub.example.com/p/shr_cur",
    "share_id": "shr_cur",
    "version": 2,
    "query": None,
    "refreshed_at": None,
}


def test_a_restored_answer_shows_its_artifact_sources_and_hides_the_fence():
    out = _run(
        r"""
(async () => {
  await settle();
  const rows = IDS['ask-transcript'].children.map((c) => ({
    text: c.text(),
    sources: c.querySelectorAll('.ask-msg__source').map((s) => {
      const l = s.querySelector('.ask-msg__source-title');
      return { text: s.text(), link: l ? { tagName: l.tagName, href: l.href, textContent: l.textContent } : null };
    }),
    imgs: c.all().filter((e) => e.tagName === 'IMG').length,
  }));
  console.log(JSON.stringify(rows));
})();
""",
        before=r"""
ROUTES.sessions = [{ id: 'old1', profile_context: { version: 2 } }];
ROUTES.messages = [
  { role: 'user', content: 'What does it show?' },
  { role: 'assistant', content: 'Costs rose (`PuPZvpKxgXUJ6EZCa7TnM3O5`, version 2).\n\n```sources\nartifact: PuPZvpKxgXUJ6EZCa7TnM3O5\n```\n',
    sources: { declared: true, claims: [ """
        + json.dumps(_ARTIFACT_CLAIM)
        + r""", Object.assign({}, """
        + json.dumps(_ARTIFACT_CLAIM)
        + r""", { query: 'infra_cost', refreshed_at: '2026-09-28T10:00:00Z' }) ] } },
];
""",
    )
    answer = out[1]
    assert "```sources" not in answer["text"] and "artifact: PuPZ" not in answer["text"], "the fence is chrome"
    assert "Costs rose" in answer["text"]
    assert len(answer["sources"]) == 2
    doc, query = answer["sources"]
    assert doc["link"]["tagName"] == "A" and doc["link"]["href"] == "https://hub.example.com/p/shr_cur"
    assert doc["link"]["textContent"] == '<img src=x onerror=alert(1)> "Infra cost"', "the title is text"
    assert answer["imgs"] == 0
    assert "v2" in doc["text"]
    assert "infra_cost" in query["text"] and "data as of" in query["text"]


def test_an_answer_without_artifact_sources_draws_no_sources_line():
    out = _run(
        r"""
(async () => {
  await settle();
  console.log(JSON.stringify(IDS['ask-transcript'].children.map((c) => c.querySelectorAll('.ask-msg__sources').length)));
})();
""",
        before=r"""
ROUTES.sessions = [{ id: 'old1', profile_context: { version: 2 } }];
ROUTES.messages = [{ role: 'assistant', content: 'Hello.', sources: { declared: false, claims: [] } }, { role: 'assistant', content: 'Hi.' }];
""",
    )
    assert out == [0, 0]


_CODE_RENDER = r"""
/* A renderer that emits inline code the way the real one does, so the
   bare-id safety net has something to inspect. */
global.AgnesIssueMarkdown = { render: (t) => {
  const root = new El('div');
  t.split(/(`[^`]+`)/).forEach((seg) => {
    if (seg.startsWith('`')) {
      const c = new El('code'); c.className = 'code'; c.textContent = seg.slice(1, -1);
      c.replaced = null; c.replaceWith = (n) => { c.replaced = n; };
      root.appendChild(c);
    } else if (seg) { root.appendChild(document.createTextNode(seg)); }
  });
  return root;
} };
"""

_HOSTILE_IDS = ["constructor", "toString", "__proto__", "hasOwnProperty", "valueOf"]


def test_a_bare_id_becomes_a_titled_link_but_object_prototype_names_never_do():
    """Review on PR E: `byId` was a plain object, so inline code reading
    `constructor` or `__proto__` resolved to a prototype member and became
    an "Untitled artifact" link on every answer. A Map has no prototype to
    fall through to; and with no claims at all nothing is touched."""
    content = "See " + ", ".join(f"`{h}`" for h in _HOSTILE_IDS) + " and `PuPZvpKxgXUJ6EZCa7TnM3O5`."
    out = _run(
        r"""
(async () => {
  await settle();
  const rows = IDS['ask-transcript'].children.map((c) => c.all().filter((e) => e.tagName === 'CODE').map((e) => ({
    text: e.textContent, replaced: e.replaced ? { tag: e.replaced.tagName, text: e.replaced.textContent, href: e.replaced.href } : null })));
  console.log(JSON.stringify(rows));
})();
""",
        before=_CODE_RENDER
        + "ROUTES.sessions = [{ id: 'old1', profile_context: { version: 2 } }];\n"
        + "ROUTES.messages = ["
        + json.dumps(
            {"role": "assistant", "content": content, "sources": {"declared": False, "claims": [_ARTIFACT_CLAIM]}}
        )
        + ", "
        + json.dumps({"role": "assistant", "content": content})
        + "];\n",
    )
    with_claims, without_claims = out
    by_text = {c["text"]: c["replaced"] for c in with_claims}
    for hostile in _HOSTILE_IDS:
        assert by_text[hostile] is None, f"`{hostile}` must stay inline code"
    assert by_text["PuPZvpKxgXUJ6EZCa7TnM3O5"] == {
        "tag": "A",
        "text": '<img src=x onerror=alert(1)> "Infra cost"',
        "href": "https://hub.example.com/p/shr_cur",
    }
    assert all(c["replaced"] is None for c in without_claims), "no claims, nothing touched"


def test_a_live_answer_shows_its_artifact_sources():
    """The live path: a reply the service pushed with the frame's `sources`
    (see test_builder_preview_frames.py for the service's half) is drawn
    with the same Sources line a restored row gets."""
    out = _run(
        r"""
(async () => {
  await settle();
  const st = previewOpts && IDS['ask-composer'] ? null : null;
  const preview = PREVIEW_INSTANCE;
  preview.state.msgs.push({ role: 'assistant', text: 'Costs rose (`PuPZvpKxgXUJ6EZCa7TnM3O5`).\n\n```sources\nartifact: x\n```', sources: { declared: true, claims: [CLAIM] } });
  previewOpts.onUpdate();
  const rows = IDS['ask-transcript'].children.map((c) => ({ text: c.text(), sources: c.querySelectorAll('.ask-msg__source').map((s) => s.text()) }));
  console.log(JSON.stringify(rows));
})();
""",
        before="const CLAIM = "
        + json.dumps(_ARTIFACT_CLAIM)
        + ";\n"
        + r"""
let PREVIEW_INSTANCE = null;
const _BP = global.BuilderPreview;
global.BuilderPreview = function (opts) { PREVIEW_INSTANCE = _BP(opts); return PREVIEW_INSTANCE; };
""",
    )
    (row,) = out
    assert "```sources" not in row["text"] and "Costs rose" in row["text"]
    assert len(row["sources"]) == 1 and "Infra cost" in row["sources"][0] and "v2" in row["sources"][0]


def test_a_refusal_after_a_reload_shows_the_limit_and_gives_the_draft_and_chip_back():
    """Found live: after a reload that adopted the companion session, a send
    the server refused before persisting it (a sender limit) left the
    composer cleared with nothing to show for it. Real service, scripted
    socket: restore → connect → send → the manager's `error` (daily_budget)
    and the route's nack (sender_limit, naming the submit). The error box
    reads the specific limit, the bubble that stood for the undelivered
    message is gone, the draft and the staged chip are back, and the
    composer is usable."""
    out = _run_real(
        r"""
(async () => {
  await settle();
  const ws = SOCKETS[0]; ws.open(); await settle();
  ws.frame({ type: 'ready', turn_in_flight: false }); await settle();
  setMode('text');
  message({ type: 'ask-select', exact: 'grew 12 %' });
  IDS['ask-composer'].value = 'Why did it grow?';
  IDS['ask-form'].listeners.submit[0]({ preventDefault() {} });
  await settle();
  const afterSend = { composer: IDS['ask-composer'].value, chipHidden: IDS['ask-selection'].hidden, transcript: transcriptText() };
  ws.frame({ type: 'error', kind: 'daily_budget', message: 'Daily spend cap of $10.00 reached. Try again tomorrow.' });
  ws.frame({ type: 'user_message_nack', client_msg_id: ws.sent[0].client_msg_id, reason: 'sender_limit' });
  await settle();
  console.log(JSON.stringify({ afterSend, sent: ws.sent.length, composer: IDS['ask-composer'].value,
    chip: IDS['ask-selection-text'].textContent, chipHidden: IDS['ask-selection'].hidden,
    transcript: transcriptText(), errBox: IDS['ask-error'].text(), errHidden: IDS['ask-error'].hidden,
    controls: controls() }));
})();
""",
        before=_SVC_BEFORE,
    )
    assert out["afterSend"]["composer"] == "" and out["afterSend"]["chipHidden"] is True
    assert "Why did it grow?" in out["afterSend"]["transcript"]
    assert out["sent"] == 1
    assert "Today's chat spending limit" in out["errBox"] and out["errHidden"] is False
    assert "earlier question" in out["transcript"] and "Why did it grow?" not in out["transcript"]
    assert out["composer"] == "Why did it grow?"
    assert out["chip"] == "grew 12 %" and out["chipHidden"] is False
    assert out["controls"] == {"composer": False, "send": False, "openFull": False, "slotHidden": False}


def test_a_turn_after_a_reload_renders_the_question_and_the_answer_after_the_restored_rows():
    """Real service, the paged messages route, a scripted socket: restore →
    connect → ready → send → the server's ack, tokens, answer and done. The
    question and the answer are drawn AFTER the restored rows, the stream is
    shown while it runs, and the controls come back. Pinned on the rendered
    transcript, not on the state."""
    out = _run_real(
        r"""
(async () => {
  await settle();
  const ws = SOCKETS[0]; ws.open(); await settle();
  ws.frame({ type: 'ready', turn_in_flight: false }); await settle();
  IDS['ask-composer'].value = 'Why did it grow?';
  IDS['ask-form'].listeners.submit[0]({ preventDefault() {} });
  await settle();
  const afterSend = { transcript: transcriptText(), composer: IDS['ask-composer'].value, sockets: SOCKETS.length, sent: ws.sent.length };
  ws.frame({ type: 'user_message_ack', client_msg_id: ws.sent[0].client_msg_id, message_id: 'm10' });
  ws.frame({ type: 'token', text: 'Because ' });
  ws.frame({ type: 'token', text: 'enterprise.' });
  await settle();
  const streaming = transcriptText();
  ws.frame({ type: 'assistant_message', content: 'Because enterprise.' });
  ws.frame({ type: 'done' });
  await settle();
  console.log(JSON.stringify({ afterSend, streaming, transcript: transcriptText(), controls: controls(), err: STATE().err, errHidden: IDS['ask-error'].hidden }));
})();
""",
        before=_SVC_BEFORE
        + r"""
ROUTES.messages = [];
ROUTES.pages = { '': { messages: [{ role: 'user', content: 'earlier question' }], next_cursor: 'c1' },
                 'c1': { messages: [{ role: 'assistant', content: 'earlier answer' }], next_cursor: null } };
""",
    )
    assert out["afterSend"] == {
        "transcript": "earlier question|earlier answer|Why did it grow?|Thinking…",
        "composer": "",
        "sockets": 1,
        "sent": 1,
    }, "the send rides the adopted session's socket and the question is drawn after the restored rows"
    assert out["streaming"] == "earlier question|earlier answer|Why did it grow?|Because enterprise."
    assert out["transcript"] == "earlier question|earlier answer|Why did it grow?|Because enterprise."
    assert out["controls"] == {"composer": False, "send": False, "openFull": False, "slotHidden": False}
    assert out["err"] is None and out["errHidden"] is True


def test_one_row_the_markdown_renderer_cannot_draw_does_not_blank_the_page():
    """`render()` empties the transcript before redrawing it; a row whose
    Markdown rendering throws used to leave it empty — no rows, no error
    box, controls never repainted — which reads exactly like "nothing
    happened". The bad row falls back to its plain text; everything else,
    the error box and the controls are drawn."""
    out = _run_real(
        r"""
(async () => {
  await settle();
  const ws = SOCKETS[0]; ws.open(); await settle();
  ws.frame({ type: 'ready', turn_in_flight: false }); await settle();
  IDS['ask-composer'].value = 'Why did it grow?';
  IDS['ask-form'].listeners.submit[0]({ preventDefault() {} });
  await settle();
  ws.frame({ type: 'assistant_message', content: 'BOOM <table>' });
  ws.frame({ type: 'done' });
  await settle();
  const afterAnswer = { transcript: transcriptText(), controls: controls() };
  ws.frame({ type: 'error', kind: 'engine_error', message: 'later failure' });
  await settle();
  console.log(JSON.stringify({ afterAnswer, transcript: transcriptText(), errBox: IDS['ask-error'].text(), errHidden: IDS['ask-error'].hidden, controls: controls() }));
})();
""",
        before=_SVC_BEFORE
        + r"""
global.AgnesIssueMarkdown = { render: (t) => { if (t.indexOf('BOOM') >= 0) throw new TypeError('renderer bug'); const e = new El('div'); e.textContent = t; return e; } };
""",
    )
    assert out["afterAnswer"]["transcript"] == "earlier question|earlier answer|Why did it grow?|BOOM <table>"
    assert out["afterAnswer"]["controls"] == {"composer": False, "send": False, "openFull": False, "slotHidden": False}
    assert out["transcript"] == "earlier question|earlier answer|Why did it grow?|BOOM <table>"
    assert "later failure" in out["errBox"] and out["errHidden"] is False


def test_new_conversation_drops_the_adoption_and_the_next_send_starts_a_fresh_session():
    """The page restores the reader's latest conversation for the version
    by design; "New conversation" is the way to start over without the
    server refusing the old one. Enabled once a conversation is adopted or
    started and no turn is in flight; it drops the adoption exactly as the
    refusal's "Start a new conversation" does — the old session is neither
    archived nor deleted — and the next Send creates a fresh companion."""
    out = _run_real(
        r"""
(async () => {
  await settle();
  const ws = SOCKETS[0]; ws.open(); await settle();
  ws.frame({ type: 'ready', turn_in_flight: false }); await settle();
  const btn = IDS['ask-new-conversation'];
  const adopted = { disabled: btn.disabled, transcript: transcriptText() };
  btn.click(); await settle();
  const afterNew = { disabled: btn.disabled, transcript: transcriptText(), session: STATE().session, openFullHidden: IDS['ask-open-full'].hidden,
    socketClosed: ws.readyState === 3 };
  IDS['ask-composer'].value = 'Start again';
  IDS['ask-form'].listeners.submit[0]({ preventDefault() {} });
  await settle();
  const ws2 = SOCKETS[SOCKETS.length - 1]; ws2.open(); await settle();
  const duringTurn = { disabled: btn.disabled };
  ws2.frame({ type: 'assistant_message', content: 'Fresh answer' }); ws2.frame({ type: 'done' }); await settle();
  console.log(JSON.stringify({ adopted, afterNew, created: FETCHES.filter((f) => f.url === '/api/chat/sessions' && f.method === 'POST').length,
    deletes: FETCHES.filter((f) => f.method === 'DELETE' || f.url.indexOf('archived') >= 0).length,
    sent: ws2.sent.map((f) => f.text), transcript: transcriptText(), duringTurn, after: { disabled: btn.disabled, session: STATE().session && STATE().session.id } }));
})();
""",
        before=_SVC_BEFORE,
    )
    assert out["adopted"] == {"disabled": False, "transcript": "earlier question|earlier answer"}
    assert out["afterNew"]["disabled"] is True and out["afterNew"]["session"] is None
    assert out["afterNew"]["openFullHidden"] is True and out["afterNew"]["socketClosed"] is True
    assert "Ask about what you see" in out["afterNew"]["transcript"] and "earlier" not in out["afterNew"]["transcript"]
    assert out["created"] == 1 and out["deletes"] == 0
    assert out["sent"] == ["Start again"]
    assert out["duringTurn"]["disabled"] is True
    assert out["transcript"] == "Start again|Fresh answer"
    assert out["after"] == {"disabled": False, "session": "fresh1"}


# ---------------------------------------------------------------------------
# Review round: restored rows with attached artifacts; staging needs a gesture
# ---------------------------------------------------------------------------


def _attached_row(question: str, grounded: bool = False) -> str:
    from app.chat.artifact_attachments import AttachedArtifact, render_attached
    from app.chat.artifact_selection import GroundedSelection, Selection, render_grounded

    inner = render_grounded(GroundedSelection(Selection("grew 12 %"), 2, True, 1), question) if grounded else question
    return render_attached([AttachedArtifact("shr_a", "art_a", 3, "Quarterly report <b>x</b>")], inner)


def test_a_restored_row_with_attached_artifacts_shows_chips_and_the_question_never_the_block():
    """A companion row can carry the "Attached artifacts" block (attachable
    from /chat, where companion rows are listed): restore splits it first —
    the chips as text, then the grounded quote if any, then the question —
    never the instruction lines, the fence or the JSON."""
    rows = [
        {"role": "user", "content": _attached_row("Summarize it.")},
        {"role": "assistant", "content": "Sure."},
        {"role": "user", "content": _attached_row("Why did it grow?", grounded=True)},
    ]
    out = _run(
        r"""
(async () => {
  await settle();
  const rows = IDS['ask-transcript'].children.map((c) => ({ text: c.text(), chips: c.querySelectorAll('.ask-msg__artifact').map((e) => e.text()),
    quote: c.querySelectorAll('.ask-msg__quote').map((e) => e.text()) }));
  console.log(JSON.stringify({ rows }));
})();
""",
        before=f"ROUTES.sessions = [{{ id: 'old1', profile_context: {{ version: 2 }} }}];\nROUTES.messages = {json.dumps(rows)};\n",
    )
    assert [r["chips"] for r in out["rows"]] == [
        ["Quarterly report <b>x</b> · v3"],
        [],
        ["Quarterly report <b>x</b> · v3"],
    ]
    assert out["rows"][2]["quote"] == ["grew 12 %"]
    for r in out["rows"]:
        assert "UNTRUSTED_ARTIFACT_CONTENT" not in r["text"] and "artifact_read" not in r["text"]
    assert out["rows"][0]["text"].endswith("Summarize it.") and out["rows"][2]["text"].endswith("Why did it grow?")


def test_a_frame_selection_is_staged_only_on_a_real_user_gesture():
    """Select: Text is the default, so the frame's `ask-select` is accepted
    while the mode is on — but the frame runs the author's code, which can
    post one at any moment and, since `stage()` replaces the chip, swap
    what the reader is about to send. Staging is gated on user activation
    (a highlight is a gesture; activation in the child frame propagates to
    this page): with `navigator.userActivation` supported, no activation
    means nothing is staged and nothing replaced; without support, the
    first selection stages and a later one never silently replaces it."""
    out = _run(
        r"""
(async () => {
  await settle();
  const activation = { isActive: false };
  Object.defineProperty(global, 'navigator', { value: { userActivation: activation }, configurable: true, writable: true });
  message({ type: 'ask-select', exact: 'forged while idle' });
  const idle = IDS['ask-selection-text'].textContent;
  activation.isActive = true;
  message({ type: 'ask-select', exact: 'grew 12 %' });
  const gesture = IDS['ask-selection-text'].textContent;
  activation.isActive = false;
  message({ type: 'ask-select', exact: 'swapped without a gesture' });
  const notSwapped = IDS['ask-selection-text'].textContent;
  activation.isActive = true;
  message({ type: 'ask-select', exact: 'replaced on a gesture' });
  const swappedOnGesture = IDS['ask-selection-text'].textContent;
  /* No support: the first selection stages; a second never replaces it. */
  Object.defineProperty(global, 'navigator', { value: {}, configurable: true, writable: true });
  IDS['ask-selection-clear'].listeners.click[0]({});
  message({ type: 'ask-select', exact: 'first without support' });
  const firstUnsupported = IDS['ask-selection-text'].textContent;
  message({ type: 'ask-select', exact: 'second without support' });
  const secondUnsupported = IDS['ask-selection-text'].textContent;
  console.log(JSON.stringify({ idle, gesture, notSwapped, swappedOnGesture, firstUnsupported, secondUnsupported }));
})();
"""
    )
    assert out["idle"] == ""
    assert out["gesture"] == "grew 12 %"
    assert out["notSwapped"] == "grew 12 %"
    assert out["swappedOnGesture"] == "replaced on a gesture"
    assert out["firstUnsupported"] == "first without support"
    assert out["secondUnsupported"] == "first without support"
