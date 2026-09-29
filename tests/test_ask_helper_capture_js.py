"""The pure half of ``ask-helper.js`` (Ask Agnes phase 3) run under node:
the message builders cap every field of an ``ask-pick`` / ``ask-region``
exactly as the server re-caps them, the image result maps to the closed
``image_error`` vocabulary, and the geometry helpers behave. No DOM: the
functions are sliced out of the helper by name, so a drift between the
builder and the caps the server pins (``app/chat/artifact_selection_rich``)
fails here."""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
HELPER = ROOT / "app" / "web" / "static" / "artifacts" / "ask-helper.js"

_PURE = (
    "clip",
    "clipList",
    "pngBytes",
    "normRect",
    "roundRect",
    "intersects",
    "imageFields",
    "chartField",
    "pickMessage",
    "regionMessage",
    "echartsHitFor",
    "pairValue",
    "pairHit",
    "captureScale",
    "wordSpans",
    "wordsInRect",
    "rankQueries",
)

_CAPS = r"""
var MAX_PICK_TEXT = 2000, MAX_REGION_TEXT = 4000, MAX_QUERY = 64, MAX_KEYS = 20, MAX_KEY = 200,
    MAX_QUERIES = 10, MAX_SECTION = 200, MAX_CHART_FIELD = 200, MAX_CHART_VALUE = 64, MAX_REGION_IMAGES = 3, HIT_PX = 12;
var IMAGE_ERRORS = ["blank", "tainted", "too_large", "failed", "svg_not_captured"];
var MAX_SIDE = 2048, MAX_PIXELS = 2048 * 2048, MAX_PAIR_POINTS = 5000;
"""


def _function_body(js: str, name: str) -> str:
    start = js.index(f"  function {name}(")
    depth = 0
    for i in range(start, len(js)):
        if js[i] == "{":
            depth += 1
        elif js[i] == "}":
            depth -= 1
            if depth == 0:
                return js[start : i + 1]
    raise AssertionError(name)


def _pure() -> str:
    js = HELPER.read_text()
    return _CAPS + "\n".join(_function_body(js, n) for n in _PURE)


def _node(body: str) -> dict:
    node = shutil.which("node")
    if not node:
        pytest.skip("node not available")
    out = subprocess.run([node, "-"], input=_pure() + "\n" + body, capture_output=True, text=True, check=False)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout.strip().splitlines()[-1])


def test_the_helper_caps_match_the_servers():
    from app.chat import artifact_selection_rich as rich

    js = HELPER.read_text()
    for name, value in (
        ("MAX_PICK_TEXT", rich.MAX_PICK_TEXT),
        ("MAX_REGION_TEXT", rich.MAX_REGION_TEXT),
        ("MAX_QUERY", rich.MAX_QUERY),
        ("MAX_KEYS", rich.MAX_KEYS),
        ("MAX_KEY", rich.MAX_KEY),
        ("MAX_QUERIES", rich.MAX_QUERIES),
        ("MAX_SECTION", rich.MAX_SECTION),
        ("MAX_REGION_IMAGES", rich.MAX_REGION_IMAGES),
        ("MAX_CHART_FIELD", rich.MAX_CHART_FIELD),
        ("MAX_CHART_VALUE", rich.MAX_CHART_VALUE),
    ):
        assert f"var {name} = {value};" in js, name


def test_a_pick_message_caps_every_field_and_keeps_the_schema():
    out = _node(
        r"""
const long = 'x'.repeat(5000);
const m = pickMessage({
  text: '  Revenue\n\n($k):   DE = 210 ' + long, query: 'q'.repeat(100),
  keys: Array.from({length: 30}, (_, i) => 'k' + i + 'z'.repeat(300)).concat(['', '  ', 'k0']),
  chart: { kind: 'chartjs', dataset: 'd'.repeat(300), label: 'DE', value: 210, extra: 'dropped' },
  image: { image: 'data:image/png;base64,AAAA' }, section: 's'.repeat(300),
});
console.log(JSON.stringify({ keys: Object.keys(m), type: m.type, text: m.text.length, textHead: m.text.slice(0, 22),
  query: m.query.length, nkeys: m.keys.length, keylen: m.keys[0].length, chart: m.chart, image: m.image,
  err: m.image_error, section: m.section.length, chartKeys: Object.keys(m.chart) }));
"""
    )
    assert out["keys"] == ["type", "capture_id", "text", "query", "keys", "chart", "image", "image_error", "section"]
    assert out["type"] == "ask-pick"
    assert out["text"] == 2000 and out["textHead"] == "Revenue ($k): DE = 210"
    assert out["query"] == 64 and out["nkeys"] == 20 and out["keylen"] == 200 and out["section"] == 200
    assert out["chartKeys"] == ["kind", "dataset", "label", "value"]
    assert out["chart"]["dataset"] == "d" * 200 and out["chart"]["value"] == 210
    assert out["image"] == "data:image/png;base64,AAAA" and out["err"] is None


