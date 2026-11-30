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


def test_a_catastrophic_pattern_in_the_upstreams_input_schema_is_refused_within_its_cpu_bound(monkeypatch):
    from src import schema_evaluation

    monkeypatch.setattr(schema_evaluation, "EVALUATION_CPU_S", 1)
    schema = {"type": "object", "properties": {"q": {"type": "string", "pattern": "^(a+)+$"}}}
    with pytest.raises(ActionRefused) as refused:
        _check_arguments({"q": "a" * 40 + "!"}, schema)
    assert refused.value.code == "tool_schema_unevaluable"
    assert "1 seconds of CPU time" in refused.value.message


def test_the_pin_changes_when_the_tool_changes_its_inputs_or_its_class():
    row = {
        "input_schema": {"type": "object", "properties": {"limit": {"type": "integer"}}},
        "mutating": False,
        "admin_read_only": True,
    }
    pin = tool_pin("src", "list_accounts", row)
    assert pin["mutating"] is False
    assert tool_pin("src", "list_accounts", dict(row)) == pin
    assert tool_pin("src", "list_accounts", {**row, "mutating": True}) != pin
    assert tool_pin("src", "list_accounts", {**row, "input_schema": {"type": "object"}}) != pin
    hinted = {**row, "admin_read_only": None, "read_only_hint": True}
    assert tool_pin("src", "list_accounts", hinted)["mutating"] is True


def _agent_definition(tools):
    return {
        "workflow": "inventory",
        "goal": "g",
        "trigger": "manual",
        "bindings": {"crm": {"connection": "crm_standin"}, "analyst": {"agent": "analyst"}},
        "budget": {"usd": 1},
        "do": [
            {
                "review": {
                    "agent": "$bindings.analyst",
                    "task": "List inactive accounts",
                    "tools": tools,
                    "output_schema": {"summary": "string"},
                    "budget": {"usd": 0.5},
                }
            }
        ],
    }


def test_an_agent_step_may_name_a_tool_of_a_connection_binding():
    result = validate_definition(_agent_definition(["$bindings.crm.list_accounts"]))
    assert result.valid, [i.public() for i in result.errors]
    assert {
        p["source"]["kind"] for p in result.disclosure["acknowledgements_required"] + result.disclosure["blocked"]
    } <= {"connection"}
    definition = _agent_definition(["$bindings.crm.list_accounts"])
    assert view.agent_tool_reads(definition) == [("review", "crm", "list_accounts")]
    assert view.owner_connections(definition) == {"crm": "crm_standin"}
    for bad in (["$bindings.analyst.list_accounts"], ["$bindings.nobody.list_accounts"], ["list_accounts"]):
        codes = {i.code for i in validate_definition(_agent_definition(bad)).errors}
        assert codes & {"tool_connection", "unknown_tool"}, bad


def test_the_step_claim_admits_only_a_pinned_tool_an_admin_marked_read_only(monkeypatch):
    import types

    from src.workflows import agent_steps

    schema = {"type": "object", "properties": {"limit": {"type": "integer"}}}
    rows = [
        {
            "tool_id": "t_list",
            "original_name": "list_accounts",
            "source_id": "s_crm",
            "mutating": False,
            "admin_read_only": True,
            "input_schema": schema,
        },
        {
            "tool_id": "t_make",
            "original_name": "create_ticket",
            "source_id": "s_crm",
            "mutating": True,
            "input_schema": {},
        },
        {
            "tool_id": "t_hinted",
            "original_name": "list_users",
            "source_id": "s_crm",
            "mutating": False,
            "read_only_hint": True,
            "input_schema": schema,
        },
        {"tool_id": "t_else", "original_name": "list_accounts", "source_id": "s_other", "mutating": False},
    ]
    sources = {"s_crm": {"id": "s_crm", "name": "crm_standin", "scope": "per_user"}}
    monkeypatch.setattr(
        "src.repositories.tool_registry_repo", lambda: types.SimpleNamespace(list_by_mode=lambda *a, **k: rows)
    )
    monkeypatch.setattr("src.repositories.mcp_sources_repo", lambda: types.SimpleNamespace(get=sources.get))
    pins = {view.agent_tool_key("review", "crm", "list_accounts"): tool_pin("s_crm", "list_accounts", rows[0])}

    def resolve(tools, connections=None, tool_pins=pins):
        return agent_steps.resolve_tools(
            tools, connections if connections is not None else {"crm": "s_crm"}, {}, step="review", tool_pins=tool_pins
        )

    assert resolve(["$bindings.crm.list_accounts"]) == (["t_list"], {"t_list": {}}, {"t_list": []}, None)
    assert resolve(["$bindings.crm.create_ticket"])[3]
    hinted_pins = {**pins, view.agent_tool_key("review", "crm", "list_users"): tool_pin("s_crm", "list_users", rows[2])}
    assert "an admin marked read-only" in resolve(["$bindings.crm.list_users"], tool_pins=hinted_pins)[3]
    assert resolve(["$bindings.crm.list_accounts"], connections={})[3]
    assert resolve(["$bindings.crm.list_accounts"], tool_pins={})[3]
    drifted = {k: {**v, "schema_digest": "sha256:old"} for k, v in pins.items()}
    assert "changed" in resolve(["$bindings.crm.list_accounts"], tool_pins=drifted)[3]


