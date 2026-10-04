from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
JS = ROOT / "app" / "web" / "static" / "js"
PANEL = JS / "artifact_selection_panel.js"
DOCK = JS / "artifact_dock.js"

_DOM = r"""
Object.defineProperty(globalThis, 'navigator', { value: { userActivation: { isActive: true } }, configurable: true, writable: true });
class El {
  constructor(tag) { this.tagName = tag.toUpperCase(); this.attrs = {}; this.children = []; this.parentNode = null; this.hidden = false; this.textContent = ''; this.listeners = {}; this.value = ''; this.type = ''; this.checked = false;
    if (tag === 'iframe') this.contentWindow = { posted: [], postMessage(m, o) { this.posted.push([m, o]); } }; }
  setAttribute(k, v) { this.attrs[k] = String(v); }
  getAttribute(k) { return Object.prototype.hasOwnProperty.call(this.attrs, k) ? this.attrs[k] : null; }
  hasAttribute(k) { return Object.prototype.hasOwnProperty.call(this.attrs, k); }
  removeAttribute(k) { delete this.attrs[k]; }
  cloneNode() { const c = new El(this.tagName.toLowerCase()); c.attrs = Object.assign({}, this.attrs); c.hidden = this.hidden; return c; }
  appendChild(c) { c.parentNode = this; this.children.push(c); return c; }
  replaceChild(n, o) { const i = this.children.indexOf(o); n.parentNode = this; this.children[i] = n; o.parentNode = null; return o; }
  addEventListener(n, f) { (this.listeners[n] ||= []).push(f); }
  fire(n, e) { (this.listeners[n] || []).forEach((f) => f(e)); }
  querySelectorAll(sel) {
    const out = [];
    const walk = (el) => el.children.forEach((c) => { out.push(c); walk(c); });
    walk(this);
    if (sel === '*') return out;
    if (sel === 'input[type=radio]') return out.filter((e) => e.tagName === 'INPUT' && e.type === 'radio');
    return [];
  }
}
let FOCUS = 'frame';
let CLOCK = 5000000;
const document = { createElement: (t) => new El(t), get activeElement() { return typeof FOCUS === 'string' ? (FOCUS === 'frame' ? dock.frame() : null) : FOCUS; } };
window.document = document;
window.location = { origin: 'https://agnes.example.com' };
const listeners = [];
window.addEventListener = (n, f) => { if (n === 'message') listeners.push(f); };
function post(source, origin, data) { listeners.forEach((f) => f({ source, origin, data })); }
"""

_SETUP = r"""
const READER = 'https://reader.example.com';
const host = new El('div');
const frame0 = host.appendChild(new El('iframe'));
const modeBox = new El('fieldset');
['off', 'text', 'pick', 'region'].forEach((v) => { const i = modeBox.appendChild(new El('input')); i.type = 'radio'; i.value = v; });
const chip = { box: new El('div'), label: new El('span'), text: new El('span'), more: new El('button'), full: new El('pre'), clear: new El('button') };
const status = new El('p');
const title = new El('span');
const calls = [];
let reply = () => ({ ok: true, status: 201, body: { codes: { '2': 'code-2', '3': 'code-3', '5': 'code-5' }, expires_in: 120 } });
let hold = null;
function fakeFetch(url, init) {
  calls.push({ url, body: JSON.parse(init.body) });
  const r = reply(url, init);
  const res = { ok: r.ok, status: r.status, json: () => Promise.resolve(r.body) };
  if (hold) { const h = hold; hold = null; return new Promise((resolve) => h.push(() => resolve(res))); }
  return Promise.resolve(res);
}
const events = [];
const dock = window.ArtifactDock.create({ frame: frame0, status, title, modeBox, chip, readerOrigin: READER, fetch: fakeFetch, now: () => CLOCK, onChange: (w) => events.push(w) });
const A = { ref: 'shrA', version: 2, title: 'Revenue', url: READER + '/p/shrA' };
const B = { ref: 'shrB', version: 5, title: 'Costs', url: READER + '/p/shrB' };
const tick = () => new Promise((r) => setTimeout(r, 0));
"""