def test_a_pick_without_binding_or_chart_sends_nulls_not_strings():
    out = _node(
        r"""
const m = pickMessage({ text: 'Plain card', query: null, keys: [], chart: null, image: null, section: '' });
console.log(JSON.stringify(m));
"""
    )
    assert out == {
        "type": "ask-pick",
        "capture_id": "",
        "text": "Plain card",
        "query": None,
        "keys": [],
        "chart": None,
        "image": None,
        "image_error": None,
        "section": "",
    }


@pytest.mark.parametrize(
    "result, image, error",
    [
        ("{ image: 'data:image/png;base64,AA==' }", "data:image/png;base64,AA==", None),
        ("{ error: 'blank' }", None, "blank"),
        ("{ error: 'tainted' }", None, "tainted"),
        ("{ error: 'too_large' }", None, "too_large"),
        ("{ error: 'failed' }", None, "failed"),
        ("{ error: 'svg_not_captured' }", None, "svg_not_captured"),
        ("{ error: 'SecurityError: whatever' }", None, "failed"),
        ("null", None, None),
        ("undefined", None, None),
    ],
)
def test_image_results_map_onto_the_closed_error_vocabulary(result, image, error):
    out = _node(f"console.log(JSON.stringify(imageFields({result})));")
    assert out == {"image": image, "image_error": error}


def test_a_chart_hit_with_a_string_or_non_finite_value_is_bounded():
    out = _node(
        r"""
console.log(JSON.stringify([
  chartField({ kind: 'echarts', dataset: 'series 0', label: 'DE', value: 'v'.repeat(100) }),
  chartField({ kind: 'chartjs', label: 3, value: NaN }),
  chartField({ kind: 'chartjs', value: Infinity }),
  chartField({ kind: 'svg' }),
  chartField(null),
]));
"""
    )
    assert out[0] == {"kind": "echarts", "dataset": "series 0", "label": "DE", "value": "v" * 64}
    assert out[1] == {"kind": "chartjs", "label": "3", "value": "NaN"}
    assert out[2] == {"kind": "chartjs", "value": "Infinity"}
    assert out[3] == {"kind": "svg"} and out[4] is None


def test_a_region_message_caps_lists_dedupes_and_splits_images_from_errors():
    out = _node(
        r"""
const m = regionMessage({
  rect: { x: 10.4, y: -3, width: 300.6, height: 200 },
  text: ' a  b ' + 'x'.repeat(5000),
  queries: Array.from({length: 15}, (_, i) => 'q' + (i % 12)),
  keys: ['k1', 'k1', 'k2'],
  images: [{ image: 'data:image/png;base64,AA==' }, { error: 'blank' }, { error: 'weird' }, { image: 'data:image/png;base64,BB==' }],
});
console.log(JSON.stringify(m));
"""
    )
    assert list(out) == [
        "type",
        "capture_id",
        "rect",
        "text",
        "queries",
        "queries_omitted",
        "keys",
        "images",
        "image_errors",
    ]
    assert out["rect"] == {"x": 10, "y": 0, "width": 301, "height": 200}
    assert len(out["text"]) == 4000 and out["text"].startswith("a b x")
    assert out["queries"] == [f"q{i}" for i in range(10)]
    assert out["keys"] == ["k1", "k2"]
    # Only the first MAX_REGION_IMAGES results are considered: one image, two errors.
    assert out["images"] == ["data:image/png;base64,AA=="]
    assert out["image_errors"] == ["blank", "failed"]


