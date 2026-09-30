"""`ask-helper.js` (the frame half of Ask Agnes selections) driven under
node against a scripted DOM — behaviour, not source substrings. The shim
fakes exactly what the helper touches: `document.currentScript` with its
`data-origin`, listeners on `document`/`window`, a tree walker over text
nodes, `getSelection`, elements with `closest`/`getBoundingClientRect`,
`createElement`, and `parent.postMessage`. Pinned: nothing is posted in Off
mode whatever the reader does; a click posts an `ask-pick` only in Pick
mode and a drag an `ask-region` only in Region mode, each announced first
by a synchronous `ask-capture-start`; every mode message from the parent
is honoured and an unknown one means Off; the overlay exists only in
Region mode; and the capture never calls `fetch`, `XMLHttpRequest` or reads
a credential."""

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
global.document = {
  currentScript: { getAttribute: (k) => (k === 'data-origin' ? 'https://agnes.example.com' : null) },
  body, documentElement: body,
  addEventListener(t, f) { (DOC_LISTENERS[t] || (DOC_LISTENERS[t] = [])).push(f); },
  createTreeWalker() { let done = false; return { nextNode() { if (done) return null; done = true; return textNode; } }; },
  createElement(tag) { return new El(tag); },
  createRange() { return { selectNodeContents() {}, setStart() {}, setEnd() {}, getClientRects: () => [card.rect] }; },
  querySelectorAll(sel) { if (sel.indexOf('data-agnes-query') >= 0 || sel.indexOf('data-agnes-key') >= 0) return [card]; return []; },
  getElementById() { return null; },
  cookie: 'secret=1',
};
global.window = {
  addEventListener(t, f) { (WIN_LISTENERS[t] || (WIN_LISTENERS[t] = [])).push(f); },
  setTimeout: (f) => { f(); return 1; }, clearTimeout() {},
  getSelection: () => ({ isCollapsed: false, rangeCount: 1, getRangeAt: () => ({ startContainer: textNode, startOffset: 0, endContainer: textNode, endOffset: 3 }), toString: () => 'MRR' }),
};
global.localStorage = new Proxy({}, { get() { NETWORK.push(['localStorage']); return undefined; } });
function fire(target, type, ev) { (target[type] || []).forEach((f) => f(ev)); }
function parentSays(mode) { fire(WIN_LISTENERS, 'message', { data: { type: 'ask-mode', mode } }); }
function click(target) { fire(DOC_LISTENERS, 'click', { target, preventDefault() {}, stopImmediatePropagation() {}, composedPath: () => [target] }); }
function mouseup() { fire(DOC_LISTENERS, 'mouseup', {}); }
function overlay() { return body.children.find((c) => c.hasAttribute('data-agnes-ask-overlay')) || null; }
function drag(x0, y0, x1, y1) { const o = overlay(); if (!o) return false; fire(o.listeners, 'pointerdown', { clientX: x0, clientY: y0, pointerId: 1, preventDefault() {} }); fire(o.listeners, 'pointermove', { clientX: x1, clientY: y1 }); fire(o.listeners, 'pointerup', { clientX: x1, clientY: y1 }); return true; }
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
const ready = types();
mouseup(); click(card);
const afterOff = types();
parentSays('screenshot'); mouseup(); click(card);
console.log(JSON.stringify({ ready, afterOff, afterUnknown: types(), overlay: !!overlay(), origins: POSTED.map((p) => p.origin) }));
"""
    )
    assert out["ready"] == ["ask-ready"]
    assert out["afterOff"] == ["ask-ready"] and out["afterUnknown"] == ["ask-ready"]
    assert out["overlay"] is False
    assert out["origins"] == ["https://agnes.example.com"]


def test_each_capture_posts_only_in_its_own_mode_and_never_touches_the_network():
    out = _node(
        r"""
parentSays('text'); click(card); const clickInText = types();
mouseup(); const selectInText = last();
parentSays('pick'); mouseup(); const mouseupInPick = types().length;
click(card); const pick = last(); const startedSync = POSTED[POSTED.length - 2].m;
parentSays('region'); click(card); mouseup(); const clickInRegion = types().length;
const hadOverlay = !!overlay();
drag(0, 0, 200, 200); const region = last(); const regionStart = POSTED[POSTED.length - 2].m;
drag(5, 5, 6, 6); const tinyDrag = types().length;
parentSays('off');
console.log(JSON.stringify({ clickInText, selectInText, mouseupInPick, startedSync, pick, clickInRegion, hadOverlay, regionStart, region, tinyDrag,
  overlayAfterOff: !!overlay(), network: NETWORK, all: types() }));
