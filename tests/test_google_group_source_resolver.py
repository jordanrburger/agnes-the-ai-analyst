from __future__ import annotations

import pytest

from app.auth.group_sources import google_config


@pytest.fixture
def setup(monkeypatch):
    from app import switches

    state = {"switch": False, "google": {}}
    original = switches.switch_value
    monkeypatch.setattr(
        switches,
        "switch_value",
        lambda name: state["switch"] if name == "google_group_source" else original(name),
    )
    monkeypatch.setattr(
        "app.instance_config.load_instance_config", lambda: {"group_sources": {"google": state["google"]}}
    )
    monkeypatch.setenv("GOOGLE_ADMIN_SDK_SUBJECT", "env-admin@example.com")
    monkeypatch.setenv("AGNES_GOOGLE_GROUP_PREFIX", "Env_")
    monkeypatch.setenv("AGNES_GROUP_ADMIN_EMAIL", "Env-Admins@example.com")
    monkeypatch.delenv("GOOGLE_ADMIN_SDK_MOCK_GROUPS", raising=False)
    return state


def test_switch_off_reads_the_environment_whatever_the_yaml_says(setup):
    setup["google"] = {"enabled": True, "subject": "yaml@example.com", "group_prefix": "yaml_"}
    cfg = google_config.load()
    assert (cfg.managed, cfg.enabled, cfg.subject, cfg.group_prefix) == (False, True, "env-admin@example.com", "env_")
    assert cfg.admin_group == "env-admins@example.com"


def test_switch_on_without_enabled_key_still_reads_the_environment(setup):
    setup["switch"] = True
    setup["google"] = {"subject": "yaml@example.com"}
    cfg = google_config.load()
    assert (cfg.managed, cfg.subject) == (False, "env-admin@example.com")


def test_switch_on_with_enabled_key_reads_yaml_and_ignores_the_environment(setup):
    setup["switch"] = True
    setup["google"] = {"enabled": False, "subject": "yaml@example.com", "group_prefix": "Yaml_"}
    cfg = google_config.load()
    assert (cfg.managed, cfg.enabled, cfg.subject, cfg.group_prefix) == (True, False, "yaml@example.com", "yaml_")
    assert cfg.admin_group == ""
    assert google_config.environment().subject == "env-admin@example.com"
