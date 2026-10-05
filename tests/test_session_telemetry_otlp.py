import pytest

from src.session_telemetry.otlp import UndecodableBatch, decode_logs, decode_traces
from tests.session_telemetry_fixtures import batches


def test_decodes_claude_code_logs_with_service_and_session():
    records = [r for signal, body in batches("claude_rich") if signal == "logs" for r in decode_logs(body)]
    names = {r.attrs.get("event.name") for r in records}
    assert {"user_prompt", "api_request", "assistant_response", "tool_result"} <= names
    assert {r.service for r in records} == {"claude-code"}
    assert all(r.attrs.get("session.id") for r in records if r.attrs.get("event.name") == "api_request")


def test_decodes_claude_code_tool_spans_with_output_events():
    spans = [s for signal, body in batches("claude_rich") if signal == "traces" for s in decode_traces(body)]
    tools = [s for s in spans if s.name == "claude_code.tool"]
    assert len(tools) == 5
    assert any(e.name == "tool.output" for s in tools for e in s.events)
    assert all(s.end_ns >= s.start_ns > 0 for s in tools)


def test_decodes_codex_logs():
    records = [r for signal, body in batches("codex_basic") if signal == "logs" for r in decode_logs(body)]
    assert any(r.attrs.get("event.name") == "codex.user_prompt" for r in records)
    assert all(r.service.startswith("codex") for r in records)


def test_garbage_is_refused():
    with pytest.raises(UndecodableBatch):
        decode_logs(b"\xff\x00not protobuf")
