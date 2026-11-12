"""Regression tests for app.instance_config overlay handling (#179 review).

Two paths to a working LLM pipeline must both function:

1. Operator hand-edits config/instance.yaml — covered by config.loader's
   existing ``_resolve_env_refs`` pass.
2. Operator hits /api/admin/configure on first-time setup — that handler
   seeds an ``ai:`` block in the writable overlay at
   ``${DATA_DIR}/state/instance.yaml`` referencing ``${ANTHROPIC_API_KEY}``.

This file pins that env-ref resolution runs against the overlay before
deep-merge.
"""

from pathlib import Path
from unittest.mock import patch

import pytest
import yaml


@pytest.fixture(autouse=True)
def _reset_instance_cache():
    """Drop the ``app.instance_config._instance_config`` cache between tests.

    Without this, a test that pollutes the cache leaks into the next one.
    The same reset endpoint that ``/api/admin/server-config`` uses after
    a save is the supported public entry point.
    """
    from app import instance_config as ic
    ic.reset_cache()
    yield
    ic.reset_cache()


def _write_overlay(data_dir: Path, payload: dict) -> Path:
    """Drop a writable overlay at the path the loader actually reads."""
    overlay_path = data_dir / "state" / "instance.yaml"
    overlay_path.parent.mkdir(parents=True, exist_ok=True)
    overlay_path.write_text(yaml.dump(payload))
    return overlay_path


class TestOverlayEnvResolution:
    """${ENV_VAR} placeholders in the overlay must resolve at load time."""

    def test_env_ref_in_overlay_resolves_when_env_set(self, tmp_path, monkeypatch):
        """Overlay's ${ANTHROPIC_API_KEY} resolves to the env value."""
        monkeypatch.setenv("DATA_DIR", str(tmp_path))
        monkeypatch.setenv("ANTHROPIC_API_KEY", "secret123")

        _write_overlay(tmp_path, {"ai": {"api_key": "${ANTHROPIC_API_KEY}"}})

        # Block the static base loader so this test is hermetic — the only
        # signal we care about is that the overlay path resolves the ref.
        with patch("config.loader.load_instance_config", return_value={}):
            from app.instance_config import load_instance_config
            cfg = load_instance_config()

        assert cfg.get("ai", {}).get("api_key") == "secret123"

    def test_env_ref_in_overlay_left_unresolved_when_env_missing(
        self, tmp_path, monkeypatch,
    ):
        """When the env var isn't set, the placeholder collapses to empty.

        This mirrors ``_resolve_env_refs``'s contract: missing env logs a
        warning and substitutes an empty string. The LLM factory's separate
        env fallback (ANTHROPIC_API_KEY -> AnthropicExtractor) is what
        ultimately surfaces the actionable error to the operator — this
        test pins that the config layer doesn't fabricate a valid-looking
        key when the env is empty.
        """
        monkeypatch.setenv("DATA_DIR", str(tmp_path))
        monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)

        _write_overlay(tmp_path, {"ai": {"api_key": "${ANTHROPIC_API_KEY}"}})

        with patch("config.loader.load_instance_config", return_value={}):
            from app.instance_config import load_instance_config
            cfg = load_instance_config()

        # Empty string, not the literal "${ANTHROPIC_API_KEY}". The factory
        # treats empty as missing and raises the documented ValueError, so
        # the eventual error message points the operator at the env, not
        # at a malformed YAML.
        assert cfg.get("ai", {}).get("api_key") == ""

    def test_overlay_deep_merges_with_static_base(self, tmp_path, monkeypatch):
        """Overlay wins per-leaf; sections only in the base still flow through."""
        monkeypatch.setenv("DATA_DIR", str(tmp_path))
        monkeypatch.setenv("ANTHROPIC_API_KEY", "k")

        _write_overlay(tmp_path, {"ai": {"api_key": "${ANTHROPIC_API_KEY}"}})

        # Static base contributes a section the overlay doesn't touch.
        static_base = {
            "instance": {"name": "Test"},
            "datasets": {"foo": {"id": 1}},
        }
        with patch("config.loader.load_instance_config", return_value=static_base):
            from app.instance_config import load_instance_config
            cfg = load_instance_config()

        assert cfg["instance"]["name"] == "Test"
        assert cfg["datasets"] == {"foo": {"id": 1}}
        assert cfg["ai"]["api_key"] == "k"
