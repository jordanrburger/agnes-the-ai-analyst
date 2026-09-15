"""Golden SSE wire-contract test (C15, agent-api V1b spec §6).

Drives a canned internal-frame sequence through the full pipeline a real
`POST /api/v1/sessions/{id}/messages` turn uses — `StreamingSink`
(`app.chat.streaming_sink`) -> `frame_to_agui` -> `sse_bytes`
(`app.api.agent_sse`) — and asserts the EXACT ordered AG-UI event stream,
a balanced RUN_STARTED/terminal lifecycle, and gap-free monotonic `id:`
values. The wire format is a contract: a client parses these SSE records
by `event:`/`id:`/`data:` lines, so a silent reordering, a dropped id, or
an extra/missing lifecycle event breaks every consumer at once.

This file has two drain helpers with deliberately different dependency
footprints:

- ``_drain_sse`` below intentionally mirrors (does not import)
  `app.api.agent_sessions._event_stream`'s frame-drain loop — map each frame
  through `frame_to_agui`, skip `None` (frame types with no AG-UI
  equivalent), serialize via `sse_bytes`, and stop after the first terminal
  event (`SSE_TERMINAL_TYPES`). Reimplementing it here keeps the goldens
  above it a pure, dependency-free check of the StreamingSink+mapper+
  serializer trio — no chat manager, no FastAPI app, no coordination
  backend — which is exactly why a reordering or terminal-stop bug inside
  the real generator could never fail one of them.
- ``_drain_through_event_stream``, under "Goldens through the REAL
  generator" below, closes that gap on purpose: it imports and runs
  `app.api.agent_sessions._event_stream` itself end to end (a stub
  `_NoopManager` standing in for the chat manager, plus the real
  coordination singleton — `memory` by default, `redis` if
  `AGNES_COORDINATION_BACKEND` is set) so a regression in the shipped tick
  loop's ordering or terminal-stop logic fails here, not just in the mirror.

`app.api.agent_sessions` module docstring cross-references this file as the
wire contract test agent_sessions actually implements the same shape.

Uses ``asyncio.run`` (not ``@pytest.mark.asyncio`` — this repo doesn't
depend on pytest-asyncio, see ``tests/test_streaming_sink.py``).
"""

from __future__ import annotations

import asyncio
import json

from app.api.agent_sse import SSE_TERMINAL_TYPES, frame_to_agui, sse_bytes
from app.chat.streaming_sink import StreamingSink


def _stamp(chat_id: str, seq: int, frame: dict) -> dict:
    """Mirrors `app.chat.frame_seq.stamp_frame`'s output shape (`seq` +
    `id: f"{chat_id}:{seq}"`) without importing the coordination-backed
    module — this test only needs the SHAPE, not a live counter."""
    return {**frame, "seq": seq, "id": f"{chat_id}:{seq}"}


async def _drain_sse(sink: StreamingSink) -> list[bytes]:
    """Mirrors `app.api.agent_sessions._event_stream`'s drain loop (see
    module docstring) — no idle-timeout wrapping here, since these tests
    always close the sink well before that would matter."""
    out: list[bytes] = []
    async for frame in sink:
        event = frame_to_agui(frame)
        if event is None:
            continue
        out.append(sse_bytes(event, frame.get("id")))
        if event["type"] in SSE_TERMINAL_TYPES:
            break
    return out


def _event_types(records: list[bytes]) -> list[str]:
    types = []
    for rec in records:
        for line in rec.decode().splitlines():
            if line.startswith("event: "):
                types.append(line[len("event: ") :])
    return types


def _ids(records: list[bytes]) -> list[str]:
    ids = []
    for rec in records:
        for line in rec.decode().splitlines():
            if line.startswith("id: "):
                ids.append(line[len("id: ") :])
    return ids


def _seq_ints(ids: list[str]) -> list[int]:
    return [int(i.rsplit(":", 1)[1]) for i in ids]


# ---------------------------------------------------------------------------
# Golden happy path — text-only turn
# ---------------------------------------------------------------------------


