"""`artifact_selection_panel.js` under node — the trusted parent-side half
of Ask Agnes selections (phase 3), shared by the companion page and the
unified chat pane. Pinned: the page's own mode gates every frame message
(a pick while the mode is Text stages nothing, whatever the frame posts);
every field is re-capped and an over-cap message is dropped whole, never
trimmed; a chip's description is text only and says what was picked; the
payload for Send is the protocol's shape (a text selection in the phase-2
form, a pick/region with its kind); clearing drops the staged image."""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
PANEL = ROOT / "app" / "web" / "static" / "js" / "artifact_selection_panel.js"

_HARNESS = r"""
/* A reader who is acting: every accept below happens inside a user gesture
   unless a test flips it. */
/* Node >= 21 ships a read-only `navigator`; define our own over it. */
Object.defineProperty(globalThis, 'navigator', { value: { userActivation: { isActive: true } }, configurable: true, writable: true });
const EVENTS = [];
const png = 'data:image/png;base64,' + 'A'.repeat(64);
const P = window.ArtifactSelectionPanel;
let CLOCK = 1000000;
const panel = P.create({ onChange: (what) => EVENTS.push(what), now: () => CLOCK });
let SEQ = 0;
/* A pick/region as the frame sends it: announced by `ask-capture-start`
   during the gesture, then delivered with the same `capture_id`. The
   helpers below announce first unless a test says otherwise. */
function announce(id) { panel.accept({ type: 'ask-capture-start', id }); return id; }
function pickRaw(over) { return Object.assign({ type: 'ask-pick', text: 'Revenue ($k): DE = 210', query: 'revenue_by_region',
  keys: ['DE'], chart: { kind: 'chartjs', dataset: 'Revenue ($k)', label: 'DE', value: 210 }, image: png, image_error: null,
  section: 'Revenue by region' }, over || {}); }
function regionRaw(over) { return Object.assign({ type: 'ask-region', rect: { x: 1, y: 2, width: 300, height: 200 },
  text: 'Costs stayed flat.', queries: ['kpis', 'revenue_by_region'], keys: ['mrr'], images: [png, png], image_errors: ['blank'] }, over || {}); }
function pick(over) { const id = announce('p' + (++SEQ)); return Object.assign({ capture_id: id }, pickRaw(over)); }
function region(over) { const id = announce('r' + (++SEQ)); return Object.assign({ capture_id: id }, regionRaw(over)); }
"""


def _node(body: str) -> dict:
    node = shutil.which("node")
    if not node:
        pytest.skip("node not available")
    script = "global.window = global;\n" + PANEL.read_text() + "\n" + _HARNESS + "\n" + body
    out = subprocess.run([node, "-"], input=script, capture_output=True, text=True, check=False)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout.strip().splitlines()[-1])


def test_the_mode_gates_every_message_kind():
    out = _node(
        r"""
const r = {};
r.start = panel.mode();
r.textWhileOff = panel.accept({ type: 'ask-select', exact: 'grew 12 %' });
panel.setMode('text');
r.pickWhileText = panel.accept(pick());
r.regionWhileText = panel.accept(region());
r.textWhileText = !!panel.accept({ type: 'ask-select', exact: 'grew 12 %' });
panel.setMode('pick');
r.textWhilePick = panel.accept({ type: 'ask-select', exact: 'grew 12 %' });
r.pickWhilePick = !!panel.accept(pick());
r.stagedKind = panel.staged().kind;
r.unknownMode = panel.setMode('screenshot');
r.pickWhileUnknown = panel.accept(pick());
r.events = EVENTS;
console.log(JSON.stringify(r));
"""
    )
    assert out["start"] == "off"
    assert out["textWhileOff"] is None and out["pickWhileText"] is None and out["regionWhileText"] is None
    assert out["textWhileText"] is True and out["textWhilePick"] is None and out["pickWhilePick"] is True
    assert out["stagedKind"] == "pick"
    assert out["unknownMode"] == "off" and out["pickWhileUnknown"] is None
    assert out["events"] == ["mode", "staged", "mode", "staged", "mode"]


