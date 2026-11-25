"""Tests for the stdio MCP server's dynamic passthrough registration.

Cover:

* The dynamic helper handles a missing server (V2ClientError on the GET)
  by returning ``[]`` silently — never explodes the stdio entrypoint.
* When the server returns a tool list, every entry is registered on the
  given FastMCP instance with the correct exposed name + description,
  and the synthesized callable posts to the right ``/call`` endpoint.
"""

from __future__ import annotations

import asyncio
from unittest.mock import patch

import pytest

pytest.importorskip("mcp", reason="mcp SDK not installed")

from mcp.server.mcpserver import MCPServer

from cli.mcp._dynamic_passthrough import register_passthrough_rows, register_passthrough_tools


def _fresh_mcp() -> MCPServer:
    return MCPServer("AgnesTest", instructions="test")


# ── helper: GET failure paths ─────────────────────────────────────────────


def test_register_silent_on_unexpected_exception():
    mcp_inst = _fresh_mcp()
    with patch(
        "cli.mcp._dynamic_passthrough.api_get_json",
        side_effect=ConnectionError("dns failed"),
    ):
        registered = register_passthrough_tools(mcp_inst)
    assert registered == []


# ── helper: success path ──────────────────────────────────────────────────


def _sample_tool_list():
    return [
        {
            "tool_id": "test-upstream.lookup",
            "source_id": "src_test",
            "source_name": "test-upstream",
            "exposed_name": "lookup",
            "description": "Look up a thing.",
            "input_schema": {
                "type": "object",
                "properties": {
                    "query": {"type": "string"},
                    "limit": {"type": "integer"},
                },
                "required": ["query"],
            },
        },
        {
            # Tool with non-identifier prop name — must fall back to **kwargs.
            "tool_id": "test-upstream.weird",
            "source_id": "src_test",
            "source_name": "test-upstream",
            "exposed_name": "weird",
            "description": "Bad prop name.",
            "input_schema": {
                "type": "object",
                "properties": {"some-thing": {"type": "string"}},
                "required": ["some-thing"],
            },
        },
    ]


def test_registered_callable_posts_to_invoke_endpoint():
    mcp_inst = _fresh_mcp()
    posted = []

    def _fake_post(path, payload):
        posted.append((path, payload))
        return {"is_error": False, "text": "Found 1 record", "data": {"rows": [{"name": "Alice"}]}}

    with patch("cli.mcp._dynamic_passthrough.api_get_json", return_value=_sample_tool_list()):
        with patch("cli.mcp._dynamic_passthrough.api_post_json", side_effect=_fake_post):
            register_passthrough_tools(mcp_inst)

            # Resolve the registered tool's callable and invoke it directly.
            tool = mcp_inst._tool_manager.get_tool("test-upstream.lookup")
            assert tool is not None
            # FastMCP wraps the callable; calling Tool.fn directly skips
            # parameter validation — sufficient for routing assertion.
            result = tool.fn(query="Alice", limit=5)

    assert result.content[0].text == "Found 1 record"
    assert result.structured_content == {"rows": [{"name": "Alice"}]}
    assert posted == [
        (
            "/api/mcp/passthrough/tools/test-upstream.lookup/call",
            {"arguments": {"query": "Alice", "limit": 5}, "for_model": True},
        )
    ]


def test_registered_kwargs_fallback_for_unsafe_prop_names():
    """Tools whose input schema has non-identifier prop names register a
    ``**kwargs`` wrapper so exec() never sees the unsafe identifier."""
    mcp_inst = _fresh_mcp()
    posted = []

    def _fake_post(path, payload):
        posted.append((path, payload))
        return {"is_error": False, "text": "ok"}

    with patch("cli.mcp._dynamic_passthrough.api_get_json", return_value=_sample_tool_list()):
        with patch("cli.mcp._dynamic_passthrough.api_post_json", side_effect=_fake_post):
            register_passthrough_tools(mcp_inst)
            asyncio.run(mcp_inst.call_tool("test-upstream.weird", {"some-thing": "x"}))

    assert posted == [
        (
            "/api/mcp/passthrough/tools/test-upstream.weird/call",
            {"arguments": {"some-thing": "x"}, "for_model": True},
        )
    ]


def test_a_tool_without_a_stored_schema_takes_and_forwards_any_argument():
    mcp_inst = _fresh_mcp()
    posted = []
    row = {"tool_id": "s.bare", "source_name": "s", "exposed_name": "bare", "input_schema": None}

    with patch(
        "cli.mcp._dynamic_passthrough.api_post_json", side_effect=lambda path, payload: posted.append(payload) or {}
    ):
        register_passthrough_rows(mcp_inst, [row])
        asyncio.run(mcp_inst.call_tool("s.bare", {"branch_id": "123", "limit": 5}))

    assert mcp_inst._tool_manager.get_tool("s.bare").parameters == {"type": "object", "additionalProperties": True}
    assert posted == [{"arguments": {"branch_id": "123", "limit": 5}, "for_model": True}]


def _noarg_tool_list():
    return [
        {
            "tool_id": "test-upstream.ping",
            "source_id": "src_test",
            "source_name": "test-upstream",
            "exposed_name": "ping",
            "description": "No-arg tool.",
            "input_schema": {"type": "object", "properties": {}},
        },
    ]


