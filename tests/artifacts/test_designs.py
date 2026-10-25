"""Tests for src.artifacts.designs: design-system bundle validation.

Ported from KBC Artifact Hub v0.20 (padak/kbc_ai_artifact)
tests/test_designs.py -- the ``validate_bundle`` subset only (the Hub's
``DesignSystemStore``/``DesignSystemMeta``/``DesignSystemVersion`` are
Keboola Storage-backed persistence, out of scope for Task 4 -- Artifacts'
design-system persistence is a PG-only repository built in a later task).
``settings=Settings(...)`` is replaced by ``limits=DesignLimits(...)`` and
``dataclasses.replace(settings, ds_max_X=...)`` by
``dataclasses.replace(limits, max_X=...)``.
"""

import dataclasses
import random
import re
import time

import pytest

from src.artifacts.designs import BundleError, DesignLimits, validate_bundle

TOKENS = {
    "color": {
        "$type": "color",
        "bg": {"$value": "#ffffff"},
        "fg": {"$value": "#111111"},
        "accent": {"$value": "#1442e0"},
        "on": {"$value": "#ffffff"},
        "c1": {"$value": "#ff0000"},
        "c2": {"$value": "#00ff00"},
    },
    "font": {"$type": "fontFamily", "sans": {"$value": ["Inter", "sans-serif"]}},
    "radius": {"$type": "dimension", "md": {"$value": "8px"}},
    "grad": {"$type": "gradient", "$value": [{"color": "#000", "position": 0}]},
}
ROLES = {
    "background": "{color.bg}",
    "text": "{color.fg}",
    "accent": "{color.accent}",
    "on_accent": "{color.on}",
    "font_body": "{font.sans}",
    "radius": "{radius.md}",
    "chart_palette": ["{color.c1}", "{color.c2}"],
}


def good():
    # ROLES is copied, not shared: a test that edits one role must not leak
    # that edit into the next case through the module-level dict.
    return {
        "tokens": TOKENS,
        "modes": {"dark": {"color": {"bg": {"$value": "#000000"}}}},
        "roles": dict(ROLES),
        "guidance": "# Corp\n\nUse bars.",
        "components": [
            {
                "name": "kpi-card",
                "description": "KPI",
                "when_to_use": "Top.",
                "html": '<div class="ds-kpi">{{n}}</div>',
                "css": ".ds-kpi{padding:1rem}",
            }
        ],
        "charts": {"library": "chart.js", "notes": "Bars first."},
        "diagrams": {"library": "mermaid"},
        "fonts": [{"href": "https://fonts.googleapis.com/css2?family=Inter&display=swap"}],
    }


@pytest.fixture
def limits():
    return DesignLimits(
        max_bundle_bytes=2 * 1024 * 1024,
        max_per_owner=20,
        max_versions=50,
        max_versions_per_day=20,
        max_tokens=5000,
        max_token_depth=16,
        max_alias_depth=32,
        max_components=100,
        max_component_bytes=64 * 1024,
        max_guidance_bytes=256 * 1024,
        max_palette=12,
        max_description_chars=500,
        max_font_links=4,
        font_hosts=("fonts.googleapis.com",),
    )


def _err(raw, limits):
    with pytest.raises(BundleError) as exc:
        validate_bundle(raw, limits=limits)
    return exc.value.findings


def test_good_bundle_normalises_and_warns_on_preserved_types(limits):
    bundle, warnings = validate_bundle(good(), limits=limits)
    assert bundle["charts"] == {"library": "chart.js", "notes": "Bars first."}
    assert bundle["diagrams"] == {"library": "mermaid", "notes": ""}
    assert bundle["components"][0]["name"] == "kpi-card"
    token_warnings = [w for w in warnings if w["path"].startswith("/tokens")]
    assert token_warnings == [
        {"path": "/tokens/grad", "message": "type 'gradient' is preserved but not emitted as CSS"}
    ]


def test_required_fields(limits):
    raw = good()
    del raw["guidance"]
    assert _err(raw, limits) == [{"path": "/bundle/guidance", "message": "required, non-empty Markdown"}]
    raw = good()
    raw["tokens"] = {}
    assert _err(raw, limits)[0]["path"] == "/bundle/tokens"


def test_token_findings_are_re_pointed_under_bundle(limits):
    raw = good()
    raw["tokens"] = {"x": {"$value": 1}}
    assert _err(raw, limits) == [{"path": "/bundle/tokens/x", "message": "token has no resolved $type"}]