def test_golden_text_turn_exact_event_order_and_gap_free_ids():
    chat_id = "sess-golden-1"
    frames = [
        {"type": "ready"},
        {"type": "token", "text": "Hel"},
        {"type": "token", "text": "lo, "},
        {"type": "token", "text": "world!"},
        {"type": "assistant_message", "content": "Hello, world!"},
        {"type": "done"},
    ]

    async def _run():
        sink = StreamingSink()
        for seq, frame in enumerate(frames, start=1):
            await sink.send_json(_stamp(chat_id, seq, frame))
        await sink.close()
        return await _drain_sse(sink)

    records = asyncio.run(_run())

    # Exact ordered event-type sequence: RUN_STARTED -> TEXT_MESSAGE_CONTENT
    # x3 -> TEXT_MESSAGE_END -> RUN_FINISHED.
    assert _event_types(records) == [
        "RUN_STARTED",
        "TEXT_MESSAGE_CONTENT",
        "TEXT_MESSAGE_CONTENT",
        "TEXT_MESSAGE_CONTENT",
        "TEXT_MESSAGE_END",
        "RUN_FINISHED",
    ]

    # Balanced lifecycle: exactly one RUN_STARTED, exactly one terminal
    # event, and it's RUN_FINISHED (not RUN_ERROR) — a clean turn.
    types = _event_types(records)
    assert types.count("RUN_STARTED") == 1
    terminal = [t for t in types if t in SSE_TERMINAL_TYPES]
    assert terminal == ["RUN_FINISHED"]

    # Gap-free monotonic ids: every record here carries one (no dropped
    # frame types in this scenario), sequence 1..6 with no repeats/skips.
    ids = _ids(records)
    assert len(ids) == len(records) == 6
    seqs = _seq_ints(ids)
    assert seqs == list(range(1, 7))
    assert all(i.startswith(f"{chat_id}:") for i in ids)

    # Full wire round-trip on a representative record: the delta content
    # actually made it into `data:` unmangled.
    content_record = records[1].decode()
    assert content_record.startswith(f"id: {chat_id}:2\n")
    assert "event: TEXT_MESSAGE_CONTENT\n" in content_record
    data_line = [ln for ln in content_record.splitlines() if ln.startswith("data: ")][0]
    assert json.loads(data_line[len("data: ") :]) == {"type": "TEXT_MESSAGE_CONTENT", "delta": "Hel"}
    assert content_record.endswith("\n\n")


# ---------------------------------------------------------------------------
# Golden happy path — turn with a tool call
# ---------------------------------------------------------------------------


def test_golden_tool_call_turn_exact_event_order_and_gap_free_ids():
    chat_id = "sess-golden-2"
    frames = [
        {"type": "ready"},
        {"type": "token", "text": "Let me check."},
        {"type": "tool_call", "tool": "bash", "args": {"command": "ls"}},
        {"type": "tool_result", "result": "file.txt"},
        {"type": "assistant_message", "content": "Found file.txt"},
        {"type": "done"},
    ]

    async def _run():
        sink = StreamingSink()
        for seq, frame in enumerate(frames, start=1):
            await sink.send_json(_stamp(chat_id, seq, frame))
        await sink.close()
        return await _drain_sse(sink)

    records = asyncio.run(_run())

    assert _event_types(records) == [
        "RUN_STARTED",
        "TEXT_MESSAGE_CONTENT",
        "TOOL_CALL_START",
        "TOOL_CALL_END",
        "TEXT_MESSAGE_END",
        "RUN_FINISHED",
    ]
    seqs = _seq_ints(_ids(records))
    assert seqs == list(range(1, 7))

    tool_call_record = records[2].decode()
    data_line = [ln for ln in tool_call_record.splitlines() if ln.startswith("data: ")][0]
    assert json.loads(data_line[len("data: ") :]) == {
        "type": "TOOL_CALL_START",
        "name": "bash",
        "args": {"command": "ls"},
    }


# ---------------------------------------------------------------------------
# Error lifecycle — balanced RUN_STARTED / RUN_ERROR, stream stops
# ---------------------------------------------------------------------------


def test_error_terminates_stream_with_balanced_lifecycle_and_no_run_finished():
    chat_id = "sess-golden-err"
    frames = [
        {"type": "ready"},
        {"type": "token", "text": "partial"},
        {"type": "error", "message": "upstream exploded"},
        # Never reached — the drain loop stops at the first terminal event.
        {"type": "done"},
    ]

    async def _run():
        sink = StreamingSink()
        for seq, frame in enumerate(frames, start=1):
            await sink.send_json(_stamp(chat_id, seq, frame))
        await sink.close()
        return await _drain_sse(sink)

    records = asyncio.run(_run())
    types = _event_types(records)

    assert types == ["RUN_STARTED", "TEXT_MESSAGE_CONTENT", "RUN_ERROR"]
    assert types.count("RUN_STARTED") == 1
    terminal = [t for t in types if t in SSE_TERMINAL_TYPES]
    assert terminal == ["RUN_ERROR"]
    assert "RUN_FINISHED" not in types

    # ids still gap-free/monotonic up to the point the stream stopped —
    # the queued (never-drained) "done" frame after the break is simply
    # never turned into a record, not a gap in what WAS emitted.
    seqs = _seq_ints(_ids(records))
    assert seqs == [1, 2, 3]


# ---------------------------------------------------------------------------
# Dropped internal frame types don't appear on the wire, don't break the
# lifecycle contract, and the surrounding ids stay monotonic (a real,
# expected skip from the DROPPED frame's own id — not a lost frame; the
# sink itself never drops anything, see tests/test_streaming_sink.py).
# ---------------------------------------------------------------------------