@pytest.mark.parametrize(
    "over",
    [
        "{ text: '', image: null, query: null, chart: null, image_error: null }",
        "{ text: '   ', image: null, query: null, chart: null, image_error: null }",
        "{ text: 'x'.repeat(2001) }",
        "{ text: 5 }",
        "{ query: 'q'.repeat(65) }",
        "{ query: '' }",
        "{ query: 7 }",
        "{ keys: 'DE' }",
        "{ keys: Array(21).fill('k') }",
        "{ keys: ['k'.repeat(201)] }",
        "{ keys: [1] }",
        "{ chart: 'chartjs' }",
        "{ chart: { kind: 'plotly' } }",
        "{ chart: { kind: 'chartjs', extra: 1 } }",
        "{ chart: { kind: 'chartjs', dataset: 'd'.repeat(201) } }",
        "{ chart: { kind: 'chartjs', value: 'v'.repeat(65) } }",
        "{ chart: { kind: 'chartjs', value: Infinity } }",
        "{ chart: { kind: 'chartjs', value: [1] } }",
        "{ image: 'data:image/jpeg;base64,AAAA' }",
        "{ image: 'data:image/png;base64,' + 'A'.repeat(2100001) }",
        "{ image: 12 }",
        "{ image_error: 'meh' }",
        "{ section: 's'.repeat(201) }",
        "{ section: 3 }",
    ],
)
def test_a_pick_over_any_cap_or_off_shape_is_dropped_whole(over):
    out = _node(
        f"""
panel.setMode('pick');
const ok = !!panel.accept(pick());
panel.clear();
const bad = panel.accept(pick({over}));
console.log(JSON.stringify({{ ok, bad, staged: panel.staged() }}));
"""
    )
    assert out["ok"] is True and out["bad"] is None and out["staged"] is None


@pytest.mark.parametrize(
    "over",
    [
        "{ rect: null }",
        "{ rect: { x: 1, y: 2, width: 3 } }",
        "{ rect: { x: 1, y: 2, width: 3, height: 4, z: 5 } }",
        "{ rect: { x: -1, y: 2, width: 3, height: 4 } }",
        "{ rect: { x: 1.5, y: 2, width: 3, height: 4 } }",
        "{ rect: { x: 1, y: 2, width: 70000, height: 4 } }",
        "{ text: '', images: [], queries: [], image_errors: [] }",
        "{ text: 'x'.repeat(4001) }",
        "{ queries: Array(11).fill('q') }",
        "{ queries: ['q'.repeat(65)] }",
        "{ keys: Array(21).fill('k') }",
        "{ images: [png, png, png, png] }",
        "{ images: ['data:image/gif;base64,AAAA'] }",
        "{ images: 'nope' }",
        "{ image_errors: ['weird'] }",
        "{ image_errors: ['blank', 'blank', 'blank', 'blank'] }",
    ],
)
def test_a_region_over_any_cap_or_off_shape_is_dropped_whole(over):
    out = _node(
        f"""
panel.setMode('region');
const ok = !!panel.accept(region());
panel.clear();
const bad = panel.accept(region({over}));
console.log(JSON.stringify({{ ok, bad, staged: panel.staged() }}));
"""
    )
    assert out["ok"] is True and out["bad"] is None and out["staged"] is None


def test_svg_not_captured_is_an_image_error_the_panel_accepts_and_describes():
    out = _node(
        r"""
panel.setMode('pick');
const p = panel.accept(pick({ image: null, image_error: 'svg_not_captured' }));
panel.setMode('region');
const r = panel.accept(region({ images: [], image_errors: ['svg_not_captured', 'blank'] }));
console.log(JSON.stringify({ p: p && p.image_error, pText: panel.describe(p).text, r: r && r.image_errors, rText: panel.describe().text }));
"""
    )
    assert out["p"] == "svg_not_captured" and "image unavailable (svg_not_captured)" in out["pText"]
    assert out["r"] == ["svg_not_captured", "blank"] and "2 images unavailable" in out["rText"]


def test_a_selection_that_is_only_an_uncaptured_chart_is_accepted_and_says_so():
    out = _node(
        r"""
panel.setMode('pick');
const p = panel.accept(pick({ text: '', image: null, query: null, chart: null, keys: [], section: '', image_error: 'svg_not_captured' }));
const pText = p && panel.describe().text;
panel.clear();
const nothing = panel.accept(pick({ text: '', image: null, query: null, chart: null, keys: [], section: '', image_error: null }));
panel.setMode('region');
const r = panel.accept(region({ text: '', images: [], queries: [], keys: [], image_errors: ['svg_not_captured'] }));
const rText = r && panel.describe().text;
panel.clear();
const empty = panel.accept(region({ text: '', images: [], queries: [], keys: [], image_errors: [] }));
console.log(JSON.stringify({ pText, nothing, rText, empty }));
"""
    )
    assert out["pText"] == "chart image (not captured) · image unavailable (svg_not_captured)"
    assert out["nothing"] is None
    assert out["rText"] == "region with 1 chart (not captured) · 1 image unavailable"
    assert out["empty"] is None