def _node(body: str) -> dict:
    node = shutil.which("node")
    if not node:
        pytest.skip("node not available")
    script = (
        "global.window = global;\n"
        + _DOM
        + PANEL.read_text()
        + "\n"
        + DOCK.read_text()
        + "\n"
        + _SETUP
        + "\n(async () => {\n"
        + body
        + "\n})().catch((e) => { console.error(e && e.stack || e); process.exit(1); });\n"
    )
    out = subprocess.run([node, "-"], input=script, capture_output=True, text=True, check=False)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout.strip().splitlines()[-1])


def test_a_shown_artifact_is_minted_for_one_version_and_framed_sandboxed():
    out = _node(
        r"""
const ok = await dock.show(A);
const f = dock.frame();
console.log(JSON.stringify({ ok, call: calls[0], src: f.getAttribute('src'), sandbox: f.getAttribute('sandbox'),
  referrer: f.getAttribute('referrerpolicy'), replaced: f !== frame0, inHost: host.children[0] === f, title: title.textContent }));
"""
    )
    assert out["ok"] is True
    assert out["call"] == {"url": "/api/artifacts/shrA/embed-codes", "body": {"versions": [2], "purpose": "ask"}}
    assert out["src"] == "https://reader.example.com/p/shrA/v/2/embed?c=code-2&ask=1"
    assert out["sandbox"] == "allow-scripts" and out["referrer"] == "no-referrer"
    assert out["replaced"] is True and out["inHost"] is True
    assert out["title"] == "Revenue · v2"


def test_messages_count_only_from_the_current_frame_and_a_legitimate_origin():
    out = _node(
        r"""
await dock.show(A);
const w = dock.frame().contentWindow;
const sel = { type: 'ask-select', exact: 'grew 12 %' };
post({ postMessage() {} }, 'null', sel);
const foreignSource = !!dock.staged();
post(w, 'https://evil.example.com', sel);
const foreignOrigin = !!dock.staged();
post(w, READER, sel);
const readerOrigin = !!dock.staged();
dock.clear();
post(w, 'null', sel);
const nullOrigin = dock.staged() && dock.staged().exact;
console.log(JSON.stringify({ foreignSource, foreignOrigin, readerOrigin, nullOrigin }));
"""
    )
    assert out == {"foreignSource": False, "foreignOrigin": False, "readerOrigin": True, "nullOrigin": "grew 12 %"}


def test_switching_drops_the_old_frames_messages_resets_mode_and_clears_the_chip():
    out = _node(
        r"""
await dock.show(A);
const oldWin = dock.frame().contentWindow;
modeBox.children[2].checked = true; modeBox.fire('change', { target: modeBox.children[2] });
const modeBefore = dock.mode();
CLOCK += 1000;
dock.handleMessage({ source: oldWin, origin: 'null', data: { type: 'ask-capture-start', id: 'c1' } });
dock.handleMessage({ source: oldWin, origin: 'null', data: { type: 'ask-pick', capture_id: 'c1', text: 'DE = 210' } });
const stagedBefore = !!dock.staged();
const chipShownBefore = !chip.box.hidden;
await dock.show(B);
const chipHiddenAfter = chip.box.hidden;
const stagedAfterSwitch = dock.staged();
const modeAfter = dock.mode();
const checked = modeBox.children.filter((i) => i.checked).map((i) => i.value);
dock.handleMessage({ source: oldWin, origin: 'null', data: { type: 'ask-select', exact: 'from the old document' } });
const staleStaged = dock.staged();
dock.handleMessage({ source: dock.frame().contentWindow, origin: 'null', data: { type: 'ask-select', exact: 'from B' } });
console.log(JSON.stringify({ modeBefore, stagedBefore, chipShownBefore, chipHiddenAfter, stagedAfterSwitch, modeAfter, checked, staleStaged,
  fresh: dock.staged() && dock.staged().exact, differentWindow: dock.frame().contentWindow !== oldWin }));
"""
    )
    assert out["modeBefore"] == "pick" and out["stagedBefore"] is True and out["chipShownBefore"] is True
    assert out["chipHiddenAfter"] is True and out["stagedAfterSwitch"] is None
    assert out["modeAfter"] == "text" and out["checked"] == ["text"]
    assert out["staleStaged"] is None and out["fresh"] == "from B" and out["differentWindow"] is True