def test_registered_noarg_tool_has_no_kwargs_param():
    """Tools with an empty input schema (no properties) must register a
    parameterless callable — NOT a ``**kwargs`` wrapper, which FastMCP
    renders as a required ``kwargs`` field that breaks the only valid
    (empty) call."""
    mcp_inst = _fresh_mcp()
    with patch("cli.mcp._dynamic_passthrough.api_get_json", return_value=_noarg_tool_list()):
        register_passthrough_tools(mcp_inst)

    tool = mcp_inst._tool_manager.get_tool("test-upstream.ping")
    assert tool is not None
    # ``Tool.parameters`` is overwritten with the upstream input_schema after
    # registration, so it always looks clean. The schema FastMCP *actually*
    # validates incoming calls against is derived from the synthesized
    # function signature (``fn_metadata.arg_model``) — that's where the
    # ``**kwargs`` wrapper leaks a required ``kwargs`` field and breaks the
    # only valid (empty) call. Assert on the real validation model.
    schema = tool.fn_metadata.arg_model.model_json_schema()
    props = (schema or {}).get("properties") or {}
    required = (schema or {}).get("required") or []
    assert "kwargs" not in props, f"unexpected kwargs param: {schema}"
    assert "kwargs" not in required


# ── behaviour annotations (issue #2161) ───────────────────────────────────


def test_registered_tools_carry_read_only_hint_from_the_mutating_flag():
    """An MCP client that auto-approves read-only calls keys on
    ``annotations.readOnlyHint``; the stdio mirror derives it from the
    listing's ``mutating`` flag exactly as the server transports do."""
    mcp_inst = _fresh_mcp()
    tools = _sample_tool_list()
    tools[0]["mutating"] = False
    tools[1]["mutating"] = True
    with patch("cli.mcp._dynamic_passthrough.api_get_json", return_value=tools):
        register_passthrough_tools(mcp_inst)
    lookup = mcp_inst._tool_manager.get_tool("test-upstream.lookup")
    weird = mcp_inst._tool_manager.get_tool("test-upstream.weird")
    assert lookup.annotations.read_only_hint is True and lookup.annotations.destructive_hint is False
    assert weird.annotations.read_only_hint is False and weird.annotations.destructive_hint is True


def test_a_listing_without_the_mutating_field_yields_tools_that_ask():
    """A server that predates the field: fail toward asking, never toward
    running a possibly-writing tool unasked."""
    mcp_inst = _fresh_mcp()
    with patch("cli.mcp._dynamic_passthrough.api_get_json", return_value=_sample_tool_list()):
        register_passthrough_tools(mcp_inst)
    lookup = mcp_inst._tool_manager.get_tool("test-upstream.lookup")
    assert lookup.annotations.read_only_hint is False


def test_the_two_annotation_helpers_agree():
    """``cli/mcp/_dynamic_passthrough.py`` keeps a copy of the server-side
    helper (it must not import the server side); pin the two to the same
    verdicts so a change to one cannot leave the other behind."""
    from app.api.mcp.tools_generator import passthrough_annotations as server_side
    from cli.mcp._dynamic_passthrough import passthrough_annotations as cli_side

    for mutating in (True, False, None, 1, 0):
        assert server_side(mutating) == cli_side(mutating)


def _tool(name, schema):
    return {
        "tool_id": f"src.{name}",
        "source_id": "src",
        "source_name": "src",
        "exposed_name": name,
        "description": name,
        "input_schema": schema,
        "mutating": False,
    }


def test_a_malformed_required_skips_only_that_tool(capsys):
    mcp_inst = _fresh_mcp()
    tools = [
        _tool("first", {"type": "object", "properties": {"a": {"type": "string"}}, "required": ["a"]}),
        _tool("middle", {"type": "object", "properties": {"b": {"type": "string"}}, "required": 7}),
        _tool("third", {"type": "object", "properties": {"c": {"type": "string"}}}),
    ]
    with patch("cli.mcp._dynamic_passthrough.api_get_json", return_value=tools):
        registered = register_passthrough_tools(mcp_inst)
    assert registered == ["src.first", "src.third"]
    assert "src.middle" in capsys.readouterr().err


@pytest.mark.parametrize(
    "schema",
    [
        {"type": "object", "properties": {"q": {"type": "string"}}, "required": 0},
        {"type": "object", "properties": [], "required": []},
    ],
)
def test_falsy_malformed_schema_is_skipped(schema):
    mcp_inst = _fresh_mcp()
    with patch("cli.mcp._dynamic_passthrough.api_get_json", return_value=[_tool("bad", schema)]):
        assert register_passthrough_tools(mcp_inst) == []


def test_the_registered_callable_passes_server_images_through():
    cases = [
        ([{"mime_type": "image/png", "data": "QUFB"}], [("image", "QUFB")]),
        ({"mime_type": "image/png", "data": "QUFB"}, []),
        (None, []),
    ]
    for images, expected in cases:
        mcp_inst = _fresh_mcp()
        response = {"is_error": False, "text": "chart", "data": None, "images": images}
        with patch("cli.mcp._dynamic_passthrough.api_get_json", return_value=_sample_tool_list()):
            with patch("cli.mcp._dynamic_passthrough.api_post_json", return_value=response):
                register_passthrough_tools(mcp_inst)
                result = mcp_inst._tool_manager.get_tool("test-upstream.lookup").fn(query="q")
        assert result.content[0].text == "chart"
        assert [(block.type, block.data) for block in result.content[1:]] == expected