def test_png_bytes_and_geometry_helpers():
    out = _node(
        r"""
console.log(JSON.stringify({
  b0: pngBytes('data:image/png;base64,'), b1: pngBytes('data:image/png;base64,AA=='), b3: pngBytes('data:image/png;base64,AAAA'),
  b2: pngBytes('data:image/png;base64,AAA='), none: pngBytes('nope'),
  rect: normRect({ x: 50, y: 60 }, { x: 10, y: 20 }),
  hit: intersects({ left: 0, right: 10, top: 0, bottom: 10, width: 10, height: 10 }, { x: 5, y: 5, width: 20, height: 20 }),
  miss: intersects({ left: 0, right: 10, top: 0, bottom: 10, width: 10, height: 10 }, { x: 10, y: 10, width: 20, height: 20 }),
  empty: intersects({ left: 0, right: 0, top: 0, bottom: 0, width: 0, height: 0 }, { x: -5, y: -5, width: 20, height: 20 }),
}));
"""
    )
    assert (out["b0"], out["b1"], out["b3"], out["b2"], out["none"]) == (0, 1, 3, 2, 0)
    assert out["rect"] == {"x": 10, "y": 20, "width": 40, "height": 40}
    assert out["hit"] is True and out["miss"] is False and out["empty"] is False


_ECHARTS_FAKE = r"""
/* A cartesian bar+line chart, 4 categories centred at x=100/200/300/400
   (band 100 px), baseline y=300, 1 px per unit of value: the US bar spans
   y 180..300, DE 90..300, CZ 205..300, UK 120..300; the Target line sits
   at y=150 on every category. */
const opt = { xAxis: [{ type: 'category', data: ['US', 'DE', 'CZ', 'UK'] }],
  series: [{ type: 'bar', name: 'Revenue', data: [120, 210, 95, 180] }, { type: 'line', name: 'Target', data: [150, 150, 150, 150] }] };
const chart = {
  getOption: () => opt,
  containPixel: (finder, px) => px[0] >= 50 && px[0] <= 450 && px[1] >= 0 && px[1] <= 300,
  convertFromPixel: (finder, px) => [(px[0] - 100) / 100, 300 - px[1]],
  convertToPixel: (finder, pt) => [100 + pt[0] * 100, 300 - pt[1]],
};
"""


@pytest.mark.parametrize(
    "px, expected",
    [
        ("[200, 200]", {"kind": "echarts", "dataset": "Revenue", "label": "DE", "value": 210}),  # inside DE's bar
        (
            "[220, 100]",
            {"kind": "echarts", "dataset": "Revenue", "label": "DE", "value": 210},
        ),  # still inside the bar's box
        ("[200, 40]", {"kind": "echarts"}),  # above DE's bar top (y=90): empty grid, no fabricated point
        (
            "[300, 152]",
            {"kind": "echarts", "dataset": "Target", "label": "CZ", "value": 150},
        ),  # on the line point, above CZ's bar
        ("[300, 180]", {"kind": "echarts"}),  # between the line (150) and CZ's bar top (205): nothing
        ("[150, 250]", {"kind": "echarts"}),  # between two bands: outside every bar's box
        ("[20, 250]", {"kind": "echarts"}),  # outside the grid
    ],
)
def test_an_echarts_hit_names_a_real_bar_or_point_and_never_fabricates_one(px, expected):
    out = _node(_ECHARTS_FAKE + f"console.log(JSON.stringify(echartsHitFor(chart, {px})));")
    assert out == expected


def test_an_echarts_chart_without_a_cartesian_series_answers_the_generic_descriptor():
    out = _node(
        r"""
const chart = { getOption: () => ({ series: [{ type: 'pie', data: [{ value: 1, name: 'a' }] }] }), containPixel: () => true,
  convertFromPixel: () => { throw new Error('no grid'); }, convertToPixel: () => { throw new Error('no grid'); } };
console.log(JSON.stringify(echartsHitFor(chart, [10, 10])));
"""
    )
    assert out == {"kind": "echarts"}


