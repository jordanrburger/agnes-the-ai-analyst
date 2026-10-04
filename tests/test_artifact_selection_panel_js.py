"""`artifact_selection_panel.js` under node — the trusted parent-side half
of Ask Agnes selections (phase 3), shared by the companion page and the
unified chat pane. Pinned: the page's own mode gates every frame message
(a pick while the mode is Text stages nothing, whatever the frame posts);
every field is re-capped and an over-cap message is dropped whole, never
trimmed; a pick/region is accepted only with the id of a capture the
reader started; a chip's description is text only and says what was
picked; the payload for Send is the protocol's shape (a text selection in
the phase-2 form, a pick/region with its kind)."""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
PANEL = ROOT / "app" / "web" / "static" / "js" / "artifact_selection_panel.js"

_HARNESS = r"""
/* Node >= 21 ships a read-only `navigator`; define our own over it. A
   reader who is acting: every accept below happens inside a user gesture
   unless a test flips it. */
Object.defineProperty(globalThis, 'navigator', { value: { userActivation: { isActive: true } }, configurable: true, writable: true });
const EVENTS = [];
const P = window.ArtifactSelectionPanel;
let CLOCK = 1000000;
const panel = P.create({ onChange: (what) => EVENTS.push(what), now: () => CLOCK });
let SEQ = 0;
/* A pick/region as the frame sends it: announced by `ask-capture-start`
   during the gesture, then delivered with the same `capture_id`. The
   helpers below announce first unless a test says otherwise. */
function announce(id) { panel.accept({ type: 'ask-capture-start', id }); return id; }
function pickRaw(over) { return Object.assign({ type: 'ask-pick', text: 'Revenue ($k): DE = 210', query: 'revenue_by_region',
  keys: ['DE'], chart: { kind: 'chartjs', dataset: 'Revenue ($k)', label: 'DE', value: 210 }, section: 'Revenue by region' }, over || {}); }
function regionRaw(over) { return Object.assign({ type: 'ask-region', rect: { x: 1, y: 2, width: 300, height: 200 },
  text: 'Costs stayed flat.', queries: ['kpis', 'revenue_by_region'], keys: ['mrr'] }, over || {}); }
function pickKeep(over) { const id = announce('k' + (++SEQ)); return Object.assign({ capture_id: id }, pickRaw(over)); }
function pick(over) { panel.clear(); const id = announce('p' + (++SEQ)); return Object.assign({ capture_id: id }, pickRaw(over)); }
function region(over) { panel.clear(); const id = announce('r' + (++SEQ)); return Object.assign({ capture_id: id }, regionRaw(over)); }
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
panel.clear();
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
    assert [e for e in out["events"] if e != "cleared"] == ["mode", "staged", "mode", "staged", "mode"]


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
r.idleReplace = panel.accept(pickKeep({ text: 'swapped by the author' }));
r.stillStaged = panel.staged().text;
navigator.userActivation.isActive = true;
r.activeReplace = panel.accept(pickKeep({ text: 'the reader clicked again' }));
/* A start announced during the gesture, result after it ended: still the reader's. */
panel.clear();
const id = announce('after-gesture'); navigator.userActivation.isActive = false;
r.afterGesture = !!panel.accept(Object.assign({ capture_id: id }, pickRaw({ text: 'slow chart' })));
navigator.userActivation.isActive = true;
/* No API at all: first staging allowed, replacement refused until cleared. */
Object.defineProperty(globalThis, 'navigator', { value: undefined, configurable: true, writable: true });
panel.clear();
r.noApiFirst = !!panel.accept(pick());
r.noApiReplace = panel.accept(pickKeep({ text: 'swap' }));
panel.clear();
r.noApiAfterClear = panel.accept(pick({ text: 'swap' })).text;
console.log(JSON.stringify(r));
"""
    )
    assert out["idleFirst"] is None and out["active"] is True
    assert out["idleReplace"] is None and out["stillStaged"] == "Revenue ($k): DE = 210"
    assert out["activeReplace"] is None
    assert out["afterGesture"] is True
    assert out["noApiFirst"] is True and out["noApiReplace"] is None and out["noApiAfterClear"] == "swap"


