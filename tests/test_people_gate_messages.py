from __future__ import annotations

import pytest
from fastapi import HTTPException

from app.api import people_gate


def _switches(monkeypatch: pytest.MonkeyPatch, *, people: bool, capabilities: bool, directory: bool) -> None:
    monkeypatch.setattr(people_gate, "use_pg", lambda: True)
    monkeypatch.setattr(people_gate, "directory_enabled", lambda: directory)
    monkeypatch.setattr(people_gate, "people_enabled", lambda: people and directory)
    monkeypatch.setattr(people_gate, "capabilities_enabled", lambda: capabilities and people and directory)
    monkeypatch.setattr(
        people_gate, "switch_value", lambda name: {"people": people, "capabilities": capabilities}[name]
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
