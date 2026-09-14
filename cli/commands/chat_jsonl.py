"""`agnes chat --jsonl` — machine-readable session protocol, pure core.

Implements the stdin/stdout JSON-lines protocol described in
`docs/superpowers/specs/2026-09-14-cli-chat-jsonl-session-protocol-design.md`:
constants (limits, capabilities, deadlines), stdout record builders, stdin
command parsing/validation, size-capping of history and SSE payloads, and
`TURN_END` outcome classification. This module intentionally holds none of
the runtime (no threads, no network, no `Coordinator`, no `run_jsonl` entry
point) — those land in later tasks on top of this pure logic.

Caveat inherited from the spec: this mode cannot prove that a session has
no running execution — `cancel`/`delete` outcomes that depend on the
server's state after a dropped connection are reported as `unknown`/`null`
rather than guessed.
"""

from __future__ import annotations

import json
import os
from typing import Any, NamedTuple

PROTOCOL = 1
LIMITS = {
    "stdin_line_bytes": 1024 * 1024,
    "history_messages": 200,
    "message_content_bytes": 256 * 1024,
    "event_payload_bytes": 4 * 1024 * 1024,
}
CAPABILITIES = ["send", "cancel", "upload", "history", "delete", "exit"]
STARTUP_QUEUE_MAX = 64
POOL_QUEUE_MAX = 8
POOL_SIZE = 2


def _env_float(name: str, default: float) -> float:
    raw = os.environ.get(f"AGNES_CHAT_JSONL_{name}")
    try:
        return float(raw) if raw else default
    except ValueError:
        return default


CANCEL_DEADLINE_S = _env_float("CANCEL_DEADLINE_S", 10.0)
DELETE_DEADLINE_S = _env_float("DELETE_DEADLINE_S", 60.0)
HISTORY_DEADLINE_S = _env_float("HISTORY_DEADLINE_S", 60.0)
UPLOAD_DEADLINE_S = _env_float("UPLOAD_DEADLINE_S", 600.0)
HARD_EXIT_S = _env_float("HARD_EXIT_S", 2.0)

_KINDS = {"data", "image", "document"}


class Command(NamedTuple):
    op: str
    op_id: str
    fields: dict


class Rejected(NamedTuple):
    reason: str
    op_id: str | None
    rejected_op_id: str | None
    message: str


def parse_command(raw: bytes, seen_op_ids: set[str]) -> Command | Rejected:
    """Validate one stdin line into a `Command` or a `Rejected`.

    Precedence exactly: line length -> UTF-8 -> JSON object -> `op_id`
    present (non-empty str) -> unique -> `op` known -> required fields
    present, right type, non-empty. An `op_id` is consumed (added to
    `seen_op_ids`) the instant it passes the uniqueness check, whether or
    not the rest of the line goes on to validate.
    """
    if len(raw) > LIMITS["stdin_line_bytes"]:
        return Rejected("line_too_long", None, None, "stdin line exceeds stdin_line_bytes")
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        return Rejected("invalid_utf8", None, None, "stdin line is not valid UTF-8")
    try:
        obj = json.loads(text)
    except ValueError:
        obj = None
    if not isinstance(obj, dict):
        return Rejected("not_json_object", None, None, "stdin line is not a JSON object")
    op_id = obj.get("op_id")
    if not isinstance(op_id, str) or not op_id:
        return Rejected("missing_op_id", None, None, "op_id must be a non-empty string")
    if op_id in seen_op_ids:
        return Rejected("duplicate_op_id", None, op_id, f"op_id {op_id!r} was already used")
    seen_op_ids.add(op_id)
    op = obj.get("op")
    if op not in CAPABILITIES:
        return Rejected("unknown_op", op_id, None, f"unknown op {op!r}")
    fields: dict[str, Any] = {}
    if op == "send":
        v = obj.get("input")
        if v is None:
            return Rejected("missing_field", op_id, None, "send requires input")
        if not isinstance(v, str) or not v:
            return Rejected("invalid_field", op_id, None, "input must be a non-empty string")
        fields["input"] = v
    elif op == "cancel":
        v = obj.get("target_op_id")
        if v is None:
            return Rejected("missing_field", op_id, None, "cancel requires target_op_id")
        if not isinstance(v, str) or not v:
            return Rejected("invalid_field", op_id, None, "target_op_id must be a non-empty string")
        fields["target_op_id"] = v
    elif op == "upload":
        p = obj.get("path")
        if p is None:
            return Rejected("missing_field", op_id, None, "upload requires path")
        if not isinstance(p, str) or not p:
            return Rejected("invalid_field", op_id, None, "path must be a non-empty string")
        kind = obj.get("kind", "data")
        if kind not in _KINDS:
            return Rejected("invalid_field", op_id, None, f"kind must be one of {sorted(_KINDS)}")
        as_table = obj.get("as_table")
        if as_table is not None and (not isinstance(as_table, str) or not as_table):
            return Rejected("invalid_field", op_id, None, "as_table must be a non-empty string")
        fields.update(path=p, kind=kind, as_table=as_table)
    return Command(op, op_id, fields)


# --------------------------------------------------------------------------
# stdout record builders
# --------------------------------------------------------------------------


def hello(cli_version: str) -> dict:
    return {
        "type": "HELLO",
        "op_id": None,
        "protocol": PROTOCOL,
        "cli_version": cli_version,
        "capabilities": CAPABILITIES,
        "limits": LIMITS,
    }


