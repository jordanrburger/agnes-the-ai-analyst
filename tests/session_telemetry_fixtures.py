from __future__ import annotations

import json
from pathlib import Path

ROOT = Path(__file__).parent / "fixtures" / "session_telemetry"


def fixture_dir(name: str) -> Path:
    return ROOT / name


def batches(name: str) -> list[tuple[str, bytes]]:
    out = []
    for path in sorted(fixture_dir(name).glob("*.bin")):
        signal = path.name.split(".")[1]
        out.append((signal, path.read_bytes()))
    return out


def transcript_lines(name: str) -> list[dict]:
    directory = fixture_dir(name)
    path = directory / "transcript.jsonl"
    if not path.exists():
        path = directory / "rollout.jsonl"
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]


def claude_prompt_batch(
    session_id: str, prompt: str, *, attrs: dict | None = None, resource: dict | None = None
) -> bytes:
    from opentelemetry.proto.collector.logs.v1 import logs_service_pb2

    message = logs_service_pb2.ExportLogsServiceRequest()
    resource_logs = message.resource_logs.add()
    for key, value in {"service.name": "claude-code", **(resource or {})}.items():
        resource_logs.resource.attributes.add(key=key).value.string_value = value
    record = resource_logs.scope_logs.add().log_records.add()
    record.time_unix_nano = 1_791_100_800_000_000_000
    fields = {
        "session.id": session_id,
        "event.name": "user_prompt",
        "event.timestamp": "2026-10-04T08:00:00Z",
        "prompt.id": f"{session_id}-p1",
        "prompt": prompt,
        **(attrs or {}),
    }
    for key, value in fields.items():
        record.attributes.add(key=key).value.string_value = value
    return message.SerializeToString()


def cowork_batch(session_id: str, *, resource: dict | None = None, user: dict | None = None) -> bytes:
    from opentelemetry.proto.collector.logs.v1 import logs_service_pb2

    common = {
        "session.id": session_id,
        "prompt.id": f"{session_id}-p1",
        "organization.id": "org-1",
        "user.account_uuid": "acct-1",
        "terminal.type": "non-interactive",
        **(user or {}),
    }
    tool_parameters = '{"mcp_server_name":"agnes","mcp_tool_name":"query"}'
    events = [
        {"event.name": "user_prompt", "prompt": "Which table holds orders?", "prompt_length": "25"},
        {
            "event.name": "api_request",
            "model": "claude-sonnet-5-5",
            "request_id": "req_1",
            "input_tokens": "1200",
            "output_tokens": "300",
            "cache_read_tokens": "100",
            "cache_creation_tokens": "50",
            "duration_ms": "900",
            "cost_usd": "0.01",
        },
        {
            "event.name": "tool_decision",
            "tool_name": "mcp_tool",
            "tool_use_id": "toolu_1",
            "tool_source": "mcp",
            "decision": "accept",
            "source": "config",
            "tool_parameters": tool_parameters,
        },
        {
            "event.name": "tool_result",
            "tool_name": "mcp_tool",
            "tool_use_id": "toolu_1",
            "success": "true",
            "duration_ms": "120",
            "mcp_server_scope": "user",
            "tool_parameters": tool_parameters,
            "tool_input": '{"sql": "select 1"}',
        },
        {
            "event.name": "tool_decision",
            "tool_name": "mcp_tool",
            "tool_use_id": "toolu_2",
            "tool_source": "mcp",
            "decision": "reject",
            "source": "user_reject",
            "tool_parameters": tool_parameters,
        },
        {
            "event.name": "assistant_response",
            "model": "claude-sonnet-5-5",
            "request_id": "req_1",
            "response": "Orders are in the orders table.",
            "response_length": "31",
        },
    ]
    message = logs_service_pb2.ExportLogsServiceRequest()
    resource_logs = message.resource_logs.add()
    for key, value in {"service.name": "cowork", "service.version": "4.16336.0", **(resource or {})}.items():
        resource_logs.resource.attributes.add(key=key).value.string_value = value
    scope = resource_logs.scope_logs.add()
    for index, fields in enumerate(events, start=1):
        record = scope.log_records.add()
        record.time_unix_nano = 1_791_100_800_000_000_000 + index * 1_000_000_000
        attrs = {**common, "event.timestamp": f"2026-10-04T08:00:{index:02d}Z", "event.sequence": str(index), **fields}
        for key, value in attrs.items():
            record.attributes.add(key=key).value.string_value = value
    return message.SerializeToString()
