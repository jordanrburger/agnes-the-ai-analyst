"""Per-user session status stream — derivation, artifact, transport.

Covers `app/chat/session_status.py` (pure derivation + coordination
publish/read), the `ChatManager` call sites that publish on every state
change, and the two HTTP/WS surfaces (`POST /api/chat/status/ticket`,
`WS /api/chat/status/stream`) plus the `status` field on the sessions list.
"""

from __future__ import annotations

import json

import pytest

from app.chat.session_status import (
    STATUS_KV_PREFIX,
    build_status,
    counts_toward_cap,
    derive_state,
    publish_session_status,
    read_session_status,
    session_counts_toward_cap,
    status_channel,
)
from app.coordination.factory import reset_coordination_for_tests


@pytest.fixture(autouse=True)
def _reset_coordination():
    reset_coordination_for_tests()
    yield
    reset_coordination_for_tests()


class _Live:
    """The three `LiveSession` attributes `derive_state` reads."""

    def __init__(self, *, approvals=None, questions=None, in_flight=False, turn_id=None, chat_id="c1"):
        self.chat_id = chat_id
        self.pending_approvals = approvals or {}
        self.pending_questions = questions or {}
        self.turn_in_flight = in_flight
        self.turn_id = turn_id


# ---------------------------------------------------------------------------
# derive_state / build_status
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("live", "expected"),
    [
        (_Live(), "idle"),
        (_Live(in_flight=True), "running"),
        (_Live(questions={"q": {}}), "awaiting_answer"),
        (_Live(questions={"q": {}}, in_flight=True), "awaiting_answer"),
        (_Live(approvals={"a": {}}), "awaiting_approval"),
        (_Live(approvals={"a": {}}, in_flight=True), "awaiting_approval"),
        # Approvals outrank questions.
        (_Live(approvals={"a": {}}, questions={"q": {}}, in_flight=True), "awaiting_approval"),
    ],
)
def test_derive_state_priority(live, expected):
    assert derive_state(live) == expected


# ---------------------------------------------------------------------------
# counts_toward_cap / session_counts_toward_cap (TEAG-214 / #2833)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("state", "expected"),
    [
        ("running", True),
        ("awaiting_approval", True),  # deliberately left counting — see the plan doc
        ("awaiting_answer", False),
        ("idle", False),
    ],
)
def test_counts_toward_cap(state, expected):
    assert counts_toward_cap(state) is expected


def test_session_counts_toward_cap_local_session_uses_derive_state():
    # A turn ran and ended: idle for real, not "never started one".
    assert session_counts_toward_cap("c1", _Live(turn_id="t-1")) is False
    assert session_counts_toward_cap("c1", _Live(turn_id="t-1", in_flight=True)) is True
    assert session_counts_toward_cap("c1", _Live(turn_id="t-1", questions={"q": {}})) is False
    assert session_counts_toward_cap("c1", _Live(turn_id="t-1", approvals={"a": {}})) is True


def test_session_counts_toward_cap_never_turned_session_still_counts():
    """`turn_id is None` means no turn has ever run — indistinguishable from
    `idle` by `derive_state()` alone, but a brand-new session must keep
    holding its slot exactly as it always has (this ticket only exempts a
    conversation that finished a turn or is waiting on one)."""
    assert session_counts_toward_cap("c1", _Live(turn_id=None)) is True


def test_session_counts_toward_cap_foreign_session_reads_the_status_snapshot():
    # No snapshot yet is, in practice, a never-turned session (any turn
    # publishes one and it outlives any live lease) — same rule as the local
    # turn_id-is-None branch: it counts.
    assert session_counts_toward_cap("chat-a", None) is True

    publish_session_status(
        "u@x", {"chat_id": "chat-a", "state": "running", "outcome": None, "turn_id": "t-1", "at": "x"}
    )
    assert session_counts_toward_cap("chat-a", None) is True

    publish_session_status(
        "u@x", {"chat_id": "chat-a", "state": "idle", "outcome": "completed", "turn_id": "t-1", "at": "y"}
    )
    assert session_counts_toward_cap("chat-a", None) is False


def test_build_status_shape_and_outcome_only_when_idle():
    live = _Live(in_flight=True, turn_id="t-1", chat_id="chat-a")
    payload = build_status(live, outcome="completed")
    assert set(payload) == {"chat_id", "state", "outcome", "turn_id", "at"}
    assert payload["chat_id"] == "chat-a"
    assert payload["state"] == "running"
    # Outcome is meaningless while a turn is live — dropped, never echoed.
    assert payload["outcome"] is None
    assert payload["turn_id"] == "t-1"
    assert payload["at"].endswith("+00:00")

    idle = build_status(_Live(turn_id="t-1"), outcome="error")
    assert idle["state"] == "idle"
    assert idle["outcome"] == "error"