def test_only_dark_mode_is_allowed(limits):
    raw = good()
    raw["modes"] = {"sepia": {}}
    assert _err(raw, limits) == [{"path": "/bundle/modes/sepia", "message": "only a 'dark' mode is supported"}]


def test_roles_type_checks(limits):
    raw = good()
    raw["roles"]["accent"] = "{radius.md}"
    assert _err(raw, limits) == [
        {
            "path": "/bundle/roles/accent",
            "message": "role requires a color token, radius.md is dimension",
        }
    ]
    raw = good()
    raw["roles"]["accent"] = "{grad}"
    assert "not emitted" in _err(raw, limits)[0]["message"]
    raw = good()
    raw["roles"]["sparkle"] = "{color.bg}"
    assert _err(raw, limits) == [{"path": "/bundle/roles/sparkle", "message": "unknown role"}]
    raw = good()
    raw["roles"]["chart_palette"] = []
    assert "1 to 12" in _err(raw, limits)[0]["message"]
    raw = good()
    raw["roles"]["background"] = "{color.nope}"
    assert _err(raw, limits) == [{"path": "/bundle/roles/background", "message": "unknown token 'color.nope'"}]


def test_components_rules(limits):
    raw = good()
    raw["components"].append(dict(raw["components"][0]))
    assert _err(raw, limits) == [{"path": "/bundle/components/1/name", "message": "duplicate component name"}]
    raw = good()
    raw["components"][0]["name"] = "Bad Name"
    assert _err(raw, limits)[0]["path"] == "/bundle/components/0/name"
    raw = good()
    raw["components"][0]["html"] = ""
    assert _err(raw, limits)[0]["path"] == "/bundle/components/0/html"
    small = dataclasses.replace(limits, max_components=1)
    raw = good()
    raw["components"].append({**raw["components"][0], "name": "other"})
    assert "more than 1" in _err(raw, small)[0]["message"]
    small = dataclasses.replace(limits, max_component_bytes=10)
    assert "64" not in _err(good(), small)[0]["message"]
    assert _err(good(), small)[0]["path"] == "/bundle/components/0"


def test_component_css_may_not_close_the_style_block(limits):
    # The starter splices this css verbatim into a <style> block, so a closing
    # tag inside it would end the block and let the rest render as markup.
    raw = good()
    raw["components"][0]["css"] = ".x{}</STYLE ><script>1</script>"
    assert _err(raw, limits) == [{"path": "/bundle/components/0/css", "message": "css may not contain '</style'"}]


def test_charts_diagrams_fonts(limits):
    raw = good()
    raw["charts"] = {"library": "d3"}
    assert _err(raw, limits) == [
        {
            "path": "/bundle/charts/library",
            "message": "must be one of chart.js, inline-svg, none",
        }
    ]
    raw = good()
    raw["diagrams"] = {"library": "plantuml"}
    assert _err(raw, limits)[0]["path"] == "/bundle/diagrams/library"
    raw = good()
    raw["fonts"] = [{"href": "https://evil.example/x.css"}]
    assert _err(raw, limits) == [
        {"path": "/bundle/fonts/0/href", "message": "host must be one of fonts.googleapis.com"}
    ]
    raw = good()
    raw["fonts"] = [{"href": "http://fonts.googleapis.com/css2"}]
    assert "https" in _err(raw, limits)[0]["message"]
    small = dataclasses.replace(limits, max_font_links=0)
    assert _err(good(), small)[0]["path"] == "/bundle/fonts"


def test_bundled_fonts_stylesheet_bypasses_the_font_hosts_allowlist(limits):
    """``/_static/fonts/fonts.css`` is Agnes's own byte on the reader host,
    not a third-party font provider -- it validates even though it is
    neither ``https`` nor a ``font_hosts`` member."""
    raw = good()
    raw["fonts"] = [{"href": "/_static/fonts/fonts.css"}]
    out, _warnings = validate_bundle(raw, limits=limits)
    assert out["fonts"] == [{"href": "/_static/fonts/fonts.css"}]