"""
    )
    assert out["clickInText"] == ["ask-ready"]
    assert out["selectInText"] == {"type": "ask-select", "exact": "MRR", "prefix": "", "suffix": " $1.2M"}
    assert out["mouseupInPick"] == 2
    # The capture is announced SYNCHRONOUSLY inside the click, then the result follows with the same id.
    assert out["startedSync"]["type"] == "ask-capture-start" and out["startedSync"]["id"]
    assert out["pick"]["type"] == "ask-pick" and out["pick"]["capture_id"] == out["startedSync"]["id"]
    assert out["pick"]["text"] == "MRR $1.2M" and out["pick"]["query"] == "kpis" and out["pick"]["keys"] == ["mrr"]
    assert out["pick"]["chart"] is None
    assert "image" not in out["pick"] and "image_error" not in out["pick"]
    assert out["clickInRegion"] == 4 and out["hadOverlay"] is True
    assert out["regionStart"]["type"] == "ask-capture-start" and out["regionStart"]["id"] != out["startedSync"]["id"]
    assert out["region"]["type"] == "ask-region" and out["region"]["capture_id"] == out["regionStart"]["id"]
    assert out["region"]["rect"] == {"x": 0, "y": 0, "width": 200, "height": 200}
    assert (
        out["region"]["text"] == "MRR $1.2M"
        and out["region"]["queries"] == ["kpis"]
        and out["region"]["keys"] == ["mrr"]
    )
    assert out["region"]["queries_omitted"] == 0
    assert "images" not in out["region"] and "image_errors" not in out["region"]
    assert out["tinyDrag"] == 6
    assert out["overlayAfterOff"] is False
    assert out["network"] == []
    assert out["all"] == ["ask-ready", "ask-select", "ask-capture-start", "ask-pick", "ask-capture-start", "ask-region"]


def test_escape_abandons_a_drag_and_a_mode_switch_mid_region_posts_nothing():
    out = _node(
        r"""
parentSays('region');
const o = overlay();
fire(o.listeners, 'pointerdown', { clientX: 0, clientY: 0, pointerId: 1, preventDefault() {} });
fire(WIN_LISTENERS, 'keydown', { key: 'Escape' });
fire(o.listeners, 'pointerup', { clientX: 300, clientY: 300 });
const afterEscape = types();
/* The parent switches the mode while the region is being assembled. */
const realQSA = document.querySelectorAll;
document.querySelectorAll = (sel) => { parentSays('off'); return realQSA(sel); };
parentSays('region');
drag(0, 0, 200, 200);
console.log(JSON.stringify({ afterEscape, afterOffMidCapture: types() }));
"""
    )
    assert out["afterEscape"] == ["ask-ready"]
    # The start was announced in the pointer-up; the result never followed.
    assert out["afterOffMidCapture"] == ["ask-ready", "ask-capture-start"]


def test_a_region_takes_only_the_words_inside_the_box_from_a_node_it_clips():
    """A paragraph the box clips one line of contributes only that line's
    words: word-level ranges per text node, measured against the box; a
    node needing more measurements than the per-capture budget is left out
    rather than taken whole."""
    out = _node(
        r"""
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
drag(0, 20, 300, 40); const secondLine = last().text;
drag(0, 0, 300, 20); const firstLine = last().text;
drag(70, 0, 110, 40); const column = last().text;
console.log(JSON.stringify({ secondLine, firstLine, column, measured }));
"""
    )
    assert out["secondLine"] == "delta epsilon zeta"
    assert out["firstLine"] == "alpha beta gamma"
    assert out["column"] == "beta epsilon"
    assert out["measured"] == 18  # six words per capture, three captures — every word measured once


def test_a_node_over_the_measurement_budget_is_excluded_but_later_nodes_still_measure():
    """A single long node over the budget is skipped WITHOUT consuming the
    budget: the short node inside the same box after it keeps its words."""
    out = _node(
        r"""
const para = new El('p', {}, new Rect(0, 0, 300, 40));
const value = Array.from({ length: 2001 }, (_, i) => 'w' + i).join(' ');
const node = { nodeType: 3, nodeValue: value, parentNode: para };
const small = { nodeType: 3, nodeValue: 'tiny line', parentNode: para };
document.createTreeWalker = () => { const q = [node, small]; return { nextNode() { return q.shift() || null; } }; };
document.createRange = () => { let s = null; return { selectNodeContents() { s = null; }, setStart(n, off) { s = off; }, setEnd() {}, getClientRects() { return [para.rect]; } }; };
document.querySelectorAll = () => [];
parentSays('region');
drag(0, 0, 300, 40);
console.log(JSON.stringify({ text: last().text }));
"""
    )
    # 2001 words exceed the 2000-measurement budget: that node is excluded; the short one after it is still measured and kept.
    assert out["text"] == "tiny line"


def test_a_region_over_many_bound_panels_names_the_ten_it_covers_most_and_counts_the_rest():
    out = _node(
        r"""
const panels = Array.from({ length: 13 }, (_, i) => new El('div', { 'data-agnes-query': 'q' + i }, new Rect(i * 5, 0, 100, 100)));
document.querySelectorAll = (sel) => (sel.indexOf('data-agnes-query') >= 0 ? panels : []);
parentSays('region');
drag(0, 0, 100, 100);
console.log(JSON.stringify({ queries: last().queries, omitted: last().queries_omitted }));
"""
    )
    assert out["queries"] == [f"q{i}" for i in range(10)] and out["omitted"] == 3


def _locate_loose() -> str:
    src = HELPER.read_text()
    start = src.index("  function locateLoose(text, needle) {")
    end = src.index('  document.addEventListener("mouseup"')
    return src[start:end]


def _node_plain(script: str) -> dict:
    node = shutil.which("node")
    if not node:
        pytest.skip("node not available")
    out = subprocess.run([node, "-"], input=script, capture_output=True, text=True, check=False)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout.strip().splitlines()[-1])


def test_the_helper_locates_a_cell_selection_ignoring_whitespace():
    """`selection.toString()` puts a tab between cells and a newline between
    rows where the flattened text nodes have nothing; the loose locate maps
    the browser's string back onto the flattened text so the quote AND its
    prefix/suffix are sliced from the string the server checks."""
    out = _node_plain(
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
