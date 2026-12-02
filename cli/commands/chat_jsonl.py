"""`agnes chat --jsonl` — machine-readable session protocol.

Implements the stdin/stdout JSON-lines protocol described in
`docs/superpowers/specs/2026-09-14-cli-chat-jsonl-session-protocol-design.md`:
constants (limits, capabilities, deadlines), stdout record builders, stdin
command parsing/validation, size-capping of history and SSE payloads,
`TURN_END` outcome classification, the `Coordinator` state machine that
drives one session's lifecycle (`send`/`cancel`/`history`/`upload`/
`delete`/`exit`), the `run_turn` worker body that streams a turn's SSE
events into it, the control/pool worker threads, the shutdown coordinator,
and the `run_jsonl` entry point.

Caveat inherited from the spec: this mode cannot prove that a session has
no running execution — `cancel`/`delete` outcomes that depend on the
server's state after a dropped connection are reported as `unknown`/`null`
rather than guessed.

Startup-phase command queuing (spec: commands are accepted right after
`HELLO`, before `SESSION`) is handled by starting the stdin reader thread
before the session calls: early commands buffer in its bounded queue and
run in order once `SESSION` is out, while a buffered `exit` or EOF aborts
startup at the checkpoints around those calls, as the spec requires.
"""

from __future__ import annotations

import contextlib
import json
import math
import os
import queue
import signal
import sys
import threading
import traceback
from collections.abc import Callable
from pathlib import Path
from typing import Any, BinaryIO, NamedTuple, Protocol
from urllib.parse import quote

from cli.client import AgnesTransportError, ApiSseError, RedirectHardStop, api_delete, api_get, api_post

PROTOCOL = 1
LIMITS = {
    "stdin_line_bytes": 1024 * 1024,
    "op_id_bytes": 128,
    "history_messages": 200,
    "message_content_bytes": 256 * 1024,
    "event_payload_bytes": 4 * 1024 * 1024,
}
CAPABILITIES = ["send", "cancel", "upload", "history", "delete", "exit", "approve", "answer", "artifacts"]
POOL_QUEUE_MAX = 8
POOL_SIZE = 2
# How many recent `op_id`s the duplicate check remembers. `op_id_bytes`
# bounds one id; this bounds how many are retained, so neither axis of
# `seen_op_ids` is client-controlled without limit.
OP_ID_WINDOW = 4096
# Upper bound the `artifacts` op accepts for its `limit`, mirroring the
# route's own cap (`app/api/agent_sessions.py::_ARTIFACT_PAGE_MAX`) so an
# out-of-range value is a parse-time `invalid_field` here rather than a 422
# from the server.
ARTIFACTS_LIMIT_MAX = 200
# `_call_with_deadline` statuses.
CALL_OK = "ok"
CALL_DEADLINE = "deadline"
CALL_REFUSED = "refused"
# How many abandoned calls may still be unwinding before a new one is
# refused outright, and how long an expired call gets to unwind after its
# request was cancelled before it counts as abandoned.
MAX_ABANDONED_CALLS = 8
ABANDON_GRACE_S = 0.25
# Bounded hand-off between the stdin reader thread and `_main_loop`: once
# this many unprocessed lines are queued the reader stops reading, so an
# over-eager client backs up in the OS pipe (where the kernel bounds it)
# instead of in this process's heap.
STDIN_QUEUE_MAX = 64
UPLOAD_QUEUE_MAX = POOL_QUEUE_MAX  # upload gets its own dedicated single-thread lane, same backpressure
# `approve`/`answer`/`artifacts` get their own bounded, single-flight lane
# (task-9 review round 1, Finding 1) so a burst of them can never delay a
# `cancel`/`delete` dispatch on the control lane. Bounded rather than
# unbounded like the control lane: past this depth the op is refused
# outright with `CLI_ERROR reason="busy"` instead of queued, since a human
# looking at an approval/question card needs a prompt answer, not a
# silently growing backlog.
ANSWER_QUEUE_MAX = 4

# The server-side decision vocabulary an `approve` op may carry, mirrored
# from `app/chat/manager.py::APPROVAL_DECISIONS` (also
# `app/chat/runner.py::APPROVAL_DECISIONS`) — the CLI cannot import those
# modules, so this is a deliberate, named, test-pinned copy rather than an
# inline literal.
APPROVAL_DECISIONS = ("allow", "allow_session", "deny")

# reason -> exit code for a signal-triggered shutdown; the single source of
# truth so `_install_signal_handlers` and `_main_loop` never duplicate 130/143.
_SIGNAL_EXIT_CODES = {"sigint": 130, "sigterm": 143}


def _env_float(name: str, default: float) -> float:
    """Read one `AGNES_CHAT_JSONL_*` deadline override, or the default.

    Only a finite, strictly positive value is accepted. `nan` and `inf`
    parse as floats, so the `ValueError` fallback alone let them through —
    and `Thread.join(nan)` raises while an infinite timeout overflows the
    platform clock conversion, which would surface to the client as
    `FATAL code=internal` instead of the operation's own result. A bad
    value is ignored exactly like an unparsable one: the documented
    default wins.
    """
    raw = os.environ.get(f"AGNES_CHAT_JSONL_{name}")
    if not raw:
        return default
    try:
        value = float(raw)
    except ValueError:
        return default
    if not math.isfinite(value) or value <= 0:
        return default
    return value


CANCEL_DEADLINE_S = _env_float("CANCEL_DEADLINE_S", 10.0)
DELETE_DEADLINE_S = _env_float("DELETE_DEADLINE_S", 60.0)
HISTORY_DEADLINE_S = _env_float("HISTORY_DEADLINE_S", 60.0)
UPLOAD_DEADLINE_S = _env_float("UPLOAD_DEADLINE_S", 600.0)
HARD_EXIT_S = _env_float("HARD_EXIT_S", 2.0)
STDIN_POLL_S = _env_float("STDIN_POLL_S", 0.25)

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


def stdin_line(raw: bytes) -> bytes:
    """The one normalisation of a raw stdin line before it is parsed.

    The reader queues each line with its terminator, and everything that
    parses a line must strip it the same way — otherwise the same bytes
    mean different things depending on who looked: the startup peek used
    to parse the terminator too, so a command padded to exactly
    `stdin_line_bytes` was `line_too_long` there and a valid command in
    the main loop, one byte apart. `_main_loop`, `_is_exit_line` and the
    reader's own length check all go through here so that cannot drift.

    Exactly **one** terminator comes off, and only a real one: `\r\n` or
    `\n`. A bare `\r` is not a line terminator in this protocol, and
    neither is a second `\r\n` — both are payload, and both count
    against `stdin_line_bytes`. (An `rstrip(b"\r\n")` would eat every
    trailing CR/LF byte, which let a payload of exactly the limit plus a
    bare `\r` measure as the limit and slip past `line_too_long`.)
    """
    if raw.endswith(b"\r\n"):
        return raw[:-2]
    if raw.endswith(b"\n"):
        return raw[:-1]
    return raw


class _OpIdMemory(Protocol):
    """What `parse_command` needs of a duplicate-`op_id` memory: `in`, `.add`.

    Satisfied by `_SeenOpIds` (the real, bounded one) and by a plain `set`,
    which is what the unit tests hand it.
    """

    def __contains__(self, op_id: object) -> bool: ...

    def add(self, op_id: str) -> None: ...


def parse_command(raw: bytes, seen_op_ids: _OpIdMemory) -> Command | Rejected:
    """Validate one stdin line into a `Command` or a `Rejected`.

    Precedence exactly: line length -> UTF-8 -> JSON object -> `op_id`
    present (non-empty str) -> within `op_id_bytes` -> unique -> `op`
    known -> required fields present, right type, non-empty. An `op_id` is
    consumed (added to `seen_op_ids`) the instant it passes the uniqueness
    check, whether or not the rest of the line goes on to validate.

    `seen_op_ids` is the caller's duplicate memory — `_SeenOpIds` in the
    real loop, a plain `set` in tests; only `in` and `.add` are used.
    """
    if len(raw) > LIMITS["stdin_line_bytes"]:
        return Rejected("line_too_long", None, None, "stdin line exceeds stdin_line_bytes")
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        return Rejected("invalid_utf8", None, None, "stdin line is not valid UTF-8")
    try:
        obj = json.loads(text)
    except (ValueError, RecursionError):
        # `RecursionError` (deeply nested arrays/objects, still under the
        # stdin_line_bytes cap) is not a `ValueError` — without this it
        # escapes parse_command entirely and reaches the caller as an
        # uncaught exception instead of a normal `not_json_object` rejection.
        obj = None
    if not isinstance(obj, dict):
        return Rejected("not_json_object", None, None, "stdin line is not a JSON object")
    op_id = obj.get("op_id")
    if not isinstance(op_id, str) or not op_id:
        return Rejected("missing_op_id", None, None, "op_id must be a non-empty string")
    if len(op_id.encode("utf-8")) > LIMITS["op_id_bytes"]:
        # Checked BEFORE the id is remembered: an `op_id` is a correlation
        # handle, and without its own cap a client could push nearly a
        # whole `stdin_line_bytes` line into the duplicate-check memory on
        # every command. Uncorrelated (`op_id: null`) on purpose — an id
        # this side refuses is not one to echo back.
        return Rejected("op_id_too_long", None, None, f"op_id exceeds op_id_bytes ({LIMITS['op_id_bytes']})")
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
        interactive = obj.get("interactive", False)
        if not isinstance(interactive, bool):
            return Rejected("invalid_field", op_id, None, "interactive must be a boolean")
        fields["interactive"] = interactive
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
    elif op == "approve":
        rid = obj.get("request_id")
        if rid is None:
            return Rejected("missing_field", op_id, None, "approve requires request_id")
        if not isinstance(rid, str) or not rid:
            return Rejected("invalid_field", op_id, None, "request_id must be a non-empty string")
        decision = obj.get("decision")
        if decision is None:
            return Rejected("missing_field", op_id, None, "approve requires decision")
        if decision not in APPROVAL_DECISIONS:
            return Rejected("invalid_field", op_id, None, f"decision must be one of {APPROVAL_DECISIONS}")
        fields.update(request_id=rid, decision=decision)
    elif op == "answer":
        rid = obj.get("request_id")
        if rid is None:
            return Rejected("missing_field", op_id, None, "answer requires request_id")
        if not isinstance(rid, str) or not rid:
            return Rejected("invalid_field", op_id, None, "request_id must be a non-empty string")
        answers = obj.get("answers")
        dismissed = obj.get("dismissed")
        if answers is None and dismissed is None:
            return Rejected("missing_field", op_id, None, "answer requires answers or dismissed")
        # Type-checked ahead of the arity check below, so a wrong-typed value
        # (e.g. `dismissed: "yes"`) is reported as the type error it is,
        # rather than silently reinterpreted as "not dismissed" (review
        # round-1 Finding 5) or folded into the generic arity message.
        if answers is not None and not isinstance(answers, dict):
            return Rejected("invalid_field", op_id, None, "answers must be an object")
        if dismissed is not None and not isinstance(dismissed, bool):
            return Rejected("invalid_field", op_id, None, "dismissed must be a boolean")
        has_answers = bool(answers)
        wants_dismiss = dismissed is True
        # Exactly one, mirroring the route's own `400 invalid_answer`: both is
        # a contradiction, neither is an empty command.
        if has_answers == wants_dismiss:
            return Rejected("invalid_field", op_id, None, "answer takes exactly one of answers or dismissed")
        fields.update(request_id=rid, answers=answers if has_answers else None, dismissed=wants_dismiss)
    elif op == "artifacts":
        # Both optional: omitting them asks for the server's own first page
        # at its own default size, which is what every client did before the
        # listing was paged. Validated here rather than forwarded blindly, so
        # a typo is a parse-time `invalid_field` instead of a 422 from the
        # route (the same treatment every other op's fields get).
        cursor = obj.get("cursor")
        if cursor is not None and (not isinstance(cursor, str) or not cursor):
            return Rejected("invalid_field", op_id, None, "cursor must be a non-empty string")
        limit = obj.get("limit")
        if limit is not None:
            # `bool` is an `int` in Python — reject it explicitly, or
            # `limit: true` would silently mean `limit: 1`.
            if not isinstance(limit, int) or isinstance(limit, bool):
                return Rejected("invalid_field", op_id, None, "limit must be an integer")
            if not 1 <= limit <= ARTIFACTS_LIMIT_MAX:
                return Rejected("invalid_field", op_id, None, f"limit must be between 1 and {ARTIFACTS_LIMIT_MAX}")
        fields.update(cursor=cursor, limit=limit)
    elif op == "history":
        before = obj.get("before")
        if before is not None and (not isinstance(before, str) or not before):
            return Rejected("invalid_field", op_id, None, "before must be a non-empty string")
        limit = obj.get("limit")
        if limit is not None:
            if not isinstance(limit, int) or isinstance(limit, bool):
                return Rejected("invalid_field", op_id, None, "limit must be an integer")
            if not 1 <= limit <= LIMITS["history_messages"]:
                return Rejected(
                    "invalid_field", op_id, None, f"limit must be between 1 and {LIMITS['history_messages']}"
                )
        fields.update(before=before, limit=limit)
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
    watermark: dict | None = None,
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
        **(watermark or {}),
    }