def test_build_status_at_is_iso_utc():
    from datetime import datetime

    payload = build_status(_Live(), outcome=None)
    parsed = datetime.fromisoformat(payload["at"])
    assert parsed.tzinfo is not None
    assert parsed.utcoffset().total_seconds() == 0


# ---------------------------------------------------------------------------
# publish_session_status / read_session_status
# ---------------------------------------------------------------------------


def test_publish_writes_channel_and_kv():
    from app.coordination.factory import coordination

    seen: list[str] = []
    unsubscribe = coordination().subscribe(status_channel("a@example.com"), seen.append)
    try:
        payload = build_status(_Live(in_flight=True, chat_id="chat-a", turn_id="t-9"), outcome=None)
        publish_session_status("a@example.com", payload)
    finally:
        unsubscribe()

    assert len(seen) == 1
    frame = json.loads(seen[0])
    assert frame["type"] == "session_status"
    assert frame["chat_id"] == "chat-a"
    assert frame["state"] == "running"

    # KV snapshot carries the frame WITHOUT the envelope type.
    snapshot = read_session_status("chat-a")
    assert snapshot == payload
    assert "type" not in snapshot
    assert coordination().kv_get(f"{STATUS_KV_PREFIX}chat-a") is not None


def test_publish_is_fail_soft_when_coordination_is_down(monkeypatch, caplog):
    from app.coordination.base import CoordinationUnavailable
    from app.coordination.factory import coordination

    backend = coordination()

    def _boom(*_a, **_kw):
        raise CoordinationUnavailable("redis blip")

    monkeypatch.setattr(backend, "publish", _boom)
    monkeypatch.setattr(backend, "kv_set", _boom)

    # Must not raise into the producer — and must SAY it did not deliver, so
    # the manager's change detection does not retire a pair that never left.
    assert publish_session_status("a@example.com", build_status(_Live(chat_id="chat-a"), outcome="completed")) is False


def test_publish_reports_success_only_when_both_writes_land(monkeypatch):
    from app.coordination.base import CoordinationUnavailable
    from app.coordination.factory import coordination

    payload = build_status(_Live(chat_id="chat-b"), outcome="completed")
    assert publish_session_status("b@example.com", payload) is True

    backend = coordination()

    def _boom(*_a, **_kw):
        raise CoordinationUnavailable("kv down")

    # The snapshot is written first and its failure short-circuits: nothing is
    # fanned out, so a retry cannot hand a browser the same transition twice.
    delivered: list[str] = []
    monkeypatch.setattr(backend, "publish", lambda _ch, msg: delivered.append(msg))
    monkeypatch.setattr(backend, "kv_set", _boom)
    assert publish_session_status("b@example.com", payload) is False
    assert delivered == []


def test_read_session_status_tolerates_missing_and_garbage():
    from app.coordination.base import CoordinationUnavailable
    from app.coordination.factory import coordination

    assert read_session_status("nope") is None

    coordination().kv_set(f"{STATUS_KV_PREFIX}garbage", "{not json", ttl_s=60)
    assert read_session_status("garbage") is None

    coordination().kv_set(f"{STATUS_KV_PREFIX}notadict", '"a string"', ttl_s=60)
    assert read_session_status("notadict") is None

    class _Down:
        def kv_get(self, _key):
            raise CoordinationUnavailable("redis blip")

    import app.chat.session_status as mod

    orig = mod.coordination
    try:
        mod.coordination = lambda: _Down()
        assert read_session_status("chat-a") is None
    finally:
        mod.coordination = orig


def test_status_channel_is_per_user():
    assert status_channel("a@example.com") == "chat-status:a@example.com"
    assert status_channel("b@example.com") != status_channel("a@example.com")


# ---------------------------------------------------------------------------
# ChatManager call sites — every place the status can change
# ---------------------------------------------------------------------------