def test_an_external_font_href_validates_but_warns_and_is_never_emitted(limits):
    import copy

    from src.artifacts.designkit import _font_links

    v1 = "https://fonts.googleapis.com/css?family=Inter|Comic+Neue"
    bare = "https://fonts.googleapis.com/css2"
    raw = good()
    raw["tokens"] = copy.deepcopy(TOKENS)
    raw["tokens"]["font"]["display"] = {"$value": ["Comic Neue", "cursive"]}
    raw["roles"]["font_heading"] = "{font.display}"
    raw["fonts"] = [{"href": "/_static/fonts/fonts.css"}, {"href": v1}, {"href": bare}]
    out, warnings = validate_bundle(raw, limits=limits)
    assert out["fonts"] == raw["fonts"]
    for index in (1, 2):
        message = next(w["message"] for w in warnings if w["path"] == f"/bundle/fonts/{index}/href")
        assert "the heading font Comic Neue is not bundled" in message
        assert "the body font Inter is bundled" in message
        assert "Markdown pages fall back to Inter" in message
    assert _font_links(out) == '<link rel="stylesheet" href="/_static/fonts/fonts.css">'


def test_whole_bundle_size_limit(limits):
    small = dataclasses.replace(limits, max_bundle_bytes=200)
    assert _err(good(), small) == [{"path": "/bundle", "message": "bundle exceeds 200 bytes after normalisation"}]


def test_defaults_and_trimming(limits):
    raw = good()
    for key in ("charts", "diagrams", "fonts", "components", "roles", "modes"):
        del raw[key]
    raw["guidance"] = "  # x  "
    bundle, _ = validate_bundle(raw, limits=limits)
    assert bundle["charts"] == {"library": "none", "notes": ""}
    assert bundle["diagrams"] == {"library": "none", "notes": ""}
    assert bundle["fonts"] == []
    assert bundle["components"] == []
    assert bundle["roles"] == {}
    assert bundle["modes"] == {}
    assert bundle["guidance"] == "# x"


# ------------------------------------------------- executable-content rule


def test_component_with_script_is_rejected(limits):
    bundle = good()
    bundle["components"][0]["html"] = '<div onclick="x()">hi</div>'
    with pytest.raises(BundleError) as exc:
        validate_bundle(bundle, limits=limits)
    assert any(f["code"] == "component_executable" for f in exc.value.findings)


@pytest.mark.parametrize(
    "snippet",
    [
        "<script>alert(1)</script>",
        '<img src=x onerror="alert(1)">',
        '<a href="javascript:alert(1)">x</a>',
        '<iframe src="x"></iframe>',
        '<object data="x"></object>',
        '<embed src="x">',
        "width:expression(alert(1))",
    ],
)
def test_component_executable_patterns_are_all_rejected(limits, snippet):
    bundle = good()
    bundle["components"][0]["html"] = f"<div>{snippet}</div>"
    with pytest.raises(BundleError) as exc:
        validate_bundle(bundle, limits=limits)
    assert any(f["code"] == "component_executable" for f in exc.value.findings)


def test_component_executable_check_also_covers_css(limits):
    bundle = good()
    bundle["components"][0]["css"] = ".x{background:url(javascript:alert(1))}"
    with pytest.raises(BundleError) as exc:
        validate_bundle(bundle, limits=limits)
    assert any(f["code"] == "component_executable" for f in exc.value.findings)


def test_ordinary_component_markup_is_not_flagged_executable(limits):
    bundle, _ = validate_bundle(good(), limits=limits)
    assert bundle["components"][0]["html"] == '<div class="ds-kpi">{{n}}</div>'


# --------------------------------------------------------------------------
# The executable-content check is linear (ReDoS hardening)
# --------------------------------------------------------------------------
#
# `EXECUTABLE_RE`'s `on\w+\s*=` branch goes quadratic on ordinary content
# with many "on" occurrences and no "=": each occurrence's `\w+` greedily
# extends to the end of the remaining text (since word characters, unlike
# `>` or a fixed literal, can span right over later "on" occurrences too)
# before the whole match attempt fails, and `.search()` retries at the next
# occurrence. The size cap (`max_component_bytes`) is checked AFTER this
# regex runs, not before, and `max_components` only adds a finding while the
# loop keeps scanning every component regardless.

_N = 50_000


