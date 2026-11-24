"""Tests for app/chat/inbound.py + ChatManager's cross-gateway inbound
message routing (wave-2F task 4).

Two ``ChatManager`` instances sharing one ``ChatRepository`` (same DuckDB
connection) and the process-wide ``coordination()`` singleton simulate two
gateway replicas — the same "two simulated managers, one shared backend"
convention ``tests/test_chat_routing.py`` already established for the
routing-lease primitives themselves (task 1). ``app.chat.routing.
this_gateway_id`` is monkeypatched around each manager's calls to give the
two a distinct identity, since within one test process the real
``default_holder_id()`` (hostname:pid) is identical for both.

Uses asyncio.run() per the project convention (no pytest-asyncio required)
— see tests/test_chat_manager.py.
"""

from __future__ import annotations

import asyncio
import json
from contextvars import ContextVar
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import pytest

import app.chat.routing as routing_mod
from app.chat import inbound
from app.chat.config import ChatConfig
from app.chat.manager import ChatManager
from app.chat.persistence import ChatRepository
from app.chat.types import Surface
from app.chat.workdir import WorkdirManager
from app.coordination.base import CoordinationUnavailable
from app.coordination.factory import coordination, reset_coordination_for_tests
from tests._system_db import migrated_system_db
from tests.chat_fakes import FakeHandle, _wait_until

_GATEWAY_ID = ContextVar[str]("chat_test_gateway_id")


@pytest.fixture(autouse=True)
def _reset_coordination():
    """chat-in / chat-in-seq keys and routing leases all live in the
    coordination-backend singleton, which persists across tests unless
    reset — same rationale as tests/test_chat_routing.py."""
    reset_coordination_for_tests()
    yield
    reset_coordination_for_tests()


# chat_ids whose owning consumer (ChatManager._inbound_consumer_loop) has
# performed its initial `inbound.peek_seq` cursor seed — see
# `_track_inbound_peeks` below for why `_spawn_owned_session` needs this.
_peeked_chat_ids: set[str] = set()


@pytest.fixture(autouse=True)
def _track_inbound_peeks(monkeypatch):
    """Test-only instrumentation: wrap ``inbound.peek_seq`` to record which
    chat_ids have been peeked.

    ``_inbound_consumer_loop`` seeds its dedup cursor via a single
    ``inbound.peek_seq(chat_id)`` call BEFORE it starts reading — by design
    (see that method's docstring), any entry published before this peek is
    silently treated as already-delivered, even if no consumer ever actually
    read it. `_spawn_owned_session`'s wait used to only confirm
    ``live.inbound_task is not None`` (the task OBJECT exists) — not that the
    task had progressed far enough to actually perform the peek. A
    cross-gateway kill/cancel/message published in that narrow gap (task
    created, peek not yet run) gets silently swallowed: the owner's consumer
    peeks a cursor that already covers it and never sees it, so the
    assertion that follows either hangs until `_wait_until`'s timeout or
    (worse) observes a handle killed via some unrelated later path with no
    matching counted call. Reproduced deterministically with a 400-iteration
    stress loop before this fix, clean after. Polling
    ``session.id in _peeked_chat_ids`` closes the gap.
    """
    _peeked_chat_ids.clear()
    orig_peek_seq = inbound.peek_seq

    def _tracking_peek_seq(chat_id: str) -> int:
        result = orig_peek_seq(chat_id)
        _peeked_chat_ids.add(chat_id)
        return result

    monkeypatch.setattr(inbound, "peek_seq", _tracking_peek_seq)
    yield
    _peeked_chat_ids.clear()


def _make_workdir_mgr(tmp_path: Path, repo: ChatRepository) -> WorkdirManager:
    bundled = tmp_path / "bundled"
    bundled.mkdir(parents=True)
    (bundled / "CLAUDE.md").write_text("d")
    return WorkdirManager(
        data_dir=tmp_path / "data",
        repo=repo,
        bundled_template_dir=bundled,
        server_url="https://example",
        agnes_version="0.55.0",
        get_marketplace_sha=lambda: "sha-1",
        get_template_status=lambda: None,
    )


def _make_manager(tmp_path: Path, repo: ChatRepository) -> ChatManager:
    workdir_mgr = _make_workdir_mgr(tmp_path, repo)
    provider = MagicMock()
    provider.spawn = AsyncMock()
    return ChatManager(
        provider=provider,
        workdir_mgr=workdir_mgr,
        repo=repo,
        config=ChatConfig(enabled=True, concurrency_per_user=2, provider="docker"),
    )


@pytest.fixture
def two_gateways(tmp_path: Path) -> tuple[ChatManager, ChatManager]:
    """Two independent ChatManager instances sharing one ChatRepository/
    DuckDB connection — simulated gateway replicas A and B. Neither
    manager's ``_live`` dict is shared (each is a fresh instance), matching
    two separate gateway PROCESSES that happen to share both the
    coordination backend and the underlying session storage."""
    conn = migrated_system_db()
    repo = ChatRepository(conn)
    mgr_a = _make_manager(tmp_path / "gw-a", repo)
    mgr_b = _make_manager(tmp_path / "gw-b", repo)
    return mgr_a, mgr_b


def _as_gateway(monkeypatch: pytest.MonkeyPatch, gateway_id: str) -> None:
    _GATEWAY_ID.set(gateway_id)
    monkeypatch.setattr(routing_mod, "this_gateway_id", _GATEWAY_ID.get)


