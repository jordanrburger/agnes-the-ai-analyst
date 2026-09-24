# tests/test_branding_wiring.py
"""The brand feeds get_theme_css_overrides()/get_nav_style() without changing
what an unbranded instance renders."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from app import branding, instance_config

BRAND = {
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
}


@pytest.fixture(autouse=True)
def _isolate(monkeypatch):
    monkeypatch.delenv(branding.BRAND_FILE_ENV, raising=False)
    monkeypatch.delenv("AGNES_NAV_STYLE", raising=False)
    monkeypatch.setattr("app.instance_config.get_value", lambda *keys, default=None: default)
    branding.reset_brand_cache()
    yield
    branding.reset_brand_cache()


def _configure_brand(tmp_path: Path, monkeypatch) -> Path:
    path = tmp_path / "brand.json"
    path.write_text(json.dumps(BRAND), encoding="utf-8")
    monkeypatch.setenv(branding.BRAND_FILE_ENV, str(path))
    return path


def test_unbranded_instance_renders_exactly_as_before():
    assert instance_config.get_theme_css_overrides() == {}
    assert instance_config.get_nav_style() == "rail"


def test_brand_recolors_chrome_when_configured(tmp_path, monkeypatch):
    _configure_brand(tmp_path, monkeypatch)
    overrides = instance_config.get_theme_css_overrides()
    assert overrides["--ds-primary"] == "#111827"
    assert overrides["--primary"] == "#111827"


def test_operator_theme_keys_win_over_the_brand(tmp_path, monkeypatch):
    _configure_brand(tmp_path, monkeypatch)
    monkeypatch.setattr(
        "app.instance_config.get_value",
        lambda *keys, default=None: {"primary": "#ff0000"} if keys == ("theme",) else default,
    )
    overrides = instance_config.get_theme_css_overrides()
    assert overrides["--ds-primary"] == "#ff0000"
    assert overrides["--primary"] == "#ff0000"
    assert overrides["--ds-bg"] == "#ffffff", "keys the theme block does not set still come from the brand"


def test_brand_shell_sets_nav_style_when_nothing_explicit(tmp_path, monkeypatch):
    _configure_brand(tmp_path, monkeypatch)
    assert instance_config.get_nav_style() == "topbar"


def test_explicit_env_nav_style_wins_over_brand_shell(tmp_path, monkeypatch):
    _configure_brand(tmp_path, monkeypatch)
    monkeypatch.setenv("AGNES_NAV_STYLE", "rail")
    assert instance_config.get_nav_style() == "rail"


def test_explicit_instance_nav_style_wins_over_brand_shell(tmp_path, monkeypatch):
    _configure_brand(tmp_path, monkeypatch)
    monkeypatch.setattr(
        "app.instance_config.get_value",
        lambda *keys, default=None: "rail" if keys == ("instance", "nav_style") else default,
    )
    assert instance_config.get_nav_style() == "rail"


@pytest.mark.parametrize("env_value", ["", "   "])
def test_an_empty_env_override_does_not_fall_through_to_the_brand(tmp_path, monkeypatch, env_value):
    """A SET `AGNES_NAV_STYLE` is an override whatever it holds: `switch_value`
    stops at it and resolves an unrecognised token to rail, so the gate in
    `get_nav_style` must stop there too. Reading past it to the brand made the
    two halves of the same resolution disagree."""
    _configure_brand(tmp_path, monkeypatch)  # shell: topnav
    monkeypatch.setenv("AGNES_NAV_STYLE", env_value)
    assert instance_config.get_nav_style() == "rail"


def test_an_empty_env_override_does_not_fall_through_to_instance_yaml(tmp_path, monkeypatch):
    """Same reason, one layer down: `switch_value` never reads instance.yaml
    once the env var is set, so neither may the check that gates it."""
    _configure_brand(tmp_path, monkeypatch)
    monkeypatch.setenv("AGNES_NAV_STYLE", "")
    monkeypatch.setattr(
        "app.instance_config.get_value",
        lambda *keys, default=None: "topbar" if keys == ("instance", "nav_style") else default,
    )
    assert instance_config.get_nav_style() == "rail"


def test_example_yaml_and_configuration_doc_mention_brand_file():
    repo = Path(__file__).parent.parent
    assert "brand_file" in (repo / "config" / "instance.yaml.example").read_text(encoding="utf-8")
    assert "`instance.brand_file`" in (repo / "docs" / "CONFIGURATION.md").read_text(encoding="utf-8")
    assert (repo / "docs" / "branding.md").exists()