def test_the_payload_carries_the_target_and_take_clears_the_chip():
    out = _node(
        r"""
await dock.show(A);
const none = dock.payload();
dock.handleMessage({ source: dock.frame().contentWindow, origin: 'null', data: { type: 'ask-select', exact: 'grew 12 %', prefix: 'a', suffix: 'b' } });
const chipText = chip.text.textContent;
const payload = dock.payload();
const taken = dock.take();
const afterTake = { staged: dock.staged(), hidden: chip.box.hidden };
const restoredElsewhere = (await dock.show(B), dock.restore(taken));
await dock.show(A);
const restoredHere = dock.restore(taken);
console.log(JSON.stringify({ none: none === undefined, chipText, payload, wire: taken.wire, afterTake, restoredElsewhere, restoredHere,
  again: dock.staged() && dock.staged().exact }));
"""
    )
    assert out["none"] is True
    assert out["chipText"] == "grew 12 %"
    assert out["payload"] == {
        "exact": "grew 12 %",
        "prefix": "a",
        "suffix": "b",
        "target": {"artifact": "shrA", "version": 2},
    }
    assert out["wire"] == out["payload"]
    assert out["afterTake"] == {"staged": None, "hidden": True}
    assert out["restoredElsewhere"] is False and out["restoredHere"] is True and out["again"] == "grew 12 %"


@pytest.mark.parametrize(
    ("status", "detail", "expected"),
    [
        (404, {"error": "artifact_not_found"}, "You cannot open this artifact with your access."),
        (404, {"error": "version_not_found"}, "That version of the artifact is no longer available."),
        (
            409,
            {"error": "artifact_chat_disabled"},
            "Chat about artifacts is turned off on this instance, so the document cannot be shown here.",
        ),
    ],
)
def test_a_refused_mint_frames_nothing_and_says_why(status, detail, expected):
    out = _node(
        f"""
reply = () => ({{ ok: false, status: {status}, body: {{ detail: {json.dumps(detail)} }} }});
const ok = await dock.show(A);
console.log(JSON.stringify({{ ok, src: dock.frame().getAttribute('src'), status: status.textContent, shown: !status.hidden, error: events.includes('error') }}));
"""
    )
    assert out == {"ok": False, "src": None, "status": expected, "shown": True, "error": True}


def test_a_late_mint_for_an_abandoned_target_frames_nothing():
    out = _node(
        r"""
const pending = []; hold = pending;
const first = dock.show(A);
await tick();
const second = await dock.show(B);
pending.forEach((go) => go());
const firstOk = await first;
console.log(JSON.stringify({ firstOk, second, src: dock.frame().getAttribute('src'), target: dock.target().ref }));
"""
    )
    assert out["firstOk"] is False and out["second"] is True
    assert out["src"] == "https://reader.example.com/p/shrB/v/5/embed?c=code-5&ask=1"
    assert out["target"] == "shrB"


def test_a_url_off_the_reader_host_is_never_framed():
    out = _node(
        r"""
const ok = await dock.show({ ref: 'x', version: 2, title: 'X', url: 'https://elsewhere.example.com/p/x' });
console.log(JSON.stringify({ ok, calls: calls.length, src: dock.frame().getAttribute('src') }));
"""
    )
    assert out == {"ok": False, "calls": 0, "src": None}