def history_watermark(body: dict) -> dict:
    out: dict[str, Any] = {}
    seq = body.get("agent_post_seq")
    if isinstance(seq, int) and not isinstance(seq, bool):
        out["agent_post_seq"] = seq
    cursor = body.get("next_cursor")
    if isinstance(cursor, str) and cursor:
        out["before"] = cursor
    return out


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


def cli_error(op_id: str | None, op: str | None, code: str, message: str, **extra: Any) -> dict:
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
        if 400 <= status < 500:  # 409 (turn_in_flight) falls in this range too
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


def _response_body(resp: Any) -> Any:
    """Best-effort JSON body of an httpx-like response, for an error record."""
    try:
        return resp.json()
    except ValueError:
        return resp.text


# --------------------------------------------------------------------------
# Runtime: Output, Coordinator, the turn worker
# --------------------------------------------------------------------------


def _hard_exit(code: int) -> None:
    """Module-level so tests can monkeypatch it; the real process's exit.

    Flushes stdout/stderr best-effort — a broken pipe here is irrelevant,
    the process is exiting anyway — then calls `os._exit`, which skips
    `atexit`/`finally` machinery entirely. Nothing in this process needs
    that: httpx connections close via the OS, and there is no log file to
    flush.
    """
    try:
        sys.stdout.flush()
        sys.stderr.flush()
    finally:
        os._exit(code)


# Captured once, at import time, before any test can monkeypatch the module
# attribute `_hard_exit`. `Coordinator.shutdown` compares `self.hard_exit`
# against *this* frozen reference (never the live `_hard_exit` global) to
# decide whether to arm the real `os._exit` timer — comparing against the
# live global would make `monkeypatch.setattr(j, "_hard_exit", recorder)`
# followed by `Coordinator(hard_exit=_hard_exit, ...)` (which resolves the
# now-patched global) arm a real 2-second timer inside the test process,
# since `self.hard_exit is _hard_exit` would then hold for the recorder too.
_REAL_HARD_EXIT = _hard_exit


def _arm_hard_deadline(code: int) -> None:
    """Arm a daemon timer that force-exits after `HARD_EXIT_S` regardless.

    Guarantees the process cannot hang forever behind a full stdout pipe
    or a coordinator stuck waiting on its own lock.
    """
    timer = threading.Timer(HARD_EXIT_S, os._exit, [code])
    timer.daemon = True
    timer.start()


def _close_quietly(client: Any) -> None:
    """Close an httpx client, swallowing whatever a mid-request close raises."""
    if client is None:
        return
    with contextlib.suppress(BaseException):  # best-effort: the call is already abandoned
        client.close()