def session_record(
    session_id: str,
    agent_id: str,
    agent_slug: str | None,
    state: str,
    resumed: bool,
    messages: list[dict],
    history_truncated: bool,
) -> dict:
    return {
        "type": "SESSION",
        "op_id": None,
        "session_id": session_id,
        "agent_id": agent_id,
        "agent_slug": agent_slug,
        "state": state,
        "resumed": resumed,
        "messages": messages,
        "history_truncated": history_truncated,
    }


def event_record(op_id: str, sse_id: str | None, event: dict) -> dict:
    return {
        "type": "EVENT",
        "op_id": op_id,
        "sse_id": sse_id,
        "event": event,
    }


def turn_end(
    op_id: str,
    outcome: str,
    request_state: str,
    remote_state: str,
    stream_complete: bool,
    dropped_records: int,
    error: dict | None,
) -> dict:
    return {
        "type": "TURN_END",
        "op_id": op_id,
        "outcome": outcome,
        "request_state": request_state,
        "remote_state": remote_state,
        "stream_complete": stream_complete,
        "dropped_records": dropped_records,
        "error": error,
    }


def op_result(op_id: str, op: str, result: dict) -> dict:
    return {
        "type": "OP_RESULT",
        "op_id": op_id,
        "op": op,
        "ok": True,
        "result": result,
    }


def cli_error(op_id: str | None, op: str, code: str, message: str, **extra: Any) -> dict:
    return {
        "type": "CLI_ERROR",
        "op_id": op_id,
        "op": op,
        "code": code,
        "message": message,
        **extra,
    }


def fatal(code: str, message: str, **extra: Any) -> dict:
    return {
        "type": "FATAL",
        "op_id": None,
        "code": code,
        "message": message,
        **extra,
    }


def cli_exit(reason: str, exit_code: int, session_id: str | None) -> dict:
    return {
        "type": "CLI_EXIT",
        "op_id": None,
        "reason": reason,
        "exit_code": exit_code,
        "session_id": session_id,
    }


# --------------------------------------------------------------------------
# Caps
# --------------------------------------------------------------------------


def cap_messages(messages: list[dict]) -> tuple[list[dict], bool]:
    """Keep the last `history_messages` items, cutting oversized `content`.

    Returns `(items, truncated)` where `truncated` is True whenever older
    messages were dropped. Any kept item whose `content` exceeds
    `message_content_bytes` (measured in UTF-8 bytes) is cut to that limit
    and gets `content_truncated: True`.
    """
    limit = LIMITS["history_messages"]
    truncated = len(messages) > limit
    kept = messages[-limit:] if truncated else list(messages)
    out: list[dict] = []
    content_limit = LIMITS["message_content_bytes"]
    for item in kept:
        content = item.get("content")
        if isinstance(content, str):
            encoded = content.encode("utf-8")
            if len(encoded) > content_limit:
                item = dict(item)
                item["content"] = encoded[:content_limit].decode("utf-8", errors="ignore")
                item["content_truncated"] = True
        out.append(item)
    return out, truncated


def cap_event(event: dict) -> tuple[dict, bool]:
    """Replace an oversized SSE payload with a small placeholder.

    Returns `(event, dropped)` unchanged when within `event_payload_bytes`;
    otherwise `dropped` is True and the returned dict is the placeholder
    `{"type": ..., "truncated": True, "bytes": n}`.
    """
    encoded = json.dumps(event, ensure_ascii=False).encode("utf-8")
    n = len(encoded)
    if n <= LIMITS["event_payload_bytes"]:
        return event, False
    return {"type": event.get("type"), "truncated": True, "bytes": n}, True


# --------------------------------------------------------------------------
# Turn-end classification
# --------------------------------------------------------------------------


def classify_turn_end(
    *,
    terminal: dict | None,
    admitted: bool,
    http_error: tuple[int, Any] | None,
    transport_error: Exception | None,
    closing: bool,
) -> tuple[str, str, str, dict | None]:
    """Classify how a `send` turn ended into `(outcome, request_state, remote_state, error)`.

    Precedence: local shutdown (`closing`) first, then an HTTP error
    response, then a transport failure, then a missing terminal SSE event
    (`truncated`), then the terminal event itself (`RUN_FINISHED` /
    `RUN_ERROR`).
    """
    if closing:
        return "cancelled_locally", ("admitted" if admitted else "unknown"), "unknown", None
    if http_error is not None:
        status, body = http_error
        err_body = body if isinstance(body, (dict, list)) else {"text": str(body)[:4096]}
        err = {"status": status, "body": err_body}
        if status == 409 or 400 <= status < 500:
            return "http_error", "rejected", "not_started", err
        return "http_error", "unknown", "unknown", err
    if transport_error is not None:
        transport_err: dict[str, Any] = {
            "message": getattr(transport_error, "user_message", str(transport_error)),
            "hint": getattr(transport_error, "hint", None),
        }
        return "transport_error", ("admitted" if admitted else "unknown"), "unknown", transport_err
    if terminal is None:
        return (
            "truncated",
            "admitted",
            "unknown",
            {"message": "the event stream ended without RUN_FINISHED or RUN_ERROR"},
        )
    if terminal.get("type") == "RUN_FINISHED":
        return "finished", "admitted", "stopped", None
    return (
        "run_error",
        "admitted",
        "unknown",
        {"message": terminal.get("message") or "run error", "code": terminal.get("code")},
    )


def serialize(record: dict) -> bytes:
    """Encode one stdout record as a single `\\n`-terminated JSON line."""
    return json.dumps(record, ensure_ascii=False, separators=(",", ":")).encode() + b"\n"