def test_a_pick_or_region_is_accepted_only_with_a_capture_the_reader_started():
    """The gesture check happens at capture START (a synchronous
    `ask-capture-start` inside the click / pointer-up), not when the
    result arrives: fast and slow captures within the window are accepted;
    a message without a start id, with a reused id, with an expired id,
    whose start came while the reader was idle, or whose start came under
    another mode, is not."""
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
/* A capture announced under Pick does not admit a result after the mode changed and changed back. */
announce('stale'); panel.setMode('region'); panel.setMode('pick');
r.staleAcrossModeChange = panel.accept(Object.assign({ capture_id: 'stale' }, pickRaw()));
announce('offed'); panel.setMode('off'); panel.setMode('pick');
r.staleAcrossOff = panel.accept(Object.assign({ capture_id: 'offed' }, pickRaw()));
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
    assert out["staleAcrossModeChange"] is None and out["staleAcrossOff"] is None
    assert out["regionFast"] is True and out["regionNoId"] is None
    assert out["startReturnsNothing"] is None and out["badId"] is None


def test_the_capture_window_is_the_helpers_capture_timeout_plus_a_margin():
    js = PANEL.read_text()
    helper = (ROOT / "app" / "web" / "static" / "artifacts" / "ask-helper.js").read_text()
    assert "var CAPTURE_WINDOW_MS = 6000;" in js
    assert "var CAPTURE_TIMEOUT_MS = 5000;" in helper
    assert "var MAX_RANGE_MEASURES = 2000;" in helper