# asyncio only holds a WEAK reference to a task from `create_task()` — per
# the stdlib docs, "save a reference to the result of this function, to
# avoid a task disappearing mid-execution." `_spawn_owned_session` fires
# `attach()` fire-and-forget and previously discarded the return value
# entirely; with nothing else referencing it, the task was eligible for GC
# mid-flight, and a `_wait_until` poll loop (which allocates plenty of
# short-lived objects across many ticks) can trigger a collection before
# `attach()` finishes — silently aborting the spawn/takeover instead of
# raising, which surfaced as assertions on `handle`/`kills` seeing a state
# that was never actually reached. Keeping tasks alive in this set until
# they're done closes that gap.
_BACKGROUND_TASKS: set[asyncio.Task] = set()


async def _spawn_owned_session(mgr: ChatManager) -> tuple[str, FakeHandle]:
    """Create + attach a session on ``mgr`` so it becomes the live owner —
    claims the routing lease under whatever gateway id is currently patched
    onto app.chat.routing.this_gateway_id.

    Polls for the FULL settle of ``attach()``'s spawn path rather than a
    fixed sleep: ``ChatManager._spawn_live`` registers the LiveSession into
    ``mgr._live`` synchronously, well before it claims the ``chat:{id}``
    routing lease (``_claim_routing_lease``) or starts the inbound-stream
    consumer (``live.inbound_task``). A cross-gateway caller's
    ``send_user_message``/``kill``/``cancel`` on the OTHER manager consults
    ``routing.owner_of(chat_id)`` to decide whether to forward — if that
    read races ahead of the real claim, it sees ``None``, falls through to
    the "no local live session, no resumable repo row" branch, and raises
    ``SessionNotFound`` (this was a confirmed CI flake under pytest-xdist
    CPU contention, since a fixed 50ms sleep isn't reliably enough time for
    the claim to land). Also waits for the inbound consumer's initial
    ``peek_seq`` cursor-seed (see ``_track_inbound_peeks``) — otherwise a
    cross-gateway publish landing before that peek runs is silently treated
    as already-delivered and never reaches the runner. Together these make
    every cross-gateway test that calls this helper deterministic regardless
    of scheduling delays.
    """
    handle = FakeHandle()
    mgr._provider.spawn = AsyncMock(return_value=handle)
    session = await mgr.create_session(user_email="u@x", surface=Surface.WEB)
    ws = MagicMock()
    ws.send_json = AsyncMock()
    task = asyncio.create_task(mgr.attach(session.id, ws))
    _BACKGROUND_TASKS.add(task)
    task.add_done_callback(_BACKGROUND_TASKS.discard)

    def _owned_and_ready() -> bool:
        live = mgr._live.get(session.id)
        return (
            live is not None
            and live.inbound_task is not None
            and routing_mod.owner_of(session.id) is not None
            and session.id in _peeked_chat_ids
        )

    await _wait_until(_owned_and_ready)
    return session.id, handle


def _stdin_texts(handle: FakeHandle) -> list[str]:
    out = []
    for b in handle._stdin_buf:
        frame = json.loads(b.decode("utf-8"))
        if frame.get("type") == "user_msg":
            out.append(frame["text"])
    return out


# ---------------------------------------------------------------------------
# app.chat.inbound primitives
# ---------------------------------------------------------------------------


class TestInboundPrimitives:
    def test_publish_inbound_includes_message_id_only_when_given(self):
        """#2365 review: message_id rides the same envelope turn_id already
        does — included when the caller has one, omitted (not null) when it
        doesn't, so an entry from an older replica round-trips unchanged."""

        async def _run():
            await inbound.publish_inbound("chat-msgid", "with-id", turn_id="t1", message_id="msg-1")
            await inbound.publish_inbound("chat-msgid", "without-id")
            entries = inbound.read_new("chat-msgid", after_seq=0)
            assert entries[0]["message_id"] == "msg-1"
            assert "message_id" not in entries[1]

        asyncio.run(_run())

    def test_publish_inbound_raises_inbound_publish_failed_on_coordination_unavailable(self, monkeypatch):
        class _Broken:
            def incr(self, *a, **k):
                raise CoordinationUnavailable("boom")

        monkeypatch.setattr(inbound, "coordination", lambda: _Broken())

        async def _run():
            with pytest.raises(inbound.InboundPublishFailed):
                await inbound.publish_inbound("chat-broken", "hi")

        asyncio.run(_run())

    def test_read_new_degrades_to_empty_on_coordination_unavailable(self, monkeypatch):
        class _Broken:
            def stream_read(self, *a, **k):
                raise CoordinationUnavailable("boom")

        monkeypatch.setattr(inbound, "coordination", lambda: _Broken())
        assert inbound.read_new("chat-broken-2", after_seq=0) == []

    def test_subscribe_notify_returns_none_on_coordination_unavailable(self, monkeypatch):
        class _Broken:
            def subscribe(self, *a, **k):
                raise CoordinationUnavailable("boom")

        monkeypatch.setattr(inbound, "coordination", lambda: _Broken())
        assert inbound.subscribe_notify("chat-broken-3", lambda m: None) is None


# ---------------------------------------------------------------------------
# ChatManager cross-gateway routing
# ---------------------------------------------------------------------------