def test_omitted_queries_are_accepted_bounded_and_said_in_the_chip():
    out = _node(
        r"""
panel.setMode('region');
const r = panel.accept(region({ queries_omitted: 2 }));
const chip = panel.describe().text;
panel.clear();
const bad = [panel.accept(region({ queries_omitted: -1 })), panel.accept(region({ queries_omitted: 1.5 })), panel.accept(region({ queries_omitted: '2' })), panel.accept(region({ queries_omitted: 10001 }))];
const one = panel.accept(region({ queries_omitted: 1 })) && panel.describe().text;
console.log(JSON.stringify({ omitted: r.queries_omitted, chip, bad, one, payload: panel.payload().queries_omitted }));
"""
    )
    assert out["omitted"] == 2 and "(+2 more queries omitted)" in out["chip"]
    assert out["bad"] == [None, None, None, None]
    assert "(+1 more query omitted)" in out["one"] and out["payload"] == 1


def test_the_caps_are_inclusive_and_blank_keys_are_dropped():
    out = _node(
        r"""
panel.setMode('pick');
const p = panel.accept(pick({ text: 't'.repeat(2000), query: 'q'.repeat(64), keys: Array(18).fill('k'.repeat(200)).concat(['', '  ']), section: 's'.repeat(200) }));
panel.setMode('region');
const r = panel.accept(region({ text: 't'.repeat(4000), queries: Array.from({length: 10}, (_, i) => 'q' + i), images: [png, png, png], image_errors: [] }));
console.log(JSON.stringify({ p: !!p, pkeys: p && p.keys.length, r: !!r, rimgs: r && r.images.length }));
"""
    )
    assert out == {"p": True, "pkeys": 18, "r": True, "rimgs": 3}


def test_a_frame_message_stages_only_while_the_reader_is_acting():
    """Consent: a frame message stages — and REPLACES a staged chip — only
    during a user gesture (`navigator.userActivation.isActive`); author code
    firing messages on its own cannot swap what the reader is about to send.
    Without the API the fallback is stricter: a staged chip is never
    replaced until the reader removes it."""
    out = _node(
        r"""
const r = {};
panel.setMode('pick');
navigator.userActivation.isActive = false;
r.idleFirst = panel.accept(pick());
navigator.userActivation.isActive = true;
r.active = !!panel.accept(pick());
navigator.userActivation.isActive = false;
r.idleReplace = panel.accept(pick({ text: 'swapped by the author' }));
r.stillStaged = panel.staged().text;
navigator.userActivation.isActive = true;
r.activeReplace = panel.accept(pick({ text: 'the reader clicked again' })).text;
/* A start announced during the gesture, result after it ended: still the reader's. */
const id = announce('after-gesture'); navigator.userActivation.isActive = false;
r.afterGesture = !!panel.accept(Object.assign({ capture_id: id }, pickRaw({ text: 'slow chart' })));
navigator.userActivation.isActive = true;
/* No API at all: first staging allowed, replacement refused until cleared. */
Object.defineProperty(globalThis, 'navigator', { value: undefined, configurable: true, writable: true });
panel.clear();
r.noApiFirst = !!panel.accept(pick());
r.noApiReplace = panel.accept(pick({ text: 'swap' }));
panel.clear();
r.noApiAfterClear = panel.accept(pick({ text: 'swap' })).text;
console.log(JSON.stringify(r));
"""
    )
    assert out["idleFirst"] is None and out["active"] is True
    assert out["idleReplace"] is None and out["stillStaged"] == "Revenue ($k): DE = 210"
    assert out["activeReplace"] == "the reader clicked again"
    assert out["afterGesture"] is True
    assert out["noApiFirst"] is True and out["noApiReplace"] is None and out["noApiAfterClear"] == "swap"