def test_capture_scale_bounds_every_copy_canvas_by_side_and_by_area():
    """No copy canvas is ever allocated above MAX_SIDE a side or MAX_PIXELS
    in area: the copy is pre-sized to the scaled dimensions and drawImage
    scales while drawing (the same guard the removed SVG path lacked)."""
    out = _node(
        r"""
console.log(JSON.stringify([
  captureScale(600, 320), captureScale(2048, 2048), captureScale(10000, 100), captureScale(3000, 3000),
  captureScale(4096, 1024), captureScale(0, 10), captureScale(-5, 10), captureScale(20000, 20000),
]));
"""
    )
    assert out[0] == 1 and out[1] == 1
    assert abs(out[2] - 2048 / 10000) < 1e-9
    assert 3000 * out[3] <= 2048 + 1e-6 and (3000 * out[3]) ** 2 <= 2048 * 2048 + 1
    assert 4096 * out[4] <= 2048 + 1e-6 and (4096 * out[4]) * (1024 * out[4]) <= 2048 * 2048 + 1
    assert out[5] == 0 and out[6] == 0
    assert (20000 * out[7]) * (20000 * out[7]) <= 2048 * 2048 + 1


def test_words_in_rect_keeps_only_intersecting_words_and_respects_the_budget():
    out = _node(
        r"""
const rect = { x: 0, y: 20, width: 300, height: 20 };
const rectsFor = (start) => [start < 12 ? { left: start * 10, right: start * 10 + 40, top: 0, bottom: 20, width: 40, height: 20 }
                                        : { left: (start - 12) * 10, right: (start - 12) * 10 + 40, top: 20, bottom: 40, width: 40, height: 20 }];
const b1 = { left: 100 };
const a = wordsInRect('alpha beta  gamma delta', rect, rectsFor, b1);
const b2 = { left: 2 };
const short = wordsInRect('alpha beta  gamma delta', rect, rectsFor, b2);
console.log(JSON.stringify({ spans: wordSpans('  a  bb ccc '), a, left: b1.left, short, left2: b2.left, empty: wordsInRect('   ', rect, rectsFor, { left: 5 }) }));
"""
    )
    assert out["spans"] == [
        {"start": 2, "end": 3, "word": "a"},
        {"start": 5, "end": 7, "word": "bb"},
        {"start": 8, "end": 11, "word": "ccc"},
    ]
    assert out["a"] == "gamma delta" and out["left"] == 96
    assert out["short"] is None and out["left2"] == 0
    assert out["empty"] == ""


def test_pick_and_region_messages_carry_the_capture_id_they_were_started_with():
    out = _node(
        r"""
console.log(JSON.stringify([pickMessage({ capture_id: 'c1-abc', text: 't' }).capture_id, regionMessage({ capture_id: 'c2-def', rect: { x: 0, y: 0, width: 1, height: 1 }, text: 't' }).capture_id,
  pickMessage({ text: 't' }).capture_id, Object.keys(pickMessage({ text: 't' }))[1], Object.keys(regionMessage({ rect: { x: 0, y: 0, width: 1, height: 1 } }))[1]]));
"""
    )
    assert out == ["c1-abc", "c2-def", "", "capture_id", "capture_id"]


def test_a_horizontal_echarts_bar_chart_swaps_the_category_axis_and_the_pixel_round_trip():
    """Categories on y: the index comes from pt[1], the value from pt[0],
    and the hit box runs along x from the baseline to the value."""
    out = _node(
        r"""
/* Horizontal bars: value axis x (0 at x=50, 1 px per unit), category axis y (centres 50/100/150/200). */
const opt = { xAxis: [{ type: 'value' }], yAxis: [{ type: 'category', data: ['US', 'DE', 'CZ', 'UK'] }],
  series: [{ type: 'bar', name: 'Revenue', data: [120, 210, 95, 180] }] };
const chart = {
  getOption: () => opt,
  containPixel: (f, px) => px[0] >= 50 && px[0] <= 450 && px[1] >= 25 && px[1] <= 225,
  convertFromPixel: (f, px) => [px[0] - 50, (px[1] - 50) / 50],
  convertToPixel: (f, pt) => [50 + pt[0], 50 + pt[1] * 50],
};
console.log(JSON.stringify([
  echartsHitFor(chart, [150, 100]),   // inside DE's bar (x 50..260, y 80..120)
  echartsHitFor(chart, [150, 115]),   // still inside the band
  echartsHitFor(chart, [300, 100]),   // beyond DE's value (260): empty grid
  echartsHitFor(chart, [100, 150]),   // CZ's bar (x 50..145)
  echartsHitFor(chart, [100, 128]),   // between bands
  echartsHitFor(chart, [10, 100]),    // outside the grid
]));
"""
    )
    assert out[0] == {"kind": "echarts", "dataset": "Revenue", "label": "DE", "value": 210}
    assert out[1] == {"kind": "echarts", "dataset": "Revenue", "label": "DE", "value": 210}
    assert out[2] == {"kind": "echarts"}
    assert out[3] == {"kind": "echarts", "dataset": "Revenue", "label": "CZ", "value": 95}
    assert out[4] == {"kind": "echarts"} and out[5] == {"kind": "echarts"}


