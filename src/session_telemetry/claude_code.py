from __future__ import annotations

import hashlib
from collections.abc import Iterable
from datetime import datetime
from typing import Any

from src.session_telemetry.events import (
    SessionEvent,
    as_count,
    as_id,
    as_text,
    before,
    make_event,
    parse_time,
    usage_key,
)
from src.session_telemetry.otlp import LogRecord, Span

SERVICE = "claude-code"
SERVICES = frozenset({SERVICE, "claude-code-desktop"})
CLIENT = "claude_code"


def is_claude_code(service: str) -> bool:
    return service in SERVICES


def _failed(value: Any) -> bool:
    return str(value).lower() == "false"


def _hash_key(prefix: str, name: str, at: datetime, sid: str) -> str:
    material = f"{name}|{at.isoformat()}|{sid}"
    return f"{prefix}:h:" + hashlib.sha256(material.encode()).hexdigest()[:32]


def _agent(attrs: dict[str, Any]) -> str | None:
    source = attrs.get("query_source")
    if not isinstance(source, str) or not source.startswith("agent:"):
        return None
    return as_id(attrs.get("agent.name")) or source.rsplit(":", 1)[-1]


def event_from_log(record: LogRecord, client: str = CLIENT) -> SessionEvent | list[SessionEvent] | None:
    a = record.attrs
    sid = as_id(a.get("session.id"))
    name = a.get("event.name")
    at = parse_time(a.get("event.timestamp"), record.time_ns)
    if not sid or not isinstance(name, str) or not name or at is None:
        return None
    seq = as_count(a.get("event.sequence"))
    model = as_id(a.get("model"))
    request_id = as_id(a.get("request_id"))
    if name == "user_prompt":
        command = as_id(a.get("command_name"))
        attrs = {"command_name": command} if command else {}
        prompt_id = as_id(a.get("prompt.id"))
        key = f"p:{prompt_id}" if prompt_id else _hash_key("p", name, at, sid)
        return make_event(client, sid, key, "prompt", at, content=as_text(a.get("prompt")), attrs=attrs, seq=seq)
    if name == "api_request":
        counts = tuple(
            as_count(a.get(k)) for k in ("input_tokens", "output_tokens", "cache_read_tokens", "cache_creation_tokens")
        )
        start = before(at, a.get("duration_ms"))
        return make_event(
            client,
            sid,
            usage_key(request_id, model, counts, start),
            "usage",
            start,
            model=model,
            input_tokens=counts[0],
            output_tokens=counts[1],
            cache_read_tokens=counts[2],
            cache_write_tokens=counts[3],
            agent=_agent(a),
            ref=request_id,
            seq=seq,
        )
    if name == "assistant_response":
        message_uuid = as_id(a.get("message.uuid"))
        if message_uuid:
            key = f"m:{message_uuid}"
        elif request_id:
            key = f"m:r:{request_id}"
        else:
            key = _hash_key("m", name, at, sid)
        return make_event(
            client,
            sid,
            key,
            "response",
            at,
            content=as_text(a.get("response")),
            model=model,
            ref=request_id,
            agent=_agent(a),
            seq=seq,
        )
    if name == "tool_result":
        tool_id = as_id(a.get("tool_use_id"))
        if not tool_id:
            return None
        start = before(at, a.get("duration_ms"))
        failed = _failed(a.get("success"))
        tool_name = as_id(a.get("tool_name"))
        return [
            make_event(
                client,
                sid,
                f"t:{tool_id}",
                "tool_call",
                start,
                tool_name=tool_name,
                ref=tool_id,
                content=as_text(a.get("tool_input") or a.get("tool_parameters")),
                is_error=failed,
                seq=seq,
            ),
            make_event(
                client,
                sid,
                f"r:{tool_id}",
                "tool_result",
                at,
                tool_name=tool_name,
                ref=tool_id,
                is_error=failed,
                seq=seq,
            ),
        ]
    if name == "api_error":
        sequence = as_id(a.get("event.sequence"))
        key = f"e:{sequence}" if sequence else _hash_key("e", name, at, sid)
        return make_event(client, sid, key, "error", at, content=as_text(a.get("error")), model=model)
    return None


def events_from_logs(records: Iterable[LogRecord]) -> list[SessionEvent]:
    out: list[SessionEvent] = []
    for record in records:
        if not is_claude_code(record.service):
            continue
        result = event_from_log(record)
        if result is None:
            continue
        out.extend(result if isinstance(result, list) else [result])
    return out


def _output(span: Span) -> str | None:
    for event in span.events:
        if event.name == "tool.output":
            return as_text(event.attrs.get("content", event.attrs.get("output")))
    return None


_BUILTIN_AGENT = "agent.builtin."


def _builtin_name(value: Any) -> str | None:
    if isinstance(value, str) and value.startswith(_BUILTIN_AGENT):
        return as_id(value[len(_BUILTIN_AGENT) :])
    return None


def _agent_names(spans: list[Span]) -> dict[str, str]:
    by_id = {s.span_id: s for s in spans if s.span_id}
    names: dict[str, str] = {}
    for s in spans:
        agent_id = as_id(s.attrs.get("agent_id"))
        if s.name != "claude_code.tool" or not agent_id:
            continue
        parent = by_id.get(s.parent_span_id)
        dispatch = by_id.get(parent.parent_span_id) if parent else None
        name = as_id(dispatch.attrs.get("subagent_type")) if dispatch else None
        if name:
            names.setdefault(agent_id, name)
    for s in spans:
        agent_id = as_id(s.attrs.get("agent_id"))
        if s.name != "claude_code.llm_request" or not agent_id:
            continue
        name = as_id(s.attrs.get("agent.name")) or _builtin_name(s.attrs.get("query_source_safe"))
        if name:
            names[agent_id] = name
    return names


def events_from_spans(spans: Iterable[Span]) -> list[SessionEvent]:
    spans = [s for s in spans if is_claude_code(s.service)]
    names = _agent_names(spans)
    verdicts: dict[str, bool] = {}
    for s in spans:
        verdict_id = as_id(s.attrs.get("tool_use_id"))
        if s.name == "claude_code.tool.execution" and verdict_id and "success" in s.attrs:
            verdicts[verdict_id] = _failed(s.attrs["success"])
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
        sid, tool_id = as_id(a.get("session.id")), as_id(a.get("tool_use_id"))
        if not sid or not tool_id or not span.start_ns or not span.end_ns:
            continue
        start, end = parse_time(None, span.start_ns), parse_time(None, span.end_ns)
        if start is None or end is None:
            continue
        if span.span_id and span.span_id in rejected_parents:
            failed: bool | None = True
        else:
            failed = verdicts.get(tool_id)
        command = as_text(a.get("full_command"))
        attrs = {"command": command} if command else {}
        tool_name = as_id(a.get("tool_name"))
        agent_id = as_id(a.get("agent_id"))
        agent = names.get(agent_id, agent_id) if agent_id else None
        marker = {"agent_id": agent_id} if agent_id else {}
        out.append(
            make_event(
                CLIENT,
                sid,
                f"t:{tool_id}",
                "tool_call",
                start,
                tool_name=tool_name,
                ref=tool_id,
                agent=agent,
                attrs={**attrs, **marker},
            )
        )
        out.append(
            make_event(
                CLIENT,
                sid,
                f"r:{tool_id}",
                "tool_result",
                end,
                tool_name=tool_name,
                ref=tool_id,
                agent=agent,
                content=_output(span),
                is_error=failed,
                attrs=marker,
            )
        )
    return out
