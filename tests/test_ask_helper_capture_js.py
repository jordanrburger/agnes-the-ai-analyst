"""The pure half of ``ask-helper.js`` (Ask Agnes phase 3) run under node:
the message builders cap every field of an ``ask-pick`` / ``ask-region``
exactly as the server re-caps them, the chart hit-testing names a real
bar or point and never fabricates one, the region helpers keep only the
words and the bound queries the box actually covers. No DOM: the functions
are sliced out of the helper by name, so a drift between the builder and
the caps the server pins (``app/chat/artifact_selection_rich``) fails
here."""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
HELPER = ROOT / "app" / "web" / "static" / "artifacts" / "ask-helper.js"

_PURE = (
    "pngBytes",
    "captureScale",
    "imageFields",
    "clip",
    "clipList",
    "normRect",
    "roundRect",
    "intersects",
    "chartField",
    "pickMessage",
    "regionMessage",
    "pairValue",
    "pairHit",
    "barLayout",
    "echartsHitFor",
    "rankQueries",
    "wordSpans",
    "wordsInRect",
)

_CAPS = r"""
var MAX_PICK_TEXT = 2000, MAX_REGION_TEXT = 4000, MAX_QUERY = 64, MAX_KEYS = 20, MAX_KEY = 200,
    MAX_QUERIES = 10, MAX_SECTION = 200, MAX_CHART_FIELD = 200, MAX_CHART_VALUE = 64, HIT_PX = 12,
    MAX_PAIR_POINTS = 5000, MAX_IMAGE_BYTES = 1572864, MAX_SIDE = 2048, MAX_PIXELS = 4194304, MAX_REGION_IMAGES = 3,
    PNG_PREFIX = "data:image/png;base64,", IMAGE_ERRORS = ["blank", "tainted", "too_large", "failed", "svg_not_captured"];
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
        ("MAX_CHART_FIELD", rich.MAX_CHART_FIELD),
        ("MAX_CHART_VALUE", rich.MAX_CHART_VALUE),
    ):
        assert f"var {name} = {value};" in js, name


def test_a_pick_message_caps_every_field_and_keeps_the_schema():
    out = _node(
        r"""
const long = 'x'.repeat(5000);
const m = pickMessage({
  capture_id: 'c1-abc',
  text: '  Revenue\n\n($k):   DE = 210 ' + long, query: 'q'.repeat(100),
  keys: Array.from({length: 30}, (_, i) => 'k' + i + 'z'.repeat(300)).concat(['', '  ', 'k0']),
  chart: { kind: 'chartjs', dataset: 'd'.repeat(300), label: 'DE', value: 210, extra: 'dropped' },
  section: 's'.repeat(300),
});
console.log(JSON.stringify({ keys: Object.keys(m), type: m.type, text: m.text.length, textHead: m.text.slice(0, 22),
  query: m.query.length, nkeys: m.keys.length, keylen: m.keys[0].length, chart: m.chart,
  section: m.section.length, chartKeys: Object.keys(m.chart), cid: m.capture_id }));
"""
    )
    assert out["keys"] == ["type", "capture_id", "text", "query", "keys", "chart", "section"]
    assert out["type"] == "ask-pick" and out["cid"] == "c1-abc"
    assert out["text"] == 2000 and out["textHead"] == "Revenue ($k): DE = 210"
    assert out["query"] == 64 and out["nkeys"] == 20 and out["keylen"] == 200 and out["section"] == 200
    assert out["chartKeys"] == ["kind", "dataset", "label", "value"]
    assert out["chart"]["dataset"] == "d" * 200 and out["chart"]["value"] == 210


def test_a_pick_without_binding_or_chart_sends_nulls_not_strings():
    out = _node(
        r"""
const m = pickMessage({ text: 'Plain card', query: null, keys: [], chart: null, section: '' });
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
        "section": "",
    }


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


def test_a_region_message_caps_lists_dedupes_and_carries_the_omitted_count():
    out = _node(
        r"""
const m = regionMessage({
  capture_id: 'c2-def',
  rect: { x: 10.4, y: -3, width: 300.6, height: 200 },
  text: ' a  b ' + 'x'.repeat(5000),
  queries: Array.from({length: 15}, (_, i) => 'q' + (i % 12)),
  queries_omitted: 3.7,
  keys: ['k1', 'k1', 'k2'],
});
console.log(JSON.stringify(m));
"""
    )
    assert list(out) == ["type", "capture_id", "rect", "text", "queries", "queries_omitted", "keys"]
    assert out["capture_id"] == "c2-def"
    assert out["rect"] == {"x": 10, "y": 0, "width": 301, "height": 200}
    assert len(out["text"]) == 4000 and out["text"].startswith("a b x")
    assert out["queries"] == [f"q{i}" for i in range(10)]
    assert out["queries_omitted"] == 4
    assert out["keys"] == ["k1", "k2"]


