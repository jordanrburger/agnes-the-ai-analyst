"""Chat user memory: when the feature exists at all, and the tool's entry point."""

from __future__ import annotations

import pytest

import app.chat.user_memory as um


@pytest.mark.parametrize(
    ("switch", "postgres", "profiles", "expected"),
    [
        (True, True, True, True),
        (False, True, True, False),
        (True, False, True, False),
        (True, True, False, False),
    ],
)
def test_available_needs_the_switch_postgres_and_agent_profiles(monkeypatch, switch, postgres, profiles, expected):
    import app.instance_config as instance_config
    import app.switches as switches
    import src.repositories as repositories

    monkeypatch.setattr(switches, "switch_value", lambda name: switch if name == "chat_user_memory" else None)
    monkeypatch.setattr(repositories, "use_pg", lambda: postgres)
    monkeypatch.setattr(instance_config, "get_agent_profiles_enabled", lambda: profiles)

    assert um.chat_user_memory_available() is expected


def test_a_switch_that_cannot_be_read_means_unavailable(monkeypatch):
    import app.switches as switches

    def boom(name):
        raise RuntimeError("overlay unreadable")

    monkeypatch.setattr(switches, "switch_value", boom)
    assert um.chat_user_memory_available() is False