def test_a_pick_or_region_is_accepted_only_with_a_capture_the_reader_started():
    """The gesture check happens at capture START (a synchronous
    `ask-capture-start` inside the click / pointer-up), not when the
    possibly slow result arrives: fast and slow captures within the window
    are accepted; a message without a start id, with a reused id, with an
    expired id, or whose start came while the reader was idle, is not."""
    out = _node(
        r"""
const r = {};
panel.setMode('pick');
r.fast = !!panel.accept(pick());
panel.clear();
announce('slow'); CLOCK += 5500;
r.slowWithinWindow = !!panel.accept(Object.assign({ capture_id: 'slow' }, pickRaw()));
panel.clear();
r.noId = panel.accept(pickRaw());
r.emptyId = panel.accept(Object.assign({ capture_id: '' }, pickRaw()));
r.unknownId = panel.accept(Object.assign({ capture_id: 'never-announced' }, pickRaw()));
announce('once');
r.first = !!panel.accept(Object.assign({ capture_id: 'once' }, pickRaw()));
panel.clear();
r.reused = panel.accept(Object.assign({ capture_id: 'once' }, pickRaw({ text: 'replayed' })));
announce('late'); CLOCK += 6001;
r.expired = panel.accept(Object.assign({ capture_id: 'late' }, pickRaw()));
navigator.userActivation.isActive = false;
announce('idle');
navigator.userActivation.isActive = true;
r.startedWhileIdle = panel.accept(Object.assign({ capture_id: 'idle' }, pickRaw()));
panel.setMode('text');
announce('wrongmode');
panel.setMode('pick');
r.startedInTextMode = panel.accept(Object.assign({ capture_id: 'wrongmode' }, pickRaw()));
panel.setMode('region');
r.regionFast = !!panel.accept(region());
panel.clear();
r.regionNoId = panel.accept(regionRaw());
r.startReturnsNothing = panel.accept({ type: 'ask-capture-start', id: 'x' });
r.badId = panel.accept({ type: 'ask-capture-start', id: 42 });
console.log(JSON.stringify(r));
"""
    )
    assert out["fast"] is True and out["slowWithinWindow"] is True
    assert out["noId"] is None and out["emptyId"] is None and out["unknownId"] is None
    assert out["first"] is True and out["reused"] is None and out["expired"] is None
    assert out["startedWhileIdle"] is None and out["startedInTextMode"] is None
    assert out["regionFast"] is True and out["regionNoId"] is None
    assert out["startReturnsNothing"] is None and out["badId"] is None


def test_the_capture_window_is_the_helpers_capture_timeout_plus_a_margin():
    js = PANEL.read_text()
    helper = (ROOT / "app" / "web" / "static" / "artifacts" / "ask-helper.js").read_text()
    assert "var CAPTURE_WINDOW_MS = 6000;" in js
    assert "var CAPTURE_TIMEOUT_MS = 5000;" in helper
    assert "var MAX_RANGE_MEASURES = 2000;" in helper


def test_a_selection_without_text_is_accepted_when_it_carries_an_image_or_a_binding():
    out = _node(
        r"""
const r = {};
panel.setMode('pick');
r.imageOnly = panel.accept(pick({ text: '', query: null, keys: [], chart: { kind: 'canvas' }, section: '' }));
r.imageOnlyChip = panel.describe();
panel.clear();
r.queryOnly = !!panel.accept(pick({ text: '', image: null, chart: null, keys: [] }));
panel.clear();
r.nothing = panel.accept(pick({ text: '', image: null, chart: null, query: null, keys: ['DE'], section: 'S' }));
panel.setMode('region');
r.chartsOnly = panel.accept(region({ text: '', queries: [], keys: [] }));
r.chartsOnlyChip = panel.describe();
panel.clear();
r.queriesOnly = !!panel.accept(region({ text: '', images: [], image_errors: [] }));
r.queriesOnlyChip = panel.describe().text;
panel.clear();
r.emptyRegion = panel.accept(region({ text: '', images: [], image_errors: [], queries: [] }));
console.log(JSON.stringify(r));
"""
    )
    assert out["imageOnly"]["text"] == "" and out["imageOnly"]["image"].startswith("data:image/png")
    assert out["imageOnlyChip"]["text"] == "chart image · chart image attached"
    assert out["queryOnly"] is True and out["nothing"] is None
    assert out["chartsOnly"]["text"] == "" and len(out["chartsOnly"]["images"]) == 2
    assert out["chartsOnlyChip"]["text"] == "region with 2 charts · 2 chart images attached · 1 image unavailable"
    assert (
        out["queriesOnly"] is True
        and out["queriesOnlyChip"] == "region with 2 queries · queries: kpis, revenue_by_region"
    )
    assert out["emptyRegion"] is None


def test_the_description_carries_the_full_text_and_the_images_for_the_chip_to_show():
    """The chip cannot be an excerpt alone: a 160-character excerpt hides
    what author code may have put in the other 1 840, and an image the
    reader never saw is an image they are about to send. The description
    hands the page the full text and every staged image data URL."""
    out = _node(
        r"""
panel.setMode('pick');
panel.accept(pick({ text: 'A'.repeat(500) }));
const d = panel.describe();
panel.setMode('region');
panel.accept(region());
const r = panel.describe();
console.log(JSON.stringify({ dText: d.text.length, dFull: d.full.length, dImages: d.images.length, dImg: d.images[0].slice(0, 22),
  rFull: r.full, rImages: r.images.length, sameWhenShort: r.text.indexOf(r.full) === 0, none: P.describe(null) }));
"""
    )
    assert out["dText"] < 300 and out["dFull"] == 500  # a 160-char excerpt plus the bindings, never the whole text
    assert out["dImages"] == 1 and out["dImg"] == "data:image/png;base64,"
    assert out["rFull"] == "Costs stayed flat." and out["rImages"] == 2 and out["sameWhenShort"] is True
    assert out["none"] == {"label": "", "text": "", "full": "", "images": []}


