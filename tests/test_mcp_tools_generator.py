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


def test_none_schema_advertises_an_open_object_schema():
    assert _tool(None).input_schema == {"type": "object", "additionalProperties": True}


def test_read_only_row_is_annotated_read_only_and_a_mutating_one_destructive():
    read_only = tg.passthrough_mcp_tool({**ROW, "input_schema": None, "mutating": False})
    mutating = tg.passthrough_mcp_tool({**ROW, "input_schema": None, "mutating": True})
    assert read_only.annotations.read_only_hint is True
    assert mutating.annotations.read_only_hint is False
    assert mutating.annotations.destructive_hint is True


def test_an_unadvertised_argument_is_refused_naming_what_the_tool_takes():
    schema = {"type": "object", "properties": {"q": {"type": "string"}, "n": {"type": "integer"}}}
    with pytest.raises(ToolError) as excinfo:
        tg.passthrough_arguments(schema, {"q": "Alice", "nn": 1}, "lookup")
    assert str(excinfo.value) == "lookup does not take: nn. It takes q, n. Did you mean n instead of nn?"


@pytest.mark.parametrize(
    ("required", "expected"),
    [
        pytest.param("q", "missing required argument(s): q", id="short-name"),
        pytest.param("q" * 1000, f"missing required argument(s): {'q' * 63}…", id="oversized-name-is-clipped"),
    ],
)
def test_a_missing_required_argument_is_refused_naming_only_the_field(required, expected):
    schema = {"type": "object", "properties": {required: {"type": "string"}, "n": {}}, "required": [required]}
    with pytest.raises(ToolError) as excinfo:
        tg.passthrough_arguments(schema, {"n": "secret-value"}, "lookup")
    assert str(excinfo.value) == expected


def test_a_schema_with_a_non_identifier_property_passes_arguments_through_only_when_open():
    properties = {"weird-key": {"type": "string"}}
    open_schema = {"type": "object", "properties": properties, "additionalProperties": True}
    assert tg.passthrough_arguments(open_schema, {"weird-key": "v", "x": None}, "lookup") == {
        "weird-key": "v",
        "x": None,
    }
    closed = {"type": "object", "properties": properties, "additionalProperties": False}
    with pytest.raises(ToolError) as excinfo:
        tg.passthrough_arguments(closed, {"weird-key": "v", "unknown": "SECRET"}, "lookup")
    assert str(excinfo.value) == "lookup does not take: unknown. It takes weird-key."


def test_an_empty_schema_refuses_any_argument_and_an_open_or_missing_one_does_not():
    with pytest.raises(ToolError) as excinfo:
        tg.passthrough_arguments({"type": "object", "properties": {}}, {"a": 1}, "lookup")
    assert str(excinfo.value) == "lookup does not take: a. It takes no arguments."
    assert tg.passthrough_arguments(None, {"a": 1}, "lookup") == {"a": 1}
    assert tg.passthrough_arguments({"type": "object"}, {"a": 1}, "lookup") == {"a": 1}
    open_schema = {"type": "object", "properties": {"q": {}}, "additionalProperties": True}
    assert tg.passthrough_arguments(open_schema, {"q": "x", "a": 1}, "lookup") == {"q": "x"}
    patterned = {
        "type": "object",
        "properties": {"x-key": {}},
        "patternProperties": {"^x-": {}},
        "additionalProperties": False,
    }
    assert tg.passthrough_arguments(patterned, {"x-key": 1, "x-other": 2}, "lookup") == {"x-key": 1, "x-other": 2}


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
    assert out.content[0].text == "ok"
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


def _image_upstream(monkeypatch, *, is_error=False, pii_fields=None, text=None):
    from connectors.mcp.client import RawImage, ToolCallResult
    from tests.test_mcp_images import _encoded

    image = RawImage("image/png", _encoded(size=(8, 8)))

    async def _fake(*_args, **_kwargs):
        body = text if text is not None else ("view not found" if is_error else "")
        return ToolCallResult(text=body, data=None, is_error=is_error, images=(image,))

    monkeypatch.setattr(tg, "call_tool_async", _fake)
    monkeypatch.setattr("app.switches.switch_value", lambda name: name == "mcp_passthrough_images")
    monkeypatch.setattr(
        tg,
        "_authorize_call",
        lambda **_kwargs: tg._AuthorizedCall(
            source={"id": "src1", "name": "fake"},
            original_name="view",
            arguments={},
            caller_agent_id=None,
            forward_user_id="u1",
            caller_is_admin=False,
            pii_fields=pii_fields,
        ),
    )
    return image


def _forward_recording_images():
    from src import mcp_images

    async def _run():
        with mcp_images.call_image_audit() as recorded:
            try:
                return await tg._forward_with_gates(arguments={}, caller="u1", tool_id="src1.view"), recorded
            except tg.PassthroughRefusal as exc:
                return exc, recorded

    return asyncio.run(_run())


def test_forward_withholds_images_for_personal_fields_errors_and_switch_off(monkeypatch):
    image = _image_upstream(monkeypatch, pii_fields=["email"])
    out, recorded = _forward_recording_images()
    assert [block.type for block in out.content] == ["text"]
    assert "this tool masks personal fields" in out.content[0].text
    assert (recorded["images_withheld"], recorded["image_withheld_reasons"]) == (1, ["pii_masked_tool"])
    assert image.data not in repr(out)

    _image_upstream(monkeypatch, is_error=True)
    out, recorded = _forward_recording_images()
    assert isinstance(out, tg.PassthroughRefusal)
    assert image.data not in str(out)
    assert recorded["image_withheld_reasons"] == ["error_result"]

    _image_upstream(monkeypatch, text='{"error": "not found"}')
    out, recorded = _forward_recording_images()
    assert [(block.type, block.text) for block in out.content] == [("text", '{"error": "not found"}')]
    assert recorded["image_withheld_reasons"] == ["error_result"]

    _image_upstream(monkeypatch)
    monkeypatch.setattr("app.switches.switch_value", lambda name: False)
    out, recorded = _forward_recording_images()
    assert [(block.type, block.text) for block in out.content] == [("text", "")]
    assert recorded["image_withheld_reasons"] == ["switch_off"]