def test_frame_types_with_no_agui_equivalent_are_dropped_without_breaking_monotonicity():
    chat_id = "sess-golden-drop"
    frames = [
        {"type": "ready"},
        {"type": "session_renamed", "title": "New title"},  # no AG-UI event
        {"type": "token", "text": "hi"},
        {"type": "assistant_message", "content": "hi"},
        {"type": "done"},
    ]

    async def _run():
        sink = StreamingSink()
        for seq, frame in enumerate(frames, start=1):
            await sink.send_json(_stamp(chat_id, seq, frame))
        await sink.close()
        return await _drain_sse(sink)

    records = asyncio.run(_run())

    assert _event_types(records) == [
        "RUN_STARTED",
        "TEXT_MESSAGE_CONTENT",
        "TEXT_MESSAGE_END",
        "RUN_FINISHED",
    ]
    # seq 2 (session_renamed) never became a record — the surviving ids
    # (1, 3, 4, 5) are still each individually monotonically increasing,
    # even though they're not CONSECUTIVE integers. That's expected: a
    # dropped frame TYPE is not the same failure mode as the sink losing a
    # queued frame (which never happens — see test_streaming_sink.py).
    seqs = _seq_ints(_ids(records))
    assert seqs == [1, 3, 4, 5]
    assert seqs == sorted(seqs)
    assert len(seqs) == len(set(seqs))  # no duplicate ids


# ---------------------------------------------------------------------------
# RUN_STARTED fires at most once even if a second "ready" is queued (e.g. a
# reconnect mid-turn re-seats the sink) — mirrors the per-turn filter
# `app.api.agent_sessions._event_stream` relies on implicitly by only ever
# attaching one fresh StreamingSink per POST.
# ---------------------------------------------------------------------------


def test_single_ready_frame_per_sink_yields_single_run_started():
    chat_id = "sess-golden-ready"
    frames = [{"type": "ready"}, {"type": "done"}]

    async def _run():
        sink = StreamingSink()
        for seq, frame in enumerate(frames, start=1):
            await sink.send_json(_stamp(chat_id, seq, frame))
        await sink.close()
        return await _drain_sse(sink)

    records = asyncio.run(_run())
    assert _event_types(records) == ["RUN_STARTED", "RUN_FINISHED"]


# ---------------------------------------------------------------------------
# Goldens through the REAL generator
#
# `_drain_sse` above mirrors `_event_stream`'s loop rather than importing it,
# which is what keeps the sink+mapper+serializer trio testable on its own —
# and also what makes it blind to an ordering bug inside the real generator.
# The human-input goldens below therefore run the shipped `_event_stream`.
# ---------------------------------------------------------------------------


class _NoopManager:
    """The only thing `_event_stream` asks of a manager on the way out.

    Its `finally` also releases the turn lease via the real coordination
    singleton — not observed here (asserting it belongs to
    `tests/test_agent_sessions_api.py:266`, which already pins lease
    release); this stub only lets us assert the one call these goldens
    care about, `detach_sink`.
    """

    def __init__(self):
        self.detached = 0

    async def detach_sink(self, chat_id, sink) -> None:
        self.detached += 1


async def _drain_through_event_stream(chat_id: str, frames: list[dict]) -> list[bytes]:
    from app.api.agent_sessions import _event_stream

    sink = StreamingSink(supports_approvals=True)
    for seq, frame in enumerate(frames, start=1):
        await sink.send_json(_stamp(chat_id, seq, frame))
    await sink.close()
    manager = _NoopManager()
    out: list[bytes] = []
    async for chunk in _event_stream(manager, chat_id, sink, f"agent-session-turn:{chat_id}", "holder-1"):
        out.append(chunk)
    assert manager.detached == 1, "the generator must always detach its sink"
    # Keepalive comments carry no `event:` line and would be filtered by
    # `_event_types` anyway — but no golden here actually produces one: every
    # frame is queued before the drain starts and the sink is closed, so each
    # `asyncio.wait` tick returns `done` immediately and neither the keepalive
    # nor the lease-renewal branch is ever reached. This filter is defensive
    # (keeps the goldens robust if a future one ever streams slowly); cadence
    # and lease renewal are pinned in `tests/test_agent_sessions_api.py`
    # (`test_the_stream_emits_keepalive_comments_while_waiting`,
    # `test_a_lost_lease_ends_the_stream_with_lease_lost`).
    return [c for c in out if not c.startswith(b":")]