@pytest.fixture
def manager(tmp_path):
    """A ChatManager over an in-memory system DB and a stub provider.

    Mirrors `tests/test_chat_manager.py`'s fixture — the native provider is
    pinned because this suite asserts on runner frames driven by FakeHandle.
    """
    from unittest.mock import AsyncMock, MagicMock

    import duckdb

    from app.chat.config import ChatConfig
    from app.chat.manager import ChatManager
    from app.chat.persistence import ChatRepository
    from app.chat.workdir import WorkdirManager
    from src.db import _ensure_schema

    conn = duckdb.connect(":memory:")
    _ensure_schema(conn)
    repo = ChatRepository(conn)
    bundled = tmp_path / "bundled"
    bundled.mkdir()
    (bundled / "CLAUDE.md").write_text("d")
    workdir_mgr = WorkdirManager(
        data_dir=tmp_path / "data",
        repo=repo,
        bundled_template_dir=bundled,
        server_url="https://example",
        agnes_version="0.55.0",
        get_marketplace_sha=lambda: "sha-1",
        get_template_status=lambda: None,
    )
    provider = MagicMock()
    provider.spawn = AsyncMock()
    return ChatManager(
        provider=provider,
        workdir_mgr=workdir_mgr,
        repo=repo,
        config=ChatConfig(enabled=True, concurrency_per_user=2, provider="docker"),
    )


def _attach_live(mgr, chat_id: str, user_email: str, sink):
    """Insert an ACTIVE LiveSession backed by a FakeHandle (emit/readline)."""
    from datetime import UTC, datetime

    from app.chat.manager import LiveSession, SinkEntry
    from app.chat.types import SessionState, Surface
    from tests.chat_fakes import FakeHandle

    live = LiveSession(
        chat_id=chat_id,
        user_email=user_email,
        state=SessionState.ACTIVE,
        handle=FakeHandle(),
        started_at=datetime.now(UTC),
        last_activity=datetime.now(UTC),
        surface=Surface.WEB.value,
        sinks=[SinkEntry(participant_email=user_email, sink=sink)],
    )
    mgr._live[chat_id] = live
    return live


def _subscribe(user_email: str) -> list[dict]:
    """Collect every status frame published for ``user_email``.

    The memory coordination backend delivers synchronously in the
    publisher's own call stack, so the list is current the moment the
    publishing code returns.
    """
    from app.coordination.factory import coordination

    seen: list[dict] = []
    coordination().subscribe(status_channel(user_email), lambda raw: seen.append(json.loads(raw)))
    return seen


def _pairs(seen: list[dict]) -> list[tuple]:
    return [(f["state"], f["outcome"]) for f in seen]


async def _run_pump(mgr, live, emit: list[dict], *, until):
    """Emit ``emit`` through the runner's stdout and pump until ``until()``.

    Waits for the pump to go quiescent before cancelling it. ``until()``
    alone is not a safe stopping point: every predicate these tests pass
    observes session state that ``ChatManager._pump_frames`` sets EARLY in
    its loop body — a card is registered in ``pending_approvals`` /
    ``pending_questions`` before the fan-out it then awaits ("REGISTER
    BEFORE PUBLISH", app/chat/manager.py) — while the status publish this
    module asserts on is the LAST thing that body does. So the predicate
    goes true with the publish still pending, and cancelling right there
    can pre-empt it: the subscriber sees nothing and the test fails
    ``assert [] == [(...)]``. On an unloaded machine the pump happens to
    finish the body within one 0.01s poll tick and the window never opens,
    which is why this only ever failed on a contended CI runner.

    ``pump_parked`` closes it by describing the pump's actual position —
    queue drained and the loop back to awaiting its next line — rather than
    waiting a guessed amount of time for it to get there.
    """
    import asyncio

    from tests.chat_fakes import _wait_until

    pump = asyncio.create_task(mgr._pump_subprocess_to_ws(live))
    for frame in emit:
        live.handle.emit(frame)
    await _wait_until(until)
    await _wait_until(lambda: pump.done() or live.handle.pump_parked)
    pump.cancel()
    try:
        await pump
    except asyncio.CancelledError:
        pass


def test_user_message_publishes_running(manager):
    import asyncio

    from app.chat.types import Surface
    from tests.chat_fakes import FakeWS

    async def _run():
        s = await manager.create_session(user_email="u@x", surface=Surface.WEB)
        live = _attach_live(manager, s.id, "u@x", FakeWS())
        seen = _subscribe("u@x")

        await manager.send_user_message(s.id, "hello")

        assert _pairs(seen) == [("running", None)]
        assert seen[0]["type"] == "session_status"
        assert seen[0]["chat_id"] == s.id
        assert seen[0]["turn_id"] == live.turn_id

    asyncio.run(_run())