class _RequestCancel:
    """Handle that lets an expired deadline actually stop its request.

    `adopt` is handed to `api_*` as `on_client`, so this object holds the
    call's own (per-call) httpx client; `cancel` closes it, which makes the
    blocked request raise and the worker thread unwind instead of sitting
    on a socket — and, for `upload`, instead of holding the open file
    until the server finally answers. `adopt` after `cancel` (the request
    started in the same instant the deadline fired) closes immediately, so
    no client can slip through unclosed.
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._client: Any = None
        self._cancelled = False

    def adopt(self, client: Any) -> None:
        with self._lock:
            if not self._cancelled:
                self._client = client
                return
        _close_quietly(client)

    def cancel(self) -> None:
        with self._lock:
            self._cancelled = True
            client, self._client = self._client, None
        _close_quietly(client)


class _AbandonedCalls:
    """Process-wide cap on calls whose thread outlived even its cancellation.

    Cancellation makes an expired call unwind in practice, but nothing can
    guarantee it: a thread blocked somewhere a close does not reach would
    otherwise accumulate one thread (and its socket) per command. Threads
    are registered here when they survive the post-cancel grace period and
    capacity is released when they actually exit — checked lazily on the
    next call, which is the only moment it matters.
    """

    def __init__(self, maximum: int) -> None:
        self._lock = threading.Lock()
        self._threads: list[threading.Thread] = []
        self._max = maximum

    def register(self, worker: threading.Thread) -> None:
        with self._lock:
            self._threads.append(worker)

    def at_capacity(self) -> bool:
        with self._lock:
            self._threads = [t for t in self._threads if t.is_alive()]
            return len(self._threads) >= self._max

    def live(self) -> int:
        with self._lock:
            self._threads = [t for t in self._threads if t.is_alive()]
            return len(self._threads)


_ABANDONED_CALLS = _AbandonedCalls(MAX_ABANDONED_CALLS)


def _call_with_deadline(
    fn: Callable[[], Any], deadline_s: float, *, cancel: Callable[[], None] | None = None
) -> tuple[str, Any, BaseException | None]:
    """Run `fn` on a throwaway daemon thread under a wall-clock deadline.

    Returns `(status, value, exc)` where `status` is `CALL_OK` (the call
    finished — `exc` carries whatever it raised), `CALL_DEADLINE` (the
    deadline won; `cancel` was invoked to unwind the request and the late
    result, if any, is discarded) or `CALL_REFUSED` (too many earlier
    abandoned calls are still unwinding; nothing was dispatched at all).

    Needed because httpx's `timeout=` is a per-operation inactivity limit —
    connect, read, write, pool each get their own budget and every byte of
    progress resets it — so a slow-but-progressing request can outlive any
    scalar timeout indefinitely. The lane's published deadline is a wall
    clock from dispatch, which is what this measures.
    """
    if _ABANDONED_CALLS.at_capacity():
        return CALL_REFUSED, None, None
    box: dict[str, Any] = {}

    def body() -> None:
        try:
            box["value"] = fn()
        except BaseException as exc:  # noqa: BLE001 - handed back to the caller verbatim
            box["exc"] = exc

    worker = threading.Thread(target=body, daemon=True, name="agnes-chat-deadline-call")
    worker.start()
    worker.join(deadline_s)
    if not worker.is_alive():
        return CALL_OK, box.get("value"), box.get("exc")
    if cancel is not None:
        cancel()
        worker.join(ABANDON_GRACE_S)  # the cancelled request normally unwinds well inside this
    if worker.is_alive():
        _ABANDONED_CALLS.register(worker)
    return CALL_DEADLINE, None, None


class Output:
    """Serializes and writes one record at a time to the process's stdout.

    Injected into `Coordinator` so tests can substitute an `io.BytesIO`.
    `write` flushes after every record — this protocol has no framing
    beyond the trailing newline, so a reader blocked on a line needs each
    record delivered promptly rather than batched behind stdio buffering.
    A `BrokenPipeError` (reader went away) propagates to the caller —
    `Coordinator.shutdown`'s `_safe_write` is the one place that catches
    it; everywhere else it is left to reach `fatal_from_worker`.
    """

    def __init__(self, stream: BinaryIO) -> None:
        self._stream = stream

    def write(self, record: dict) -> None:
        self._stream.write(serialize(record))
        self._stream.flush()


class _SignalState:
    """The one thing a signal handler is allowed to touch: a plain attribute.

    Shared between `_install_signal_handlers` (which must never take a lock
    or write to stdout from inside the handler) and everything that needs
    to observe a signal — `run_jsonl`'s pre-`Coordinator` startup checks,
    and, once a `Coordinator` exists, its `signal_reason` property (a thin
    wrapper over this same object, so both sides always see one value).
    Installed before `HELLO` and before any network call, so a signal
    delivered during the open/resume-session round trips — before
    any `Coordinator` exists to catch it any other way — is still caught.
    """

    def __init__(self) -> None:
        self.reason: str | None = None
        # Set by `run_jsonl` for the duration of the startup phase only:
        # while a session call blocks the main thread, a signal's deadline
        # timer calls this instead of `os._exit`, so the abort still gets
        # its `CLI_EXIT`. `None` again once a `Coordinator` owns shutdown.
        self.startup_exit: Callable[[str, int], None] | None = None


def _fatal_for_exception(exc: BaseException) -> tuple[str, int, str]:
    """Map an uncaught exception to its `FATAL` code, exit code and message.

    `SystemExit` code 2 is the client's version-floor hard stop;
    `RedirectHardStop` is a redirect the CLI refuses to follow — both
    preserve their exit code 2. `BrokenPipeError` means the reader went
    away (exit 1). Anything else is `internal` (exit 1), with its traceback
    logged to stderr since this is the last-resort net and an operator
    needs to be able to diagnose it after the fact.

    Shared by `Coordinator.fatal_from_worker` and the startup-phase
    `_startup_fatal`, so the same hard stop is framed identically whether
    it is raised during session open/resume or in the middle of a turn.
    """
    if isinstance(exc, SystemExit) and exc.code == 2:
        return "version_floor", 2, "the server enforced a hard version floor for this CLI version"
    if isinstance(exc, RedirectHardStop):
        return "redirect_hard_stop", 2, getattr(exc, "user_message", None) or str(exc) or "a redirect was refused"
    if isinstance(exc, BrokenPipeError):
        return "broken_pipe", 1, "the stdout pipe was closed by the reader"
    traceback.print_exception(type(exc), exc, exc.__traceback__, file=sys.stderr)
    return "internal", 1, f"{type(exc).__name__}: {exc}"


class Coordinator:
    """Owns one session's `send`/`cancel`/pool/delete lifecycle and stdout.

    `lock` is both the state lock and the stdout lock: every state mutation
    and every stdout write happens while holding it, and no network call is
    ever made while holding it (`_dispatch_cancel` drops the lock before
    calling `api_post` and re-takes it only to validate/write the result;
    same for the pool jobs and `_run_delete`). This makes a `send` read
    right after a `TURN_END` write consistent, and keeps stdout free of
    write games between two op handlers running on different threads.

    `phase` is one of `"idle"`, `"turn:starting"`, `"turn:running"`,
    `"deleting"`, `"closing"`. `generation` counts admitted turns (bumped
    only by `_op_send`) — it exists mainly for observability; the actual
    staleness check a deferred cancel dispatch performs is
    `_resolve_cancel_target`, which re-derives whether its target is still
    the running turn, the still-starting turn, or the session's uncertain
    turn at the moment it is about to call the server (see `_dispatch_cancel`).

    `pending_cancel` is a single-slot dict (`op_id` — the *cancel* command's
    own op_id, `target_op_id` — the turn op_id it targets, `dispatched`,
    `sent`, `resolved`) because only one turn (or one uncertain turn)
    can ever be cancellable at a time. `dispatched=False` means the cancel is
    "latched": issued while the turn was still `turn:starting`, so there is
    no admitted request to cancel yet; `turn_headers` promotes it to
    dispatched once the turn is admitted, and `turn_done` resolves it
    locally (never touching the network) if the turn concludes first.

    `outstanding` maps op_id -> op name for every queued/running `history`/
    `upload`/`approve`/`answer`/`artifacts` job — any op run off the main
    thread through one of the lanes below — so `shutdown` can claim
    terminal-record ownership of each one. `pool_runner` (history),
    `upload_runner` (upload's own lane — defaults to `pool_runner` when not
    given, which is what every test that only injects `pool_runner` gets),
    `answer_runner` (`approve`/`answer`/`artifacts`'s own bounded,
    single-flight lane — split from the control lane in task-9 review round
    1, Finding 1, so a burst of them can never delay a `cancel`/`delete`
    dispatch), `control_runner` (`cancel`/`delete` only) and `hard_exit` are
    injected so tests can substitute recorders for the real thread pools and
    `os._exit`; a `None` runner refuses every op that would use it.
    """

    def __init__(
        self,
        *,
        output: Output,
        session_id: str,
        turn_runner: Callable[[Coordinator, str, str], None],
        control_runner: Callable[[Callable[[], None]], None],
        archived: bool = False,
        pool_runner: Callable[[Callable[[], None]], bool] | None = None,
        upload_runner: Callable[[Callable[[], None]], bool] | None = None,
        answer_runner: Callable[[Callable[[], None]], bool] | None = None,
        hard_exit: Callable[[int], None] = _hard_exit,
        cli_version: str = "unknown",
        signal_state: _SignalState | None = None,
    ) -> None:
        self.output = output
        self.session_id = session_id
        self.turn_runner = turn_runner
        self.control_runner = control_runner
        self.archived = archived
        self.pool_runner = pool_runner
        self.upload_runner = upload_runner if upload_runner is not None else pool_runner
        self.answer_runner = answer_runner
        self.hard_exit = hard_exit
        self.cli_version = cli_version
        # Own a private `_SignalState` by default so a `Coordinator` built
        # without one (every existing test) still supports plain
        # `coord.signal_reason = "..."` assignment via the property below.
        # `run_jsonl` passes the *same* state object it installed the
        # signal handlers against before this `Coordinator` even existed.
        self._signal_state = signal_state if signal_state is not None else _SignalState()
        self.lock = threading.Lock()
        self.phase = "idle"
        self.generation = 0
        self.current_op_id: str | None = None
        self.current_interactive = False
        self.turn_admitted = False  # headers seen for the current turn
        # SSE records the current turn dropped (malformed, or replaced
        # because they exceeded `event_payload_bytes`). Lives here, not
        # only in the worker's local, so a shutdown that claims the turn
        # first still reports what the client already missed.
        self.turn_dropped = 0
        self.uncertain_op_id: str | None = None
        self.finished_ops: dict[str, str] = {}  # op_id -> remote_state of past sends
        self.pending_cancel: dict[str, Any] | None = None
        self.consumed: set[str] = set()
        self.outstanding: dict[str, str] = {}  # op_id -> op name, queued/running pool work
        self.pipe_broken = False
        self.exited = False

    @property
    def signal_reason(self) -> str | None:
        """The reason a signal handler recorded, if any (`"sigint"`/`"sigterm"`).

        A property over `self._signal_state.reason` rather than a plain
        attribute, so a `Coordinator` and the pre-`Coordinator` startup
        code in `run_jsonl` that shares its `_SignalState` always observe
        the same value regardless of which one a signal handler's write
        landed before.
        """
        return self._signal_state.reason

    @signal_reason.setter
    def signal_reason(self, value: str | None) -> None:
        self._signal_state.reason = value

    # ---- output ---------------------------------------------------------

    def emit_locked(self, record: dict) -> None:
        """Write `record`, unless already `exited`, or it's an `EVENT` arriving while `closing`.

        The `exited` guard is what makes "nothing after `CLI_EXIT`" hold
        even for a caller that reached this method through a race (its own
        lock acquisition happened to land after `shutdown` had already
        finished and released the lock) rather than through `handle`'s own
        `exited` check.
        """
        if self.exited:
            return
        if self.phase == "closing" and record["type"] == "EVENT":
            return
        self.output.write(record)

    def emit(self, record: dict) -> None:
        with self.lock:
            self.emit_locked(record)

    def _safe_write(self, record: dict) -> None:
        """Write one `shutdown` record, swallowing a broken stdout pipe.

        Once the pipe is known broken, every further shutdown write
        (`CLI_EXIT` included) is silently skipped — the spec's "on EPIPE
        nothing further is written to stdout".
        """
        if self.pipe_broken:
            return
        try:
            self.output.write(record)
        except BrokenPipeError:
            self.pipe_broken = True

    # ---- commands ---------------------------------------------------------

    def handle(self, cmd: Command) -> None:
        if self.exited:
            return
        getattr(self, f"_op_{cmd.op}")(cmd)

    def _op_send(self, cmd: Command) -> None:
        with self.lock:
            if self.phase in ("turn:starting", "turn:running"):
                return self.emit_locked(cli_error(cmd.op_id, "send", "turn_in_flight", "a turn is already running"))
            if self.phase == "deleting":
                return self.emit_locked(cli_error(cmd.op_id, "send", "session_deleting", "session is being deleted"))
            if self.phase == "closing":
                return self.emit_locked(
                    cli_error(cmd.op_id, "send", "bad_request", "the session is shutting down", reason="closing")
                )
            if self.archived:
                return self.emit_locked(
                    cli_error(cmd.op_id, "send", "session_archived", "session is archived (read-only)")
                )
            # A pending, unresolved cancel is checked ahead of `session_uncertain`:
            # when both are true (the cancel targets the same turn that just went
            # uncertain), "a cancel for this is already in flight" is the more
            # actionable message — `session_uncertain` would tell the caller to
            # cancel it themselves when that is already underway.
            if self.pending_cancel is not None and not self.pending_cancel["resolved"]:
                return self.emit_locked(
                    cli_error(cmd.op_id, "send", "cancel_pending", "a cancel is still being delivered")
                )
            if self.uncertain_op_id is not None:
                return self.emit_locked(
                    cli_error(
                        cmd.op_id,
                        "send",
                        "session_uncertain",
                        "the previous request may still be running on the server; cancel it or start a new session",
                        uncertain_op_id=self.uncertain_op_id,
                    )
                )
            self.phase = "turn:starting"
            self.generation += 1
            self.current_op_id = cmd.op_id
            # Read by `run_turn` off the coordinator rather than passed as a
            # fourth `turn_runner` argument: the injected fakes every existing
            # test uses take exactly `(coord, op_id, text)`, and widening that
            # signature would break them for no gain. `.get(..., False)`
            # rather than a bare index: unit tests construct `Command`
            # objects directly (bypassing `parse_command`, which always sets
            # this key), and this mirrors `parse_command`'s own default.
            self.current_interactive = cmd.fields.get("interactive", False)
            self.turn_admitted = False
            self.turn_dropped = 0
        threading.Thread(
            target=self.turn_runner,
            args=(self, cmd.op_id, cmd.fields["input"]),
            daemon=True,
            name="agnes-chat-turn",
        ).start()

    def _resolve_cancel_target(self, target_op_id: str) -> str:
        """Classify what `target_op_id` currently is, for cancel purposes.

        Must be called with `self.lock` held. Returns `"running"` (the
        current turn, already admitted), `"starting"` (the current turn,
        not yet admitted — latch only), `"uncertain"` (not the current turn,
        but the session's dangling uncertain turn), or `"stale"` (anything
        else: unknown, already finished, or already rejected).
        """
        if target_op_id == self.current_op_id:
            if self.phase == "turn:running":
                return "running"
            if self.phase == "turn:starting":
                return "starting"
        if self.uncertain_op_id is not None and target_op_id == self.uncertain_op_id:
            return "uncertain"
        return "stale"

    def _op_cancel(self, cmd: Command) -> None:
        target = cmd.fields["target_op_id"]
        with self.lock:
            if self.pending_cancel is not None and not self.pending_cancel["resolved"]:
                return self.emit_locked(cli_error(cmd.op_id, "cancel", "cancel_pending", "a cancel is already pending"))
            kind = self._resolve_cancel_target(target)
            if kind == "stale":
                return self.stale_cancel_locked(cmd.op_id)
            self.pending_cancel = {
                "op_id": cmd.op_id,
                "target_op_id": target,
                # `dispatched`: handed to the control worker (or still
                # latched, waiting for the turn's headers). `sent`: the
                # POST is actually going out — only `_dispatch_cancel`,
                # immediately before the call, may set that one. Shutdown
                # publishes `sent` as `request_sent`, so a cancel that is
                # merely queued behind another control job never claims
                # the server heard about it.
                "dispatched": kind != "starting",
                "sent": False,
                "resolved": False,
            }
            if kind == "starting":
                return  # latched: dispatched by turn_headers, or resolved by turn_done
            control_runner = self.control_runner
        control_runner(self._dispatch_cancel)

    def _dispatch_cancel(self) -> None:
        """Deliver the current pending cancel's `POST .../cancel`.

        Runs on the control worker (`control_runner`). Re-validates under
        the lock that the pending cancel is still actionable — the target
        turn may have finished (or gone uncertain, or stayed uncertain)
        between scheduling and now — before ever touching the network, and
        again re-takes the lock only to record the outcome. No network call
        happens while `self.lock` is held.
        """
        with self.lock:
            pc = self.pending_cancel
            if pc is None or pc["resolved"]:
                return
            kind = self._resolve_cancel_target(pc["target_op_id"])
            if kind == "stale":
                self.stale_cancel_locked(pc["op_id"])
                return
            target = pc["target_op_id"]
            pc["sent"] = True  # the POST below is next; nothing between here and it can block
        deadline = CANCEL_DEADLINE_S
        canceller = _RequestCancel()
        status, _resp, failure = _call_with_deadline(
            lambda: api_post(f"/api/v1/sessions/{self.session_id}/cancel", timeout=deadline, on_client=canceller.adopt),
            deadline,
            cancel=canceller.cancel,
        )
        if status == CALL_REFUSED:
            with self.lock:
                if self.pending_cancel is pc and not pc["resolved"]:
                    pc["resolved"] = True
                    self.emit_locked(
                        cli_error(
                            pc["op_id"],
                            "cancel",
                            "transport_error",
                            "too many abandoned requests are still unwinding; nothing was sent",
                            reason="abandoned_backlog",
                        )
                    )
            return
        if status == CALL_DEADLINE:
            # The published deadline is a wall clock from dispatch; httpx's
            # scalar timeout is only a per-operation inactivity budget, so a
            # response that keeps trickling would otherwise hold this slot
            # (and, through `cancel_pending`, every later `send`) forever.
            with self.lock:
                if self.pending_cancel is pc and not pc["resolved"]:
                    pc["resolved"] = True
                    self.emit_locked(
                        cli_error(
                            pc["op_id"],
                            "cancel",
                            "transport_error",
                            f"cancel exceeded its {deadline:.0f}s deadline",
                            reason="deadline",
                            side_effects="possible",
                        )
                    )
            return
        if isinstance(failure, AgnesTransportError):
            with self.lock:
                if self.pending_cancel is pc and not pc["resolved"]:
                    pc["resolved"] = True
                    self.emit_locked(
                        cli_error(
                            pc["op_id"], "cancel", "transport_error", getattr(failure, "user_message", str(failure))
                        )
                    )
            return
        if failure is not None:
            # `api_post` only translates `httpx.HTTPError` into
            # `AgnesTransportError` — anything else (notably
            # `RedirectHardStop`, a deliberate `BaseException`, raised by
            # the shared client's response hook) must still resolve this
            # slot before propagating, or every later `send`/`cancel`
            # is refused `cancel_pending` forever with no terminal record
            # ever written for this cancel op. `transport_error` (not the
            # non-vocabulary `internal_error`) with `reason="internal"`
            # keeps the code in the spec's closed vocabulary; the caller
            # (the real `_ControlWorker`) turns the re-raise into `FATAL`.
            with self.lock:
                if self.pending_cancel is pc and not pc["resolved"]:
                    pc["resolved"] = True
                    self.emit_locked(
                        cli_error(pc["op_id"], "cancel", "transport_error", str(failure), reason="internal")
                    )
            raise failure
        with self.lock:
            if self.pending_cancel is pc and not pc["resolved"]:
                # Re-check against the *current* uncertain_op_id (not the
                # pre-call `kind`) — the target may have raced from
                # "running" to uncertain while the POST was in flight, and
                # clearing on a match is correct either way.
                if self.uncertain_op_id == target:
                    self.uncertain_op_id = None
                self.resolve_cancel_locked(True, None)

    def resolve_cancel_locked(self, request_sent: bool, applied: bool | None) -> None:
        """Write the pending cancel's `OP_RESULT` once, then mark it resolved."""
        pc = self.pending_cancel
        if pc is None or pc["resolved"]:
            return
        pc["resolved"] = True
        self.emit_locked(op_result(pc["op_id"], "cancel", {"request_sent": request_sent, "applied": applied}))

    def stale_cancel_locked(self, op_id: str) -> None:
        """Write `CLI_ERROR stale_target` for `op_id`'s cancel, once.

        Resolves `pending_cancel` too when it happens to be the one this
        `op_id` scheduled (a deferred dispatch discovering its own target
        went stale before it got to run).
        """
        if self.pending_cancel is not None and self.pending_cancel["op_id"] == op_id:
            self.pending_cancel["resolved"] = True
        self.emit_locked(
            cli_error(op_id, "cancel", "stale_target", "target_op_id does not refer to a cancellable turn")
        )

    # ---- history / upload: the worker pool + upload's own lane -----------

    def _op_history(self, cmd: Command) -> None:
        before, limit = cmd.fields.get("before"), cmd.fields.get("limit")
        self._submit_pool_op(
            cmd.op_id, "history", lambda: self._run_history(cmd.op_id, before=before, limit=limit), self.pool_runner
        )

    def _op_upload(self, cmd: Command) -> None:
        op_id = cmd.op_id
        path, kind, as_table = cmd.fields["path"], cmd.fields["kind"], cmd.fields["as_table"]
        self._submit_pool_op(op_id, "upload", lambda: self._run_upload(op_id, path, kind, as_table), self.upload_runner)

    def _submit_answer_op(self, op_id: str, op: str, job: Callable[[], None]) -> None:
        """Enqueue one `approve`/`answer`/`artifacts` job on their own bounded, single-flight lane.

        Split out from the shared control lane (task-9 review round 1,
        Finding 1): `cancel`/`delete` must never wait behind a burst of these
        human-input-facing ops, so they get a dedicated single thread with a
        bounded queue (`ANSWER_QUEUE_MAX`) instead of the control lane's
        unbounded one. Past that bound the op is refused outright with
        `CLI_ERROR reason="busy"` rather than queued — same shape as
        `_submit_pool_op`'s `queue_full`, but a distinct, documented reason
        (`docs/cli-chat-jsonl.md`) since this lane's backpressure is
        deliberate depth-`ANSWER_QUEUE_MAX` semantics, not the pool's. Still
        goes through `outstanding` before dispatch, so `shutdown` can claim
        and terminal-record it exactly like every other queued op — the
        `closing` guard and the claim-before-dispatch ordering are the same
        as `_submit_pool_op`'s, and for the same reason.
        """
        with self.lock:
            if self.phase == "closing":
                return
            if self.answer_runner is None:
                # Distinct from the lane's own `reason="busy"` overflow below
                # (final review Minor 12): `busy` means "retry later, the
                # lane exists but is full" — a client that retried an
                # `unavailable` as `busy` would retry forever against a lane
                # that was never wired up. Only reachable with an injected
                # `None` runner (tests); a real process always constructs one.
                return self.emit_locked(
                    cli_error(
                        op_id,
                        op,
                        "bad_request",
                        "the approve/answer/artifacts lane is unavailable",
                        reason="unavailable",
                    )
                )
            self.outstanding[op_id] = op
            runner = self.answer_runner
        if runner(job):
            return
        with self.lock:
            self.outstanding.pop(op_id, None)
            if op_id not in self.consumed:
                self.emit_locked(
                    cli_error(op_id, op, "bad_request", "the approve/answer/artifacts queue is full", reason="busy")
                )

    def _op_approve(self, cmd: Command) -> None:
        op_id, rid, decision = cmd.op_id, cmd.fields["request_id"], cmd.fields["decision"]
        self._submit_answer_op(
            op_id,
            "approve",
            lambda: self._run_answer(op_id, "approve", f"approvals/{quote(rid, safe='')}", {"decision": decision}),
        )

    def _op_answer(self, cmd: Command) -> None:
        op_id, rid = cmd.op_id, cmd.fields["request_id"]
        payload = {"dismissed": True} if cmd.fields["dismissed"] else {"answers": cmd.fields["answers"]}
        self._submit_answer_op(
            op_id,
            "answer",
            lambda: self._run_answer(op_id, "answer", f"questions/{quote(rid, safe='')}", payload),
        )

    def _op_artifacts(self, cmd: Command) -> None:
        op_id = cmd.op_id
        cursor, limit = cmd.fields.get("cursor"), cmd.fields.get("limit")
        self._submit_answer_op(op_id, "artifacts", lambda: self._run_artifacts(op_id, cursor=cursor, limit=limit))

    def _run_answer(self, op_id: str, op: str, suffix: str, payload: dict) -> None:
        """Answer-lane worker body for `approve`/`answer`.

        `CANCEL_DEADLINE_S`, not `HISTORY_DEADLINE_S`: like a cancel this is a
        small control POST whose whole value is being timely — a card the user
        already answered on screen must not sit for a minute waiting on a
        stalled server. `suffix` is already percent-encoded by the caller;
        `request_id` arrives over the wire and is never interpolated raw into
        a URL.
        """
        deadline = CANCEL_DEADLINE_S
        canceller = _RequestCancel()
        status, resp, failure = _call_with_deadline(
            lambda: api_post(
                f"/api/v1/sessions/{self.session_id}/{suffix}",
                json=payload,
                timeout=deadline,
                on_client=canceller.adopt,
                headers={"X-Agnes-Client": "cli"},
            ),
            deadline,
            cancel=canceller.cancel,
        )
        if status == CALL_REFUSED:
            return self._finish_pool_op(
                op_id,
                cli_error(
                    op_id,
                    op,
                    "transport_error",
                    "too many abandoned requests are still unwinding; nothing was sent",
                    reason="abandoned_backlog",
                ),
            )
        if status == CALL_DEADLINE:
            # Wall clock from dispatch, not httpx's per-operation inactivity
            # budget — the same treatment `cancel`/`history`/`delete`/`upload`
            # get. This lane matters more than most: it is single-flight, so a
            # trickling POST holds the ONLY answer thread past the published
            # deadline and every card behind it is refused `busy` while the
            # user watches an answered card do nothing.
            return self._finish_pool_op(
                op_id,
                cli_error(
                    op_id,
                    op,
                    "transport_error",
                    f"{op} exceeded its {deadline:.0f}s deadline",
                    reason="deadline",
                    side_effects="possible",
                ),
            )
        if isinstance(failure, AgnesTransportError):
            # A real transport failure, NOT the deadline: it carries NO
            # `reason` at all, which is exactly how a client tells an
            # immediate network failure from an op abandoned after its full
            # budget. One vocabulary across every lane — `cancel`,
            # `history`, `delete` and `upload` answer the same way.
            # `side_effects` stays "possible": a POST can fail after the
            # server already accepted it.
            return self._finish_pool_op(
                op_id,
                cli_error(
                    op_id,
                    op,
                    "transport_error",
                    getattr(failure, "user_message", str(failure)),
                    side_effects="possible",
                ),
            )
        if failure is not None:
            raise failure  # the answer lane's own catch-all frames it as FATAL internal
        if resp.status_code != 202:
            return self._finish_pool_op(
                op_id,
                cli_error(
                    op_id,
                    op,
                    "http_error",
                    f"{op} request failed with status {resp.status_code}",
                    status=resp.status_code,
                    body=_response_body(resp),
                ),
            )
        body = _response_body(resp)
        if not isinstance(body, dict):
            return self._finish_pool_op(
                op_id,
                cli_error(
                    op_id, op, "http_error", f"{op} response was not a JSON object", status=resp.status_code, body=body
                ),
            )
        # A malformed 202 body (missing/mistyped `delivered`/`outcome`) is a
        # `CLI_ERROR reason="malformed_response"`, never a defaulted
        # re-projection (final review Important 6 / task-9 Minor 6 ruling):
        # silently turning an absent `delivered` into `False` or an absent
        # `outcome` into `None` would hand the client a fabricated, confident
        # answer about whether its card was actually delivered.
        if not isinstance(body.get("delivered"), bool) or not isinstance(body.get("outcome"), str):
            return self._finish_pool_op(
                op_id,
                cli_error(
                    op_id,
                    op,
                    "http_error",
                    f"{op} response body is missing or mistypes 'delivered'/'outcome'",
                    reason="malformed_response",
                    status=resp.status_code,
                    body=body,
                ),
            )
        # `reason` is present on the wire only when the route has one to give
        # (spec Decision 5, e.g. `outcome: "failed", reason: "unknown_request"`
        # for an id the destination no longer recognizes) — carried through
        # rather than dropped (task-9 review round 1, Finding 3), since it is
        # the client's only signal for "this card is gone, do not re-POST" vs.
        # "unconfirmed, may already be applied".
        result = {"delivered": body["delivered"], "outcome": body["outcome"]}
        if "reason" in body:
            result["reason"] = body["reason"]
        self._finish_pool_op(op_id, op_result(op_id, op, result))

    def _run_artifacts(self, op_id: str, *, cursor: str | None = None, limit: int | None = None) -> None:
        """Pool worker body for `artifacts`: `GET /sessions/{id}/artifacts`.

        The server envelope is returned VERBATIM (`data`, `has_more`,
        `next_cursor`) — this op is a pass-through, and re-shaping it here
        would be a second projection free to drift from the route's own.
        Artifacts are harvested by a detached task after `done`, so a client
        polls this after `TURN_END` with bounded backoff (1, 2, 4, 8 s, then
        stop; manual refresh always available) — discovery is eventual by
        construction, not something the CLI can make synchronous
        (spec Decision 10).

        `cursor` and `limit` are the route's own paging parameters, forwarded
        as query parameters. The listing is paged, so without a cursor this op
        could only ever return the first page and later artifacts were
        unreachable from this client (Devin review round 4): a client that
        sees `has_more: true` sends the envelope's `next_cursor` back as
        `cursor` on the next `artifacts` op.
        """
        deadline = HISTORY_DEADLINE_S
        canceller = _RequestCancel()
        params: dict[str, Any] = {}
        if cursor is not None:
            params["cursor"] = cursor
        if limit is not None:
            params["limit"] = limit
        status, resp, failure = _call_with_deadline(
            lambda: api_get(
                f"/api/v1/sessions/{self.session_id}/artifacts",
                timeout=deadline,
                on_client=canceller.adopt,
                params=params or None,
            ),
            deadline,
            cancel=canceller.cancel,
        )
        if status == CALL_REFUSED:
            return self._finish_pool_op(
                op_id,
                cli_error(
                    op_id,
                    "artifacts",
                    "transport_error",
                    "too many abandoned requests are still unwinding; nothing was sent",
                    reason="abandoned_backlog",
                ),
            )
        if status == CALL_DEADLINE:
            # Same wall-clock reasoning as `_run_answer` above: this shares
            # that single answer thread, so a trickling GET strands every
            # approve/answer queued behind it.
            return self._finish_pool_op(
                op_id,
                cli_error(
                    op_id,
                    "artifacts",
                    "transport_error",
                    f"artifacts exceeded its {deadline:.0f}s deadline",
                    reason="deadline",
                    side_effects="possible",
                ),
            )
        if isinstance(failure, AgnesTransportError):
            # No `reason` — see `_run_answer`'s note: this request failed
            # outright rather than outrunning its wall clock, and only the
            # deadline path may claim `deadline`.
            return self._finish_pool_op(
                op_id,
                cli_error(
                    op_id,
                    "artifacts",
                    "transport_error",
                    getattr(failure, "user_message", str(failure)),
                    side_effects="possible",
                ),
            )
        if failure is not None:
            raise failure  # the answer lane's own catch-all frames it as FATAL internal
        if resp.status_code != 200:
            return self._finish_pool_op(
                op_id,
                cli_error(
                    op_id,
                    "artifacts",
                    "http_error",
                    f"artifacts request failed with status {resp.status_code}",
                    status=resp.status_code,
                    body=_response_body(resp),
                ),
            )
        body = _response_body(resp)
        if not isinstance(body, dict):
            return self._finish_pool_op(
                op_id,
                cli_error(
                    op_id,
                    "artifacts",
                    "http_error",
                    "artifacts response was not a JSON object",
                    status=resp.status_code,
                    body=body,
                ),
            )
        # Malformed shape → `CLI_ERROR reason="malformed_response"`, never a
        # defaulted re-projection (final review Important 6 / task-9 Minor 6
        # ruling — the same treatment as `_run_answer` above). A missing
        # `data` silently turned into `[]`, or a non-bool `has_more` coerced
        # with `bool(...)`, would tell the client "the turn produced nothing
        # more" when the truth is "the server sent something this client
        # cannot parse".
        if (
            not isinstance(body.get("data"), list)
            or not isinstance(body.get("has_more"), bool)
            or not (body.get("next_cursor") is None or isinstance(body.get("next_cursor"), str))
        ):
            return self._finish_pool_op(
                op_id,
                cli_error(
                    op_id,
                    "artifacts",
                    "http_error",
                    "artifacts response body is missing or mistypes 'data'/'has_more'/'next_cursor'",
                    reason="malformed_response",
                    status=resp.status_code,
                    body=body,
                ),
            )
        # The server envelope is forwarded VERBATIM (spec Decision 10): no
        # re-shaping, so this op cannot drift from the route's own shape.
        self._finish_pool_op(op_id, op_result(op_id, "artifacts", body))

    def _submit_pool_op(
        self, op_id: str, op: str, job: Callable[[], None], runner: Callable[[Callable[[], None]], bool] | None
    ) -> None:
        """Enqueue one `history`/`upload` job on its worker lane.

        Refuses outright once `closing` — a command that raced past
        `handle`'s own `exited` check but only reaches this method's lock
        acquisition after `shutdown` has already fully run (and cleared
        `outstanding`) must never add itself to `outstanding` at that
        point: `shutdown` would never see it, and this pool job's own
        completion would then write its terminal record with no earlier
        `CLI_EXIT`-ownership check to stop it — exactly the "record after
        `CLI_EXIT`" bug this guard exists to prevent. Otherwise claims
        `outstanding[op_id]` under the lock *before* handing `job` to
        `runner`, so a concurrent `shutdown` can see and terminate it even
        if the lane has not started running it yet. `runner` itself
        performs no network or file I/O — it only enqueues; the actual
        work happens later, off this thread, inside `job`.
        """
        with self.lock:
            if self.phase == "closing":
                return
            if runner is None:
                return self.emit_locked(
                    cli_error(op_id, op, "bad_request", "the command pool is unavailable", reason="queue_full")
                )
            self.outstanding[op_id] = op
        if runner(job):
            return
        with self.lock:
            self.outstanding.pop(op_id, None)
            if op_id not in self.consumed:
                self.emit_locked(cli_error(op_id, op, "bad_request", "the command pool is full", reason="queue_full"))

    def _finish_pool_op(self, op_id: str, record: dict) -> None:
        """Write a lane job's terminal record exactly once.

        Despite the name (kept for `history`/`upload`, its original callers),
        this is the shared terminal-write path for every off-thread op,
        including `approve`/`answer`/`artifacts` on the answer lane
        (`_run_answer`, `_run_artifacts`) — "pool" here means "any lane-run
        op", not specifically the `history`/`upload` worker pool.

        A no-op when `shutdown` already claimed `op_id` (removed it from
        `outstanding`, added it to `consumed`, and written its own
        `CLI_ERROR` for it) before this job got to run or finish.
        """
        with self.lock:
            if op_id in self.consumed:
                return
            self.outstanding.pop(op_id, None)
            self.consumed.add(op_id)
            self.emit_locked(record)

    def _run_history(self, op_id: str, *, before: str | None = None, limit: int | None = None) -> None:
        """Pool worker body for `history`: `GET /sessions/{id}`, capped.

        `history` never clears `uncertain_op_id` — it is a snapshot of
        persisted messages, not proof the server-side run stopped.
        """
        deadline = HISTORY_DEADLINE_S
        canceller = _RequestCancel()
        paged = before is not None or limit is not None
        params: dict[str, Any] | None = None
        if paged:
            params = {"direction": "backward", "limit": limit or LIMITS["history_messages"]}
            if before is not None:
                params["cursor"] = before
        status, resp, failure = _call_with_deadline(
            lambda: api_get(
                f"/api/v1/sessions/{self.session_id}", timeout=deadline, on_client=canceller.adopt, params=params
            ),
            deadline,
            cancel=canceller.cancel,
        )
        if status == CALL_REFUSED:
            return self._finish_pool_op(
                op_id,
                cli_error(
                    op_id,
                    "history",
                    "transport_error",
                    "too many abandoned requests are still unwinding; nothing was sent",
                    reason="abandoned_backlog",
                ),
            )
        if status == CALL_DEADLINE:
            # Wall clock from dispatch, not httpx's per-operation inactivity
            # budget: a trickling response would otherwise keep one of the
            # two pool threads busy past the published deadline.
            return self._finish_pool_op(
                op_id,
                cli_error(
                    op_id,
                    "history",
                    "transport_error",
                    f"history exceeded its {deadline:.0f}s deadline",
                    reason="deadline",
                    side_effects="possible",
                ),
            )
        if isinstance(failure, AgnesTransportError):
            # A real transport failure, NOT the deadline: `reason` is what
            # tells a client whether the request died immediately or was
            # abandoned after its full budget, so only the deadline path
            # may claim `deadline`. `side_effects` stays "possible" — the
            # request may still have reached the server.
            return self._finish_pool_op(
                op_id,
                cli_error(
                    op_id,
                    "history",
                    "transport_error",
                    getattr(failure, "user_message", str(failure)),
                    side_effects="possible",
                ),
            )
        if failure is not None:
            raise failure  # the pool's own catch-all frames it as FATAL internal
        if resp.status_code != 200:
            return self._finish_pool_op(
                op_id,
                cli_error(
                    op_id,
                    "history",
                    "http_error",
                    f"history request failed with status {resp.status_code}",
                    status=resp.status_code,
                    body=_response_body(resp),
                ),
            )
        body = _response_body(resp)
        if not isinstance(body, dict):
            return self._finish_pool_op(
                op_id,
                cli_error(
                    op_id,
                    "history",
                    "http_error",
                    "history response was not a JSON object",
                    status=resp.status_code,
                    body=body,
                ),
            )
        messages, truncated = cap_messages(body.get("messages", []))
        watermark = history_watermark(body)
        result: dict[str, Any] = {
            "state": body.get("state"),
            "agent_id": body.get("agent_id"),
            "messages": messages,
            "history_truncated": truncated or "before" in watermark,
        }
        if "agent_post_seq" in watermark:
            result["agent_post_seq"] = watermark["agent_post_seq"]
        if paged:
            result["has_more"] = "before" in watermark
            result["before"] = watermark.get("before")
        self._finish_pool_op(op_id, op_result(op_id, "history", result))

    def _run_upload(self, op_id: str, path: str, kind: str, as_table: str | None) -> None:
        """Upload-lane worker body: mirrors `chat.chat_upload`'s POST.

        A missing/unreadable file never reaches the network. Exclusivity
        ("at most one upload at a time") comes from `upload_runner`'s own
        single-threaded lane (the real `_Pool.submit_upload`) rather than a
        semaphore here — one dedicated thread *is* the exclusion, and it
        also means a slow upload can never occupy both of `history`'s pool
        threads the way sharing one queue would.

        `path` is untrusted, process-supplied text: besides the ordinary
        `OSError`s (missing file, permission denied), a path containing a
        NUL byte raises `ValueError` from `Path.open` before any syscall is
        even attempted — caught here alongside `OSError` so it becomes an
        ordinary `upload_failed` record instead of escaping to the pool
        thread's caller.
        """
        from cli.commands.chat import _guess_content_type

        p = Path(path)
        try:
            fh = p.open("rb")
        except (OSError, ValueError) as exc:
            return self._finish_pool_op(
                op_id, cli_error(op_id, "upload", "upload_failed", f"cannot read file {path!r}: {exc}")
            )
        # `chat_id` is required (TEAG-212 scopes every upload to one chat) —
        # `self.session_id` IS the chat_sessions row this worker's own
        # session lives in (`POST /api/v1/sessions` creates it via the same
        # `chat_session_repo`, surface=API), so it is the right value, not a
        # stand-in (#2869, round 7).
        data: dict[str, str] = {"kind": kind, "chat_id": self.session_id}
        if as_table:
            data["register_as_table"] = "true"
            data["table_name"] = as_table
        deadline = UPLOAD_DEADLINE_S
        canceller = _RequestCancel()
        status, resp, failure = _call_with_deadline(
            lambda: api_post(
                "/api/chat/uploads",
                files={"file": (p.name, fh, _guess_content_type(p))},
                data=data,
                timeout=deadline,
                on_client=canceller.adopt,
            ),
            deadline,
            cancel=canceller.cancel,
        )
        if status != CALL_DEADLINE:
            # Only this thread may close the handle while a call could still
            # be reading it; an abandoned call keeps it until its (now
            # cancelled) request unwinds and drops the last reference.
            fh.close()
        if status == CALL_REFUSED:
            return self._finish_pool_op(
                op_id,
                cli_error(
                    op_id,
                    "upload",
                    "transport_error",
                    "too many abandoned requests are still unwinding; nothing was sent",
                    reason="abandoned_backlog",
                ),
            )
        if status == CALL_DEADLINE:
            # The wall-clock deadline the protocol publishes, measured from
            # dispatch — not httpx's per-operation inactivity timeout, which
            # a slow-but-progressing upload resets forever. The lane is freed
            # for the next queued upload; this one is abandoned, so a late
            # completion writes nothing.
            return self._finish_pool_op(
                op_id,
                cli_error(
                    op_id,
                    "upload",
                    "transport_error",
                    f"upload exceeded its {deadline:.0f}s deadline",
                    reason="deadline",
                    side_effects="possible",
                ),
            )
        if isinstance(failure, AgnesTransportError):
            return self._finish_pool_op(  # a transport failure, not the deadline — see `_run_history`
                op_id,
                cli_error(
                    op_id,
                    "upload",
                    "transport_error",
                    getattr(failure, "user_message", str(failure)),
                    side_effects="possible",
                ),
            )
        if failure is not None:
            raise failure  # the pool's own catch-all frames it as FATAL internal
        if resp.status_code != 200:
            return self._finish_pool_op(
                op_id,
                cli_error(
                    op_id,
                    "upload",
                    "http_error",
                    f"upload failed with status {resp.status_code}",
                    status=resp.status_code,
                    body=_response_body(resp),
                ),
            )
        body = _response_body(resp)
        if not isinstance(body, dict):
            return self._finish_pool_op(
                op_id,
                cli_error(
                    op_id,
                    "upload",
                    "http_error",
                    "upload response was not a JSON object",
                    status=resp.status_code,
                    body=body,
                ),
            )
        self._finish_pool_op(op_id, op_result(op_id, "upload", body))

    # ---- delete: exclusive, ends the process ------------------------------

    def _end_turn_locked(self, admitted: bool) -> dict | None:
        """End the in-flight turn, if any, with `TURN_END cancelled_locally`.

        Must be called with `self.lock` held. Returns the record to write
        — the caller decides how (`emit_locked` for `_op_delete`, the
        pipe-safe `_safe_write` for `shutdown`) — and always mutates state
        (`consumed`, `current_op_id`), even if the caller does not go on to
        write it. Returns `None` when there is no turn to end.
        """
        op_id = self.current_op_id
        if op_id is None or op_id in self.consumed:
            return None
        outcome, request_state, remote_state, error = classify_turn_end(
            terminal=None, admitted=admitted, http_error=None, transport_error=None, closing=True
        )
        # A turn shutdown claims was, by definition, cut short: the stream
        # never reached a terminal event, so `stream_complete` is false
        # regardless of drops, and `dropped_records` reports what the
        # worker had already thrown away before the trigger landed.
        record = turn_end(op_id, outcome, request_state, remote_state, False, self.turn_dropped, error)
        self.consumed.add(op_id)
        self.current_op_id = None
        return record

    def _op_delete(self, cmd: Command) -> None:
        op_id = cmd.op_id
        with self.lock:
            if self.phase == "closing":
                # A command that raced past `handle`'s own `exited` check
                # but only reaches this lock after `shutdown` already ran
                # to completion: refuse rather than flip phase back to
                # `"deleting"` and dispatch a `_run_delete` that would go
                # on to run a second full `shutdown` (double `CLI_EXIT`,
                # `hard_exit` called twice).
                return
            if self.phase == "deleting":
                return self.emit_locked(
                    cli_error(op_id, "delete", "bad_request", "a delete is already in progress", reason="closing")
                )
            end_rec = self._end_turn_locked(self.turn_admitted)
            if end_rec is not None:
                self.emit_locked(end_rec)
            self.phase = "deleting"
            control_runner = self.control_runner
        control_runner(lambda: self._run_delete(op_id))

    def _run_delete(self, op_id: str) -> None:
        """Control-worker body for `delete`: `DELETE /sessions/{id}`.

        Confirmed or not, this always ends the process — an ambiguous
        delete never returns the session to normal operation. Guarded by
        `self.exited`: this delete may have been dispatched before some
        *other* shutdown trigger (EOF, a signal, a `FATAL`) won the race
        and already ran `shutdown` to completion while the `DELETE` was in
        flight — in that case this write, and the follow-up `shutdown`
        call, must be skipped entirely, or they land after the `CLI_EXIT`
        that other trigger already wrote.
        """
        deadline = DELETE_DEADLINE_S
        canceller = _RequestCancel()
        status, resp, failure = _call_with_deadline(
            lambda: api_delete(f"/api/v1/sessions/{self.session_id}", timeout=deadline, on_client=canceller.adopt),
            deadline,
            cancel=canceller.cancel,
        )
        error: dict[str, Any] | None
        if status == CALL_REFUSED:
            confirmed = False
            error = {"message": "too many abandoned requests are still unwinding; nothing was sent"}
        elif status == CALL_DEADLINE:
            # A `delete` always ends the process, so its deadline resolves as
            # an unconfirmed delete rather than a bare `CLI_ERROR`: the wall
            # clock (not httpx's per-operation inactivity budget) is what
            # guarantees the shutdown happens at all.
            confirmed = False
            error = {"message": f"delete exceeded its {deadline:.0f}s deadline", "side_effects": "possible"}
        elif isinstance(failure, AgnesTransportError):
            confirmed = False
            error = {"message": getattr(failure, "user_message", str(failure))}
        elif failure is not None:
            raise failure  # the control worker's own catch-all frames it as FATAL internal
        else:
            confirmed = 200 <= resp.status_code < 300
            error = None if confirmed else {"status": resp.status_code, "body": _response_body(resp)}
        with self.lock:
            if self.exited:
                return
            result: dict[str, Any] = {"confirmed": confirmed}
            if not confirmed:
                result["error"] = error
            self.emit_locked(op_result(op_id, "delete", result))
        self.shutdown("deleted", 0 if confirmed else 1)

    def _op_exit(self, cmd: Command) -> None:
        self.shutdown("exit", 0)

    # ---- shutdown -----------------------------------------------------

    def shutdown(self, reason: str, exit_code: int, *, fatal: dict | None = None) -> None:
        """Claim terminal-record ownership of everything outstanding, then exit.

        Idempotent: a second call returns immediately (`phase == "closing"`
        or `self.exited` — checked as an "or" so a caller that already
        cleared `phase` back to something else, e.g. a stale `_op_delete`
        race, still can't re-run this). Order: the hard deadline is armed
        first, before any lock, but only in the real process
        (`hard_exit is _REAL_HARD_EXIT` — a *frozen* reference captured at
        import time, so an injected test recorder can never satisfy this
        check even when it also happens to be the current value of the
        module-level `_hard_exit` name, e.g. after
        `monkeypatch.setattr(j, "_hard_exit", recorder)`). Then, under the
        lock: phase -> `closing`; `FATAL` when this is a fatal shutdown; the
        in-flight turn's `TURN_END cancelled_locally`; the pending cancel's
        `OP_RESULT`; every outstanding pool op's `CLI_ERROR`, in insertion
        order; and finally `CLI_EXIT`. `self.exited` becomes True the
        instant `CLI_EXIT` is out, and `handle()`/`emit_locked` both check
        it first, so no command accepted afterwards produces any record at
        all.
        """
        if self.hard_exit is _REAL_HARD_EXIT:  # real process: arm before any lock
            _arm_hard_deadline(exit_code)
        with self.lock:
            if self.phase == "closing" or self.exited:
                return
            self.phase = "closing"
            if fatal is not None:
                self._safe_write(fatal)
            end_rec = self._end_turn_locked(self.turn_admitted)
            if end_rec is not None:
                self._safe_write(end_rec)
            if self.pending_cancel is not None and not self.pending_cancel["resolved"]:
                pc = self.pending_cancel
                pc["resolved"] = True
                # `sent`, not `dispatched`: a cancel still queued behind
                # another control job never reached the server, and saying
                # otherwise would tell the client the turn was cancelled.
                self._safe_write(op_result(pc["op_id"], "cancel", {"request_sent": pc["sent"], "applied": None}))
            for op_id, op in list(self.outstanding.items()):  # queued or running lane work, insertion order
                self.consumed.add(op_id)
                self._safe_write(
                    cli_error(op_id, op, "transport_error", "shutting down", reason="closing", side_effects="possible")
                )
            self.outstanding.clear()
            self._safe_write(cli_exit(reason, exit_code, self.session_id))
            self.exited = True
        self.hard_exit(exit_code)

    # ---- turn worker callbacks -------------------------------------------

    def turn_headers(self, op_id: str) -> None:
        """The turn worker's `on_headers`: the server admitted the request."""
        control_runner = None
        with self.lock:
            if op_id != self.current_op_id or op_id in self.consumed:
                return
            self.turn_admitted = True
            self.phase = "turn:running"
            pc = self.pending_cancel
            if pc is not None and not pc["resolved"] and pc["target_op_id"] == op_id and not pc["dispatched"]:
                pc["dispatched"] = True
                control_runner = self.control_runner
        if control_runner is not None:
            control_runner(self._dispatch_cancel)

    def turn_record_dropped(self, op_id: str) -> None:
        """The turn worker dropped one SSE record (malformed or over-size).

        Reported as it happens rather than only in `turn_done`'s summary,
        because shutdown can claim the turn in between: `_end_turn_locked`
        reads this counter so a `TURN_END cancelled_locally` still tells the
        client the answer it has is incomplete.
        """
        with self.lock:
            if op_id != self.current_op_id or op_id in self.consumed:
                return
            self.turn_dropped += 1

    def turn_event(self, op_id: str, sse_id: str | None, event: dict) -> None:
        """The turn worker forwards one already-capped SSE event."""
        with self.lock:
            if op_id != self.current_op_id or op_id in self.consumed:
                return
            self.emit_locked(event_record(op_id, sse_id, event))

    def turn_done(
        self,
        op_id: str,
        *,
        terminal: dict | None,
        http_error: tuple[int, Any] | None,
        transport_error: Exception | None,
        dropped_records: int,
    ) -> None:
        """The turn worker's terminal callback — called exactly once per turn.

        Classifies the outcome, updates `uncertain_op_id`/`finished_ops`,
        resolves a latched (never-dispatched) pending cancel targeting this
        turn, returns the coordinator to `idle`, and writes `TURN_END` — all
        in one critical section, so a `send` read right after this method
        returns observes a consistent, already-idle state.
        """
        with self.lock:
            if op_id != self.current_op_id or op_id in self.consumed:
                return
            outcome, request_state, remote_state, error = classify_turn_end(
                terminal=terminal,
                admitted=self.turn_admitted,
                http_error=http_error,
                transport_error=transport_error,
                closing=False,
            )
            if request_state != "rejected" and remote_state == "unknown":
                self.uncertain_op_id = op_id
            self.finished_ops[op_id] = remote_state
            pc = self.pending_cancel
            if pc is not None and not pc["resolved"] and pc["target_op_id"] == op_id and not pc["dispatched"]:
                applied = False if request_state == "rejected" else None
                self.resolve_cancel_locked(False, applied)
            self.phase = "idle"
            self.current_op_id = None
            # The worker's own tally and the live counter agree in the
            # normal path; taking the larger keeps a direct `turn_done`
            # call (tests, and any caller that never reported its drops)
            # from under-reporting what the coordinator already saw.
            dropped_records = max(dropped_records, self.turn_dropped)
            stream_complete = dropped_records == 0
            self.emit_locked(
                turn_end(op_id, outcome, request_state, remote_state, stream_complete, dropped_records, error)
            )
            self.consumed.add(op_id)

    def forget_op(self, op_id: str) -> bool:
        """Drop a completed `op_id` from coordinator state; `False` if in use.

        Called by `_SeenOpIds` when its window evicts that id, so the
        parser and the coordinator forget an op at the same moment: a
        recycled id past the window is then treated exactly like a fresh
        one end to end, instead of being admitted by the parser and
        silently discarded here. An id still referenced by live state
        keeps its meaning and is refused — the window holds onto it.
        """
        with self.lock:
            if op_id == self.current_op_id or op_id == self.uncertain_op_id or op_id in self.outstanding:
                return False
            if self.pending_cancel is not None and not self.pending_cancel["resolved"]:
                pc = self.pending_cancel
                if op_id == pc["op_id"] or op_id == pc["target_op_id"]:
                    return False
            self.consumed.discard(op_id)
            self.finished_ops.pop(op_id, None)
            return True

    def fatal_from_worker(self, exc: BaseException) -> None:
        """Map a worker's uncaught exception to `FATAL` + `shutdown`.

        The mapping itself lives in `_fatal_for_exception` because the
        startup phase — before any `Coordinator` exists — has to frame the
        very same exceptions the very same way (`_startup_fatal`).
        """
        code, exit_code, message = _fatal_for_exception(exc)
        self.shutdown("fatal", exit_code, fatal=fatal(code, message))


