# tests/test_branding.py
"""app/branding.py: which brand file applies, validation, caching, fallback."""

from __future__ import annotations

import json
import logging
from pathlib import Path

import pytest

from app import branding

VALID = {
    "id": "example-brand",
    "name": "Example brand",
    "shell": "topnav",
    "theme": {
        "colors": {
            "foreground": "15 23 42",
            "background": "255 255 255",
            "muted": "245 247 251",
            "mutedForeground": "71 85 105",
            "border": "226 232 240",
            "primary": "17 24 39",
            "primaryForeground": "255 255 255",
            "destructive": "185 28 28",
            "destructiveForeground": "255 255 255",
        }
    },
    "extensions": {"agnes": {"tokens": {"--ds-hero-bg": "#111827"}}},
}


@pytest.fixture(autouse=True)
def _isolate(monkeypatch):
    monkeypatch.delenv(branding.BRAND_FILE_ENV, raising=False)
    monkeypatch.setattr("app.instance_config.get_value", lambda *keys, default=None: default)
    branding.reset_brand_cache()
    yield
    branding.reset_brand_cache()


def _write(tmp_path: Path, doc: dict, name: str = "brand.json") -> Path:
    path = tmp_path / name
    path.write_text(json.dumps(doc), encoding="utf-8")
    return path


def test_default_brand_loads_and_is_not_an_operator_brand():
    brand = branding.get_brand()
    assert brand.id == "agnes-paper"
    assert brand.path == branding.DEFAULT_BRAND_PATH
    assert branding.is_brand_configured() is False
    assert branding.is_operator_brand_active() is False


def test_env_var_selects_the_brand_file(tmp_path, monkeypatch):
    path = _write(tmp_path, VALID)
    monkeypatch.setenv(branding.BRAND_FILE_ENV, str(path))
    brand = branding.get_brand()
    assert (brand.id, brand.shell, brand.path) == ("example-brand", "topnav", path)
    assert brand.tokens == {"--ds-hero-bg": "#111827"}
    assert branding.is_operator_brand_active() is True


def test_instance_brand_file_is_relative_to_config_dir(tmp_path, monkeypatch):
    (tmp_path / "brands").mkdir()
    _write(tmp_path / "brands", VALID, "acme.json")
    monkeypatch.setenv("CONFIG_DIR", str(tmp_path))
    monkeypatch.setattr(
        "app.instance_config.get_value",
        lambda *keys, default=None: "brands/acme.json" if keys == ("instance", "brand_file") else default,
    )
    assert branding.configured_brand_path() == tmp_path / "brands" / "acme.json"
    assert branding.get_brand().id == "example-brand"


def test_env_var_wins_over_instance_yaml(tmp_path, monkeypatch):
    env_doc = dict(VALID, id="from-env")
    yaml_doc = dict(VALID, id="from-yaml")
    env_path = _write(tmp_path, env_doc, "env.json")
    yaml_path = _write(tmp_path, yaml_doc, "yaml.json")
    monkeypatch.setenv(branding.BRAND_FILE_ENV, str(env_path))
    monkeypatch.setattr(
        "app.instance_config.get_value",
        lambda *keys, default=None: str(yaml_path) if keys == ("instance", "brand_file") else default,
    )
    assert branding.get_brand().id == "from-env"


def test_invalid_brand_file_raises_brand_error_with_json_path(tmp_path):
    bad = json.loads(json.dumps(VALID))
    bad["theme"]["colors"]["primary"] = "#0284c7"
    path = _write(tmp_path, bad)
    with pytest.raises(branding.BrandError) as exc:
        branding.load_brand(path)
    assert "theme/colors/primary" in str(exc.value)


def test_missing_file_raises_brand_error(tmp_path):
    with pytest.raises(branding.BrandError):
        branding.load_brand(tmp_path / "nope.json")


def test_broken_operator_brand_falls_back_to_default_and_warns_once(tmp_path, monkeypatch, caplog):
    path = _write(tmp_path, {"id": "x"})
    monkeypatch.setenv(branding.BRAND_FILE_ENV, str(path))
    with caplog.at_level(logging.WARNING, logger="app.branding"):
        first = branding.get_brand()
        second = branding.get_brand()
    assert first.id == second.id == "agnes-paper"
    assert branding.is_brand_configured() is True
    assert branding.is_operator_brand_active() is False, "a broken operator brand must not count as active"
    assert sum("using the bundled default brand" in r.message for r in caplog.records) == 1


def test_cache_invalidates_on_mtime_change(tmp_path, monkeypatch):
    path = _write(tmp_path, VALID)
    monkeypatch.setenv(branding.BRAND_FILE_ENV, str(path))
    assert branding.get_brand().id == "example-brand"
    import os

    _write(tmp_path, dict(VALID, id="example-brand-v2"))
    stat = path.stat()
    os.utime(path, ns=(stat.st_atime_ns, stat.st_mtime_ns + 1_000_000))
    assert branding.get_brand().id == "example-brand-v2"


# append to tests/test_branding.py
import re


def _paper_tokens() -> dict[str, str]:
    css = (Path(__file__).parent.parent / "app/web/static/css/design-tokens.css").read_text(encoding="utf-8")
    stripped = re.sub(r"/\*.*?\*/", "", css, flags=re.DOTALL)
    block = re.search(r':root\[data-theme="paper"\]\s*\{(.*?)\}', stripped, re.DOTALL).group(1)
    return {k: v.lower() for k, v in re.findall(r"(--ds-[a-z0-9-]+)\s*:\s*(#[0-9a-fA-F]{6})\s*;", block)}