class TestExecutableCheckIsLinear:
    def test_many_on_occurrences_with_no_equals_stay_linear(self, limits):
        bundle = good()
        bundle["components"][0]["html"] = "on" * _N
        started = time.monotonic()
        with pytest.raises(BundleError) as exc:
            validate_bundle(bundle, limits=limits)
        elapsed = time.monotonic() - started
        assert elapsed < 2.0, f"{elapsed:.1f}s"
        assert not any(f.get("code") == "component_executable" for f in exc.value.findings)

    def test_many_on_occurrences_with_no_equals_in_css_stay_linear(self, limits):
        bundle = good()
        bundle["components"][0]["css"] = "on" * _N
        started = time.monotonic()
        with pytest.raises(BundleError) as exc:
            validate_bundle(bundle, limits=limits)
        elapsed = time.monotonic() - started
        assert elapsed < 2.0, f"{elapsed:.1f}s"
        assert not any(f.get("code") == "component_executable" for f in exc.value.findings)

    def test_a_real_event_handler_after_many_on_occurrences_is_still_caught_and_stays_linear(self, limits):
        # Confirms the fast path is not a false-negative shortcut: a genuine
        # match still fires, and quickly, even preceded by a long run of
        # near-misses.
        bundle = good()
        bundle["components"][0]["html"] = "on" * _N + " onclick=x"
        started = time.monotonic()
        with pytest.raises(BundleError) as exc:
            validate_bundle(bundle, limits=limits)
        elapsed = time.monotonic() - started
        assert elapsed < 2.0, f"{elapsed:.1f}s"
        assert any(f["code"] == "component_executable" for f in exc.value.findings)


# --------------------------------------------------------------------------
# The replacement flags every component exactly as the old regex did
# --------------------------------------------------------------------------

_OLD_EXECUTABLE_RE = re.compile(r"(?i)<script|on\w+\s*=|javascript:|<iframe|<object|<embed|expression\(")

_EXECUTABLE_EDGE_CASES = [
    "",
    "on",
    "on=",
    "on =",
    "ona=",
    "onclick=x",
    "onCLICK=x",
    "ONCLICK=x",
    "onclick = x",
    "onclick\t=\tx",
    "onclick\n=x",
    "on_click=x",
    "on1click=x",
    "on click=x",
    "button=1",
    "based on=stuff",
    "xxonyyy   =z",
    "ono=z",
    "onbutton=1",
    "on" * 5,
    "on" * 5 + "=",
    "<script>x</script>",
    "<SCRIPT>",
    "javascript:x",
    "JAVASCRIPT:x",
    "<iframe>",
    "<object>",
    "<embed>",
    "expression(x)",
    "no markers here",
    "a" * 50,
    "İ" * 20,
    "ı" * 20,
]


class TestExecutableCheckMatchesTheOldRegex:
    """Removing the unbounded `\\w+` before `\\s*=` was a change of algorithm,
    not of behaviour, so the OLD pattern is the oracle: the edge cases above,
    plus 10,000 mostly-well-formed strings (real event-handler shapes, other
    executable markers, and near-misses) and 4,000 pure-soup ones."""

    def test_executable_check_matches_the_old_regex(self, limits):
        from src.artifacts import designs

        rng = random.Random(80331)
        structured = [_executable_candidate(rng) for _ in range(10_000)]
        soup_alphabet = ["on", "=", " ", "\t", "\n", "a", "b", "1", "_", "<", ">", "script", "İ", "ı"]
        soup = ["".join(rng.choice(soup_alphabet) for _ in range(rng.randint(0, 20))) for _ in range(4_000)]

        flagged = 0
        for text in _EXECUTABLE_EDGE_CASES + structured + soup:
            expected = bool(_OLD_EXECUTABLE_RE.search(text))
            flagged += expected
            assert designs._is_executable(text) == expected, repr(text)
        assert flagged > 500, "the generator stopped producing matches; the comparison proves little"


_EVENT_WORDS = ["click", "error", "load", "mouseover", "1", "_x", ""]


def _executable_candidate(rng: random.Random) -> str:
    """Mostly `on<word>` sometimes followed by `<ws>=`, sometimes a
    near-miss (no trailing `=`, or nothing after `on` at all), plus the
    occasional other executable marker."""
    if rng.random() < 0.15:
        return rng.choice(["<script>", "javascript:", "<iframe>", "<object>", "<embed>", "expression("])
    prefix = "".join(rng.choice(["a", "b", " ", "\n"]) for _ in range(rng.randint(0, 3)))
    case_on = rng.choice(["on", "ON", "On", "oN"])
    word = rng.choice(_EVENT_WORDS)
    ws = rng.choice(["", " ", "\t", "  "])
    tail = "=" if rng.random() < 0.6 else rng.choice(["", "x", ":"])
    suffix = "".join(rng.choice(["a", "b", " "]) for _ in range(rng.randint(0, 3)))
    return prefix + case_on + word + ws + tail + suffix