def run_turn(coord: Coordinator, op_id: str, text: str) -> None:
    """The real `turn_runner` body: stream one turn's SSE events into `coord`.

    Imports `_iter_turn_events` lazily (rather than at module top) because
    `cli.commands.chat` imports this module for its own `--jsonl` branch —
    a top-level import here would be circular. Both that import and the
    generator's construction live inside the outer `try` (not before it):
    any exception either raises must still reach `turn_done` or
    `fatal_from_worker` below, or the coordinator is left stuck in
    `turn:starting` with `current_op_id` set and no `TURN_END` ever written.
    """
    terminal: dict | None = None
    http_error: tuple[int, Any] | None = None
    transport_error: AgnesTransportError | None = None
    dropped = 0
    gen = None
    try:
        try:
            from cli.commands.chat import _iter_turn_events

            gen = _iter_turn_events(
                coord.session_id,
                text,
                with_ids=True,
                interactive=coord.current_interactive,
                on_headers=lambda: coord.turn_headers(op_id),
            )
            for item in gen:
                if item.get("malformed"):
                    # A `data:` payload that failed to parse as JSON at
                    # all (`api_post_sse`'s `with_ids=True` path yields
                    # this marker instead of silently skipping it) — same
                    # bucket as a wrong-shaped-but-parseable event below,
                    # just called out explicitly rather than relying on
                    # `event=None` also failing the `isinstance` check.
                    dropped += 1
                    coord.turn_record_dropped(op_id)
                    continue
                event = item["event"]
                if not isinstance(event, dict) or not isinstance(event.get("type"), str):
                    dropped += 1
                    coord.turn_record_dropped(op_id)
                    continue
                event, was_capped = cap_event(event)
                if was_capped:
                    dropped += 1
                    coord.turn_record_dropped(op_id)
                coord.turn_event(op_id, item["id"], event)
                if event["type"] in ("RUN_FINISHED", "RUN_ERROR"):
                    terminal = event
                    break
        finally:
            close = getattr(gen, "close", None)
            if callable(close):
                close()
    except ApiSseError as exc:
        http_error = (exc.status_code, exc.body)
    except AgnesTransportError as exc:
        transport_error = exc
    except BaseException as exc:  # noqa: BLE001 - handed to fatal_from_worker, never swallowed
        coord.fatal_from_worker(exc)
        return
    coord.turn_done(
        op_id, terminal=terminal, http_error=http_error, transport_error=transport_error, dropped_records=dropped
    )