def test_hex_triplet_round_trip():
    assert branding.hex_to_rgb_triplet("#0284c7") == "2 132 199"
    assert branding.rgb_triplet_to_hex("2 132 199") == "#0284c7"


def test_default_brand_is_identity_over_paper_tokens():
    """The one property that makes the default brand safe: every --ds-* variable it
    would emit already has that exact value in the paper theme."""
    overrides = branding.brand_to_ds_overrides(branding.get_brand())
    paper = _paper_tokens()
    ds_vars = {k: v.lower() for k, v in overrides.items() if k.startswith("--ds-")}
    assert ds_vars, "the default brand derives no --ds-* variables at all"
    diverging = {k: (v, paper.get(k)) for k, v in ds_vars.items() if paper.get(k) != v}
    assert diverging == {}, f"default brand would repaint the paper theme: {diverging}"


def test_brand_css_overrides_is_empty_without_an_operator_brand():
    assert branding.brand_css_overrides() == {}


def test_brand_css_overrides_uses_theme_map_and_token_overlay(tmp_path, monkeypatch):
    path = _write(tmp_path, VALID)
    monkeypatch.setenv(branding.BRAND_FILE_ENV, str(path))
    overrides = branding.brand_css_overrides()
    # primary "17 24 39" → both the legacy and the design-system variable, like theme.primary would
    assert overrides["--primary"] == "#111827"
    assert overrides["--ds-primary"] == "#111827"
    assert overrides["--ds-bg"] == "#ffffff"
    assert overrides["--ds-accent-danger-ink"] == "#b91c1c"
    assert overrides["--ds-surface-dim"] == "#f5f7fb"
    # extensions.agnes.tokens is overlaid verbatim
    assert overrides["--ds-hero-bg"] == "#111827"


def test_token_overlay_wins_over_derived_colour(tmp_path, monkeypatch):
    doc = json.loads(json.dumps(VALID))
    doc["extensions"]["agnes"]["tokens"]["--ds-primary"] = "#000000"
    path = _write(tmp_path, doc)
    monkeypatch.setenv(branding.BRAND_FILE_ENV, str(path))
    assert branding.brand_css_overrides()["--ds-primary"] == "#000000"


def test_spa_tokens_are_kebab_case_rgb_triplets():
    tokens = branding.brand_spa_tokens(branding.get_brand())
    assert tokens["--background"] == "243 246 250"
    assert tokens["--primary"] == "2 132 199"
    assert tokens["--muted-foreground"] == "71 85 105"
    assert tokens["--primary-foreground"] == "255 255 255"
    css = branding.brand_spa_tokens_css(branding.get_brand())
    assert css.startswith(branding.SPA_TOKEN_SELECTOR + " { ")
    assert "--background: 243 246 250;" in css
    assert css.endswith(" }")


def _specificity(compound: str) -> tuple[int, int]:
    """``(ids, classes-and-attributes)`` — neither selector names an element type."""
    return (compound.count("#"), compound.count(".") + compound.count("["))


def test_spa_token_selector_outranks_the_design_systems_own_scope():
    """Both selectors address the same two elements, and the design system's block
    arrives in the bundle's stylesheet, which the shell loads from the body — after
    its own ``<style>`` in the head. On a specificity tie the cascade hands the
    tokens to whichever came last, so the operator's brand would never paint. Each
    compound is doubled to settle it by weight, wherever the tags end up."""
    mine = [c.strip() for c in branding.SPA_TOKEN_SELECTOR.split(",")]
    theirs = [c.strip() for c in branding.SPA_DESIGN_TOKEN_SELECTOR.split(",")]
    assert len(mine) == len(theirs) == 2
    for brand_compound, design_compound in zip(mine, theirs):
        assert _specificity(brand_compound) > _specificity(design_compound)


def test_brand_nav_style_only_from_an_operator_brand(tmp_path, monkeypatch):
    assert branding.brand_nav_style() is None
    path = _write(tmp_path, VALID)  # shell: topnav
    monkeypatch.setenv(branding.BRAND_FILE_ENV, str(path))
    branding.reset_brand_cache()
    assert branding.brand_nav_style() == "topbar"


def test_contrast_ratio_matches_wcag_reference_values():
    assert round(branding.contrast_ratio("0 0 0", "255 255 255"), 2) == 21.0
    assert round(branding.contrast_ratio("255 255 255", "255 255 255"), 2) == 1.0
    assert 4.0 < branding.contrast_ratio("255 255 255", "2 132 199") < 4.5


def test_default_brand_has_exactly_the_known_primary_contrast_gap():
    findings = branding.check_brand_contrast(branding.get_brand())
    assert len(findings) == 1 and findings[0].startswith("primaryForeground on primary"), findings


def test_operator_brand_low_contrast_is_warned_once(tmp_path, monkeypatch, caplog):
    doc = json.loads(json.dumps(VALID))
    doc["theme"]["colors"]["foreground"] = "200 200 200"  # light grey on white
    path = _write(tmp_path, doc)
    monkeypatch.setenv(branding.BRAND_FILE_ENV, str(path))
    with caplog.at_level(logging.WARNING, logger="app.branding"):
        branding.get_brand()
        branding.get_brand()
    warnings = [r.message for r in caplog.records if "below WCAG AA" in r.message]
    assert len(warnings) == 1 and "foreground on background" in warnings[0]
