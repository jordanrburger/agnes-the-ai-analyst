from __future__ import annotations

import hashlib
from collections.abc import Iterable
from datetime import datetime, timedelta
from typing import Any

from src.session_telemetry.events import SessionEvent, make_event, parse_time, usage_key
from src.session_telemetry.otlp import LogRecord

CLIENT = "codex"


def is_codex(service: str) -> bool:
    return service.startswith("codex")


def _int(value: Any) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return 0


def _hash_key(prefix: str, name: str, at: datetime, sid: str) -> str:
    material = "|".join([name, at.isoformat(), sid])
    return f"{prefix}:h:" + hashlib.sha256(material.encode()).hexdigest()[:32]


def _failed(value: Any) -> bool | None:
    if value is None or value == "":
        return None
    return str(value).lower() == "false"


def _events(record: LogRecord) -> list[SessionEvent]:
    a = record.attrs
    sid, name = a.get("conversation.id"), a.get("event.name")
    at = parse_time(a.get("event.timestamp"), record.time_ns)
    if not sid or not name or at is None:
        return []
    if name == "codex.user_prompt":
        key = _hash_key("p", f"{name}|{a.get('prompt_length')}", at, sid)
        return [make_event(CLIENT, sid, key, "prompt", at, content=a.get("prompt"))]
    if name == "codex.agent_response":
        item = a.get("item.id")
        key = f"m:{item}" if item else _hash_key("m", name, at, sid)
        return [
            make_event(
                CLIENT, sid, key, "response", at,
                content=a.get("response"), model=a.get("model"), ref=a.get("turn.id"),
            )
        ]
    if name == "codex.tool_result":
        call_id = a.get("call_id")
        if not call_id:
            return []
        start = at - timedelta(milliseconds=_int(a.get("duration_ms")))
        return [
            make_event(
                CLIENT, sid, f"t:{call_id}", "tool_call", start,
                tool_name=a.get("tool_name"), ref=call_id, content=a.get("arguments"),
            ),
            make_event(
                CLIENT, sid, f"r:{call_id}", "tool_result", at,
                tool_name=a.get("tool_name"), ref=call_id, content=a.get("output"),
                is_error=_failed(a.get("success")),
            ),
        ]
    if name == "codex.sse_event" and a.get("event.kind") == "response.completed" and a.get("ttft_ms") is not None:
        cached = _int(a.get("cached_token_count"))
        counts = (_int(a.get("input_token_count")) - cached, _int(a.get("output_token_count")), cached, 0)
        return [
            make_event(
                CLIENT, sid, usage_key(None, a.get("model"), counts, at), "usage", at, model=a.get("model"),
                input_tokens=counts[0], output_tokens=counts[1], cache_read_tokens=counts[2], cache_write_tokens=0,
            )
        ]
    return []


def events_from_logs(records: Iterable[LogRecord]) -> list[SessionEvent]:
    return [e for r in records if is_codex(r.service) for e in _events(r)]