# --------------------------------------------------------------------------
# Runtime: entry point, worker pools, signals
# --------------------------------------------------------------------------


class _StartupExit:
    """Writes the startup phase's one terminal record, from whichever thread.

    Two threads can end startup: the main thread (a request came back, a
    checkpoint fired, a hard stop was raised) and the timer a SIGINT/
    SIGTERM arms while a session call still blocks the main thread. The
    first to `claim()` writes; the other writes nothing, so a client never
    sees two `CLI_EXIT`s or a record after one. `created` is kept current
    so the timer can name the session the POST already opened.

    Once startup is over, `run_jsonl` claims the guard itself and clears
    `_SignalState.startup_exit`: a still-pending timer then degenerates to
    the plain hard deadline it was before, and the `Coordinator` owns
    every later record.
    """

    def __init__(self, out: Output) -> None:
        self._out = out
        self._lock = threading.Lock()
        self._claimed = False
        self.created: str | None = None

    def claim(self) -> bool:
        with self._lock:
            if self._claimed:
                return False
            self._claimed = True
            return True

    def on_signal(self, reason: str, code: int) -> None:
        if self.claim():
            self._out.write(cli_exit(reason, code, self.created))
        _hard_exit(code)


def _startup_failed(guard: _StartupExit, out: Output, err: tuple[int, Any, str], created: str | None) -> int:
    """Write `FATAL startup_failed` + `CLI_EXIT` and hard-exit with code 1.

    `created` is set when a fresh session was already opened before the
    failure (a `--session`-less start whose `GET` to resume it then
    failed) — the client needs the id even though startup never finished,
    or the freshly created session is unreachable through this process.
    """
    status, body, message = err
    if guard.claim():
        out.write(fatal("startup_failed", message, status=status, body=body, session_id=created))
        out.write(cli_exit("fatal", 1, created))
    _hard_exit(1)
    return 1


