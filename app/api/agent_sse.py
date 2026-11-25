"""AG-UI SSE event vocabulary mapper (pure module, no I/O).

Maps internal chat frame dicts (as emitted by ``app.chat.manager``'s
runner/broadcast pipeline — see the ``_broadcast`` seam and
``app.chat.frame_seq.stamp_frame``) to the AG-UI event vocabulary, and
serializes AG-UI events as Server-Sent Events records.

Consumed by the agent-as-API streaming sink (V1b Task 4), which attaches to
a live/replay chat session and turns its frame stream into an SSE response.

Internal frame -> AG-UI event mapping:

- ``ready``             -> ``RUN_STARTED``
- ``token``             -> ``TEXT_MESSAGE_CONTENT`` (delta)
- ``assistant_message`` -> ``TEXT_MESSAGE_END`` (full content)
- ``tool_call``         -> ``TOOL_CALL_START`` (name, args)
- ``tool_result``       -> ``TOOL_CALL_END`` (result)
- ``done``              -> ``RUN_FINISHED``
- ``error``             -> ``RUN_ERROR`` (message, + code per the code/kind
  rule, + ``request_id``/``card_state`` when the error is about one card,
  + ``retry_after_seconds`` when the runtime knows how long to wait)
- ``approval_request``  -> ``APPROVAL_REQUEST``
- ``approval_resolved`` -> ``APPROVAL_RESOLVED`` (the decision SUBMITTED for
  that card — see below)
- ``question_request``  -> ``QUESTION_REQUEST``
- ``question_resolved`` -> ``QUESTION_RESOLVED``
- ``confirmation_required`` -> ``CONFIRMATION_REQUIRED``
- ``cancelled``         -> ``RUN_ERROR`` (message="cancelled", code="cancelled")
- anything else (incl. ``session_renamed``) -> dropped (``None``)

``APPROVAL_RESOLVED``/``QUESTION_RESOLVED`` mean the card is retired and this
was the decision SUBMITTED for it — never that the runtime applied it. The
embedded engine emits the resolution as soon as it claims the decision, ahead
of the round trip that hands it over, precisely so a tool line can never
complete on screen under a card that still has live buttons. If that hand-over
then fails, a ``RUN_ERROR`` follows carrying the same ``request_id`` with
``card_state: "delivery_failed"``: the card stays retired (re-answering it is
not possible) and the client can show that the decision never landed.

There is deliberately NO artifact event in this vocabulary, on this stream or
any other. Sandbox artifacts are harvested by a detached task AFTER the turn's
``done``, so an "artifacts updated" event emitted with the run would be a
promise the harvest has not kept yet, and delaying the terminal event until it
has is worse (spec ``docs/superpowers/specs/2026-09-15-agui-approvals-
artifacts-design.md``, Decision 10). Clients therefore FETCH artifacts after
the terminal event — ``GET /api/v1/sessions/{id}/artifacts`` with bounded
backoff, plus a manual refresh. ``tests/test_agent_sse.py`` pins the absence
of an ``ARTIFACT_*`` event so this stays a decision rather than an oversight.

Note on ``tool_call`` field names: the real runner frame carries ``tool``
and ``args`` (verified against ``app.chat.manager``'s audit-log block,
which reads ``frame.get("tool")`` / ``frame.get("args", {})`` off the same
frame) — NOT ``name``/``input``. Only the *AG-UI event* uses the key name
``"name"`` (per the AG-UI vocabulary); the *source frame* field is
``"tool"``.

Same trap on ``token``, which is where it actually bit: the frame field is
``text`` (``app.chat.runner`` emits ``{"type": "token", "text": piece}``),
NOT ``content`` — ``content`` belongs to ``assistant_message``. Reading
``content`` here put ``delta: None`` on every streamed token, so a client
assembling the answer from deltas saw nothing while the full text still
arrived in the trailing ``TEXT_MESSAGE_END``. Because the two frame types
sit one line apart in this mapper and the unit fixtures were hand-written
to match the mapper rather than the emitter, no test caught it;
``tests/test_agent_sse.py::TestMapperFieldsMatchRealEmitters`` now diffs
the fields this module reads against the fields ``app/chat/`` really
writes, so the next such drift fails instead of shipping.
"""

from __future__ import annotations

import json
from typing import Any

#: AG-UI event types after which the SSE stream generator closes.
SSE_TERMINAL_TYPES = {"RUN_FINISHED", "RUN_ERROR"}