def test_approval_request_then_resolved_moves_awaiting_and_back(manager):
    import asyncio

    from app.chat.types import Surface
    from tests.chat_fakes import FakeWS

    async def _run():
        s = await manager.create_session(user_email="u@x", surface=Surface.WEB)
        live = _attach_live(manager, s.id, "u@x", FakeWS())
        await manager.send_user_message(s.id, "hello")
        seen = _subscribe("u@x")

        await _run_pump(
            manager,
            live,
            [{"type": "approval_request", "request_id": "a1", "tool": "Bash", "timeout_seconds": 300}],
            # `live.pending_approvals` is mutated before the frame's fan-out
            # (`_broadcast`, which awaits — see its docstring); the status
            # publish itself only happens afterwards, once the frame's whole
            # handling block has run. Waiting on the dict alone races the
            # pump: the poller can observe the dict already populated and
            # return before `_publish_status` ran, so the pump then gets
            # cancelled with the frame it saw never actually published.
            # Wait on the thing under test instead.
            until=lambda: len(seen) >= 1,
        )
        assert _pairs(seen) == [("awaiting_approval", None)]

        await _run_pump(
            manager,
            live,
            [{"type": "approval_resolved", "request_id": "a1", "decision": "allow"}],
            until=lambda: len(seen) >= 2,
        )
        # Back to running: the turn never stopped being in flight.
        assert _pairs(seen) == [("awaiting_approval", None), ("running", None)]

    asyncio.run(_run())


def test_question_request_publishes_awaiting_answer(manager):
    import asyncio

    from app.chat.types import Surface
    from tests.chat_fakes import FakeWS

    async def _run():
        s = await manager.create_session(user_email="u@x", surface=Surface.WEB)
        live = _attach_live(manager, s.id, "u@x", FakeWS())
        await manager.send_user_message(s.id, "hello")
        seen = _subscribe("u@x")

        await _run_pump(
            manager,
            live,
            [{"type": "question_request", "request_id": "q1", "questions": []}],
            # See the analogous wait in
            # test_approval_request_then_resolved_moves_awaiting_and_back:
            # `live.pending_questions` is mutated before the status publish,
            # not after, so waiting on it races the pump's own cancellation.
            until=lambda: len(seen) >= 1,
        )
        assert _pairs(seen) == [("awaiting_answer", None)]

        await _run_pump(
            manager,
            live,
            [{"type": "question_resolved", "request_id": "q1", "decision": "answered"}],
            until=lambda: len(seen) >= 2,
        )
        assert _pairs(seen) == [("awaiting_answer", None), ("running", None)]

    asyncio.run(_run())


def test_assistant_message_then_done_publishes_exactly_one_idle(manager):
    """Both frames end the same turn; a consumer must see ONE idle frame."""
    import asyncio

    from app.chat.types import Surface
    from tests.chat_fakes import FakeWS

    async def _run():
        s = await manager.create_session(user_email="u@x", surface=Surface.WEB)
        live = _attach_live(manager, s.id, "u@x", FakeWS())
        await manager.send_user_message(s.id, "hello")
        seen = _subscribe("u@x")

        await _run_pump(
            manager,
            live,
            [{"type": "assistant_message", "content": "Hi"}, {"type": "done"}],
            until=lambda: not live.turn_in_flight,
        )
        # Give the trailing `done` a chance to produce a (suppressed) publish.
        await asyncio.sleep(0.05)

        assert _pairs(seen) == [("idle", "completed")]

    asyncio.run(_run())


def test_error_then_done_publishes_idle_error(manager):
    import asyncio

    from app.chat.types import Surface
    from tests.chat_fakes import FakeWS

    async def _run():
        s = await manager.create_session(user_email="u@x", surface=Surface.WEB)
        live = _attach_live(manager, s.id, "u@x", FakeWS())
        await manager.send_user_message(s.id, "hello")
        seen = _subscribe("u@x")

        await _run_pump(
            manager,
            live,
            [{"type": "error", "kind": "runner_failed"}, {"type": "done"}],
            until=lambda: not live.turn_in_flight,
        )
        assert _pairs(seen)[-1] == ("idle", "error")

    asyncio.run(_run())