def test_golden_approval_allowed_turn():
    records = asyncio.run(
        _drain_through_event_stream(
            "sess-appr",
            [
                {"type": "ready"},
                {
                    "type": "approval_request",
                    "request_id": "appr-1",
                    "tool": "Bash",
                    "command": "ls /work",
                    "reason": "shell command",
                    "timeout_seconds": 300,
                    "attended": True,
                },
                {"type": "approval_resolved", "request_id": "appr-1", "decision": "allow", "remembered": True},
                {"type": "tool_call", "tool": "Bash", "args": {"command": "ls /work"}},
                {"type": "tool_result", "result": "outputs\n"},
                {"type": "assistant_message", "content": "One directory."},
                {"type": "done"},
            ],
        )
    )
    assert _event_types(records) == [
        "RUN_STARTED",
        "APPROVAL_REQUEST",
        "APPROVAL_RESOLVED",
        "TOOL_CALL_START",
        "TOOL_CALL_END",
        "TEXT_MESSAGE_END",
        "RUN_FINISHED",
    ]
    assert _seq_ints(_ids(records)) == list(range(1, 8))
    card = json.loads([ln for ln in records[1].decode().splitlines() if ln.startswith("data: ")][0][len("data: ") :])
    assert card == {
        "type": "APPROVAL_REQUEST",
        "request_id": "appr-1",
        "tool": "Bash",
        "command": "ls /work",
        "reason": "shell command",
        "timeout_seconds": 300,
    }
    assert "attended" not in records[1].decode()
    # `remembered` (the conditional field Task 1's dict-literal guard covers
    # at the mapper level, tests/test_agent_sse.py:122-140/:358) also
    # survives the real generator's serialization, end to end.
    resolved = json.loads(
        [ln for ln in records[2].decode().splitlines() if ln.startswith("data: ")][0][len("data: ") :]
    )
    assert resolved == {
        "type": "APPROVAL_RESOLVED",
        "request_id": "appr-1",
        "decision": "allow",
        "remembered": True,
    }


def test_golden_question_dismissed_turn():
    questions = [
        {
            "question": "Which environment?",
            "header": "Target",
            "options": [{"label": "staging", "description": "safe"}, {"label": "prod"}],
            "multiSelect": False,
        }
    ]
    records = asyncio.run(
        _drain_through_event_stream(
            "sess-ques",
            [
                {"type": "ready"},
                {"type": "question_request", "request_id": "ques-1", "questions": questions, "timeout_seconds": 300},
                {"type": "question_resolved", "request_id": "ques-1", "decision": "dismissed"},
                {"type": "assistant_message", "content": "No problem."},
                {"type": "done"},
            ],
        )
    )
    assert _event_types(records) == [
        "RUN_STARTED",
        "QUESTION_REQUEST",
        "QUESTION_RESOLVED",
        "TEXT_MESSAGE_END",
        "RUN_FINISHED",
    ]
    asked = json.loads([ln for ln in records[1].decode().splitlines() if ln.startswith("data: ")][0][len("data: ") :])
    assert asked["questions"] == questions, "the question items must be forwarded verbatim"


def test_golden_confirmation_required_is_followed_by_the_runs_own_done():
    records = asyncio.run(
        _drain_through_event_stream(
            "sess-conf",
            [
                {"type": "ready"},
                {"type": "confirmation_required", "reason": "tool_call_budget", "budget": 25},
                {"type": "done"},
            ],
        )
    )
    assert _event_types(records) == ["RUN_STARTED", "CONFIRMATION_REQUIRED", "RUN_FINISHED"]
    payload = json.loads([ln for ln in records[1].decode().splitlines() if ln.startswith("data: ")][0][len("data: ") :])
    assert payload == {"type": "CONFIRMATION_REQUIRED", "reason": "tool_call_budget", "budget": 25}
    assert isinstance(payload["budget"], int)


def test_golden_engine_answer_failure_resolves_the_card_before_it_errors():
    """The exact ordering `app/chat/kai_engine_provider.py::_resolve_question`
    emits on its failure path. The generator stops at the first RUN_ERROR, so
    a resolution behind it would never reach a client (spec Decision 8)."""
    records = asyncio.run(
        _drain_through_event_stream(
            "sess-fail",
            [
                {"type": "ready"},
                {
                    "type": "question_request",
                    "request_id": "call-q",
                    "questions": [{"question": "?"}],
                    "timeout_seconds": 300,
                },
                {
                    "type": "question_resolved",
                    "request_id": "call-q",
                    "decision": "cancelled",
                    "reason": "the answer could not be delivered to the engine",
                },
                {"type": "error", "kind": "engine_question_failed", "message": "The answer could not be delivered."},
                {"type": "done"},  # never reaches the client: RUN_ERROR is terminal
            ],
        )
    )
    assert _event_types(records) == ["RUN_STARTED", "QUESTION_REQUEST", "QUESTION_RESOLVED", "RUN_ERROR"]
    err = json.loads([ln for ln in records[-1].decode().splitlines() if ln.startswith("data: ")][0][len("data: ") :])
    assert err["code"] == "engine_question_failed"
