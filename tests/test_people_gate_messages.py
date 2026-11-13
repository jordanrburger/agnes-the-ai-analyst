from __future__ import annotations

import pytest
from fastapi import HTTPException

from app.api import people_gate


def _switches(monkeypatch: pytest.MonkeyPatch, *, people: bool, capabilities: bool, directory: bool) -> None:
    monkeypatch.setattr(people_gate, "use_pg", lambda: True)
    monkeypatch.setattr(people_gate, "people_enabled", lambda: people and directory)
    monkeypatch.setattr(people_gate, "capabilities_enabled", lambda: capabilities and people and directory)
    monkeypatch.setattr(
        people_gate,
        "switch_value",
        lambda name: {"people": people, "capabilities": capabilities, "directory": directory}[name],
    )


def _refusal(check) -> dict:
    with pytest.raises(HTTPException) as caught:
        check()
    return caught.value.detail


@pytest.mark.parametrize(
    ("people", "capabilities", "directory", "named"),
    [
        (True, True, False, "the Directory"),
        (False, True, True, "the People section"),
        (False, True, False, "the People section"),
    ],
)
def test_capabilities_on_names_the_prerequisite_that_is_off(
    monkeypatch: pytest.MonkeyPatch, people: bool, capabilities: bool, directory: bool, named: str
) -> None:
    _switches(monkeypatch, people=people, capabilities=capabilities, directory=directory)
    detail = _refusal(people_gate.require_capabilities)
    assert detail["error"] == "capabilities_disabled"
    assert f"need {named}" in detail["message"]


def test_capabilities_off_keeps_its_plain_message(monkeypatch: pytest.MonkeyPatch) -> None:
    _switches(monkeypatch, people=True, capabilities=False, directory=True)
    assert _refusal(people_gate.require_capabilities)["message"] == "Capabilities are switched off on this instance"


def test_people_on_without_the_directory_names_the_directory(monkeypatch: pytest.MonkeyPatch) -> None:
    _switches(monkeypatch, people=True, capabilities=False, directory=False)
    detail = _refusal(people_gate.require_people)
    assert detail["error"] == "people_disabled"
    assert "needs the Directory" in detail["message"]


def test_save_warns_when_a_switch_is_switched_on_without_its_prerequisite(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.api import admin

    state = {"directory": True, "people": False, "capabilities": False, "directory_sync": False}
    monkeypatch.setattr(people_gate, "switch_value", lambda name: state[name])
    monkeypatch.setattr("app.switches.switch_value", lambda name: state[name])

    assert admin._prerequisite_warnings({"features": {"capabilities": True}}) == [
        "features.capabilities: Capabilities are switched on but need the People section, which is switched off"
    ]
    assert admin._prerequisite_warnings({"features": {"people": True, "capabilities": True}}) == []
    state["directory"] = False
    assert admin._prerequisite_warnings({"features": {"people": True}}) == [
        "features.people: the People section is switched on but needs the Directory, which is switched off"
    ]
    assert admin._prerequisite_warnings({"features": {"directory_sync": True}}) == [
        "features.directory_sync: Directory sync is switched on but needs the Directory, which is switched off"
    ]
    assert admin._prerequisite_warnings({"features": {"capabilities": False}}) == []


def test_settings_rows_say_what_each_switch_needs(seeded_app) -> None:
    response = seeded_app["client"].get(
        "/api/admin/server-config/settings", headers={"Authorization": f"Bearer {seeded_app['admin_token']}"}
    )
    rows = {row["key"]: row for row in response.json()["settings"]}
    assert rows["features.capabilities"]["needs"] == [{"key": "features.people", "label": "People section"}]
    assert rows["features.people"]["needs"] == [{"key": "features.directory", "label": "Directory"}]
    assert rows["features.directory_sync"]["needs"] == [{"key": "features.directory", "label": "Directory"}]
    assert rows["features.directory"]["needs"] == []


def test_a_placement_refusal_carries_error_message_and_the_agent_routes_code() -> None:
    from src.people.place import _place_error

    detail = _place_error("agent_unit_outside_owner_unit", None, "Outside your unit.").detail
    assert detail == {
        "error": "agent_unit_outside_owner_unit",
        "code": "agent_unit_outside_owner_unit",
        "message": "Outside your unit.",
    }
    assert _place_error("agent_parent_invalid", "parent_self", "x").detail["reason"] == "parent_self"


def test_people_disabled_on_agent_routes_keeps_code_next_to_error(monkeypatch: pytest.MonkeyPatch) -> None:
    _switches(monkeypatch, people=False, capabilities=False, directory=True)
    plain = _refusal(people_gate.require_people)
    assert "code" not in plain

    def agent_route() -> None:
        people_gate.require_people_for_agent_route()

    kept = _refusal(agent_route)
    assert (kept["error"], kept["code"]) == ("people_disabled", "people_disabled")
    assert kept["message"]
