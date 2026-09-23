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