def test_targets_come_from_subjects_strip_rows_and_chips():
    out = _node(
        r"""
const T = window.ArtifactDock.targetFrom;
console.log(JSON.stringify({
  subject: T({ kind: 'artifact', title: 'Q3', version: 3, url: READER + '/p/shr_1' }),
  strip: T({ artifact_id: 'art1', share_id: 'shr_2', title: 'Costs', url: READER + '/p/shr_2', version: 4 }),
  chip: T({ ref: 'art9', id: 'art9', title: 'Pasted', version: 1, url: READER + '/p/shr_9' }),
  noUrl: T({ ref: 'art9', version: 1 }),
  noVersion: T({ url: READER + '/p/shr_1' }),
  httpOnly: T({ url: 'http://reader.example.com/p/shr_1', version: 1 }),
}));
"""
    )
    assert out["subject"] == {"ref": "shr_1", "version": 3, "title": "Q3", "url": "https://reader.example.com/p/shr_1"}
    assert out["strip"]["ref"] == "shr_2" and out["strip"]["version"] == 4
    assert out["chip"]["ref"] == "shr_9"
    assert out["noUrl"] is None and out["noVersion"] is None and out["httpOnly"] is None


def test_remote_images_become_links_and_never_load():
    out = _node(
        r"""
const root = new El('div');
const remote = root.appendChild(new El('img')); remote.setAttribute('src', 'https://tracker.example.net/p.png?d=secret'); remote.setAttribute('alt', 'chart');
const local = root.appendChild(new El('img')); local.setAttribute('src', '/static/logo.png');
const inline = root.appendChild(new El('img')); inline.setAttribute('src', 'data:image/png;base64,AAAA');
const protoRel = root.appendChild(new El('img')); protoRel.setAttribute('src', '//tracker.example.net/x.png');
const svgImage = root.appendChild(new El('image')); svgImage.setAttribute('href', 'https://tracker.example.net/s.png');
const video = root.appendChild(new El('video')); video.setAttribute('poster', 'https://tracker.example.net/v.png');
const td = root.appendChild(new El('td')); td.setAttribute('background', '/x.png');
const link = root.appendChild(new El('a')); link.setAttribute('href', 'https://example.org/docs');
const n = window.ArtifactDock.neutraliseRemoteImages(root, 'https://agnes.example.com');
const tags = root.children.map((c) => c.tagName.toLowerCase());
console.log(JSON.stringify({ n, tags, first: { href: root.children[0].getAttribute('href'), text: root.children[0].textContent, rel: root.children[0].getAttribute('rel') },
  localSrc: root.children[1].getAttribute('src'), inlineSrc: root.children[2].getAttribute('src'), protoRel: root.children[3].tagName,
  svgHref: root.children[4].getAttribute('href'), poster: root.children[5].getAttribute('poster'), background: root.children[6].getAttribute('background'),
  linkHref: root.children[7].getAttribute('href') }));
"""
    )
    assert out["tags"][:4] == ["a", "img", "img", "a"]
    assert out["first"]["href"] == "https://tracker.example.net/p.png?d=secret"
    assert out["first"]["text"] == "[image: chart] (https://tracker.example.net/p.png?d=secret)"
    assert out["first"]["rel"] == "noopener noreferrer"
    assert out["localSrc"] == "/static/logo.png" and out["inlineSrc"].startswith("data:")
    assert out["protoRel"] == "A"
    assert out["svgHref"] is None and out["poster"] is None and out["background"] is None
    assert out["linkHref"] == "https://example.org/docs"


def test_the_closed_conversation_copy_is_the_full_chats_not_ask_agnes():
    out = _node(
        r"""
const R = window.ArtifactDock.refusalCopy;
console.log(JSON.stringify({
  off: R('artifact_chat_disabled', 'Q3 revenue'),
  gone: R('artifact_not_found', ''),
  pin: R('companion_pin_changed', 'Q3'),
  unknown: R('something_new', 'Q3'),
  proto: R('constructor', 'Q3'),
}));
"""
    )
    assert out["off"] == (
        "This conversation about “Q3 revenue” was closed because chat about this artifact was turned off. "
        "Start a new conversation to go on."
    )
    assert out["gone"].startswith("This conversation about this artifact was closed because you no longer have access")
    assert "agent pinned to the artifact changed" in out["pin"]
    assert "can no longer continue" in out["unknown"] and "can no longer continue" in out["proto"]
    for text in out.values():
        assert "Ask Agnes" not in text and "Ask " not in text