def test_cancel_then_done_publishes_idle_cancelled(manager):
    import asyncio

    from app.chat.types import Surface
    from tests.chat_fakes import FakeWS

    async def _run():
        s = await manager.create_session(user_email="u@x", surface=Surface.WEB)
        live = _attach_live(manager, s.id, "u@x", FakeWS())
        await manager.send_user_message(s.id, "hello")
        seen = _subscribe("u@x")

        await manager.cancel(s.id)
        # The cancel itself changes nothing: the turn is still in flight
        # until the runner acknowledges with its own `done`.
        assert _pairs(seen) == []

        await _run_pump(manager, live, [{"type": "done"}], until=lambda: not live.turn_in_flight)
        assert _pairs(seen) == [("idle", "cancelled")]

    asyncio.run(_run())


def test_budget_stall_labels_the_turn_end(manager):
    import asyncio

    from app.chat.types import Surface
    from tests.chat_fakes import FakeWS

    async def _run():
        s = await manager.create_session(user_email="u@x", surface=Surface.WEB)
        live = _attach_live(manager, s.id, "u@x", FakeWS())
        await manager.send_user_message(s.id, "hello")
        seen = _subscribe("u@x")

        await _run_pump(
            manager,
            live,
            [{"type": "confirmation_required", "reason": "tool_budget"}, {"type": "done"}],
            until=lambda: not live.turn_in_flight,
        )
        assert _pairs(seen)[-1] == ("idle", "budget")

    asyncio.run(_run())


def test_next_turn_clears_the_previous_outcome(manager):
    import asyncio

    from app.chat.types import Surface
    from tests.chat_fakes import FakeWS

    async def _run():
        s = await manager.create_session(user_email="u@x", surface=Surface.WEB)
        live = _attach_live(manager, s.id, "u@x", FakeWS())
        await manager.send_user_message(s.id, "one")
        await manager.cancel(s.id)
        await _run_pump(manager, live, [{"type": "done"}], until=lambda: not live.turn_in_flight)

        seen = _subscribe("u@x")
        await manager.send_user_message(s.id, "two")
        await _run_pump(
            manager,
            live,
            [{"type": "assistant_message", "content": "Hi"}, {"type": "done"}],
            until=lambda: not live.turn_in_flight,
        )
        assert _pairs(seen) == [("running", None), ("idle", "completed")]

    asyncio.run(_run())


def test_kv_snapshot_holds_the_last_payload(manager):
    import asyncio

    from app.chat.types import Surface
    from tests.chat_fakes import FakeWS

    async def _run():
        s = await manager.create_session(user_email="u@x", surface=Surface.WEB)
        live = _attach_live(manager, s.id, "u@x", FakeWS())

        assert read_session_status(s.id) is None

        await manager.send_user_message(s.id, "hello")
        assert read_session_status(s.id)["state"] == "running"

        await _run_pump(
            manager,
            live,
            [{"type": "assistant_message", "content": "Hi"}, {"type": "done"}],
            until=lambda: not live.turn_in_flight,
        )
        snapshot = read_session_status(s.id)
        assert snapshot["state"] == "idle"
        assert snapshot["outcome"] == "completed"
        assert snapshot["chat_id"] == s.id

    asyncio.run(_run())


def test_a_dead_runner_stops_the_row_pulsing(manager):
    """A turn torn down without a `done` still lands at idle/error."""
    import asyncio

    from app.chat.types import Surface
    from tests.chat_fakes import FakeWS

    async def _run():
        s = await manager.create_session(user_email="u@x", surface=Surface.WEB)
        live = _attach_live(manager, s.id, "u@x", FakeWS())
        await manager.send_user_message(s.id, "hello")
        seen = _subscribe("u@x")

        manager._partial_save(live, reason="shutdown")

        assert _pairs(seen) == [("idle", "error")]

    asyncio.run(_run())


