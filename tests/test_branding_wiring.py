# tests/test_branding_wiring.py
"""The brand feeds get_theme_css_overrides()/get_nav_style() without changing
what an unbranded instance renders."""

from __future__ import annotations

import json
import re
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


def test_the_settings_panel_renders_the_nav_style_in_force(tmp_path, monkeypatch):
    """`collectSection` posts every rendered leaf on a section save, so the
    registry's static `rail` was not merely cosmetic: under a `topnav` brand and
    no explicit override the panel offered `rail`, and the first save of ANY
    instance setting persisted it — silently retiring the brand's topbar. Render
    what `get_nav_style()` actually resolves, the same rule the preset-coupled
    leaves already follow."""
    from app.api.admin import _known_fields_resolved

    _configure_brand(tmp_path, monkeypatch)  # shell: topnav
    assert instance_config.get_nav_style() == "topbar"
    assert _known_fields_resolved()["instance"]["nav_style"]["default"] == "topbar"


def test_the_settings_panel_still_offers_rail_unbranded():
    from app.api.admin import _known_fields_resolved

    assert _known_fields_resolved()["instance"]["nav_style"]["default"] == "rail"


def test_a_brand_repaints_the_primary_button_label(tmp_path, monkeypatch):
    """`primaryForeground` had no `--ds-*` home, so a brand whose primary is a
    LIGHT colour recoloured the button background and left the label the
    hardcoded white every `.btn-primary` rule carried — an unreadable CTA the
    brand file had already said how to avoid."""
    brand = json.loads(json.dumps(BRAND))
    brand["theme"]["colors"]["primary"] = "224 242 254"  # light sky
    brand["theme"]["colors"]["primaryForeground"] = "15 23 42"  # near-black ink
    path = tmp_path / "brand.json"
    path.write_text(json.dumps(brand), encoding="utf-8")
    monkeypatch.setenv(branding.BRAND_FILE_ENV, str(path))

    overrides = instance_config.get_theme_css_overrides()
    assert overrides["--ds-primary"] == "#e0f2fe"
    assert overrides["--ds-primary-ink"] == "#0f172a"


def test_no_primary_button_rule_hardcodes_its_label_colour():
    """The override above only reaches the page if every `.btn-primary` rule
    reads the token. Four rules across two files hardcoded white — and the one
    that wins under the default `paper` theme was not the obvious one in
    `style-custom.css` but the skin's."""
    static = Path(__file__).parent.parent / "app" / "web" / "static"
    offenders: list[str] = []
    for css in sorted(static.glob("**/*.css")):
        text = re.sub(r"/\*.*?\*/", "", css.read_text(encoding="utf-8"), flags=re.DOTALL)
        for selector, body in re.findall(r"([^{}]*)\{([^{}]*)\}", text):
            if "btn-primary" not in selector:
                continue
            for decl in re.findall(r"(?<![-\w])color\s*:\s*([^;]+);", body):
                if "var(" not in decl:
                    offenders.append(f"{css.relative_to(static)}: {selector.strip()} -> color: {decl.strip()}")
    assert offenders == [], "a literal label colour cannot follow the brand:\n" + "\n".join(offenders)