def test_a_staged_chart_image_shows_as_a_data_url_thumbnail_and_rides_in_the_payload():
    out = _node(
        r"""
El.prototype.replaceChildren = function (...kids) { this.children = []; kids.forEach((k) => this.appendChild(k)); };
const images = new El('div');
const chip2 = Object.assign({}, chip, { images });
const frame2 = host.appendChild(new El('iframe'));
const dock2 = window.ArtifactDock.create({ frame: frame2, status, title, modeBox, chip: chip2, readerOrigin: READER, fetch: fakeFetch, now: () => CLOCK });
await dock2.show(A);
const w = dock2.frame().contentWindow;
FOCUS = dock2.frame();
const png = 'data:image/png;base64,iVBORw0KGgo=';
const beforeHidden = images.hidden;
modeBox.fire('change', { target: Object.assign(new El('input'), { type: 'radio', value: 'region' }) });
CLOCK += 1000;
dock2.handleMessage({ source: w, origin: 'null', data: { type: 'ask-capture-start', id: 'r1' } });
dock2.handleMessage({ source: w, origin: 'null', data: { type: 'ask-region', capture_id: 'r1', rect: { x: 0, y: 0, width: 9, height: 9 },
  text: '', queries: [], keys: [], images: [png, png], image_errors: ['svg_not_captured'] } });
const thumbs = images.children.map((c) => ({ tag: c.tagName, src: c.getAttribute('src'), alt: c.getAttribute('alt'), html: c.innerHTML }));
const text = chip2.text.textContent;
const shown = !images.hidden;
const payload = dock2.payload();
dock2.clear();
console.log(JSON.stringify({ beforeHidden, thumbs, shown, text, payload, afterClear: [images.children.length, images.hidden] }));
"""
    )
    assert out["beforeHidden"] is True
    assert [t["tag"] for t in out["thumbs"]] == ["IMG", "IMG"]
    assert all(t["src"] == "data:image/png;base64,iVBORw0KGgo=" and t["alt"] and "html" not in t for t in out["thumbs"])
    assert out["shown"] is True
    assert out["text"] == "region with 2 charts · 2 chart images attached · 1 image unavailable"
    assert out["payload"]["images"] == ["data:image/png;base64,iVBORw0KGgo="] * 2
    assert out["payload"]["image_errors"] == ["svg_not_captured"]
    assert out["payload"]["target"] == {"artifact": "shrA", "version": 2}
    assert out["afterClear"] == [0, True]


def test_the_chat_page_wires_the_thumbnail_holder_and_allows_data_images():
    template = (ROOT / "app" / "web" / "templates" / "chat.html").read_text()
    chat_js = (JS / "chat.js").read_text()
    css = (ROOT / "app" / "web" / "static" / "css" / "chat.css").read_text()
    assert 'id="chat-artifact-selection-images"' in template
    assert 'images: $("chat-artifact-selection-images")' in chat_js
    assert ".cloud-chat-artifact-selection-images" in css and ".cloud-chat-artifact-selection-thumb" in css
    from app.middleware import security_headers

    assert "img-src" not in security_headers._CSP and "default-src" not in security_headers._CSP


def test_a_frame_message_needs_the_gesture_to_be_inside_the_frame():
    out = _node(
        r"""
await dock.show(A);
const w = dock.frame().contentWindow;
const sel = { type: 'ask-select', exact: 'forged' };
FOCUS = 'composer';
post(w, 'null', sel);
const parentGesture = !!dock.staged();
FOCUS = 'frame';
navigator.userActivation.isActive = false;
post(w, 'null', sel);
const noGesture = !!dock.staged();
navigator.userActivation.isActive = true;
post(w, 'null', sel);
console.log(JSON.stringify({ parentGesture, noGesture, framed: dock.staged() && dock.staged().exact }));
"""
    )
    assert out == {"parentGesture": False, "noGesture": False, "framed": "forged"}