def test_a_dropped_publish_is_retried_by_the_next_frame_with_the_same_pair(manager, monkeypatch):
    """Review finding on #2564: `last_published_status` used to advance BEFORE the
    writes, so an idle/completed publish dropped by a coordination outage was
    treated as delivered and the `done` right behind the `assistant_message`
    — the same pair — was suppressed. The stale `running` snapshot then stood
    for its whole TTL and no completion ever reached a browser. Now the pair is
    recorded only once the writes land, so `done` retries it; and once it has
    landed, a later call with the same pair is still a no-op (no duplicate)."""
    import asyncio

    from app.chat.types import Surface
    from app.coordination.base import CoordinationUnavailable
    from app.coordination.factory import coordination
    from tests.chat_fakes import FakeWS

    async def _run():
        s = await manager.create_session(user_email="u@x", surface=Surface.WEB)
        seen = _subscribe("u@x")
        live = _attach_live(manager, s.id, "u@x", FakeWS())
        await manager.send_user_message(s.id, "hello")
        assert [f["state"] for f in seen] == ["running"]
        assert live.last_published_status == ("running", None)

        backend = coordination()
        real_publish, real_kv_set = backend.publish, backend.kv_set

        def _boom(*_a, **_kw):
            raise CoordinationUnavailable("redis blip")

        # Outage exactly while the turn ends: the idle/completed publish is lost.
        monkeypatch.setattr(backend, "publish", _boom)
        monkeypatch.setattr(backend, "kv_set", _boom)
        await _run_pump(
            manager,
            live,
            [{"type": "assistant_message", "content": "Hi"}],
            until=lambda: not live.turn_in_flight,
        )
        assert not live.turn_in_flight
        assert [f["state"] for f in seen] == ["running"], "nothing could be delivered during the outage"
        assert live.last_published_status == ("running", None), "a dropped publish must not be recorded as sent"
        assert read_session_status(s.id)["state"] == "running"

        # Backend back: the `done` frame carries the same (idle, completed) pair
        # and must now get through — exactly once.
        monkeypatch.setattr(backend, "publish", real_publish)
        monkeypatch.setattr(backend, "kv_set", real_kv_set)
        await _run_pump(
            manager, live, [{"type": "done"}], until=lambda: live.last_published_status == ("idle", "completed")
        )
        idle = [f for f in seen if f["state"] == "idle"]
        assert [f["outcome"] for f in idle] == ["completed"]
        assert read_session_status(s.id)["state"] == "idle"

        # Delivered pairs stay suppressed: a further no-op frame adds nothing.
        manager._publish_status(live)
        assert len([f for f in seen if f["state"] == "idle"]) == 1

    asyncio.run(_run())


def test_a_retry_after_a_partial_failure_resends_the_identical_payload(manager, monkeypatch):
    """Snapshot stored, fan-out dropped: the retry must carry the SAME payload
    (same ``at``), so a browser that did get the first copy sees a byte-identical
    duplicate it dedups — not a second transition with a fresh timestamp that
    would re-light a "done" tick the reader had already cleared."""
    import asyncio

    from app.chat.types import Surface
    from app.coordination.base import CoordinationUnavailable
    from app.coordination.factory import coordination
    from tests.chat_fakes import FakeWS

    async def _run():
        s = await manager.create_session(user_email="u@x", surface=Surface.WEB)
        seen = _subscribe("u@x")
        live = _attach_live(manager, s.id, "u@x", FakeWS())
        await manager.send_user_message(s.id, "hello")
        assert [f["state"] for f in seen] == ["running"]

        backend = coordination()
        real_publish = backend.publish

        def _boom(*_a, **_kw):
            raise CoordinationUnavailable("pub/sub blip")

        monkeypatch.setattr(backend, "publish", _boom)
        await _run_pump(
            manager,
            live,
            [{"type": "assistant_message", "content": "Hi"}],
            until=lambda: not live.turn_in_flight,
        )
        stored = read_session_status(s.id)
        assert stored["state"] == "idle", "the snapshot landed even though the fan-out did not"
        assert live.last_published_status == ("running", None)
        assert live.pending_status_payload is not None
        assert live.pending_status_payload["at"] == stored["at"]

        monkeypatch.setattr(backend, "publish", real_publish)
        await _run_pump(
            manager, live, [{"type": "done"}], until=lambda: live.last_published_status == ("idle", "completed")
        )
        idle = [f for f in seen if f["state"] == "idle"]
        assert len(idle) == 1
        assert idle[0]["at"] == stored["at"], "the retry re-sent the retained payload, not a re-stamped one"
        assert live.pending_status_payload is None

    asyncio.run(_run())