def test_geometry_helpers():
    out = _node(
        r"""
console.log(JSON.stringify({
  rect: normRect({ x: 50, y: 60 }, { x: 10, y: 20 }),
  hit: intersects({ left: 0, right: 10, top: 0, bottom: 10, width: 10, height: 10 }, { x: 5, y: 5, width: 20, height: 20 }),
  miss: intersects({ left: 0, right: 10, top: 0, bottom: 10, width: 10, height: 10 }, { x: 10, y: 10, width: 20, height: 20 }),
  empty: intersects({ left: 0, right: 0, top: 0, bottom: 0, width: 0, height: 0 }, { x: -5, y: -5, width: 20, height: 20 }),
  neg: regionMessage({ rect: { x: 0, y: 0, width: 1, height: 1 }, text: 't', queries_omitted: -4 }).queries_omitted,
}));
"""
    )
    assert out["rect"] == {"x": 10, "y": 20, "width": 40, "height": 40}
    assert out["hit"] is True and out["miss"] is False and out["empty"] is False
    assert out["neg"] == 0


# ---------------------------------------------------------------------------
# ECharts hit-testing on scripted charts
# ---------------------------------------------------------------------------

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


def test_grouped_echarts_bars_are_hit_by_their_own_rendered_rectangle():
    """Two bar series share each category band, side by side. With the
    instance's own layout (`getModel().getSeriesByIndex(i).getData()
    .getItemLayout(idx)`) a click on the SECOND series' bar names the
    second series — the category centre would have named the first."""
    out = _node(
        r"""
/* Category DE centred at x=200; series A's bar spans x 160..195, series B's x 205..240 (both from y=300 up). */
const opt = { xAxis: [{ type: 'category', data: ['US', 'DE'] }],
  series: [{ type: 'bar', name: 'A', data: [100, 210] }, { type: 'bar', name: 'B', data: [80, 150] }] };
const layouts = {
  0: { 0: { x: 60, y: 200, width: 35, height: 100 }, 1: { x: 160, y: 90, width: 35, height: 210 } },
  1: { 0: { x: 105, y: 220, width: 35, height: 80 }, 1: { x: 205, y: 150, width: 35, height: 150 } },
};
const chart = {
  getOption: () => opt,
  containPixel: () => true,
  convertFromPixel: (f, px) => [(px[0] - 100) / 100, 300 - px[1]],
  convertToPixel: (f, pt) => [100 + pt[0] * 100, 300 - pt[1]],
  getModel: () => ({ getSeriesByIndex: (i) => ({ getData: () => ({ getItemLayout: (idx) => layouts[i][idx] }) }) }),
};
const noLayout = Object.assign({}, chart, { getModel: undefined });
console.log(JSON.stringify([
  echartsHitFor(chart, [220, 200]),    // inside B's DE bar
  echartsHitFor(chart, [175, 200]),    // inside A's DE bar
  echartsHitFor(chart, [200, 200]),    // the gap between the two bars: nothing
  echartsHitFor(chart, [220, 120]),    // above B's bar top (150): nothing
  echartsHitFor(noLayout, [220, 200]), // no layout exposed: the band fallback names the category's first series
]));
"""
    )
    assert out[0] == {"kind": "echarts", "dataset": "B", "label": "DE", "value": 150}
    assert out[1] == {"kind": "echarts", "dataset": "A", "label": "DE", "value": 210}
    assert out[2] == {"kind": "echarts"} and out[3] == {"kind": "echarts"}
    assert out[4] == {"kind": "echarts", "dataset": "A", "label": "DE", "value": 210}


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


