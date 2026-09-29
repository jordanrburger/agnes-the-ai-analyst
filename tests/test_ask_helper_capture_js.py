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
    "isExternalRef",
    "urlArgs",
    "svgExternalRef",
    "wordSpans",
    "wordsInRect",
)

_CAPS = r"""
var MAX_PICK_TEXT = 2000, MAX_REGION_TEXT = 4000, MAX_QUERY = 64, MAX_KEYS = 20, MAX_KEY = 200,
    MAX_QUERIES = 10, MAX_SECTION = 200, MAX_CHART_FIELD = 200, MAX_CHART_VALUE = 64, MAX_REGION_IMAGES = 3, HIT_PX = 12;
var IMAGE_ERRORS = ["blank", "tainted", "too_large", "failed", "external_refs"];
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
        ("{ error: 'external_refs' }", None, "external_refs"),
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
    assert list(out) == ["type", "capture_id", "rect", "text", "queries", "keys", "images", "image_errors"]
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


_SVG_SHIM = r"""
/* A scripted SVG tree: elements with attributes, children, tagName, textContent. */
function el(tag, attrs, children, text) {
  const node = { tagName: tag, attributes: Object.keys(attrs || {}).map((k) => ({ name: k, value: attrs[k] })),
    children: children || [], textContent: text || '' };
  node.querySelectorAll = () => { const out = []; (function walk(n) { n.children.forEach((c) => { out.push(c); walk(c); }); })(node); return out; };
  return node;
}
const DOC = 'https://hub.example.com/p/shr1/v/2/embed?c=abc';
"""


@pytest.mark.parametrize(
    "tree, expected",
    [
        ("el('svg', {}, [el('rect', { fill: '#4f46e5' })])", None),
        ("el('svg', {}, [el('use', { href: '#star' })])", None),
        ("el('svg', {}, [el('use', { 'xlink:href': '#star' })])", None),
        ("el('svg', {}, [el('image', { href: 'data:image/png;base64,AAAA' })])", None),
        ("el('svg', {}, [el('rect', { fill: 'url(#grad)' })])", None),
        ("el('svg', {}, [el('rect', { fill: 'url(\"' + DOC + '#grad\")' })])", None),  # a computed same-document url
        ("el('svg', {}, [el('rect', { style: 'fill:url(#grad);stroke:none' })])", None),
        ("el('svg', {}, [el('style', {}, [], 'rect { fill: url(#grad) }')])", None),
        ("el('svg', {}, [el('image', { href: 'https://hub.example.com/_static/logo.png' })])", ["image", "href"]),
        ("el('svg', {}, [el('image', { 'xlink:href': '/_static/logo.png' })])", ["image", "xlink:href"]),
        ("el('svg', {}, [el('use', { href: 'sprites.svg#star' })])", ["use", "href"]),
        (
            "el('svg', {}, [el('filter', {}, [el('feImage', { href: 'https://evil.example/x.png' })])])",
            ["feImage", "href"],
        ),
        ("el('svg', {}, [el('rect', { fill: 'url(https://hub.example.com/p/other#grad)' })])", ["rect", "fill"]),
        ("el('svg', {}, [el('rect', { filter: \"url('/f.svg#blur')\" })])", ["rect", "filter"]),
        ("el('svg', {}, [el('rect', { style: 'mask:url(//cdn.example/m.svg#m)' })])", ["rect", "style"]),
        ("el('svg', {}, [el('style', {}, [], '@import url(\"https://fonts.example/f.css\");')])", ["style", "@import"]),
        ("el('svg', {}, [el('style', {}, [], 'rect { fill: url(https://hub.example.com/x.png) }')])", ["style", "url"]),
        ("el('svg', { 'xlink:href': 'https://x.example/' }, [])", ["svg", "xlink:href"]),
        ("el('svg', {}, [el('a', { href: 'https://x.example/' }, [el('text')])])", ["a", "href"]),
    ],
)
def test_an_svg_with_any_reference_outside_the_document_is_not_captured(tree, expected):
    out = _node(_SVG_SHIM + f"console.log(JSON.stringify(svgExternalRef({tree}, DOC)));")
    if expected is None:
        assert out is None
    else:
        assert [out["element"], out["attribute"]] == expected


def test_is_external_ref_treats_only_fragments_and_data_uris_as_internal():
    out = _node(
        r"""
const DOC = 'https://hub.example.com/p/shr1/v/2/embed?c=abc#top';
console.log(JSON.stringify([
  isExternalRef('#a', DOC), isExternalRef('  "#a" ', DOC), isExternalRef('data:image/png;base64,AA', DOC), isExternalRef('DATA:text/plain,x', DOC),
  isExternalRef('https://hub.example.com/p/shr1/v/2/embed?c=abc#a', DOC), isExternalRef('', DOC), isExternalRef(null, DOC),
  isExternalRef('https://hub.example.com/p/shr1/v/2/embed?c=abc', DOC), isExternalRef('/x.svg#a', DOC), isExternalRef('x.svg', DOC),
  isExternalRef('javascript:alert(1)', DOC), isExternalRef('blob:https://hub.example.com/uuid', DOC),
  urlArgs("fill:url(#a);mask:url(" + "'b.svg#m'" + ") ; x:url( " + '"c"' + " )"),
]));
"""
    )
    assert out[:7] == [False, False, False, False, False, False, False]
    assert out[7:12] == [True, True, True, True, True]
    assert out[12] == ["#a", "b.svg#m", "c"]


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
