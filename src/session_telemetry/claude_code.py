from __future__ import annotations

import json
from collections.abc import Iterable
from datetime import timedelta
from typing import Any

from src.session_telemetry.events import SessionEvent, make_event, parse_time, usage_key
from src.session_telemetry.otlp import LogRecord, Span

SERVICE = "claude-code"
CLIENT = "claude_code"


def _int(value: Any) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return 0


def _failed(value: Any) -> bool:
    return str(value).lower() == "false"


def _agent(attrs: dict[str, Any]) -> str | None:
    source = str(attrs.get("query_source") or "")
    if not source.startswith("agent:"):
        return None
    return str(attrs.get("agent.name") or source.rsplit(":", 1)[-1])


def _event_from_log(record: LogRecord) -> SessionEvent | None:
    a = record.attrs
    sid = a.get("session.id")
    name = a.get("event.name")
    at = parse_time(a.get("event.timestamp"), record.time_ns)
    if not sid or not name or at is None:
        return None
    if name == "user_prompt":
        attrs = {"command_name": a["command_name"]} if a.get("command_name") else {}
        key = f"p:{a.get('prompt.id') or a.get('event.sequence')}"
        return make_event(CLIENT, sid, key, "prompt", at, content=a.get("prompt"), attrs=attrs, seq=_int(a.get("event.sequence")))
    if name == "api_request":
        counts = tuple(_int(a.get(k)) for k in ("input_tokens", "output_tokens", "cache_read_tokens", "cache_creation_tokens"))
        start = at - timedelta(milliseconds=_int(a.get("duration_ms")))
        return make_event(
            CLIENT,
            sid,
            usage_key(a.get("request_id"), a.get("model"), counts, start),
            "usage",
            start,
            model=a.get("model"),
            input_tokens=counts[0],
            output_tokens=counts[1],
            cache_read_tokens=counts[2],
            cache_write_tokens=counts[3],
            agent=_agent(a),
            ref=a.get("request_id"),
            seq=_int(a.get("event.sequence")),
        )
    if name == "assistant_response":
        key = f"m:{a['message.uuid']}" if a.get("message.uuid") else f"m:r:{a.get('request_id') or a.get('event.sequence')}"
        return make_event(
            CLIENT, sid, key, "response", at, content=a.get("response"), model=a.get("model"),
            ref=a.get("request_id"), agent=_agent(a), seq=_int(a.get("event.sequence")),
        )
    if name == "tool_result":
        start = at - timedelta(milliseconds=_int(a.get("duration_ms")))
        return make_event(
            CLIENT, sid, f"t:{a.get('tool_use_id')}", "tool_call", start, tool_name=a.get("tool_name"),
            ref=a.get("tool_use_id"), content=a.get("tool_input") or a.get("tool_parameters"),
            is_error=_failed(a.get("success")), seq=_int(a.get("event.sequence")),
        )
    if name == "api_error":
        return make_event(CLIENT, sid, f"e:{a.get('event.sequence')}", "error", at, content=a.get("error"), model=a.get("model"))
    return None


def events_from_logs(records: Iterable[LogRecord]) -> list[SessionEvent]:
    return [e for r in records if r.service == SERVICE for e in [_event_from_log(r)] if e is not None]


def _output(span: Span) -> str | None:
    for event in span.events:
        if event.name == "tool.output":
            value = event.attrs.get("content", event.attrs.get("output"))
            return value if isinstance(value, str) else (json.dumps(value) if value is not None else None)
    return None


def events_from_spans(spans: Iterable[Span]) -> list[SessionEvent]:
    spans = [s for s in spans if s.service == SERVICE]
    executed = {
        s.attrs.get("tool_use_id"): not _failed(s.attrs.get("success"))
        for s in spans
        if s.name == "claude_code.tool.execution"
    }
    out: list[SessionEvent] = []
    for span in spans:
        if span.name != "claude_code.tool":
            continue
        a = span.attrs
        sid, tool_id = a.get("session.id"), a.get("tool_use_id")
        if not sid or not tool_id:
            continue
        start, end = parse_time(None, span.start_ns), parse_time(None, span.end_ns)
        command = {"command": a["full_command"]} if a.get("full_command") else None
        out.append(
            make_event(
                CLIENT, sid, f"t:{tool_id}", "tool_call", start, tool_name=a.get("tool_name"), ref=tool_id,
                content=json.dumps(command) if command else None,
            )
        )
        out.append(
            make_event(
                CLIENT, sid, f"r:{tool_id}", "tool_result", end, tool_name=a.get("tool_name"), ref=tool_id,
                content=_output(span), is_error=not executed.get(tool_id, False),
            )
        )
    return out