class TestCrossGatewayRouting:
    def test_owner_delivers_directly_no_stream_write(self, two_gateways, monkeypatch):
        """Memory-mode / owner path: the message goes straight to the local
        runner's stdin, and the inbound coordination stream is never
        touched at all — verifies no double-delivery machinery kicks in
        when this gateway already owns the session."""
        mgr_a, _mgr_b = two_gateways

        async def _run():
            _as_gateway(monkeypatch, "gw-a")
            chat_id, handle = await _spawn_owned_session(mgr_a)

            await mgr_a.send_user_message(chat_id, "hello")

            assert _stdin_texts(handle) == ["hello"]
            assert inbound.read_new(chat_id, after_seq=0) == []

            await mgr_a.kill(chat_id, reason="test_done")

        asyncio.run(_run())

    def test_non_owner_publishes_to_stream_instead_of_spawning(self, two_gateways, monkeypatch):
        mgr_a, mgr_b = two_gateways

        async def _run():
            _as_gateway(monkeypatch, "gw-a")
            chat_id, _handle_a = await _spawn_owned_session(mgr_a)

            _as_gateway(monkeypatch, "gw-b")
            await mgr_b.send_user_message(chat_id, "from-b")

            # gw-b never spawned a competing runner for this session.
            assert mgr_b._live.get(chat_id) is None
            mgr_b._provider.spawn.assert_not_called()

            entries = inbound.read_new(chat_id, after_seq=0)
            assert [e["text"] for e in entries] == ["from-b"]

            _as_gateway(monkeypatch, "gw-a")
            await mgr_a.kill(chat_id, reason="test_done")

        asyncio.run(_run())

    def test_message_published_on_gateway_b_reaches_owner_a_runner_once(self, two_gateways, monkeypatch):
        """The headline scenario: a message published on gateway B while A
        owns the session reaches A's runner, exactly once."""
        mgr_a, mgr_b = two_gateways

        async def _run():
            _as_gateway(monkeypatch, "gw-a")
            chat_id, handle_a = await _spawn_owned_session(mgr_a)

            _as_gateway(monkeypatch, "gw-b")
            await mgr_b.send_user_message(chat_id, "hi-from-b")

            await _wait_until(lambda: len(_stdin_texts(handle_a)) >= 1)
            assert _stdin_texts(handle_a) == ["hi-from-b"]

            await mgr_b.send_user_message(chat_id, "second-from-b")
            assert await _wait_until(lambda: "second-from-b" in _stdin_texts(handle_a))
            assert _stdin_texts(handle_a) == ["hi-from-b", "second-from-b"]

            _as_gateway(monkeypatch, "gw-a")
            await mgr_a.kill(chat_id, reason="test_done")

        asyncio.run(_run())

    def test_forwarded_turn_id_links_user_row_to_delivered_turn(self, two_gateways, monkeypatch):
        """The bug this closes: the thin-producer forward path used to
        persist the user row with NO turn_id at all, while
        ``_deliver_local_user_message`` minted a fresh one for the live
        turn — an exported forwarded conversation could never pair the
        question with its answer. The producer must mint the id BEFORE
        persisting the user row (mirroring ``send_user_message``) and it
        must survive the trip through the chat-in stream to become the
        turn's actual id, so the user row and the assistant row that
        follows share one turn_id."""
        mgr_a, mgr_b = two_gateways
        repo = mgr_a._repo  # two_gateways shares one repo/connection across both managers

        captured_turn_ids: list[str | None] = []
        orig_append = repo.append_message

        def _spy_append(*, role, **kwargs):
            if role == "user":
                captured_turn_ids.append(kwargs.get("turn_id"))
            return orig_append(role=role, **kwargs)

        monkeypatch.setattr(repo, "append_message", _spy_append)

        async def _run():
            _as_gateway(monkeypatch, "gw-a")
            chat_id, handle_a = await _spawn_owned_session(mgr_a)

            _as_gateway(monkeypatch, "gw-b")
            await mgr_b.send_user_message(chat_id, "hi-from-b")

            await _wait_until(lambda: len(_stdin_texts(handle_a)) >= 1)

            assert len(captured_turn_ids) == 1
            persisted_turn_id = captured_turn_ids[0]
            assert persisted_turn_id  # minted before persist, not None/empty
            assert mgr_a._live[chat_id].turn_id == persisted_turn_id

            _as_gateway(monkeypatch, "gw-a")
            await mgr_a.kill(chat_id, reason="test_done")

        asyncio.run(_run())

    def test_forwarded_message_id_links_to_delivered_turn(self, two_gateways, monkeypatch):
        """#2365 review finding: ``produce_inbound_user_message`` discarded
        the row ``repo.append_message`` returned, so the published chat-in
        entry carried the turn id (an earlier fix) but never the MESSAGE id
        -- a memory written during a forwarded turn could record
        ``source_turn_id`` but not ``source_message_id``. The persisted
        user row's id must survive the trip through the chat-in stream and
        land on the delivered turn record, exactly as the direct-owner
        path's ``message_id`` already does."""
        mgr_a, mgr_b = two_gateways
        repo = mgr_a._repo  # two_gateways shares one repo/connection across both managers

        captured_user_msg_ids: list[str] = []
        orig_append = repo.append_message

        def _spy_append(*, role, **kwargs):
            result = orig_append(role=role, **kwargs)
            if role == "user":
                captured_user_msg_ids.append(result.id)
            return result

        monkeypatch.setattr(repo, "append_message", _spy_append)

        async def _run():
            from app.chat.turn_context import read_turn

            _as_gateway(monkeypatch, "gw-a")
            chat_id, handle_a = await _spawn_owned_session(mgr_a)

            _as_gateway(monkeypatch, "gw-b")
            await mgr_b.send_user_message(chat_id, "hi-from-b")

            await _wait_until(lambda: len(_stdin_texts(handle_a)) >= 1)

            assert len(captured_user_msg_ids) == 1
            persisted_msg_id = captured_user_msg_ids[0]
            assert persisted_msg_id

            record = read_turn(chat_id)
            assert record is not None
            assert record.message_id == persisted_msg_id

            _as_gateway(monkeypatch, "gw-a")
            await mgr_a.kill(chat_id, reason="test_done")

        asyncio.run(_run())

    def test_legacy_inbound_entry_with_no_turn_id_still_delivers(self, two_gateways, monkeypatch):
        """An entry published by an older replica before turn_id/message_id
        existed carries neither key — the consumer must still deliver it and
        mint a fresh turn id locally, exactly as before either fix, never
        raise. The delivered turn record's message_id stays None rather
        than crashing on the missing key."""
        mgr_a, _mgr_b = two_gateways

        async def _run():
            from app.chat.turn_context import read_turn

            _as_gateway(monkeypatch, "gw-a")
            chat_id, handle_a = await _spawn_owned_session(mgr_a)

            coordination().stream_append(
                inbound.stream_key(chat_id),
                {"seq": 1, "type": "user_message", "text": "legacy"},
                maxlen=inbound.STREAM_MAXLEN,
                ttl_s=3600,
            )

            await _wait_until(lambda: len(_stdin_texts(handle_a)) >= 1)
            assert _stdin_texts(handle_a) == ["legacy"]
            assert mgr_a._live[chat_id].turn_id  # minted locally, non-empty
            record = read_turn(chat_id)
            assert record is not None
            assert record.message_id is None

            _as_gateway(monkeypatch, "gw-a")
            await mgr_a.kill(chat_id, reason="test_done")

        asyncio.run(_run())

    def test_ordering_preserved_across_multiple_forwarded_messages(self, two_gateways, monkeypatch):
        mgr_a, mgr_b = two_gateways

        async def _run():
            _as_gateway(monkeypatch, "gw-a")
            chat_id, handle_a = await _spawn_owned_session(mgr_a)

            _as_gateway(monkeypatch, "gw-b")
            await mgr_b.send_user_message(chat_id, "one")
            await mgr_b.send_user_message(chat_id, "two")
            await mgr_b.send_user_message(chat_id, "three")

            await _wait_until(lambda: len(_stdin_texts(handle_a)) >= 3)
            assert _stdin_texts(handle_a) == ["one", "two", "three"]

            _as_gateway(monkeypatch, "gw-a")
            await mgr_a.kill(chat_id, reason="test_done")

        asyncio.run(_run())

    def test_dedup_on_redelivery(self, two_gateways, monkeypatch):
        """An at-least-once redelivery of an already-consumed inbound seq
        (e.g. a retried publish that actually landed) must not be applied
        to the runner twice."""
        mgr_a, mgr_b = two_gateways

        async def _run():
            _as_gateway(monkeypatch, "gw-a")
            chat_id, handle_a = await _spawn_owned_session(mgr_a)

            _as_gateway(monkeypatch, "gw-b")
            await mgr_b.send_user_message(chat_id, "once-only")

            await _wait_until(lambda: len(_stdin_texts(handle_a)) >= 1)
            assert _stdin_texts(handle_a) == ["once-only"]

            # Simulate a redelivery of the same (already-consumed) entry.
            coordination().stream_append(
                inbound.stream_key(chat_id),
                {"seq": 1, "text": "once-only"},
                maxlen=inbound.STREAM_MAXLEN,
                ttl_s=3600,
            )
            await mgr_b.send_user_message(chat_id, "after-the-redelivery")
            assert await _wait_until(lambda: "after-the-redelivery" in _stdin_texts(handle_a))

            assert _stdin_texts(handle_a) == ["once-only", "after-the-redelivery"]

            _as_gateway(monkeypatch, "gw-a")
            await mgr_a.kill(chat_id, reason="test_done")

        asyncio.run(_run())

    def test_a_forwarded_send_records_the_accepted_id_and_returns_the_row(self, two_gateways, monkeypatch):
        """Devin Review on #2701: the same-process dedup fallback the claim
        fails open to must be recorded after a successful forward exactly as
        after a local persist, and the persisted row id comes back."""
        mgr_a, mgr_b = two_gateways

        async def _run():
            _as_gateway(monkeypatch, "gw-a")
            chat_id, _handle_a = await _spawn_owned_session(mgr_a)

            _as_gateway(monkeypatch, "gw-b")
            message_id = await mgr_b.send_user_message(chat_id, "forwarded hello", client_msg_id="submit-fw-1")
            assert message_id, "the forwarded path returns the persisted row id"
            assert (chat_id, "submit-fw-1") in mgr_b._accepted_msg_ids

            _as_gateway(monkeypatch, "gw-a")
            await mgr_a.kill(chat_id, reason="test_done")

        asyncio.run(_run())

    def test_coordination_unavailable_on_forward_raises_clean_error(self, two_gateways, monkeypatch):
        """A coordination-backend blip in the publish path must surface as
        a clean, specific InboundPublishFailed — not a crash, and not a
        silently dropped message."""
        mgr_a, mgr_b = two_gateways

        async def _run():
            _as_gateway(monkeypatch, "gw-a")
            chat_id, _handle_a = await _spawn_owned_session(mgr_a)

            _as_gateway(monkeypatch, "gw-b")

            async def _boom(*_a, **_k):
                raise inbound.InboundPublishFailed("boom")

            monkeypatch.setattr(inbound, "publish_inbound", _boom)
            with pytest.raises(inbound.InboundPublishFailed):
                await mgr_b.send_user_message(chat_id, "will not land")

            _as_gateway(monkeypatch, "gw-a")
            await mgr_a.kill(chat_id, reason="test_done")

        asyncio.run(_run())

    def test_cross_gateway_kill_executed_by_owner(self, two_gateways, monkeypatch):
        """FINDING 2 (multi-replica gate lift): kill() on a NON-owning
        replica used to be a process-local no-op (`self._live.pop -> None ->
        early return`) — the caller archived the row and revoked tickets
        while the foreign owner's sandbox kept running. Now the non-owner
        publishes a control:kill over the chat-in stream; the OWNER's
        inbound consumer executes its local kill (sandbox destroyed exactly
        once, by the owner; routing lease released), and the non-owner
        archives the row locally (idempotent)."""
        import threading

        mgr_a, mgr_b = two_gateways

        async def _run():
            _as_gateway(monkeypatch, "gw-a")
            chat_id, handle_a = await _spawn_owned_session(mgr_a)
            live_a = mgr_a._live[chat_id]

            kills: list[int] = []
            owner_stopped = threading.Event()
            orig_kill = handle_a.kill

            async def _counting_kill(**kw):
                kills.append(1)
                await orig_kill(**kw)
                owner_stopped.set()

            handle_a.kill = _counting_kill
            revoke = mgr_b._revoke_native_tickets

            def revoke_after_owner_stops(chat_id):
                assert owner_stopped.wait(5)
                return revoke(chat_id)

            monkeypatch.setattr(mgr_b, "_revoke_native_tickets", revoke_after_owner_stops)

            _as_gateway(monkeypatch, "gw-b")
            await mgr_b.kill(chat_id, reason="user_archive")

            # The non-owner never touched a sandbox itself.
            mgr_b._provider.destroy.assert_not_called()
            assert mgr_b._live.get(chat_id) is None
            # DB archive done locally on the non-owner (idempotent).
            assert mgr_b._repo.get_session(chat_id).archived is True

            _as_gateway(monkeypatch, "gw-a")
            await _wait_until(lambda: handle_a.killed)
            assert sum(kills) == 1, "sandbox must be destroyed exactly once, by the owner"
            await _wait_until(lambda: mgr_a._live.get(chat_id) is None)
            # Owner's local kill released the routing lease.
            assert routing_mod.owner_of(chat_id) is None
            assert await _wait_until(lambda: live_a.inbound_task is None or live_a.inbound_task.done())
            assert sum(kills) == 1

        asyncio.run(_run())

    def test_kill_with_no_owner_keeps_prior_local_noop(self, two_gateways, monkeypatch):
        """No routing lease anywhere (orphan) → kill keeps today's behavior:
        ticket hygiene + early return, no control entry published."""
        _mgr_a, mgr_b = two_gateways

        async def _run():
            _as_gateway(monkeypatch, "gw-b")
            await mgr_b.kill("chat-orphan", reason="user_archive")
            assert inbound.read_new("chat-orphan", after_seq=0) == []

        asyncio.run(_run())

    def test_cross_gateway_cancel_reaches_owner_runner(self, two_gateways, monkeypatch):
        """FINDING 3: cancel() on a NON-owning replica publishes a
        control:cancel; the owner's consumer runs its local cancel, which
        writes the `cancel` frame to the runner's stdin."""
        mgr_a, mgr_b = two_gateways

        def _cancel_frames(handle: FakeHandle) -> int:
            return sum(1 for b in handle._stdin_buf if json.loads(b.decode("utf-8")).get("type") == "cancel")

        async def _run():
            _as_gateway(monkeypatch, "gw-a")
            chat_id, handle_a = await _spawn_owned_session(mgr_a)

            _as_gateway(monkeypatch, "gw-b")
            await mgr_b.cancel(chat_id)
            assert mgr_b._live.get(chat_id) is None

            _as_gateway(monkeypatch, "gw-a")
            await _wait_until(lambda: _cancel_frames(handle_a) == 1)
            # Session stays live — cancel is not kill.
            assert mgr_a._live.get(chat_id) is not None

            await mgr_a.kill(chat_id, reason="test_done")

        asyncio.run(_run())

    def test_slack_stop_button_cancels_cross_replica(self, two_gateways, monkeypatch):
        """The Slack Stop button POST (load-balanced, can land anywhere) goes
        through interactivity._on_stop -> mgr.cancel — assert the whole path
        now works when the click lands on the NON-owning replica."""
        from types import SimpleNamespace

        from services.slack_bot import interactivity as inter

        mgr_a, mgr_b = two_gateways

        def _cancel_frames(handle: FakeHandle) -> int:
            return sum(1 for b in handle._stdin_buf if json.loads(b.decode("utf-8")).get("type") == "cancel")

        async def _run():
            _as_gateway(monkeypatch, "gw-a")
            chat_id, handle_a = await _spawn_owned_session(mgr_a)

            _as_gateway(monkeypatch, "gw-b")
            monkeypatch.setattr(inter, "lookup_user_email", lambda repo, uid: "u@x")
            app = SimpleNamespace(state=SimpleNamespace(chat_repo=mgr_b._repo, chat_manager=mgr_b))
            it = inter.Interaction(
                action_id=inter.blocks.ACTION_STOP,
                slack_user_id="U1",
                channel_id="D1",
                response_url="https://hooks.slack/r1",
                value={"chat_id": chat_id, "owner": "u@x"},
            )
            await inter._on_stop(app, it)

            _as_gateway(monkeypatch, "gw-a")
            assert await _wait_until(lambda: _cancel_frames(handle_a) == 1)

            await mgr_a.kill(chat_id, reason="test_done")

        asyncio.run(_run())

    def test_forwarded_slack_message_reestablishes_slack_sink_on_owner(self, two_gateways, monkeypatch):
        """FINDING 6 (forward side): a user message forwarded from a Slack
        webhook on a NON-owning replica carries its Slack origin; the owner's
        consumer must (re-)establish a SlackSinkBridge for that channel
        before delivering — and must not stack duplicates."""
        from services.slack_bot.sink import SlackSinkBridge

        mgr_a, mgr_b = two_gateways

        async def _run():
            _as_gateway(monkeypatch, "gw-a")
            chat_id, handle_a = await _spawn_owned_session(mgr_a)

            _as_gateway(monkeypatch, "gw-b")
            await mgr_b.send_user_message(chat_id, "hi", slack_origin={"channel": "D9", "thread_ts": "1.2"})

            _as_gateway(monkeypatch, "gw-a")
            await _wait_until(lambda: _stdin_texts(handle_a) == ["hi"])
            live = mgr_a._live[chat_id]
            bridges = [e.sink for e in live.sinks if isinstance(e.sink, SlackSinkBridge)]
            assert len(bridges) == 1, "owner must seat a SlackSinkBridge for the forwarded Slack message"
            assert bridges[0]._channel == "D9"

            # Idempotent per (session, channel): a second forward reuses it.
            _as_gateway(monkeypatch, "gw-b")
            await mgr_b.send_user_message(chat_id, "again", slack_origin={"channel": "D9", "thread_ts": "1.2"})
            _as_gateway(monkeypatch, "gw-a")
            await _wait_until(lambda: _stdin_texts(handle_a) == ["hi", "again"])
            assert sum(isinstance(e.sink, SlackSinkBridge) for e in live.sinks) == 1

            await mgr_a.kill(chat_id, reason="test_done")

        asyncio.run(_run())

    def test_a_forwarded_message_whose_resume_is_refused_is_answered_and_the_next_one_delivered(
        self, two_gateways, monkeypatch
    ):
        from app.chat.manager import ComputerStartFailed, SessionState
        from services.slack_bot.sink import SlackSinkBridge

        mgr_a, mgr_b = two_gateways

        async def _run():
            _as_gateway(monkeypatch, "gw-a")
            chat_id, handle_a = await _spawn_owned_session(mgr_a)
            live = mgr_a._live[chat_id]
            sent: list[tuple[list[str], dict]] = []

            async def broadcast(target, frame):
                channels = [e.sink._channel for e in target.sinks if isinstance(e.sink, SlackSinkBridge)]
                sent.append((channels, frame))

            async def resume(target):
                if not sent:
                    raise ComputerStartFailed(chat_id, "computer_capacity", "Your computer could not start.")
                target.state = SessionState.ACTIVE

            monkeypatch.setattr(mgr_a, "_broadcast", broadcast)
            monkeypatch.setattr(mgr_a, "_resume_live", resume)
            live.state = SessionState.PAUSED

            _as_gateway(monkeypatch, "gw-b")
            await mgr_b.send_user_message(chat_id, "one", slack_origin={"channel": "D9", "thread_ts": "1.2"})
            _as_gateway(monkeypatch, "gw-a")
            await _wait_until(lambda: bool(sent))
            channels, frame = sent[0]
            assert (frame["type"], frame["kind"], frame["persisted"]) == ("error", "computer_start_failed", True)
            assert channels == ["D9"]

            _as_gateway(monkeypatch, "gw-b")
            await mgr_b.send_user_message(chat_id, "two")
            _as_gateway(monkeypatch, "gw-a")
            assert await _wait_until(lambda: _stdin_texts(handle_a) == ["two"])

            await mgr_a.kill(chat_id, reason="test_done")

        asyncio.run(_run())

    def test_a_message_forwarded_to_a_paused_computer_session_is_refused_once_computers_are_off(
        self, two_gateways, monkeypatch
    ):
        from unittest.mock import AsyncMock

        from app.chat.manager import SessionState

        mgr_a, mgr_b = two_gateways

        async def _run():
            _as_gateway(monkeypatch, "gw-a")
            chat_id, handle_a = await _spawn_owned_session(mgr_a)
            live = mgr_a._live[chat_id]
            sent: list[dict] = []

            async def broadcast(target, frame):
                sent.append(frame)

            resume = AsyncMock()
            monkeypatch.setattr(mgr_a, "_broadcast", broadcast)
            monkeypatch.setattr(mgr_a, "_resume_live", resume)
            monkeypatch.setattr("src.computers.config.switch_value", lambda name: False)
            live.provider_kind = "computer"
            live.state = SessionState.PAUSED

            _as_gateway(monkeypatch, "gw-b")
            await mgr_b.send_user_message(chat_id, "after the switch")
            _as_gateway(monkeypatch, "gw-a")
            assert await _wait_until(lambda: bool(sent))
            assert (sent[0]["type"], sent[0]["kind"], sent[0]["persisted"]) == ("error", "computers_disabled", True)
            resume.assert_not_awaited()
            assert _stdin_texts(handle_a) == []

            await mgr_a.kill(chat_id, reason="test_done")

        asyncio.run(_run())

    def test_forwarded_reply_origin_seats_one_teams_sink_on_owner(self, two_gateways, monkeypatch):
        from services.teams_bot.sink import TeamsSinkBridge

        mgr_a, mgr_b = two_gateways
        origin = {"kind": "teams", "service_url": "https://smba.trafficmanager.net/emea/", "conversation_id": "a:1"}

        async def _run():
            _as_gateway(monkeypatch, "gw-a")
            chat_id, handle_a = await _spawn_owned_session(mgr_a)

            _as_gateway(monkeypatch, "gw-b")
            await mgr_b.send_user_message(chat_id, "hi", reply_origin=origin)

            _as_gateway(monkeypatch, "gw-a")
            await _wait_until(lambda: _stdin_texts(handle_a) == ["hi"])
            live = mgr_a._live[chat_id]
            assert sum(isinstance(e.sink, TeamsSinkBridge) for e in live.sinks) == 1

            _as_gateway(monkeypatch, "gw-b")
            await mgr_b.send_user_message(chat_id, "again", reply_origin=origin)
            _as_gateway(monkeypatch, "gw-a")
            await _wait_until(lambda: _stdin_texts(handle_a) == ["hi", "again"])
            assert sum(isinstance(e.sink, TeamsSinkBridge) for e in live.sinks) == 1

            await mgr_a.kill(chat_id, reason="test_done")

        asyncio.run(_run())

    def test_a_failed_forwarded_delivery_replays_the_stall_to_the_rebuilt_bridge(self, two_gateways, monkeypatch):
        """review on #2460 (round 2): `_ensure_slack_sink` withholds a
        pending `confirmation_required` replay from a bridge it just built,
        betting that the forwarded message about to be delivered will
        resolve the stall. If that delivery instead FAILS (a broken runner
        pipe), the stall is still real, and the freshly-seated bridge —
        which was never told at all, since the replay was withheld — must
        hear about it here rather than stay permanently silent."""
        from services.slack_bot.sink import SlackSinkBridge

        mgr_a, mgr_b = two_gateways

        class FailingStdinHandle(FakeHandle):
            @property
            def stdin(self):
                class S:
                    def write(self, b: bytes) -> None:
                        pass

                    async def drain(self) -> None:
                        raise ConnectionError("pipe broke")

                return S()

        async def _run():
            _as_gateway(monkeypatch, "gw-a")
            chat_id, _handle_a = await _spawn_owned_session(mgr_a)
            live_a = mgr_a._live[chat_id]
            # The MagicMock primary sink from _spawn_owned_session auto-vends
            # a truthy `supports_approvals` on any attribute access — pin it
            # explicitly so `_approval_attended` reads this session as
            # correctly unattended, matching a real Slack-only session.
            live_a.sinks[0].sink.supports_approvals = False
            live_a.pending_confirmation = {
                "type": "confirmation_required",
                "reason": "tool_call_budget",
                "budget": 50,
                "attended": False,
            }
            live_a.handle = FailingStdinHandle()

            posted: list[str] = []

            async def fake_send(ch, ts, text):
                posted.append(text)

            import services.slack_bot.sink as sink_mod

            monkeypatch.setattr(sink_mod, "send_thread_reply", fake_send)

            _as_gateway(monkeypatch, "gw-b")
            await mgr_b.send_user_message(chat_id, "continue", slack_origin={"channel": "D9", "thread_ts": "1.2"})

            _as_gateway(monkeypatch, "gw-a")
            await _wait_until(lambda: bool(posted))

            assert posted, "the freshly built bridge never heard about the still-pending stall"
            assert any(isinstance(e.sink, SlackSinkBridge) for e in live_a.sinks)
            assert live_a.pending_confirmation is not None, "delivery failed — the stall is still real"

            await mgr_a.kill(chat_id, reason="test_done")

        asyncio.run(_run())

    def test_a_slow_failed_delivery_nudge_does_not_block_other_runner_input(self, two_gateways, monkeypatch):
        """review on #2460 (round 4): round 3 made the failed-delivery
        handler hold `live._stdin_lock` across its Slack `send_json` call to
        close a stale-nudge race — but that lock also serializes every OTHER
        write to this session's runner (a legitimate "continue" or "cancel"
        arriving on any path), so a slow Slack round trip blocked them for
        up to its full HTTP timeout. A real availability regression to
        prevent one rare, low-harm stale reminder. The read of
        `pending_confirmation` still happens under the lock (so it can never
        observe a torn state), but the network call itself must NOT — this
        proves a concurrent direct delivery is free to proceed the moment
        the (synchronous) read finishes, without waiting on Slack at all."""
        mgr_a, mgr_b = two_gateways

        class FlakyStdinHandle(FakeHandle):
            """Fails its FIRST drain (the forwarded message), succeeds every
            one after (a direct message landing once the pipe recovers)."""

            def __init__(self) -> None:
                super().__init__()
                self._drain_calls = 0

            @property
            def stdin(self):
                outer = self

                class S:
                    def write(self, b: bytes) -> None:
                        outer._stdin_buf.append(b)

                    async def drain(self) -> None:
                        outer._drain_calls += 1
                        if outer._drain_calls == 1:
                            raise ConnectionError("pipe broke")

                return S()

        async def _run():
            _as_gateway(monkeypatch, "gw-a")
            chat_id, _handle_a = await _spawn_owned_session(mgr_a)
            live_a = mgr_a._live[chat_id]
            live_a.sinks[0].sink.supports_approvals = False
            live_a.pending_confirmation = {
                "type": "confirmation_required",
                "reason": "tool_call_budget",
                "budget": 50,
                "attended": False,
            }
            live_a.handle = FlakyStdinHandle()

            entered_send = asyncio.Event()
            release_send = asyncio.Event()
            posted: list[dict] = []

            class GatedBridge:
                _channel = "D9"

                def __init__(self, **kw):
                    pass

                async def send_json(self, data):
                    entered_send.set()
                    await release_send.wait()
                    posted.append(data)

            import services.slack_bot.sink as sink_mod

            original = sink_mod.SlackSinkBridge
            sink_mod.SlackSinkBridge = GatedBridge
            try:
                _as_gateway(monkeypatch, "gw-b")
                await mgr_b.send_user_message(chat_id, "continue", slack_origin={"channel": "D9", "thread_ts": "1.2"})

                _as_gateway(monkeypatch, "gw-a")
                await _wait_until(lambda: entered_send.is_set())
                # The forwarded message's failure handler is now blocked
                # INSIDE send_json (the Slack HTTP call) — but it already
                # released live._stdin_lock before starting it.

                b_task = asyncio.create_task(mgr_a._deliver_local_user_message(live_a, "hi"))
                await asyncio.wait_for(b_task, timeout=1.0)
                assert live_a.pending_confirmation is None, "B ran and resolved the stall without waiting on Slack"

                release_send.set()
                await _wait_until(lambda: bool(posted))
            finally:
                sink_mod.SlackSinkBridge = original

            # A's notification still completes once its (slow) Slack call is
            # released — it was already in flight with the frame it read
            # before B ran, so it posts the accepted redundant reminder
            # rather than the field's now-current (cleared) value.
            assert posted, "A's queued notification completes once released"
            assert posted[0]["type"] == "confirmation_required"

            await mgr_a.kill(chat_id, reason="test_done")

        asyncio.run(_run())

    def test_concurrency_cap_counts_sessions_across_gateways(self, two_gateways, monkeypatch):
        """FINDING 5: the per-user concurrency cap is lease-derived — a
        replica with NO local live sessions still sees the user's sessions
        live on other gateways and enforces the cap (config cap = 2)."""
        from app.chat.manager import ConcurrencyCapHit

        mgr_a, mgr_b = two_gateways

        async def _run():
            _as_gateway(monkeypatch, "gw-a")
            chat1, _h1 = await _spawn_owned_session(mgr_a)
            # Non-empty so create_session's empty-session GC doesn't archive it.
            await mgr_a.send_user_message(chat1, "keep me")
            chat2, _h2 = await _spawn_owned_session(mgr_a)
            assert mgr_a.active_count_for_user("u@x") == 2

            _as_gateway(monkeypatch, "gw-b")
            assert mgr_b.active_count_for_user("u@x") == 2, "leases must make A's sessions visible on B"
            with pytest.raises(ConcurrencyCapHit):
                await mgr_b.create_session(user_email="u@x", surface=Surface.WEB)

            _as_gateway(monkeypatch, "gw-a")
            await mgr_a.kill(chat1, reason="test_done")
            await mgr_a.kill(chat2, reason="test_done")
            # Leases released → count drops to zero on both replicas.
            assert mgr_a.active_count_for_user("u@x") == 0
            _as_gateway(monkeypatch, "gw-b")
            assert mgr_b.active_count_for_user("u@x") == 0

        asyncio.run(_run())

    def test_forwarded_send_enforces_concurrency_cap_before_persist(self, two_gateways, monkeypatch):
        """Devin review on #2862 ("Forwarded messages bypass conversation
        cap"): a message for a session hosted on ANOTHER gateway took
        send_user_message's forward branch straight to
        produce_inbound_user_message with no cap check at all — the owning
        gateway's _inbound_consumer_loop then delivered it regardless,
        letting a sender exceed their cap purely by sending through a
        replica that doesn't own the idle session. enforce_concurrency_cap_
        on_resume (the module-level twin used by that forwarding path) must
        refuse it BEFORE the row is persisted, exactly like the direct-owner
        path's own check."""
        from app.chat.manager import ConcurrencyCapHit
        from app.chat.session_status import build_status, publish_session_status

        mgr_a, mgr_b = two_gateways

        async def _run():
            _as_gateway(monkeypatch, "gw-a")
            # chat3 first, and turned idle again, BEFORE chat1/chat2 exist:
            # cap=2 counts a just-created, never-turned session too (the
            # existing "never turned always counts" rule), so creating all
            # three at once would hit the cap on the create itself, before
            # this test ever gets to the forwarded resume it means to check.
            chat3, _h3 = await _spawn_owned_session(mgr_a)
            await mgr_a.send_user_message(chat3, "one turn, then idle")
            live3 = mgr_a._live[chat3]
            live3.turn_in_flight = False
            # Published explicitly (mirroring what a real turn's close does
            # via _publish_status) so the cross-replica status snapshot
            # genuinely says "idle" rather than leaving the last-published
            # "running" from its own turn.
            publish_session_status("u@x", build_status(live3, outcome="completed"))

            chat1, _h1 = await _spawn_owned_session(mgr_a)
            await mgr_a.send_user_message(chat1, "keep me running")
            chat2, _h2 = await _spawn_owned_session(mgr_a)
            await mgr_a.send_user_message(chat2, "keep me running too")
            # Both cap slots (2) are now held by chat1/chat2; chat3 is idle
            # and cap-exempt — exactly the state a forwarded resume must
            # still be checked against.
            assert mgr_a.active_count_for_user("u@x") == 2

            _as_gateway(monkeypatch, "gw-b")
            before = len(mgr_b._repo.list_recent_messages(chat3, limit=10))
            with pytest.raises(ConcurrencyCapHit):
                await mgr_b.send_user_message(chat3, "resume me from gw-b")
            after = len(mgr_b._repo.list_recent_messages(chat3, limit=10))
            assert after == before, "refused before persist -- no new row from the forwarded send"

            _as_gateway(monkeypatch, "gw-a")
            await mgr_a.kill(chat1, reason="test_done")
            await mgr_a.kill(chat2, reason="test_done")
            await mgr_a.kill(chat3, reason="test_done")

        asyncio.run(_run())

    def test_inbound_consumer_task_started_and_cancelled_on_kill(self, two_gateways, monkeypatch):
        mgr_a, _mgr_b = two_gateways

        async def _run():
            _as_gateway(monkeypatch, "gw-a")
            chat_id, _handle = await _spawn_owned_session(mgr_a)

            task = mgr_a._live[chat_id].inbound_task
            assert task is not None
            assert not task.done()

            await mgr_a.kill(chat_id, reason="test_done")
            await _wait_until(lambda: task.cancelled() or task.done())
            assert task.cancelled() or task.done()

        asyncio.run(_run())
