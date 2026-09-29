"""`ask-helper.js` (the frame half of Ask Agnes selections) driven under
node against a scripted DOM — behaviour, not source substrings. The shim
fakes exactly what the helper touches: `document.currentScript` with its
`data-origin`, listeners on `document`/`window`, a tree walker over text
nodes, `getSelection`, elements with `closest`/`getBoundingClientRect`,
`createElement`, and `parent.postMessage`. Pinned: nothing is posted in Off
mode whatever the reader does; a click posts an `ask-pick` only in Pick
mode and a drag an `ask-region` only in Region mode; every mode message
from the parent is honoured and an unknown one means Off; the overlay
exists only in Region mode; and the capture never calls `fetch`,
`XMLHttpRequest` or reads a credential."""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
HELPER = ROOT / "app" / "web" / "static" / "artifacts" / "ask-helper.js"

_SHIM = r"""
const POSTED = [];
const NETWORK = [];
global.fetch = (...a) => { NETWORK.push(['fetch', a[0]]); throw new Error('fetch must never be called'); };
global.XMLHttpRequest = function () { NETWORK.push(['xhr']); throw new Error('xhr must never be used'); };
global.parent = { postMessage(m, origin) { POSTED.push({ m, origin }); } };
global.NodeFilter = { SHOW_TEXT: 4 };
global.Node = { DOCUMENT_POSITION_PRECEDING: 2 };
global.CSS = { escape: (s) => s };
class Rect { constructor(l, t, w, h) { this.left = l; this.top = t; this.width = w; this.height = h; this.right = l + w; this.bottom = t + h; this.x = l; this.y = t; } }
class El {
  constructor(tag, attrs, rect) {
    this.tagName = String(tag).toUpperCase(); this.nodeType = 1; this.nodeName = this.tagName; this.attrs = attrs || {};
    this.children = []; this.parentNode = null; this.rect = rect || new Rect(0, 0, 0, 0); this.listeners = {}; this.style = {};
    this.textContent = ''; this.innerText = '';
  }
  append(...kids) { kids.forEach((k) => { k.parentNode = this; this.children.push(k); }); return this; }
  appendChild(k) { this.append(k); return k; }
  remove() { if (this.parentNode) this.parentNode.children = this.parentNode.children.filter((c) => c !== this); this.parentNode = null; }
  contains(n) { while (n) { if (n === this) return true; n = n.parentNode; } return false; }
  getAttribute(k) { return k in this.attrs ? this.attrs[k] : null; }
  getAttributeNS(ns, k) { return this.getAttribute(k); }
  setAttribute(k, v) { this.attrs[k] = String(v); }
  hasAttribute(k) { return k in this.attrs; }
  matches(sel) { return sel.split(',').some((s) => { s = s.trim(); if (s.startsWith('[') ) return this.hasAttribute(s.slice(1, -1)); return this.tagName === s.toUpperCase(); }); }
  closest(sel) { let n = this; while (n && n.nodeType === 1) { if (n.matches(sel)) return n; n = n.parentNode; } return null; }
  getBoundingClientRect() { return this.rect; }
  querySelector() { return null; }
  querySelectorAll() { return []; }
  addEventListener(t, f) { (this.listeners[t] || (this.listeners[t] = [])).push(f); }
  setPointerCapture() {}
  compareDocumentPosition() { return 0; }
  get ownerSVGElement() { return null; }
}
const body = new El('body');
const card = new El('div', { 'data-agnes-query': 'kpis', 'data-agnes-key': 'mrr' }, new Rect(10, 10, 100, 50));
card.innerText = 'MRR $1.2M';
const textNode = { nodeType: 3, nodeValue: 'MRR $1.2M', parentNode: card };
body.append(card);
const DOC_LISTENERS = {};
const WIN_LISTENERS = {};
const CREATED = [];
global.document = {
  currentScript: { getAttribute: (k) => (k === 'data-origin' ? 'https://agnes.example.com' : null) },
  body, documentElement: body,
  addEventListener(t, f) { (DOC_LISTENERS[t] || (DOC_LISTENERS[t] = [])).push(f); },
  createTreeWalker() { let done = false; return { nextNode() { if (done) return null; done = true; return textNode; } }; },
  /* A scratch canvas reads back what was last drawn into it (the helper's
     blank check draws the source into one and samples the alpha). */
  createElement(tag) { const e = new El(tag); CREATED.push(e); if (tag === 'canvas') { e.width = 0; e.height = 0; e.getContext = () => ({ drawImage(src) { e._src = src; }, getImageData: () => (e._src && e._src.getContext ? e._src.getContext().getImageData() : { data: new Uint8Array(4096) }), fillRect() {} }); } return e; },
  createElementNS(ns, tag) { return new El(tag); },
  createRange() { return { selectNodeContents() {}, setStart() {}, setEnd() {}, getClientRects: () => [card.rect] }; },
  querySelectorAll(sel) { if (sel.indexOf('data-agnes-query') >= 0 || sel.indexOf('data-agnes-key') >= 0) return [card]; return []; },
  getElementById() { return null; },
  cookie: 'secret=1',
};
global.window = {
  addEventListener(t, f) { (WIN_LISTENERS[t] || (WIN_LISTENERS[t] = [])).push(f); },
  setTimeout: (f) => { f(); return 1; }, clearTimeout() {}, devicePixelRatio: 1,
  getSelection: () => ({ isCollapsed: false, rangeCount: 1, getRangeAt: () => ({ startContainer: textNode, startOffset: 0, endContainer: textNode, endOffset: 3 }), toString: () => 'MRR' }),
  getComputedStyle: () => ({ backgroundColor: '#fff', getPropertyValue: () => '' }),
};
global.localStorage = new Proxy({}, { get() { NETWORK.push(['localStorage']); return undefined; } });
function fire(target, type, ev) { (target[type] || []).forEach((f) => f(ev)); }
function parentSays(mode) { fire(WIN_LISTENERS, 'message', { data: { type: 'ask-mode', mode } }); }
function click(target) { fire(DOC_LISTENERS, 'click', { target, preventDefault() {}, stopImmediatePropagation() {}, composedPath: () => [target] }); }
function mouseup() { fire(DOC_LISTENERS, 'mouseup', {}); }
function overlay() { return body.children.find((c) => c.hasAttribute('data-agnes-ask-overlay')) || null; }
function drag(x0, y0, x1, y1) { const o = overlay(); if (!o) return false; fire(o.listeners, 'pointerdown', { clientX: x0, clientY: y0, pointerId: 1, preventDefault() {} }); fire(o.listeners, 'pointermove', { clientX: x1, clientY: y1 }); fire(o.listeners, 'pointerup', { clientX: x1, clientY: y1 }); return true; }
const tick = () => new Promise((r) => setImmediate(r));
async function settle() { for (let i = 0; i < 8; i++) await tick(); }
function types() { return POSTED.map((p) => p.m.type); }
function last() { return POSTED[POSTED.length - 1].m; }
"""