def frame_to_agui(frame: dict[str, Any]) -> dict[str, Any] | None:
    """Map one internal chat frame dict to one AG-UI event dict.

    Returns ``None`` for frame types with no AG-UI equivalent (e.g.
    ``session_renamed``) or an unrecognized/missing ``type`` — the caller
    drops these rather than emitting an SSE record.
    """
    ftype = frame.get("type")

    if ftype == "ready":
        return {"type": "RUN_STARTED"}
    if ftype == "token":
        return {"type": "TEXT_MESSAGE_CONTENT", "delta": frame.get("text")}
    if ftype == "assistant_message":
        return {"type": "TEXT_MESSAGE_END", "content": frame.get("content")}
    if ftype == "tool_call":
        start: dict[str, Any] = {
            "type": "TOOL_CALL_START",
            "name": frame.get("tool"),
            "args": frame.get("args"),
        }
        # The call's id — the SAME key the approval events carry, so a client
        # can tell which tool row an APPROVAL_REQUEST/RESOLVED is about even
        # when several calls share a name. Optional on the wire, like there.
        if frame.get("tool_use_id"):
            start["tool_use_id"] = frame.get("tool_use_id")
        return start
    if ftype == "tool_result":
        end: dict[str, Any] = {"type": "TOOL_CALL_END", "result": frame.get("result")}
        # The tool's name (same value as TOOL_CALL_START's `name`), so a
        # client that never saw the start — joined mid-turn — can still say
        # which tool this is the result of. Optional, like `tool_use_id`.
        if frame.get("tool"):
            end["name"] = frame.get("tool")
        if frame.get("tool_use_id"):
            end["tool_use_id"] = frame.get("tool_use_id")
        return end
    if ftype == "approval_request":
        # Field names are the runner's own (ApprovalGate.__call__). `attended`
        # is deliberately absent: it is ChatManager's internal record of who
        # was attached when the card was RAISED, not a statement to a client.
        request: dict[str, Any] = {
            "type": "APPROVAL_REQUEST",
            "request_id": frame.get("request_id"),
            "tool": frame.get("tool"),
            "command": frame.get("command"),
            "reason": frame.get("reason"),
            "timeout_seconds": frame.get("timeout_seconds"),
        }
        # Optional on the wire, not null-filled, for the same reason the
        # resolution's `reason` is: a client tells a plan card from a
        # command card by this field's PRESENCE, and a `plan: null` on
        # every ordinary approval would make that check meaningless.
        if frame.get("command_cut"):
            request["command_cut"] = True
        if frame.get("plan"):
            request["plan"] = frame.get("plan")
        if frame.get("tool_use_id"):
            request["tool_use_id"] = frame.get("tool_use_id")
        return request
    if ftype == "approval_resolved":
        resolved: dict[str, Any] = {
            "type": "APPROVAL_RESOLVED",
            "request_id": frame.get("request_id"),
            "decision": frame.get("decision"),
        }
        if frame.get("tool_use_id"):
            resolved["tool_use_id"] = frame.get("tool_use_id")
        # Optional on the wire, not null-filled: a client reconciling cards by
        # request_id checks presence, and a `reason: null` on every clean
        # resolution is noise on the most frequent event of the pair.
        if frame.get("reason") is not None:
            resolved["reason"] = frame.get("reason")
        if frame.get("remembered"):
            resolved["remembered"] = True
        return resolved
    if ftype == "question_request":
        # `questions` is forwarded verbatim — the item schema (question,
        # header, options[{label, description}], multiSelect) is whatever the
        # AskUserQuestion tool produced, and the web composer
        # (app/web/static/js/chat.js::renderQuestionRequest) consumes exactly
        # that shape. Re-projecting it here would be a second, drifting copy.
        return {
            "type": "QUESTION_REQUEST",
            "request_id": frame.get("request_id"),
            "questions": frame.get("questions"),
            "timeout_seconds": frame.get("timeout_seconds"),
        }
    if ftype == "question_resolved":
        answered: dict[str, Any] = {
            "type": "QUESTION_RESOLVED",
            "request_id": frame.get("request_id"),
            "decision": frame.get("decision"),
        }
        if frame.get("answers") is not None:
            answered["answers"] = frame.get("answers")
        if frame.get("reason") is not None:
            answered["reason"] = frame.get("reason")
        return answered
    if ftype == "confirmation_required":
        # `budget` is the integer tool_calls_per_turn. NOT terminal — the
        # runner's own `done` follows it.
        return {
            "type": "CONFIRMATION_REQUIRED",
            "reason": frame.get("reason"),
            "budget": frame.get("budget"),
        }
    if ftype == "context_cleared":
        return {"type": "CONTEXT_CLEARED", "message_id": frame.get("message_id")}
    if ftype == "done":
        return {"type": "RUN_FINISHED"}
    if ftype == "error":
        # `code` rule (spec Decision 9): `code` when it is a non-empty string,
        # else `kind` when it is a non-empty string, else absent. Internal
        # categories (`engine_approval_failed`, `stream_overflow`, ...) are
        # forwarded UNMAPPED and documented as unstable/informational —
        # clients tolerate unknown codes and never infer execution state from
        # one.
        run_error: dict[str, Any] = {"type": "RUN_ERROR", "message": frame.get("message")}
        code = frame.get("code")
        if not (isinstance(code, str) and code):
            code = frame.get("kind")
        if isinstance(code, str) and code:
            run_error["code"] = code
        # An error ABOUT a specific card carries it (`engine_approval_failed`
        # — the decision never reached the engine). Forwarded so a client can
        # mark that card as undelivered instead of guessing which one the
        # error was about; absent on every other error (Devin review round 7).
        request_id = frame.get("request_id")
        card_state = frame.get("card_state")
        if isinstance(request_id, str) and request_id and isinstance(card_state, str) and card_state:
            run_error["request_id"] = request_id
            run_error["card_state"] = card_state
        retry_after = frame.get("retry_after_seconds")
        if isinstance(retry_after, int) and not isinstance(retry_after, bool) and retry_after > 0:
            run_error["retry_after_seconds"] = retry_after
        return run_error
    if ftype == "cancelled":
        return {"type": "RUN_ERROR", "message": "cancelled", "code": "cancelled"}

    return None


def sse_bytes(event: dict[str, Any], frame_id: str | None) -> bytes:
    """Serialize one AG-UI event dict as a single SSE record.

    Emits ``id: {frame_id}`` only when ``frame_id`` is not ``None`` (the
    per-session ``{chat_id}:{seq}`` id from ``stamp_frame`` — historical/
    unstamped frames have none), then ``event: {event['type']}``, then
    ``data: {json}``, followed by the blank line that terminates an SSE
    record. Encoded as utf-8.
    """
    lines = []
    if frame_id is not None:
        lines.append(f"id: {frame_id}")
    lines.append(f"event: {event['type']}")
    lines.append(f"data: {json.dumps(event, ensure_ascii=False)}")
    return ("\n".join(lines) + "\n\n").encode("utf-8")