# ---------------------------------------------------------------------------
# Region helpers
# ---------------------------------------------------------------------------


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
console.log(JSON.stringify({ all, capped, many }));
"""
    )
    assert out["all"] == {"names": ["big", "half", "edge", "tie-a", "tie-b"], "omitted": 0}
    assert out["capped"] == {"names": ["big", "half"], "omitted": 3}
    assert out["many"]["names"] == [f"q{i}" for i in range(10)] and out["many"]["omitted"] == 5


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
    # Over the budget: excluded, and the budget is NOT spent on the refusal.
    assert out["short"] is None and out["left2"] == 2
    assert out["empty"] == ""


def test_the_helper_image_caps_match_the_servers():
    from app.chat import artifact_selection_rich as rich
    from src.artifacts import selection_images as si

    js = HELPER.read_text()
    assert f"var MAX_IMAGE_BYTES = {si.MAX_IMAGE_DECODED_BYTES};" in js
    assert f"var MAX_SIDE = {si.MAX_IMAGE_SIDE};" in js
    assert f"var MAX_PIXELS = {si.MAX_IMAGE_PIXELS};" in js
    assert f"var MAX_REGION_IMAGES = {rich.MAX_REGION_IMAGES};" in js
    assert f'var PNG_PREFIX = "{si.IMAGE_PREFIX}";' in js
    assert json.dumps(sorted(rich.IMAGE_ERRORS)) == json.dumps(
        sorted(json.loads(js.split("var IMAGE_ERRORS = ", 1)[1].split(";", 1)[0]))
    )
    for api in ("XMLSerializer", "new Image(", "Blob(", "createObjectURL", "fetch(", "XMLHttpRequest", "foreignObject"):
        assert api not in js, api


def test_capture_scale_keeps_every_copy_under_the_side_and_area_caps():
    out = _node(
        r"""
const cases = [[400, 300], [2048, 2048], [4000, 1000], [3000, 3000], [12000, 9000], [100000, 1], [0, 5], [5, -1], [NaN, 3]];
console.log(JSON.stringify(cases.map(([w, h]) => {
  const s = captureScale(w, h);
  return [s, Math.floor(w * s), Math.floor(h * s)];
})));
"""
    )
    for scale, w, h in out[:6]:
        assert 0 < scale <= 1 and max(w, h) <= 2048 and w * h <= 2048 * 2048
    assert out[0][0] == 1 and out[1][0] == 1
    assert [o[0] for o in out[6:]] == [0, 0, 0]


def test_image_fields_pass_a_png_or_a_known_error_and_nothing_else():
    out = _node(
        r"""
const png = 'data:image/png;base64,AAAA';
console.log(JSON.stringify([
  imageFields({ image: png }), imageFields({ image: 'data:image/svg+xml,<svg/>' }), imageFields({ error: 'blank' }),
  imageFields({ error: 'anything else' }), imageFields(null), pngBytes('data:image/png;base64,AAAA'), pngBytes('data:image/png;base64,AA==')
]));
"""
    )
    assert out[0] == {"image": "data:image/png;base64,AAAA", "image_error": None}
    assert out[1] == {"image": None, "image_error": None}
    assert out[2] == {"image": None, "image_error": "blank"}
    assert out[3] == {"image": None, "image_error": "failed"}
    assert out[4] == {"image": None, "image_error": None}
    assert out[5:] == [3, 1]


def test_pick_and_region_messages_carry_images_only_when_there_are_some():
    out = _node(
        r"""
const png = 'data:image/png;base64,AAAA';
const plain = pickMessage({ text: 't' });
const withImage = pickMessage({ text: '', chart: { kind: 'canvas' }, image: { image: png } });
const withError = pickMessage({ text: '', chart: { kind: 'svg' }, image: { error: 'svg_not_captured' } });
const region = regionMessage({ rect: { x: 0, y: 0, width: 5, height: 5 }, text: '',
  images: [{ image: png }, { error: 'blank' }, { image: png }, { image: png }, { image: png }] });
const bare = regionMessage({ rect: { x: 0, y: 0, width: 5, height: 5 }, text: 'x', images: [null] });
console.log(JSON.stringify({ plain: Object.keys(plain), withImage: [withImage.image, 'image_error' in withImage],
  withError: ['image' in withError, withError.image_error], region: [region.images.length, region.image_errors],
  bare: Object.keys(bare) }));
"""
    )
    assert out["plain"] == ["type", "capture_id", "text", "query", "keys", "chart", "section"]
    assert out["withImage"] == ["data:image/png;base64,AAAA", False]
    assert out["withError"] == [False, "svg_not_captured"]
    assert out["region"] == [2, ["blank"]]
    assert out["bare"] == ["type", "capture_id", "rect", "text", "queries", "queries_omitted", "keys"]