def test_a_stale_undelivered_idle_never_hides_or_relabels_the_next_turn(manager, monkeypatch):
    """Turn A's idle snapshot lands but its fan-out drops, so the last DELIVERED
    pair is still ``running``. Turn B then starts on a healthy backend: its
    ``running`` equals that pair, yet the snapshot says idle — it must publish
    (fresh ``turn_id``), not return early; and when B completes, its idle frame
    must carry B's identity, never A's retained payload."""
    import asyncio

    from app.chat.types import Surface
    from app.coordination.base import CoordinationUnavailable
    from app.coordination.factory import coordination
    from tests.chat_fakes import FakeWS

    async def _run():
        s = await manager.create_session(user_email="u@x", surface=Surface.WEB)
        seen = _subscribe("u@x")
        live = _attach_live(manager, s.id, "u@x", FakeWS())
        await manager.send_user_message(s.id, "turn A")
        turn_a = live.turn_id
        assert [f["state"] for f in seen] == ["running"]

        backend = coordination()
        real_publish = backend.publish

        def _boom(*_a, **_kw):
            raise CoordinationUnavailable("pub/sub blip")

        # A ends during a fan-out outage: snapshot idle, nothing delivered.
        monkeypatch.setattr(backend, "publish", _boom)
        await _run_pump(
            manager,
            live,
            [{"type": "assistant_message", "content": "A"}, {"type": "done"}],
            until=lambda: not live.turn_in_flight,
        )
        stale = live.pending_status_payload
        assert stale is not None and stale["turn_id"] == turn_a
        assert read_session_status(s.id)["state"] == "idle"
        assert live.last_published_status == ("running", None)

        # B starts, backend healthy: `running` must go out again (the snapshot
        # said idle) and carry B's turn, and the stale A payload is dropped.
        monkeypatch.setattr(backend, "publish", real_publish)
        await manager.send_user_message(s.id, "turn B")
        turn_b = live.turn_id
        assert turn_b != turn_a
        running = [f for f in seen if f["state"] == "running"]
        assert len(running) == 2 and running[-1]["turn_id"] == turn_b
        assert read_session_status(s.id)["state"] == "running"
        assert live.pending_status_payload is None

        await _run_pump(
            manager,
            live,
            [{"type": "assistant_message", "content": "B"}, {"type": "done"}],
            until=lambda: live.last_published_status == ("idle", "completed"),
        )
        idle = [f for f in seen if f["state"] == "idle"]
        assert len(idle) == 1
        assert idle[0]["turn_id"] == turn_b, "B's completion must not reuse A's undelivered payload"
        assert idle[0]["at"] > stale["at"]

    asyncio.run(_run())


def test_publish_never_raises_into_the_caller(manager, monkeypatch):
    """A broken coordination backend costs a rail icon, never the turn."""
    import asyncio

    import app.chat.manager as mgr_mod
    from app.chat.types import Surface
    from tests.chat_fakes import FakeWS

    def _boom(*_a, **_kw):
        raise RuntimeError("backend exploded")

    monkeypatch.setattr(mgr_mod, "publish_session_status", _boom)

    async def _run():
        s = await manager.create_session(user_email="u@x", surface=Surface.WEB)
        live = _attach_live(manager, s.id, "u@x", FakeWS())
        await manager.send_user_message(s.id, "hello")
        await _run_pump(
            manager,
            live,
            [{"type": "assistant_message", "content": "Hi"}, {"type": "done"}],
            until=lambda: not live.turn_in_flight,
        )
        assert not live.turn_in_flight

    asyncio.run(_run())


# ---------------------------------------------------------------------------
# HTTP + WebSocket surface — app/api/chat.py
# ---------------------------------------------------------------------------


@pytest.fixture
def status_client():
    """A TestClient over the real chat router with a fake sandbox provider."""
    from fastapi.testclient import TestClient

    from tests.test_chat_api import _make_app_with_fake_provider

    return TestClient(_make_app_with_fake_provider())


def test_status_ticket_returns_201_with_ws_url(status_client):
    r = status_client.post("/api/chat/status/ticket")

    assert r.status_code == 201, r.text
    body = r.json()
    assert set(body) == {"ws_ticket", "ws_url"}
    assert body["ws_ticket"]
    assert body["ws_url"] == f"/api/chat/status/stream?ticket={body['ws_ticket']}"


def test_status_ticket_is_one_shot(status_client):
    from starlette.websockets import WebSocketDisconnect

    ticket = status_client.post("/api/chat/status/ticket").json()["ws_ticket"]
    with status_client.websocket_connect(f"/api/chat/status/stream?ticket={ticket}") as ws:
        assert ws.receive_json() == {"type": "ready"}

    # The same ticket a second time is spent, not merely stale.
    with (
        pytest.raises(WebSocketDisconnect) as excinfo,
        status_client.websocket_connect(f"/api/chat/status/stream?ticket={ticket}") as ws,
    ):
        ws.receive_json()
    assert excinfo.value.code == 4401