def _node(body: str) -> dict:
    node = shutil.which("node")
    if not node:
        pytest.skip("node not available")
    script = _SHIM + "\n" + HELPER.read_text() + "\n" + body
    out = subprocess.run([node, "-"], input=script, capture_output=True, text=True, check=False)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout.strip().splitlines()[-1])


def test_off_mode_posts_nothing_whatever_the_reader_does():
    out = _node(
        r"""
(async () => {
  const ready = types();
  mouseup(); click(card); await settle();
  const afterOff = types();
  parentSays('screenshot'); mouseup(); click(card); await settle();
  console.log(JSON.stringify({ ready, afterOff, afterUnknown: types(), overlay: !!overlay(), origins: POSTED.map((p) => p.origin) }));
})();
"""
    )
    assert out["ready"] == ["ask-ready"]
    assert out["afterOff"] == ["ask-ready"] and out["afterUnknown"] == ["ask-ready"]
    assert out["overlay"] is False
    assert out["origins"] == ["https://agnes.example.com"]


def test_each_capture_posts_only_in_its_own_mode_and_never_touches_the_network():
    out = _node(
        r"""
(async () => {
  parentSays('text'); click(card); await settle(); const clickInText = types();
  mouseup(); await settle(); const selectInText = POSTED[POSTED.length - 1].m;
  parentSays('pick'); mouseup(); await settle(); const mouseupInPick = types().length;
  click(card); const startedSync = last(); await settle(); const pick = last();
  parentSays('region'); click(card); mouseup(); await settle(); const clickInRegion = types().length;
  const hadOverlay = !!overlay();
  drag(0, 0, 200, 200); const regionStart = last(); await settle(); const region = last();
  drag(5, 5, 6, 6); await settle(); const tinyDrag = types().length;
  parentSays('off');
  console.log(JSON.stringify({ clickInText, selectInText, mouseupInPick, startedSync, pick, clickInRegion, hadOverlay, regionStart, region, tinyDrag,
    overlayAfterOff: !!overlay(), network: NETWORK, all: types() }));
})();
"""
    )
    assert out["clickInText"] == ["ask-ready"]
    assert out["selectInText"] == {"type": "ask-select", "exact": "MRR", "prefix": "", "suffix": " $1.2M"}
    assert out["mouseupInPick"] == 2
    # The capture is announced SYNCHRONOUSLY inside the click, before any image work.
    assert out["startedSync"]["type"] == "ask-capture-start" and out["startedSync"]["id"]
    assert out["pick"]["type"] == "ask-pick" and out["pick"]["capture_id"] == out["startedSync"]["id"]
    assert out["pick"]["text"] == "MRR $1.2M" and out["pick"]["query"] == "kpis" and out["pick"]["keys"] == ["mrr"]
    assert out["pick"]["image"] is None and out["pick"]["chart"] is None
    assert out["clickInRegion"] == 4 and out["hadOverlay"] is True
    assert out["regionStart"]["type"] == "ask-capture-start" and out["regionStart"]["id"] != out["startedSync"]["id"]
    assert out["region"]["type"] == "ask-region" and out["region"]["capture_id"] == out["regionStart"]["id"]
    assert out["region"]["rect"] == {"x": 0, "y": 0, "width": 200, "height": 200}
    assert (
        out["region"]["text"] == "MRR $1.2M"
        and out["region"]["queries"] == ["kpis"]
        and out["region"]["keys"] == ["mrr"]
    )
    assert out["region"]["images"] == [] and out["region"]["image_errors"] == []
    assert out["tinyDrag"] == 6
    assert out["overlayAfterOff"] is False
    assert out["network"] == []
    assert out["all"] == ["ask-ready", "ask-select", "ask-capture-start", "ask-pick", "ask-capture-start", "ask-region"]


