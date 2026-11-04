"""Session restore, part 2 (issue #1973).

#1914/#1924 put ``?session=<id>`` in the address bar; what was still broken
was the rest of the restore lifecycle. Four behaviors, each covered here:

1. A refresh during a running response could lose the reply for good — a turn
   interrupted before its first TEXT token persisted nothing at all, so the
   session dead-ended holding only the user's question
   (``ChatManager._partial_save``), and the idle reaper would pause a
   sink-less session mid-answer, discarding the turn the detach path has
   always waited for.
2. After a mid-stream refresh the UI looked dead for seconds — nothing told
   the client a turn was still running (``is_turn_in_flight``, the ticket
   response's ``turn_in_flight``, the ``ready`` frame's own verdict).
3. A deep link to an existing session could silently fall back to a new chat
   — the hero stayed up and the URL param was stripped before anything had
   failed (client-side; static-source guards below).
4. A restored session opened at the top of the conversation.

The client half is pinned as static-source guards against
app/web/static/js/chat.js, the same contract style as
test_chat_session_url_sync.py — there is no headless browser in CI.
"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, cast
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.chat.config import ChatConfig
from app.chat.manager import ChatManager, LiveSession, SinkEntry
from app.chat.persistence import ChatRepository
from app.chat.types import SessionState, Surface
from app.chat.workdir import WorkdirManager
from app.coordination.factory import reset_coordination_for_tests
from tests._system_db import migrated_system_db
from tests.chat_fakes import FakeHandle

CHAT_JS = Path("app/web/static/js/chat.js")


@pytest.fixture(autouse=True)
def _reset_coordination():
    reset_coordination_for_tests()
    yield
    reset_coordination_for_tests()


def _make_manager(
    tmp_path: Path,
    *,
    idle_ttl_seconds: int = 30 * 60,
    on_detach: str = "pause",
) -> ChatManager:
    conn = migrated_system_db()
    repo = ChatRepository(conn)
    bundled = tmp_path / "bundled"
    bundled.mkdir(exist_ok=True)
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
    provider.pause = AsyncMock()
    provider.keepalive = AsyncMock()
    return ChatManager(
        provider=provider,
        workdir_mgr=workdir_mgr,
        repo=repo,
        # Pin the native provider: this file asserts on chat_<hex> ids, which
        # `engine_session_id` replaces with UUIDs under the default provider.
        config=ChatConfig(
            enabled=True,
            concurrency_per_user=5,
            provider="docker",
            idle_ttl_seconds=idle_ttl_seconds,
            on_detach=on_detach,
        ),
    )


def _seat_live(
    mgr: ChatManager,
    chat_id: str,
    *,
    turn_in_flight: bool = False,
    turn_buffer: list | None = None,
    sinks: list | None = None,
    last_activity: datetime | None = None,
) -> LiveSession:
    live = LiveSession(
        chat_id=chat_id,
        user_email="u@x",
        state=SessionState.ACTIVE,
        handle=cast(Any, FakeHandle()),
        started_at=datetime.now(UTC),
        last_activity=last_activity or datetime.now(UTC),
        sinks=sinks if sinks is not None else [],
    )
    live.turn_in_flight = turn_in_flight
    if turn_buffer:
        live.turn_buffer.extend(turn_buffer)
    mgr._live[chat_id] = live
    return live


# ---------------------------------------------------------------------------
# (1) the in-flight reply is never silently dropped
# ---------------------------------------------------------------------------


class TestPartialSaveNeverDeadEnds:
    def test_turn_interrupted_before_any_token_still_persists_a_row(self, tmp_path):
        """THE reported stuck session: two user messages, no assistant row.

        The old guard was ``if partial:`` over TEXT tokens only, so an answer
        killed while its first tool call was still running left the session
        with the question and nothing else — unrecoverable by any reload.
        """
        mgr = _make_manager(tmp_path)

        async def _run():
            s = await mgr.create_session(user_email="u@x", surface=Surface.WEB)
            mgr._repo.append_message(session_id=s.id, role="user", content="list every dataset")
            _seat_live(
                mgr,
                s.id,
                turn_in_flight=True,
                turn_buffer=[{"type": "tool_call", "tool": "Bash", "args": {"command": "ls"}, "seq": 1}],
            )
            await mgr.kill(s.id, reason="ws_disconnect")
            msgs = mgr._repo.list_messages(s.id)
            assert [m.role for m in msgs] == ["user", "assistant"]
            saved = msgs[-1]
            assert any(tc.get("interrupted") is True for tc in (saved.tool_calls or []))
            assert saved.tool_calls[0]["reason"] == "ws_disconnect"

        asyncio.run(_run())

    def test_turn_in_flight_with_an_empty_buffer_still_persists_a_row(self, tmp_path):
        """Killed between delivery and the first frame — the buffer is empty,
        so the old ``if live.turn_buffer:`` gate skipped the save entirely."""
        mgr = _make_manager(tmp_path)

        async def _run():
            s = await mgr.create_session(user_email="u@x", surface=Surface.WEB)
            _seat_live(mgr, s.id, turn_in_flight=True)
            await mgr.kill(s.id, reason="pause_failed")
            msgs = mgr._repo.list_messages(s.id)
            assert [m.role for m in msgs] == ["assistant"]
            assert msgs[0].content == ""

        asyncio.run(_run())

    def test_accumulated_text_is_still_saved(self, tmp_path):
        """Regression on the behavior that already worked."""
        mgr = _make_manager(tmp_path)

        async def _run():
            s = await mgr.create_session(user_email="u@x", surface=Surface.WEB)
            _seat_live(
                mgr,
                s.id,
                turn_in_flight=True,
                turn_buffer=[
                    {"type": "token", "text": "Half an ", "seq": 1},
                    {"type": "token", "text": "answer", "seq": 2},
                ],
            )
            await mgr.kill(s.id, reason="idle_ttl")
            msgs = mgr._repo.list_messages(s.id)
            assert msgs[-1].content == "Half an answer"

        asyncio.run(_run())

    def test_no_turn_in_flight_saves_nothing(self, tmp_path):
        """A killed IDLE session must not grow a phantom assistant row."""
        mgr = _make_manager(tmp_path)

        async def _run():
            s = await mgr.create_session(user_email="u@x", surface=Surface.WEB)
            _seat_live(mgr, s.id, turn_in_flight=False)
            await mgr.kill(s.id, reason="idle_ttl")
            assert mgr._repo.list_messages(s.id) == []

        asyncio.run(_run())

    def test_partial_save_passes_the_turns_turn_id_to_append_message(self, tmp_path):
        """#2365 review finding: the user row of an interrupted turn is
        persisted with a ``turn_id`` (minted before persist, see
        ``send_user_message``); the partial assistant row ``_partial_save``
        writes on kill() must carry the SAME id, or the reloaded interrupted
        answer can never be matched back to its own turn -- unratable, and
        absent from the corpus export's turn join. The frozen DuckDB backend
        drops the value on write (no such column there, A3), so this asserts
        on the call itself rather than the round-tripped row -- the PG round
        trip is covered by tests/db_pg/test_chat_messages_turn_id_pg.py."""
        mgr = _make_manager(tmp_path)

        async def _run():
            s = await mgr.create_session(user_email="u@x", surface=Surface.WEB)
            live = _seat_live(
                mgr,
                s.id,
                turn_in_flight=True,
                turn_buffer=[{"type": "token", "text": "partial", "seq": 1}],
            )
            live.turn_id = "turn-partial-1"
            with patch.object(mgr._repo, "append_message", wraps=mgr._repo.append_message) as spy:
                await mgr.kill(s.id, reason="ws_disconnect")
            assert spy.call_args.kwargs["turn_id"] == "turn-partial-1"

        asyncio.run(_run())

        asyncio.run(_run())


class TestReaperRespectsAnInFlightTurn:
    def test_idle_sweep_does_not_pause_a_session_mid_turn(self, tmp_path):
        """``_pause_live`` cancels the pump, so pausing mid-answer discards the
        reply. The detach path (``_linger_then_pause``) has always waited for
        the turn to finish; the reaper must agree."""
        mgr = _make_manager(tmp_path, idle_ttl_seconds=1, on_detach="pause")

        async def _run():
            s = await mgr.create_session(user_email="u@x", surface=Surface.WEB)
            stale = datetime.now(UTC) - timedelta(seconds=600)
            _seat_live(mgr, s.id, turn_in_flight=True, last_activity=stale)
            await mgr._reap_once()
            assert mgr._live[s.id].state == SessionState.ACTIVE
            mgr._provider.pause.assert_not_awaited()

        asyncio.run(_run())

    def test_idle_sweep_still_pauses_an_idle_session(self, tmp_path):
        mgr = _make_manager(tmp_path, idle_ttl_seconds=1, on_detach="pause")

        async def _run():
            s = await mgr.create_session(user_email="u@x", surface=Surface.WEB)
            stale = datetime.now(UTC) - timedelta(seconds=600)
            _seat_live(mgr, s.id, turn_in_flight=False, last_activity=stale)
            await mgr._reap_once()
            assert mgr._live[s.id].state == SessionState.PAUSED

        asyncio.run(_run())

    def test_keepalive_covers_a_sinkless_in_flight_turn(self, tmp_path):
        """The exact shape a mid-answer browser reload creates: no sink, but an
        answer still being written that must outlive the sandbox timeout."""
        mgr = _make_manager(tmp_path, idle_ttl_seconds=1800)

        async def _run():
            s = await mgr.create_session(user_email="u@x", surface=Surface.WEB)
            _seat_live(mgr, s.id, turn_in_flight=True, sinks=[])
            await mgr._reap_once()
            mgr._provider.keepalive.assert_awaited()

        asyncio.run(_run())

    def test_an_in_flight_turn_past_the_idle_ttl_still_gets_a_keepalive(self, tmp_path):
        """The sweep refuses to pause it — and must not then skip the sweep
        entirely, because that session is precisely the one whose sandbox has
        to be kept alive."""
        mgr = _make_manager(tmp_path, idle_ttl_seconds=1, on_detach="pause")

        async def _run():
            s = await mgr.create_session(user_email="u@x", surface=Surface.WEB)
            stale = datetime.now(UTC) - timedelta(seconds=600)
            _seat_live(mgr, s.id, turn_in_flight=True, last_activity=stale)
            await mgr._reap_once()
            assert mgr._live[s.id].state == SessionState.ACTIVE
            mgr._provider.keepalive.assert_awaited()

        asyncio.run(_run())

    def test_keepalive_still_skipped_for_an_idle_sinkless_session(self, tmp_path):
        mgr = _make_manager(tmp_path, idle_ttl_seconds=1800)

        async def _run():
            s = await mgr.create_session(user_email="u@x", surface=Surface.WEB)
            _seat_live(mgr, s.id, turn_in_flight=False, sinks=[])
            await mgr._reap_once()
            mgr._provider.keepalive.assert_not_awaited()

        asyncio.run(_run())


# ---------------------------------------------------------------------------
# (1b) one submit can never persist two questions
# ---------------------------------------------------------------------------


class TestUserMessageIdempotency:
    @pytest.mark.parametrize(
        ("text", "first_id", "second_id", "expected_rows"),
        [
            pytest.param("same question", "submit-1", "submit-1", 1, id="repeated_client_msg_id_persists_one_row"),
            pytest.param("same question", "submit-1", "submit-2", 2, id="a_genuine_re_ask_gets_its_own_turn"),
            pytest.param("hello", None, None, 2, id="no_id_keeps_todays_exactly_as_delivered_behavior"),
        ],
    )
    def test_user_rows_persisted(self, tmp_path, text, first_id, second_id, expected_rows):
        mgr = _make_manager(tmp_path)

        async def _run():
            s = await mgr.create_session(user_email="u@x", surface=Surface.WEB)
            ws = MagicMock()
            ws.send_json = AsyncMock()
            _seat_live(mgr, s.id, sinks=[SinkEntry(participant_email="u@x", sink=ws)])
            await mgr.send_user_message(s.id, text, client_msg_id=first_id)
            await mgr.send_user_message(s.id, text, client_msg_id=second_id)
            msgs = [m for m in mgr._repo.list_messages(s.id) if m.role == "user"]
            assert len(msgs) == expected_rows

        asyncio.run(_run())

    def test_a_send_that_raised_before_persisting_does_not_burn_the_id(self, tmp_path):
        """The WS route retries ``send_user_message`` for up to 30 s while a
        sandbox boots. That retry must still work: an id is recorded only once
        the ``chat_messages`` row exists."""
        from app.chat.manager import SessionNotFound

        mgr = _make_manager(tmp_path)

        async def _run():
            s = await mgr.create_session(user_email="u@x", surface=Surface.WEB)
            # No live session and no sandbox refs on the row → SessionNotFound,
            # raised before the persist.
            with pytest.raises(SessionNotFound):
                await mgr.send_user_message(s.id, "q", client_msg_id="submit-1")
            assert mgr._repo.list_messages(s.id) == []
            ws = MagicMock()
            ws.send_json = AsyncMock()
            _seat_live(mgr, s.id, sinks=[SinkEntry(participant_email="u@x", sink=ws)])
            await mgr.send_user_message(s.id, "q", client_msg_id="submit-1")
            assert len([m for m in mgr._repo.list_messages(s.id) if m.role == "user"]) == 1

        asyncio.run(_run())

    def test_the_claim_itself_admits_exactly_one_of_two_racing_callers(self):
        """The primitive the guard rests on: ``lease_acquire`` is set-if-absent,
        so of N concurrent claims on one key exactly one returns True."""
        from app.chat.manager import claim_user_message

        async def _run():
            results = await asyncio.gather(*[claim_user_message("chat_x", "submit-1") for _ in range(5)])
            assert results.count(True) == 1

        asyncio.run(_run())

    def test_two_interleaved_sends_of_one_submit_persist_one_row(self, tmp_path, monkeypatch):
        """Review finding on the first push: the process-local set was a
        check-then-act — two coroutines could both pass it before either
        recorded the id, and there IS a suspension point between the two (the
        sender-limit gate). Forced here, because whether that gate actually
        yields is an implementation detail this guard must not depend on.

        Verified to FAIL (two rows) with the atomic claim stubbed out, so it
        pins the fix rather than the fast path in front of it."""
        mgr = _make_manager(tmp_path)
        real_limits = mgr._enforce_sender_limits

        async def _yielding_limits(*args, **kwargs):
            await asyncio.sleep(0)  # hand control to the other send
            return await real_limits(*args, **kwargs)

        monkeypatch.setattr(mgr, "_enforce_sender_limits", _yielding_limits)

        from app.chat.manager import UserMessageClaimBusy

        async def _run():
            s = await mgr.create_session(user_email="u@x", surface=Surface.WEB)
            ws = MagicMock()
            ws.send_json = AsyncMock()
            _seat_live(mgr, s.id, sinks=[SinkEntry(participant_email="u@x", sink=ws)])
            results = await asyncio.gather(
                mgr.send_user_message(s.id, "same question", client_msg_id="submit-1"),
                mgr.send_user_message(s.id, "same question", client_msg_id="submit-1"),
                return_exceptions=True,
            )
            msgs = [m for m in mgr._repo.list_messages(s.id) if m.role == "user"]
            assert len(msgs) == 1
            # One send persisted the row; the other found the claim taken.
            # Round 10: a taken claim whose row is not confirmed yet is NOT a
            # duplicate to acknowledge — it is reported as busy so the caller
            # waits and asks again (or, had the winner already finished, the
            # process cache answers None: a confirmed duplicate).
            landed = [r for r in results if isinstance(r, str)]
            assert landed == [msgs[0].id]
            (other,) = [r for r in results if not isinstance(r, str)]
            assert other is None or isinstance(other, UserMessageClaimBusy), other
            # Asked again once the winner is done: a confirmed duplicate.
            assert await mgr.send_user_message(s.id, "same question", client_msg_id="submit-1") is None
            assert len([m for m in mgr._repo.list_messages(s.id) if m.role == "user"]) == 1

        asyncio.run(_run())

    def test_polling_a_busy_claim_runs_no_send_and_reads_the_claim(self, tmp_path):
        """Devin Review on #2701, round 11: waiting on another producer's
        claim by re-sending re-ran the sender-limit accounting every tick.
        `poll_busy_claim` reads instead: the claim held → busy; released →
        a fresh attempt is due; the row (or this process's own acceptance)
        → landed, a confirmed duplicate."""
        from types import SimpleNamespace

        from app.chat.manager import claim_user_message, release_user_message_claim

        mgr = _make_manager(tmp_path)

        async def _run():
            s = await mgr.create_session(user_email="u@x", surface=Surface.WEB)
            assert await claim_user_message(s.id, "submit-1") is True
            assert await mgr.poll_busy_claim(s.id, "submit-1") == "busy"
            await release_user_message_claim(s.id, "submit-1")
            assert await mgr.poll_busy_claim(s.id, "submit-1") == "released"
            mgr._repo.get_message_by_client_msg_id = lambda session_id, client_msg_id: SimpleNamespace(id="msg-x")
            assert await mgr.poll_busy_claim(s.id, "submit-1") == "landed"
            mgr._repo.get_message_by_client_msg_id = lambda session_id, client_msg_id: None
            assert await mgr.poll_busy_claim(s.id, "submit-1") == "landed", "remembered as accepted once seen"
            assert await mgr.poll_busy_claim(s.id, "submit-2") == "released"
            assert [m for m in mgr._repo.list_messages(s.id) if m.role == "user"] == []

        asyncio.run(_run())

    def test_a_claim_is_released_when_the_persist_itself_fails(self, tmp_path):
        """A burned claim over a row that was never written would turn the
        client's retry into a silently dropped question."""
        mgr = _make_manager(tmp_path)

        async def _run():
            s = await mgr.create_session(user_email="u@x", surface=Surface.WEB)
            ws = MagicMock()
            ws.send_json = AsyncMock()
            _seat_live(mgr, s.id, sinks=[SinkEntry(participant_email="u@x", sink=ws)])
            real_append = mgr._repo.append_message
            calls = {"n": 0}

            def _flaky(**kwargs):
                calls["n"] += 1
                if calls["n"] == 1 and kwargs.get("role") == "user":
                    raise RuntimeError("db blip")
                return real_append(**kwargs)

            mgr._repo.append_message = _flaky  # type: ignore[method-assign]
            with pytest.raises(RuntimeError, match="db blip"):
                await mgr.send_user_message(s.id, "q", client_msg_id="submit-1")
            assert [m for m in mgr._repo.list_messages(s.id) if m.role == "user"] == []
            # The retry of the SAME submit must land.
            await mgr.send_user_message(s.id, "q", client_msg_id="submit-1")
            assert len([m for m in mgr._repo.list_messages(s.id) if m.role == "user"]) == 1

        asyncio.run(_run())

    def test_the_claim_fails_open_when_coordination_is_unavailable(self, tmp_path, monkeypatch):
        """A guard against duplicates must never become a reason a real
        question is dropped."""
        import app.chat.manager as mgr_mod

        def _boom(*a, **k):
            raise RuntimeError("coordination down")

        monkeypatch.setattr(mgr_mod, "coordination", _boom)

        async def _run():
            assert await mgr_mod.claim_user_message("chat_x", "submit-1") is True

        asyncio.run(_run())

    def test_a_second_cancellation_during_cleanup_still_releases_a_won_claim(self, tmp_path, monkeypatch):
        """Devin review on #2944: a shutdown drain (or any caller) can cancel
        the same call more than once. With the lock-handshake design
        (``_ClaimAcquireState``) the SECOND cancellation lands on an already
        -cancelled task and is a no-op — nothing here re-awaits anything — but
        the claim must still end up released once the worker thread, still
        running in the background, actually finishes and sees this call
        marked ``abandoned``."""
        import asyncio
        import threading

        import app.chat.manager as mgr_mod
        from app.coordination.factory import coordination

        backend = coordination()
        real_acquire = backend.lease_acquire
        real_release = backend.lease_release
        in_acquire = threading.Event()
        let_go = threading.Event()
        released = threading.Event()

        def gated_acquire(name, holder_id, *, ttl_s):
            in_acquire.set()
            let_go.wait(5)
            return real_acquire(name, holder_id, ttl_s=ttl_s)

        def tracked_release(name, holder_id):
            real_release(name, holder_id)
            released.set()

        monkeypatch.setattr(backend, "lease_acquire", gated_acquire)
        monkeypatch.setattr(backend, "lease_release", tracked_release)

        async def _run():
            task = asyncio.ensure_future(mgr_mod.claim_user_message("chat_x", "submit-1"))
            await asyncio.to_thread(in_acquire.wait, 5)
            task.cancel()
            await asyncio.wait({task}, timeout=5)
            assert task.cancelled()
            task.cancel()
            let_go.set()  # only now does the worker thread's acquire actually run.
            with pytest.raises(asyncio.CancelledError):
                await task
            # The worker thread does its own release once it sees `abandoned`
            # — wait for that release to actually happen rather than racing it.
            await asyncio.to_thread(released.wait, 5)
            assert not await mgr_mod.is_user_message_claimed("chat_x", "submit-1")

        asyncio.run(_run())

    def test_repeated_cancellation_of_the_same_call_never_hangs_cleanup(self, tmp_path, monkeypatch):
        """Devin review on #2944: a shutdown sweep can cancel the same call
        repeatedly (there is no separate "acquire task" any more for it to
        cancel independently — the lock handshake replaced that design
        entirely, which is precisely what removes the risk the original
        finding described: a cleanup loop re-awaiting an already-done
        Future/Task without ever suspending). This is a regression guard
        against ever reintroducing such a loop."""
        import asyncio
        import threading

        import app.chat.manager as mgr_mod
        from app.coordination.factory import coordination

        backend = coordination()
        real_acquire = backend.lease_acquire
        in_acquire = threading.Event()
        let_go = threading.Event()

        def gated_acquire(name, holder_id, *, ttl_s):
            in_acquire.set()
            let_go.wait(5)
            return real_acquire(name, holder_id, ttl_s=ttl_s)

        monkeypatch.setattr(backend, "lease_acquire", gated_acquire)

        async def _run():
            task = asyncio.ensure_future(mgr_mod.claim_user_message("chat_z", "submit-3"))
            await asyncio.to_thread(in_acquire.wait, 5)
            for _ in range(5):
                task.cancel()
                await asyncio.sleep(0)
            let_go.set()
            with pytest.raises(asyncio.CancelledError):
                await task

        asyncio.run(asyncio.wait_for(_run(), timeout=5))

    def test_the_worker_releases_a_claim_won_after_the_caller_gave_up(self, tmp_path, monkeypatch):
        """Devin review on #2944 (the ordering the shield/loop design still
        got wrong): the caller is cancelled WHILE the worker thread is
        blocked before it ever calls ``lease_acquire`` — only afterward is
        the worker allowed to proceed and actually win the lease. The old
        best-effort release fired immediately on cancellation, before the
        worker had won anything, so a lease won afterward stayed orphaned.
        The lock handshake instead has the WORKER release it, and only after
        the real acquire — so the release can never run before the win it is
        releasing."""
        import asyncio
        import threading

        import app.chat.manager as mgr_mod
        from app.coordination.factory import coordination

        backend = coordination()
        real_acquire = backend.lease_acquire
        real_release = backend.lease_release
        in_acquire = threading.Event()
        let_go = threading.Event()
        released = threading.Event()

        def gated_acquire(name, holder_id, *, ttl_s):
            in_acquire.set()  # the worker has reached the gate...
            let_go.wait(5)  # ...and blocks here, BEFORE calling the real acquire.
            return real_acquire(name, holder_id, ttl_s=ttl_s)

        def tracked_release(name, holder_id):
            real_release(name, holder_id)
            released.set()

        monkeypatch.setattr(backend, "lease_acquire", gated_acquire)
        monkeypatch.setattr(backend, "lease_release", tracked_release)

        async def _run():
            task = asyncio.ensure_future(mgr_mod.claim_user_message("chat_order", "submit-4"))
            await asyncio.to_thread(in_acquire.wait, 5)
            task.cancel()  # the caller gives up FIRST...
            with pytest.raises(asyncio.CancelledError):
                await task
            let_go.set()  # ...only now does the worker proceed and win the lease.
            await asyncio.to_thread(released.wait, 5)
            assert not await mgr_mod.is_user_message_claimed("chat_order", "submit-4")

        asyncio.run(_run())

    def test_the_thin_producer_claims_through_the_same_helper(self, tmp_path):
        """The forwarded path is where a role-split deployment persists, so a
        guard that lived only in the manager's process would not cover it."""
        from types import SimpleNamespace

        from app.chat.manager import UserMessageClaimBusy, produce_inbound_user_message

        mgr = _make_manager(tmp_path)

        async def _run():
            s = await mgr.create_session(user_email="u@x", surface=Surface.WEB)
            await produce_inbound_user_message(mgr._repo, mgr._config, s.id, "forwarded", client_msg_id="submit-1")
            # Round 10: the thin producer has no process cache, so a refused
            # claim is judged by the row alone. The frozen DuckDB backend
            # cannot look a submit id up (no column) — not confirmed, so the
            # second call reports the claim as busy rather than swallowing
            # the submit as a duplicate…
            with pytest.raises(UserMessageClaimBusy):
                await produce_inbound_user_message(mgr._repo, mgr._config, s.id, "forwarded", client_msg_id="submit-1")
            # …and where the row IS found (Postgres), it is dropped quietly.
            mgr._repo.get_message_by_client_msg_id = lambda session_id, client_msg_id: SimpleNamespace(id="msg-x")
            await produce_inbound_user_message(mgr._repo, mgr._config, s.id, "forwarded", client_msg_id="submit-1")
            msgs = [m for m in mgr._repo.list_messages(s.id) if m.role == "user"]
            assert len(msgs) == 1

        asyncio.run(_run())

    def test_a_duplicate_id_does_not_consume_the_senders_quota(self, tmp_path, monkeypatch):
        from types import SimpleNamespace

        from app.chat import manager as mgr_mod

        mgr = _make_manager(tmp_path)

        async def _refuse(*args, **kwargs):
            raise AssertionError("a duplicate must not be charged against the sender limits")

        monkeypatch.setattr(mgr_mod, "enforce_sender_limits", _refuse)
        monkeypatch.setattr(mgr, "_enforce_sender_limits", _refuse)

        async def _run():
            s = await mgr.create_session(user_email="u@x", surface=Surface.WEB)
            mgr._repo.get_message_by_client_msg_id = lambda session_id, client_msg_id: SimpleNamespace(id="msg-x")
            await mgr_mod.produce_inbound_user_message(mgr._repo, mgr._config, s.id, "again", client_msg_id="submit-1")
            await mgr.send_user_message(s.id, "again", client_msg_id="submit-1")
            assert [m for m in mgr._repo.list_messages(s.id) if m.role == "user"] == []

        asyncio.run(_run())

    def test_the_thin_producer_marks_a_publish_failure_that_came_after_its_persist(self, tmp_path):
        """Devin Review on #2701: a cross-gateway publish that fails AFTER the
        row was written must not read as "nothing was saved" — the client
        would resend and land a second row. The exception keeps its type
        (the Slack bot catches it) but carries the persisted row's id."""
        from app.chat import inbound
        from app.chat.manager import produce_inbound_user_message

        mgr = _make_manager(tmp_path)

        async def _run():
            s = await mgr.create_session(user_email="u@x", surface=Surface.WEB)

            async def _boom(*_a, **_k):
                raise inbound.InboundPublishFailed("redis said no")

            real = inbound.publish_inbound
            inbound.publish_inbound = _boom
            try:
                with pytest.raises(inbound.InboundPublishFailed) as excinfo:
                    await produce_inbound_user_message(
                        mgr._repo, mgr._config, s.id, "forwarded", client_msg_id="submit-9"
                    )
            finally:
                inbound.publish_inbound = real
            rows = [m for m in mgr._repo.list_messages(s.id) if m.role == "user"]
            assert len(rows) == 1
            assert excinfo.value.persisted_message_id == rows[0].id
            assert excinfo.value.client_msg_id == "submit-9"

        asyncio.run(_run())

    def test_the_thin_producer_restores_a_row_archived_after_it_read_the_session(self, tmp_path):
        """The forwarded path reads the session row, then runs limit checks, a
        claim and an append — and the empty-session GC can archive the row
        anywhere in that window.

        Keying the restore on that first read's ``archived`` therefore
        recreated the vanished-conversation defect on exactly the role-split
        delivery this path serves (Devin review on this PR), so the restore is
        unconditional and the repository's own read decides.
        """
        import dataclasses

        from app.chat.manager import produce_inbound_user_message

        mgr = _make_manager(tmp_path)

        async def _run():
            s = await mgr.create_session(user_email="u@x", surface=Surface.WEB)

            class _StaleReadRepo:
                """Hands out the PRE-archive row, like a read that happened a
                moment before the sweep landed; every write goes to the real
                repository."""

                def __init__(self, inner):
                    self._inner = inner

                def get_session(self, chat_id):
                    row = self._inner.get_session(chat_id)
                    return None if row is None else dataclasses.replace(row, archived=False)

                def __getattr__(self, name):
                    return getattr(self._inner, name)

            mgr._repo.archive_session(s.id)
            assert mgr._repo.get_session(s.id).archived is True

            await produce_inbound_user_message(
                _StaleReadRepo(mgr._repo), mgr._config, s.id, "forwarded", client_msg_id="submit-1"
            )

            restored = mgr._repo.get_session(s.id)
            assert restored.archived is False, "a forwarded turn left its conversation out of the history"

        asyncio.run(_run())

    def test_the_accepted_id_map_is_bounded(self, tmp_path):
        from app.chat.manager import _ACCEPTED_MSG_IDS_MAX_ENTRIES

        mgr = _make_manager(tmp_path)
        for i in range(_ACCEPTED_MSG_IDS_MAX_ENTRIES + 50):
            mgr._note_accepted("chat_x", f"id-{i}")
        assert len(mgr._accepted_msg_ids) == _ACCEPTED_MSG_IDS_MAX_ENTRIES
        # Oldest evicted, newest kept.
        assert not mgr._already_accepted("chat_x", "id-0")
        assert mgr._already_accepted("chat_x", f"id-{_ACCEPTED_MSG_IDS_MAX_ENTRIES + 49}")


# ---------------------------------------------------------------------------
# (2) the client can find out a turn is running
# ---------------------------------------------------------------------------


class TestTurnInFlightIsObservable:
    def test_accessor_reflects_the_live_flag(self, tmp_path):
        mgr = _make_manager(tmp_path)

        async def _run():
            s = await mgr.create_session(user_email="u@x", surface=Surface.WEB)
            assert mgr.is_turn_in_flight(s.id) is False  # not even live
            live = _seat_live(mgr, s.id, turn_in_flight=True)
            assert mgr.is_turn_in_flight(s.id) is True
            live.turn_in_flight = False
            assert mgr.is_turn_in_flight(s.id) is False

        asyncio.run(_run())

    def test_unknown_session_is_false_not_an_error(self, tmp_path):
        mgr = _make_manager(tmp_path)
        assert mgr.is_turn_in_flight("chat_nope") is False

    def test_ready_frame_carries_the_verdict(self, tmp_path):
        """The client's pre-socket guess (the ticket) is corrected here — in
        both directions."""
        mgr = _make_manager(tmp_path)

        async def _run():
            s = await mgr.create_session(user_email="u@x", surface=Surface.WEB)
            live = _seat_live(mgr, s.id, turn_in_flight=True)
            ws = MagicMock()
            ws.send_json = AsyncMock()
            await mgr._seat_sink(live, ws, is_primary=True)
            ready = [c.args[0] for c in ws.send_json.call_args_list if c.args[0].get("type") == "ready"]
            assert ready and ready[0]["turn_in_flight"] is True

        asyncio.run(_run())


class TestTicketReportsTurnInFlight:
    """``POST /sessions/{id}/ticket`` is the last call before the socket, so it
    is where the client learns to paint the working state."""

    def _client(self):
        from fastapi.testclient import TestClient

        from tests.test_chat_api import _make_app

        return TestClient(_make_app(chat_enabled=True))

    def test_flag_is_false_for_an_idle_session(self):
        client = self._client()
        chat_id = client.post("/api/chat/sessions", json={"surface": "web"}).json()["id"]
        body = client.post(f"/api/chat/sessions/{chat_id}/ticket").json()
        assert body["turn_in_flight"] is False

    def test_flag_is_true_while_a_turn_runs(self):
        client = self._client()
        chat_id = client.post("/api/chat/sessions", json={"surface": "web"}).json()["id"]
        mgr = client.app.state.chat_manager
        live = MagicMock()
        live.turn_in_flight = True
        mgr._live[chat_id] = live
        body = client.post(f"/api/chat/sessions/{chat_id}/ticket").json()
        assert body["turn_in_flight"] is True

    def test_ticket_still_mints_without_a_chat_manager(self):
        """An api-role replica hosts no sessions. It must still mint tickets —
        it just reports False, which is the pre-#1973 client behavior."""
        from fastapi.testclient import TestClient

        from tests.test_chat_api import _make_app

        app = _make_app(chat_enabled=True)
        repo = app.state.chat_repo
        session = repo.create_session(user_email="alice@test.com", surface=Surface.WEB)
        del app.state.chat_manager
        client = TestClient(app)
        r = client.post(f"/api/chat/sessions/{session.id}/ticket")
        assert r.status_code == 201
        assert r.json()["turn_in_flight"] is False


class TestWsRouteThreadsTheIdempotencyKey:
    def test_ws_stream_reads_client_msg_id_and_caps_it(self):
        src = Path("app/api/chat.py").read_text(encoding="utf-8")
        assert 'raw_cmid = frame.get("client_msg_id")' in src
        assert "raw_cmid[:128]" in src
        # Owner + co-drive sockets both hand the id to the ONE shared delivery
        # helper (TEAG-126, Devin Review on #2701), which threads it into the
        # manager call.
        assert src.count("await _deliver_user_msg(") == 2, "owner + co-drive sockets both"
        helper = src[src.index("async def _deliver_user_msg(") : src.index("async def ws_stream(")]
        assert "client_msg_id=client_msg_id" in helper


# ---------------------------------------------------------------------------
# (3) + (4) client restore contract — static-source guards
# ---------------------------------------------------------------------------


def _chat_js() -> str:
    return CHAT_JS.read_text(encoding="utf-8")


def _slice(js: str, start_marker: str, end_marker: str) -> str:
    """`end_marker` is whatever declaration follows the one under test, so it
    moves whenever that neighbour does. The markers below were
    `chatErrorCopy` until the copy helpers moved to `chat_errors.js` (one home
    for the sentences, shared with /_debug/error-surfaces); `handleFrame` is
    openSession's neighbour now. A move fails here with a bare ValueError —
    the fix is to re-point the marker, not to change what is asserted."""
    start = js.index(start_marker)
    return js[start : js.index(end_marker, start)]


@pytest.mark.parametrize("stop_mode", ["cancel", "shutdown"])
def test_workspace_preparation_keeps_same_user_serialized_until_owned_writes_settle(tmp_path, stop_mode):
    import threading

    from app.chat.workspace_preparation import WorkspacePreparation

    async def run():
        preparations = WorkspacePreparation()
        entered = asyncio.Event()
        release = threading.Event()
        order = []
        loop = asyncio.get_running_loop()

        def first_write():
            (tmp_path / "first.txt").write_text("started")
            order.append("first-started")
            loop.call_soon_threadsafe(entered.set)
            assert release.wait(10)
            (tmp_path / "first.txt").write_text("finished")
            order.append("first-finished")

        def second_write():
            order.append("second")
            (tmp_path / "second.txt").write_text("finished")
            return "second"

        def other_write():
            order.append("other")
            (tmp_path / "other.txt").write_text("finished")
            return "other"

        first = asyncio.create_task(preparations.run("Owner@example.com", first_write, offload=True))
        second = None
        closing = None
        try:
            await asyncio.wait_for(entered.wait(), 5)
            second = asyncio.create_task(preparations.run("owner@example.com", second_write, offload=False))
            assert await preparations.run("other@example.com", other_write, offload=True) == "other"
            assert order == ["first-started", "other"]
            assert not second.done()
            if stop_mode == "cancel":
                first.cancel()
                await asyncio.sleep(0)
                first.cancel()
                await asyncio.sleep(0)
                assert not first.done() and not second.done()
            else:
                closing = asyncio.create_task(preparations.close())
                await asyncio.sleep(0)
                assert not closing.done()
            assert (tmp_path / "first.txt").read_text() == "started"
            assert not (tmp_path / "second.txt").exists()
            release.set()
            with pytest.raises(asyncio.CancelledError):
                await first
            if closing is None:
                assert await second == "second"
                assert order == ["first-started", "other", "first-finished", "second"]
            else:
                await closing
                with pytest.raises(asyncio.CancelledError):
                    await second
                assert order == ["first-started", "other", "first-finished"]
            assert (tmp_path / "first.txt").read_text() == "finished"
        finally:
            release.set()
            await preparations.close()
            await asyncio.gather(first, *([second] if second is not None else []), return_exceptions=True)

    asyncio.run(run())