def test_a_forged_capture_pair_is_refused_while_the_reader_acts_outside_the_frame():
    out = _node(
        r"""
await dock.show(A);
const w = dock.frame().contentWindow;
modeBox.fire('change', { target: { type: 'radio', value: 'pick' } });
CLOCK += 1000;
FOCUS = 'composer';
post(w, 'null', { type: 'ask-capture-start', id: 'x1' });
post(w, 'null', { type: 'ask-pick', capture_id: 'x1', text: 'forged', keys: [] });
console.log(JSON.stringify({ staged: !!dock.staged() }));
"""
    )
    assert out == {"staged": False}


def test_a_frame_message_never_replaces_a_staged_chip():
    out = _node(
        r"""
await dock.show(A);
const w = dock.frame().contentWindow;
post(w, 'null', { type: 'ask-select', exact: 'the reader selected this' });
post(w, 'null', { type: 'ask-select', exact: 'author text' });
const kept = dock.staged().exact;
dock.clear();
post(w, 'null', { type: 'ask-select', exact: 'author text' });
console.log(JSON.stringify({ kept, after: dock.staged().exact }));
"""
    )
    assert out == {"kept": "the reader selected this", "after": "author text"}


def test_frame_selections_are_ignored_for_a_moment_after_the_mode_changes():
    out = _node(
        r"""
await dock.show(A);
const w = dock.frame().contentWindow;
modeBox.fire('change', { target: { type: 'radio', value: 'text' } });
CLOCK += 100;
post(w, 'null', { type: 'ask-select', exact: 'too soon' });
const soon = !!dock.staged();
CLOCK += 300;
post(w, 'null', { type: 'ask-select', exact: 'settled' });
console.log(JSON.stringify({ soon, later: dock.staged().exact }));
"""
    )
    assert out == {"soon": False, "later": "settled"}


def test_a_long_selection_shows_an_excerpt_with_show_all_and_show_less():
    out = _node(
        r"""
await dock.show(A);
const w = dock.frame().contentWindow;
post(w, 'null', { type: 'ask-select', exact: 'word '.repeat(60) });
const r = { text: chip.text.textContent, more: chip.more.hidden, label1: chip.more.textContent, fullHidden: chip.full.hidden };
chip.more.fire('click');
r.label2 = chip.more.textContent; r.fullShown = !chip.full.hidden; r.fullLen = chip.full.textContent.length;
chip.more.fire('click');
r.label3 = chip.more.textContent;
dock.clear();
post(w, 'null', { type: 'ask-select', exact: 'short one' });
r.shortMore = chip.more.hidden;
console.log(JSON.stringify(r));
"""
    )
    assert out["text"].endswith("…") and len(out["text"]) <= 160
    assert out["more"] is False and out["label1"] == "Show all" and out["fullHidden"] is True
    assert out["label2"] == "Show less" and out["fullShown"] is True and out["fullLen"] >= 299
    assert out["label3"] == "Show all" and out["shortMore"] is True


def test_without_the_activation_api_a_frame_message_stages_only_while_the_frame_is_focused():
    out = _node(
        r"""
await dock.show(A);
const w = dock.frame().contentWindow;
Object.defineProperty(globalThis, 'navigator', { value: undefined, configurable: true, writable: true });
const sel = { type: 'ask-select', exact: 'forged' };
FOCUS = 'composer';
post(w, 'null', sel);
const unfocused = !!dock.staged();
FOCUS = 'frame';
post(w, 'null', sel);
console.log(JSON.stringify({ unfocused, focused: !!dock.staged() }));
"""
    )
    assert out == {"unfocused": False, "focused": True}