def test_a_mode_turned_off_mid_capture_posts_nothing_and_escape_abandons_a_drag():
    out = _node(
        r"""
(async () => {
  parentSays('region');
  const o = overlay();
  fire(o.listeners, 'pointerdown', { clientX: 0, clientY: 0, pointerId: 1, preventDefault() {} });
  fire(WIN_LISTENERS, 'keydown', { key: 'Escape' });
  fire(o.listeners, 'pointerup', { clientX: 300, clientY: 300 });
  await settle();
  const afterEscape = types();
  parentSays('pick');
  /* The pick's image work is async; the parent turns the mode off before it lands. */
  const canvas = new El('canvas', {}, new Rect(0, 0, 10, 10)); canvas.width = 10; canvas.height = 10;
  canvas.getContext = () => ({ drawImage() {}, getImageData: () => ({ data: new Uint8Array(4096).fill(255) }) });
  canvas.toDataURL = () => 'data:image/png;base64,AAAA';
  body.append(canvas);
  click(canvas); parentSays('off'); await settle();
  console.log(JSON.stringify({ afterEscape, afterOffMidCapture: types() }));
})();
"""
    )
    assert out["afterEscape"] == ["ask-ready"]
    # The start was announced in the click; the result never followed.
    assert out["afterOffMidCapture"] == ["ask-ready", "ask-capture-start"]