def test_region_queries_are_ranked_by_overlap_area_and_the_rest_counted():
    out = _node(
        r"""
const R = (l, t, w, h) => ({ left: l, top: t, right: l + w, bottom: t + h, width: w, height: h });
const box = { x: 0, y: 0, width: 100, height: 100 };
const entries = [
  { name: 'edge', rect: R(90, 0, 100, 100) },      // 10x100 = 1000 inside
  { name: 'big', rect: R(0, 0, 100, 100) },        // 10000
  { name: 'half', rect: R(50, 0, 100, 100) },      // 5000
  { name: 'outside', rect: R(200, 200, 10, 10) },  // none
  { name: 'big', rect: R(0, 0, 50, 50) },          // duplicate name
  { name: 'tie-a', rect: R(0, 80, 20, 100) },      // 20x20 = 400
  { name: 'tie-b', rect: R(80, 80, 20, 100) },     // 400, later in DOM
];
const all = rankQueries(entries, box, 10);
const capped = rankQueries(entries, box, 2);
const many = rankQueries(Array.from({ length: 15 }, (_, i) => ({ name: 'q' + i, rect: R(i, 0, 100, 100) })), box, 10);
console.log(JSON.stringify({ all, capped, many, msg: regionMessage({ rect: box, text: 't', queries: ['a'], queries_omitted: 3.7 }).queries_omitted,
  neg: regionMessage({ rect: box, text: 't', queries_omitted: -4 }).queries_omitted }));
"""
    )
    assert out["all"] == {"names": ["big", "half", "edge", "tie-a", "tie-b"], "omitted": 0}
    assert out["capped"] == {"names": ["big", "half"], "omitted": 3}
    assert out["many"]["names"] == [f"q{i}" for i in range(10)] and out["many"]["omitted"] == 5
    assert out["msg"] == 4 and out["neg"] == 0


def test_an_echarts_scatter_of_coordinate_pairs_names_the_nearest_point():
    """`[x, y]` and `{value: [x, y]}` points: each is converted back to
    pixels and the nearest within 12 px wins (x as the label, y as the
    value); off every point the generic descriptor answers; a series that
    is not pairs still takes the category path."""
    out = _node(
        r"""
const opt = { xAxis: [{ type: 'value' }], yAxis: [{ type: 'value' }],
  series: [{ type: 'scatter', name: 'Deals', data: [[10, 20], { value: [30, 40] }, [50, 60]] }] };
const chart = { getOption: () => opt, containPixel: () => true,
  convertFromPixel: () => { throw new Error('not used for pairs'); },
  convertToPixel: (f, pt) => [pt[0] * 10, 600 - pt[1] * 10] };
const cat = { getOption: () => ({ xAxis: [{ type: 'category', data: ['A', 'B'] }], series: [{ type: 'bar', name: 'S', data: [5, 7] }] }),
  containPixel: () => true, convertFromPixel: () => [1, 3], convertToPixel: (f, pt) => [100 + pt[0] * 100, 300 - pt[1] * 10] };
console.log(JSON.stringify([
  echartsHitFor(chart, [101, 399]),   // 1.4 px from [10, 20]
  echartsHitFor(chart, [305, 205]),   // near {value: [30, 40]}
  echartsHitFor(chart, [200, 500]),   // off every point
  echartsHitFor(cat, [200, 250]),     // category series unaffected
]));
"""
    )
    assert out[0] == {"kind": "echarts", "dataset": "Deals", "label": 10, "value": 20}
    assert out[1] == {"kind": "echarts", "dataset": "Deals", "label": 30, "value": 40}
    assert out[2] == {"kind": "echarts"}
    assert out[3] == {"kind": "echarts", "dataset": "S", "label": "B", "value": 7}
