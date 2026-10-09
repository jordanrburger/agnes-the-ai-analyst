"""Server-side passthrough tool shaping (app/api/mcp/tools_generator.py).

Regression guard: a tool with an EMPTY input schema is advertised with an
empty object schema, NOT a ``kwargs`` property. A client that rendered
``kwargs`` as a required field would 422 the only valid (empty) call.
"""

from __future__ import annotations

import asyncio

import pytest

pytest.importorskip("mcp", reason="mcp SDK not installed")

from mcp.server.mcpserver.exceptions import ToolError

from app.api.mcp import tools_generator as tg

ROW = {
    "tool_id": "src1.noarg_tool",
    "source_id": "src1",
    "original_name": "noarg_tool",
    "exposed_name": "noarg_tool",
    "description": "",
    "mutating": False,
}


def _tool(input_schema):
    return tg.passthrough_mcp_tool({**ROW, "input_schema": input_schema}, "fake")


def test_empty_schema_advertises_no_kwargs_param():
    tool = _tool({"type": "object", "properties": {}})
    assert "kwargs" not in (tool.input_schema.get("properties") or {})
    assert "kwargs" not in (tool.input_schema.get("required") or [])


def test_none_schema_advertises_an_empty_object_schema():
    assert _tool(None).input_schema == {"type": "object", "properties": {}}


def test_the_stored_schema_is_advertised_verbatim():
    schema = {"type": "object", "properties": {"q": {"type": "string", "enum": ["a", "b"]}}, "required": ["q"]}
    assert _tool(schema).input_schema == schema


def test_description_defaults_to_the_source_and_upstream_name():
    assert _tool(None).description == "Passthrough to fake.noarg_tool"


def test_read_only_row_is_annotated_read_only_and_a_mutating_one_destructive():
    read_only = tg.passthrough_mcp_tool({**ROW, "input_schema": None, "mutating": False})
    mutating = tg.passthrough_mcp_tool({**ROW, "input_schema": None, "mutating": True})
    assert read_only.annotations.read_only_hint is True
    assert mutating.annotations.read_only_hint is False
    assert mutating.annotations.destructive_hint is True


def test_arguments_keep_only_schema_properties_and_drop_none():
    schema = {"type": "object", "properties": {"q": {"type": "string"}, "n": {"type": "integer"}}}
    assert tg.passthrough_arguments(schema, {"q": "Alice", "n": None, "stray": 1}) == {"q": "Alice"}


def test_a_missing_required_argument_is_refused_naming_only_the_field():
    schema = {"type": "object", "properties": {"q": {"type": "string"}}, "required": ["q"]}
    with pytest.raises(ToolError) as excinfo:
        tg.passthrough_arguments(schema, {"other": "secret-value"})
    assert "q" in str(excinfo.value)
    assert "secret-value" not in str(excinfo.value)


def test_a_schema_with_a_non_identifier_property_passes_arguments_through():
    schema = {"type": "object", "properties": {"weird-key": {"type": "string"}}}
    assert tg.passthrough_arguments(schema, {"weird-key": "v", "x": None}) == {"weird-key": "v", "x": None}


def test_an_empty_schema_drops_every_argument():
    assert tg.passthrough_arguments({"type": "object", "properties": {}}, {"a": 1}) == {}


def _capture_call_tool_async(monkeypatch):
    from connectors.mcp.client import ToolCallResult

    captured: dict = {}

    async def _fake(source, original_name, *, arguments=None, caller_user_id=None, caller_agent_id=None):
        captured["caller_user_id"] = caller_user_id
        captured["caller_agent_id"] = caller_agent_id
        captured["arguments"] = arguments
        return ToolCallResult(text="ok", data=None, is_error=False)

    monkeypatch.setattr(tg, "call_tool_async", _fake)
    return captured


def test_forward_threads_the_caller_id(monkeypatch):
    captured = _capture_call_tool_async(monkeypatch)
    out = asyncio.run(
        tg._forward_with_gates(
            source={"id": "src1", "name": "fake"},
            original_name="lookup",
            arguments={"q": "Alice"},
            caller="analyst1",
            tool_id=None,
        )
    )
    assert out == "ok"
    assert captured["caller_user_id"] == "analyst1"
    assert captured["arguments"] == {"q": "Alice"}


def test_forward_without_a_caller_sends_none(monkeypatch):
    captured = _capture_call_tool_async(monkeypatch)
    asyncio.run(
        tg._forward_with_gates(
            source={"id": "src1", "name": "fake"}, original_name="lookup", arguments={}, caller=None, tool_id=None
        )
    )
    assert captured["caller_user_id"] is None
    assert captured["caller_agent_id"] is None


def test_forward_threads_the_caller_agent_id(monkeypatch):
    captured = _capture_call_tool_async(monkeypatch)
    asyncio.run(
        tg._forward_with_gates(
            source={"id": "src1", "name": "fake"},
            original_name="lookup",
            arguments={},
            caller="owner1",
            tool_id=None,
            caller_agent_id="ag_1",
        )
    )
    assert captured["caller_agent_id"] == "ag_1"


def test_a_short_credential_masked_in_the_error_document_keeps_it_valid_json():
    import json

    from connectors.mcp.client import ToolCallResult, _scrubbed_error_document

    payload = {"reason": "bad filter", "token": "abcd"}
    outcome = ToolCallResult(text=json.dumps(payload), data=payload, is_error=True)

    document = json.loads(_scrubbed_error_document(outcome, ["abcd"]))

    assert document["reason"] == "bad filter"
    assert "abcd" not in document["token"]