def test_a_blank_or_tainted_canvas_yields_an_image_error_never_an_empty_picture():
    """A WebGL canvas without `preserveDrawingBuffer` reads back fully
    transparent; a tainted canvas throws on `toDataURL`. Both reach the
    parent as `image_error` from the closed vocabulary — the text and the
    binding still go — and neither escapes the capture as an exception."""
    out = _node(
        r"""
(async () => {
  parentSays('pick');
  function canvasWith(alpha, encode) {
    const c = new El('canvas', { 'data-agnes-query': 'q' }, new Rect(0, 0, 10, 10)); c.width = 10; c.height = 10;
    c.getContext = () => ({ drawImage() {}, getImageData: () => ({ data: new Uint8Array(4096).fill(alpha) }) });
    c.toDataURL = encode; body.append(c); return c;
  }
  click(canvasWith(0, () => 'data:image/png;base64,AAAA')); await settle();
  const blank = last();
  click(canvasWith(255, () => { throw new Error('SecurityError'); })); await settle();
  const tainted = last();
  click(canvasWith(255, () => 'data:image/png;base64,AAAA')); await settle();
  const fine = last();
  console.log(JSON.stringify({ blank: [blank.image, blank.image_error, blank.query], tainted: [tainted.image, tainted.image_error],
    fine: [fine.image, fine.image_error, fine.chart], n: POSTED.length }));
})();
"""
    )
    assert out["blank"] == [None, "blank", "q"]
    assert out["tainted"] == [None, "tainted"]
    assert out["fine"] == ["data:image/png;base64,AAAA", None, {"kind": "canvas"}]
    assert out["n"] == 7


def test_a_region_takes_only_the_words_inside_the_box_from_a_node_it_clips():
    """A paragraph the box clips one line of contributes only that line's
    words: word-level ranges per text node, measured against the box; a
    node needing more measurements than the per-capture budget is left out
    rather than taken whole."""
    out = _node(
        r"""
(async () => {
  /* A two-line paragraph: words 0..2 on line 1 (y 0..20), words 3..5 on line 2 (y 20..40). */
  const para = new El('p', {}, new Rect(0, 0, 300, 40));
  const value = 'alpha beta gamma delta epsilon zeta';
  const node = { nodeType: 3, nodeValue: value, parentNode: para };
  const words = []; const re = /\S+/g; let m; while ((m = re.exec(value))) words.push([m.index, m.index + m[0].length]);
  function rectFor(start) { const i = words.findIndex((w) => w[0] === start); return i < 3 ? new Rect(i * 60, 0, 60, 20) : new Rect((i - 3) * 60, 20, 60, 20); }
  let measured = 0;
  document.createTreeWalker = () => { let done = false; return { nextNode() { if (done) return null; done = true; return node; } }; };
  document.createRange = () => { let s = null; return { selectNodeContents() { s = null; }, setStart(n, off) { s = off; }, setEnd() {}, getClientRects() { if (s === null) return [para.rect]; measured += 1; return [rectFor(s)]; } }; };
  document.querySelectorAll = () => [];
  parentSays('region');
  drag(0, 20, 300, 40); await settle();
  const secondLine = last().text;
  drag(0, 0, 300, 20); await settle();
  const firstLine = last().text;
  drag(70, 0, 110, 40); await settle();
  const column = last().text;
  const before = measured;
  console.log(JSON.stringify({ secondLine, firstLine, column, measured: before }));
})();
"""
    )
    assert out["secondLine"] == "delta epsilon zeta"
    assert out["firstLine"] == "alpha beta gamma"
    assert out["column"] == "beta epsilon"
    assert out["measured"] == 18  # six words per capture, three captures — every word measured once


def test_a_node_over_the_measurement_budget_is_excluded_not_taken_whole():
    out = _node(
        r"""
(async () => {
  const para = new El('p', {}, new Rect(0, 0, 300, 40));
  const value = Array.from({ length: 2001 }, (_, i) => 'w' + i).join(' ');
  const node = { nodeType: 3, nodeValue: value, parentNode: para };
  const small = { nodeType: 3, nodeValue: 'tiny line', parentNode: para };
  document.createTreeWalker = () => { const q = [node, small]; return { nextNode() { return q.shift() || null; } }; };
  document.createRange = () => { let s = null; return { selectNodeContents() { s = null; }, setStart(n, off) { s = off; }, setEnd() {}, getClientRects() { return [para.rect]; } }; };
  document.querySelectorAll = () => [];
  parentSays('region');
  drag(0, 0, 300, 40); await settle();
  console.log(JSON.stringify({ text: last().text }));
})();
"""
    )
    # 2001 words exceed the 2000-measurement budget: that node is dropped; the small one, arriving after the budget is spent, too.
    assert out["text"] == ""
