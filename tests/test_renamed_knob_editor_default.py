"""A renamed knob's editor default must not overwrite the legacy value.

Live review finding on the 2026-09-22 graph vocabulary alignment. The
server-config panel renders the writable overlay where a value exists and the
DECLARED default where it does not, and saving a section materializes what it
rendered. For a knob whose config key was renamed those combine badly:

  instance.yaml:  facts.enabled: true     (legacy spelling, no graph.enabled)
  runtime:        graph ON                (get_value_with_legacy falls back)
  editor showed:  off                     (the registry default)
  admin saves ->  graph.enabled: false    materialized, OUTRANKS the legacy key

...and the graph silently goes dark on an instance that had it deliberately
on. The `visibility_mode` version is worse: it would move a deliberate
`all_evidence` back to `any_evidence`, widening what each caller can see. A
vocabulary rename must never be able to change who sees what.
"""

from __future__ import annotations

import pytest


@pytest.fixture
def _quiet_legacy_warning():
    """The legacy fallback warns once per process by name; reset it so each
    case is independent of run order."""
    from app import instance_config

    instance_config._LEGACY_WARNED.clear()
    yield
    instance_config._LEGACY_WARNED.clear()


def _default_for(monkeypatch, config_keys, fallback, stored: dict):
    from app.api import admin

    monkeypatch.setattr(
        "app.instance_config.get_value",
        lambda *keys, default=None: stored.get(".".join(keys), default),
    )
    return admin._renamed_knob_default(config_keys, fallback)


def test_legacy_enabled_is_what_the_editor_shows(monkeypatch, _quiet_legacy_warning):
    """The exact scenario: legacy key on, current key absent."""
    shown = _default_for(monkeypatch, ("graph", "enabled"), False, {"facts.enabled": True})
    assert shown is True, (
        "the editor would render 'off' and saving would materialize it over a legacy 'on'"
    )


def test_legacy_visibility_mode_is_what_the_editor_shows(monkeypatch, _quiet_legacy_warning):
    """The access-relevant one: a deliberate `all_evidence` must survive a save."""
    shown = _default_for(
        monkeypatch, ("graph", "visibility_mode"), "any_evidence", {"facts.visibility_mode": "all_evidence"}
    )
    assert shown == "all_evidence", "saving would have widened visibility back to any_evidence"


def test_the_current_spelling_wins_over_the_legacy_one(monkeypatch, _quiet_legacy_warning):
    """An operator who has migrated sees their own value, not the retired key's."""
    shown = _default_for(
        monkeypatch, ("graph", "enabled"), False, {"graph.enabled": False, "facts.enabled": True}
    )
    assert shown is False


def test_neither_spelling_set_falls_back_to_the_registry_default(monkeypatch, _quiet_legacy_warning):
    """No config at all: the declared default, exactly as before this fix."""
    shown = _default_for(monkeypatch, ("graph", "enabled"), False, {})
    assert shown is False
    mode = _default_for(monkeypatch, ("graph", "visibility_mode"), "any_evidence", {})
    assert mode == "any_evidence"


def test_a_knob_that_was_never_renamed_is_untouched(monkeypatch, _quiet_legacy_warning):
    """The helper only special-cases keys in LEGACY_CONFIG_KEYS; everything
    else must still read straight from the switch registry."""
    from app.api import admin

    assert admin._renamed_knob_default(("sharepoint", "enabled"), False) == admin._switch_default_path(
        ("sharepoint", "enabled"), False
    )