def test_status_stream_rejects_an_unknown_ticket(status_client):
    from starlette.websockets import WebSocketDisconnect

    with (
        pytest.raises(WebSocketDisconnect) as excinfo,
        status_client.websocket_connect("/api/chat/status/stream?ticket=not-a-ticket") as ws,
    ):
        ws.receive_json()
    assert excinfo.value.code == 4401


def test_status_stream_closes_4503_when_coordination_is_down(status_client, monkeypatch):
    from starlette.websockets import WebSocketDisconnect

    import app.api.chat as chat_mod
    from app.coordination.base import CoordinationUnavailable

    ticket = status_client.post("/api/chat/status/ticket").json()["ws_ticket"]

    def _raise(_ticket: str):
        raise CoordinationUnavailable("redis blip")

    monkeypatch.setattr(chat_mod, "_consume_status_ticket", _raise)

    with (
        pytest.raises(WebSocketDisconnect) as excinfo,
        status_client.websocket_connect(f"/api/chat/status/stream?ticket={ticket}") as ws,
    ):
        ws.receive_json()
    assert excinfo.value.code == 4503


def test_status_stream_sends_ready_then_forwards_published_frames(status_client):
    ticket = status_client.post("/api/chat/status/ticket").json()["ws_ticket"]

    with status_client.websocket_connect(f"/api/chat/status/stream?ticket={ticket}") as ws:
        assert ws.receive_json() == {"type": "ready"}

        publish_session_status(
            "alice@test.com",
            {
                "chat_id": "chat-a",
                "state": "awaiting_approval",
                "outcome": None,
                "turn_id": "t1",
                "at": "2026-09-16T00:00:00+00:00",
            },
        )
        frame = ws.receive_json()

    assert frame == {
        "type": "session_status",
        "chat_id": "chat-a",
        "state": "awaiting_approval",
        "outcome": None,
        "turn_id": "t1",
        "at": "2026-09-16T00:00:00+00:00",
    }


def test_status_stream_answers_ping_with_pong(status_client):
    ticket = status_client.post("/api/chat/status/ticket").json()["ws_ticket"]

    with status_client.websocket_connect(f"/api/chat/status/stream?ticket={ticket}") as ws:
        assert ws.receive_json() == {"type": "ready"}
        ws.send_json({"type": "ping"})
        assert ws.receive_json() == {"type": "pong"}


def test_status_stream_does_not_leak_another_users_frames(status_client):
    ticket = status_client.post("/api/chat/status/ticket").json()["ws_ticket"]

    with status_client.websocket_connect(f"/api/chat/status/stream?ticket={ticket}") as ws:
        assert ws.receive_json() == {"type": "ready"}
        publish_session_status(
            "mallory@test.com", {"chat_id": "chat-b", "state": "running", "outcome": None, "turn_id": None, "at": "x"}
        )
        publish_session_status(
            "alice@test.com", {"chat_id": "chat-a", "state": "running", "outcome": None, "turn_id": None, "at": "y"}
        )
        frame = ws.receive_json()

    # The first frame to arrive is the caller's own — the other user's
    # channel was never subscribed to.
    assert frame["chat_id"] == "chat-a"


def test_status_ticket_403s_a_restricted_principal(status_client):
    from app.api.chat import require_chat_access
    from app.auth.session_principal import SessionPrincipal

    principal = SessionPrincipal(
        session_id="chat_1",
        participant_user_ids=["user1"],
        participant_emails=["alice@test.com"],
        intersection={},
    )
    status_client.app.dependency_overrides[require_chat_access] = lambda: principal
    try:
        r = status_client.post("/api/chat/status/ticket")
    finally:
        status_client.app.dependency_overrides.pop(require_chat_access, None)

    assert r.status_code == 403
    assert "open the status stream" in r.json()["detail"]


def test_sessions_list_carries_the_status_snapshot(status_client):
    created = status_client.post("/api/chat/sessions", json={"surface": "web"}).json()
    chat_id = created["id"]

    rows = status_client.get("/api/chat/sessions").json()
    assert [r["status"] for r in rows if r["id"] == chat_id] == [None]

    publish_session_status(
        "alice@test.com",
        {
            "chat_id": chat_id,
            "state": "idle",
            "outcome": "completed",
            "turn_id": "t1",
            "at": "2026-09-16T00:00:00+00:00",
        },
    )

    rows = status_client.get("/api/chat/sessions").json()
    row = next(r for r in rows if r["id"] == chat_id)
    assert row["status"]["state"] == "idle"
    assert row["status"]["outcome"] == "completed"
