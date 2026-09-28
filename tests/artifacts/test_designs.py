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
    assert warnings == [{"path": "/tokens/grad", "message": "type 'gradient' is preserved but not emitted as CSS"}]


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
