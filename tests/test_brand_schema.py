"""The brand file schema is a valid Draft 2020-12 schema and accepts/rejects
the shapes app/branding.py relies on. See docs/branding.md."""

from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator

SCHEMA_PATH = Path(__file__).parent.parent / "app" / "brand_assets" / "brand.schema.json"

MINIMAL_BRAND = {
    "id": "example-brand",
    "name": "Example brand",
    "theme": {
        "colors": {
            "foreground": "15 23 42",
            "background": "243 246 250",
            "muted": "245 247 251",
            "mutedForeground": "71 85 105",
            "border": "226 232 240",
            "primary": "2 132 199",
            "primaryForeground": "255 255 255",
            "destructive": "220 38 38",
            "destructiveForeground": "255 255 255",
        }
    },
}


@pytest.fixture(scope="module")
def validator() -> Draft202012Validator:
    schema = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
    Draft202012Validator.check_schema(schema)
    return Draft202012Validator(schema)


def _errors(validator: Draft202012Validator, doc: dict) -> list[str]:
    return [e.message for e in validator.iter_errors(doc)]


def test_schema_file_is_valid_2020_12(validator):
    assert validator.schema["$schema"] == "https://json-schema.org/draft/2020-12/schema"


def test_minimal_brand_is_valid(validator):
    assert _errors(validator, MINIMAL_BRAND) == []


def test_shell_defaults_to_sidebar_and_accepts_only_two_values(validator):
    assert validator.schema["properties"]["shell"]["default"] == "sidebar"
    doc = copy.deepcopy(MINIMAL_BRAND)
    doc["shell"] = "topnav"
    assert _errors(validator, doc) == []
    doc["shell"] = "rail"
    assert _errors(validator, doc) != []


def test_missing_required_colour_is_rejected(validator):
    doc = copy.deepcopy(MINIMAL_BRAND)
    del doc["theme"]["colors"]["primaryForeground"]
    assert any("primaryForeground" in m for m in _errors(validator, doc))


@pytest.mark.parametrize("bad", ["#0284c7", "2,132,199", "2 132", "256 0 0", "2  132 199", "rgb(2 132 199)"])
def test_colour_must_be_a_space_separated_rgb_triplet(validator, bad):
    doc = copy.deepcopy(MINIMAL_BRAND)
    doc["theme"]["colors"]["primary"] = bad
    assert _errors(validator, doc) != []


def test_unknown_top_level_key_is_rejected(validator):
    doc = copy.deepcopy(MINIMAL_BRAND)
    doc["colours"] = {}
    assert _errors(validator, doc) != []


def test_agnes_extension_tokens_must_be_ds_variables_with_safe_values(validator):
    doc = copy.deepcopy(MINIMAL_BRAND)
    doc["extensions"] = {"agnes": {"tokens": {"--ds-hero-bg": "#1f1e1c", "--ds-font": "'Inter', -apple-system, sans-serif"}}}
    assert _errors(validator, doc) == []
    doc["extensions"]["agnes"]["tokens"] = {"--primary": "#fff"}
    assert _errors(validator, doc) != [], "legacy --* names are not brand tokens"
    doc["extensions"]["agnes"]["tokens"] = {"--ds-hero-bg": "red; } body { display: none"}
    assert _errors(validator, doc) != [], "a value must not be able to close the declaration block"


def test_logo_paths_are_static_or_https(validator):
    doc = copy.deepcopy(MINIMAL_BRAND)
    doc["logo"] = {"light": "/static/img/logo-light.svg", "dark": "https://example.com/logo-dark.svg", "alt": "Example"}
    assert _errors(validator, doc) == []
    doc["logo"] = {"light": "javascript:alert(1)"}
    assert _errors(validator, doc) != []
    # One character class after `https://` also matched a URL with no host at
    # all — accepted here, unloadable everywhere else.
    for hostless in ("https:///logo.svg", "https://", "https://-bad-.example.com/logo.svg"):
        doc["logo"] = {"light": hostless}
        assert _errors(validator, doc) != [], f"{hostless} has no usable host"
    for good in ("https://cdn.example.com/logo.svg", "https://localhost:8443/logo.svg", "https://example.com"):
        doc["logo"] = {"light": good}
        assert _errors(validator, doc) == [], good


def test_dark_overrides_share_the_light_vocabulary_and_reject_anything_else(validator):
    """A typo in `colorsDark` must not validate: nothing reads the misspelled
    name, so the dark value would silently stay at the light one."""
    doc = copy.deepcopy(MINIMAL_BRAND)
    doc["theme"]["colorsDark"] = {"primary": "56 189 248", "chart": {"1": "56 189 248"}}
    assert _errors(validator, doc) == [], "a partial dark palette is the point of colorsDark"

    doc["theme"]["colorsDark"] = {"primray": "56 189 248"}
    assert _errors(validator, doc) != []

    doc["theme"]["colorsDark"] = {"primary": "#38bdf8"}
    assert _errors(validator, doc) != [], "dark values are RGB triplets like the light ones"


def test_the_two_palettes_cannot_drift_apart(validator):
    """colorSet is colorSetPartial plus `required`, so the names stay in sync."""
    defs = validator.schema["$defs"]
    assert defs["colorSet"]["allOf"] == [{"$ref": "#/$defs/colorSetPartial"}]
    assert "properties" not in defs["colorSet"], "one property list, in colorSetPartial"
    assert defs["colorSetPartial"]["additionalProperties"] is False
