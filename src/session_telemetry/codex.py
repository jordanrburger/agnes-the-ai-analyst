from __future__ import annotations

import hashlib
import re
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
from src.session_telemetry.otlp import LogRecord

CLIENT = "codex"
_NESTED_CALL = re.compile(r"exec-[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")


def is_codex(service: str) -> bool:
    return service.startswith("codex")


def _hash_key(prefix: str, name: str, at: datetime, sid: str) -> str:
    material = f"{name}|{at.isoformat()}|{sid}"
    return f"{prefix}:h:" + hashlib.sha256(material.encode()).hexdigest()[:32]


def _failed(value: Any) -> bool | None:
    if value is None or value == "":
        return None
    return str(value).lower() == "false"


def _events(record: LogRecord) -> list[SessionEvent]:
    a = record.attrs
    sid, name = as_id(a.get("conversation.id")), a.get("event.name")
    at = parse_time(a.get("event.timestamp"), record.time_ns)
    if not sid or not isinstance(name, str) or not name or at is None:
        return []
    model = as_id(a.get("model"))
    if name == "codex.user_prompt":
        key = _hash_key("p", f"{name}|{a.get('prompt_length')}", at, sid)
        return [make_event(CLIENT, sid, key, "prompt", at, content=as_text(a.get("prompt")))]
    if name == "codex.agent_response":
        item = as_id(a.get("item.id"))
        key = f"m:{item}" if item else _hash_key("m", name, at, sid)
        return [
            make_event(
                CLIENT,
                sid,
                key,
                "response",
                at,
                content=as_text(a.get("response")),
                model=model,
                ref=as_id(a.get("turn.id")),
            )
        ]
    if name == "codex.tool_result":
        call_id = as_id(a.get("call_id"))
        if not call_id or _NESTED_CALL.fullmatch(call_id):
            return []
        start = before(at, a.get("duration_ms"))
        tool_name = as_id(a.get("tool_name"))
        return [
            make_event(
                CLIENT,
                sid,
                f"t:{call_id}",
                "tool_call",
                start,
                tool_name=tool_name,
                ref=call_id,
                content=as_text(a.get("arguments")),
            ),
            make_event(
                CLIENT,
                sid,
                f"r:{call_id}",
                "tool_result",
                at,
                tool_name=tool_name,
                ref=call_id,
                content=as_text(a.get("output")),
                is_error=_failed(a.get("success")),
            ),
        ]
    if name == "codex.sse_event" and a.get("event.kind") == "response.completed" and a.get("ttft_ms") is not None:
        cached = as_count(a.get("cached_token_count"))
        counts = (
            max(as_count(a.get("input_token_count")) - cached, 0),
            as_count(a.get("output_token_count")),
            cached,
            0,
        )
        start = before(at, a.get("ttft_ms"))
        return [
            make_event(
                CLIENT,
                sid,
                usage_key(None, model, counts, start),
                "usage",
                start,
                model=model,
                input_tokens=counts[0],
                output_tokens=counts[1],
                cache_read_tokens=counts[2],
                cache_write_tokens=0,
            )
        ]
    return []


def events_from_logs(records: Iterable[LogRecord]) -> list[SessionEvent]:
    return [e for r in records if is_codex(r.service) for e in _events(r)]