@pytest.mark.parametrize(
    ("agent", "policy", "gap"),
    [
        ({"id": "a1", "is_default": False}, {"t_list": {}}, None),
        ({"id": "a1", "is_default": False}, {"t_other": {}}, "add it to the agent's action policy"),
        ({"id": "a1", "is_default": False}, None, "add it to the agent's action policy"),
        ({"id": "a0", "is_default": True}, None, "the default agent cannot"),
        (None, None, None),
    ],
)
def test_readiness_names_an_agent_that_may_not_use_its_step_tool(monkeypatch, agent, policy, gap):
    import types

    from app.api import mcp_policy
    from src.workflows import rights

    monkeypatch.setattr(
        "src.repositories.agents_repo",
        lambda: types.SimpleNamespace(get_by_slug=lambda owner, slug, **_: agent, get_by_id=lambda ref, **_: None),
    )
    monkeypatch.setattr(mcp_policy, "agent_tool_policy", lambda agent_id: policy)
    found = rights.agent_tool_gap("u1", "reader", "t_list")
    assert (found is None) if gap is None else (gap in found)


def _publish(approval):
    return {
        "publish": {
            "call": "artifact.update",
            "input": {"artifact": "$bindings.report", "markdown": "Accounts reviewed"},
            "approval": approval,
        }
    }


@pytest.mark.parametrize(
    "definition",
    [_definition(), _agent_definition(["$bindings.crm.list_accounts"])],
    ids=["tool-read-step", "agent-connected-tool"],
)
def test_an_outside_write_after_a_connection_read_needs_a_persons_approval(definition):
    definition = copy.deepcopy(definition)
    definition["bindings"]["report"] = {"artifact": "accounts-report"}
    definition["do"] = [step for step in definition["do"] if "ticket" not in step]
    definition["do"].append(_publish("none"))
    assert [i.code for i in validate_definition(definition).errors] == ["outside_write_needs_person"]
    definition["do"][-1] = _publish("person")
    result = validate_definition(definition)
    assert result.valid, [i.public() for i in result.errors]


def test_a_tool_reply_is_capped_and_loses_nul_characters_before_it_is_stored(monkeypatch):
    from types import SimpleNamespace

    from src.workflows.actions import mcp
    from src.workflows.engine.evaluate import MAX_STORED_BYTES, reject_unstorable

    replies = [
        SimpleNamespace(text="a\x00b", data={"k\x00": ["v\x00"]}, is_error=False, error_text=None),
        SimpleNamespace(text="", data=None, is_error=False, error_text=None, too_large=True, response_bytes=900_000),
    ]
    limits = []

    async def fake_call(source, tool, arguments, **kwargs):
        limits.append(kwargs.get("max_text_bytes"))
        return replies.pop(0)

    monkeypatch.setattr("connectors.mcp.client.call_tool_async", fake_call)
    capped = {"subject_user_id": "u", "max_reply_bytes": mcp.MAX_REPLY_BYTES}
    clean = mcp.call_connected_tool({"id": "s"}, "tool", {}, **capped)
    large = mcp.call_connected_tool({"id": "s"}, "tool", {}, **capped)
    assert limits == [mcp.MAX_REPLY_BYTES, mcp.MAX_REPLY_BYTES]
    assert clean.text == "ab" and clean.data == {"k": ["v"]} and not clean.too_large
    assert large.too_large and large.response_bytes == 900_000 and large.data is None
    assert "NUL" in (reject_unstorable({"text": "a\x00b"}) or "")
    assert "bytes" in (reject_unstorable({"text": "x" * (MAX_STORED_BYTES + 1)}) or "")
    assert reject_unstorable({"text": "ab"}) is None
    assert "cannot be stored" in (reject_unstorable({"text": "\ud800"}) or "")
