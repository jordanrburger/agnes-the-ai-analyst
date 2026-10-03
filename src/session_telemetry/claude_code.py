from __future__ import annotations

import hashlib
import json
from collections.abc import Iterable
from datetime import datetime, timedelta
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


def _hash_key(prefix: str, name: str, at: datetime, sid: str) -> str:
    material = "|".join([name, at.isoformat(), sid])
    return f"{prefix}:h:" + hashlib.sha256(material.encode()).hexdigest()[:32]


def _present(value: Any) -> bool:
    return value is not None and value != ""


def _agent(attrs: dict[str, Any]) -> str | None:
    source = str(attrs.get("query_source") or "")
    if not source.startswith("agent:"):
        return None
    return str(attrs.get("agent.name") or source.rsplit(":", 1)[-1])


def _event_from_log(record: LogRecord) -> SessionEvent | list[SessionEvent] | None:
    a = record.attrs
    sid = a.get("session.id")
    name = a.get("event.name")
    at = parse_time(a.get("event.timestamp"), record.time_ns)
    if not sid or not name or at is None:
        return None
    if name == "user_prompt":
        attrs = {"command_name": a["command_name"]} if a.get("command_name") else {}
        key = f"p:{a['prompt.id']}" if a.get("prompt.id") else _hash_key("p", name, at, sid)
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
        if a.get("message.uuid"):
            key = f"m:{a['message.uuid']}"
        elif a.get("request_id"):
            key = f"m:r:{a['request_id']}"
        else:
            key = _hash_key("m", name, at, sid)
        return make_event(
            CLIENT, sid, key, "response", at, content=a.get("response"), model=a.get("model"),
            ref=a.get("request_id"), agent=_agent(a), seq=_int(a.get("event.sequence")),
        )
    if name == "tool_result":
        tool_id = a.get("tool_use_id")
        if not tool_id:
            return None
        start = at - timedelta(milliseconds=_int(a.get("duration_ms")))
        failed = _failed(a.get("success"))
        return [
            make_event(
                CLIENT, sid, f"t:{tool_id}", "tool_call", start, tool_name=a.get("tool_name"),
                ref=tool_id, content=a.get("tool_input") or a.get("tool_parameters"),
                is_error=failed, seq=_int(a.get("event.sequence")),
            ),
            make_event(
                CLIENT, sid, f"r:{tool_id}", "tool_result", at, tool_name=a.get("tool_name"),
                ref=tool_id, is_error=failed, seq=_int(a.get("event.sequence")),
            ),
        ]
    if name == "api_error":
        sequence = a.get("event.sequence")
        key = f"e:{sequence}" if _present(sequence) else _hash_key("e", name, at, sid)
        return make_event(CLIENT, sid, key, "error", at, content=a.get("error"), model=a.get("model"))
    return None


def events_from_logs(records: Iterable[LogRecord]) -> list[SessionEvent]:
    out: list[SessionEvent] = []
    for record in records:
        if record.service != SERVICE:
            continue
        result = _event_from_log(record)
        if result is None:
            continue
        out.extend(result if isinstance(result, list) else [result])
    return out


def _output(span: Span) -> str | None:
    for event in span.events:
        if event.name == "tool.output":
            value = event.attrs.get("content", event.attrs.get("output"))
            return value if isinstance(value, str) else (json.dumps(value) if value is not None else None)
    return None


def events_from_spans(spans: Iterable[Span]) -> list[SessionEvent]:
    spans = [s for s in spans if s.service == SERVICE]
    verdicts: dict[str, bool] = {}
    for s in spans:
        if s.name == "claude_code.tool.execution" and s.attrs.get("tool_use_id") and "success" in s.attrs:
            verdicts[s.attrs["tool_use_id"]] = _failed(s.attrs["success"])
    rejected_parents = {
        s.parent_span_id
        for s in spans
        if s.name == "claude_code.tool.blocked_on_user" and s.attrs.get("decision") == "reject" and s.parent_span_id
    }
    out: list[SessionEvent] = []
    for span in spans:
        if span.name != "claude_code.tool":
            continue
        a = span.attrs
        sid, tool_id = a.get("session.id"), a.get("tool_use_id")
        if not sid or not tool_id or not span.start_ns or not span.end_ns:
            continue
        start, end = parse_time(None, span.start_ns), parse_time(None, span.end_ns)
        if span.span_id and span.span_id in rejected_parents:
            failed: bool | None = True
        else:
            failed = verdicts.get(tool_id)
        attrs = {"command": a["full_command"]} if a.get("full_command") else {}
        out.append(
            make_event(
                CLIENT, sid, f"t:{tool_id}", "tool_call", start, tool_name=a.get("tool_name"), ref=tool_id,
                attrs=attrs,
            )
        )
        out.append(
            make_event(
                CLIENT, sid, f"r:{tool_id}", "tool_result", end, tool_name=a.get("tool_name"), ref=tool_id,
                content=_output(span), is_error=failed,
            )
        )
    return out
