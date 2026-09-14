"""`agnes chat --jsonl` — machine-readable session protocol, pure core.

Implements the stdin/stdout JSON-lines protocol described in
`docs/superpowers/specs/2026-09-14-cli-chat-jsonl-session-protocol-design.md`:
constants (limits, capabilities, deadlines), stdout record builders, stdin
command parsing/validation, size-capping of history and SSE payloads,
`TURN_END` outcome classification, and the `Coordinator` state machine that
drives one session's `send`/`cancel` lifecycle plus the `run_turn` worker
body that streams a turn's SSE events into it. `history`/`upload`/`delete`/
`exit` and the `run_jsonl` entry point (the pool of control/turn workers,
graceful shutdown) land in a later task on top of this.

Caveat inherited from the spec: this mode cannot prove that a session has
no running execution — `cancel`/`delete` outcomes that depend on the
server's state after a dropped connection are reported as `unknown`/`null`
rather than guessed.
"""

from __future__ import annotations

import json
import os
import threading
from collections.abc import Callable
from typing import Any, BinaryIO, NamedTuple

from cli.client import AgnesTransportError, ApiSseError, api_post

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


# --------------------------------------------------------------------------
# Runtime: Output, Coordinator, the turn worker
# --------------------------------------------------------------------------


class Output:
    """Serializes and writes one record at a time to the process's stdout.

    Injected into `Coordinator` so tests can substitute an `io.BytesIO`.
    `write` flushes after every record — this protocol has no framing
    beyond the trailing newline, so a reader blocked on a line needs each
    record delivered promptly rather than batched behind stdio buffering.
    A `BrokenPipeError` (reader went away) propagates to the caller, which
    is the top-level `run_jsonl` loop's job (Task 6) to handle.
    """

    def __init__(self, stream: BinaryIO) -> None:
        self._stream = stream

    def write(self, record: dict) -> None:
        self._stream.write(serialize(record))
        self._stream.flush()


class Coordinator:
    """Owns one session's `send`/`cancel` lifecycle and stdout.

    `lock` is both the state lock and the stdout lock: every state mutation
    and every stdout write happens while holding it, and no network call is
    ever made while holding it (`_dispatch_cancel` drops the lock before
    calling `api_post` and re-takes it only to validate/write the result).
    This makes a `send` read right after a `TURN_END` write consistent, and
    keeps stdout free of write games between two op handlers running on
    different threads.

    `phase` is one of `"idle"`, `"turn:starting"`, `"turn:running"`,
    `"deleting"`, `"closing"`. `generation` counts admitted turns (bumped
    only by `_op_send`) — it exists mainly for observability; the actual
    staleness check a deferred cancel dispatch performs is
    `_resolve_cancel_target`, which re-derives whether its target is still
    the running turn, the still-starting turn, or the session's uncertain
    turn at the moment it is about to call the server (see `_dispatch_cancel`).

    `pending_cancel` is a single-slot dict (`op_id` — the *cancel* command's
    own op_id, `target_op_id` — the turn op_id it targets, `target_gen`,
    `dispatched`, `resolved`) because only one turn (or one uncertain turn)
    can ever be cancellable at a time. `dispatched=False` means the cancel is
    "latched": issued while the turn was still `turn:starting`, so there is
    no admitted request to cancel yet; `turn_headers` promotes it to
    dispatched once the turn is admitted, and `turn_done` resolves it
    locally (never touching the network) if the turn concludes first.
    """

    def __init__(
        self,
        *,
        output: Output,
        session_id: str,
        turn_runner: Callable[[Coordinator, str, str], None],
        control_runner: Callable[[Callable[[], None]], None],
        archived: bool = False,
    ) -> None:
        self.output = output
        self.session_id = session_id
        self.turn_runner = turn_runner
        self.control_runner = control_runner
        self.archived = archived
        self.lock = threading.Lock()
        self.phase = "idle"
        self.generation = 0
        self.current_op_id: str | None = None
        self.turn_admitted = False  # headers seen for the current turn
        self.uncertain_op_id: str | None = None
        self.finished_ops: dict[str, str] = {}  # op_id -> remote_state of past sends
        self.pending_cancel: dict[str, Any] | None = None
        self.consumed: set[str] = set()

    # ---- output ---------------------------------------------------------

    def emit_locked(self, record: dict) -> None:
        """Write `record`, unless it's an `EVENT` arriving while `closing`."""
        if self.phase == "closing" and record["type"] == "EVENT":
            return
        self.output.write(record)

    def emit(self, record: dict) -> None:
        with self.lock:
            self.emit_locked(record)

    # ---- commands ---------------------------------------------------------

    def handle(self, cmd: Command) -> None:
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
            self.turn_admitted = False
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
                "target_gen": self.generation,
                "dispatched": kind != "starting",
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
        try:
            api_post(f"/api/v1/sessions/{self.session_id}/cancel", timeout=CANCEL_DEADLINE_S)
        except AgnesTransportError as exc:
            with self.lock:
                if self.pending_cancel is pc and not pc["resolved"]:
                    pc["resolved"] = True
                    self.emit_locked(
                        cli_error(pc["op_id"], "cancel", "transport_error", getattr(exc, "user_message", str(exc)))
                    )
            return
        except BaseException as exc:
            # `api_post` only translates `httpx.HTTPError` into
            # `AgnesTransportError` — anything else (notably
            # `RedirectHardStop`, a deliberate `BaseException`, raised by
            # the shared client's response hook) must still resolve this
            # slot before propagating, or every later `send`/`cancel`
            # is refused `cancel_pending` forever with no terminal record
            # ever written for this cancel op.
            with self.lock:
                if self.pending_cancel is pc and not pc["resolved"]:
                    pc["resolved"] = True
                    self.emit_locked(cli_error(pc["op_id"], "cancel", "internal_error", str(exc)))
            raise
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

    def _op_history(self, cmd: Command) -> None:
        raise NotImplementedError("history is implemented in Task 6")

    def _op_upload(self, cmd: Command) -> None:
        raise NotImplementedError("upload is implemented in Task 6")

    def _op_delete(self, cmd: Command) -> None:
        raise NotImplementedError("delete is implemented in Task 6")

    def _op_exit(self, cmd: Command) -> None:
        raise NotImplementedError("exit is implemented in Task 6")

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
            stream_complete = dropped_records == 0
            self.emit_locked(
                turn_end(op_id, outcome, request_state, remote_state, stream_complete, dropped_records, error)
            )
            self.consumed.add(op_id)

    def fatal_from_worker(self, exc: BaseException) -> None:
        """A turn worker hit something `run_turn` doesn't otherwise handle.

        Task 6 turns this into a `FATAL` record + shutdown; here it simply
        re-raises so the failure isn't silently swallowed.
        """
        raise exc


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

            gen = _iter_turn_events(coord.session_id, text, with_ids=True, on_headers=lambda: coord.turn_headers(op_id))
            for item in gen:
                event = item["event"]
                if not isinstance(event, dict) or not isinstance(event.get("type"), str):
                    dropped += 1
                    continue
                event, was_capped = cap_event(event)
                if was_capped:
                    dropped += 1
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
