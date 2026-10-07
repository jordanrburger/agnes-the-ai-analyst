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


# ── the admin feature inventory must agree with the runtime ────────────────


def _inventory_row(monkeypatch, name: str, stored: dict, env: dict | None = None):
    from app.api import admin

    monkeypatch.setattr(
        "app.instance_config.get_value",
        lambda *keys, default=None: stored.get(".".join(keys), default),
    )
    for var in ("AGNES_GRAPH_ENABLED", "AGNES_FACTS_ENABLED"):
        monkeypatch.delenv(var, raising=False)
    for k, v in (env or {}).items():
        monkeypatch.setenv(k, v)
    return next(r for r in admin._feature_flags_inventory() if r["name"] == name)


def test_inventory_reports_the_graph_on_when_only_the_legacy_key_enables_it(
    monkeypatch, _quiet_legacy_warning
):
    """The panel an operator consults to rule out a config problem must not
    say the opposite of what the instance is doing. With `facts.enabled: true`
    and no `graph.enabled`, graph requests succeed — so the inventory has to
    say so, and name config rather than default as the reason.
    """
    row = _inventory_row(monkeypatch, "graph", {"facts.enabled": True})
    assert row["effective"] is True, "the inventory disagreed with the live route gate"
    assert row["source"] == "config", "a value an operator wrote is not 'default'"


def test_inventory_reports_the_graph_on_from_the_legacy_env_var(monkeypatch, _quiet_legacy_warning):
    row = _inventory_row(monkeypatch, "graph", {}, env={"AGNES_FACTS_ENABLED": "1"})
    assert row["effective"] is True
    assert row["source"] == "env"


def test_inventory_still_says_default_when_nothing_is_set(monkeypatch, _quiet_legacy_warning):
    row = _inventory_row(monkeypatch, "graph", {})
    assert row["effective"] is False
    assert row["source"] == "default"


def test_inventory_select_row_follows_the_legacy_visibility_mode(monkeypatch, _quiet_legacy_warning):
    """The select path resolves its string through `switch_value`, which is
    legacy-aware — but its `source` probe was not."""
    for var in ("AGNES_GRAPH_VISIBILITY_MODE", "AGNES_FACTS_VISIBILITY_MODE"):
        monkeypatch.delenv(var, raising=False)
    row = _inventory_row(monkeypatch, "graph_visibility_mode", {"facts.visibility_mode": "all_evidence"})
    assert row["value_label"] == "all_evidence"
    assert row["source"] == "config"


# ── the editor must resolve per request, not once at import ───────────────


def _resolved_graph_fields(monkeypatch, stored: dict):
    """`_known_fields_resolved()` — the per-request view the panel renders."""
    from app.api import admin

    monkeypatch.setattr(
        "app.instance_config.get_value",
        lambda *keys, default=None: stored.get(".".join(keys), default),
    )
    for var in ("AGNES_GRAPH_ENABLED", "AGNES_FACTS_ENABLED",
                "AGNES_GRAPH_VISIBILITY_MODE", "AGNES_FACTS_VISIBILITY_MODE"):
        monkeypatch.delenv(var, raising=False)
    return admin._known_fields_resolved()["graph"]


def test_a_legacy_change_made_after_import_reaches_the_editor(monkeypatch, _quiet_legacy_warning):
    """`_KNOWN_FIELDS` is built once at import, so resolving the legacy
    fallback in the literal froze whatever the retired key held at boot. An
    operator who changed `facts.enabled` afterwards reached the runtime but
    not this panel — and `collectSection` posts every rendered leaf, so a
    routine save persisted the stale boot value under `graph.enabled` and
    outranked the live one (review finding).

    The registry is deliberately NOT reloaded here: the point is that a
    change visible to `get_value` at request time is visible to the panel,
    whatever the module held at import.
    """
    fields = _resolved_graph_fields(monkeypatch, {"facts.enabled": True})
    assert fields["enabled"]["default"] is True, (
        "the panel rendered a stale import-time default; saving would overwrite the live setting"
    )


def test_a_legacy_visibility_change_after_import_reaches_the_editor(monkeypatch, _quiet_legacy_warning):
    """The access-relevant half: a save must not widen visibility."""
    fields = _resolved_graph_fields(monkeypatch, {"facts.visibility_mode": "all_evidence"})
    assert fields["visibility_mode"]["default"] == "all_evidence"


def test_the_resolved_view_still_prefers_the_current_spelling(monkeypatch, _quiet_legacy_warning):
    fields = _resolved_graph_fields(monkeypatch, {"graph.enabled": False, "facts.enabled": True})
    assert fields["enabled"]["default"] is False


def test_the_resolved_view_falls_back_to_the_registry_default(monkeypatch, _quiet_legacy_warning):
    fields = _resolved_graph_fields(monkeypatch, {})
    assert fields["enabled"]["default"] is False
    assert fields["visibility_mode"]["default"] == "any_evidence"


# ── env-enabled instances must not be saved into a false default ──────────


def test_a_graph_enabled_only_by_the_retired_env_var_renders_on(monkeypatch, _quiet_legacy_warning):
    """Review finding: the editor's unset default read YAML only, while the
    runtime checks the env var FIRST — under both spellings. An instance
    enabled solely by `AGNES_FACTS_ENABLED=1` therefore rendered "off", and
    a routine section save wrote `graph.enabled: false` into the overlay. The
    env var masks that until someone removes it, at which point the graph
    goes dark with nobody having chosen to turn it off.
    """
    from app.api import admin

    monkeypatch.setattr("app.instance_config.get_value", lambda *k, default=None: default)
    monkeypatch.delenv("AGNES_GRAPH_ENABLED", raising=False)
    monkeypatch.setenv("AGNES_FACTS_ENABLED", "1")

    assert admin._renamed_knob_default(("graph", "enabled"), False) is True, (
        "the editor would render 'off' and a save would persist it over an env-enabled graph"
    )


def test_the_current_env_var_is_honoured_too(monkeypatch, _quiet_legacy_warning):
    from app.api import admin

    monkeypatch.setattr("app.instance_config.get_value", lambda *k, default=None: default)
    monkeypatch.delenv("AGNES_FACTS_ENABLED", raising=False)
    monkeypatch.setenv("AGNES_GRAPH_ENABLED", "1")
    assert admin._renamed_knob_default(("graph", "enabled"), False) is True


def test_the_retired_env_var_carries_the_visibility_mode_too(monkeypatch, _quiet_legacy_warning):
    """The access-relevant half: an env-set `all_evidence` must not be saved
    back down to `any_evidence`."""
    from app.api import admin

    monkeypatch.setattr("app.instance_config.get_value", lambda *k, default=None: default)
    monkeypatch.delenv("AGNES_GRAPH_VISIBILITY_MODE", raising=False)
    monkeypatch.setenv("AGNES_FACTS_VISIBILITY_MODE", "all_evidence")
    assert admin._renamed_knob_default(("graph", "visibility_mode"), "any_evidence") == "all_evidence"


def test_yaml_still_works_with_no_env_var_at_all(monkeypatch, _quiet_legacy_warning):
    """The YAML half this helper originally covered must keep working."""
    from app.api import admin

    monkeypatch.setattr(
        "app.instance_config.get_value",
        lambda *k, default=None: {"facts.enabled": True}.get(".".join(k), default),
    )
    for var in ("AGNES_GRAPH_ENABLED", "AGNES_FACTS_ENABLED"):
        monkeypatch.delenv(var, raising=False)
    assert admin._renamed_knob_default(("graph", "enabled"), False) is True
