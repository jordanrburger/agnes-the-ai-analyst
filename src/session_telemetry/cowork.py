from __future__ import annotations

from collections.abc import Iterable

from src.session_telemetry.claude_code import event_from_log
from src.session_telemetry.events import SessionEvent, as_count, as_id, as_text, make_event, parse_time
from src.session_telemetry.otlp import LogRecord

SERVICE = "cowork"
CLIENT = "cowork"


def is_cowork(service: str) -> bool:
    return service == SERVICE


def enabled() -> bool:
    from app.switches import switch_value

    return bool(switch_value("cowork_telemetry_ingest"))


def _rejected(record: LogRecord) -> list[SessionEvent]:
    a = record.attrs
    sid, tool_id = as_id(a.get("session.id")), as_id(a.get("tool_use_id"))
    at = parse_time(a.get("event.timestamp"), record.time_ns)
    if not sid or not tool_id or at is None or a.get("decision") != "reject":
        return []
    tool_name = as_id(a.get("tool_name"))
    seq = as_count(a.get("event.sequence"))
    return [
        make_event(
            CLIENT,
            sid,
            f"t:{tool_id}",
            "tool_call",
            at,
            tool_name=tool_name,
            ref=tool_id,
            content=as_text(a.get("tool_parameters")),
            is_error=True,
            seq=seq,
        ),
        make_event(
            CLIENT, sid, f"r:{tool_id}", "tool_result", at, tool_name=tool_name, ref=tool_id, is_error=True, seq=seq
        ),
    ]


def events_from_logs(records: Iterable[LogRecord]) -> list[SessionEvent]:
    out: list[SessionEvent] = []
    for record in records:
        if not is_cowork(record.service):
            continue
        if record.attrs.get("event.name") == "tool_decision":
            out.extend(_rejected(record))
            continue
        result = event_from_log(record, CLIENT)
        if result is not None:
            out.extend(result if isinstance(result, list) else [result])
    return out
