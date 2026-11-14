from __future__ import annotations

import pytest
from fastapi import HTTPException

from app.api import people_gate


def _refusal(check) -> dict:
    with pytest.raises(HTTPException) as caught:
        check()
    return caught.value.detail


@pytest.fixture
def flags(monkeypatch: pytest.MonkeyPatch) -> dict:
    state = {"directory": False, "people": False}
    monkeypatch.setattr("app.switches.switch_value", lambda name: state[name])
    monkeypatch.setattr(people_gate, "use_pg", lambda: True)
    return state


def test_people_alone_opens_the_directory_and_directory_alone_opens_no_people(flags: dict) -> None:
    from src.directory.resolve import directory_enabled
    from src.people.switch import people_enabled

    flags["directory"] = True
    assert (directory_enabled(), people_enabled()) == (True, False)
    flags.update(directory=False, people=True)
    assert (directory_enabled(), people_enabled()) == (True, True)
    flags["people"] = False
    assert (directory_enabled(), people_enabled()) == (False, False)


def test_sync_runs_only_while_people_is_on_and_the_setting_is_on(flags: dict, monkeypatch: pytest.MonkeyPatch) -> None:
    from src.directory.sync import directory_sync_enabled

    setting = {"on": True}
    monkeypatch.setattr("src.directory.sync.SYNC_RELEASED", True)
    monkeypatch.setattr(
        "app.instance_config.get_value",
        lambda *keys, default=None: setting["on"] if keys == ("directory", "sync", "enabled") else default,
    )
    assert directory_sync_enabled() is False
    flags["people"] = True
    assert directory_sync_enabled() is True
    setting["on"] = False
    assert directory_sync_enabled() is False


def test_people_off_refuses_with_people_disabled_and_sync_off_names_where_to_turn_it_on(
    flags: dict, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.api.admin_directory_sync import require_directory_sync

    monkeypatch.setattr("app.api.admin_directory_sync.use_pg", lambda: True)
    assert _refusal(people_gate.require_people)["error"] == "people_disabled"
    assert _refusal(require_directory_sync)["error"] == "people_disabled"
    flags["people"] = True
    monkeypatch.setattr("app.api.admin_directory_sync.directory_sync_enabled", lambda: False)
    detail = _refusal(require_directory_sync)
    assert detail["error"] == "directory_sync_off"
    assert "later release" in detail["message"]


def test_the_setting_alone_does_not_enable_sync_until_it_is_released(
    flags: dict, monkeypatch: pytest.MonkeyPatch
) -> None:
    from src.directory.sync import directory_sync_enabled

    flags["people"] = True
    monkeypatch.setattr(
        "app.instance_config.get_value",
        lambda *keys, default=None: True if keys == ("directory", "sync", "enabled") else default,
    )
    assert directory_sync_enabled() is False


def test_a_placement_refusal_carries_error_message_and_the_agent_routes_code() -> None:
    from src.people.place import _place_error

    detail = _place_error("agent_unit_outside_owner_unit", None, "Outside your unit.").detail
    assert detail == {
        "error": "agent_unit_outside_owner_unit",
        "code": "agent_unit_outside_owner_unit",
        "message": "Outside your unit.",
    }
    assert _place_error("agent_parent_invalid", "parent_self", "x").detail["reason"] == "parent_self"


def test_people_disabled_on_agent_routes_keeps_code_next_to_error(flags: dict) -> None:
    plain = _refusal(people_gate.require_people)
    assert "code" not in plain

    def agent_route() -> None:
        people_gate.require_people_for_agent_route()

    kept = _refusal(agent_route)
    assert (kept["error"], kept["code"]) == ("people_disabled", "people_disabled")
    assert kept["message"]