def _startup_fatal(guard: _StartupExit, out: Output, exc: BaseException, created: str | None) -> int:
    """Frame a hard stop raised by a startup request as `FATAL` + `CLI_EXIT`.

    The shared HTTP client's response hooks raise two deliberate hard stops
    (`RedirectHardStop` for a moved server, `SystemExit(2)` for the version
    floor) that no `Coordinator` exists yet to catch during session
    open/resume. Without this the client would read `HELLO` and then get
    EOF — the CLI's human-facing top-level handler writing prose to stderr
    — while the identical response mid-turn produces `FATAL` + `CLI_EXIT`.
    Same codes, same exit statuses, both phases.
    """
    code, exit_code, message = _fatal_for_exception(exc)
    if guard.claim():
        out.write(fatal(code, message, session_id=created))
        out.write(cli_exit("fatal", exit_code, created))
    _hard_exit(exit_code)
    return exit_code


def _is_exit_line(raw: bytes) -> bool:
    """True when a buffered stdin line is a **valid** `exit` command.

    Startup peeks at buffered lines before the main loop's parser sees
    them, so this predicate must not be laxer than that parser: a line
    the parser would reject (no `op_id`, an `op_id` over `op_id_bytes`,
    not JSON at all) must not shut the process down cleanly just because
    it arrived during startup — and it must not: whether a command is
    valid cannot depend on network timing.

    It therefore *is* the parser: `parse_command` decides — on the same
    `stdin_line`-normalised bytes `_main_loop` would hand it — against a
    throwaway `seen` set so nothing is consumed here (the main loop
    re-parses the same line later and owns uniqueness — the one check
    that cannot apply yet). Every limit the parser enforces, including
    ones added after this function was written, is enforced here by
    construction. A line the parser rejects is left alone for the main
    loop to answer with its ordinary `bad_request`. A `send` whose *input
    text* happens to contain `{"op":"exit"}` is unaffected — that is a
    nested string, not this line's own `op`.
    """
    parsed = parse_command(stdin_line(raw), set())
    return isinstance(parsed, Command) and parsed.op == "exit"


