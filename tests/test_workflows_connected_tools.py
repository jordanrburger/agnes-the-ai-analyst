from __future__ import annotations

import copy

import pytest

from src.workflows import contracts as contract_registry
from src.workflows import definition_view as view
from src.workflows.actions.errors import ActionRefused
from src.workflows.actions.tools import _check_arguments, tool_pin
from src.workflows.validator import validate_definition


@pytest.fixture(autouse=True)
def _switches(monkeypatch):
    monkeypatch.setattr("app.switches.switch_value", lambda name: name == "agent_workflows")


def _definition():
    return {
        "workflow": "saas",
        "goal": "g",
        "trigger": "manual",
        "bindings": {"crm": {"connection": "crm_standin"}, "boss": {"person": "boss@example.com"}},
        "budget": {"usd": 1},
        "do": [
            {
                "accounts": {
                    "call": "tool.read",
                    "input": {"connection": "$bindings.crm", "tool": "list_accounts", "arguments": {"limit": 50}},
                }
            },
            {
                "ticket": {
                    "call": "tool.write",
                    "input": {
                        "connection": "$bindings.crm",
                        "tool": "create_ticket",
                        "arguments": {"title": "Review", "body": "$accounts.output.text"},
                    },
                    "approval": "person($bindings.boss)",
                }
            },
        ],
    }


def test_a_read_and_an_approved_write_validate_and_pair_the_connection_in_disclosure():
    result = validate_definition(_definition())
    assert result.valid, [i.public() for i in result.errors]
    kinds = {(p["source"]["kind"], p["destination"]["kind"]) for p in result.disclosure["acknowledgements_required"]}
    assert kinds == {("connection", "connection")}


@pytest.mark.parametrize(
    ("change", "code"),
    [
        (lambda d: d["do"][1]["ticket"].__setitem__("approval", "none"), "approval_required"),
        (lambda d: d["do"][1]["ticket"].pop("approval"), "approval_required"),
        (lambda d: d["do"][0]["accounts"]["input"].__setitem__("tool", "$accounts.output.text"), "tool_name"),
        (lambda d: d["do"][0]["accounts"]["input"].__setitem__("connection", "crm_standin"), "destination_not_bound"),
        (lambda d: d["do"][0]["accounts"].__setitem__("approval", "person($bindings.boss)"), "invalid_approval"),
        (lambda d: d["do"][0]["accounts"]["input"].__setitem__("arguments", ["limit"]), "tool_arguments"),
    ],
)
def test_what_a_connected_tool_step_may_not_do_is_refused(change, code):
    definition = copy.deepcopy(_definition())
    change(definition)
    assert code in {i.code for i in validate_definition(definition).errors}


def test_each_tool_step_runs_under_its_connection_binding_with_its_own_tool():
    definition = _definition()
    assert view.tool_steps(definition) == [
        ("accounts", "crm", "list_accounts", "tool.read"),
        ("ticket", "crm", "create_ticket", "tool.write"),
    ]
    assert view.owner_connections(definition) == {"crm": "crm_standin"}
    assert view.used_operations_by_provider(definition) == {"crm": {"tool.read", "tool.write"}}
    write = view.effective_contract(definition, "ticket", contract_registry.get_contract("tool.write"))
    assert (write.provider, write.mcp_tool) == ("crm", "create_ticket")
    shared = contract_registry.get_contract("tool.write")
    assert view.effective_contract(definition, "accounts", shared) is shared


def test_arguments_are_checked_against_the_tools_input_schema():
    schema = {"type": "object", "properties": {"limit": {"type": "integer", "maximum": 100}}, "required": ["limit"]}
    _check_arguments({"limit": 50}, schema)
    for bad in ({}, {"limit": 500}, {"limit": "fifty"}):
        with pytest.raises(ActionRefused):
            _check_arguments(bad, schema)


def test_the_pin_changes_when_the_tool_changes_its_inputs_or_its_class():
    row = {"input_schema": {"type": "object", "properties": {"limit": {"type": "integer"}}}, "mutating": False}
    pin = tool_pin("src", "list_accounts", row)
    assert tool_pin("src", "list_accounts", dict(row)) == pin
    assert tool_pin("src", "list_accounts", {**row, "mutating": True}) != pin
    assert tool_pin("src", "list_accounts", {**row, "input_schema": {"type": "object"}}) != pin