def test_the_chip_description_is_text_only_and_says_what_was_picked():
    out = _node(
        r"""
const r = {};
panel.setMode('pick');
panel.accept(pick());
r.pick = panel.describe();
panel.accept(pick({ image: null, image_error: 'blank', query: null, section: '' }));
r.pickNoImage = panel.describe();
panel.accept(pick({ text: '<b>bold</b> ' + 'long '.repeat(80), image: null }));
r.pickLong = panel.describe();
panel.setMode('region');
panel.accept(region());
r.region = panel.describe();
panel.accept(region({ images: [], image_errors: [], queries: [] }));
r.regionPlain = panel.describe();
panel.setMode('text');
panel.accept({ type: 'ask-select', exact: 'grew 12 %', prefix: 'the US ', suffix: ' year' });
r.text = panel.describe();
r.none = P.describe(null);
console.log(JSON.stringify(r));
"""
    )
    assert (out["pick"]["label"], out["pick"]["text"]) == (
        "Picked",
        "Revenue ($k): DE = 210 · query: revenue_by_region · chart image attached · under “Revenue by region”",
    )
    assert (out["pickNoImage"]["label"], out["pickNoImage"]["text"]) == (
        "Picked",
        "Revenue ($k): DE = 210 · image unavailable (blank)",
    )
    assert out["pickLong"]["text"].startswith("<b>bold</b> long long") and "…" in out["pickLong"]["text"]
    assert "data:image" not in json.dumps({k: v["text"] for k, v in out.items() if v})
    assert (out["region"]["label"], out["region"]["text"]) == (
        "Region",
        "Costs stayed flat. · queries: kpis, revenue_by_region · 2 chart images attached · 1 image unavailable",
    )
    assert (out["regionPlain"]["label"], out["regionPlain"]["text"]) == ("Region", "Costs stayed flat.")
    assert out["text"]["label"] == "Selected" and out["text"]["text"] == "grew 12 %"
    assert out["none"]["label"] == "" and out["none"]["text"] == ""


def test_the_payload_is_the_protocols_shape_and_clearing_drops_the_image():
    out = _node(
        r"""
const r = {};
r.empty = panel.payload() === undefined;
panel.setMode('text');
panel.accept({ type: 'ask-select', exact: 'grew 12 %', prefix: 'the US ', suffix: ' year' });
r.text = panel.payload();
panel.setMode('pick');
panel.accept(pick({ image_error: 'blank' }));
r.pick = panel.payload();
panel.setMode('region');
panel.accept(region());
r.region = panel.payload();
panel.clear();
r.afterClear = panel.payload() === undefined;
r.stagedAfterClear = panel.staged();
console.log(JSON.stringify(r));
"""
    )
    assert out["empty"] is True
    # A text selection rides in the phase-2 shape, no `kind`.
    assert out["text"] == {"exact": "grew 12 %", "prefix": "the US ", "suffix": " year"}
    assert list(out["pick"]) == [
        "kind",
        "text",
        "query",
        "keys",
        "chart",
        "image",
        "image_error",
        "section",
    ]  # no capture_id
    assert out["pick"]["kind"] == "pick" and out["pick"]["image"].startswith("data:image/png;base64,")
    # An image present makes the error irrelevant: never both.
    assert out["pick"]["image_error"] is None
    assert list(out["region"]) == [
        "kind",
        "rect",
        "text",
        "queries",
        "queries_omitted",
        "keys",
        "images",
        "image_errors",
    ]
    assert out["region"]["queries_omitted"] == 0
    assert len(out["region"]["images"]) == 2 and out["region"]["image_errors"] == ["blank"]
    assert out["afterClear"] is True and out["stagedAfterClear"] is None


def test_the_module_is_a_classic_script_with_no_markup_apis():
    js = PANEL.read_text()
    for forbidden in ("innerHTML", "insertAdjacentHTML", "document.write", "eval(", "new Function", "fetch("):
        assert forbidden not in js, forbidden
    assert "window.ArtifactSelectionPanel = {" in js
    assert 'var MODES = ["off", "text", "pick", "region"];' in js