def _startup_abort_reason(lines: queue.Queue[StdinItem]) -> str | None:
    """`"eof"`/`"exit"` when a shutdown trigger is already buffered, else `None`.

    The spec says `exit`, EOF and signals during startup abort it. Signals
    reach `_SignalState` directly; EOF and `exit` arrive as ordinary stdin
    items, so the startup checkpoints peek at the reader's queue — without
    consuming anything, so an ordinary command sent early still executes
    in order once `SESSION` is out.
    """
    with lines.mutex:
        pending = list(lines.queue)
    for item in pending:
        if item is None:
            return "eof"
        if isinstance(item, bytes) and _is_exit_line(item):
            return "exit"
    return None


def _abort_during_startup(guard: _StartupExit, out: Output, reason: str, created: str | None) -> int:
    """`exit`/EOF arrived before `SESSION`: `CLI_EXIT` only, exit code 0.

    No `SESSION` and no `FATAL` — the client asked to stop, which is not an
    error. A session the POST had already created is reported in
    `CLI_EXIT.session_id` so the client can resume or delete it rather than
    leak it.
    """
    if guard.claim():
        out.write(cli_exit(reason, 0, created))
    _hard_exit(0)
    return 0


def _signal_during_startup(guard: _StartupExit, out: Output, reason: str, created: str | None) -> int:
    """A SIGINT/SIGTERM landed before any `Coordinator` existed to catch it.

    No `FATAL` — a signal isn't an error — just `CLI_EXIT{reason, exit_code,
    session_id}` per the spec ("exit, EOF and signals during startup abort
    it; the created session, if any, is reported in `CLI_EXIT.session_id`").
    `created` is the session `_open_session` had already opened before the
    signal was noticed, or `None` when none was (a `--session` resume, or
    the signal landed before `_open_session` even returned).
    """
    code = _SIGNAL_EXIT_CODES[reason]
    if guard.claim():
        out.write(cli_exit(reason, code, created))
    _hard_exit(code)
    return code


class _ControlWorker:
    """One daemon thread, FIFO, unbounded: `cancel` and `delete` never wait behind uploads.

    Carries only `cancel`/`delete` now — `approve`/`answer`/`artifacts` moved
    to their own `_AnswerWorker` lane below in task-9 review round 1 (Finding
    1), precisely so a burst of those could never again share this queue and
    delay a `cancel`/`delete` dispatch by their combined deadline. Unbounded
    is still the right choice for THIS lane: `cancel`/`delete` are rare,
    user-driven, single-shot ops, not something a client bursts.

    Wraps each job so an unexpected `BaseException` escaping it (notably
    `RedirectHardStop`, raised by the shared client's response hook) becomes
    a `FATAL` via the coordinator instead of silently killing this thread —
    which would otherwise wedge every later `cancel`/`delete` forever, with
    no terminal record ever written for the job that raised.
    """

    def __init__(self) -> None:
        self._q: queue.Queue[Callable[[], None]] = queue.Queue()
        self.coord: Coordinator | None = None
        threading.Thread(target=self._run, daemon=True, name="agnes-chat-control").start()

    def submit(self, fn: Callable[[], None]) -> None:
        self._q.put(fn)

    def _run(self) -> None:
        while True:
            fn = self._q.get()
            try:
                fn()
            except BaseException as exc:  # noqa: BLE001 - handed to fatal_from_worker, never swallowed
                if self.coord is not None:
                    self.coord.fatal_from_worker(exc)


class _AnswerWorker:
    """One daemon thread, single-flight, bounded queue: `approve`/`answer`/`artifacts`.

    Split out from `_ControlWorker` (task-9 review round 1, Finding 1): those
    three human-input-facing ops used to share the control lane with
    `cancel`/`delete`, so a burst of slow `approve`/`answer` POSTs could delay
    a `cancel` dispatch by their combined `CANCEL_DEADLINE_S`. This lane is
    bounded (`ANSWER_QUEUE_MAX`) rather than growing without limit — past the
    bound, `Coordinator._submit_answer_op` refuses the op outright
    (`CLI_ERROR reason="busy"`) instead of queuing it, since a human looking
    at an approval/question card needs a prompt answer, not a silently
    growing backlog. `coord` mirrors `_ControlWorker.coord`/`_Pool.coord`:
    `None` at construction (built before the `Coordinator` it serves exists —
    see `run_jsonl`), set once the `Coordinator` is constructed. `_run` wraps
    every job the same way `_ControlWorker._run`/`_Pool._run` do: an uncaught
    `BaseException` escaping a job becomes `FATAL` via the coordinator rather
    than silently killing this thread, which would otherwise strand every op
    still queued behind it with no terminal record ever written.
    """

    def __init__(self) -> None:
        self._q: queue.Queue[Callable[[], None]] = queue.Queue(maxsize=ANSWER_QUEUE_MAX)
        self.coord: Coordinator | None = None
        threading.Thread(target=self._run, daemon=True, name="agnes-chat-answer").start()

    def submit(self, fn: Callable[[], None]) -> bool:
        try:
            self._q.put_nowait(fn)
            return True
        except queue.Full:
            return False

    def _run(self) -> None:
        while True:
            fn = self._q.get()
            try:
                fn()
            except BaseException as exc:  # noqa: BLE001 - handed to fatal_from_worker, never swallowed
                if self.coord is not None:
                    self.coord.fatal_from_worker(exc)


class _Pool:
    """`POOL_SIZE` daemon threads for `history`, plus `upload`'s own single lane.

    `upload` gets a dedicated single daemon thread with its own bounded
    queue rather than sharing the `history` pool: a slow (up to 600 s)
    upload occupying one pool thread plus a second queued upload occupying
    the other would otherwise leave a `history` submitted behind them with
    no deadline and no record until both drained — exclusivity ("at most
    one upload in flight") falls out of there being exactly one upload
    thread, with no separate semaphore needed.

    `coord` mirrors `_ControlWorker.coord`: `None` at construction time (a
    `_Pool` is built before the `Coordinator` it will serve exists — see
    `run_jsonl`) and set once the `Coordinator` is constructed. `_run`
    wraps every job the same way `_ControlWorker._run` does: an uncaught
    `BaseException` escaping a job (a non-JSON 200 body, an unexpected
    exception type, ...) is handed to `coord.fatal_from_worker` instead of
    silently killing this thread, which would otherwise strand every op
    still queued behind it with no terminal record ever written.
    """

    def __init__(self) -> None:
        self._q: queue.Queue[Callable[[], None]] = queue.Queue(maxsize=POOL_QUEUE_MAX)
        self._upload_q: queue.Queue[Callable[[], None]] = queue.Queue(maxsize=UPLOAD_QUEUE_MAX)
        self.coord: Coordinator | None = None
        for i in range(POOL_SIZE):
            threading.Thread(target=self._run, args=(self._q,), daemon=True, name=f"agnes-chat-pool-{i}").start()
        threading.Thread(target=self._run, args=(self._upload_q,), daemon=True, name="agnes-chat-upload").start()

    def submit(self, fn: Callable[[], None]) -> bool:
        return self._submit(self._q, fn)

    def submit_upload(self, fn: Callable[[], None]) -> bool:
        return self._submit(self._upload_q, fn)

    @staticmethod
    def _submit(q: queue.Queue[Callable[[], None]], fn: Callable[[], None]) -> bool:
        try:
            q.put_nowait(fn)
            return True
        except queue.Full:
            return False

    def _run(self, q: queue.Queue[Callable[[], None]]) -> None:
        while True:
            fn = q.get()
            try:
                fn()
            except BaseException as exc:  # noqa: BLE001 - handed to fatal_from_worker, never swallowed
                if self.coord is not None:
                    self.coord.fatal_from_worker(exc)


def _install_signal_handlers(state: _SignalState) -> None:
    """SIGINT/SIGTERM only set a flag and arm the hard deadline — never a lock or a write.

    Installed by `run_jsonl` before `HELLO` and before any network call —
    well before any `Coordinator` exists — against a `_SignalState`
    rather than a `Coordinator` directly, so a signal during the startup
    (open/resume-session) window is still caught: `run_jsonl` checks
    `state.reason` itself at that point. Once a `Coordinator` exists, its
    `signal_reason` property reads from this same `state`, and `_main_loop`
    polls it on a short timer so this still fires even while stdin has
    nothing to offer.
    """

    def make(reason: str) -> Callable[[int, Any], None]:
        code = _SIGNAL_EXIT_CODES[reason]

        def handler(signum: int, frame: Any) -> None:
            state.reason = reason
            startup_exit = state.startup_exit
            if startup_exit is None:
                _arm_hard_deadline(code)
            else:
                # Startup phase: the main thread is (or may be) blocked in a
                # session call and cannot reach its own signal checkpoint, so
                # the deadline writes the framed `CLI_EXIT` itself instead of
                # force-exiting silently.
                timer = threading.Timer(HARD_EXIT_S, startup_exit, [reason, code])
                timer.daemon = True
                timer.start()

        return handler

    signal.signal(signal.SIGINT, make("sigint"))
    signal.signal(signal.SIGTERM, make("sigterm"))


class _LineTooLong:
    """Queue marker standing in for a line that exceeded `stdin_line_bytes`.

    The over-long bytes are never handed to `_main_loop` (nor even fully
    read into memory): the reader discards them chunk by chunk through the
    next newline and enqueues this one-word marker, which the loop turns
    into the protocol's `bad_request reason=line_too_long`.
    """

    __slots__ = ()


TOO_LONG = _LineTooLong()

StdinItem = bytes | _LineTooLong | None