@pytest.mark.parametrize(
    "over",
    [
        "{ text: '', query: null, chart: null }",
        "{ text: '   ', query: null, chart: null }",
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
        "{ text: '', queries: [] }",
        "{ text: 'x'.repeat(4001) }",
        "{ queries: Array(11).fill('q') }",
        "{ queries: ['q'.repeat(65)] }",
        "{ keys: Array(21).fill('k') }",
        "{ queries_omitted: -1 }",
        "{ queries_omitted: 1.5 }",
        "{ queries_omitted: '2' }",
        "{ queries_omitted: 10001 }",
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


def test_a_selection_without_text_is_accepted_when_it_carries_a_binding_or_a_chart_hit():
    out = _node(
        r"""
const r = {};
panel.setMode('pick');
r.chartOnly = panel.accept(pick({ text: '', query: null, keys: [], chart: { kind: 'canvas' }, section: '' }));
r.chartOnlyChip = panel.describe();
panel.clear();
r.queryOnly = !!panel.accept(pick({ text: '', chart: null, keys: [] }));
panel.clear();
r.nothing = panel.accept(pick({ text: '', chart: null, query: null, keys: ['DE'], section: 'S' }));
panel.setMode('region');
r.queriesOnly = !!panel.accept(region({ text: '' }));
r.queriesOnlyChip = panel.describe().text;
panel.clear();
r.emptyRegion = panel.accept(region({ text: '', queries: [] }));
console.log(JSON.stringify(r));
"""
    )
    assert out["chartOnly"]["text"] == "" and out["chartOnlyChip"]["text"] == "chart element"
    assert out["queryOnly"] is True and out["nothing"] is None
    assert (
        out["queriesOnly"] is True
        and out["queriesOnlyChip"] == "region with 2 queries · queries: kpis, revenue_by_region"
    )
    assert out["emptyRegion"] is None


def test_the_caps_are_inclusive_and_blank_keys_are_dropped():
    out = _node(
        r"""
panel.setMode('pick');
const p = panel.accept(pick({ text: 't'.repeat(2000), query: 'q'.repeat(64), keys: Array(18).fill('k'.repeat(200)).concat(['', '  ']), section: 's'.repeat(200) }));
panel.setMode('region');
const r = panel.accept(region({ text: 't'.repeat(4000), queries: Array.from({length: 10}, (_, i) => 'q' + i) }));
console.log(JSON.stringify({ p: !!p, pkeys: p && p.keys.length, r: !!r, rq: r && r.queries.length }));
"""
    )
    assert out == {"p": True, "pkeys": 18, "r": True, "rq": 10}


def test_omitted_queries_are_accepted_bounded_and_said_in_the_chip():
    out = _node(
        r"""
panel.setMode('region');
const r = panel.accept(region({ queries_omitted: 2 }));
const chip = panel.describe().text;
panel.clear();
const one = panel.accept(region({ queries_omitted: 1 })) && panel.describe().text;
console.log(JSON.stringify({ omitted: r.queries_omitted, chip, one, payload: panel.payload().queries_omitted }));
"""
    )
    assert out["omitted"] == 2 and "(+2 more queries omitted)" in out["chip"]
    assert "(+1 more query omitted)" in out["one"] and out["payload"] == 1


def test_the_chip_description_is_text_only_and_says_what_was_picked():
    out = _node(
        r"""
const r = {};
panel.setMode('pick');
panel.accept(pick());
r.pick = panel.describe();
panel.accept(pick({ query: null, section: '', chart: null }));
r.pickPlain = panel.describe();
panel.accept(pick({ text: '<b>bold</b> ' + 'long '.repeat(80), chart: null }));
r.pickLong = panel.describe();
panel.setMode('region');
panel.accept(region());
r.region = panel.describe();
panel.accept(region({ queries: [] }));
r.regionPlain = panel.describe();
panel.setMode('text');
panel.clear();
panel.accept({ type: 'ask-select', exact: 'grew 12 %', prefix: 'the US ', suffix: ' year' });
r.text = panel.describe();
r.none = P.describe(null);
console.log(JSON.stringify(r));
"""
    )
    assert (out["pick"]["label"], out["pick"]["text"]) == (
        "Picked",
        "Revenue ($k): DE = 210 · chart: Revenue ($k) · query: revenue_by_region · under “Revenue by region”",
    )
    assert (out["pickPlain"]["label"], out["pickPlain"]["text"]) == ("Picked", "Revenue ($k): DE = 210")
    assert out["pickLong"]["text"].startswith("<b>bold</b> long long") and "…" in out["pickLong"]["text"]
    assert (out["region"]["label"], out["region"]["text"]) == (
        "Region",
        "Costs stayed flat. · queries: kpis, revenue_by_region",
    )
    assert (out["regionPlain"]["label"], out["regionPlain"]["text"]) == ("Region", "Costs stayed flat.")
    assert out["text"]["label"] == "Selected" and out["text"]["text"] == "grew 12 %"
    assert out["text"]["truncated"] is False
    assert out["none"] == {"label": "", "text": "", "full": "", "truncated": False}


def test_the_description_carries_the_full_text_for_the_chip_to_show():
    """The chip cannot be an excerpt alone: a 160-character excerpt hides
    what author code may have put in the other 1 840. The description
    hands the page the full text."""
    out = _node(
        r"""
panel.setMode('pick');
panel.accept(pick({ text: 'A'.repeat(500) }));
const d = panel.describe();
panel.setMode('region');
panel.accept(region());
const r = panel.describe();
console.log(JSON.stringify({ dText: d.text.length, dFull: d.full.length, rFull: r.full, sameWhenShort: r.text.indexOf(r.full) === 0 }));
"""
    )
    assert out["dText"] < 300 and out["dFull"] == 500
    assert out["rFull"] == "Costs stayed flat." and out["sameWhenShort"] is True


def test_the_payload_is_the_protocols_shape():
    out = _node(
        r"""
const r = {};
r.empty = panel.payload() === undefined;
panel.setMode('text');
panel.clear();
panel.accept({ type: 'ask-select', exact: 'grew 12 %', prefix: 'the US ', suffix: ' year' });
r.text = panel.payload();
panel.setMode('pick');
panel.accept(pick());
r.pick = panel.payload();
panel.setMode('region');
panel.accept(region());
r.region = panel.payload();
panel.clear();
r.afterClear = panel.payload() === undefined;
console.log(JSON.stringify(r));
"""
    )
    assert out["empty"] is True
    # A text selection rides in the phase-2 shape, no `kind`.
    assert out["text"] == {"exact": "grew 12 %", "prefix": "the US ", "suffix": " year"}
    assert list(out["pick"]) == ["kind", "text", "query", "keys", "chart", "section"]  # no capture_id, no image
    assert out["pick"]["kind"] == "pick"
    assert list(out["region"]) == ["kind", "rect", "text", "queries", "queries_omitted", "keys"]
    assert out["region"]["queries_omitted"] == 0
    assert out["afterClear"] is True


def test_the_module_is_a_classic_script_with_no_markup_or_image_apis():
    js = PANEL.read_text()
    for forbidden in (
        "innerHTML",
        "insertAdjacentHTML",
        "document.write",
        "eval(",
        "new Function",
        "fetch(",
    ):
        assert forbidden not in js, forbidden
    assert "window.ArtifactSelectionPanel = {" in js
    assert 'var MODES = ["off", "text", "pick", "region"];' in js


PNG = "data:image/png;base64,iVBORw0KGgo="


@pytest.mark.parametrize(
    "over",
    [
        "{ image: 'data:image/svg+xml,<svg/>' }",
        "{ image: 'data:image/png;base64,' + 'A'.repeat(2100000) }",
        "{ image: 7 }",
        "{ image_error: 'screenshot' }",
        "{ image_error: 'over_limit' }",
        "{ image: 'data:image/png;base64,AAAA', image_error: 'blank' }",
    ],
)
def test_a_pick_with_a_malformed_image_field_is_dropped_whole(over):
    out = _node(
        f"""
panel.setMode('pick');
const bad = panel.accept(pick({over}));
console.log(JSON.stringify({{ bad, staged: panel.staged() }}));
"""
    )
    assert out["bad"] is None and out["staged"] is None


@pytest.mark.parametrize(
    "over",
    [
        "{ images: ['data:image/png;base64,AAAA'].concat(Array(3).fill('data:image/png;base64,AAAA')) }",
        "{ images: ['data:image/jpeg;base64,AAAA'] }",
        "{ images: 'data:image/png;base64,AAAA' }",
        "{ image_errors: ['blank', 'blank', 'blank', 'blank'] }",
        "{ image_errors: ['nope'] }",
    ],
)
def test_a_region_with_a_malformed_image_field_is_dropped_whole(over):
    out = _node(
        f"""
panel.setMode('region');
const bad = panel.accept(region({over}));
console.log(JSON.stringify({{ bad, staged: panel.staged() }}));
"""
    )
    assert out["bad"] is None and out["staged"] is None


def test_an_image_or_an_image_error_is_a_selection_described_and_sent():
    out = _node(
        f"""
const png = '{PNG}';
const r = {{}};
panel.setMode('pick');
r.imageOnly = !!panel.accept(pick({{ text: '', query: null, keys: [], chart: null, section: '', image: png }}));
r.imageChip = panel.describe();
r.imagePayload = panel.payload();
r.errorOnly = !!panel.accept(pick({{ text: '', query: null, keys: [], chart: null, section: '', image_error: 'svg_not_captured' }}));
r.errorChip = panel.describe();
r.errorPayload = panel.payload();
panel.setMode('region');
r.region = !!panel.accept(region({{ text: '', queries: [], images: [png, png], image_errors: ['tainted'] }}));
r.regionChip = panel.describe();
r.regionPayload = panel.payload();
r.errorRegion = !!panel.accept(region({{ text: '', queries: [], image_errors: ['blank'] }}));
r.errorRegionChip = panel.describe().text;
console.log(JSON.stringify(r));
"""
    )
    assert out["imageOnly"] is True
    assert out["imageChip"]["text"] == "chart image · chart image attached"
    assert out["imageChip"]["images"] == [PNG]
    assert out["imagePayload"]["image"] == PNG and "image_error" not in out["imagePayload"]
    assert out["errorOnly"] is True
    assert out["errorChip"]["text"] == "chart image (not captured) · image unavailable (svg_not_captured)"
    assert "images" not in out["errorChip"]
    assert out["errorPayload"]["image_error"] == "svg_not_captured" and "image" not in out["errorPayload"]
    assert out["region"] is True
    assert out["regionChip"]["text"] == "region with 2 charts · 2 chart images attached · 1 image unavailable"
    assert out["regionChip"]["images"] == [PNG, PNG]
    assert out["regionPayload"]["images"] == [PNG, PNG] and out["regionPayload"]["image_errors"] == ["tainted"]
    assert out["errorRegion"] is True
    assert out["errorRegionChip"] == "region with 1 chart (not captured) · 1 image unavailable"


def test_a_staged_chip_is_never_replaced_by_a_frame_message_in_any_mode():
    out = _node(
        r"""
const r = {};
panel.setMode('text');
panel.accept({ type: 'ask-select', exact: 'reader text' });
r.textSwap = panel.accept({ type: 'ask-select', exact: 'author text' });
panel.setMode('pick');
r.pickStartRefused = panel.accept({ type: 'ask-capture-start', id: 'z' });
r.pickSwap = panel.accept(Object.assign({ capture_id: 'z' }, pickRaw({ text: 'author pick' })));
r.kept = panel.staged().exact;
console.log(JSON.stringify(r));
"""
    )
    assert out["textSwap"] is None and out["pickSwap"] is None and out["kept"] == "reader text"


def test_the_description_flags_truncation_for_every_kind():
    out = _node(
        r"""
const r = {};
const long = 'word '.repeat(60);
panel.setMode('text');
panel.accept({ type: 'ask-select', exact: long });
r.text = panel.describe();
panel.clear();
panel.setMode('pick');
panel.accept(pick({ text: long }));
r.pick = panel.describe();
panel.clear();
panel.accept(pick({ text: 'short' }));
r.short = panel.describe();
console.log(JSON.stringify(r));
"""
    )
    assert out["text"]["truncated"] is True and out["text"]["text"].endswith("…") and len(out["text"]["text"]) <= 160
    assert out["pick"]["truncated"] is True
    assert out["short"]["truncated"] is False