def _read_bounded_line(stream: BinaryIO, limit: int) -> tuple[bytes | None, bool]:
    """Read one stdin line, never allocating more than `limit + 2` bytes of it.

    Returns `(line, too_long)`. `line` is `None` at EOF and whenever
    `too_long` is `True` — an over-long line is drained through its
    terminating newline and dropped without ever being materialized, so a
    client that writes gigabytes without a newline costs this process a
    bounded buffer rather than its whole heap.

    `stdin_line_bytes` measures the line's **payload**, excluding its
    `\n` or `\r\n` terminator, and that is what is measured here —
    `stdin_line` decides the length exactly as `parse_command` will later.
    Hence `limit + 2`: a payload of exactly `limit` needs that much room
    to be read whole when the client terminates with CRLF, and counting
    the carriage return against the limit would make the very same
    command legal from one client and `line_too_long` from another.

    `readline(size)` is the size-capped form every `BufferedReader`
    supports: a read that ends in `b"\n"` (or the unterminated final line
    at EOF, which is shorter than the cap) is a complete line. Anything
    else means the payload is already over the limit.
    """
    chunk = stream.readline(limit + 2)
    if not chunk:
        return None, False
    complete = chunk.endswith(b"\n") or len(chunk) < limit + 2  # the EOF-without-newline case
    if complete and len(stdin_line(chunk)) <= limit:
        return chunk, False
    if chunk.endswith(b"\n"):
        return None, True  # over-long, but its terminator is already consumed
    while True:  # discard the remainder of the over-long line, bounded slice at a time
        more = stream.readline(limit + 2)
        if not more or more.endswith(b"\n"):
            return None, True


def _stdin_reader_thread(stream: BinaryIO, lines: queue.Queue[StdinItem]) -> None:
    """Daemon thread body: push raw stdin lines into `lines`, then `None` for EOF.

    Exists so the main thread (`_main_loop`) never blocks on `readline()`
    itself — a blocked `readline()` would prevent it from ever noticing
    `coord.signal_reason` while stdin is idle (PEP 475 restarts the read
    after a signal handler returns, so an idle CLI's Ctrl-C would
    otherwise produce no terminal records at all until the hard deadline
    kills the process 2 s later).

    Memory is bounded on both axes: `_read_bounded_line` caps one line's
    payload at `stdin_line_bytes` (over-long lines become a `TOO_LONG`
    marker, whichever terminator the client uses), and
    `lines` is a bounded queue, so a client that floods stdin faster than
    the loop consumes it is held by `put` — backpressure the kernel then
    applies to the writer through the pipe itself.

    The `finally` guarantees the `None` EOF sentinel is put even when
    `stream.readline()` itself raises (`OSError` from a closing pty,
    `ValueError` on an already-closed stream) instead of returning `b""` —
    without it `_main_loop` would poll `coord.signal_reason` forever with
    no sentinel ever coming and no deadline of its own to fall back on.
    """
    limit = LIMITS["stdin_line_bytes"]
    try:
        while True:
            raw, too_long = _read_bounded_line(stream, limit)
            if too_long:
                lines.put(TOO_LONG)
                continue
            if raw is None:
                return
            lines.put(raw)
    finally:
        lines.put(None)


class _SeenOpIds:
    """Bounded duplicate-`op_id` memory: the last `OP_ID_WINDOW` ids.

    `op_id` is process-unique, but remembering every id for the life of the
    process is an allocation the client controls without limit — a long
    session of otherwise completed commands would grow it forever. Ids are
    kept in arrival order and the oldest is dropped once the window is
    full, so a duplicate is always caught within the published window. That
    window is the contract: an id recycled after `OP_ID_WINDOW` later
    commands is no longer a correlation handle anyone can still be waiting
    on, so accepting it is harmless.

    Forgetting has to be **end to end**, which is what `forget` is for: the
    coordinator keeps its own per-op state (`consumed`, `finished_ops`), and
    if the parser forgot an id while the coordinator still remembered it,
    the recycled command would be admitted by the parser and then silently
    dropped by the coordinator — a `send` with no records at all and a
    session stuck in `turn:starting`. `forget(op_id)` therefore clears that
    id from the coordinator too and returns whether it could: an id still
    referenced by live state (the running turn, a queued pool op, the
    uncertain turn) answers `False` and stays remembered here, so the
    parser keeps rejecting it as a duplicate for exactly as long as it
    means something. One id, one lifetime, both sides.

    Duck-types the `set` it replaced (`in`, `.add`) so `parse_command` and
    its tests can be handed either.
    """

    def __init__(self, window: int | None = None, forget: Callable[[str], bool] | None = None) -> None:
        # Resolved at construction, not as a default argument, so a test
        # can shrink `OP_ID_WINDOW` before building one.
        self._window = window if window is not None else OP_ID_WINDOW
        self._forget = forget
        self._ids: dict[str, None] = {}

    def __contains__(self, op_id: object) -> bool:
        return op_id in self._ids

    def __len__(self) -> int:
        return len(self._ids)

    def add(self, op_id: str) -> None:
        self._ids[op_id] = None
        if len(self._ids) <= self._window:
            return
        for candidate in list(self._ids):  # oldest first
            if len(self._ids) <= self._window:
                return
            if candidate == op_id:
                continue
            if self._forget is None or self._forget(candidate):
                self._ids.pop(candidate, None)
            # else: still referenced by live coordinator state — keep it,
            # even if that means sitting one over the window for a moment.


def _main_loop(coord: Coordinator, lines: queue.Queue[StdinItem]) -> int:
    """Drive `coord` from a queue of raw stdin lines (`None` means EOF).

    Runs on the main thread, fed by `_stdin_reader_thread`. Polls `lines`
    with a `STDIN_POLL_S` timeout so it can check `coord.signal_reason`
    after every line *and* after every timeout — the only way a signal
    that arrives while stdin is idle still produces `TURN_END`/`CLI_EXIT`
    promptly rather than only after the hard deadline.
    """
    seen = _SeenOpIds(forget=coord.forget_op)
    while True:
        try:
            raw = lines.get(timeout=STDIN_POLL_S)
        except queue.Empty:
            pass
        else:
            if raw is None:  # EOF
                coord.shutdown("eof", 0)
                return 0
            if isinstance(raw, _LineTooLong):
                coord.emit(
                    cli_error(None, None, "bad_request", "stdin line exceeds stdin_line_bytes", reason="line_too_long")
                )
                raw = b""
            raw = stdin_line(raw)
            if raw:
                parsed = parse_command(raw, seen)
                if isinstance(parsed, Rejected):
                    extra = {"rejected_op_id": parsed.rejected_op_id} if parsed.rejected_op_id else {}
                    coord.emit(
                        cli_error(parsed.op_id, None, "bad_request", parsed.message, reason=parsed.reason, **extra)
                    )
                elif parsed.op == "exit":
                    coord.shutdown("exit", 0)
                    return 0
                else:
                    coord.handle(parsed)
        if coord.signal_reason is not None:
            reason = coord.signal_reason
            coord.shutdown(reason, _SIGNAL_EXIT_CODES.get(reason, 1))
            return 0


def run_jsonl(*, slug: str | None, session_id: str | None, expected_protocol: int | None, new: bool = False) -> int:
    """The `--jsonl` entry point: `HELLO`, open/resume, then the stdin loop.

    Returns the exit code. Unreachable in practice — `hard_exit` calls
    `os._exit` before this function would otherwise return — but tests
    inject a recorder in place of `hard_exit` and rely on the return value.
    """
    from cli.main import _cli_version

    out = Output(sys.stdout.buffer)
    cli_version = _cli_version()

    # Installed BEFORE `HELLO` is written, and before any network call —
    # well before any `Coordinator` exists — so a signal during the
    # open/resume-session round trips below is still caught (see
    # `_signal_during_startup`). The order matters and is not cosmetic:
    # `HELLO` is the first thing a client can observe, and a client that
    # signals the moment it reads `HELLO` (the documented way to abort a
    # slow startup) would otherwise race the install and hit the default
    # disposition, killing the process with the raw signal instead of the
    # protocol's `CLI_EXIT` + exit code. Installing first makes `HELLO` on
    # stdout a real happens-after proof that the handlers are armed. Safe
    # because a handler only sets a flag and arms the hard deadline — it
    # writes no record, so `HELLO` is still the first record out.
    signal_state = _SignalState()
    guard = _StartupExit(out)
    # While startup owns the process, a signal's deadline must still write
    # the framed `CLI_EXIT` (the main thread can be blocked in a session
    # call far longer than `HARD_EXIT_S`); `_main_loop` takes that duty
    # back below, where the plain force-exit deadline is right again.
    signal_state.startup_exit = guard.on_signal
    _install_signal_handlers(signal_state)

    out.write(hello(cli_version))
    if signal_state.reason is not None:
        return _signal_during_startup(guard, out, signal_state.reason, None)

    if expected_protocol is not None and expected_protocol != PROTOCOL:
        out.write(
            fatal(
                "protocol_unsupported",
                f"this CLI speaks protocol {PROTOCOL}, client expects {expected_protocol}",
            )
        )
        guard.claim()
        out.write(cli_exit("fatal", 2, None))
        _hard_exit(2)
        return 2

    from cli.commands import chat as chat_mod

    # Started BEFORE the session calls, not after `SESSION`: the spec says
    # `exit` and EOF during startup abort it, and stdin that nobody reads
    # cannot abort anything. The reader only buffers — `_startup_abort_
    # reason` peeks without consuming, so an ordinary command sent early
    # still runs in order once `_main_loop` takes over.
    lines: queue.Queue[StdinItem] = queue.Queue(maxsize=STDIN_QUEUE_MAX)
    threading.Thread(
        target=_stdin_reader_thread, args=(sys.stdin.buffer, lines), daemon=True, name="agnes-chat-stdin"
    ).start()

    created: str | None = None
    main_opened = False
    body: dict[str, Any] | None = None
    try:
        # Signal first, then a buffered `exit`/EOF, at every checkpoint: both
        # are legal startup-abort triggers, and a fixed order keeps
        # `CLI_EXIT.reason` predictable when a client sends both.
        if signal_state.reason is not None:
            return _signal_during_startup(guard, out, signal_state.reason, None)
        abort = _startup_abort_reason(lines)
        if abort is not None:
            return _abort_during_startup(guard, out, abort, None)
        if session_id is None:
            assert slug is not None  # typer's own option validation guarantees one of the two
            session_id, owned, err = chat_mod._open_agent_session(slug, new=new)
            if err is not None:
                return _startup_failed(guard, out, err, None)
            main_opened = not owned
            if owned:
                created = session_id
                guard.created = created
        if signal_state.reason is not None:
            return _signal_during_startup(guard, out, signal_state.reason, created)
        abort = _startup_abort_reason(lines)
        if abort is not None:
            return _abort_during_startup(guard, out, abort, created)
        assert session_id is not None
        body, err = chat_mod._resume_session(session_id, recent=main_opened)
        if err is not None:
            return _startup_failed(guard, out, err, created)
        if signal_state.reason is not None:
            return _signal_during_startup(guard, out, signal_state.reason, created)
        abort = _startup_abort_reason(lines)
        if abort is not None:
            return _abort_during_startup(guard, out, abort, created)
    except AgnesTransportError as exc:
        return _startup_failed(guard, out, (0, {"text": exc.user_message}, exc.user_message), created)
    except BaseException as exc:  # noqa: BLE001 - framed as FATAL, never left to the human-facing handler
        return _startup_fatal(guard, out, exc, created)

    assert session_id is not None and body is not None
    # Startup is over: claim the guard so a signal timer armed moments ago
    # can no longer write a second terminal record (it degenerates to the
    # ordinary force-exit deadline), and hand later signals back to the
    # plain `_arm_hard_deadline` path the `Coordinator` is built around.
    guard.claim()
    signal_state.startup_exit = None
    messages, truncated = cap_messages(body.get("messages", []))
    truncated = truncated or body.get("next_cursor") is not None
    out.write(
        session_record(
            session_id,
            body.get("agent_id", ""),
            slug,
            body.get("state", "active"),
            created is None,
            messages,
            truncated,
            history_watermark(body),
        )
    )

    pool = _Pool()
    control = _ControlWorker()
    answer_worker = _AnswerWorker()
    coord = Coordinator(
        output=out,
        session_id=session_id,
        turn_runner=run_turn,
        control_runner=control.submit,
        pool_runner=pool.submit,
        upload_runner=pool.submit_upload,
        answer_runner=answer_worker.submit,
        hard_exit=_hard_exit,
        cli_version=cli_version,
        archived=body.get("state") == "archived",
        signal_state=signal_state,
    )
    control.coord = coord
    pool.coord = coord
    answer_worker.coord = coord

    try:
        return _main_loop(coord, lines)
    except BaseException as exc:  # noqa: BLE001 - handed to fatal_from_worker, never swallowed
        coord.fatal_from_worker(exc)
        return 1
