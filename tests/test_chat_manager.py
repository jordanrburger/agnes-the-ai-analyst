"""ChatManager tests — Task 5.1: create_session (+ 5.2: attach/send/cancel/crash).

Uses asyncio.run() per the project convention (no pytest-asyncio required).
See tests/test_chat_subprocess_provider.py for precedent.
"""

import asyncio
import contextlib
import dataclasses
import json
import logging
import time
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.chat.config import ChatConfig
from app.chat.manager import (
    ChatManager,
    ChatShuttingDown,
    LiveSession,
    SinkEntry,
    daily_spend_usd,
    frame_spend_usd,
)
from app.chat.persistence import ChatRepository
from app.chat.provider import RUNNER_UNREACHABLE_RC
from app.chat.runner import turn_stopped_no_answer_message
from app.chat.types import RELAY_PROTOCOL_VERSION, SessionState, Surface
from app.chat.workdir import WorkdirManager
from app.coordination.factory import reset_coordination_for_tests
from tests.chat_fakes import FakeHandle, FakeWS, _wait_until


@pytest.fixture(autouse=True)
def _reset_coordination():
    """The per-sender message-rate window and daily-token counters
    (wave-2C task 4) now live in the coordination-backend singleton, which
    persists across tests in this file that reuse the same "u@x" identity
    — reset it so one test's rate/quota usage never bleeds into another's."""
    reset_coordination_for_tests()
    yield
    reset_coordination_for_tests()


def _make_workdir_mgr(tmp_path: Path, repo: ChatRepository) -> WorkdirManager:
    bundled = tmp_path / "bundled"
    bundled.mkdir()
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


@pytest.fixture
def manager(tmp_path: Path) -> ChatManager:
    conn = migrated_system_db()
    repo = ChatRepository(conn)
    workdir_mgr = _make_workdir_mgr(tmp_path, repo)
    provider = MagicMock()
    provider.spawn = AsyncMock()
    return ChatManager(
        provider=provider,
        workdir_mgr=workdir_mgr,
        repo=repo,
        # Pin the native provider: this suite exercises the runner-frame path
        # and asserts on chat_<hex> session ids, which `engine_session_id`
        # replaces with UUIDs under the (default) kai-agent provider.
        config=ChatConfig(enabled=True, concurrency_per_user=2, provider="docker"),
    )


# ---------------------------------------------------------------------------
# Task 5.1 tests
# ---------------------------------------------------------------------------


def test_create_session_persists(manager: ChatManager):
    async def _run():
        s = await manager.create_session(user_email="u@x", surface=Surface.WEB)
        assert s.id.startswith("chat_")
        assert s.surface == Surface.WEB

    asyncio.run(_run())


def test_create_session_web_archives_prior_empty(manager: ChatManager):
    """Clicking '+ New chat' repeatedly should never accumulate orphan
    Untitled-chat rows. create_session on the WEB surface soft-archives
    every empty session this user has, except the just-created one."""

    async def _run():
        a = await manager.create_session(user_email="u@x", surface=Surface.WEB)
        b = await manager.create_session(user_email="u@x", surface=Surface.WEB)
        # `a` has zero messages → should be archived by `b`'s create.
        ar = manager._repo.get_session(a.id)
        br = manager._repo.get_session(b.id)
        assert ar is not None and ar.archived is True
        assert br is not None and br.archived is False

    asyncio.run(_run())


def test_create_session_web_does_not_archive_sessions_with_messages(
    manager: ChatManager,
):
    async def _run():
        a = await manager.create_session(user_email="u@x", surface=Surface.WEB)
        manager._repo.append_message(session_id=a.id, role="user", content="hi")
        _ = await manager.create_session(user_email="u@x", surface=Surface.WEB)
        ar = manager._repo.get_session(a.id)
        assert ar is not None and ar.archived is False

    asyncio.run(_run())


def test_create_session_web_spares_an_empty_session_that_is_open(manager: ChatManager):
    """The GC collects ORPHANS, and an empty session somebody has open is not
    one.

    A second browser tab holds a session that has not been typed into yet;
    the sweep archived it, the tab then filled it with real turns, and
    nothing un-archives a row — so the conversation grew in the transcript
    store while never appearing in its owner's history again. Everything the
    manager can see as live is excluded now.
    """

    from datetime import datetime

    from app.chat.manager import LiveSession

    async def _run():
        a = await manager.create_session(user_email="u@x", surface=Surface.WEB)
        # What attaching does: the session joins the live registry. States
        # NEW/ACTIVE/IDLE are "somebody is holding this" — the same predicate
        # the concurrency cap counts.
        manager._live[a.id] = LiveSession(
            chat_id=a.id,
            user_email="u@x",
            state=SessionState.ACTIVE,
            handle=None,
            started_at=datetime.now(UTC),
            last_activity=datetime.now(UTC),
        )
        b = await manager.create_session(user_email="u@x", surface=Surface.WEB)

        ar = manager._repo.get_session(a.id)
        br = manager._repo.get_session(b.id)
        assert ar is not None and ar.archived is False, "a session someone has open was archived"
        assert br is not None and br.archived is False

    asyncio.run(_run())


def test_create_session_web_still_collects_an_empty_session_nobody_holds(
    manager: ChatManager,
):
    """The other half of the same rule: a DEAD live entry is a tab that is
    gone, so its empty session is exactly the orphan this sweep was written
    for — the fix must not turn the GC off."""

    from datetime import datetime

    from app.chat.manager import LiveSession

    async def _run():
        a = await manager.create_session(user_email="u@x", surface=Surface.WEB)
        manager._live[a.id] = LiveSession(
            chat_id=a.id,
            user_email="u@x",
            state=SessionState.DEAD,
            handle=None,
            started_at=datetime.now(UTC),
            last_activity=datetime.now(UTC),
        )
        await manager.create_session(user_email="u@x", surface=Surface.WEB)

        ar = manager._repo.get_session(a.id)
        assert ar is not None and ar.archived is True

    asyncio.run(_run())


def test_create_session_enforces_the_cap_an_admin_just_saved(manager: ChatManager, tmp_path, monkeypatch):
    """The cap is resolved per create, so raising it in /admin/server-config
    hands out the next slot without a restart — restarting to apply a limit
    would kill every conversation currently running, which is the opposite of
    what the operator is trying to do.

    The manager's own config still says 2 throughout: what changes is the
    overlay file the panel writes.
    """
    import app.instance_config as ic
    from app.chat.manager import ConcurrencyCapHit, LiveSession
    from app.chat.types import SessionState

    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    state = tmp_path / "state"
    state.mkdir(parents=True, exist_ok=True)

    def _hold(chat_id: str) -> None:
        """Make `chat_id` count against the cap, the way an attach does."""
        from datetime import datetime

        manager._live[chat_id] = LiveSession(
            chat_id=chat_id,
            user_email="u@x",
            state=SessionState.ACTIVE,
            handle=None,
            started_at=datetime.now(UTC),
            last_activity=datetime.now(UTC),
        )

    async def _run():
        (state / "instance.yaml").write_text("instance:\n  name: test\n")
        ic.reset_cache()
        # Nothing saved → the cap this process booted with (2) is in force.
        _hold((await manager.create_session(user_email="u@x", surface=Surface.WEB)).id)
        _hold((await manager.create_session(user_email="u@x", surface=Surface.WEB)).id)
        with pytest.raises(ConcurrencyCapHit):
            await manager.create_session(user_email="u@x", surface=Surface.WEB)

        # The admin raises it. No restart, no new ChatManager.
        (state / "instance.yaml").write_text("chat:\n  concurrency_per_user: 3\n")
        ic.reset_cache()
        third = await manager.create_session(user_email="u@x", surface=Surface.WEB)
        _hold(third.id)
        with pytest.raises(ConcurrencyCapHit):
            await manager.create_session(user_email="u@x", surface=Surface.WEB)

    try:
        asyncio.run(_run())
    finally:
        ic.reset_cache()


# ---------------------------------------------------------------------------
# TEAG-214 / #2833: idle and awaiting-answer conversations do not hold a slot
# ---------------------------------------------------------------------------


def _hold_at(manager: ChatManager, chat_id: str, user_email: str, **live_kwargs) -> None:
    """Like the `_hold` helpers above, but lets the caller set the
    turn-lifecycle fields `session_counts_toward_cap` reads (`turn_id`,
    `turn_in_flight`, `pending_questions`, `pending_approvals`) instead of
    leaving them at their brand-new defaults — or override any other field
    (e.g. `handle`, for a test that goes on to call `send_user_message`,
    which refuses `SessionNotFound` for `handle=None`)."""
    from datetime import datetime

    from app.chat.manager import LiveSession
    from app.chat.types import SessionState

    defaults = {
        "chat_id": chat_id,
        "user_email": user_email,
        "state": SessionState.ACTIVE,
        "handle": None,
        "started_at": datetime.now(UTC),
        "last_activity": datetime.now(UTC),
    }
    defaults.update(live_kwargs)
    manager._live[chat_id] = LiveSession(**defaults)


def test_a_finished_conversation_does_not_count_toward_the_cap(manager: ChatManager):
    """A conversation that completed its turn and has nothing pending is
    `idle` by `derive_state()` — left open in a tab, it must not block a 4th
    conversation the way it did before TEAG-214 / #2833."""

    async def _run():
        for _ in range(2):
            s = await manager.create_session(user_email="u@x", surface=Surface.WEB)
            # turn_id set + turn_in_flight False + nothing pending = a turn
            # that ran and ended, not a session that never started one.
            _hold_at(manager, s.id, "u@x", turn_id="t-1", turn_in_flight=False)
        third = await manager.create_session(user_email="u@x", surface=Surface.WEB)
        assert manager._repo.get_session(third.id).user_email == "u@x"

    asyncio.run(_run())


def test_a_conversation_awaiting_an_answer_does_not_count_toward_the_cap(manager: ChatManager):
    """A question card can wait `chat.question_timeout_seconds` (30 min) for
    an answer — it must not hold a slot for that whole span."""

    async def _run():
        for _ in range(2):
            s = await manager.create_session(user_email="u@x", surface=Surface.WEB)
            _hold_at(
                manager,
                s.id,
                "u@x",
                turn_id="t-1",
                turn_in_flight=True,
                pending_questions={"q1": {}},
            )
        third = await manager.create_session(user_email="u@x", surface=Surface.WEB)
        assert manager._repo.get_session(third.id).user_email == "u@x"

    asyncio.run(_run())


def test_a_conversation_awaiting_approval_still_counts_toward_the_cap(manager: ChatManager):
    """Deliberately out of scope (Monika, 2026-09-24, TEAG-214 plan doc): the
    ticket names idle and awaiting-answer only — an approval card still holds
    its slot."""

    async def _run():
        for _ in range(2):
            s = await manager.create_session(user_email="u@x", surface=Surface.WEB)
            _hold_at(
                manager,
                s.id,
                "u@x",
                turn_id="t-1",
                turn_in_flight=True,
                pending_approvals={"a1": {}},
            )
        with pytest.raises(ConcurrencyCapHit):
            await manager.create_session(user_email="u@x", surface=Surface.WEB)

    from app.chat.manager import ConcurrencyCapHit

    asyncio.run(_run())


def test_a_running_conversation_still_counts_toward_the_cap(manager: ChatManager):
    """The fix narrows what counts — it must not also stop counting the one
    thing the cap actually exists to bound: a turn genuinely in flight."""

    async def _run():
        for _ in range(2):
            s = await manager.create_session(user_email="u@x", surface=Surface.WEB)
            _hold_at(manager, s.id, "u@x", turn_id="t-1", turn_in_flight=True)
        with pytest.raises(ConcurrencyCapHit):
            await manager.create_session(user_email="u@x", surface=Surface.WEB)

    from app.chat.manager import ConcurrencyCapHit

    asyncio.run(_run())


def test_a_conversation_that_never_started_a_turn_still_counts_toward_the_cap(manager: ChatManager):
    """A brand-new, unattached-to-yet session is indistinguishable from
    `idle` by `derive_state()` alone (turn_id is None either way) — but
    excluding it would let unlimited empty tabs bypass the cap, a bigger
    change than "a finished or waiting conversation should not". It must
    keep counting exactly as it always has."""

    async def _run():
        for _ in range(2):
            s = await manager.create_session(user_email="u@x", surface=Surface.WEB)
            _hold_at(manager, s.id, "u@x")  # turn_id defaults to None
        with pytest.raises(ConcurrencyCapHit):
            await manager.create_session(user_email="u@x", surface=Surface.WEB)

    from app.chat.manager import ConcurrencyCapHit

    asyncio.run(_run())


def test_a_foreign_session_with_no_published_status_still_counts(manager: ChatManager, monkeypatch):
    """A session live on another gateway with no cross-replica status
    snapshot (never published, expired, or an unreadable coordination read)
    still counts — in practice indistinguishable from a never-turned local
    session (any turn publishes a snapshot that outlives any live lease), so
    it takes the same "never turned, always counts" rule rather than the
    cap's usual fail-open-on-uncertainty direction. Pinned by
    `test_concurrency_cap_counts_sessions_across_gateways`
    (`tests/test_chat_inbound.py`): a gateway with no local sessions must
    still enforce the cap from leases alone."""
    import app.chat.manager as manager_mod
    from app.chat.manager import ConcurrencyCapHit

    monkeypatch.setattr(manager_mod, "foreign_lease_session_ids", lambda *_a, **_kw: {"foreign-1", "foreign-2"})

    async def _run():
        # Cap is 2 and both slots are, per the (mocked) foreign-lease term,
        # held elsewhere. Neither has a published status, but that must not
        # be read as "neither counts" — this create is still refused.
        with pytest.raises(ConcurrencyCapHit):
            await manager.create_session(user_email="u@x", surface=Surface.WEB)

    asyncio.run(_run())


def test_a_foreign_session_published_as_running_counts(manager: ChatManager, monkeypatch):
    """The cross-replica half of the same fix: a session on another gateway
    that published `running` still occupies its slot."""
    import app.chat.manager as manager_mod
    from app.chat.session_status import publish_session_status

    monkeypatch.setattr(manager_mod, "foreign_lease_session_ids", lambda *_a, **_kw: {"foreign-1", "foreign-2"})
    for chat_id in ("foreign-1", "foreign-2"):
        publish_session_status(
            "u@x",
            {
                "chat_id": chat_id,
                "state": "running",
                "outcome": None,
                "turn_id": "t-1",
                "at": "2026-09-24T00:00:00+00:00",
            },
        )

    async def _run():
        from app.chat.manager import ConcurrencyCapHit

        with pytest.raises(ConcurrencyCapHit):
            await manager.create_session(user_email="u@x", surface=Surface.WEB)

    asyncio.run(_run())


def test_last_turn_marker_is_none_for_a_session_with_no_messages(manager: ChatManager):
    """The "never turned" reading (``turn_id is None`` counts unconditionally)
    must stay reachable for a genuinely fresh session — `_last_turn_marker`
    only seeds a value once there is real history to seed it from."""

    async def _run():
        s = await manager.create_session(user_email="u@x", surface=Surface.WEB)
        assert manager._last_turn_marker(s.id) is None

    asyncio.run(_run())


def test_last_turn_marker_reuses_the_persisted_turn_id(manager: ChatManager, monkeypatch):
    """Where a backend keeps the column (Postgres — this fixture's own
    DuckDB repo has none, matching the frozen A3 backend's real behavior
    below), the real ``turn_id`` wins over the message-id fallback."""

    async def _run():
        s = await manager.create_session(user_email="u@x", surface=Surface.WEB)
        msg = SimpleNamespace(turn_id="t-abc", id="msg-should-not-be-used")
        monkeypatch.setattr(manager._repo, "list_recent_messages", lambda *a, **kw: [msg])
        assert manager._last_turn_marker(s.id) == "t-abc"

    asyncio.run(_run())


def test_last_turn_marker_falls_back_to_the_message_id_without_a_turn_id(manager: ChatManager):
    """A legacy row (pre turn_id column) or any row on the frozen DuckDB
    backend (which drops the column on write, A3) has `turn_id=None` despite
    being real history — the marker must still be non-None."""

    async def _run():
        s = await manager.create_session(user_email="u@x", surface=Surface.WEB)
        msg = manager._repo.append_message(session_id=s.id, role="user", content="hi")
        assert msg.turn_id is None
        assert manager._last_turn_marker(s.id) == msg.id

    asyncio.run(_run())


def test_resume_from_row_seeds_turn_id_so_a_reconnected_idle_session_does_not_count(manager: ChatManager, monkeypatch):
    """Devin review on #2862 ("Reopened conversations reclaim cap slots"):
    before this fix, `_resume_from_row` always built a `LiveSession` with
    `turn_id=None`, which `session_counts_toward_cap` reads as "never
    turned, so it always counts" — wrongly keeping an ALREADY-ANSWERED
    conversation counted forever across a crash respawn or a post-restart
    resume, the exact bug TEAG-214 was fixing for the create-time path."""
    import app.chat.manager as manager_mod

    monkeypatch.setattr(manager_mod, "ticket_repo", lambda: _FakeTicketRepo())

    async def _run():
        s = await manager.create_session(user_email="u@x", surface=Surface.WEB)
        manager._repo.append_message(session_id=s.id, role="user", content="hi", turn_id="t-old")
        manager._repo.append_message(session_id=s.id, role="assistant", content="hello", turn_id="t-old")
        manager._repo.set_sandbox_ref(s.id, sandbox_id="sbx-reconnect", runner_pid=99)
        assert manager._repo.confirm_runner_protocol(
            s.id, sandbox_id="sbx-reconnect", runner_pid=99, version=RELAY_PROTOCOL_VERSION
        )
        row = manager._repo.get_session(s.id)
        assert row is not None

        manager._provider.resume = AsyncMock(return_value=FakeHandle())
        live = await manager._resume_from_row(row)
        assert live is not None
        # Not asserted as the literal "t-old": this fixture's DuckDB repo has
        # no turn_id column at all (A3 — see _last_turn_marker's docstring),
        # so the real seeded value here is the assistant message's own id,
        # exactly like test_last_turn_marker_falls_back_to_the_message_id_
        # without_a_turn_id. What matters for THIS bug is that it is seeded
        # at all — non-None is what stops the "never turned" misread.
        assert live.turn_id is not None
        # A resumed session that answered its last turn is idle by
        # derive_state() (no pending, no turn in flight) — must not count.
        from app.chat.session_status import session_counts_toward_cap

        assert session_counts_toward_cap(s.id, live) is False
        await manager.kill(s.id, reason="test_done")

    asyncio.run(_run())


def test_send_user_message_on_an_idle_session_enforces_the_cap(manager: ChatManager):
    """Devin review on #2862 ("Idle turns bypass concurrency cap"): the cap
    was only ever checked at create_session — a reader could always free a
    slot by resuming an old, idle conversation into a running turn instead
    of creating a new one. `send_user_message` must refuse that resume the
    same way create_session refuses the equivalent create."""
    from app.chat.manager import ConcurrencyCapHit

    async def _run():
        idle = await manager.create_session(user_email="u@x", surface=Surface.WEB)
        # A non-None handle: send_user_message refuses SessionNotFound for
        # handle=None before it ever reaches the cap check this test guards.
        _hold_at(manager, idle.id, "u@x", turn_id="t-1", turn_in_flight=False, handle=MagicMock())
        running_1 = await manager.create_session(user_email="u@x", surface=Surface.WEB)
        _hold_at(manager, running_1.id, "u@x", turn_id="t-2", turn_in_flight=True)
        running_2 = await manager.create_session(user_email="u@x", surface=Surface.WEB)
        _hold_at(manager, running_2.id, "u@x", turn_id="t-3", turn_in_flight=True)
        # Both cap slots (2) are held by the two running conversations —
        # resuming the idle one into a turn must be refused exactly like a
        # 3rd create_session would be.
        with pytest.raises(ConcurrencyCapHit):
            await manager.send_user_message(idle.id, "continue?", sender_email="u@x")

    asyncio.run(_run())


def test_deliver_question_answer_on_an_awaiting_answer_session_enforces_the_cap(manager: ChatManager):
    """The other resume path Devin's review named: answering a pending
    question is the other place a session leaves `awaiting_answer` for
    `running`, and it never went through send_user_message's checks."""
    from app.chat.manager import LiveSession
    from app.chat.types import SessionState

    async def _run():
        waiting = await manager.create_session(user_email="u@x", surface=Surface.WEB)
        manager._live[waiting.id] = LiveSession(
            chat_id=waiting.id,
            user_email="u@x",
            state=SessionState.ACTIVE,
            handle=MagicMock(),
            started_at=datetime.now(UTC),
            last_activity=datetime.now(UTC),
            turn_id="t-1",
            turn_in_flight=True,
            pending_questions={"q1": {}},
        )
        running_1 = await manager.create_session(user_email="u@x", surface=Surface.WEB)
        _hold_at(manager, running_1.id, "u@x", turn_id="t-2", turn_in_flight=True)
        running_2 = await manager.create_session(user_email="u@x", surface=Surface.WEB)
        _hold_at(manager, running_2.id, "u@x", turn_id="t-3", turn_in_flight=True)

        delivery = await manager.deliver_question_answer(waiting.id, "q1", answers={"answer": "42"}, sender_email="u@x")
        assert delivery.reason == "concurrency_cap"
        # The card stays open — nothing was delivered to the runner, so the
        # reader can free a slot and try again rather than losing the answer.
        assert "q1" in manager._live[waiting.id].pending_questions

    asyncio.run(_run())


def test_deliver_question_answer_dismissal_is_exempt_from_the_cap(manager: ChatManager):
    """A dismissal ends the turn rather than resuming it — it can only FREE
    a slot, never take one, so it must not be refused at the cap."""
    from app.chat.manager import LiveSession
    from app.chat.types import SessionState

    async def _run():
        waiting = await manager.create_session(user_email="u@x", surface=Surface.WEB)
        manager._live[waiting.id] = LiveSession(
            chat_id=waiting.id,
            user_email="u@x",
            state=SessionState.ACTIVE,
            handle=MagicMock(),
            started_at=datetime.now(UTC),
            last_activity=datetime.now(UTC),
            turn_id="t-1",
            turn_in_flight=True,
            pending_questions={"q1": {}},
        )
        running_1 = await manager.create_session(user_email="u@x", surface=Surface.WEB)
        _hold_at(manager, running_1.id, "u@x", turn_id="t-2", turn_in_flight=True)
        running_2 = await manager.create_session(user_email="u@x", surface=Surface.WEB)
        _hold_at(manager, running_2.id, "u@x", turn_id="t-3", turn_in_flight=True)

        delivery = await manager.deliver_question_answer(waiting.id, "q1", dismissed=True, sender_email="u@x")
        assert delivery.reason != "concurrency_cap"

    asyncio.run(_run())


def test_concurrency_cap_reservation_closes_the_check_then_act_race(manager: ChatManager):
    """Devin review on #2862 ("Concurrent resumes exceed conversation
    cap"): checking the cap and then, several `await`s later, actually
    starting the turn is a check-then-act race — two concurrent resumes for
    two different idle sessions of the SAME user could each observe the
    same "one slot free" snapshot and both proceed. Proven directly: a
    SECOND idle session's resume is refused while the FIRST's reservation
    is still outstanding, even though NEITHER has actually started running
    yet (turn_in_flight is still False on both) — exactly the window the
    old bare `session_counts_toward_cap` check got wrong."""
    from app.chat.manager import ConcurrencyCapHit

    manager._config = dataclasses.replace(manager._config, concurrency_per_user=1)

    async def _run():
        a = await manager.create_session(user_email="u@x", surface=Surface.WEB)
        _hold_at(manager, a.id, "u@x", turn_id="t-a", turn_in_flight=False)
        b = await manager.create_session(user_email="u@x", surface=Surface.WEB)
        _hold_at(manager, b.id, "u@x", turn_id="t-b", turn_in_flight=False)
        live_a = manager._live[a.id]
        live_b = manager._live[b.id]

        reserved_a = await manager._enforce_concurrency_cap_on_resume("u@x", a.id, live_a)
        assert reserved_a is True
        with pytest.raises(ConcurrencyCapHit):
            await manager._enforce_concurrency_cap_on_resume("u@x", b.id, live_b)

        # Releasing A's reservation (its resume failed, or its turn started
        # and turn_in_flight now does the counting instead) frees the slot
        # A was holding — B can take it.
        manager._release_resume_reservation(a.id)
        reserved_b = await manager._enforce_concurrency_cap_on_resume("u@x", b.id, live_b)
        assert reserved_b is True
        manager._release_resume_reservation(b.id)

    asyncio.run(_run())


def test_create_session_sees_a_pending_resume_reservation(manager: ChatManager):
    """Devin review follow-up on #2862 ("New conversations bypass pending
    resume slots"): a resume reservation (the fix directly above this test)
    closed resume-vs-resume races, but create_session read only
    `session_counts_toward_cap` — blind to `_resuming_chat_ids` — and used
    no lock, so a create could still slip into the same window a pending
    resume was holding open. A reservation must count as taken from
    create_session's side too."""
    from app.chat.manager import ConcurrencyCapHit

    manager._config = dataclasses.replace(manager._config, concurrency_per_user=1)

    async def _run():
        idle = await manager.create_session(user_email="u@x", surface=Surface.WEB)
        _hold_at(manager, idle.id, "u@x", turn_id="t-1", turn_in_flight=False)
        live = manager._live[idle.id]

        reserved = await manager._enforce_concurrency_cap_on_resume("u@x", idle.id, live)
        assert reserved is True
        # The one slot (cap=1) is held by the pending reservation, not by
        # any actually-running session — create_session must still refuse.
        with pytest.raises(ConcurrencyCapHit):
            await manager.create_session(user_email="u@x", surface=Surface.WEB)

        manager._release_resume_reservation(idle.id)

    asyncio.run(_run())


def test_create_session_skips_the_gc_when_it_cannot_see_other_gateways(manager: ChatManager, monkeypatch):
    """The sweep fails CLOSED.

    The cap fails open on a coordination outage — refusing to start a
    conversation because a lease store is down is the worse error. This sweep
    cannot: an incomplete "what is live" answer is a list of rows to ARCHIVE,
    and the row it cannot see is a conversation somebody is holding on another
    gateway. Some `Untitled chat` rows until the next create is the cheaper
    failure (Devin review on this PR).
    """
    import app.chat.manager as manager_mod

    def _boom(*_a, **_kw):
        raise RuntimeError("coordination is down")

    monkeypatch.setattr(manager_mod, "foreign_lease_session_ids", _boom)

    async def _run():
        abandoned = await manager.create_session(user_email="u@x", surface=Surface.WEB)
        await manager.create_session(user_email="u@x", surface=Surface.WEB)

        row = manager._repo.get_session(abandoned.id)
        assert row is not None and row.archived is False, "the sweep ran on a partial view of what is live"

    asyncio.run(_run())


def test_create_session_slack_dm_does_not_run_empty_gc(manager: ChatManager):
    """The empty-session GC is web-only — Slack DM/thread surfaces
    de-dupe via channel/thread id at the manager layer and their
    "empty" sessions are intentionally kept for re-attach."""

    async def _run():
        # First Slack DM session, no messages.
        a = await manager.create_session(
            user_email="u@x",
            surface=Surface.SLACK_DM,
            slack_channel_id="C1",
        )
        # Create a WEB session for the same user — must not touch `a`.
        _ = await manager.create_session(user_email="u@x", surface=Surface.WEB)
        ar = manager._repo.get_session(a.id)
        assert ar is not None and ar.archived is False

    asyncio.run(_run())


def test_create_session_disabled_raises(manager: ChatManager):
    """create_session raises RuntimeError when chat.enabled is False."""
    disabled_mgr = ChatManager(
        provider=manager._provider,
        workdir_mgr=manager._workdir_mgr,
        repo=manager._repo,
        config=ChatConfig(enabled=False),
    )

    async def _run():
        with pytest.raises(RuntimeError, match="chat.enabled is false"):
            await disabled_mgr.create_session(user_email="u@x", surface=Surface.WEB)

    asyncio.run(_run())


# FakeHandle and FakeWS live in tests/chat_fakes (imported above).

# ---------------------------------------------------------------------------
# Task 5.2 tests
# ---------------------------------------------------------------------------


def test_spawn_sets_agnes_server_not_agnes_api(manager: ChatManager, tmp_path, monkeypatch):
    """The runner env must carry AGNES_SERVER (the var the CLI reads) sourced
    from SERVER_URL — not the dead AGNES_API the CLI ignores."""
    monkeypatch.setenv("SERVER_URL", "https://chat.example.com")
    monkeypatch.setattr("app.auth.access.mint_session_jwt", lambda *a, **k: "tok")

    captured = {}

    async def fake_spawn(**kw):
        captured.update(kw)
        return FakeHandle()

    manager._provider.spawn = fake_spawn

    async def _run():
        s = await manager.create_session(user_email="u@x", surface=Surface.WEB)
        sess = manager._repo.get_session(s.id)
        await manager._spawn_runner(sess, tmp_path)

    asyncio.run(_run())

    env = captured["env"]
    assert env["AGNES_SERVER"] == "https://chat.example.com"
    assert "AGNES_API" not in env
    # Chat sandbox secret broker (2026-07-14): the real session JWT is never
    # forwarded into the sandbox env — it flows to the runner via a
    # ticket_push stdin frame instead (see tests/test_chat_manager.py's
    # secret-broker section below).
    assert "AGNES_TOKEN" not in env


def test_spawn_runner_env_forwards_configured_brand(manager: ChatManager, tmp_path, monkeypatch):
    """The native runner executes standalone INSIDE the sandbox, with no
    access to the host's instance.yaml — so a white-labeled instance's
    configured brand must be resolved host-side and forwarded via
    AGNES_INSTANCE_BRAND_SHORT (#2834 / TEAG-215), the same way
    AGNES_QUESTION_TIMEOUT_SECONDS already is."""
    monkeypatch.setenv("AGNES_INSTANCE_BRAND_SHORT", "Acme IQ")
    monkeypatch.setattr("app.auth.access.mint_session_jwt", lambda *a, **k: "tok")

    captured = {}

    async def fake_spawn(**kw):
        captured.update(kw)
        return FakeHandle()

    manager._provider.spawn = fake_spawn

    async def _run():
        s = await manager.create_session(user_email="u@x", surface=Surface.WEB)
        sess = manager._repo.get_session(s.id)
        await manager._spawn_runner(sess, tmp_path)

    asyncio.run(_run())

    env = captured["env"]
    assert env["AGNES_INSTANCE_BRAND_SHORT"] == "Acme IQ"


@pytest.mark.parametrize("switch_on", [True, False])
def test_spawn_runner_env_withholds_the_foundation_server_only_when_the_switch_is_off(
    manager: ChatManager, tmp_path, monkeypatch, switch_on
):
    monkeypatch.setattr("app.auth.access.mint_session_jwt", lambda *a, **k: "tok")
    monkeypatch.setattr("app.chat.manager.foundation_mcp_enabled", lambda: switch_on)

    captured = {}

    async def fake_spawn(**kw):
        captured.update(kw)
        return FakeHandle()

    manager._provider.spawn = fake_spawn

    async def _run():
        s = await manager.create_session(user_email="u@x", surface=Surface.WEB)
        sess = manager._repo.get_session(s.id)
        await manager._spawn_runner(sess, tmp_path)

    asyncio.run(_run())

    assert ("AGNES_FOUNDATION_MCP" in captured["env"]) is (not switch_on)
    if not switch_on:
        assert captured["env"]["AGNES_FOUNDATION_MCP"] == "0"


def test_provider_resume_env_forwards_configured_brand(manager: ChatManager, monkeypatch):
    """Same forwarding for the resume env dict — a rebuilt handle must not
    lose the configured brand either."""
    monkeypatch.setenv("AGNES_INSTANCE_BRAND_SHORT", "Acme IQ")

    async def _run():
        s = await manager.create_session(user_email="u@x", surface=Surface.WEB)
        sess = manager._repo.get_session(s.id)
        assert sess is not None
        return manager._provider_resume_env(sess)

    env = asyncio.run(_run())
    assert env["AGNES_INSTANCE_BRAND_SHORT"] == "Acme IQ"


def test_attach_pumps_tokens_to_ws(manager: ChatManager):
    async def _run():
        handle = FakeHandle()
        manager._provider.spawn = AsyncMock(return_value=handle)

        s = await manager.create_session(user_email="u@x", surface=Surface.WEB)
        ws = FakeWS()
        attach_task = asyncio.create_task(manager.attach(s.id, ws))
        # Wait for ws to be seated as a sink (not just the LiveSession to
        # exist) — the pump task can drain an already-queued emit() and
        # broadcast it before _seat_sink runs, in which case the frame is
        # gone for good (broadcast doesn't replay to late-seated sinks).
        await _wait_until(lambda: _ws_seated(manager, s.id, ws))
        handle.emit({"type": "token", "text": "Hi"})
        await _wait_until(lambda: any(m.get("type") == "token" for m in ws.sent))
        # Frames now also carry seq/id (wave-2F task 2 envelope) — assert on
        # the original fields via subset containment rather than exact dict
        # equality so this test doesn't couple to the envelope's shape.
        tokens = [m for m in ws.sent if m.get("type") == "token"]
        assert any(m.get("text") == "Hi" for m in tokens)

        await manager.kill(s.id, reason="test_done")
        handle.emit_eof()
        await attach_task

    asyncio.run(_run())


@pytest.mark.parametrize("remote", [False, True])
def test_kill_revokes_broker_tickets(manager: ChatManager, remote):
    """kill() revokes the session's broker tickets so no stale rows linger in
    the DB past teardown (Devin review on #849)."""
    from src.repositories import ticket_repo

    async def _run():
        manager._provider.spawn = AsyncMock(return_value=FakeHandle())
        s = await manager.create_session(user_email="u@x", surface=Surface.WEB)
        tok = ticket_repo().mint(s.id, "main")
        assert ticket_repo().resolve(tok) is not None
        if remote:
            from app.chat import routing

            assert routing.claim_session(s.id, "remote-kill-gateway", ttl_s=60)
        await manager.kill(s.id, reason="test_done")
        assert ticket_repo().resolve(tok) is None

    asyncio.run(_run())


@pytest.mark.parametrize("outlives", [True, False])
def test_kill_destroys_a_sandbox_only_when_it_outlives_its_handle(manager: ChatManager, outlives: bool):
    async def _run():
        handle = FakeHandle()
        manager._provider.spawn = AsyncMock(return_value=handle)
        manager._provider.destroy = AsyncMock()
        manager._provider.sandbox_outlives_handle = outlives
        s = await manager.create_session(user_email="u@x", surface=Surface.API)
        attach_task = asyncio.create_task(manager.attach(s.id, FakeWS()))
        await _wait_until(lambda: s.id in manager._live)
        await manager.kill(s.id, reason="test_done")
        handle.emit_eof()
        await attach_task
        if outlives:
            manager._provider.destroy.assert_awaited_once_with(sandbox_id=handle.sandbox_id)
        else:
            manager._provider.destroy.assert_not_called()

    asyncio.run(_run())


def test_kill_survives_a_destroy_that_fails(manager: ChatManager):
    async def _run():
        handle = FakeHandle()
        manager._provider.spawn = AsyncMock(return_value=handle)
        manager._provider.destroy = AsyncMock(side_effect=RuntimeError("engine down"))
        manager._provider.sandbox_outlives_handle = True
        s = await manager.create_session(user_email="u@x", surface=Surface.API)
        attach_task = asyncio.create_task(manager.attach(s.id, FakeWS()))
        await _wait_until(lambda: s.id in manager._live)
        await manager.kill(s.id, reason="test_done")
        handle.emit_eof()
        await attach_task
        manager._provider.destroy.assert_awaited_once()
        assert manager._repo.get_session(s.id).sandbox_id is None

    asyncio.run(_run())


def test_send_writes_to_stdin(manager: ChatManager):
    async def _run():
        handle = FakeHandle()
        manager._provider.spawn = AsyncMock(return_value=handle)
        s = await manager.create_session(user_email="u@x", surface=Surface.WEB)
        ws = FakeWS()
        attach_task = asyncio.create_task(manager.attach(s.id, ws))
        await _wait_until(lambda: s.id in manager._live)
        await manager.send_user_message(s.id, "hello")
        assert any(b'"hello"' in b for b in handle._stdin_buf)
        await manager.kill(s.id, reason="test_done")
        handle.emit_eof()
        await attach_task

    asyncio.run(_run())


def test_send_user_message_emits_chat_message_usage_event(manager: ChatManager, monkeypatch):
    """Every user chat turn lands one chat.message row in usage_events (via
    the server-event emitter) so /admin/telemetry and the adoption DAU count
    web + Slack chat activity, not just desktop CC sessions."""
    import app.chat.manager as manager_mod

    emitted: list[dict] = []

    class _FakeUsageRepo:
        def emit_server_event(self, **kw):
            emitted.append(kw)
            return "evt-1"

    class _FakeUsersRepo:
        def get_by_email(self, email):
            return {"id": "user-123", "email": email}

    monkeypatch.setattr(manager_mod, "usage_repo", lambda: _FakeUsageRepo())
    monkeypatch.setattr(manager_mod, "users_repo", lambda: _FakeUsersRepo())

    async def _run():
        handle = FakeHandle()
        manager._provider.spawn = AsyncMock(return_value=handle)
        s = await manager.create_session(user_email="u@x", surface=Surface.WEB)
        ws = FakeWS()
        attach_task = asyncio.create_task(manager.attach(s.id, ws))
        await _wait_until(lambda: s.id in manager._live)
        await manager.send_user_message(s.id, "hello")
        await manager.kill(s.id, reason="test_done")
        handle.emit_eof()
        await attach_task
        return s.id

    sid = asyncio.run(_run())
    assert len(emitted) == 1
    ev = emitted[0]
    assert ev["event_type"] == "chat.message"
    assert ev["username"] == "u@x"
    assert ev["user_id"] == "user-123"
    assert ev["props"] == {"surface": "web", "session_id": sid}


def test_send_user_message_emit_failure_does_not_break_send(manager: ChatManager, monkeypatch):
    """A broken telemetry backend must never block a chat turn."""
    import app.chat.manager as manager_mod

    def _boom():
        raise RuntimeError("telemetry down")

    monkeypatch.setattr(manager_mod, "usage_repo", _boom)

    async def _run():
        handle = FakeHandle()
        manager._provider.spawn = AsyncMock(return_value=handle)
        s = await manager.create_session(user_email="u@x", surface=Surface.WEB)
        ws = FakeWS()
        attach_task = asyncio.create_task(manager.attach(s.id, ws))
        await _wait_until(lambda: s.id in manager._live)
        await manager.send_user_message(s.id, "hello")
        assert any(b'"hello"' in b for b in handle._stdin_buf)
        await manager.kill(s.id, reason="test_done")
        handle.emit_eof()
        await attach_task

    asyncio.run(_run())


def test_send_user_message_emits_slack_surface(manager: ChatManager, monkeypatch):
    """Slack DM turns carry surface='slack_dm' in the emitted event props."""
    import app.chat.manager as manager_mod

    emitted: list[dict] = []

    class _FakeUsageRepo:
        def emit_server_event(self, **kw):
            emitted.append(kw)
            return "evt-1"

    monkeypatch.setattr(manager_mod, "usage_repo", lambda: _FakeUsageRepo())
    monkeypatch.setattr(manager_mod, "users_repo", lambda: (_ for _ in ()).throw(RuntimeError("no users db")))

    async def _run():
        handle = FakeHandle()
        manager._provider.spawn = AsyncMock(return_value=handle)
        s = await manager.create_session(user_email="u@x", surface=Surface.SLACK_DM, slack_channel_id="D123")
        ws = FakeWS()
        attach_task = asyncio.create_task(manager.attach(s.id, ws))
        await _wait_until(lambda: s.id in manager._live)
        await manager.send_user_message(s.id, "hello")
        await manager.kill(s.id, reason="test_done")
        handle.emit_eof()
        await attach_task

    asyncio.run(_run())
    assert len(emitted) == 1
    assert emitted[0]["props"]["surface"] == "slack_dm"
    # users lookup failed → falls back to user_id=None, username still set
    assert emitted[0]["user_id"] is None
    assert emitted[0]["username"] == "u@x"


def test_cancel_emits_synthetic_tool_result(manager: ChatManager):
    async def _run():
        handle = FakeHandle()
        manager._provider.spawn = AsyncMock(return_value=handle)
        s = await manager.create_session(user_email="u@x", surface=Surface.WEB)
        ws = FakeWS()
        attach_task = asyncio.create_task(manager.attach(s.id, ws))
        await _wait_until(lambda: _ws_seated(manager, s.id, ws))
        handle.emit({"type": "tool_call", "tool": "run_query", "args": {}})
        await _wait_until(lambda: any(m.get("type") == "tool_call" for m in ws.sent))
        await manager.cancel(s.id)
        await _wait_until(lambda: any(m.get("type") == "cancelled" for m in ws.sent))
        cancelled = [m for m in ws.sent if m.get("type") == "cancelled"]
        assert cancelled, "expected a {'type': 'cancelled'} frame after cancel"
        # Synthetic tool_result must be emitted before the `cancelled` frame
        # so the agent sees the cancellation in its conversation history.
        synthetic = [
            m
            for m in ws.sent
            if m.get("type") == "tool_result"
            and isinstance(m.get("result"), dict)
            and m["result"].get("cancelled") is True
        ]
        assert synthetic, f"expected synthetic tool_result with cancelled=true; got {ws.sent}"
        # And it must be persisted so crash-respawn replay sees it too.
        msgs = manager._repo.list_messages(s.id)
        persisted_cancels = [
            m
            for m in msgs
            if m.tool_calls and any(isinstance(tc, dict) and tc.get("cancelled") is True for tc in m.tool_calls)
        ]
        assert persisted_cancels, "expected persisted cancel marker in chat_messages"
        await manager.kill(s.id, reason="test_done")
        handle.emit_eof()
        await attach_task

    asyncio.run(_run())


def test_crash_respawns_with_notice(manager: ChatManager):
    async def _run():
        handles = [FakeHandle(), FakeHandle()]
        spawn_calls = iter(handles)

        async def fake_spawn(**kw):
            return next(spawn_calls)

        manager._provider.spawn = fake_spawn

        s = await manager.create_session(user_email="u@x", surface=Surface.WEB)
        ws = FakeWS()
        attach_task = asyncio.create_task(manager.attach(s.id, ws))
        await _wait_until(lambda: _ws_seated(manager, s.id, ws))
        await attach_task
        initial_ready_count = sum(m.get("type") == "ready" for m in ws.sent)
        # Simulate crash by signalling EOF and non-zero exit
        handles[0].emit_eof()
        handles[0].killed = True  # makes wait() return 137 immediately
        await _wait_until(
            lambda: any(m.get("type") == "error" and m.get("kind") == "subprocess_crashed" for m in ws.sent)
        )
        crashed = [m for m in ws.sent if m.get("type") == "error" and m.get("kind") == "subprocess_crashed"]
        assert crashed, "expected crash notice"
        assert await _wait_until(lambda: sum(m.get("type") == "ready" for m in ws.sent) > initial_ready_count)
        ready = [m for m in ws.sent if m.get("type") == "ready"]
        assert len(ready) == initial_ready_count + 1, "expected one new ready frame after respawn"

        await manager.kill(s.id, reason="test_done")
        handles[1].emit_eof()
        await attach_task

    asyncio.run(_run())


def test_runner_exit_during_shutdown_is_restart_not_crash(manager: ChatManager):
    async def _run():
        handle = FakeHandle()

        async def fake_spawn(**kw):
            return handle

        manager._provider.spawn = fake_spawn

        s = await manager.create_session(user_email="u@x", surface=Surface.WEB)
        ws = FakeWS()
        attach_task = asyncio.create_task(manager.attach(s.id, ws))
        await _wait_until(lambda: _ws_seated(manager, s.id, ws))
        live = manager._live[s.id]
        live.turn_in_flight = True
        manager._shutting_down = True
        handle.emit_eof()
        handle.killed = True
        await _wait_until(
            lambda: any(m.get("type") == "error" and m.get("kind") == "server_restarting" for m in ws.sent)
        )
        assert live.crash_count == 0
        assert not any(m.get("kind") == "subprocess_crashed" for m in ws.sent)

        await manager.kill(s.id, reason="test_done")
        await attach_task

    asyncio.run(_run())


def test_runner_unreachable_respawns_as_restart_not_crash(manager: ChatManager):
    async def _run():
        class UnreachableHandle(FakeHandle):
            async def wait(self) -> int:
                await super().wait()
                return RUNNER_UNREACHABLE_RC

        handles = [UnreachableHandle(), FakeHandle()]
        spawn_calls = iter(handles)

        async def fake_spawn(**kw):
            return next(spawn_calls)

        manager._provider.spawn = fake_spawn

        s = await manager.create_session(user_email="u@x", surface=Surface.WEB)
        ws = FakeWS()
        attach_task = asyncio.create_task(manager.attach(s.id, ws))
        await _wait_until(lambda: _ws_seated(manager, s.id, ws))
        live = manager._live[s.id]
        handles[0].emit_eof()
        handles[0].killed = True
        await _wait_until(lambda: live.handle is handles[1])
        assert live.crash_count == 0
        assert live.restart_count == 1
        assert any(m.get("type") == "error" and m.get("kind") == "server_restarting" for m in ws.sent)
        assert not any(m.get("kind") == "subprocess_crashed" for m in ws.sent)
        assert any(m.get("type") == "ready" for m in ws.sent)

        await manager.kill(s.id, reason="test_done")
        handles[1].emit_eof()
        await attach_task

    asyncio.run(_run())


def test_runner_unreachable_respawn_failure_is_terminal(manager: ChatManager):
    async def _run():
        class UnreachableHandle(FakeHandle):
            async def wait(self) -> int:
                await super().wait()
                return RUNNER_UNREACHABLE_RC

        first = UnreachableHandle()
        calls = {"n": 0}

        async def fake_spawn(**kw):
            calls["n"] += 1
            if calls["n"] == 1:
                return first
            raise RuntimeError("runner down")

        manager._provider.spawn = fake_spawn

        s = await manager.create_session(user_email="u@x", surface=Surface.WEB)
        ws = FakeWS()
        attach_task = asyncio.create_task(manager.attach(s.id, ws))
        await _wait_until(lambda: _ws_seated(manager, s.id, ws))
        first.emit_eof()
        first.killed = True
        await _wait_until(lambda: any(m.get("kind") == "subprocess_crashed" for m in ws.sent))
        kinds = [m.get("kind") for m in ws.sent if m.get("type") == "error"]
        assert kinds == ["server_restarting", "subprocess_crashed"]

        await manager.kill(s.id, reason="test_done")
        await attach_task

    asyncio.run(_run())


def test_send_user_message_rejects_when_rate_limit_exceeded(tmp_path, monkeypatch):
    """Per-user message-rate cap: more than rate_messages_per_hour messages
    from one sender inside one window gets refused.

    The window key is pinned for the duration of the test. The limiter buckets
    by UTC hour (`ChatManager._msg_window_key`), so a run that happens to
    straddle an hour boundary put the 4th message in a FRESH bucket, counted
    it as 1, and refused nothing — the assertion below then failed with "DID
    NOT RAISE" for a reason that had nothing to do with the code under test.
    That is a real property of a fixed-window limiter and is documented on
    `_msg_window_key`; it is simply not what this test is about.
    """
    from datetime import datetime

    from app.chat.manager import LiveSession
    from app.chat.types import SessionState

    monkeypatch.setattr(ChatManager, "_msg_window_key", staticmethod(lambda sender: f"chat-msgs:{sender}:test-window"))

    conn = migrated_system_db()
    repo = ChatRepository(conn)
    workdir_mgr = _make_workdir_mgr(tmp_path, repo)
    provider = MagicMock()
    provider.spawn = AsyncMock()
    cfg = ChatConfig(
        enabled=True,
        concurrency_per_user=5,
        rate_messages_per_hour=3,
        daily_anthropic_spend_usd=10**6,
        max_session_tokens=10**9,
    )
    mgr = ChatManager(
        provider=provider,
        workdir_mgr=workdir_mgr,
        repo=repo,
        config=cfg,
    )

    async def _run():
        s = await mgr.create_session(user_email="u@x", surface=Surface.WEB)
        ws = MagicMock()
        ws.send_json = AsyncMock()
        mgr._live[s.id] = LiveSession(
            chat_id=s.id,
            user_email="u@x",
            state=SessionState.ACTIVE,
            handle=FakeHandle(),
            started_at=datetime.now(UTC),
            last_activity=datetime.now(UTC),
            sinks=[SinkEntry(participant_email="u@x", sink=ws)],
        )
        # 3 messages allowed
        for i in range(3):
            await mgr.send_user_message(s.id, f"msg{i}")
        # 4th gets refused
        with pytest.raises(RuntimeError, match="rate_limit_exceeded"):
            await mgr.send_user_message(s.id, "msg3")
        kinds = [c.args[0].get("kind") for c in ws.send_json.call_args_list]
        assert "rate_limit" in kinds

    asyncio.run(_run())


def test_send_user_message_restores_a_session_that_was_archived_under_it(tmp_path):
    """A conversation that receives a question belongs in its owner's history.

    The empty-session GC decides "no messages" for one instant and can lose
    the race with the message about to arrive; the row is then archived AND
    has turns, which is in no list and which nothing ever puts back. So the
    user-message path un-archives it — the self-heal for a race that would
    otherwise cost the conversation.
    """
    from datetime import datetime

    from app.chat.manager import LiveSession
    from app.chat.types import SessionState

    conn = migrated_system_db()
    repo = ChatRepository(conn)
    workdir_mgr = _make_workdir_mgr(tmp_path, repo)
    provider = MagicMock()
    provider.spawn = AsyncMock()
    mgr = ChatManager(
        provider=provider,
        workdir_mgr=workdir_mgr,
        repo=repo,
        config=ChatConfig(
            enabled=True,
            concurrency_per_user=5,
            daily_anthropic_spend_usd=10**6,
            max_session_tokens=10**9,
        ),
    )

    async def _run():
        s = await mgr.create_session(user_email="u@x", surface=Surface.WEB)
        ws = MagicMock()
        ws.send_json = AsyncMock()
        mgr._live[s.id] = LiveSession(
            chat_id=s.id,
            user_email="u@x",
            state=SessionState.ACTIVE,
            handle=FakeHandle(),
            started_at=datetime.now(UTC),
            last_activity=datetime.now(UTC),
            sinks=[SinkEntry(participant_email="u@x", sink=ws)],
        )
        # What losing the race looks like: the row is archived while the tab
        # holding it is still very much alive.
        repo.archive_session(s.id)
        assert repo.get_session(s.id).archived is True

        await mgr.send_user_message(s.id, "still here?")

        restored = repo.get_session(s.id)
        assert restored.archived is False, "an archived session that got a turn stayed hidden"
        assert restored.message_count >= 1
        # And it is back where its owner looks for it.
        assert s.id in {row.id for row in repo.list_sessions("u@x")}

    asyncio.run(_run())


def test_send_user_message_rejects_when_session_tokens_exhausted(tmp_path):
    """send_user_message must refuse new turns when the session's cumulative
    tokens exceed ChatConfig.max_session_tokens.

    Before this knob was wired the value lived only in instance.yaml.
    """
    from datetime import datetime

    from app.chat.manager import LiveSession
    from app.chat.types import SessionState

    conn = migrated_system_db()
    repo = ChatRepository(conn)
    workdir_mgr = _make_workdir_mgr(tmp_path, repo)
    provider = MagicMock()
    provider.spawn = AsyncMock()
    cfg = ChatConfig(
        enabled=True,
        concurrency_per_user=5,
        max_session_tokens=100,
        daily_anthropic_spend_usd=10**6,  # disable daily cap
    )
    mgr = ChatManager(
        provider=provider,
        workdir_mgr=workdir_mgr,
        repo=repo,
        config=cfg,
    )

    async def _run():
        s = await mgr.create_session(user_email="u@x", surface=Surface.WEB)
        # Stuff history past the cap.
        for _ in range(3):
            repo.append_message(
                session_id=s.id,
                role="assistant",
                content="x",
                tokens_in=30,
                tokens_out=30,
                model="fake",
            )
        ws = MagicMock()
        ws.send_json = AsyncMock()
        mgr._live[s.id] = LiveSession(
            chat_id=s.id,
            user_email="u@x",
            state=SessionState.ACTIVE,
            handle=FakeHandle(),
            started_at=datetime.now(UTC),
            last_activity=datetime.now(UTC),
            sinks=[SinkEntry(participant_email="u@x", sink=ws)],
        )
        with pytest.raises(RuntimeError, match="max_session_tokens_exhausted"):
            await mgr.send_user_message(s.id, "next")
        # Refusal frame surfaced to the WS.
        kinds = [c.args[0].get("kind") for c in ws.send_json.call_args_list]
        assert "max_session_tokens" in kinds

    asyncio.run(_run())


def test_idle_reaper_kills_sessions_older_than_max_session_seconds(tmp_path):
    """Sessions that exceed ChatConfig.max_session_seconds get killed by the
    idle reaper independently of idle TTL.

    Before this knob was wired the value lived only in instance.yaml — operators
    set it and nothing happened.
    """
    from datetime import datetime, timedelta

    from app.chat.manager import LiveSession
    from app.chat.types import SessionState

    conn = migrated_system_db()
    repo = ChatRepository(conn)
    workdir_mgr = _make_workdir_mgr(tmp_path, repo)
    provider = MagicMock()
    provider.spawn = AsyncMock()
    cfg = ChatConfig(
        enabled=True,
        concurrency_per_user=5,
        # Pin a tiny wallclock cap so the test is fast and deterministic.
        max_session_seconds=1,
        idle_ttl_seconds=10**9,  # disable idle path
        # Deliberately the DEFAULT pause policy: max_session_seconds is a hard
        # ceiling and must KILL even when on_detach="pause" — pausing would
        # re-trip on every post-resume sweep (infinite pause/resume loop,
        # PR #605 review finding).
        on_detach="pause",
    )
    mgr = ChatManager(
        provider=provider,
        workdir_mgr=workdir_mgr,
        repo=repo,
        config=cfg,
    )

    async def _run():
        s = await mgr.create_session(user_email="u@x", surface=Surface.WEB)
        now = datetime.now(UTC)
        ws = MagicMock()
        ws.send_json = AsyncMock()
        # Inject an "old" live session — active_seconds_accum already past the cap.
        # No sinks: with no attached browser the reaper kills outright (no pause).
        live = LiveSession(
            chat_id=s.id,
            user_email="u@x",
            state=SessionState.ACTIVE,
            handle=None,
            started_at=now - timedelta(seconds=5),
            last_activity=now,
            sinks=[],
        )
        # Set accumulated active time past max_session_seconds=1 so the reaper fires.
        live.active_seconds_accum = 5.0
        mgr._live[s.id] = live

        await mgr._reap_once()  # single sweep; no sleep loop
        assert s.id not in mgr._live, "expected stale session to be killed"
        # Killed for real — not paused: no sandbox refs left to resume from.
        row = repo.get_session(s.id)
        assert row.sandbox_paused_at is None and row.sandbox_id is None

    asyncio.run(_run())


def test_crash_respawn_does_not_accumulate_pump_tasks(manager: ChatManager):
    """Each respawn must replace (not append to) the per-session pump task.

    Pre-fix: every crash respawn created a new pump task and pushed it onto
    ``live.tasks`` while leaving the old (already-exited) one on the list.
    After N crashes the manager held N+1 pump tasks of which only the
    latest read from the live handle — a leak; tests can also see it
    grow unboundedly.
    """

    async def _run():
        handles = [FakeHandle(), FakeHandle(), FakeHandle()]
        spawn_calls = iter(handles)

        async def fake_spawn(**kw):
            return next(spawn_calls)

        manager._provider.spawn = fake_spawn

        s = await manager.create_session(user_email="u@x", surface=Surface.WEB)
        ws = FakeWS()
        attach_task = asyncio.create_task(manager.attach(s.id, ws))
        # _spawn_live inserts the LiveSession into self._live BEFORE it
        # creates+assigns the pump/wait tasks, so bare `_live` membership
        # races ahead of `live.tasks` being populated — wait for the tasks
        # too, matching the very first assertion below.
        await _wait_until(lambda: s.id in manager._live and len(manager._live[s.id].tasks) == 2)
        live = manager._live[s.id]
        initial_tasks = list(live.tasks)
        assert len(initial_tasks) == 2  # pump + wait
        assert live.current_pump is not None
        assert live.current_pump in initial_tasks

        # First crash → respawn. `live.handle` is reassigned to the new
        # handle well before the new pump task replaces the old one in
        # `live.tasks` (history replay + ticket push happen in between) —
        # poll for the actual pump-task swap, not just the handle change,
        # or the "still exactly two tasks" assert below can race ahead of
        # the respawn actually finishing.
        old_pump = live.current_pump
        handles[0].emit_eof()
        handles[0].killed = True
        await _wait_until(
            lambda: live.current_pump is not old_pump and len([t for t in live.tasks if not t.done()]) == 2
        )
        # After respawn, still exactly two tasks (one wait + one pump),
        # not three.  current_pump points at the NEW pump.
        post_crash_tasks = [t for t in live.tasks if not t.done()]
        assert len(post_crash_tasks) == 2, f"expected 2 live tasks after crash respawn, got {len(post_crash_tasks)}"
        assert live.current_pump is not None
        assert live.current_pump in post_crash_tasks

        # Second crash → respawn again
        old_pump = live.current_pump
        handles[1].emit_eof()
        handles[1].killed = True
        await _wait_until(
            lambda: live.current_pump is not old_pump and len([t for t in live.tasks if not t.done()]) == 2
        )
        post_crash2_tasks = [t for t in live.tasks if not t.done()]
        assert len(post_crash2_tasks) == 2, f"expected 2 live tasks after 2nd respawn, got {len(post_crash2_tasks)}"

        # Cleanup
        try:
            await manager.kill(s.id, reason="test_done")
        except Exception:
            pass
        for h in handles:
            h.emit_eof()
        try:
            await asyncio.wait_for(attach_task, timeout=1.0)
        except TimeoutError:
            attach_task.cancel()

    asyncio.run(_run())


def test_daily_token_budget_uses_shared_coordination_counter(tmp_path):
    from datetime import datetime
    from unittest.mock import patch

    from app.chat.manager import LiveSession
    from app.chat.types import SessionState

    conn = migrated_system_db()
    repo = ChatRepository(conn)
    workdir_mgr = _make_workdir_mgr(tmp_path, repo)
    provider = MagicMock()
    provider.spawn = AsyncMock()
    cfg = ChatConfig(
        enabled=True,
        concurrency_per_user=5,
        daily_anthropic_spend_usd=10**6,  # effectively unlimited
        max_session_tokens=10**9,
        rate_messages_per_hour=10**6,
    )
    mgr = ChatManager(
        provider=provider,
        workdir_mgr=workdir_mgr,
        repo=repo,
        config=cfg,
    )

    async def _run():
        s = await mgr.create_session(user_email="u@x", surface=Surface.WEB)
        ws = MagicMock()
        ws.send_json = AsyncMock()
        mgr._live[s.id] = LiveSession(
            chat_id=s.id,
            user_email="u@x",
            state=SessionState.ACTIVE,
            handle=FakeHandle(),
            started_at=datetime.now(UTC),
            last_activity=datetime.now(UTC),
            sinks=[SinkEntry(participant_email="u@x", sink=ws)],
        )
        with patch.object(repo, "daily_usage_by_model", wraps=repo.daily_usage_by_model) as mock_fn:
            await mgr.send_user_message(s.id, "msg1")
            await mgr.send_user_message(s.id, "msg2")
            assert mock_fn.call_count == 1, (
                f"expected the DB aggregate consulted exactly once (the first-ever miss's "
                f"restart-fallback seed), never again once the day-bucket is marked seeded; "
                f"got {mock_fn.call_count} calls"
            )

        # A completed turn's tokens are recorded against the running
        # counters (this is what _pump_subprocess_to_ws does for a real
        # assistant_message frame).
        mgr._record_daily_spend("u@x", 3.0)

        # Another ChatManager instance (another process, sharing the same
        # coordination backend) must see the identical accumulated total —
        # not its own independent, zeroed cache.
        mgr2 = ChatManager(provider=provider, workdir_mgr=workdir_mgr, repo=repo, config=cfg)
        assert daily_spend_usd(mgr2._repo, "u@x") == pytest.approx(3.0)

    asyncio.run(_run())


def test_daily_token_totals_seeds_from_db_after_restart(tmp_path):
    from datetime import datetime

    from app.chat.manager import LiveSession
    from app.chat.types import SessionState

    conn = migrated_system_db()
    repo = ChatRepository(conn)
    workdir_mgr = _make_workdir_mgr(tmp_path, repo)
    provider = MagicMock()
    provider.spawn = AsyncMock()
    cfg = ChatConfig(
        enabled=True,
        concurrency_per_user=5,
        daily_anthropic_spend_usd=1.0,  # low cap — 100k output tokens blows well past it
        max_session_tokens=10**9,
        rate_messages_per_hour=10**6,
    )
    mgr = ChatManager(provider=provider, workdir_mgr=workdir_mgr, repo=repo, config=cfg)

    async def _seed_history():
        s = await mgr.create_session(user_email="u@x", surface=Surface.WEB)
        repo.append_message(
            session_id=s.id,
            role="assistant",
            content="hi",
            tokens_in=0,
            tokens_out=100_000,
        )
        return s

    s = asyncio.run(_seed_history())

    # Simulate a process restart: the memory coordination backend's
    # running counters (and any "seeded" marker) are wiped. The DB row
    # above is untouched — it lives in a separate, durable store.
    reset_coordination_for_tests()

    async def _check_after_restart():
        ws = MagicMock()
        ws.send_json = AsyncMock()
        mgr._live[s.id] = LiveSession(
            chat_id=s.id,
            user_email="u@x",
            state=SessionState.ACTIVE,
            handle=FakeHandle(),
            started_at=datetime.now(UTC),
            last_activity=datetime.now(UTC),
            sinks=[SinkEntry(participant_email="u@x", sink=ws)],
        )
        with pytest.raises(RuntimeError, match="daily_budget_exhausted"):
            await mgr.send_user_message(s.id, "msg-after-restart")

    asyncio.run(_check_after_restart())

    # The seed is durable for the rest of the day-bucket, not just the one
    # check: the running counter itself now reflects the DB aggregate.
    assert daily_spend_usd(repo, "u@x") == pytest.approx(2.5)


def test_daily_token_totals_seed_race_has_single_winner(tmp_path):
    import threading

    from app.coordination.factory import coordination

    conn = migrated_system_db()
    repo = ChatRepository(conn)
    workdir_mgr = _make_workdir_mgr(tmp_path, repo)
    provider = MagicMock()
    provider.spawn = AsyncMock()
    mgr = ChatManager(provider=provider, workdir_mgr=workdir_mgr, repo=repo, config=ChatConfig(enabled=True))

    async def _seed_history():
        s = await mgr.create_session(user_email="race@x", surface=Surface.WEB)
        repo.append_message(session_id=s.id, role="assistant", content="hi", tokens_in=500, tokens_out=700)

    asyncio.run(_seed_history())

    barrier = threading.Barrier(2)
    results: list[float] = []
    results_lock = threading.Lock()

    def _check():
        barrier.wait(timeout=5)
        result = daily_spend_usd(repo, "race@x")
        with results_lock:
            results.append(result)

    threads = [threading.Thread(target=_check) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=5)

    assert len(results) == 2

    final = coordination().incr(mgr._daily_spend_key("race@x"), amount=0, ttl_s=60)
    assert final == 20_000, f"expected the counter seeded exactly once (20000 micro-dollars); got {final}"


def test_double_crash_dies_after_three(manager: ChatManager):
    handles = [FakeHandle(), FakeHandle(), FakeHandle(), FakeHandle()]
    spawn_calls = iter(handles)

    async def fake_spawn(**kw):
        return next(spawn_calls)

    manager._provider.spawn = fake_spawn

    async def go():
        s = await manager.create_session(user_email="u@x", surface=Surface.WEB)
        ws = FakeWS()
        attach_task = asyncio.create_task(manager.attach(s.id, ws))
        # Wait for ws to actually be seated as a sink, not just for the
        # LiveSession to exist — _broadcast (the crash-notice/ready frames
        # below) only reaches sinks already in live.sinks, so racing ahead
        # of _seat_sink can silently drop the first crash notice.
        await _wait_until(lambda: _ws_seated(manager, s.id, ws))
        # First crash → respawn
        handles[0].emit_eof()
        handles[0].killed = True
        await _wait_until(lambda: manager._live.get(s.id) is not None and manager._live[s.id].handle is handles[1])
        # Second crash → respawn
        handles[1].emit_eof()
        handles[1].killed = True
        await _wait_until(lambda: manager._live.get(s.id) is not None and manager._live[s.id].handle is handles[2])
        # Third crash → DEAD (no further respawn — 3x-crash terminal state)
        handles[2].emit_eof()
        handles[2].killed = True
        await _wait_until(lambda: (live := manager._live.get(s.id)) is None or live.state == SessionState.DEAD)
        # Should have three crashed notices, at least three ready notices
        crashed = [m for m in ws.sent if m.get("type") == "error" and m.get("kind") == "subprocess_crashed"]
        ready = [m for m in ws.sent if m.get("type") == "ready"]
        assert len(crashed) == 3, f"expected 3 crash notices, got {len(crashed)}"
        # First ready is the initial; respawns add 2 more
        assert len(ready) >= 3, f"expected >=3 ready, got {len(ready)}"
        # Session should now be DEAD
        live = manager._live.get(s.id)
        assert live is None or live.state == SessionState.DEAD

        # Cleanup
        try:
            await manager.kill(s.id, reason="test_done")
        except Exception:
            pass
        for h in handles[:3]:
            h.emit_eof()
        try:
            await asyncio.wait_for(attach_task, timeout=1.0)
        except TimeoutError:
            attach_task.cancel()

    asyncio.run(go())


def test_a_respawned_runner_that_exits_before_its_tickets_is_still_watched(manager: ChatManager):
    from src.computers.runner_client import ComputersRunnerError

    class ExitedOnStart(FakeHandle):
        def __init__(self) -> None:
            super().__init__()
            self.killed = True

        @property
        def stdin(self):
            class Refused:
                def write(self, b: bytes) -> None:
                    return None

                async def drain(self) -> None:
                    raise ComputersRunnerError(409, "session_exited")

            return Refused()

    handles = [FakeHandle(), ExitedOnStart(), FakeHandle()]
    spawn_calls = iter(handles)

    async def fake_spawn(**kw):
        return next(spawn_calls)

    manager._provider.spawn = fake_spawn

    async def go():
        s = await manager.create_session(user_email="u@x", surface=Surface.WEB)
        ws = FakeWS()
        attach_task = asyncio.create_task(manager.attach(s.id, ws))
        await _wait_until(lambda: _ws_seated(manager, s.id, ws))
        handles[0].emit_eof()
        handles[0].killed = True
        await _wait_until(lambda: manager._live.get(s.id) is not None and manager._live[s.id].handle is handles[2])
        assert manager._live[s.id].crash_count == 2
        try:
            await manager.kill(s.id, reason="test_done")
        except Exception:
            pass
        for h in handles:
            h.emit_eof()
        try:
            await asyncio.wait_for(attach_task, timeout=1.0)
        except TimeoutError:
            attach_task.cancel()

    asyncio.run(go())


# ---------------------------------------------------------------------------
# Task 7 tests: per-turn frame buffer — mid-turn sink replay + partial save
# ---------------------------------------------------------------------------


def _attach_fake_live_with_fake_handle(
    mgr: ChatManager, chat_id: str, user_email: str, sink, *, surface: str = Surface.WEB.value, extra_sinks=()
):
    """Insert a LiveSession with FakeHandle (has emit/readline) and one sink."""
    from datetime import datetime

    from app.chat.manager import LiveSession

    handle = FakeHandle()
    live = LiveSession(
        chat_id=chat_id,
        user_email=user_email,
        state=SessionState.ACTIVE,
        handle=handle,
        started_at=datetime.now(UTC),
        last_activity=datetime.now(UTC),
        surface=surface,
        sinks=[SinkEntry(participant_email=user_email, sink=s) for s in (sink, *extra_sinks)],
    )
    mgr._live[chat_id] = live
    return live


def _open_card(live, kind: str, request_id: str) -> None:
    """Register `request_id` as a card this session published and has not
    seen resolved — what `_consume_frames` does BEFORE it fans the request
    frame out to the sinks.

    The delivery methods refuse an id no runtime is holding
    (`ChatManager._card_is_open`), so a test that answers a card must first
    say the card exists; answering one that was never raised is the very
    case that now returns `unknown_request`.
    """
    registry = live.pending_approvals if kind == "approval" else live.pending_questions
    if not isinstance(registry, dict):  # a MagicMock stand-in for LiveSession
        registry = {}
        if kind == "approval":
            live.pending_approvals = registry
        else:
            live.pending_questions = registry
    registry[request_id] = {"type": f"{kind}_request", "request_id": request_id}


def test_midturn_sink_gets_buffered_frames_replayed(manager: ChatManager):
    """A sink added mid-turn receives the buffered token frames exactly once;
    ws1 does not receive duplicates."""

    async def _run():
        from tests.chat_fakes import FakeWS

        s = await manager.create_session(user_email="u@x", surface=Surface.WEB)
        ws1 = FakeWS()
        live = _attach_fake_live_with_fake_handle(manager, s.id, "u@x", ws1)

        # Simulate a user message to set turn_in_flight=True, turn_buffer cleared
        await manager.send_user_message(s.id, "hello")

        # Pump two token frames (no assistant_message yet)
        pump_task = asyncio.create_task(manager._pump_subprocess_to_ws(live))
        live.handle.emit({"type": "token", "text": "Hel"})
        live.handle.emit({"type": "token", "text": "lo"})
        await _wait_until(lambda: len(live.turn_buffer) >= 2)  # let pump process frames

        # Now add ws2 mid-turn — must see the two buffered token frames
        ws2 = FakeWS()
        await manager.add_sink(s.id, ws2, "u@x")

        token_frames_ws2 = [f for f in ws2.sent if f.get("type") == "token"]
        assert len(token_frames_ws2) == 2, f"ws2 should see 2 buffered token frames, got {token_frames_ws2}"

        # ws1 must NOT see duplicates: still exactly 2 tokens (already received before add_sink)
        token_frames_ws1 = [f for f in ws1.sent if f.get("type") == "token"]
        assert len(token_frames_ws1) == 2, f"ws1 should see 2 tokens without duplicates, got {token_frames_ws1}"

        # Cleanup
        pump_task.cancel()
        try:
            await pump_task
        except asyncio.CancelledError:
            pass

    asyncio.run(_run())


def test_assistant_frame_cache_tokens_are_persisted(manager: ChatManager):
    """A turn's prompt-cache figures must survive the frame -> row hop.

    `tokens_in` counts UNCACHED input only, so without these two columns a
    long session's real context volume — the term that dominates its cost —
    is unrecoverable after the fact and can only be modelled.
    """

    async def _run():
        s = await manager.create_session(user_email="u@x", surface=Surface.WEB)
        live = _attach_fake_live_with_fake_handle(manager, s.id, "u@x", FakeWS())
        await manager.send_user_message(s.id, "hello")

        with patch.object(manager._repo, "append_message", wraps=manager._repo.append_message) as spy:
            pump_task = asyncio.create_task(manager._pump_subprocess_to_ws(live))
            live.handle.emit(
                {
                    "type": "assistant_message",
                    "content": "Hi",
                    "tokens_in": 11,
                    "tokens_out": 22,
                    "cache_read_tokens": 3333,
                    "cache_creation_tokens": 44,
                    "model": "claude-sonnet-5",
                }
            )
            await _wait_until(lambda: not live.turn_in_flight)
            pump_task.cancel()
            try:
                await pump_task
            except asyncio.CancelledError:
                pass

        assistant = [c for c in spy.call_args_list if c.kwargs.get("role") == "assistant"]
        assert assistant, "the assistant turn was never persisted"
        assert assistant[-1].kwargs["cache_read_tokens"] == 3333
        assert assistant[-1].kwargs["cache_creation_tokens"] == 44

    asyncio.run(_run())


def test_daily_spend_prices_each_turn_at_its_own_model():
    turns = [
        {"model": "claude-opus-5-5", "tokens_in": 1_000_000, "tokens_out": 100_000, "cache_read_tokens": 1_000_000},
        {"model": "claude-haiku-5-5", "tokens_in": 1_000_000, "tokens_out": 0},
        {"model": "gpt-5", "tokens_in": 1_000_000, "tokens_out": 100_000},
        {"model": "mixed", "tokens_in": 1_000_000, "tokens_out": 0, "cost_usd": 0.75, "cost_complete": True},
    ]
    assert [frame_spend_usd(turn) for turn in turns] == pytest.approx([6.2, 0.1, 2.25, 0.75])


def test_turn_buffer_cleared_after_assistant_message(manager: ChatManager):
    """After a full turn completes (assistant_message frame), a newly added
    sink must NOT receive any token replay."""

    async def _run():
        from tests.chat_fakes import FakeWS

        s = await manager.create_session(user_email="u@x", surface=Surface.WEB)
        ws1 = FakeWS()
        live = _attach_fake_live_with_fake_handle(manager, s.id, "u@x", ws1)

        await manager.send_user_message(s.id, "hello")

        # Pump token + assistant_message (full turn)
        pump_task = asyncio.create_task(manager._pump_subprocess_to_ws(live))
        live.handle.emit({"type": "token", "text": "Hi"})
        live.handle.emit(
            {
                "type": "assistant_message",
                "content": "Hi",
                "tokens_in": 1,
                "tokens_out": 1,
            }
        )
        await _wait_until(lambda: not live.turn_in_flight)

        # Add a sink after the turn completed — should see no token replay
        ws2 = FakeWS()
        await manager.add_sink(s.id, ws2, "u@x")

        token_frames_ws2 = [f for f in ws2.sent if f.get("type") == "token"]
        assert len(token_frames_ws2) == 0, (
            f"buffer should be cleared after assistant_message; ws2 got {token_frames_ws2}"
        )
        assert not live.turn_in_flight, "turn_in_flight should be False after assistant_message"
        assert live.turn_buffer == [], "turn_buffer should be empty after assistant_message"

        pump_task.cancel()
        try:
            await pump_task
        except asyncio.CancelledError:
            pass

    asyncio.run(_run())


def test_kill_midturn_persists_partial_assistant_message(manager: ChatManager):
    """kill() mid-turn must persist accumulated token text as an interrupted
    assistant message with tool_calls=[{interrupted: True, reason: ...}]."""

    async def _run():
        s = await manager.create_session(user_email="u@x", surface=Surface.WEB)
        ws = FakeWS()
        live = _attach_fake_live_with_fake_handle(manager, s.id, "u@x", ws)

        await manager.send_user_message(s.id, "hello")

        # Pump two token frames — no assistant_message (mid-turn)
        pump_task = asyncio.create_task(manager._pump_subprocess_to_ws(live))
        live.handle.emit({"type": "token", "text": "Hel"})
        live.handle.emit({"type": "token", "text": "lo"})
        await _wait_until(lambda: len(live.turn_buffer) >= 2)

        # Kill mid-turn
        await manager.kill(s.id, reason="idle_ttl")

        pump_task.cancel()
        try:
            await pump_task
        except asyncio.CancelledError:
            pass

        msgs = manager._repo.list_messages(s.id)
        assistant_rows = [m for m in msgs if m.role == "assistant"]
        assert assistant_rows, "expected at least one assistant row after kill mid-turn"
        partial = assistant_rows[-1]
        assert partial.content == "Hello", f"expected 'Hello' content, got {partial.content!r}"
        assert partial.tool_calls is not None, "expected tool_calls metadata"
        interrupted = [tc for tc in partial.tool_calls if isinstance(tc, dict) and tc.get("interrupted") is True]
        assert interrupted, f"expected interrupted=True in tool_calls, got {partial.tool_calls}"
        assert interrupted[0].get("reason") == "idle_ttl"

    asyncio.run(_run())


def test_human_timeout_error_frame_persists_notice(manager: ChatManager):
    """A question/approval nobody answered ends the turn on a graceful
    `human_input_timeout` `error` frame (QuestionGate/ApprovalGate's own
    timeout) — with no `assistant_message` to follow it, that frame is the
    only place the notice ever exists unless it is persisted the instant it
    lands. Without this a user who actually stepped away for the whole
    timeout reloads onto raw tool-call JSON with no explanation (#2834 /
    TEAG-215)."""

    async def _run():
        s = await manager.create_session(user_email="u@x", surface=Surface.WEB)
        ws = FakeWS()
        live = _attach_fake_live_with_fake_handle(manager, s.id, "u@x", ws)

        await manager.send_user_message(s.id, "hello")

        pump_task = asyncio.create_task(manager._pump_subprocess_to_ws(live))
        live.handle.emit(
            {
                "type": "error",
                "kind": "human_input_timeout",
                "message": turn_stopped_no_answer_message(),
                "resumable": True,
            }
        )
        live.handle.emit({"type": "done"})
        await _wait_until(lambda: not live.turn_in_flight)

        pump_task.cancel()
        try:
            await pump_task
        except asyncio.CancelledError:
            pass

        msgs = manager._repo.list_messages(s.id)
        assistant_rows = [m for m in msgs if m.role == "assistant"]
        assert assistant_rows, "expected a persisted notice for the graceful timeout"
        notice = assistant_rows[-1]
        assert notice.content == turn_stopped_no_answer_message(), f"expected the durable copy, got {notice.content!r}"
        assert notice.tool_calls is not None, "expected tool_calls metadata"
        interrupted = [tc for tc in notice.tool_calls if isinstance(tc, dict) and tc.get("interrupted") is True]
        assert interrupted, f"expected interrupted=True in tool_calls, got {notice.tool_calls}"
        assert interrupted[0].get("reason") == "human_input_timeout"

    asyncio.run(_run())


async def _run_turn(manager: ChatManager, frames: list[dict]):
    s = await manager.create_session(user_email="u@x", surface=Surface.WEB)
    live = _attach_fake_live_with_fake_handle(manager, s.id, "u@x", FakeWS())
    await manager.send_user_message(s.id, "hello")
    pump_task = asyncio.create_task(manager._pump_subprocess_to_ws(live))
    for frame in frames:
        live.handle.emit(frame)
    await _wait_until(lambda: not live.turn_in_flight)
    pump_task.cancel()
    with contextlib.suppress(asyncio.CancelledError):
        await pump_task
    return [m for m in manager._repo.list_messages(s.id) if m.role == "assistant"]


_FAILED = {"type": "error", "kind": "engine_error", "message": "engine turn failed: 503"}


@pytest.mark.parametrize(
    "frames",
    [
        pytest.param([_FAILED, {"type": "done"}], id="no-answer"),
        pytest.param([_FAILED, {"type": "assistant_message", "content": ""}, {"type": "done"}], id="blank-answer"),
    ],
)
def test_a_failed_turn_keeps_its_error_for_the_next_visit(manager: ChatManager, frames: list[dict]):
    async def _run():
        rows = await _run_turn(manager, frames)
        assert len(rows) == 1
        assert rows[0].content == ""
        marker = rows[0].tool_calls[0]
        assert marker == {
            "interrupted": True,
            "reason": "turn_failed",
            "error_kind": "engine_error",
            "error_message": "engine turn failed: 503",
        }

    asyncio.run(_run())


def test_a_failed_turn_with_an_answer_is_not_written_twice(manager: ChatManager):
    async def _run():
        rows = await _run_turn(
            manager,
            [
                {"type": "error", "kind": "engine_error", "message": "late failure"},
                {"type": "assistant_message", "content": "Half an answer"},
                {"type": "done"},
            ],
        )
        assert [r.content for r in rows] == ["Half an answer"]
        assert rows[0].tool_calls[0] == {
            "interrupted": True,
            "reason": "turn_failed",
            "error_kind": "engine_error",
            "error_message": "late failure",
        }

    asyncio.run(_run())


@pytest.mark.parametrize(
    ("kind", "unread"),
    [("engine_error", True), ("budget_exhausted", False), ("run_budget_exhausted", False)],
)
def test_a_partial_answer_counts_as_unread_unless_a_budget_stopped_it(manager: ChatManager, kind: str, unread: bool):
    async def _run():
        with patch.object(manager, "_note_away_reply", AsyncMock()) as note:
            await _run_turn(
                manager,
                [
                    {"type": "error", "kind": kind, "message": "stopped"},
                    {"type": "assistant_message", "content": "Half an answer"},
                    {"type": "done"},
                ],
            )
        assert note.await_count == (1 if unread else 0)

    asyncio.run(_run())


def _paused_turn_frames(answer: str) -> list[dict]:
    return [
        {"type": "token", "text": answer},
        {"type": "assistant_message", "content": answer, "interrupted_reason": "turn_paused"},
        {"type": "error", "kind": "turn_paused", "message": "Paused.", "resumable": True},
        {"type": "done"},
    ]


async def _run_paused_turn(manager: ChatManager, messages: list[str], answer: str):
    s = await manager.create_session(user_email="u@x", surface=Surface.WEB)
    live = _attach_fake_live_with_fake_handle(manager, s.id, "u@x", FakeWS())
    for text in messages:
        await manager.send_user_message(s.id, text)
    executing_turn = live.turns_undone[0] if live.turns_undone else live.turn_id
    pump_task = asyncio.create_task(manager._pump_subprocess_to_ws(live))
    with patch.object(manager._repo, "append_message", wraps=manager._repo.append_message) as append:
        for frame in _paused_turn_frames(answer):
            live.handle.emit(frame)
        await _wait_until(lambda: live.handle.pump_parked)
        await asyncio.sleep(0.05)
    pump_task.cancel()
    with contextlib.suppress(asyncio.CancelledError):
        await pump_task
    assistant_writes = [c.kwargs for c in append.call_args_list if c.kwargs.get("role") == "assistant"]
    return s, live, executing_turn, assistant_writes


def test_a_turn_paused_for_spend_is_one_answer_row_marked_as_paused(manager: ChatManager):
    async def _run():
        s, _, _, writes = await _run_paused_turn(manager, ["analyse everything"], "Launching the agents.")

        assert len(writes) == 1
        assert writes[0]["content"] == "Launching the agents."
        assert writes[0]["tool_calls"][0] == {"interrupted": True, "reason": "turn_paused"}
        assistant_rows = [m for m in manager._repo.list_messages(s.id) if m.role == "assistant"]
        assert [m.content for m in assistant_rows] == ["Launching the agents."]

    asyncio.run(_run())


def test_a_paused_turn_closes_as_an_error_not_a_success(manager: ChatManager):
    async def _run():
        closed_with: list[tuple[str, str | None]] = []
        real_close = ChatManager._close_turn

        def _close(self, live, frame, *args, **kwargs):
            closed_with.append((frame.get("type"), live.turn_error_kind))
            return real_close(self, live, frame, *args, **kwargs)

        with patch.object(ChatManager, "_close_turn", _close):
            _, live, _, _ = await _run_paused_turn(manager, ["analyse everything"], "Launching the agents.")

        assert live.last_turn_outcome == "error"
        assert [kind for frame_type, kind in closed_with if frame_type == "assistant_message"] == ["turn_paused"]

    asyncio.run(_run())


def test_a_paused_turn_is_recorded_under_its_own_turn_when_a_message_waits_behind_it(manager: ChatManager):
    async def _run():
        _, live, executing_turn, writes = await _run_paused_turn(
            manager, ["analyse everything", "and then this"], "Launching the agents."
        )

        assert executing_turn is not None
        assert executing_turn != live.turn_id
        assert [w["turn_id"] for w in writes] == [executing_turn]

    asyncio.run(_run())


def test_kill_racing_human_timeout_notice_persists_only_once(manager: ChatManager):
    """A `kill()` racing between the `human_input_timeout` `error` frame
    (which persists the interrupted notice the instant it lands) and the
    eventual `done` frame must NOT persist a second row for the same turn:
    `turn_in_flight` is still `True` at that point (only `done`/
    `assistant_message` clear it), so `_partial_save` used to re-persist the
    same notice via `live.pending_questions`/`pending_approvals` bookkeeping
    or the turn buffer, leaving two interrupted-answer rows for one turn."""

    async def _run():
        s = await manager.create_session(user_email="u@x", surface=Surface.WEB)
        ws = FakeWS()
        live = _attach_fake_live_with_fake_handle(manager, s.id, "u@x", ws)

        await manager.send_user_message(s.id, "hello")

        pump_task = asyncio.create_task(manager._pump_subprocess_to_ws(live))
        live.handle.emit(
            {
                "type": "error",
                "kind": "human_input_timeout",
                "message": turn_stopped_no_answer_message(),
                "resumable": True,
            }
        )
        # No `done` frame yet — kill() races in right after the notice was
        # persisted, before the turn is otherwise closed.
        await _wait_until(lambda: live.turn_interrupted_notice_persisted)

        await manager.kill(s.id, reason="idle_ttl")

        pump_task.cancel()
        try:
            await pump_task
        except asyncio.CancelledError:
            pass

        msgs = manager._repo.list_messages(s.id)
        assistant_rows = [m for m in msgs if m.role == "assistant"]
        interrupted_rows = [
            m
            for m in assistant_rows
            if any(
                isinstance(tc, dict) and tc.get("interrupted") is True and tc.get("reason") == "human_input_timeout"
                for tc in (m.tool_calls or [])
            )
        ]
        assert len(interrupted_rows) == 1, (
            f"expected exactly one interrupted-notice row, got {len(interrupted_rows)}: {assistant_rows}"
        )

    asyncio.run(_run())


def test_assistant_message_after_notice_skips_persist_but_still_drains_usage(manager: ChatManager):
    """An engine turn that stopped for no answer still reaches
    ``_finish_turn``'s unconditional ``assistant_message`` frame (reverted
    from the provider-level suppression in 8f816c80b) — this frame must not
    add a second persisted row next to the ``human_input_timeout`` notice,
    but its usage draining/recording must still run exactly as it would for
    any other ``assistant_message`` — suppressing the frame at the provider
    silently dropped the turn's real spend, and left it to be misattributed
    to whatever the user's next turn drains."""

    async def _run():
        s = await manager.create_session(user_email="u@x", surface=Surface.WEB)
        ws = FakeWS()
        live = _attach_fake_live_with_fake_handle(manager, s.id, "u@x", ws)

        await manager.send_user_message(s.id, "hello")

        pump_task = asyncio.create_task(manager._pump_subprocess_to_ws(live))
        with (
            patch.object(manager, "_hydrate_frame_usage", wraps=manager._hydrate_frame_usage) as hydrate,
            patch.object(manager, "_record_daily_spend", wraps=manager._record_daily_spend) as record_daily,
            patch.object(manager, "_record_turn_usage", wraps=manager._record_turn_usage) as record_turn,
        ):
            live.handle.emit(
                {
                    "type": "error",
                    "kind": "human_input_timeout",
                    "message": turn_stopped_no_answer_message(),
                    "resumable": True,
                }
            )
            await _wait_until(lambda: live.turn_interrupted_notice_persisted)

            # The reverted provider still emits this frame unconditionally —
            # empty content, the question's tool card already accounted for
            # by the notice above.
            live.handle.emit({"type": "assistant_message", "content": ""})
            live.handle.emit({"type": "done"})
            await _wait_until(lambda: not live.turn_in_flight)

            pump_task.cancel()
            try:
                await pump_task
            except asyncio.CancelledError:
                pass

            hydrate.assert_called_once()
            record_daily.assert_called_once()
            record_turn.assert_called_once()

        msgs = manager._repo.list_messages(s.id)
        assistant_rows = [m for m in msgs if m.role == "assistant"]
        assert len(assistant_rows) == 1, (
            f"expected only the durable notice, no second row from assistant_message, got {assistant_rows}"
        )
        assert assistant_rows[0].content == turn_stopped_no_answer_message()

    asyncio.run(_run())


def test_a_completed_answer_after_a_failed_stop_still_persists(manager: ChatManager):
    """`resumable: False` means the stop request itself failed — the engine
    may keep working and still produce a real answer (`TURN_STOP_FAILED_
    NO_ANSWER`'s own wording says so: "it may keep going ... reply and it
    will be picked up"). The dedup flag must NOT be set for that case, or
    the turn's later, genuine `assistant_message` gets silently dropped
    behind the stop-failed notice — the reader loses the actual answer and
    sees only "could not stop this turn" on reload."""

    async def _run():
        s = await manager.create_session(user_email="u@x", surface=Surface.WEB)
        ws = FakeWS()
        live = _attach_fake_live_with_fake_handle(manager, s.id, "u@x", ws)

        await manager.send_user_message(s.id, "hello")

        pump_task = asyncio.create_task(manager._pump_subprocess_to_ws(live))
        try:
            live.handle.emit(
                {
                    "type": "error",
                    "kind": "human_input_timeout",
                    "message": "the stop failed",
                    "resumable": False,
                }
            )
            await _wait_until(lambda: manager._repo.list_messages(s.id))
            assert not live.turn_interrupted_notice_persisted, (
                "a failed stop must not set the dedup flag — the turn may still finish for real"
            )

            live.handle.emit({"type": "assistant_message", "content": "The answer is 42."})
            live.handle.emit({"type": "done"})
            await _wait_until(lambda: not live.turn_in_flight)
        finally:
            pump_task.cancel()
            try:
                await pump_task
            except asyncio.CancelledError:
                pass

        msgs = manager._repo.list_messages(s.id)
        assistant_rows = [m for m in msgs if m.role == "assistant"]
        assert len(assistant_rows) == 2, (
            f"expected the stop-failed notice AND the real completed answer, got {assistant_rows}"
        )
        assert any(m.content == "The answer is 42." for m in assistant_rows), (
            "the real answer must survive, not be swallowed by the dedup flag"
        )

    asyncio.run(_run())


def test_failed_notice_persist_does_not_set_the_dedup_flag(manager: ChatManager):
    """`_persist_interrupted_message` is best-effort — it swallows its own
    write failure — so the `human_input_timeout` `error`-frame handler must
    only set `live.turn_interrupted_notice_persisted` when the write
    actually landed. Setting it unconditionally (the pre-fix behavior) told
    a `kill()` racing in right after that a durable row already exists, so
    `_partial_save` trusted the flag and skipped its own persist — leaving
    the turn with NO row at all."""

    async def _run():
        s = await manager.create_session(user_email="u@x", surface=Surface.WEB)
        ws = FakeWS()
        live = _attach_fake_live_with_fake_handle(manager, s.id, "u@x", ws)

        await manager.send_user_message(s.id, "hello")

        pump_task = asyncio.create_task(manager._pump_subprocess_to_ws(live))

        real_append_message = manager._repo.append_message
        calls = {"n": 0}

        def _flaky_append_message(*args, **kwargs):
            calls["n"] += 1
            if calls["n"] == 1:
                raise RuntimeError("simulated DB failure on the notice's own write")
            return real_append_message(*args, **kwargs)

        with patch.object(manager._repo, "append_message", side_effect=_flaky_append_message):
            live.handle.emit(
                {
                    "type": "error",
                    "kind": "human_input_timeout",
                    "message": turn_stopped_no_answer_message(),
                    "resumable": True,
                }
            )
            await _wait_until(lambda: calls["n"] >= 1)
            # The failed write must not have set the flag.
            assert not live.turn_interrupted_notice_persisted, (
                "the dedup flag must stay False when the notice's own write failed"
            )

            # kill() races in right after — with the flag correctly False,
            # `_partial_save` must still attempt its own persist rather than
            # trusting a row that never landed.
            await manager.kill(s.id, reason="idle_ttl")

        pump_task.cancel()
        try:
            await pump_task
        except asyncio.CancelledError:
            pass

        assert calls["n"] >= 2, "expected _partial_save to retry the persist after the flag stayed False"
        msgs = manager._repo.list_messages(s.id)
        assistant_rows = [m for m in msgs if m.role == "assistant"]
        interrupted_rows = [
            m
            for m in assistant_rows
            if any(isinstance(tc, dict) and tc.get("interrupted") is True for tc in (m.tool_calls or []))
        ]
        assert interrupted_rows, (
            f"expected _partial_save to leave a durable row despite the earlier failed write, got {assistant_rows}"
        )

    asyncio.run(_run())


@pytest.mark.parametrize(
    ("kind", "card_id", "kill_reason"),
    [
        pytest.param("question", "ques-1", "idle_ttl", id="question"),
        pytest.param("approval", "appr-1", "ws_disconnect", id="approval"),
    ],
)
def test_kill_midturn_with_a_pending_card_persists_timeout_notice(
    manager: ChatManager, kind: str, card_id: str, kill_reason: str
):
    async def _run():
        s = await manager.create_session(user_email="u@x", surface=Surface.WEB)
        ws = FakeWS()
        live = _attach_fake_live_with_fake_handle(manager, s.id, "u@x", ws)

        await manager.send_user_message(s.id, "hello")
        _open_card(live, kind, card_id)

        await manager.kill(s.id, reason=kill_reason)

        msgs = manager._repo.list_messages(s.id)
        assistant_rows = [m for m in msgs if m.role == "assistant"]
        assert assistant_rows, f"expected a persisted notice after kill mid-{kind}"
        notice = assistant_rows[-1]
        assert notice.content == turn_stopped_no_answer_message(), f"expected the durable copy, got {notice.content!r}"
        interrupted = [tc for tc in (notice.tool_calls or []) if isinstance(tc, dict) and tc.get("interrupted") is True]
        assert interrupted, f"expected interrupted=True in tool_calls, got {notice.tool_calls}"
        assert interrupted[0].get("reason") == "human_input_timeout", (
            f"expected the timeout reason, not the raw kill reason — got {interrupted[0].get('reason')!r}"
        )

    asyncio.run(_run())


def test_kill_between_turns_persists_nothing_extra(manager: ChatManager):
    """kill() after a completed turn must NOT add an extra interrupted row."""

    async def _run():
        s = await manager.create_session(user_email="u@x", surface=Surface.WEB)
        ws = FakeWS()
        live = _attach_fake_live_with_fake_handle(manager, s.id, "u@x", ws)

        await manager.send_user_message(s.id, "hello")

        # Complete a full turn
        pump_task = asyncio.create_task(manager._pump_subprocess_to_ws(live))
        live.handle.emit(
            {
                "type": "assistant_message",
                "content": "A",
                "tokens_in": 1,
                "tokens_out": 1,
            }
        )
        await _wait_until(lambda: not live.turn_in_flight)

        # Kill between turns (buffer should be empty)
        await manager.kill(s.id, reason="test_done")

        pump_task.cancel()
        try:
            await pump_task
        except asyncio.CancelledError:
            pass

        msgs = manager._repo.list_messages(s.id)
        assistant_rows = [m for m in msgs if m.role == "assistant"]
        assert len(assistant_rows) == 1, f"expected exactly 1 assistant row, got {len(assistant_rows)}"
        # No interrupted marker
        if assistant_rows[0].tool_calls:
            interrupted = [
                tc for tc in assistant_rows[0].tool_calls if isinstance(tc, dict) and tc.get("interrupted") is True
            ]
            assert not interrupted, "no interrupted marker expected after full turn"

    asyncio.run(_run())


# ---------------------------------------------------------------------------
# Task 8 tests: manager owns session lifecycle — detach/linger/pause/resume
# ---------------------------------------------------------------------------


from tests.chat_fakes import FakeProvider


def _make_pause_manager(tmp_path, linger_seconds=0):
    """ChatManager with FakeProvider and on_detach='pause'."""
    conn = migrated_system_db()
    repo = ChatRepository(conn)
    workdir_mgr = _make_workdir_mgr(tmp_path, repo)
    provider = FakeProvider()
    return ChatManager(
        provider=provider,
        workdir_mgr=workdir_mgr,
        repo=repo,
        config=ChatConfig(
            provider="docker",
            enabled=True,
            concurrency_per_user=5,
            on_detach="pause",
            detach_linger_seconds=linger_seconds,
            idle_grace_seconds=linger_seconds,
            paused_ttl_seconds=7 * 24 * 3600,
            idle_ttl_seconds=10**9,
        ),
    )


def _make_kill_manager(tmp_path):
    conn = migrated_system_db()
    repo = ChatRepository(conn)
    workdir_mgr = _make_workdir_mgr(tmp_path, repo)
    provider = FakeProvider()
    return ChatManager(
        provider=provider,
        workdir_mgr=workdir_mgr,
        repo=repo,
        config=ChatConfig(
            provider="docker",
            enabled=True,
            concurrency_per_user=5,
            on_detach="kill",
            detach_linger_seconds=0,
            idle_grace_seconds=0,
            paused_ttl_seconds=7 * 24 * 3600,
            idle_ttl_seconds=10**9,
        ),
    )


def monkeypatch_workdir(mgr: ChatManager) -> None:
    """Bypass the real WorkdirManager filesystem operations for testing."""
    from unittest import mock

    mgr._workdir_mgr.ensure_user_workdir = mock.MagicMock()
    mgr._workdir_mgr.prepare_session_dir = mock.MagicMock(return_value=Path("/tmp/fake-session-dir"))


def _stdin_user_texts(handle) -> list[str]:
    """Texts of user_msg frames written to a FakeHandle's stdin (ignores
    ticket_push and other control frames)."""
    out = []
    for raw in handle._stdin_buf:
        try:
            frame = json.loads(raw.decode("utf-8"))
        except Exception:
            continue
        if frame.get("type") == "user_msg":
            out.append(frame.get("text", ""))
    return out


class _CountingLock(asyncio.Lock):
    def __init__(self) -> None:
        super().__init__()
        self.attempts = 0

    async def acquire(self) -> bool:
        self.attempts += 1
        return await super().acquire()


async def _yield_to_loop(times: int = 20) -> None:
    for _ in range(times):
        await asyncio.sleep(0)


def _ws_seated(mgr: ChatManager, chat_id: str, ws) -> bool:
    """True once ``ws`` is registered as a sink on ``chat_id``'s live session.

    ``chat_id in mgr._live`` alone is NOT a reliable "attach() is done"
    signal: ``ChatManager._spawn_live`` inserts the ``LiveSession`` into
    ``self._live`` (and, for a fresh spawn, sets ``live.handle``) well
    before ``attach()`` gets around to calling ``_seat_sink`` and actually
    registering ``ws`` in ``live.sinks``. A caller that polls on bare
    membership and then immediately calls ``detach_sink(chat_id, ws)`` can
    race ahead of that seating step: it observes ``live.sinks`` still empty
    (a fresh LiveSession starts with none), treats it as "last sink gone",
    and fires the linger→pause task — which, when the real ``_seat_sink``
    call lands moments later, sees a non-empty ``live.sinks`` and bails out
    thinking "a sink came back", permanently skipping the pause. Under
    pytest-xdist CPU contention this reliably reproduced as ``provider.paused``
    staying empty forever (not just late). Polling for the sink being seated
    instead of bare ``_live`` membership closes this race."""
    live = mgr._live.get(chat_id)
    return live is not None and any(e.sink is ws for e in live.sinks)


def test_detach_last_sink_does_not_kill(tmp_path):
    """With on_detach='pause', removing the last sink must NOT kill the session;
    it stays in _live with state ACTIVE through the linger window."""

    async def _run():
        mgr = _make_pause_manager(tmp_path, linger_seconds=999)
        monkeypatch_workdir(mgr)
        s = await mgr.create_session(user_email="u@x", surface=Surface.WEB)
        ws = FakeWS()
        attach_task = asyncio.create_task(mgr.attach(s.id, ws))
        await _wait_until(lambda: _ws_seated(mgr, s.id, ws))
        assert s.id in mgr._live
        await mgr.detach_sink(s.id, ws)
        live = mgr._live[s.id]
        assert await _wait_until(lambda: live.linger_task is not None)
        await _yield_to_loop()
        assert s.id in mgr._live, "session killed immediately on detach — expected linger"
        assert not live.linger_task.done()
        assert live.state == SessionState.ACTIVE
        # Cleanup
        await mgr.kill(s.id, reason="test_done")
        attach_task.cancel()
        try:
            await attach_task
        except (asyncio.CancelledError, Exception):
            pass

    asyncio.run(_run())


def test_linger_then_pause_persists_refs(tmp_path):
    """linger_seconds=0: provider.pause called, repo row has sandbox refs, state PAUSED."""

    async def _run():
        mgr = _make_pause_manager(tmp_path, linger_seconds=0)
        monkeypatch_workdir(mgr)
        provider = mgr._provider
        s = await mgr.create_session(user_email="u@x", surface=Surface.WEB)
        ws = FakeWS()
        attach_task = asyncio.create_task(mgr.attach(s.id, ws))
        await _wait_until(lambda: _ws_seated(mgr, s.id, ws))
        await mgr.detach_sink(s.id, ws)
        await _wait_until(lambda: provider.paused)  # linger=0, pause should have fired
        # Provider should have paused the sandbox
        assert provider.paused, "expected sandbox to be paused in provider"
        # Repo row should reflect the pause
        session = mgr._repo.get_session(s.id)
        assert session is not None
        assert session.sandbox_id is not None
        assert session.runner_pid is not None
        assert session.sandbox_paused_at is not None
        # Live entry state should be PAUSED
        live = mgr._live.get(s.id)
        assert live is None or live.state == SessionState.PAUSED

        attach_task.cancel()
        try:
            await attach_task
        except (asyncio.CancelledError, Exception):
            pass

    asyncio.run(_run())


def test_reattach_during_linger_cancels_pause(tmp_path):
    """A new sink arriving inside the linger window must cancel the pause task."""

    async def _run():
        mgr = _make_pause_manager(tmp_path, linger_seconds=0)
        monkeypatch_workdir(mgr)
        provider = mgr._provider
        s = await mgr.create_session(user_email="u@x", surface=Surface.WEB)
        ws1 = FakeWS()
        attach_task = asyncio.create_task(mgr.attach(s.id, ws1))
        await _wait_until(lambda: _ws_seated(mgr, s.id, ws1))
        live = mgr._live[s.id]
        live.turn_in_flight = True
        await mgr.detach_sink(s.id, ws1)
        assert await _wait_until(lambda: live.linger_task is not None)
        linger = live.linger_task
        ws2 = FakeWS()
        await mgr.add_sink(s.id, ws2, "u@x")
        live.turn_in_flight = False
        assert await _wait_until(linger.done)
        assert not provider.paused, "pause should not fire when sink returned during linger"
        live = mgr._live.get(s.id)
        assert live is not None and live.state == SessionState.ACTIVE

        await mgr.kill(s.id, reason="test_done")
        attach_task.cancel()
        try:
            await attach_task
        except (asyncio.CancelledError, Exception):
            pass

    asyncio.run(_run())


def test_pause_waits_for_inflight_turn(tmp_path):
    """When turn_in_flight is True, _linger_then_pause waits for it to clear."""

    async def _run():
        mgr = _make_pause_manager(tmp_path, linger_seconds=0)
        monkeypatch_workdir(mgr)
        provider = mgr._provider
        s = await mgr.create_session(user_email="u@x", surface=Surface.WEB)
        ws = FakeWS()
        attach_task = asyncio.create_task(mgr.attach(s.id, ws))
        await _wait_until(lambda: _ws_seated(mgr, s.id, ws))
        live = mgr._live[s.id]
        # Mark a turn in flight before detaching
        live.turn_in_flight = True
        await mgr.detach_sink(s.id, ws)
        assert await _wait_until(lambda: live.linger_task is not None)
        await _yield_to_loop()
        assert not provider.paused, "pause should wait for in-flight turn"
        assert not live.linger_task.done()
        # Simulate turn completing
        live.turn_in_flight = False
        await _wait_until(lambda: provider.paused)
        # Now pause should fire
        assert provider.paused, "expected pause after turn_in_flight cleared"

        attach_task.cancel()
        try:
            await attach_task
        except (asyncio.CancelledError, Exception):
            pass

    asyncio.run(_run())


def test_linger_bails_when_runner_dies_during_inflight_turn(tmp_path):
    """Regression — Devin Review BUG_0001 follow-up on #605.

    If a runner dies (3× crash → SessionState.DEAD) while a turn is
    in-flight and no sink is attached, `_linger_then_pause` used to spin
    forever on `while live.turn_in_flight` (no pump alive to clear it)
    and the `_live` entry leaked (the reaper skips DEAD sessions). The
    fix adds a state check inside the spin so the linger task bails out
    cleanly when the session has died."""

    async def _run():
        mgr = _make_pause_manager(tmp_path, linger_seconds=0)
        monkeypatch_workdir(mgr)
        provider = mgr._provider
        s = await mgr.create_session(user_email="u@x", surface=Surface.WEB)
        ws = FakeWS()
        attach_task = asyncio.create_task(mgr.attach(s.id, ws))
        await _wait_until(lambda: _ws_seated(mgr, s.id, ws))
        live = mgr._live[s.id]
        # Set up: turn in flight, no sinks, runner declared DEAD
        # (the 3× crash terminal state — _wait_for_exit_and_respawn sets
        # this without ever emitting a `done` frame to clear the flag).
        live.turn_in_flight = True
        await mgr.detach_sink(s.id, ws)
        live.state = SessionState.DEAD
        # The linger task should bail out promptly rather than spinning
        # forever waiting for the turn to "complete." We grant it a few
        # tick cycles to notice the state transition.
        await _wait_until(lambda: live.linger_task is None or live.linger_task.done())
        assert live.linger_task is None or live.linger_task.done(), (
            "linger task must complete (not spin) when runner died mid-turn with no sinks attached"
        )
        # And no pause was issued (state was already DEAD, not ACTIVE).
        assert not provider.paused, "DEAD session must not be paused"

        attach_task.cancel()
        try:
            await attach_task
        except (asyncio.CancelledError, Exception):
            pass

    asyncio.run(_run())


def test_attach_to_paused_resumes_same_handle(tmp_path):
    """attach() to a PAUSED live session resumes it; state becomes ACTIVE,
    paused_at cleared, and the pump delivers frames to the new sink."""

    async def _run():
        mgr = _make_pause_manager(tmp_path, linger_seconds=0)
        monkeypatch_workdir(mgr)
        provider = mgr._provider
        s = await mgr.create_session(user_email="u@x", surface=Surface.WEB)
        ws1 = FakeWS()
        attach_task = asyncio.create_task(mgr.attach(s.id, ws1))
        await _wait_until(lambda: _ws_seated(mgr, s.id, ws1))
        await mgr.detach_sink(s.id, ws1)
        await _wait_until(lambda: provider.paused)  # let pause fire
        assert provider.paused

        # Re-attach: should resume
        ws2 = FakeWS()
        attach_task2 = asyncio.create_task(mgr.attach(s.id, ws2))
        await _wait_until(lambda: (live := mgr._live.get(s.id)) is not None and live.state == SessionState.ACTIVE)
        live = mgr._live.get(s.id)
        assert live is not None
        assert live.state == SessionState.ACTIVE
        session = mgr._repo.get_session(s.id)
        assert session.sandbox_paused_at is None

        # Emit a frame and verify ws2 receives it
        live.handle.emit({"type": "token", "text": "hi"})
        await _wait_until(lambda: any(f.get("type") == "token" for f in ws2.sent))
        token_frames = [f for f in ws2.sent if f.get("type") == "token"]
        assert token_frames, "resumed session should deliver frames to new sink"

        await mgr.kill(s.id, reason="test_done")
        for t in [attach_task, attach_task2]:
            t.cancel()
            try:
                await t
            except (asyncio.CancelledError, Exception):
                pass

    asyncio.run(_run())


def test_attach_to_live_session_does_not_spawn_second_runner(tmp_path):
    """attach() to an already-ACTIVE session must not spawn a new handle."""

    async def _run():
        mgr = _make_pause_manager(tmp_path, linger_seconds=999)
        monkeypatch_workdir(mgr)
        provider = mgr._provider
        s = await mgr.create_session(user_email="u@x", surface=Surface.WEB)
        ws1 = FakeWS()
        attach_task1 = asyncio.create_task(mgr.attach(s.id, ws1))
        await _wait_until(lambda: s.id in mgr._live)
        assert len(provider.spawned) == 1

        # ws1's session is already ACTIVE, so polling on that alone would be
        # trivially true before attach_task2 ever gets scheduled — wait for
        # the actual effect of the second attach() completing (ws2 seated as
        # a sink) so the "must NOT spawn" assertion below genuinely covers
        # the second attach having run, not just raced past it.
        ws2 = FakeWS()
        attach_task2 = asyncio.create_task(mgr.attach(s.id, ws2))
        await _wait_until(lambda: any(e.sink is ws2 for e in mgr._live[s.id].sinks))
        assert len(provider.spawned) == 1, "second attach must NOT spawn another runner"

        await mgr.kill(s.id, reason="test_done")
        for t in [attach_task1, attach_task2]:
            t.cancel()
            try:
                await t
            except (asyncio.CancelledError, Exception):
                pass

    asyncio.run(_run())


def test_resume_failure_falls_back_to_fresh_spawn(tmp_path):
    """When provider.resume raises, clear_sandbox_ref + fresh spawn + state ACTIVE."""

    async def _run():
        mgr = _make_pause_manager(tmp_path, linger_seconds=0)
        monkeypatch_workdir(mgr)
        provider = mgr._provider
        s = await mgr.create_session(user_email="u@x", surface=Surface.WEB)
        ws1 = FakeWS()
        attach_task = asyncio.create_task(mgr.attach(s.id, ws1))
        await _wait_until(lambda: _ws_seated(mgr, s.id, ws1))
        await mgr.detach_sink(s.id, ws1)
        await _wait_until(lambda: provider.paused)  # pause fires
        assert provider.paused
        # Make resume fail
        provider.fail_resume = True

        ws2 = FakeWS()
        attach_task2 = asyncio.create_task(mgr.attach(s.id, ws2))
        await _wait_until(lambda: (live := mgr._live.get(s.id)) is not None and live.state == SessionState.ACTIVE)
        live = mgr._live.get(s.id)
        assert live is not None
        assert live.state == SessionState.ACTIVE, "should fall back to fresh spawn"
        assert len(provider.spawned) == 2, "expected a second spawn on resume failure"
        session = mgr._repo.get_session(s.id)
        assert session.sandbox_paused_at is None

        await mgr.kill(s.id, reason="test_done")
        for t in [attach_task, attach_task2]:
            t.cancel()
            try:
                await t
            except (asyncio.CancelledError, Exception):
                pass

    asyncio.run(_run())


def test_send_user_message_resumes_paused_session(tmp_path):
    """send_user_message to a PAUSED session resumes it first (Slack path)."""

    async def _run():
        mgr = _make_pause_manager(tmp_path, linger_seconds=0)
        monkeypatch_workdir(mgr)
        provider = mgr._provider
        s = await mgr.create_session(user_email="u@x", surface=Surface.WEB)
        ws1 = FakeWS()
        attach_task = asyncio.create_task(mgr.attach(s.id, ws1))
        await _wait_until(lambda: _ws_seated(mgr, s.id, ws1))
        await mgr.detach_sink(s.id, ws1)
        await _wait_until(lambda: provider.paused)  # pause fires
        assert provider.paused

        # send_user_message should resume first
        await mgr.send_user_message(s.id, "hello after pause")
        live = mgr._live.get(s.id)
        assert live is not None
        assert live.state == SessionState.ACTIVE

        await mgr.kill(s.id, reason="test_done")
        attach_task.cancel()
        try:
            await attach_task
        except (asyncio.CancelledError, Exception):
            pass

    asyncio.run(_run())


def test_attach_after_restart_resumes_from_repo_row(tmp_path):
    """Post-restart: _live cleared, but repo row has sandbox refs — attach resumes."""

    async def _run():
        mgr = _make_pause_manager(tmp_path, linger_seconds=0)
        monkeypatch_workdir(mgr)
        provider = mgr._provider
        s = await mgr.create_session(user_email="u@x", surface=Surface.WEB)
        ws1 = FakeWS()
        attach_task = asyncio.create_task(mgr.attach(s.id, ws1))
        await _wait_until(lambda: _ws_seated(mgr, s.id, ws1))
        await mgr.detach_sink(s.id, ws1)
        await _wait_until(lambda: provider.paused)  # pause fires, refs persisted in repo
        assert provider.paused

        # Simulate server restart: clear in-memory _live
        mgr._live.clear()

        # Re-attach must resume purely from repo row
        ws2 = FakeWS()
        attach_task2 = asyncio.create_task(mgr.attach(s.id, ws2))
        await _wait_until(lambda: (live := mgr._live.get(s.id)) is not None and live.state == SessionState.ACTIVE)
        live = mgr._live.get(s.id)
        assert live is not None
        assert live.state == SessionState.ACTIVE

        await mgr.kill(s.id, reason="test_done")
        for t in [attach_task, attach_task2]:
            t.cancel()
            try:
                await t
            except (asyncio.CancelledError, Exception):
                pass

    asyncio.run(_run())


def test_on_detach_kill_preserves_legacy_behavior(tmp_path):
    """on_detach='kill': last-sink detach must kill the session immediately."""

    async def _run():
        mgr = _make_kill_manager(tmp_path)
        monkeypatch_workdir(mgr)
        s = await mgr.create_session(user_email="u@x", surface=Surface.WEB)
        ws = FakeWS()
        attach_task = asyncio.create_task(mgr.attach(s.id, ws))
        await _wait_until(lambda: _ws_seated(mgr, s.id, ws))
        await mgr.detach_sink(s.id, ws)
        await _wait_until(lambda: s.id not in mgr._live)
        assert s.id not in mgr._live, "on_detach=kill: session should be dead after detach"

        attach_task.cancel()
        try:
            await attach_task
        except (asyncio.CancelledError, Exception):
            pass

    asyncio.run(_run())


# ---------------------------------------------------------------------------
# Task 9 tests: reaper pauses, paused-TTL GC, active-time cap, shutdown pauses
# ---------------------------------------------------------------------------


def test_idle_ttl_pauses_instead_of_kills(tmp_path):
    """Reaper on an idle ACTIVE session with no sinks → PAUSED, sandbox alive in provider."""

    async def _run():
        mgr = _make_pause_manager(tmp_path, linger_seconds=0)
        monkeypatch_workdir(mgr)
        provider = mgr._provider
        s = await mgr.create_session(user_email="u@x", surface=Surface.WEB)
        ws = FakeWS()
        attach_task = asyncio.create_task(mgr.attach(s.id, ws))
        await _wait_until(lambda: s.id in mgr._live)
        live = mgr._live[s.id]
        # Empty sinks without triggering linger
        live.sinks = []
        # Force last_activity into the past
        from datetime import datetime as _dt
        from datetime import timedelta

        live.last_activity = _dt.now(UTC) - timedelta(seconds=1)

        # Patch config to use idle_ttl=0 for fast reap
        original_config = mgr._config

        class _PatchedConfig:
            def __getattr__(self, name):
                if name == "idle_ttl_seconds":
                    return 0
                return getattr(original_config, name)

        mgr._config = _PatchedConfig()
        await mgr._reap_once()
        mgr._config = original_config

        live = mgr._live.get(s.id)
        assert live is None or live.state == SessionState.PAUSED
        assert provider.paused, "sandbox must be in provider.paused after idle reaper"

        attach_task.cancel()
        try:
            await attach_task
        except (asyncio.CancelledError, Exception):
            pass

    asyncio.run(_run())


def test_idle_ttl_kill_mode_spares_in_flight_turn(tmp_path):
    """on_detach='kill': the idle-TTL reaper must NOT kill a session with a
    turn still in flight — including one parked on a pending question/
    approval card. idle_ttl_seconds and question_timeout_seconds share the
    same 1800s default (coincidence, not an enforced pairing), so without
    this exemption an idle-TTL reap racing QuestionGate/ApprovalGate's own
    graceful timeout wins and silently tears the session down first (#2834 /
    TEAG-215) — the same exemption `on_detach='pause'` already has (#1973),
    extended here to kill mode."""

    async def _run():
        mgr = _make_kill_manager(tmp_path)
        monkeypatch_workdir(mgr)
        s = await mgr.create_session(user_email="u@x", surface=Surface.WEB)
        ws = FakeWS()
        attach_task = asyncio.create_task(mgr.attach(s.id, ws))
        await _wait_until(lambda: s.id in mgr._live)
        live = mgr._live[s.id]

        await mgr.send_user_message(s.id, "hello")
        assert live.turn_in_flight, "the turn must be in flight for this exemption to matter"

        # Force idle staleness.
        from datetime import datetime as _dt
        from datetime import timedelta

        live.last_activity = _dt.now(UTC) - timedelta(seconds=1)

        # Patch config to use idle_ttl=0 for fast reap, same trick as the
        # pause-mode test above.
        original_config = mgr._config

        class _PatchedConfig:
            def __getattr__(self, name):
                if name == "idle_ttl_seconds":
                    return 0
                return getattr(original_config, name)

        mgr._config = _PatchedConfig()
        await mgr._reap_once()
        mgr._config = original_config

        live = mgr._live.get(s.id)
        assert live is not None, "an in-flight turn must not be reaped by idle-TTL under on_detach='kill'"
        assert live.state != SessionState.DEAD

        attach_task.cancel()
        try:
            await attach_task
        except (asyncio.CancelledError, Exception):
            pass

    asyncio.run(_run())


def test_paused_ttl_really_kills(tmp_path):
    """Repo row paused before cutoff → provider.destroy called + sandbox refs cleared."""

    async def _run():
        mgr = _make_pause_manager(tmp_path, linger_seconds=0)
        monkeypatch_workdir(mgr)
        provider = mgr._provider
        s = await mgr.create_session(user_email="u@x", surface=Surface.WEB)
        ws = FakeWS()
        attach_task = asyncio.create_task(mgr.attach(s.id, ws))
        await _wait_until(lambda: _ws_seated(mgr, s.id, ws))
        await mgr.detach_sink(s.id, ws)
        await _wait_until(lambda: provider.paused)  # pause fires
        assert provider.paused

        # Push sandbox_paused_at into the past past the TTL
        from datetime import datetime as _dt
        from datetime import timedelta

        mgr._repo.set_sandbox_paused_at(
            s.id,
            _dt.now(UTC) - timedelta(seconds=mgr._config.paused_ttl_seconds + 1),
        )
        # Clear _live so it tests the repo-row-only path
        mgr._live.clear()

        await mgr._reap_once()

        session = mgr._repo.get_session(s.id)
        assert session.sandbox_id is None, "sandbox ref must be cleared after paused-TTL GC"
        assert session.runner_pid is None
        assert session.sandbox_paused_at is None
        assert provider.destroyed, "provider.destroy must be called for expired paused sandbox"

        attach_task.cancel()
        try:
            await attach_task
        except (asyncio.CancelledError, Exception):
            pass

    asyncio.run(_run())


def test_max_session_seconds_counts_active_time_only(tmp_path):
    """max_session_seconds uses accumulated active time; pause stops the clock."""

    async def _run():
        import time as _time

        mgr = _make_pause_manager(tmp_path, linger_seconds=0)
        monkeypatch_workdir(mgr)
        s = await mgr.create_session(user_email="u@x", surface=Surface.WEB)
        ws = FakeWS()
        attach_task = asyncio.create_task(mgr.attach(s.id, ws))
        await _wait_until(lambda: s.id in mgr._live)
        live = mgr._live[s.id]
        # 1 hour accumulated, currently paused (active_since barely recent)
        live.active_seconds_accum = 3600.0
        live.active_since = _time.monotonic() - 10  # only 10 s since last resume
        live.state = SessionState.PAUSED  # pause stops the clock

        # max_session_seconds=4h: total active ≈ 1h 10s ≪ 4h → should NOT reap
        original_config = mgr._config

        class _PatchedConfig:
            def __getattr__(self, name):
                if name == "max_session_seconds":
                    return 4 * 3600
                if name == "idle_ttl_seconds":
                    return 10**9  # disable idle path
                return getattr(original_config, name)

        mgr._config = _PatchedConfig()
        await mgr._reap_once()
        assert s.id in mgr._live, "paused session with only ~1h active time must not be reaped at 4h cap"

        # Now exceed the cap
        live.active_seconds_accum = 4 * 3600 + 1
        await mgr._reap_once()
        remaining = mgr._live.get(s.id)
        assert remaining is None or remaining.state in (
            SessionState.DEAD,
            SessionState.PAUSED,
        ), "session past active cap must be killed or paused"

        mgr._config = original_config
        attach_task.cancel()
        try:
            await attach_task
        except (asyncio.CancelledError, Exception):
            pass

    asyncio.run(_run())


def test_shutdown_pauses_active_sessions(tmp_path):
    """shutdown() with on_detach='pause' pauses ACTIVE sessions instead of killing."""

    async def _run():
        mgr = _make_pause_manager(tmp_path, linger_seconds=999)
        monkeypatch_workdir(mgr)
        provider = mgr._provider
        s = await mgr.create_session(user_email="u@x", surface=Surface.WEB)
        ws = FakeWS()
        attach_task = asyncio.create_task(mgr.attach(s.id, ws))
        await _wait_until(lambda: s.id in mgr._live)
        assert s.id in mgr._live

        await mgr.shutdown()

        assert provider.paused, "shutdown with on_detach=pause should pause active sandboxes"
        session = mgr._repo.get_session(s.id)
        assert session.sandbox_paused_at is not None, "sandbox_paused_at must be set after shutdown-pause"

        attach_task.cancel()
        try:
            await attach_task
        except (asyncio.CancelledError, Exception):
            pass

    asyncio.run(_run())


def test_keepalive_heartbeat_extends_timeout_while_sinks_attached(tmp_path):
    """The reaper tick calls provider.keepalive for ACTIVE sessions with sinks.

    Awaits ``mgr.attach`` directly rather than firing it via
    ``asyncio.create_task`` + a fixed sleep (the pre-existing pattern here):
    ``attach()`` fully completes seat_sink (and thus registers the sink)
    before returning — it doesn't need the pump/wait tasks it kicks off to
    finish — so there's no concurrency to simulate and nothing to race. A
    fixed 50ms sleep before checking ``live.sinks`` was flaky under a loaded
    CI runner (8 shards x pytest -n auto), matching the direct-await pattern
    already used by sibling non-concurrent attach tests in this file (e.g.
    test_broadcast_dead_sink_sweep_triggers_detach_policy,
    test_seat_sink_does_not_replay_persisted_history)."""

    async def _run():
        mgr = _make_pause_manager(tmp_path, linger_seconds=999)
        monkeypatch_workdir(mgr)
        provider = mgr._provider
        s = await mgr.create_session(user_email="u@x", surface=Surface.WEB)
        ws = FakeWS()
        await mgr.attach(s.id, ws)
        live = mgr._live.get(s.id)
        assert live is not None and live.sinks  # has a sink

        await mgr._reap_once()
        assert provider.keepalive_calls, "keepalive should be called for ACTIVE session with sinks"

        await mgr.kill(s.id, reason="test_done")

    asyncio.run(_run())


# ---------------------------------------------------------------------------
# PR #605 review regressions (Devin findings)
# ---------------------------------------------------------------------------


def test_seat_sink_does_not_replay_persisted_history(manager: ChatManager):
    """The primary WS must NOT receive persisted messages on attach — the web
    client already loaded them via REST; replaying duplicates every bubble.
    Only the in-progress turn buffer (+ ready) goes over the wire."""

    async def _run():
        handle = FakeHandle()
        manager._provider.spawn = AsyncMock(return_value=handle)
        s = await manager.create_session(user_email="u@x", surface=Surface.WEB)
        manager._repo.append_message(session_id=s.id, role="user", content="q?")
        manager._repo.append_message(session_id=s.id, role="assistant", content="a!")
        ws = FakeWS()
        await manager.attach(s.id, ws)
        types = [f.get("type") for f in ws.sent]
        assert "assistant_message" not in types
        assert "user_msg" not in types
        assert types[-1] == "ready"
        await manager.kill(s.id, reason="test_done")

    asyncio.run(_run())


def test_broadcast_dead_sink_sweep_triggers_detach_policy(manager: ChatManager):
    """When _broadcast's dead-sink removal empties live.sinks, the on-detach
    policy must fire (linger task scheduled) — a joiner whose socket died
    without a clean detach must not leave the session ownerless until the
    idle reaper."""

    async def _run():
        handle = FakeHandle()
        manager._provider.spawn = AsyncMock(return_value=handle)
        s = await manager.create_session(user_email="u@x", surface=Surface.WEB)
        ws = FakeWS()
        await manager.attach(s.id, ws)
        live = manager._live[s.id]
        assert live.linger_task is None

        class DeadSink:
            async def send_json(self, data):
                raise RuntimeError("socket gone")

            async def close(self):
                pass

        live.sinks = [SinkEntry(participant_email="u@x", sink=DeadSink())]
        await manager._broadcast(live, {"type": "token", "text": "x"})
        assert not live.sinks
        assert live.linger_task is not None
        await manager.kill(s.id, reason="test_done")

    asyncio.run(_run())


@pytest.mark.parametrize("current_protocol", [False, True])
def test_resume_from_row_co_session_uses_ephemeral_dir(manager: ChatManager, monkeypatch, current_protocol):
    """Cold-start resume of a co-session must rebuild the ephemeral
    grant-intersection workspace (SR-6), not a personal one.

    A cold-start ``_resume_from_row`` call whose row's ``relay_protocol_version``
    is unknown/legacy (NULL — e.g. a pre-Tier-1-migration row, simulated here
    by nulling the column after ``set_sandbox_ref`` stamps it) goes through
    the fresh-spawn path (``_spawn_live``) per AC-G-resume-legacy, not
    ``provider.resume()``. That path shares the same co-session ephemeral-dir
    selection this test guards."""
    import app.chat.manager as manager_mod

    monkeypatch.setattr(manager_mod, "ticket_repo", lambda: _FakeTicketRepo())

    async def _run():
        s = await manager.create_session(user_email="owner@x", surface=Surface.WEB)
        manager._repo._conn.execute("UPDATE chat_sessions SET is_co_session = TRUE WHERE id = ?", [s.id])
        manager._repo.add_session_participant(session_id=s.id, user_email="owner@x", user_id="u1", role="owner")
        manager._repo.add_session_participant(session_id=s.id, user_email="peer@x", user_id="u2", role="collaborator")
        manager._repo.set_sandbox_ref(s.id, sandbox_id="sbx-co", runner_pid=42)
        if current_protocol:
            assert manager._repo.confirm_runner_protocol(
                s.id, sandbox_id="sbx-co", runner_pid=42, version=RELAY_PROTOCOL_VERSION
            )

        bundled = manager._workdir_mgr._bundled_template_dir / ".claude" / "skills"
        for name in ("fixture/old", "fixture/current"):
            (bundled / name).mkdir(parents=True)
            (bundled / name / "SKILL.md").write_text(name)
        prepare = manager._workdir_mgr.prepare_ephemeral_session_dir
        existing = prepare(s.id, ["owner@x", "peer@x"], {"marketplace_plugin": frozenset({"fixture/old"})})
        original_inode = existing.stat().st_ino
        output = existing / "work" / "saved.csv"
        output.write_text("value\n42\n")
        journal = existing / ".agnes-runtime" / "copilot" / "session-state" / "session" / "events.jsonl"
        journal.parent.mkdir(parents=True)
        journal.write_text('{"type":"session.start"}\n')
        (existing / ".claude" / "skills" / "fixture" / "local").mkdir()
        (existing / ".claude" / "skills" / "fixture" / "local" / "SKILL.md").write_text("session skill")
        (existing / ".claude" / "rules").mkdir()
        (existing / ".claude" / "rules" / "local.md").write_text("session rule")
        (existing / "memory" / "note.md").write_text("shared note")
        (existing / "CLAUDE.md").write_text("stale context")
        handle = FakeHandle()
        manager._provider.spawn = AsyncMock(return_value=handle)
        refreshed = []

        async def resume(**kwargs):
            assert refreshed == [s.id]
            assert existing.stat().st_ino == original_inode
            assert output.read_text() == "value\n42\n"
            return handle

        manager._provider.resume = AsyncMock(side_effect=resume)
        monkeypatch.setattr(
            "src.grant_intersection.compute_grant_intersection",
            lambda emails, conn=None: {"marketplace_plugin": frozenset({"fixture/current"})},
        )
        monkeypatch.setattr(
            "src.repositories.users_repo", lambda: SimpleNamespace(get_by_email=lambda email: {"id": "u1"})
        )
        monkeypatch.setattr("src.repositories.chat_session_participants_repo", lambda: manager._repo)

        def export(identity, destination):
            from app.auth.session_principal import SessionPrincipal

            assert isinstance(identity, SessionPrincipal)
            assert sorted(identity.participant_emails) == ["owner@x", "peer@x"]
            assert identity.intersection == {"marketplace_plugin": frozenset({"fixture/current"})}
            destination.mkdir(parents=True)
            (destination / "scoped.txt").write_text("current")
            return ["current"]

        manager._workdir_mgr._export_marketplace = export
        publish = manager._workdir_mgr.refresh_session_marketplace

        def refresh_marketplace(session, directory):
            publish(session, directory)
            assert (directory / ".claude" / "agnes-marketplace" / "scoped.txt").read_text() == "current"
            refreshed.append(session.id)

        eph = MagicMock(wraps=prepare)
        personal = MagicMock()
        monkeypatch.setattr(manager._workdir_mgr, "prepare_ephemeral_session_dir", eph)
        monkeypatch.setattr(manager._workdir_mgr, "prepare_session_dir", personal)
        refresh = MagicMock(side_effect=refresh_marketplace)
        monkeypatch.setattr(manager._workdir_mgr, "refresh_session_marketplace", refresh)

        session = manager._repo.get_session(s.id)
        live = await manager._resume_from_row(session)
        assert live is not None
        eph.assert_called_once()
        personal.assert_not_called()
        refresh.assert_called_once_with(session, existing)
        assert (existing / ".claude" / "skills" / "fixture" / "current" / "SKILL.md").read_text() == "fixture/current"
        assert not (existing / ".claude" / "skills" / "fixture" / "old").exists()
        assert (existing / "CLAUDE.md").read_text().startswith("# Co-drive session\n")
        if current_protocol:
            assert eph.call_args.kwargs == {"reuse": True}
            assert existing.stat().st_ino == original_inode
            assert output.read_text() == "value\n42\n"
            assert (existing / ".claude" / "skills" / "fixture" / "local" / "SKILL.md").read_text() == "session skill"
            assert (existing / ".claude" / "rules" / "local.md").read_text() == "session rule"
            assert (existing / "memory" / "note.md").read_text() == "shared note"
            manager._provider.resume.assert_awaited_once()
        else:
            assert eph.call_args.kwargs == {"reuse": True}
            assert output.read_text() == "value\n42\n"
            manager._provider.resume.assert_not_awaited()
        assert journal.read_text() == '{"type":"session.start"}\n'
        assert sorted(live.participant_emails) == ["owner@x", "peer@x"]
        await manager.kill(s.id, reason="test_done")

    asyncio.run(_run())


# ---------------------------------------------------------------------------
# Tier 1: restart-invariant sandbox reuse (relay_protocol_version column)
# ---------------------------------------------------------------------------


def test_resume_from_row_reconnects_after_restart(manager: ChatManager, monkeypatch):
    import app.chat.manager as manager_mod
    from app.chat.types import RELAY_PROTOCOL_VERSION

    fake_tickets = _FakeTicketRepo()
    monkeypatch.setattr(manager_mod, "ticket_repo", lambda: fake_tickets)

    async def _run():
        from datetime import datetime as _dt

        s = await manager.create_session(user_email="u@x", surface=Surface.WEB)
        manager._repo.set_sandbox_ref(s.id, sandbox_id="sbx-restart", runner_pid=555)
        assert manager._repo.confirm_runner_protocol(
            s.id, sandbox_id="sbx-restart", runner_pid=555, version=RELAY_PROTOCOL_VERSION
        )
        manager._repo.set_sandbox_paused_at(s.id, _dt.now(UTC))
        row = manager._repo.get_session(s.id)
        assert row is not None
        assert row.relay_protocol_version == RELAY_PROTOCOL_VERSION
        # Precondition: this manager never spawned/ticket-pushed this
        # session in-process — the fast-confirm set is genuinely empty,
        # exactly like right after a process restart.
        assert s.id not in manager._known_protocol_sessions

        handle = FakeHandle()
        manager._provider.resume = AsyncMock(return_value=handle)

        live = await manager._resume_from_row(row)

        assert live is not None
        # env carries the session identity AND the approval knobs for
        # providers whose resumed handle needs them (the kai-agent engine
        # re-mints its session JWT from the identity and keeps the approvals
        # kill-switch sticky across pause/resume), plus whether the session is
        # co-driven — that provider delivers the caller's chat uploads and a
        # co-session has none, and `resume` has no session dir to read it off.
        # The sandbox providers ignore env on resume.
        manager._provider.resume.assert_awaited_once_with(
            sandbox_id="sbx-restart",
            runner_pid=555,
            env={
                "AGNES_SESSION_ID": s.id,
                "AGNES_USER_EMAIL": s.user_email,
                "AGNES_APPROVAL_TIMEOUT_SECONDS": str(manager._config.approval_timeout_seconds),
                "AGNES_QUESTION_TIMEOUT_SECONDS": str(manager._config.question_timeout_seconds),
                "AGNES_INSTANCE_BRAND_SHORT": "Agnes",
                "AGNES_APPROVALS": "on",
                "AGNES_CO_SESSION": "",
                "AGNES_APPROVAL_TIMEOUT_REPLY": "",
            },
        )
        manager._provider.spawn.assert_not_awaited()
        assert live.state == SessionState.ACTIVE
        await manager.kill(s.id, reason="test_done")

    asyncio.run(_run())


@pytest.mark.parametrize("legacy_version", [None, 1])
def test_resume_from_row_null_protocol_version_forces_fresh_spawn(manager: ChatManager, monkeypatch, legacy_version):
    """The inverse of the above: a row whose ``relay_protocol_version`` is
    NULL (unknown/legacy — e.g. a pre-Tier-1-migration row) must still be
    force-respawned via ``_spawn_live``, never reconnected via
    ``provider.resume()`` — the conservative AC-G-resume-legacy behavior
    this migration preserves for genuinely unknown runners."""
    import app.chat.manager as manager_mod

    fake_tickets = _FakeTicketRepo()
    monkeypatch.setattr(manager_mod, "ticket_repo", lambda: fake_tickets)

    async def _run():
        s = await manager.create_session(user_email="u@x", surface=Surface.WEB)
        manager._repo.set_sandbox_ref(s.id, sandbox_id="sbx-legacy", runner_pid=111)
        # Simulate a genuinely legacy/unknown row: NULL relay_protocol_version.
        manager._repo._conn.execute(
            "UPDATE chat_sessions SET relay_protocol_version = ? WHERE id = ?", [legacy_version, s.id]
        )
        row = manager._repo.get_session(s.id)
        assert row is not None
        assert row.relay_protocol_version == legacy_version

        handle = FakeHandle()
        manager._provider.spawn = AsyncMock(return_value=handle)
        manager._provider.resume = AsyncMock(side_effect=AssertionError("resume must not be called"))
        manager._provider.destroy = AsyncMock()

        live = await manager._resume_from_row(row)

        assert live is not None
        manager._provider.spawn.assert_awaited_once()
        manager._provider.resume.assert_not_awaited()
        manager._provider.destroy.assert_awaited_once_with(sandbox_id="sbx-legacy")
        assert live.state == SessionState.ACTIVE
        await manager.kill(s.id, reason="test_done")

    asyncio.run(_run())


def test_crash_respawn_refreshes_sandbox_refs(manager: ChatManager):
    """A crash-respawn must persist the NEW sandbox's refs — otherwise a later
    pause/resume reconnects the dead sandbox and silently loses the agent's
    in-memory context (PR #605 review finding)."""

    async def _run():
        h1, h2 = FakeHandle(), FakeHandle()
        h1.sandbox_id, h2.sandbox_id = "sbx-old", "sbx-new"
        manager._provider.spawn = AsyncMock(side_effect=[h1, h2])
        s = await manager.create_session(user_email="u@x", surface=Surface.WEB)
        ws = FakeWS()
        await manager.attach(s.id, ws)
        assert manager._repo.get_session(s.id).sandbox_id == "sbx-old"

        # Crash: first handle exits non-zero → _wait_for_exit_and_respawn
        # spawns h2 and must refresh the persisted refs.
        h1.exit_code = 1
        h1.killed = True  # FakeHandle.wait() returns once killed flips
        assert await _wait_until(
            lambda: manager._live[s.id].handle is h2 and manager._repo.get_session(s.id).sandbox_id == "sbx-new"
        )
        row = manager._repo.get_session(s.id)
        assert manager._live[s.id].handle is h2
        assert row.runner_pid == h2.pid
        await manager.kill(s.id, reason="test_done")

    asyncio.run(_run())


def test_reaper_gcs_dead_sessions(manager: ChatManager):
    """DEAD entries (3x-crash leftovers) must be GC'd by the reaper — the
    crash path marks state=DEAD without popping _live, and the reaper used
    to skip non-ACTIVE/IDLE states, leaking one entry per crashed session."""

    async def _run():
        handle = FakeHandle()
        manager._provider.spawn = AsyncMock(return_value=handle)
        s = await manager.create_session(user_email="u@x", surface=Surface.WEB)
        ws = FakeWS()
        await manager.attach(s.id, ws)
        manager._live[s.id].state = SessionState.DEAD
        await manager._reap_once()
        assert s.id not in manager._live

    asyncio.run(_run())


def test_spawn_agnes_server_falls_back_to_internal_url(manager: ChatManager, tmp_path, monkeypatch):
    """Plain-HTTP deployments keep SERVER_URL unset (or unusable) and point
    the sandbox data rails at AGNES_INTERNAL_URL instead."""
    monkeypatch.delenv("SERVER_URL", raising=False)
    monkeypatch.setenv("AGNES_INTERNAL_URL", "http://10.0.0.5:8000")
    monkeypatch.setattr("app.auth.access.mint_session_jwt", lambda *a, **k: "tok")

    captured = {}

    async def fake_spawn(**kw):
        captured.update(kw)
        return FakeHandle()

    manager._provider.spawn = fake_spawn

    async def _run():
        s = await manager.create_session(user_email="u@x", surface=Surface.WEB)
        sess = manager._repo.get_session(s.id)
        await manager._spawn_runner(sess, tmp_path)

    asyncio.run(_run())

    assert captured["env"]["AGNES_SERVER"] == "http://10.0.0.5:8000"


def _make_provider_stagable(manager: ChatManager) -> None:
    """Make the fixture's MagicMock provider behave like a real provider:
    ``syncs_workspace=True`` (both real providers own workspace delivery) plus
    an async ``stage_file`` that writes through the handle's sandbox file API.

    Needed because the fixture provider is a bare ``MagicMock``: its
    auto-attributes are truthy but its ``stage_file`` is not a coroutine
    function, which is exactly how ``ChatManager._file_stager`` detects
    "this provider cannot stage files".
    """
    manager._provider.syncs_workspace = True

    async def _stage(handle, path, data):
        await handle._sandbox.files.write(path, data)

    manager._provider.stage_file = _stage


@pytest.mark.parametrize("mode", ["legacy", "copilot"])
def test_spawn_stages_wheel_and_context_for_a_bind_mounting_provider(manager: ChatManager, tmp_path, monkeypatch, mode):
    """The CLI wheel and the restore-context transcript are not workspace
    sync: without them a provider that mounts the workspace itself loses the
    `agnes` CLI (the runner blocks the full 60 s wheel wait on a `.ready` that
    never appears) and loses conversation history on every crash respawn.
    """
    monkeypatch.setattr("app.auth.access.mint_session_jwt", lambda *a, **k: "tok")
    manager._config = dataclasses.replace(manager._config, harness="claude-code" if mode == "legacy" else "copilot")
    wheel = tmp_path / "agnes_the_ai_analyst-2026.45.0-py3-none-any.whl"
    wheel.write_bytes(b"original application wheel")
    selections = []

    def select_wheel():
        selections.append(wheel.name)
        return wheel

    monkeypatch.setattr("app.api.cli_artifacts._find_wheel", select_wheel)

    from app.chat.sandbox_staging import SANDBOX_CONTEXT_RESTORE, SANDBOX_WHEEL_READY

    staged: dict = {}

    handle = FakeHandle()
    captured: dict = {}

    async def fake_spawn(**kw):
        captured.update(kw)
        wheel.write_bytes(b"later application wheel")
        return handle

    async def _stage(h, path, data):
        staged[path] = data

    manager._provider.spawn = fake_spawn
    manager._provider.syncs_workspace = True
    manager._provider.stage_file = _stage

    async def _run():
        s = await manager.create_session(user_email="u@x", surface=Surface.WEB)
        manager._repo.append_message(session_id=s.id, role="assistant", content="earlier answer")
        sess = manager._repo.get_session(s.id)
        await manager._spawn_runner(sess, tmp_path)

    asyncio.run(_run())

    assert SANDBOX_WHEEL_READY in staged, "the wheel-ready sentinel must be staged for every provider"
    assert SANDBOX_CONTEXT_RESTORE in staged
    assert "earlier answer" in str(staged[SANDBOX_CONTEXT_RESTORE])
    # The context must land BEFORE the wheel-ready sentinel: that sentinel is
    # the only pre-boot barrier the providers share, and the runner reads the
    # context strictly after its sentinel-gated install — staged later, a
    # restarted session could start answering without its history.
    paths = list(staged)
    assert paths.index(SANDBOX_CONTEXT_RESTORE) < paths.index(SANDBOX_WHEEL_READY)
    # The workspace-sync sentinel env is always empty: both providers own
    # their workspace delivery, so the runner never waits on an upload.
    assert captured["env"]["AGNES_WORKSPACE_SYNC_SENTINEL"] == ""
    assert selections == [wheel.name]
    staged_wheel = staged["/tmp/agnes-cli/" + wheel.name]
    if mode == "copilot":
        import hashlib

        assert captured["argv"][-2:] == [
            "--expected-cli-wheel-sha256",
            hashlib.sha256(b"original application wheel").hexdigest(),
        ]
        assert staged_wheel == b"original application wheel"
    else:
        assert "--expected-cli-wheel-sha256" not in captured["argv"]
        assert staged_wheel == b"later application wheel"


@pytest.mark.parametrize("delivery", ["mounted", "different_mount", "absent"])
def test_boot_staging_retains_history_before_ready_with_a_captured_wheel(
    manager: ChatManager, tmp_path: Path, monkeypatch, delivery
):
    import hashlib

    from app.chat.sandbox_staging import (
        SANDBOX_CONTEXT_HISTORY,
        SANDBOX_CONTEXT_RESTORE,
        SANDBOX_WHEEL_READY,
        AgnesWheelArtifact,
        cache_agnes_wheel,
    )

    monkeypatch.setattr("app.utils.get_data_dir", lambda: tmp_path / "data")
    data = b"captured application wheel"
    artifact = AgnesWheelArtifact("agnes-1.0-py3-none-any.whl", data, hashlib.sha256(data).hexdigest())
    mounted = cache_agnes_wheel(artifact)
    handle = SimpleNamespace(mounted_cli_wheel=mounted if delivery == "mounted" else None)
    if delivery == "different_mount":
        handle.mounted_cli_wheel = cache_agnes_wheel(
            AgnesWheelArtifact(artifact.filename, b"older wheel", hashlib.sha256(b"older wheel").hexdigest())
        )
    staged = {}

    async def stage(actual, path, value):
        assert actual is handle
        staged[path] = value

    monkeypatch.setattr(manager._provider, "stage_file", stage, raising=False)

    async def run():
        session = await manager.create_session(user_email="u@x", surface=Surface.WEB)
        manager._repo.append_message(session_id=session.id, role="user", content="prior question")
        manager._repo.append_message(session_id=session.id, role="assistant", content="verified prior answer")
        await manager._stage_boot_files(handle, manager._repo.get_session(session.id), wheel_artifact=artifact)

    asyncio.run(run())
    assert "verified prior answer" in staged[SANDBOX_CONTEXT_RESTORE]
    assert "prior question" in staged[SANDBOX_CONTEXT_HISTORY]
    assert list(staged)[-1] == SANDBOX_WHEEL_READY
    wheel_path = "/tmp/agnes-cli/" + mounted.filename
    if delivery == "mounted":
        assert wheel_path not in staged
        assert mounted.source.read_bytes() == data
    else:
        assert staged[wheel_path] == data


def test_agnes_server_url_resolution_chain(monkeypatch):
    """Public-first for a remote sandbox: SERVER_URL → AGNES_INTERNAL_URL →
    loopback. The same chain feeds the sandbox env (AGNES_SERVER) and the
    workspace seed (WorkdirManager), so the two can never drift."""
    from app.chat.manager import agnes_server_url

    monkeypatch.setenv("SERVER_URL", "https://agnes.example.com/")
    monkeypatch.setenv("AGNES_INTERNAL_URL", "http://10.0.0.5:8000")
    assert agnes_server_url() == "https://agnes.example.com"
    assert agnes_server_url("kai-agent") == "https://agnes.example.com"

    monkeypatch.delenv("SERVER_URL", raising=False)
    assert agnes_server_url() == "http://10.0.0.5:8000"

    monkeypatch.delenv("AGNES_INTERNAL_URL", raising=False)
    assert agnes_server_url() == "http://127.0.0.1:8000"

    # Empty string is "unset", not a value — .env files with SERVER_URL= must
    # not produce an empty rails URL.
    monkeypatch.setenv("SERVER_URL", "")
    monkeypatch.setenv("AGNES_INTERNAL_URL", "http://10.0.0.5:8000")
    assert agnes_server_url() == "http://10.0.0.5:8000"


def test_docker_rails_prefer_the_container_reachable_url(monkeypatch):
    """#2418: for provider=docker the order INVERTS — AGNES_INTERNAL_URL wins.

    A domain instance derives SERVER_URL=https://<domain>, which a sandbox on
    the internal no-route-out bridge can neither resolve nor reach; the
    operator must not have to give up the public origin (OAuth redirects,
    magic links, the MCP issuer all resolve from it) to make chat work.
    """
    from app.chat.manager import agnes_server_url

    monkeypatch.setenv("SERVER_URL", "https://agnes.example.com")
    monkeypatch.setenv("AGNES_INTERNAL_URL", "http://app:8000/")
    assert agnes_server_url("docker") == "http://app:8000"
    # ...while the remote-sandbox answer for the very same environment is
    # still the public one. One environment, two correct answers.
    assert agnes_server_url("kai-agent") == "https://agnes.example.com"

    # Fall back to the public origin when no internal address is configured —
    # an `open`-mode sandbox is on a routable bridge and that URL works.
    monkeypatch.delenv("AGNES_INTERNAL_URL", raising=False)
    assert agnes_server_url("docker") == "https://agnes.example.com"

    # Empty is unset on this side of the fork too.
    monkeypatch.setenv("AGNES_INTERNAL_URL", "   ")
    assert agnes_server_url("docker") == "https://agnes.example.com"

    monkeypatch.delenv("SERVER_URL", raising=False)
    monkeypatch.delenv("AGNES_INTERNAL_URL", raising=False)
    assert agnes_server_url("docker") == "http://127.0.0.1:8000"


def test_rails_source_env_var_names_the_winner(monkeypatch):
    """Diagnostics must name the variable that WON — naming the loser is how
    an operator "fixes" a value nothing reads (Devin Review on #1148)."""
    from app.chat.config import rails_source_env_var

    monkeypatch.setenv("SERVER_URL", "https://agnes.example.com")
    monkeypatch.setenv("AGNES_INTERNAL_URL", "http://app:8000")
    assert rails_source_env_var("docker") == "AGNES_INTERNAL_URL"
    assert rails_source_env_var("kai-agent") == "SERVER_URL"

    monkeypatch.delenv("AGNES_INTERNAL_URL", raising=False)
    assert rails_source_env_var("docker") == "SERVER_URL"

    monkeypatch.delenv("SERVER_URL", raising=False)
    # Neither set: no source to name, which is what the boot gate keys its
    # "set one of these" refusal on.
    assert rails_source_env_var("docker") == ""
    assert rails_source_env_var() == ""


def test_spawn_agnes_server_prefers_internal_url_over_a_public_one(manager: ChatManager, tmp_path, monkeypatch):
    """End to end on the env the sandbox actually receives: the docker
    provider's AGNES_SERVER is the container-reachable address even when a
    public SERVER_URL is set (the shape every domain instance has)."""
    monkeypatch.setenv("SERVER_URL", "https://agnes.example.com")
    monkeypatch.setenv("AGNES_INTERNAL_URL", "http://app:8000")
    monkeypatch.setattr("app.auth.access.mint_session_jwt", lambda *a, **k: "tok")

    captured = {}

    async def fake_spawn(**kw):
        captured.update(kw)
        return FakeHandle()

    manager._provider.spawn = fake_spawn

    async def _run():
        s = await manager.create_session(user_email="u@x", surface=Surface.WEB)
        sess = manager._repo.get_session(s.id)
        await manager._spawn_runner(sess, tmp_path)

    asyncio.run(_run())

    assert captured["env"]["AGNES_SERVER"] == "http://app:8000"


# ---------------------------------------------------------------------------
# Chat sandbox secret broker (2026-07-14): ticket mint + stdin push at
# spawn/resume, real-secret-free env, legacy-runner force-respawn.
# ---------------------------------------------------------------------------


class _FakeTicketRepo:
    """Stand-in for src.repositories.ticket_repo() — records mint/revoke
    calls instead of touching a real chat_broker_tickets table."""

    def __init__(self) -> None:
        self.minted: list[tuple[str, str]] = []
        self.revoked: list[str] = []

    def mint(self, session_id: str, scope: str, ttl_seconds: int = 3600) -> str:
        self.minted.append((session_id, scope))
        return f"ticket-{scope}-{len(self.minted)}"

    def revoke_session(self, session_id: str) -> None:
        self.revoked.append(session_id)


def test_spawn_env_has_no_real_secret(manager: ChatManager, monkeypatch):
    """The sandbox spawn env must never carry the real Anthropic key or the
    real Agnes session JWT — both are brokered via tickets pushed over
    stdin instead of injected as env vars (AC-F-nosecret)."""
    monkeypatch.setattr("app.auth.access.mint_session_jwt", lambda *a, **k: "real-jwt-must-not-leak")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-real-must-not-leak")

    import app.chat.manager as manager_mod

    monkeypatch.setattr(manager_mod, "ticket_repo", lambda: _FakeTicketRepo())

    captured = {}

    async def fake_spawn(**kw):
        captured.update(kw)
        return FakeHandle()

    manager._provider.spawn = fake_spawn

    async def _run():
        s = await manager.create_session(user_email="u@x", surface=Surface.WEB)
        sess = manager._repo.get_session(s.id)
        await manager._spawn_runner(sess, Path("/tmp"))

    asyncio.run(_run())

    env = captured["env"]
    assert env.get("ANTHROPIC_API_KEY") in (None, "", "sk-dummy-broker")
    assert "AGNES_TOKEN" not in env


def test_spawn_env_default_llm_provider_is_anthropic(manager: ChatManager, monkeypatch):
    monkeypatch.setattr("app.auth.access.mint_session_jwt", lambda *a, **k: "tok")
    import app.chat.manager as manager_mod

    monkeypatch.setattr(manager_mod, "ticket_repo", lambda: _FakeTicketRepo())
    captured = {}

    async def fake_spawn(**kw):
        captured.update(kw)
        return FakeHandle()

    manager._provider.spawn = fake_spawn

    async def _run():
        s = await manager.create_session(user_email="u@x", surface=Surface.WEB)
        sess = manager._repo.get_session(s.id)
        await manager._spawn_runner(sess, Path("/tmp"))

    asyncio.run(_run())

    env = captured["env"]
    assert env["AGNES_LLM_PROVIDER"] == "anthropic"
    assert env["AGNES_VERTEX_PROJECT_ID"] == ""
    assert env["AGNES_VERTEX_REGION"] == ""


def test_spawn_env_vertex_carries_routing_hints_but_no_credentials(tmp_path: Path, monkeypatch):
    """Vertex mode passes ONLY project/region routing hints into the sandbox —
    never Google credential material; the broker re-validates them
    server-side (AC-F-nosecret extended)."""
    monkeypatch.setattr("app.auth.access.mint_session_jwt", lambda *a, **k: "tok")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-real-must-not-leak")
    monkeypatch.setenv("GOOGLE_APPLICATION_CREDENTIALS", "/host/secret/sa.json")
    import app.chat.manager as manager_mod

    monkeypatch.setattr(manager_mod, "ticket_repo", lambda: _FakeTicketRepo())

    import app.instance_config as ic

    monkeypatch.setattr(
        ic,
        "_instance_config",
        {
            "chat": {
                "vertex_background_model": "claude-haiku-4-5@20251001",
                "llm": {"provider": "vertex", "vertex": {"project_id": "proj-1", "region": "europe-west1"}},
            }
        },
    )

    conn = migrated_system_db()
    repo = ChatRepository(conn)
    mgr = ChatManager(
        provider=MagicMock(),
        workdir_mgr=_make_workdir_mgr(tmp_path, repo),
        repo=repo,
        config=ChatConfig(
            enabled=True,
            provider="docker",
            llm_provider="vertex",
            vertex_project_id="proj-1",
            vertex_region="europe-west1",
        ),
    )
    captured = {}

    async def fake_spawn(**kw):
        captured.update(kw)
        return FakeHandle()

    mgr._provider.spawn = fake_spawn

    async def _run():
        s = await mgr.create_session(user_email="u@x", surface=Surface.WEB)
        sess = mgr._repo.get_session(s.id)
        await mgr._spawn_runner(sess, Path("/tmp"))

    asyncio.run(_run())

    env = captured["env"]
    assert env["AGNES_LLM_PROVIDER"] == "vertex"
    assert env["AGNES_VERTEX_PROJECT_ID"] == "proj-1"
    assert env["AGNES_VERTEX_REGION"] == "europe-west1"
    assert env["ANTHROPIC_DEFAULT_HAIKU_MODEL"] == "claude-haiku-4-5@20251001"
    # Credentials still never enter the sandbox env — in either mode.
    assert env.get("ANTHROPIC_API_KEY") in (None, "", "sk-dummy-broker")
    assert "GOOGLE_APPLICATION_CREDENTIALS" not in env
    assert not any("sa.json" in str(v) for v in env.values())


def test_spawn_pushes_ticket_frame(manager: ChatManager, monkeypatch):
    """A fresh spawn must mint main+mcp tickets and push a ticket_push frame
    over stdin, under _stdin_lock, before the session is considered ready."""
    monkeypatch.setattr("app.auth.access.mint_session_jwt", lambda *a, **k: "tok")
    import app.chat.manager as manager_mod

    fake_tickets = _FakeTicketRepo()
    monkeypatch.setattr(manager_mod, "ticket_repo", lambda: fake_tickets)

    handle = FakeHandle()
    manager._provider.spawn = AsyncMock(return_value=handle)

    async def _run():
        s = await manager.create_session(user_email="u@x", surface=Surface.WEB)
        ws = FakeWS()
        attach_task = asyncio.create_task(manager.attach(s.id, ws))
        await _wait_until(lambda: s.id in manager._live)
        await manager.kill(s.id, reason="test_done")
        attach_task.cancel()
        try:
            await attach_task
        except (asyncio.CancelledError, Exception):
            pass

    asyncio.run(_run())

    frames = [json.loads(b) for b in handle._stdin_buf]
    ticket_frames = [f for f in frames if f.get("type") == "ticket_push"]
    assert ticket_frames, f"expected a ticket_push frame on stdin; got {frames}"
    assert ticket_frames[0]["main"] and ticket_frames[0]["mcp"] and ticket_frames[0]["data_apps"]
    assert ticket_frames[0]["foundation_mcp"]
    scopes = {scope for (_sid, scope) in fake_tickets.minted}
    assert scopes == {"main", "mcp", "data_apps", "foundation_mcp"}


def test_resume_pushes_fresh_ticket_before_messages(tmp_path, monkeypatch):
    """Resuming a PAUSED in-memory session (current-protocol runner) mints
    fresh tickets, revokes the old ones, and pushes a ticket_push frame over
    stdin under _stdin_lock before any further message is forwarded
    (AC-G-resume-fresh)."""
    import app.chat.manager as manager_mod

    fake_tickets = _FakeTicketRepo()
    monkeypatch.setattr(manager_mod, "ticket_repo", lambda: fake_tickets)

    mgr = _make_pause_manager(tmp_path, linger_seconds=0)
    monkeypatch_workdir(mgr)
    provider = mgr._provider

    async def _run():
        s = await mgr.create_session(user_email="u@x", surface=Surface.WEB)
        ws = FakeWS()
        attach_task = asyncio.create_task(mgr.attach(s.id, ws))
        await _wait_until(lambda: _ws_seated(mgr, s.id, ws))
        live = mgr._live[s.id]
        live.handle.emit(
            {"type": "runner_ready", "relay_protocol_version": RELAY_PROTOCOL_VERSION, "harness": "claude-code"}
        )
        assert await _wait_until(lambda: mgr._repo.get_session(s.id).relay_protocol_version == RELAY_PROTOCOL_VERSION)
        await mgr.detach_sink(s.id, ws)
        await _wait_until(lambda: provider.paused)  # pause fires
        assert provider.paused

        # Discard the initial-spawn mint calls/frame — only the resume matters.
        fake_tickets.minted.clear()
        fake_tickets.revoked.clear()
        parked = next(iter(provider.paused.values()))
        parked._stdin_buf.clear()

        ws2 = FakeWS()
        attach_task2 = asyncio.create_task(mgr.attach(s.id, ws2))
        await asyncio.wait_for(attach_task2, timeout=15)
        assert _ws_seated(mgr, s.id, ws2)

        live = mgr._live.get(s.id)
        assert live is not None and live.state == SessionState.ACTIVE

        frames = [json.loads(b) for b in parked._stdin_buf]
        assert frames and frames[0]["type"] == "ticket_push", (
            f"expected the FIRST stdin frame after resume to be ticket_push; got {frames}"
        )
        scopes = {scope for (_sid, scope) in fake_tickets.minted}
        assert scopes == {"main", "mcp", "data_apps", "foundation_mcp"}
        assert fake_tickets.revoked == [s.id]

        await mgr.kill(s.id, reason="test_done")
        for t in [attach_task, attach_task2]:
            t.cancel()
            try:
                await t
            except (asyncio.CancelledError, Exception):
                pass

    asyncio.run(_run())


@pytest.mark.parametrize("legacy_version", [None, 1])
def test_legacy_runner_force_respawned(tmp_path, monkeypatch, legacy_version):
    """A PAUSED session this process has no record of ever having pushed a
    current-protocol ticket to must be force-respawned on resume — never
    reconnected: an old runner may not understand the ticket_push stdin
    frame (AC-G-resume-legacy)."""
    import app.chat.manager as manager_mod

    fake_tickets = _FakeTicketRepo()
    monkeypatch.setattr(manager_mod, "ticket_repo", lambda: fake_tickets)

    mgr = _make_pause_manager(tmp_path, linger_seconds=0)
    monkeypatch_workdir(mgr)
    provider = mgr._provider

    async def _run():
        s = await mgr.create_session(user_email="u@x", surface=Surface.WEB)
        ws = FakeWS()
        attach_task = asyncio.create_task(mgr.attach(s.id, ws))
        await _wait_until(lambda: _ws_seated(mgr, s.id, ws))
        await mgr.detach_sink(s.id, ws)
        await _wait_until(lambda: provider.paused)  # pause fires
        assert provider.paused
        assert len(provider.spawned) == 1

        # Simulate a pre-broker (legacy) runner: this process never recorded
        # having pushed it a current-protocol ticket, AND the persisted
        # relay_protocol_version is unknown (nulled here — set_sandbox_ref
        # would otherwise have stamped it current at spawn time above).
        mgr._known_protocol_sessions.discard(s.id)
        mgr._repo._conn.execute(
            "UPDATE chat_sessions SET relay_protocol_version = ? WHERE id = ?", [legacy_version, s.id]
        )

        ws2 = FakeWS()
        attach_task2 = asyncio.create_task(mgr.attach(s.id, ws2))
        await asyncio.wait_for(attach_task2, timeout=15.0)

        assert len(provider.spawned) == 2, "legacy session must be force-respawned, not resumed"
        # provider.resume() was never invoked (fresh spawn instead), AND the old
        # paused sandbox is destroyed rather than orphaned — resuming a legacy
        # session must not leak a billable microVM (Devin review on #849).
        assert len(provider.destroyed) == 1, "the old paused sandbox must be destroyed on legacy respawn"
        assert not provider.paused, "no paused sandbox may be left orphaned after a legacy respawn"
        # The paused session's old broker tickets must be revoked on the legacy
        # respawn, not left redeemable until TTL (Devin review on #851).
        assert s.id in fake_tickets.revoked, "old broker tickets must be revoked on legacy respawn"
        live = mgr._live.get(s.id)
        assert live is not None and live.state == SessionState.ACTIVE
        assert s.id in mgr._known_protocol_sessions, "the fresh spawn must record the new protocol marker"

        await mgr.kill(s.id, reason="test_done")
        for t in [attach_task, attach_task2]:
            t.cancel()
            try:
                await t
            except (asyncio.CancelledError, Exception):
                pass

    asyncio.run(_run())


def test_legacy_resume_destroys_old_sandbox_before_clearing(tmp_path):
    """Post-restart (legacy) resume must destroy the old paused sandbox BEFORE
    clearing its ref — clearing first NULLs sandbox_paused_at so the reaper can
    never reap it, leaking a billable microVM per session per restart (§11)."""
    from unittest import mock

    async def _run():
        mgr = _make_pause_manager(tmp_path)
        monkeypatch_workdir(mgr)
        session = mgr._repo.create_session(user_email="leak@test.com", surface=Surface.WEB)
        mgr._repo.set_sandbox_ref(session.id, sandbox_id="old-sbx-123", runner_pid=999)
        # set_sandbox_ref stamps relay_protocol_version=current (Tier 1) — null
        # it back out to simulate the legacy/unknown row this test targets.
        mgr._repo._conn.execute("UPDATE chat_sessions SET relay_protocol_version = NULL WHERE id = ?", [session.id])
        row = mgr._repo.get_session(session.id)

        order: list = []
        orig_destroy = mgr._provider.destroy

        async def _destroy(*, sandbox_id):
            order.append(("destroy", sandbox_id))
            return await orig_destroy(sandbox_id=sandbox_id)

        mgr._provider.destroy = _destroy
        orig_clear = mgr._repo.clear_sandbox_ref

        def _clear(sid):
            order.append(("clear", sid))
            return orig_clear(sid)

        mgr._repo.clear_sandbox_ref = _clear
        mgr._spawn_live = mock.AsyncMock(return_value=mock.MagicMock())

        assert session.id not in mgr._known_protocol_sessions  # legacy path
        await mgr._resume_from_row(row)

        assert ("destroy", "old-sbx-123") in order, order
        assert order.index(("destroy", "old-sbx-123")) < order.index(("clear", session.id)), order
        mgr._spawn_live.assert_awaited_once()

    asyncio.run(_run())


@pytest.mark.parametrize("failure", ["error", "cancelled"])
def test_spawn_live_destroys_sandbox_on_post_spawn_failure(manager: ChatManager, failure: str):
    """#867: a spawn that succeeds but then fails during post-spawn setup —
    before the kill-on-exit `wait_task` is wired — must tear the sandbox down
    (else it orphans and later pauses/persists, billable) and not leave a
    half-registered `live` behind."""
    from app.chat import routing

    async def _run():
        handle = FakeHandle()
        manager._provider.spawn = AsyncMock(return_value=handle)
        s = await manager.create_session(user_email="u@x", surface=Surface.WEB)
        entered = asyncio.Event()

        async def _boom(_live):
            if failure == "error":
                raise RuntimeError("runner died on boot")
            entered.set()
            await asyncio.Event().wait()

        manager._push_ticket_frame = _boom

        if failure == "error":
            with pytest.raises(RuntimeError, match="runner died on boot"):
                await manager._spawn_live(s)
        else:
            spawning = asyncio.create_task(manager._spawn_live(s))
            await entered.wait()
            assert manager._repo.get_session(s.id).sandbox_id == handle.sandbox_id
            spawning.cancel()
            with pytest.raises(asyncio.CancelledError):
                await spawning

        assert handle.killed is True, "orphaned sandbox was not torn down"
        assert s.id not in manager._live, "half-registered live left behind"
        # #867 review: the DB sandbox ref written before the failure must be
        # cleared, else a row points at a dead sandbox that the paused-TTL
        # reaper can never find.
        row = manager._repo.get_session(s.id)
        assert row.sandbox_id is None, "stale sandbox ref left in DB after failed setup"
        assert row.runner_pid is None
        # Devin Review, PR #935: the routing lease claimed before the failure
        # must be released too — else a stale self-claim lingers until its
        # TTL and can misroute a reconnect under the redis multi-gateway
        # backend.
        assert routing.owner_of(s.id) is None, "stale routing lease left after failed setup"

    asyncio.run(_run())


def test_spawn_live_happy_path_does_not_kill_sandbox(manager: ChatManager):
    """Guard against the teardown firing on the success path: a clean spawn
    keeps the sandbox alive and wires the wait_task."""

    async def _run():
        handle = FakeHandle()
        manager._provider.spawn = AsyncMock(return_value=handle)
        s = await manager.create_session(user_email="u@x", surface=Surface.WEB)

        live = await manager._spawn_live(s)
        try:
            assert handle.killed is False
            assert manager._live.get(s.id) is live
            assert live.current_wait is not None
        finally:
            await manager.kill(s.id, reason="test_done")
            handle.emit_eof()

    asyncio.run(_run())


def test_spawn_live_passes_previously_profiled_when_row_profile_resolves_to_none(
    manager: ChatManager,
):
    """A session whose ROW still names a profile (e.g. artifact-discuss) but
    whose ``resolve_session_profile`` now returns ``None`` (access revoked
    mid-conversation) must tell ``prepare_session_dir`` so it drops a stale
    real CLAUDE.md left by an earlier profiled spawn that predates the
    ownership marker."""

    async def _run():
        from unittest import mock

        handle = FakeHandle()
        manager._provider.spawn = AsyncMock(return_value=handle)
        s = await manager.create_session(
            user_email="u@x",
            surface=Surface.WEB,
            profile="artifact-discuss",
            profile_subject_id="art_1",
        )
        # `profile` is Postgres-only (0145) and reads back None on the
        # DuckDB app-state backend this test suite runs on — simulate the
        # PG-backed row the finding is about.
        s.profile = "artifact-discuss"

        with mock.patch("app.chat.profile_context.resolve_session_profile", return_value=None):
            captured = {}
            real_prepare = manager._workdir_mgr.prepare_session_dir

            def _spy(*args, **kwargs):
                captured.update(kwargs)
                return real_prepare(*args, **kwargs)

            manager._workdir_mgr.prepare_session_dir = _spy
            await manager._spawn_live(s)
            try:
                assert captured.get("profile") is None
                assert captured.get("previously_profiled") is True
            finally:
                await manager.kill(s.id, reason="test_done")
                handle.emit_eof()

    asyncio.run(_run())


# ---------------------------------------------------------------------------
# Wave-2C task 3: paused-sandbox sweep leader lease
# ---------------------------------------------------------------------------

from app.chat.manager import _PAUSED_SWEEP_LEASE_NAME
from app.coordination.factory import coordination
from tests._system_db import migrated_system_db


@pytest.fixture(autouse=True)
def _reset_coordination_for_sweep_tests():
    reset_coordination_for_tests()
    yield
    reset_coordination_for_tests()


def _paused_expired_session(mgr):
    """Create a session whose sandbox_paused_at is already past the TTL —
    the exact repo-row shape _reap_once's paused sweep looks for."""
    from datetime import datetime as _dt
    from datetime import timedelta

    session = mgr._repo.create_session(user_email="sweep@test.com", surface=Surface.WEB)
    mgr._repo.set_sandbox_ref(session.id, sandbox_id="sbx-sweep", runner_pid=123)
    mgr._repo.set_sandbox_paused_at(
        session.id,
        _dt.now(UTC) - timedelta(seconds=mgr._config.paused_ttl_seconds + 1),
    )
    return session


def test_paused_sweep_skips_when_lease_held_elsewhere(tmp_path):
    """If another replica holds the paused-sandbox-sweep lease, this
    replica's _reap_once must NOT destroy/clear the sandbox this tick —
    it should defer to whoever holds the lease and try again next tick."""

    async def _run():
        mgr = _make_pause_manager(tmp_path, linger_seconds=0)
        monkeypatch_workdir(mgr)
        session = _paused_expired_session(mgr)

        # Simulate another replica already holding the sweep lease.
        assert coordination().lease_acquire(_PAUSED_SWEEP_LEASE_NAME, "other-replica", ttl_s=90)

        await mgr._reap_once()

        row = mgr._repo.get_session(session.id)
        assert row.sandbox_id == "sbx-sweep", "sweep must have skipped — lease held elsewhere"
        assert "sbx-sweep" not in mgr._provider.destroyed

    asyncio.run(_run())


def test_paused_sweep_runs_when_lease_acquired_and_releases_after(tmp_path):
    """The normal (uncontended) path: this replica acquires the lease,
    performs the sweep, and releases the lease afterwards — a subsequent
    acquirer must not have to wait out the TTL."""

    async def _run():
        mgr = _make_pause_manager(tmp_path, linger_seconds=0)
        monkeypatch_workdir(mgr)
        session = _paused_expired_session(mgr)

        await mgr._reap_once()

        row = mgr._repo.get_session(session.id)
        assert row.sandbox_id is None, "sweep must have destroyed/cleared the expired sandbox"
        assert "sbx-sweep" in mgr._provider.destroyed

        # Released, not just expired — a fresh acquirer gets it immediately.
        assert coordination().lease_acquire(_PAUSED_SWEEP_LEASE_NAME, "someone-else", ttl_s=90) is True

    asyncio.run(_run())


def test_paused_sweep_releases_routing_lease(tmp_path):
    """A session torn down via the paused-sandbox-TTL sweep's destroy path
    (`self._live.pop(session.id, None)` directly, bypassing kill()) must
    have its routing lease released immediately rather than left to
    self-heal at the lease's own TTL (Minor finding)."""
    from app.chat import routing

    async def _run():
        mgr = _make_pause_manager(tmp_path, linger_seconds=0)
        monkeypatch_workdir(mgr)
        session = _paused_expired_session(mgr)

        # Simulate the session having previously claimed its routing lease
        # (the normal spawn/resume path) before it was paused.
        gw = routing.this_gateway_id()
        assert routing.claim_session(session.id, gw, ttl_s=180) is True
        assert routing.owner_of(session.id) == gw

        await mgr._reap_once()

        assert routing.owner_of(session.id) is None, "paused-sweep teardown must release the routing lease"
        # Freed immediately, not just expired — another gateway can claim
        # it right away instead of waiting out the TTL.
        assert routing.claim_session(session.id, "other-gateway:999", ttl_s=60) is True

    asyncio.run(_run())


# ---------------------------------------------------------------------------
# Wave-2F task 1: session routing leases (app/chat/routing.py) wiring
# ---------------------------------------------------------------------------


def test_spawn_claims_routing_lease(manager: ChatManager):
    """_spawn_live claims `chat:{chat_id}` for this gateway as soon as the
    session is registered in self._live."""
    from app.chat import routing

    async def _run():
        handle = FakeHandle()
        manager._provider.spawn = AsyncMock(return_value=handle)
        s = await manager.create_session(user_email="u@x", surface=Surface.WEB)
        ws = FakeWS()
        attach_task = asyncio.create_task(manager.attach(s.id, ws))
        await _wait_until(lambda: routing.owner_of(s.id) is not None)

        assert routing.owner_of(s.id) == routing.this_gateway_id()

        await manager.kill(s.id, reason="test_done")
        handle.emit_eof()
        await attach_task

    asyncio.run(_run())


def test_kill_releases_routing_lease(manager: ChatManager):
    """kill() releases the routing lease so a takeover (or a later respawn
    on another gateway) doesn't have to wait out the TTL."""
    from app.chat import routing

    async def _run():
        handle = FakeHandle()
        manager._provider.spawn = AsyncMock(return_value=handle)
        s = await manager.create_session(user_email="u@x", surface=Surface.WEB)
        ws = FakeWS()
        attach_task = asyncio.create_task(manager.attach(s.id, ws))
        await _wait_until(lambda: routing.owner_of(s.id) is not None)
        assert routing.owner_of(s.id) is not None

        await manager.kill(s.id, reason="test_done")
        handle.emit_eof()
        await attach_task

        assert routing.owner_of(s.id) is None
        # Freed, not just expired — another gateway could claim it right away.
        assert routing.claim_session(s.id, "other-gateway:999", ttl_s=60) is True

    asyncio.run(_run())


def test_renew_routing_leases_keeps_ownership(manager: ChatManager):
    """_renew_routing_leases (invoked from _reap_once's ~60s tick) extends
    the lease for every non-DEAD live session without changing ownership."""
    from app.chat import routing

    async def _run():
        handle = FakeHandle()
        manager._provider.spawn = AsyncMock(return_value=handle)
        s = await manager.create_session(user_email="u@x", surface=Surface.WEB)
        ws = FakeWS()
        attach_task = asyncio.create_task(manager.attach(s.id, ws))
        gw = routing.this_gateway_id()
        await _wait_until(lambda: routing.owner_of(s.id) == gw)
        assert routing.owner_of(s.id) == gw

        await manager._renew_routing_leases()

        assert routing.owner_of(s.id) == gw

        await manager.kill(s.id, reason="test_done")
        handle.emit_eof()
        await attach_task

    asyncio.run(_run())


def test_spawn_continues_when_routing_lease_contended(manager: ChatManager):
    """Another gateway holding `chat:{chat_id}` for a session that was
    never actually spawned anywhere (no sandbox_id/runner_pid persisted —
    e.g. a bare claim_session call, as simulated here) must not block this
    replica from serving it: attach() now runs the wave-2F task 5
    cross-gateway takeover path (steal the lease, no-op destroy since there
    is no old sandbox, fresh spawn), so the session ends up live here AND
    this replica ends up the genuine lease owner — not just "serving
    despite a lost claim" (task 1's original mechanism-only posture, now
    superseded by task 5's real takeover)."""
    from app.chat import routing

    async def _run():
        handle = FakeHandle()
        manager._provider.spawn = AsyncMock(return_value=handle)
        s = await manager.create_session(user_email="u@x", surface=Surface.WEB)

        assert routing.claim_session(s.id, "other-gateway:999", ttl_s=60) is True

        ws = FakeWS()
        attach_task = asyncio.create_task(manager.attach(s.id, ws))
        await _wait_until(lambda: s.id in manager._live and routing.owner_of(s.id) == routing.this_gateway_id())

        assert s.id in manager._live  # served locally via takeover
        assert routing.owner_of(s.id) == routing.this_gateway_id(), "takeover claims the lease for real"

        await manager.kill(s.id, reason="test_done")
        handle.emit_eof()
        await attach_task

    asyncio.run(_run())


def test_renew_outage_keeps_serving_but_genuine_steal_tears_down(manager: ChatManager, monkeypatch):
    """Critical-3: `renew_session` returning False is ambiguous by design
    (see app.chat.routing's module docstring) — it collapses "another
    gateway genuinely stole the lease" and "the coordination backend is
    unreachable right now" into the same False. `_renew_routing_leases`
    must disambiguate with a second, independent `owner_of` read and only
    tear the local session down when that read POSITIVELY shows a
    different, concrete gateway holding it.

    Scenario A: the coordination backend itself is unreachable (both
    `lease_renew` and `lease_owner` raise `CoordinationUnavailable`, which
    `app.chat.routing` degrades to False/None respectively) — there is no
    positive proof of loss, so the session must keep being served locally.

    Scenario B: a genuine steal — a different, concrete gateway actually
    holds the lease (claimed for real against the same shared coordination
    backend) — renew fails AND `owner_of` positively names someone else.
    This must tear the session down.

    Load-bearing: reverting the Critical-3 fix in
    `ChatManager._renew_routing_leases` (`git stash`) makes Scenario A fail
    — the session is torn down on the bare coordination outage even
    though nobody actually took it over.
    """
    import app.chat.routing as routing_mod
    from app.chat import routing
    from app.coordination.base import CoordinationUnavailable

    async def _run():
        handle = FakeHandle()
        manager._provider.spawn = AsyncMock(return_value=handle)
        s = await manager.create_session(user_email="u@x", surface=Surface.WEB)
        ws = FakeWS()
        attach_task = asyncio.create_task(manager.attach(s.id, ws))
        # Poll for attach to BOTH register the session locally AND finish
        # claiming the routing lease. `s.id in _live` is set *before*
        # `_claim_routing_lease`'s to_thread completes, so waiting only on
        # `_live` let Scenario A's `_renew_routing_leases` (and the "still
        # ours" sanity assert) run before the lease existed — `owner_of`
        # returned None and the assert flaked under CI xdist contention.
        # Wait on the real precondition the whole test depends on: we own it.
        _gw0 = routing.this_gateway_id()
        await _wait_until(lambda: s.id in manager._live and routing.owner_of(s.id) == _gw0)
        assert s.id in manager._live

        # --- Scenario A: coordination-backend outage. Both renew_session
        # and owner_of degrade the same way — no way to positively
        # attribute the failed renew to a genuine steal, so this must NOT
        # tear the session down.
        class _BrokenBackend:
            def lease_renew(self, *a, **k):
                raise CoordinationUnavailable("boom")

            def lease_owner(self, *a, **k):
                raise CoordinationUnavailable("boom")

        with monkeypatch.context() as m:
            m.setattr(routing_mod, "coordination", lambda: _BrokenBackend())
            await manager._renew_routing_leases()

        assert s.id in manager._live, (
            "a renew failure that degrades from a coordination-backend outage "
            "(not a positively-confirmed steal) must NOT tear the session down"
        )
        assert manager._live[s.id].state != SessionState.DEAD

        # --- Scenario B: genuine steal against the REAL (memory) backend —
        # a different, concrete gateway actually now holds the lease.
        gw = routing.this_gateway_id()
        assert routing.owner_of(s.id) == gw, "sanity: still ours after the outage blip in Scenario A"
        routing.release_session(s.id, gw)
        assert routing.claim_session(s.id, "other-gateway:999", ttl_s=60) is True

        await manager._renew_routing_leases()

        assert s.id not in manager._live, (
            "a renew failure WITH owner_of positively showing a different gateway must tear the session down"
        )

        handle.killed = True
        try:
            await asyncio.wait_for(attach_task, timeout=1.0)
        except TimeoutError:
            attach_task.cancel()

    asyncio.run(_run())


def test_routing_lease_calls_offloaded_to_thread(manager: ChatManager):
    """Important finding: _claim_routing_lease/_renew_routing_leases must
    run the coordination-backend lease call via asyncio.to_thread, not
    synchronously on the event loop — under the redis backend each is a
    blocking socket round-trip (WATCH/MULTI/EXEC) that would otherwise
    stall the whole process for every live session on every reaper tick.

    Proof: install a coordination backend whose lease_acquire/lease_renew
    block synchronously for a noticeable duration, then confirm a
    concurrently-running coroutine keeps making progress (its tick counter
    advances) while the lease call is in flight. If the lease call ran
    on-loop instead of via to_thread, the ticker would be starved and the
    counter would stay near zero.
    """
    import threading

    from app.coordination import factory
    from app.coordination.memory import MemoryCoordinationBackend

    class _BlockingLeaseBackend(MemoryCoordinationBackend):
        def __init__(self) -> None:
            super().__init__()
            self.release = threading.Event()
            self.in_flight = False
            self.released_by_the_loop: list[bool] = []

        def _block_until_the_loop_releases(self) -> None:
            self.in_flight = True
            self.released_by_the_loop.append(self.release.wait(5))
            self.in_flight = False
            self.release.clear()

        def lease_acquire(self, name, holder_id, *, ttl_s):
            self._block_until_the_loop_releases()
            return super().lease_acquire(name, holder_id, ttl_s=ttl_s)

        def lease_renew(self, name, holder_id, *, ttl_s):
            self._block_until_the_loop_releases()
            return super().lease_renew(name, holder_id, ttl_s=ttl_s)

    async def _run():
        backend = _BlockingLeaseBackend()
        factory._instance = backend

        async def _release_from_the_loop():
            await _wait_until(lambda: backend.in_flight)
            backend.release.set()

        try:
            releaser = asyncio.create_task(_release_from_the_loop())
            await manager._claim_routing_lease("chat-claim-slow")
            await releaser
            assert backend.released_by_the_loop == [True], "event loop stalled during _claim_routing_lease"

            from datetime import datetime

            from app.chat.manager import LiveSession

            manager._live["chat-claim-slow"] = LiveSession(
                chat_id="chat-claim-slow",
                user_email="u@x",
                state=SessionState.ACTIVE,
                handle=None,
                started_at=datetime.now(UTC),
                last_activity=datetime.now(UTC),
                sinks=[],
            )
            backend.released_by_the_loop.clear()
            releaser = asyncio.create_task(_release_from_the_loop())
            await manager._renew_routing_leases()
            await releaser
            assert backend.released_by_the_loop == [True], "event loop stalled during _renew_routing_leases"
        finally:
            reset_coordination_for_tests()

    asyncio.run(_run())


# ---------------------------------------------------------------------------
# _resume_live reentrancy guard: concurrent resume must not double-spawn
# ---------------------------------------------------------------------------


def test_concurrent_resume_live_serialized_no_double_spawn(tmp_path, monkeypatch):
    """Two concurrent ``_resume_live`` calls on one PAUSED session (attach()
    racing a simulated inbound-consumer wake) must resume the sandbox
    exactly once.

    Without ``LiveSession._resume_lock`` this races: both calls reach
    ``FakeProvider.resume`` concurrently, which pops the parked handle out
    of ``provider.paused`` — whichever call wins the pop succeeds, and the
    loser's own ``sandbox_id not in self.paused`` check now fails, so it
    falls back to ``_respawn_fresh`` and spawns a SECOND, entirely new
    sandbox. The winner's already-resumed handle is then silently
    overwritten on ``live.handle`` by the loser's fresh spawn and never
    referenced again — an orphaned, still-billable sandbox leak — while the
    winner's own crash-respawn wait task (bound to that now-unreferenced
    handle) is left running, unmonitored, alongside the loser's fresh
    pump/wait pair: 3 alive tasks instead of 2.

    This test is proven load-bearing: reverting the `_resume_lock` guard in
    `ChatManager._resume_live` (`git stash` the fix in `app/chat/manager.py`)
    makes it fail — `len(provider.spawned) == 2` and 3 alive tasks — and it
    passes once the lock guards the method.
    """
    import app.chat.manager as manager_mod

    fake_tickets = _FakeTicketRepo()
    monkeypatch.setattr(manager_mod, "ticket_repo", lambda: fake_tickets)

    mgr = _make_pause_manager(tmp_path, linger_seconds=0)
    monkeypatch_workdir(mgr)
    provider = mgr._provider

    orig_resume = provider.resume
    resume_calls: list[str] = []
    resume_lock = _CountingLock()

    async def _slow_resume(*, sandbox_id, runner_pid, env):
        resume_calls.append(sandbox_id)
        await _wait_until(lambda: len(resume_calls) >= 2 or resume_lock.attempts >= 2)
        return await orig_resume(sandbox_id=sandbox_id, runner_pid=runner_pid, env=env)

    provider.resume = _slow_resume

    async def _run():
        s = await mgr.create_session(user_email="u@x", surface=Surface.WEB)
        ws = FakeWS()
        attach_task = asyncio.create_task(mgr.attach(s.id, ws))
        await _wait_until(lambda: s.id in mgr._known_protocol_sessions)
        assert s.id in mgr._known_protocol_sessions, "precondition: non-legacy (known-protocol) resume path"
        live = mgr._live[s.id]
        live.handle.emit(
            {"type": "runner_ready", "relay_protocol_version": RELAY_PROTOCOL_VERSION, "harness": "claude-code"}
        )
        assert await _wait_until(lambda: mgr._repo.get_session(s.id).relay_protocol_version == RELAY_PROTOCOL_VERSION)
        await mgr.detach_sink(s.id, ws)
        await _wait_until(lambda: provider.paused)  # linger=0, pause fires
        assert provider.paused, "precondition: sandbox must be parked (paused) before the race"
        assert len(provider.spawned) == 1
        live = mgr._live[s.id]
        assert live.state == SessionState.PAUSED
        live._resume_lock = resume_lock

        # Two concurrent resume triggers on the SAME PAUSED LiveSession —
        # mirrors attach() (WS reconnect) racing _inbound_consumer_loop's
        # resume-on-wake call, both hitting the same PAUSED session.
        results = await asyncio.gather(
            mgr._resume_live(live),
            mgr._resume_live(live),
            return_exceptions=True,
        )
        for r in results:
            if isinstance(r, Exception):
                raise r

        assert len(provider.spawned) == 1, (
            f"expected exactly ONE resume/spawn for the session, got {len(provider.spawned)} total spawns "
            "— a second spawn means the race produced a leaked, orphaned sandbox"
        )
        assert not provider.paused, f"no sandbox should be left parked/leaked in the provider: {provider.paused}"
        assert live.state == SessionState.ACTIVE
        alive_tasks = [
            t for t in live.tasks if not t.done() and t.get_coro().__qualname__ != "ChatManager._run_auto_title"
        ]
        assert len(alive_tasks) == 2, (
            f"expected exactly 2 live tasks (pump+wait), got {len(alive_tasks)} "
            "— extra tasks are orphaned pump/wait survivors from a double-resume"
        )

        await mgr.kill(s.id, reason="test_done")
        attach_task.cancel()
        try:
            await attach_task
        except (asyncio.CancelledError, Exception):
            pass

    asyncio.run(_run())


# ---------------------------------------------------------------------------
# attach() + send_user_message() session-lock guard: concurrent spawn/resume
# decisions for a chat_id not yet in _live must not double-spawn.
# ---------------------------------------------------------------------------


def test_concurrent_attach_and_send_user_message_no_double_spawn(tmp_path, monkeypatch):
    """attach() (WS reconnect) and send_user_message() (e.g. an inbound
    webhook) racing the SAME post-restart chat_id — no LiveSession in
    memory yet, but the repo row still carries sandbox_id/runner_pid from
    before — must resume exactly ONE runner (no second spawn), and the
    message must reach that single runner.

    Setup mirrors ``test_attach_after_restart_resumes_from_repo_row``:
    spawn+pause a session, then ``mgr._live.clear()`` to simulate the
    in-memory state a process restart leaves behind, while the repo row
    keeps its sandbox refs.

    Without wrapping send_user_message's own "no local live session yet"
    resume-from-row decision in the same ``self._get_session_lock(chat_id)``
    attach() uses, both coroutines read ``self._live.get(chat_id)`` as
    ``None``, both see the repo row's sandbox refs, and both call
    ``_resume_from_row`` concurrently and unserialized against each other.
    ``_resume_from_row``'s own ``provider.resume()`` pops the parked handle
    out of the fake provider's ``paused`` dict — only one caller's pop can
    win; the loser's resume raises, and ``_resume_from_row`` reacts by
    destroying the (now-resumed, still-billable) sandbox and clearing its
    ref, and its caller then falls back to a brand new ``_spawn_live`` —
    a second spawn for a session that should have been a pure resume,
    while the winner's freshly-resumed handle is torn down out from under
    it by that same destroy call.

    This test is proven load-bearing: reverting the session-lock wrap
    around send_user_message's spawn/resume decision (``git stash`` the fix
    in ``app/chat/manager.py``) makes it fail — a second entry appears in
    ``provider.spawned`` (or the race raises/corrupts state entirely) —
    and it passes once the decision is serialized under the same
    per-chat_id lock as ``attach()``.
    """
    import app.chat.manager as manager_mod

    fake_tickets = _FakeTicketRepo()
    monkeypatch.setattr(manager_mod, "ticket_repo", lambda: fake_tickets)

    mgr = _make_pause_manager(tmp_path, linger_seconds=0)
    monkeypatch_workdir(mgr)
    provider = mgr._provider

    async def _run():
        s = await mgr.create_session(user_email="u@x", surface=Surface.WEB)
        ws1 = FakeWS()
        attach_task = asyncio.create_task(mgr.attach(s.id, ws1))
        await _wait_until(lambda: s.id in mgr._known_protocol_sessions)
        assert s.id in mgr._known_protocol_sessions, "precondition: non-legacy (known-protocol) resume path"
        live = mgr._live[s.id]
        live.handle.emit(
            {"type": "runner_ready", "relay_protocol_version": RELAY_PROTOCOL_VERSION, "harness": "claude-code"}
        )
        assert await _wait_until(lambda: mgr._repo.get_session(s.id).relay_protocol_version == RELAY_PROTOCOL_VERSION)
        await mgr.detach_sink(s.id, ws1)
        await _wait_until(lambda: provider.paused)  # linger=0, pause fires
        assert provider.paused, "precondition: sandbox must be parked (paused) before the race"
        assert len(provider.spawned) == 1

        # Simulate server restart: clear in-memory _live. The repo row
        # keeps its sandbox_id/runner_pid, so both racers below see "no
        # local live session, but a resumable repo row" — exactly the
        # window send_user_message's own decision used to run unlocked.
        mgr._live.clear()
        session_lock = _CountingLock()
        mgr._session_locks[s.id] = session_lock
        orig_resume = provider.resume
        resume_calls: list[str] = []

        async def _slow_resume(*, sandbox_id, runner_pid, env):
            resume_calls.append(sandbox_id)
            await _wait_until(lambda: len(resume_calls) >= 2 or session_lock.attempts >= 2)
            return await orig_resume(sandbox_id=sandbox_id, runner_pid=runner_pid, env=env)

        provider.resume = _slow_resume

        ws2 = FakeWS()
        attach_task2 = asyncio.create_task(mgr.attach(s.id, ws2))
        send_task = asyncio.create_task(mgr.send_user_message(s.id, "hello after restart"))
        results = await asyncio.gather(attach_task2, send_task, return_exceptions=True)
        for r in results:
            if isinstance(r, Exception):
                raise r

        assert len(provider.spawned) == 1, (
            f"expected NO additional spawn (a pure resume), got {len(provider.spawned)} total spawns "
            "— a second spawn means attach() and send_user_message() raced _resume_from_row independently"
        )
        assert not provider.paused, f"no sandbox should be left parked/leaked in the provider: {provider.paused}"
        live = mgr._live[s.id]
        assert live.state == SessionState.ACTIVE
        alive_tasks = [t for t in live.tasks if not t.done() and t.get_coro().__name__ != "_run_auto_title"]
        assert len(alive_tasks) == 2, (
            f"expected exactly 2 live tasks (pump+wait), got {len(alive_tasks)} "
            "— extra tasks are orphaned pump/wait survivors from a double-resume/double-spawn race"
        )

        # The message must have reached the single (resumed) runner's
        # stdin exactly once — not lost, not duplicated onto an orphaned
        # second runner.
        handle = live.handle
        payloads = [json.loads(b.decode()) for b in handle._stdin_buf]
        user_msgs = [p for p in payloads if p.get("type") == "user_msg"]
        assert len(user_msgs) == 1, f"expected exactly one user_msg delivered, got {user_msgs}"
        assert user_msgs[0]["text"] == "hello after restart"

        await mgr.kill(s.id, reason="test_done")
        for t in [attach_task, attach_task2]:
            t.cancel()
            try:
                await t
            except (asyncio.CancelledError, Exception):
                pass

    asyncio.run(_run())


def test_idle_reaper_loop_survives_sweep_error(tmp_path, monkeypatch):
    """#867: a single failing sweep must NOT kill the reaper task. Before the
    guard, one unhandled error in _reap_once propagated out of the loop and the
    reaper died silently — after which sandboxes accumulated with nothing
    reaping them."""
    import app.chat.manager as manager_mod

    mgr = _make_pause_manager(tmp_path)

    attempts = {"n": 0}

    async def flaky_reap():
        attempts["n"] += 1
        if attempts["n"] == 1:
            raise RuntimeError("transient sweep failure")

    mgr._reap_once = flaky_reap

    sleeps = {"n": 0}

    async def fake_sleep(_secs):
        sleeps["n"] += 1
        if sleeps["n"] >= 3:
            raise asyncio.CancelledError()

    monkeypatch.setattr(manager_mod.asyncio, "sleep", fake_sleep)

    async def _run():
        with pytest.raises(asyncio.CancelledError):
            await mgr._idle_reaper_loop()

    asyncio.run(_run())
    assert attempts["n"] >= 2, "reaper loop died after the first failing sweep"


def test_reap_once_paused_sweep_runs_even_if_kill_raises(tmp_path):
    """#867: a failure in the kill phase must not abort the sweep — the
    paused-TTL teardown still runs (per-phase/per-item guards)."""

    async def _run():
        from datetime import datetime as _dt
        from datetime import timedelta

        mgr = _make_pause_manager(tmp_path)
        monkeypatch_workdir(mgr)
        provider = mgr._provider

        # An expired paused session (repo row only — no live entry needed).
        s = await mgr.create_session(user_email="u@x", surface=Surface.WEB)
        mgr._repo.set_sandbox_ref(s.id, sandbox_id="sbx-paused", runner_pid=1)
        mgr._repo.set_sandbox_paused_at(s.id, _dt.now(UTC) - timedelta(seconds=mgr._config.paused_ttl_seconds + 1))

        # A DEAD live entry → reaper's to_kill (dead_gc); make kill blow up.
        s2 = await mgr.create_session(user_email="u2@x", surface=Surface.WEB)
        ws = FakeWS()
        await mgr.attach(s2.id, ws)
        mgr._live[s2.id].state = SessionState.DEAD

        async def boom_kill(chat_id, reason=None):
            raise RuntimeError("kill boom")

        mgr.kill = boom_kill

        await mgr._reap_once()

        # Despite the kill phase raising, the paused-TTL sweep still destroyed
        # the expired sandbox and cleared its ref.
        assert "sbx-paused" in provider.destroyed, "paused sweep did not run after kill raised"
        assert mgr._repo.get_session(s.id).sandbox_id is None

    asyncio.run(_run())


def test_a_tool_being_composed_is_replayed_after_the_buffered_text(manager: ChatManager):
    async def _run():
        s = await manager.create_session(user_email="u@x", surface=Surface.WEB)
        ws1 = FakeWS()
        live = _attach_fake_live_with_fake_handle(manager, s.id, "u@x", ws1)
        await manager.send_user_message(s.id, "hello")
        pump_task = asyncio.create_task(manager._pump_subprocess_to_ws(live))
        live.handle.emit({"type": "token", "text": "I'll check"})
        live.handle.emit({"type": "activity", "kind": "tool_input", "tool": "Bash", "tool_use_id": "toolu_1"})
        await _wait_until(lambda: live.live_activity is not None)

        ws2 = FakeWS()
        await manager.add_sink(s.id, ws2, "u@x")
        replayed = [f["type"] for f in ws2.sent if f.get("type") in ("token", "activity")]
        assert replayed == ["token", "activity"]
        activity = next(f for f in ws2.sent if f.get("type") == "activity")
        assert activity["tool"] == "Bash" and activity["tool_use_id"] == "toolu_1"

        live.handle.emit({"type": "tool_call", "tool_use_id": "toolu_1", "tool": "Bash", "args": {}})
        await _wait_until(lambda: live.live_activity is None)
        ws3 = FakeWS()
        await manager.add_sink(s.id, ws3, "u@x")
        assert not [f for f in ws3.sent if f.get("type") == "activity"]

        live.handle.emit({"type": "activity", "kind": "tool_input", "tool": "Read", "tool_use_id": "toolu_2"})
        await _wait_until(lambda: live.live_activity is not None)
        live.handle.emit({"type": "assistant_message", "content": "done", "tokens_in": 1, "tokens_out": 1})
        await _wait_until(lambda: not live.turn_in_flight)
        assert live.live_activity is None

        pump_task.cancel()
        try:
            await pump_task
        except asyncio.CancelledError:
            pass

    asyncio.run(_run())


def test_turn_buffer_holds_tool_results_for_midturn_replay(manager: ChatManager):
    """tool_result frames must ride the turn_buffer alongside token and
    tool_call: a mid-turn reconnect replays the buffer, and replaying the
    calls without their results left every tool block stuck on "running…"
    after a refresh."""

    async def _run():
        handle = FakeHandle()
        manager._provider.spawn = AsyncMock(return_value=handle)

        s = await manager.create_session(user_email="u@x", surface=Surface.WEB)
        ws = FakeWS()
        attach_task = asyncio.create_task(manager.attach(s.id, ws))
        await _wait_until(lambda: _ws_seated(manager, s.id, ws))
        handle.emit({"type": "tool_call", "tool_use_id": "toolu_1", "tool": "Bash", "args": {}})
        handle.emit({"type": "tool_result", "tool_use_id": "toolu_1", "result": "ok"})
        await _wait_until(
            lambda: len(manager._live[s.id].turn_buffer) >= 2,
        )
        types = [f["type"] for f in manager._live[s.id].turn_buffer]
        assert types == ["tool_call", "tool_result"]
        # The runner's pairing key survives the envelope stamp untouched.
        assert all(f.get("tool_use_id") == "toolu_1" for f in manager._live[s.id].turn_buffer)
        attach_task.cancel()

    asyncio.run(_run())


class TestRestoreContext:
    """Tier 3 continuity: fresh sandboxes get a restored-conversation
    transcript (system-prompt append) instead of the old 3-user-turn stdin
    replay that dropped assistant context and ran an LLM turn per message."""

    def test_returns_none_for_fresh_session(self, manager: ChatManager):
        async def _run():
            s = await manager.create_session(user_email="u@x", surface=Surface.WEB)
            sess = manager._repo.get_session(s.id)
            assert manager._build_restore_context(sess) is None

        asyncio.run(_run())

    def test_includes_user_and_assistant_turns_in_order(self, manager: ChatManager):
        async def _run():
            s = await manager.create_session(user_email="u@x", surface=Surface.WEB)
            manager._repo.append_message(session_id=s.id, role="user", content="how many rows?")
            manager._repo.append_message(session_id=s.id, role="assistant", content="There are 42 rows.")
            manager._repo.append_message(session_id=s.id, role="user", content="which table?")
            sess = manager._repo.get_session(s.id)
            ctx = manager._build_restore_context(sess)
            assert ctx is not None
            assert "Restored conversation context" in ctx
            # Assistant turns are the whole point — the old replay dropped them.
            assert "There are 42 rows." in ctx
            assert ctx.index("how many rows?") < ctx.index("There are 42 rows.") < ctx.index("which table?")

        asyncio.run(_run())

    def test_total_char_budget_keeps_newest(self, manager: ChatManager):
        async def _run():
            s = await manager.create_session(user_email="u@x", surface=Surface.WEB)
            for i in range(30):
                manager._repo.append_message(session_id=s.id, role="user", content=f"msg-{i} " + "x" * 3000)
            sess = manager._repo.get_session(s.id)
            ctx = manager._build_restore_context(sess)
            assert ctx is not None
            assert len(ctx) <= manager._RESTORE_TOTAL_CHAR_CAP + 2000  # header slack
            assert "msg-29" in ctx, "newest message must survive the budget"
            assert "msg-0 " not in ctx, "oldest message must be dropped first"

        asyncio.run(_run())

    def test_spawn_uploads_restore_context_when_history_exists(self, manager: ChatManager, tmp_path, monkeypatch):
        from app.chat.sandbox_staging import SANDBOX_CONTEXT_RESTORE

        monkeypatch.setattr("app.auth.access.mint_session_jwt", lambda *a, **k: "tok")

        async def _run():
            s = await manager.create_session(user_email="u@x", surface=Surface.WEB)
            manager._repo.append_message(session_id=s.id, role="assistant", content="earlier answer")
            sess = manager._repo.get_session(s.id)

            handle = FakeHandle()
            writes: dict = {}
            sb = MagicMock()
            sb.files = MagicMock()

            async def _write(path, data):
                writes[path] = data

            sb.files.write = AsyncMock(side_effect=_write)
            sb.commands = MagicMock()
            sb.commands.run = AsyncMock()
            handle._sandbox = sb

            async def fake_spawn(**kw):
                return handle

            manager._provider.spawn = fake_spawn
            _make_provider_stagable(manager)
            await manager._spawn_runner(sess, tmp_path)
            assert SANDBOX_CONTEXT_RESTORE in writes
            assert "earlier answer" in str(writes[SANDBOX_CONTEXT_RESTORE])

        asyncio.run(_run())

    def test_sr11_departed_participant_turns_omitted(self, manager: ChatManager):
        """SR-11: a departed co-session participant's user turns must not be
        restored into the fresh runner's context; assistant turns stay (they
        were already visible to every remaining participant)."""

        async def _run():
            s = await manager.create_session(user_email="owner@x", surface=Surface.WEB)
            # Co-session flag lives on the row; participants carry membership.
            manager._repo._conn.execute("UPDATE chat_sessions SET is_co_session = TRUE WHERE id = ?", [s.id])
            manager._repo.add_session_participant(session_id=s.id, user_email="owner@x", user_id="u1", role="owner")
            manager._repo.add_session_participant(session_id=s.id, user_email="guest@x", user_id="u2", role="member")
            manager._repo.append_message(session_id=s.id, role="user", content="owner question", sender_email="owner@x")
            manager._repo.append_message(
                session_id=s.id, role="user", content="guest secret question", sender_email="guest@x"
            )
            manager._repo.append_message(session_id=s.id, role="assistant", content="shared answer")
            manager._repo.remove_participant(s.id, "guest@x")

            sess = manager._repo.get_session(s.id)
            ctx = manager._build_restore_context(sess)
            assert ctx is not None
            assert "owner question" in ctx
            assert "guest secret question" not in ctx, "departed participant's turn leaked into restored context"
            assert "shared answer" in ctx
            archive = manager.engine_history_archive(s.id)
            assert archive and "owner question" in archive and "shared answer" in archive
            assert "guest secret question" not in archive

        asyncio.run(_run())

    def test_crash_respawn_redelivers_trailing_unanswered_question(self, manager: ChatManager, monkeypatch):
        """A crash mid-turn leaves a persisted user turn with no assistant
        reply (send_user_message persists BEFORE delivering). The respawn
        must re-deliver exactly that one question as a LIVE turn — the
        restored transcript is read-only by instruction, so without this the
        user saw a crash notice and then silence (Devin review on #1030)."""
        monkeypatch.setattr("app.auth.access.mint_session_jwt", lambda *a, **k: "tok")

        async def _run():
            handles = [FakeHandle(), FakeHandle()]
            spawn_calls = iter(handles)

            async def fake_spawn(**kw):
                return next(spawn_calls)

            manager._provider.spawn = fake_spawn

            s = await manager.create_session(user_email="u@x", surface=Surface.WEB)
            ws = FakeWS()
            attach_task = asyncio.create_task(manager.attach(s.id, ws))
            await _wait_until(lambda: _ws_seated(manager, s.id, ws))
            # Pending question: persisted, never answered (crash follows).
            manager._repo.append_message(session_id=s.id, role="user", content="pending question?")
            handles[0].emit_eof()
            handles[0].killed = True
            await _wait_until(lambda: any(m.get("type") == "ready" for m in ws.sent))
            # The fresh runner got EXACTLY the one pending question, live.
            await _wait_until(lambda: "pending question?" in _stdin_user_texts(handles[1]))
            assert _stdin_user_texts(handles[1]).count("pending question?") == 1
            # Redelivery must go through the same turn-state bookkeeping as
            # any other live turn — otherwise _linger_then_pause doesn't know
            # a turn is in flight and can pause the sandbox mid-answer if the
            # user disconnects before the reply arrives (Devin review on
            # #1030, follow-up finding).
            assert manager._live[s.id].turn_in_flight, "redelivery must set turn_in_flight"

            await manager.kill(s.id, reason="test_done")
            handles[1].emit_eof()
            await attach_task

        asyncio.run(_run())

    def test_crash_mid_turn_keeps_the_crashed_lifetime_and_tells_the_respawn_what_ran(
        self, manager: ChatManager, monkeypatch
    ):
        monkeypatch.setattr("app.auth.access.mint_session_jwt", lambda *a, **k: "tok")

        async def _run():
            handles = [FakeHandle(), FakeHandle(), FakeHandle()]
            spawn_calls = iter(handles)

            async def fake_spawn(**kw):
                return next(spawn_calls)

            manager._provider.spawn = fake_spawn

            s = await manager.create_session(user_email="u@x", surface=Surface.WEB)
            ws = FakeWS()
            attach_task = asyncio.create_task(manager.attach(s.id, ws))
            await _wait_until(lambda: _ws_seated(manager, s.id, ws))
            await manager.send_user_message(s.id, "research one target")
            turn_id = manager._live[s.id].turn_id
            handles[0].emit(
                {"type": "tool_call", "tool": "Bash", "tool_use_id": "t1", "args": {"command": "pip install duckdb"}}
            )
            handles[0].emit({"type": "tool_result", "tool_use_id": "t1", "result": "ok"})
            handles[0].emit({"type": "token", "text": "Installed."})
            handles[0].emit_eof()
            handles[0].killed = True
            await _wait_until(lambda: _stdin_user_texts(handles[1]))

            rows = manager._repo.list_messages(s.id)
            assert [r.role for r in rows] == ["user", "assistant"]
            crashed = rows[1]
            assert {"interrupted": True, "reason": "subprocess_crashed"} in crashed.tool_calls
            assert [p["tool"] for p in crashed.parts if p.get("type") == "tool"] == ["Bash"]
            assert crashed.content == "Installed."

            redelivered = _stdin_user_texts(handles[1])
            assert len(redelivered) == 1
            assert "restarted once" in redelivered[0]
            assert "- Bash (finished): pip install duckdb" in redelivered[0]
            assert redelivered[0].endswith("Request:\nresearch one target")
            assert manager._live[s.id].turn_sandbox_restarts == {turn_id: 1}

            handles[1].emit_eof()
            handles[1].killed = True
            await _wait_until(lambda: _stdin_user_texts(handles[2]))
            assert [r.role for r in manager._repo.list_messages(s.id)] == ["user", "assistant", "assistant"]
            assert "restarted 2 times" in _stdin_user_texts(handles[2])[0]
            assert "- Bash (finished): pip install duckdb" in _stdin_user_texts(handles[2])[0]
            assert sum(manager._live[s.id].turn_sandbox_restarts.values()) == 2

            await manager.kill(s.id, reason="test_done")
            handles[2].emit_eof()
            await attach_task

        asyncio.run(_run())

    def test_crash_respawn_skips_redelivery_when_last_turn_answered(self, manager: ChatManager, monkeypatch):
        """No trailing unanswered turn → nothing is re-delivered (the old
        3-turn replay re-answered already-answered questions)."""
        monkeypatch.setattr("app.auth.access.mint_session_jwt", lambda *a, **k: "tok")

        async def _run():
            handles = [FakeHandle(), FakeHandle()]
            spawn_calls = iter(handles)

            async def fake_spawn(**kw):
                return next(spawn_calls)

            manager._provider.spawn = fake_spawn

            s = await manager.create_session(user_email="u@x", surface=Surface.WEB)
            ws = FakeWS()
            attach_task = asyncio.create_task(manager.attach(s.id, ws))
            await _wait_until(lambda: _ws_seated(manager, s.id, ws))
            manager._repo.append_message(session_id=s.id, role="user", content="answered question")
            manager._repo.append_message(session_id=s.id, role="assistant", content="the answer")
            handles[0].emit_eof()
            handles[0].killed = True
            await _wait_until(lambda: any(m.get("type") == "ready" for m in ws.sent))
            assert _stdin_user_texts(handles[1]) == []

            await manager.kill(s.id, reason="test_done")
            handles[1].emit_eof()
            await attach_task

        asyncio.run(_run())

    def test_crash_respawn_redelivery_reuses_persisted_turn_id(self, manager: ChatManager, monkeypatch):
        """#2365 review finding: the redelivered pending question must join
        the SAME turn as the answer that follows it, exactly like every
        other delivery path this PR touched (the direct send, the
        role-split producer, the interrupted _partial_save). The stored
        row's turn_id/id (set on Postgres, since both persist-before-deliver
        paths mint one before the INSERT) must be threaded into
        ``_deliver_local_user_message`` rather than letting it mint a brand
        new one — otherwise the answer never pairs with the question it
        answers."""
        monkeypatch.setattr("app.auth.access.mint_session_jwt", lambda *a, **k: "tok")

        async def _run():
            from app.chat.turn_context import read_turn

            handles = [FakeHandle(), FakeHandle()]
            spawn_calls = iter(handles)

            async def fake_spawn(**kw):
                return next(spawn_calls)

            manager._provider.spawn = fake_spawn

            s = await manager.create_session(user_email="u@x", surface=Surface.WEB)
            ws = FakeWS()
            attach_task = asyncio.create_task(manager.attach(s.id, ws))
            await _wait_until(lambda: _ws_seated(manager, s.id, ws))
            stored = manager._repo.append_message(session_id=s.id, role="user", content="pending question?")
            # The DuckDB backend above always drops turn_id on write (A3) --
            # stand in for the Postgres row, which keeps it.
            with_turn = dataclasses.replace(stored, turn_id="turn-abc-123")
            monkeypatch.setattr(manager._repo, "list_recent_messages", lambda *a, **k: [with_turn])
            handles[0].emit_eof()
            handles[0].killed = True
            await _wait_until(lambda: any(m.get("type") == "ready" for m in ws.sent))
            await _wait_until(lambda: "pending question?" in _stdin_user_texts(handles[1]))

            assert manager._live[s.id].turn_id == "turn-abc-123"
            record = read_turn(s.id)
            assert record is not None
            assert record.message_id == stored.id

            await manager.kill(s.id, reason="test_done")
            handles[1].emit_eof()
            await attach_task

        asyncio.run(_run())

    def test_crash_respawn_redelivery_mints_fresh_turn_id_when_stored_row_has_none(
        self, manager: ChatManager, monkeypatch
    ):
        """A legacy row written before the turn_id column existed -- and
        every row on the frozen DuckDB backend, which drops the column on
        write (A3) -- has turn_id=None. Redelivery must fall back to
        minting a fresh one exactly as it always has, never deliver with a
        None turn id."""
        monkeypatch.setattr("app.auth.access.mint_session_jwt", lambda *a, **k: "tok")

        async def _run():
            handles = [FakeHandle(), FakeHandle()]
            spawn_calls = iter(handles)

            async def fake_spawn(**kw):
                return next(spawn_calls)

            manager._provider.spawn = fake_spawn

            s = await manager.create_session(user_email="u@x", surface=Surface.WEB)
            ws = FakeWS()
            attach_task = asyncio.create_task(manager.attach(s.id, ws))
            await _wait_until(lambda: _ws_seated(manager, s.id, ws))
            manager._repo.append_message(session_id=s.id, role="user", content="pending question?")
            handles[0].emit_eof()
            handles[0].killed = True
            await _wait_until(lambda: any(m.get("type") == "ready" for m in ws.sent))
            await _wait_until(lambda: "pending question?" in _stdin_user_texts(handles[1]))

            assert manager._live[s.id].turn_id, "must still mint a fresh turn id"

            await manager.kill(s.id, reason="test_done")
            handles[1].emit_eof()
            await attach_task

        asyncio.run(_run())


def test_shutdown_harvest_drain_does_not_report_or_respawn_an_idle_runner_exit(tmp_path):
    async def run():
        mgr = _make_pause_manager(tmp_path, linger_seconds=999)
        monkeypatch_workdir(mgr)
        session = await mgr.create_session(user_email="u@x", surface=Surface.WEB)
        ws = FakeWS()
        attach = asyncio.create_task(mgr.attach(session.id, ws))
        await _wait_until(lambda: _ws_seated(mgr, session.id, ws))
        live = mgr._live[session.id]
        wait = live.current_wait
        handle = live.handle
        release = asyncio.Event()
        mgr._harvest_tasks[session.id] = asyncio.create_task(release.wait())
        shutdown = asyncio.create_task(mgr.shutdown())
        await _wait_until(lambda: mgr._shutting_down)
        try:
            handle.killed = True
            handle.emit_eof()
            await _wait_until(
                lambda: wait.done() or any(frame.get("kind") == "subprocess_crashed" for frame in ws.sent)
            )
            assert not any(frame.get("kind") == "subprocess_crashed" for frame in ws.sent)
            assert len(mgr._provider.spawned) == 1
            assert live.state == SessionState.ACTIVE
            assert live.crash_count == 0
        finally:
            release.set()
            await shutdown
            attach.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await attach

    asyncio.run(run())


def test_shutdown_during_crash_respawn_keeps_the_new_handle_owned_until_drain(tmp_path):
    async def run():
        mgr = _make_pause_manager(tmp_path, linger_seconds=999)
        monkeypatch_workdir(mgr)
        provider = mgr._provider
        spawn = provider.spawn
        spawning, release_spawn, release_harvest = asyncio.Event(), asyncio.Event(), asyncio.Event()

        async def delayed_spawn(**kwargs):
            if provider.spawned:
                spawning.set()
                await release_spawn.wait()
            return await spawn(**kwargs)

        provider.spawn = delayed_spawn
        session = await mgr.create_session(user_email="u@x", surface=Surface.WEB)
        ws = FakeWS()
        attach = asyncio.create_task(mgr.attach(session.id, ws))
        assert await _wait_until(lambda: _ws_seated(mgr, session.id, ws))
        live = mgr._live[session.id]
        wait, pump = live.current_wait, live.current_pump
        live.handle.killed = True
        live.handle.emit_eof()
        await asyncio.wait_for(spawning.wait(), timeout=5)
        ready_count = sum(frame.get("type") == "ready" for frame in ws.sent)
        mgr._harvest_tasks[session.id] = asyncio.create_task(release_harvest.wait())
        shutdown = asyncio.create_task(mgr.shutdown())
        assert await _wait_until(lambda: mgr._shutting_down)
        try:
            release_spawn.set()
            assert await _wait_until(wait.done)
            replacement = provider.spawned[-1]
            assert live.handle is replacement
            assert live.current_pump is pump
            assert sum(frame.get("type") == "ready" for frame in ws.sent) == ready_count
        finally:
            release_harvest.set()
            await shutdown
            attach.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await attach
        assert live.state == SessionState.PAUSED
        assert provider.paused[replacement.sandbox_id] is replacement
        assert mgr._repo.get_session(session.id).sandbox_id == replacement.sandbox_id

    asyncio.run(run())


def test_shutdown_drains_inflight_turn_with_notice(tmp_path):
    """A session whose turn is IN FLIGHT at shutdown and is about to be
    KILLED gets a user-facing 'server_restarting' notice + a done frame (so
    the composer unwedges) — instead of the answer stopping mid-generation
    with no explanation (robustness parity drain notice)."""

    async def _run():
        mgr = _make_kill_manager(tmp_path)
        monkeypatch_workdir(mgr)
        s = await mgr.create_session(user_email="u@x", surface=Surface.WEB)
        ws = FakeWS()
        attach_task = asyncio.create_task(mgr.attach(s.id, ws))
        await _wait_until(lambda: s.id in mgr._live and mgr._live[s.id].handle is not None and mgr._live[s.id].sinks)
        # Simulate a turn in progress.
        mgr._live[s.id].turn_in_flight = True

        await mgr.shutdown()

        kinds = [m.get("kind") for m in ws.sent if m.get("type") == "error"]
        assert "server_restarting" in kinds, f"expected drain notice; got {ws.sent}"
        assert any(m.get("type") == "done" for m in ws.sent), "expected a done frame to unwedge the composer"

        attach_task.cancel()
        try:
            await attach_task
        except (asyncio.CancelledError, Exception):
            pass

    asyncio.run(_run())


def test_shutdown_pause_path_suppresses_notice(tmp_path):
    """When the session is successfully PAUSED, the in-flight turn survives
    the restart (the sandbox snapshot keeps it running; `_resume_live`
    delivers its frames on reconnect) — so no 'please resend' notice must be
    sent, or the user would be invited to fire a duplicate turn."""

    async def _run():
        mgr = _make_pause_manager(tmp_path, linger_seconds=999)
        monkeypatch_workdir(mgr)
        s = await mgr.create_session(user_email="u@x", surface=Surface.WEB)
        ws = FakeWS()
        attach_task = asyncio.create_task(mgr.attach(s.id, ws))
        await _wait_until(lambda: s.id in mgr._live and mgr._live[s.id].handle is not None and mgr._live[s.id].sinks)
        mgr._live[s.id].turn_in_flight = True

        await mgr.shutdown()

        kinds = [m.get("kind") for m in ws.sent if m.get("type") == "error"]
        assert "server_restarting" not in kinds, f"pause path must stay silent; got {ws.sent}"

        attach_task.cancel()
        try:
            await attach_task
        except (asyncio.CancelledError, Exception):
            pass

    asyncio.run(_run())


def test_shutdown_pause_failure_falls_back_to_notice(tmp_path):
    """If the pause attempt fails, the session falls back to the kill path —
    the in-flight turn IS lost there, so the drain notice must fire.

    Drives the REAL ``_pause_live`` with a provider whose ``pause()`` raises
    (a sidecar that is already going down is the live case), not a stubbed
    ``_pause_live``: the production implementation catches every pause
    failure and kills the session ITSELF, which silently skipped the notice
    — a stub that raises could never have shown that."""

    async def _run():
        mgr = _make_pause_manager(tmp_path, linger_seconds=999)
        monkeypatch_workdir(mgr)
        s = await mgr.create_session(user_email="u@x", surface=Surface.WEB)
        ws = FakeWS()
        attach_task = asyncio.create_task(mgr.attach(s.id, ws))
        await _wait_until(lambda: s.id in mgr._live and mgr._live[s.id].handle is not None and mgr._live[s.id].sinks)
        mgr._live[s.id].turn_in_flight = True

        async def _boom(handle):
            raise RuntimeError("pause backend down")

        mgr._provider.pause = _boom

        await mgr.shutdown()

        kinds = [m.get("kind") for m in ws.sent if m.get("type") == "error"]
        assert "server_restarting" in kinds, f"expected drain notice on pause failure; got {ws.sent}"
        assert any(m.get("type") == "done" for m in ws.sent), "expected a done frame to unwedge the composer"

        attach_task.cancel()
        try:
            await attach_task
        except (asyncio.CancelledError, Exception):
            pass

    asyncio.run(_run())


def test_shutdown_no_notice_when_idle(tmp_path):
    """A session with no in-flight turn is drained silently (no spurious
    server_restarting notice)."""

    async def _run():
        mgr = _make_pause_manager(tmp_path, linger_seconds=999)
        monkeypatch_workdir(mgr)
        s = await mgr.create_session(user_email="u@x", surface=Surface.WEB)
        ws = FakeWS()
        attach_task = asyncio.create_task(mgr.attach(s.id, ws))
        await _wait_until(lambda: s.id in mgr._live and mgr._live[s.id].handle is not None and mgr._live[s.id].sinks)
        mgr._live[s.id].turn_in_flight = False

        await mgr.shutdown()

        kinds = [m.get("kind") for m in ws.sent if m.get("type") == "error"]
        assert "server_restarting" not in kinds

        attach_task.cancel()
        try:
            await attach_task
        except (asyncio.CancelledError, Exception):
            pass

    asyncio.run(_run())


def test_shutdown_budget_stops_after_the_first_slow_session(tmp_path, caplog):
    """`budget_s` bounds the WHOLE drain, not each session.

    Pausing/killing is a remote round-trip per session done one at a time, so
    without a bound N slow sessions hold the lifespan open past the
    container's stop_grace_period — earning a SIGKILL, which drains nothing.
    One hung session must consume the budget and the drain must then return
    rather than walk the rest (#2480)."""

    async def _run():
        mgr = _make_pause_manager(tmp_path, linger_seconds=999)
        monkeypatch_workdir(mgr)
        sessions = []
        attach_tasks = []
        for _ in range(2):
            s = await mgr.create_session(user_email="u@x", surface=Surface.WEB)
            ws = FakeWS()
            attach_tasks.append(asyncio.create_task(mgr.attach(s.id, ws)))
            await _wait_until(lambda sid=s.id, ws=ws: _ws_seated(mgr, sid, ws))
            sessions.append(s)

        drained: list[str] = []
        first = next(iter(mgr._live))

        async def _slow_pause(live, **kwargs):
            drained.append(live.chat_id)
            if live.chat_id == first:
                await asyncio.Event().wait()

        mgr._pause_live = _slow_pause

        with caplog.at_level(logging.WARNING, logger="app.chat.manager"):
            await mgr.shutdown(budget_s=0.2)

        assert drained == [first], f"the budget was spent on the first session; got {drained}"

        # The warning is an operator's only signal here, so it must count the
        # session that timed out MID-drain as undrained — it was cancelled,
        # not finished — not just the ones never reached.
        warning = next(r.getMessage() for r in caplog.records if "drain budget exhausted" in r.getMessage())
        assert "2 live session(s) left undrained" in warning, warning
        assert first in warning, warning

        for t in attach_tasks:
            t.cancel()
            try:
                await t
            except (asyncio.CancelledError, Exception):
                pass

    asyncio.run(_run())


@pytest.mark.parametrize("blocked_preparation", [False, True])
def test_shutdown_with_spent_budget_drains_nothing(tmp_path, blocked_preparation):
    """A budget already exhausted by the drains ahead of this one (the shared
    shutdown budget is first-come) must skip the drain outright, not start a
    remote pause the lifespan has no time left for."""

    async def _run():
        mgr = _make_pause_manager(tmp_path, linger_seconds=999)
        monkeypatch_workdir(mgr)
        s = await mgr.create_session(user_email="u@x", surface=Surface.WEB)
        ws = FakeWS()
        attach_task = asyncio.create_task(mgr.attach(s.id, ws))
        await _wait_until(lambda: _ws_seated(mgr, s.id, ws))

        drained: list[str] = []

        async def _record(live):
            drained.append(live.chat_id)

        mgr._pause_live = _record

        preparation = None
        release = None
        if blocked_preparation:
            import threading

            entered = asyncio.Event()
            release = threading.Event()
            loop = asyncio.get_running_loop()

            def prepare():
                loop.call_soon_threadsafe(entered.set)
                release.wait()

            preparation = asyncio.create_task(mgr._workspace_preparations.run("u@x", prepare, offload=True))
            await entered.wait()
        try:
            done, _ = await asyncio.wait({asyncio.create_task(mgr.shutdown(budget_s=0.0))}, timeout=1)
            assert done
            await next(iter(done))
        finally:
            if release is not None:
                release.set()
            if preparation is not None:
                with contextlib.suppress(asyncio.CancelledError):
                    await preparation

        assert drained == [], "a spent budget must not start a session drain"

        attach_task.cancel()
        try:
            await attach_task
        except (asyncio.CancelledError, Exception):
            pass

    asyncio.run(_run())


def test_shutdown_stops_the_idle_reaper(tmp_path):
    """The reaper pauses/kills sessions on its own tick. Left running across
    the drain it mutates the sessions shutdown() is walking, and leaves a
    pending task when the loop closes."""

    async def _run():
        mgr = _make_pause_manager(tmp_path, linger_seconds=999)
        monkeypatch_workdir(mgr)
        mgr.start_idle_reaper()
        reaper = mgr._idle_task
        assert reaper is not None and not reaper.done()

        await mgr.shutdown()

        assert reaper.cancelled() or reaper.done(), "shutdown must stop the idle reaper"
        assert mgr._idle_task is None

    asyncio.run(_run())


def test_shutdown_refuses_new_work_once_armed(tmp_path):
    """Once the drain is armed, nothing may make a session live behind it.

    The worker loop is cancelled AFTER the chat drain, so an `agent_response`
    handler that already holds the manager is still running while the drain
    walks `_live`; a session it created afterwards would keep its tasks and
    sandbox past the lifespan's database close."""

    async def _run():
        mgr = _make_pause_manager(tmp_path, linger_seconds=999)
        monkeypatch_workdir(mgr)

        await mgr.shutdown()

        with pytest.raises(ChatShuttingDown):
            await mgr.create_session(user_email="u@x", surface=Surface.WEB)
        with pytest.raises(ChatShuttingDown):
            await mgr.attach("chat_whatever", FakeWS())
        with pytest.raises(ChatShuttingDown):
            await mgr.send_user_message("chat_whatever", "hello?")

    asyncio.run(_run())


def test_shutdown_resweeps_a_session_that_slipped_in(tmp_path):
    """A caller already INSIDE create_session/attach when the gate went up
    lands its session a moment after the first snapshot. The drain re-sweeps
    `_live` instead of walking one snapshot, so that session is drained too
    rather than left owning a sandbox past teardown."""

    async def _run():
        mgr = _make_kill_manager(tmp_path)
        monkeypatch_workdir(mgr)
        s = await mgr.create_session(user_email="u@x", surface=Surface.WEB)
        ws = FakeWS()
        attach_task = asyncio.create_task(mgr.attach(s.id, ws))
        await _wait_until(lambda: _ws_seated(mgr, s.id, ws))

        now = datetime.now(UTC)
        latecomer = LiveSession(
            chat_id="chat_latecomer",
            user_email="u@x",
            state=SessionState.ACTIVE,
            handle=None,
            started_at=now,
            last_activity=now,
        )
        drained: list[str] = []
        real_drain = mgr._drain_one_on_shutdown

        async def _drain(live):
            drained.append(live.chat_id)
            if live.chat_id == s.id:
                # The race: a session registered while the first sweep runs.
                mgr._live["chat_latecomer"] = latecomer
            await real_drain(live)

        mgr._drain_one_on_shutdown = _drain

        await mgr.shutdown()

        assert "chat_latecomer" in drained, f"the re-sweep must reach it; got {drained}"

        attach_task.cancel()
        try:
            await attach_task
        except (asyncio.CancelledError, Exception):
            pass

    asyncio.run(_run())


def test_shutdown_leaves_an_already_paused_session_alone(tmp_path):
    """A PAUSED session under `on_detach: pause` is already parked exactly as
    the drain would park it — sandbox paused, refs persisted, resumable by the
    successor. Killing it would destroy the state a pause-mode restart exists
    to preserve, and the linger task parks a session on every WS disconnect,
    so on a busy instance that is most of them when a deploy lands."""

    async def _run():
        mgr = _make_pause_manager(tmp_path, linger_seconds=999)
        monkeypatch_workdir(mgr)
        s = await mgr.create_session(user_email="u@x", surface=Surface.WEB)
        ws = FakeWS()
        attach_task = asyncio.create_task(mgr.attach(s.id, ws))
        await _wait_until(lambda: _ws_seated(mgr, s.id, ws))
        live = mgr._live[s.id]
        sandbox_id = live.handle.sandbox_id

        # Park it the way a WS disconnect's linger task does.
        await mgr._pause_live(live)
        assert live.state == SessionState.PAUSED

        await mgr.shutdown()

        assert live.state == SessionState.PAUSED, "an already-paused session must survive the drain"
        assert sandbox_id not in mgr._provider.destroyed, "its sandbox must not be destroyed"
        row = mgr._repo.get_session(s.id)
        assert row.sandbox_id == sandbox_id, "the refs the successor resumes from must survive"

        attach_task.cancel()
        try:
            await attach_task
        except (asyncio.CancelledError, Exception):
            pass

    asyncio.run(_run())


def test_shutdown_pause_releases_the_routing_lease(tmp_path):
    from app.chat import routing

    async def _run():
        mgr = _make_pause_manager(tmp_path, linger_seconds=999)
        monkeypatch_workdir(mgr)
        s = await mgr.create_session(user_email="u@x", surface=Surface.WEB)
        ws = FakeWS()
        attach_task = asyncio.create_task(mgr.attach(s.id, ws))
        await _wait_until(lambda: _ws_seated(mgr, s.id, ws))
        assert routing.owner_of(s.id) == routing.this_gateway_id()

        await mgr.shutdown()

        assert mgr._live[s.id].state == SessionState.PAUSED
        assert routing.owner_of(s.id) is None

        attach_task.cancel()
        with contextlib.suppress(asyncio.CancelledError, Exception):
            await attach_task

    asyncio.run(_run())


def test_shutdown_releases_the_lease_of_an_already_paused_session(tmp_path):
    from app.chat import routing

    async def _run():
        mgr = _make_pause_manager(tmp_path, linger_seconds=999)
        monkeypatch_workdir(mgr)
        s = await mgr.create_session(user_email="u@x", surface=Surface.WEB)
        ws = FakeWS()
        attach_task = asyncio.create_task(mgr.attach(s.id, ws))
        await _wait_until(lambda: _ws_seated(mgr, s.id, ws))
        await mgr._pause_live(mgr._live[s.id])
        assert routing.owner_of(s.id) == routing.this_gateway_id()

        await mgr.shutdown()

        assert routing.owner_of(s.id) is None

        attach_task.cancel()
        with contextlib.suppress(asyncio.CancelledError, Exception):
            await attach_task

    asyncio.run(_run())


def test_shutdown_leaves_a_lease_another_gateway_took_over(tmp_path):
    from app.chat import routing

    async def _run():
        mgr = _make_pause_manager(tmp_path, linger_seconds=999)
        monkeypatch_workdir(mgr)
        s = await mgr.create_session(user_email="u@x", surface=Surface.WEB)
        ws = FakeWS()
        attach_task = asyncio.create_task(mgr.attach(s.id, ws))
        await _wait_until(lambda: _ws_seated(mgr, s.id, ws))
        routing.release_session(s.id, routing.this_gateway_id())
        assert routing.claim_session(s.id, "gw-other", ttl_s=60)

        await mgr.shutdown()

        assert routing.owner_of(s.id) == "gw-other"

        attach_task.cancel()
        with contextlib.suppress(asyncio.CancelledError, Exception):
            await attach_task

    asyncio.run(_run())


def test_shutdown_pause_waits_for_the_session_lock(tmp_path):
    async def _run():
        mgr = _make_pause_manager(tmp_path, linger_seconds=999)
        monkeypatch_workdir(mgr)
        s = await mgr.create_session(user_email="u@x", surface=Surface.WEB)
        ws = FakeWS()
        attach_task = asyncio.create_task(mgr.attach(s.id, ws))
        await _wait_until(lambda: _ws_seated(mgr, s.id, ws))
        lock = _CountingLock()
        mgr._session_locks[s.id] = lock
        await lock.acquire()

        drain = asyncio.create_task(mgr.shutdown())
        assert await _wait_until(lambda: lock.attempts >= 2)
        assert not mgr._provider.paused
        assert mgr._live[s.id].state == SessionState.ACTIVE

        lock.release()
        await drain

        assert mgr._provider.paused
        assert mgr._repo.get_session(s.id).sandbox_paused_at is not None

        attach_task.cancel()
        with contextlib.suppress(asyncio.CancelledError, Exception):
            await attach_task

    asyncio.run(_run())


def test_shutdown_stops_the_inbound_consumer(tmp_path):
    """`inbound_task` is deliberately not part of `live.tasks` — it outlives a
    pause so a paused session still wakes for a cross-gateway message, and it
    calls `_resume_live` directly, so neither gate sees it. Left running it
    un-pauses a session the drain has just parked, seconds before the
    databases close."""

    async def _run():
        mgr = _make_pause_manager(tmp_path, linger_seconds=999)
        monkeypatch_workdir(mgr)
        s = await mgr.create_session(user_email="u@x", surface=Surface.WEB)
        ws = FakeWS()
        attach_task = asyncio.create_task(mgr.attach(s.id, ws))
        await _wait_until(lambda: _ws_seated(mgr, s.id, ws))
        inbound = mgr._live[s.id].inbound_task
        assert inbound is not None and not inbound.done()

        await mgr.shutdown()

        assert inbound.done(), "the drain must stop the inbound consumer"

        attach_task.cancel()
        try:
            await attach_task
        except (asyncio.CancelledError, Exception):
            pass

    asyncio.run(_run())


def test_shutdown_waits_for_an_activation_already_in_flight(tmp_path):
    """attach()/send_user_message() hold the per-chat_id session lock across
    their whole spawn tree, and `_spawn_live` registers into `_live` only once
    the spawn RETURNS. A spawn that passed the gate a moment before it was
    armed is therefore invisible to the sweep — and would register a live
    sandbox while the lifespan is closing the databases."""

    async def _run():
        mgr = _make_kill_manager(tmp_path)
        monkeypatch_workdir(mgr)

        lock = _CountingLock()
        mgr._session_locks["chat_spawning"] = lock
        await lock.acquire()

        now = datetime.now(UTC)
        spawned = LiveSession(
            chat_id="chat_spawning",
            user_email="u@x",
            state=SessionState.ACTIVE,
            handle=None,
            started_at=now,
            last_activity=now,
        )

        async def _finish_spawn():
            await _wait_until(lambda: lock.attempts >= 2)
            mgr._live["chat_spawning"] = spawned
            lock.release()

        drained: list[str] = []

        async def _drain(live):
            drained.append(live.chat_id)

        mgr._drain_one_on_shutdown = _drain

        finisher = asyncio.create_task(_finish_spawn())
        await mgr.shutdown(budget_s=5.0)
        await finisher

        assert drained == ["chat_spawning"], f"the in-flight spawn must be drained; got {drained}"

    asyncio.run(_run())


def test_shutdown_does_not_wait_out_an_activation_it_cannot_afford(tmp_path):
    """The in-flight wait spends only what the real drain left. A spawn that
    never settles must not hold the lifespan open — the budget exists to keep
    a graceful stop from becoming the SIGKILL that drains nothing."""

    async def _run():
        mgr = _make_kill_manager(tmp_path)
        monkeypatch_workdir(mgr)

        lock = mgr._get_session_lock("chat_wedged")
        await lock.acquire()
        try:
            started = time.monotonic()
            await mgr.shutdown(budget_s=0.2)
            elapsed = time.monotonic() - started
            assert elapsed < 5.0, f"a wedged spawn must not hold shutdown, took {elapsed:.1f}s"
        finally:
            lock.release()

    asyncio.run(_run())


# ---------------------------------------------------------------------------
# Orphan sandbox reconciliation (host-local providers)
# ---------------------------------------------------------------------------


def _orphan_provider(manager: ChatManager, rows: list[dict]) -> list[str]:
    """Give the fixture's provider the host-local-provider extras: an async
    ``list_sandboxes`` (what the docker provider exposes) plus a recording
    ``destroy``. Returns the list destroyed sandbox ids land in."""
    destroyed: list[str] = []

    async def _list():
        return rows

    async def _destroy(*, sandbox_id):
        destroyed.append(sandbox_id)

    manager._provider.list_sandboxes = _list
    manager._provider.destroy = _destroy
    return destroyed


def test_orphan_sweep_destroys_sandboxes_with_no_owner(manager: ChatManager):
    """A gateway that crashed mid-session leaves containers behind with no row
    left to reap them — the paused-TTL sweep only ever sees rows."""

    async def _run():
        destroyed = _orphan_provider(
            manager,
            [{"name": "agnes-chatsbx-gone-1", "chat_id": "chat_gone", "age_seconds": 3600.0}],
        )
        assert await manager.reap_orphan_sandboxes() == 1
        assert destroyed == ["agnes-chatsbx-gone-1"]

    asyncio.run(_run())


def test_orphan_sweep_keeps_a_sandbox_its_row_still_points_at(manager: ChatManager):
    """The paused-and-resumable case: a row whose sandbox_id is this container."""

    async def _run():
        s = await manager.create_session(user_email="u@x", surface=Surface.WEB)
        manager._repo.set_sandbox_ref(s.id, sandbox_id="agnes-chatsbx-live-1", runner_pid=1)
        destroyed = _orphan_provider(
            manager,
            [{"name": "agnes-chatsbx-live-1", "chat_id": s.id, "age_seconds": 3600.0}],
        )
        assert await manager.reap_orphan_sandboxes() == 0
        assert destroyed == []

    asyncio.run(_run())


def test_orphan_sweep_retires_a_referenced_sandbox_without_the_metadata_guard(manager: ChatManager):
    async def _run():
        s = await manager.create_session(user_email="u@x", surface=Surface.WEB)
        manager._repo.set_sandbox_ref(s.id, sandbox_id="agnes-chatsbx-legacy-1", runner_pid=1)
        destroyed = _orphan_provider(
            manager,
            [
                {
                    "name": "agnes-chatsbx-legacy-1",
                    "chat_id": s.id,
                    "age_seconds": 3600.0,
                    "metadata_guarded": False,
                    "container_id": "c" * 64,
                }
            ],
        )
        retired: list[tuple[str, str]] = []

        async def _retire(*, sandbox_id, container_id):
            retired.append((sandbox_id, container_id))

        manager._provider.destroy_exact = _retire
        assert await manager.reap_orphan_sandboxes() == 1
        assert retired == [("agnes-chatsbx-legacy-1", "c" * 64)]
        assert destroyed == []

    asyncio.run(_run())


# ---------------------------------------------------------------------------
# Approval-decision routing (review follow-ups on #1145)
# ---------------------------------------------------------------------------


def test_approval_decision_local_delivery(manager: ChatManager):
    """With a live local runner, the decision is written to its stdin — no
    cross-gateway publish."""

    async def _run():
        s = await manager.create_session(user_email="u@x", surface=Surface.WEB)
        handle = FakeHandle()
        live = MagicMock()
        live.handle = handle
        live._stdin_lock = asyncio.Lock()
        manager._live[s.id] = live
        _open_card(live, "approval", "appr-1")
        with patch("app.chat.inbound.publish_control", new=AsyncMock()) as pub:
            await manager.deliver_approval_decision(s.id, "appr-1", "allow", sender_email="u@x")
        pub.assert_not_called()
        written = b"".join(handle._stdin_buf)
        assert b"approval_decision" in written
        assert b"appr-1" in written

    asyncio.run(_run())


def test_orphan_sweep_skips_young_sandboxes(manager: ChatManager):
    """_spawn_runner returns before set_sandbox_ref persists — a just-created
    sandbox legitimately has no row yet."""

    async def _run():
        destroyed = _orphan_provider(
            manager,
            [{"name": "agnes-chatsbx-fresh-1", "chat_id": "chat_fresh", "age_seconds": 5.0}],
        )
        assert await manager.reap_orphan_sandboxes() == 0
        assert destroyed == []

    asyncio.run(_run())


def test_approval_decision_dropped_when_no_runner_and_no_owner(manager: ChatManager):
    """No local runner AND no other gateway owns it → drop, never publish a
    junk control entry (which could disconnect the caller if coordination is
    down). Mirrors the kill/cancel owner check (review finding on #1145)."""

    async def _run():
        with (
            patch("app.chat.routing.owner_of", return_value=None),
            patch("app.chat.inbound.publish_control", new=AsyncMock()) as pub,
        ):
            await manager.deliver_approval_decision("chat_dead", "appr-2", "deny", sender_email="u@x")
        pub.assert_not_called()

    asyncio.run(_run())


def test_orphan_sweep_skips_sessions_this_process_serves(manager: ChatManager):
    from datetime import datetime

    from app.chat.manager import LiveSession

    async def _run():
        s = await manager.create_session(user_email="u@x", surface=Surface.WEB)
        now = datetime.now(UTC)
        manager._live[s.id] = LiveSession(
            chat_id=s.id,
            user_email="u@x",
            state=SessionState.ACTIVE,
            handle=FakeHandle(),
            started_at=now,
            last_activity=now,
        )
        destroyed = _orphan_provider(
            manager,
            [{"name": "agnes-chatsbx-inflight-1", "chat_id": s.id, "age_seconds": 3600.0}],
        )
        assert await manager.reap_orphan_sandboxes() == 0
        assert destroyed == []

    asyncio.run(_run())


def test_approval_decision_forwarded_to_remote_owner(manager: ChatManager):
    """No local runner but another gateway owns it → forward over the inbound
    control stream (command='approval'), reporting `published`."""

    async def _run():
        from app.chat.manager import DeliveryOutcome

        with (
            patch("app.chat.routing.owner_of", return_value="other-gateway"),
            patch("app.chat.routing.this_gateway_id", return_value="this-gateway"),
            patch("app.chat.inbound.publish_control", new=AsyncMock()) as pub,
        ):
            result = await manager.deliver_approval_decision(
                "chat_remote", "appr-3", "allow", sender_email="u@x", idempotency_key="k-1"
            )
        pub.assert_awaited_once()
        assert pub.await_args.args[1] == "approval"
        extra = pub.await_args.kwargs["extra"]
        assert extra["idempotency_key"] == "k-1" and extra["fingerprint"]
        assert manager._card_answers._get(("chat_remote", "approval", "appr-3")) is None
        assert result.outcome is DeliveryOutcome.PUBLISHED
        assert result.delivered is True

    asyncio.run(_run())


def test_approval_decision_publish_failure_does_not_escape(manager: ChatManager):
    """A coordination hiccup must not drop the user's chat connection.

    `deliver_approval_decision` runs on the WebSocket reader path, so an
    escaping `InboundPublishFailed` would disconnect the window instead of
    losing just the answer. The gate's own timeout still resolves the
    pending request, so the turn finishes either way. Mirrors the
    cross-gateway kill path, which already swallows this — and the caller
    still learns the publish failed via `Delivery(FAILED)`.
    """
    from app.chat import inbound

    async def _run():
        from app.chat.manager import DeliveryOutcome

        with (
            patch("app.chat.routing.owner_of", return_value="other-gateway"),
            patch("app.chat.routing.this_gateway_id", return_value="this-gateway"),
            patch(
                "app.chat.inbound.publish_control",
                new=AsyncMock(side_effect=inbound.InboundPublishFailed("coordination down")),
            ),
        ):
            # must not raise
            result = await manager.deliver_approval_decision("chat_remote", "appr-9", "allow", sender_email="u@x")
        assert result.outcome is DeliveryOutcome.FAILED
        assert result.delivered is False

    asyncio.run(_run())


def test_approval_decision_hardens_invalid_to_deny(manager: ChatManager):
    async def _run():
        s = await manager.create_session(user_email="u@x", surface=Surface.WEB)
        handle = FakeHandle()
        live = MagicMock()
        live.handle = handle
        live._stdin_lock = asyncio.Lock()
        manager._live[s.id] = live
        _open_card(live, "approval", "appr-4")
        await manager.deliver_approval_decision(s.id, "appr-4", "bogus", sender_email="u@x")
        written = b"".join(handle._stdin_buf)
        assert b'"decision": "deny"' in written

    asyncio.run(_run())


def test_spawn_env_arms_approvals_on_every_surface(manager: ChatManager, monkeypatch):
    """The gate is armed regardless of origin surface — whether anyone can
    answer a request is decided per-request at the fan-out from the attached
    sinks, not once at spawn from `session.surface`. A Slack session
    continued on the web must be able to approve."""
    monkeypatch.setattr("app.auth.access.mint_session_jwt", lambda *a, **k: "jwt")
    import app.chat.manager as manager_mod

    monkeypatch.setattr(manager_mod, "ticket_repo", lambda: _FakeTicketRepo())

    captured = {}

    async def fake_spawn(**kw):
        captured.update(kw)
        return FakeHandle()

    manager._provider.spawn = fake_spawn

    async def _env_for(surface, **kw):
        s = await manager.create_session(user_email="u@x", surface=surface, **kw)
        sess = manager._repo.get_session(s.id)
        await manager._spawn_runner(sess, Path("/tmp"))
        return captured["env"]

    async def _run():
        # No surface switches the gate off: the runner defaults to armed and
        # nothing here overrides it (AGNES_APPROVALS survives only as an
        # operator kill-switch).
        for env in (
            await _env_for(Surface.WEB),
            await _env_for(Surface.API),
            await _env_for(Surface.SLACK_DM, slack_channel_id="C1", slack_thread_ts=None),
        ):
            assert env.get("AGNES_APPROVALS", "on") == "on"

    asyncio.run(_run())


# ---------------------------------------------------------------------------
# approval_request fan-out: who (if anyone) can answer a pending request
# ---------------------------------------------------------------------------


def _approval_decisions_written(handle) -> list[dict]:
    """Every approval_decision frame the manager wrote to the runner's stdin."""
    out = []
    for line in b"".join(handle._stdin_buf).decode().splitlines():
        try:
            frame = json.loads(line)
        except ValueError:
            continue
        if frame.get("type") == "approval_decision":
            out.append(frame)
    return out


async def _pump_one_approval_request(mgr: ChatManager, live, *, request_id: str = "appr-1", tool: str = "Bash"):
    """Run the pump over a single approval_request frame and stop.

    ``pending_approvals`` going non-empty is not "the frame is handled": the
    pump registers the card BEFORE the fan-out it awaits, and only after that
    does ``_resolve_if_unattended`` write the ``unattended`` decision. Cancelling
    on the first flag cut that tail off on a loaded CI runner and flaked
    ``test_agent_api_one_shot_denies_approval_immediately`` with ``[] == [...]``.
    Wait for ``pump_parked`` too — the pump back at the top of its loop.
    """
    pump = asyncio.create_task(mgr._pump_subprocess_to_ws(live))
    live.handle.emit(
        {
            "type": "approval_request",
            "request_id": request_id,
            "tool": tool,
            "command": "agnes admin user delete bob@x",
            "reason": "admin mutation",
            "timeout_seconds": 300,
        }
    )
    await _wait_until(lambda: bool(live.pending_approvals))
    await _wait_until(lambda: pump.done() or live.handle.pump_parked)
    pump.cancel()
    try:
        await pump
    except asyncio.CancelledError:
        pass


def test_slack_origin_approval_waits_for_a_client(manager: ChatManager):
    """A Slack-origin session has no card-capable sink, but the user is one
    "Continue on web" click away — so the request is NOT auto-denied. It
    stays pending (the gate's own timeout is the backstop) and rides
    ``pending_approvals`` so a browser attaching later replays the card."""

    async def _run():
        from tests.chat_fakes import FakeWS

        s = await manager.create_session(
            user_email="u@x", surface=Surface.SLACK_DM, slack_channel_id="C1", slack_thread_ts=None
        )
        live = _attach_fake_live_with_fake_handle(manager, s.id, "u@x", FakeWS(), surface=Surface.SLACK_DM.value)
        await _pump_one_approval_request(manager, live)

        assert _approval_decisions_written(live.handle) == [], "a Slack session must not be auto-denied"
        pending = list(live.pending_approvals.values())
        assert pending and pending[0]["attended"] is False

    asyncio.run(_run())


def test_slack_session_continued_on_web_can_approve(manager: ChatManager):
    """The bug this fixes: a session STARTED in Slack and opened through the
    "Continue on web" deep link has a real web sink attached, so the request
    is marked attended, is never auto-denied, and the user's decision
    reaches the runner."""

    async def _run():
        from app.chat.replay import GapReplayGate
        from tests.chat_fakes import FakeWS

        s = await manager.create_session(
            user_email="u@x", surface=Surface.SLACK_DM, slack_channel_id="C1", slack_thread_ts=None
        )
        # The Slack bridge stand-in stays seated; the browser arrives as the
        # real web sink wrapper (GapReplayGate is what app/api/chat.py seats).
        web = GapReplayGate(FakeWS())
        live = _attach_fake_live_with_fake_handle(
            manager, s.id, "u@x", FakeWS(), surface=Surface.SLACK_DM.value, extra_sinks=(web,)
        )
        await _pump_one_approval_request(manager, live)

        assert _approval_decisions_written(live.handle) == []
        pending = list(live.pending_approvals.values())
        assert pending and pending[0]["attended"] is True

        # …and the approval actually goes through.
        await manager.deliver_approval_decision(s.id, "appr-1", "allow", sender_email="u@x")
        assert _approval_decisions_written(live.handle) == [
            {"type": "approval_decision", "request_id": "appr-1", "decision": "allow"}
        ]

    asyncio.run(_run())


def test_agent_api_one_shot_denies_approval_immediately(manager: ChatManager):
    """The agent-API one-shot path has a HeadlessSink by construction and no
    human who could ever attach a browser, so it keeps the fast deny rather
    than stalling the caller for the full approval timeout. The decision is
    `unattended`, which the runner turns into an actionable message."""

    async def _run():
        from app.chat.headless import HeadlessSink

        s = await manager.create_session(user_email="u@x", surface=Surface.API)
        live = _attach_fake_live_with_fake_handle(manager, s.id, "u@x", HeadlessSink(), surface=Surface.API.value)
        await _pump_one_approval_request(manager, live)

        assert _approval_decisions_written(live.handle) == [
            {"type": "approval_decision", "request_id": "appr-1", "decision": "unattended"}
        ]

    asyncio.run(_run())


def test_interactive_streaming_sink_keeps_an_api_session_attended(manager: ChatManager):
    """An API-origin session whose caller opted in (`"interactive": true`)
    seats a card-capable StreamingSink, so the request is NOT auto-denied —
    the same derivation that lets a Slack session continued on the web
    approve (spec Decision 2). Attendance is derived from the attached sinks,
    never latched at spawn time."""

    async def _run():
        from app.chat.streaming_sink import StreamingSink

        s = await manager.create_session(user_email="u@x", surface=Surface.API)
        live = _attach_fake_live_with_fake_handle(
            manager, s.id, "u@x", StreamingSink(supports_approvals=True), surface=Surface.API.value
        )
        await _pump_one_approval_request(manager, live)

        assert _approval_decisions_written(live.handle) == [], "an interactive API turn must not be auto-denied"
        pending = list(live.pending_approvals.values())
        assert pending and pending[0]["attended"] is True

    asyncio.run(_run())


def test_a_card_raised_after_the_sink_overflowed_is_resolved_not_stranded(manager: ChatManager):
    """Devin review, "Overflowed streams strand new cards": an interactive SSE
    client that stops draining until the sink overflows can no longer receive
    anything — `send_json` is a no-op from that point. The card raised
    afterwards used to be stamped attended (the sink still claimed
    `supports_approvals`), so the unattended resolution was skipped and the
    runner waited out the card's full timeout — up to 30 minutes for a
    question — for an answer that could never arrive.

    Deterministic: the sink is overflowed by filling its own queue against its
    own put timeout, not by waiting on a consumer."""

    async def _run():
        from app.chat.streaming_sink import StreamingSink

        sink = StreamingSink(maxsize=1, put_timeout_s=0.05, supports_approvals=True)
        s = await manager.create_session(user_email="u@x", surface=Surface.API)
        live = _attach_fake_live_with_fake_handle(manager, s.id, "u@x", sink, surface=Surface.API.value)

        # The consumer has stopped draining: one frame fits, the next times
        # out and marks the sink overflowed.
        await sink.send_json({"type": "ready"})
        await sink.send_json({"type": "token", "content": "nobody is reading"})
        assert sink._overflowed is True

        await _pump_one_approval_request(manager, live)

        assert _approval_decisions_written(live.handle) == [
            {"type": "approval_decision", "request_id": "appr-1", "decision": "unattended"}
        ], "a card published into an overflowed stream must be resolved, not left to time out"
        pending = list(live.pending_approvals.values())
        assert pending and pending[0]["attended"] is False

    asyncio.run(_run())


def test_non_interactive_streaming_sink_still_denies_immediately(manager: ChatManager):
    """`interactive` omitted keeps today's behavior byte-for-byte: the sink is
    push-only, so the API-origin fast deny fires."""

    async def _run():
        from app.chat.streaming_sink import StreamingSink

        s = await manager.create_session(user_email="u@x", surface=Surface.API)
        live = _attach_fake_live_with_fake_handle(manager, s.id, "u@x", StreamingSink(), surface=Surface.API.value)
        await _pump_one_approval_request(manager, live)

        assert _approval_decisions_written(live.handle) == [
            {"type": "approval_decision", "request_id": "appr-1", "decision": "unattended"}
        ]

    asyncio.run(_run())


def test_interactive_client_disconnect_with_a_pending_card_denies_as_unattended(manager: ChatManager):
    """Disconnect policy, unchanged and documented (spec Decision 3): the sink
    is pruned by detach_sink, _renotify_unattended_approvals re-derives
    attendance, and an API-origin session resolves the card immediately as
    `unattended`. No grace period is promised — the client can resend the
    prompt."""

    async def _run():
        from app.chat.streaming_sink import StreamingSink

        sink = StreamingSink(supports_approvals=True)
        s = await manager.create_session(user_email="u@x", surface=Surface.API)
        live = _attach_fake_live_with_fake_handle(manager, s.id, "u@x", sink, surface=Surface.API.value)
        await _pump_one_approval_request(manager, live)
        assert _approval_decisions_written(live.handle) == []

        await manager.detach_sink(s.id, sink)

        assert _approval_decisions_written(live.handle) == [
            {"type": "approval_decision", "request_id": "appr-1", "decision": "unattended"}
        ]

    asyncio.run(_run())


def test_web_session_with_no_attached_browser_still_waits(manager: ChatManager):
    """A web session whose browser is closed mid-turn keeps the request
    pending — the user reconnects and answers the replayed card. Only
    Surface.API is treated as permanently clientless."""

    async def _run():
        s = await manager.create_session(user_email="u@x", surface=Surface.WEB)
        live = _attach_fake_live_with_fake_handle(manager, s.id, "u@x", None)
        live.sinks.clear()
        await _pump_one_approval_request(manager, live)

        assert _approval_decisions_written(live.handle) == []

    asyncio.run(_run())


def test_orphan_sweep_is_a_noop_for_providers_without_listing(manager: ChatManager):
    """A provider whose sandboxes aren't host-local has no
    list_sandboxes — the sweep must do nothing, not crash the reaper."""

    async def _run():
        assert await manager.reap_orphan_sandboxes() == 0

    asyncio.run(_run())


def test_pending_approvals_live_outside_the_turn_buffer(manager: ChatManager):
    """A pending approval is separate state, not a turn-buffer frame.

    Holding it in the buffer pinned the replay watermark to an old moment,
    so a reconnect skipped everything said after the card appeared; and a
    card retained across a crash respawn rendered with buttons whose
    request_id belonged to the dead runner.
    """
    from types import SimpleNamespace

    live = SimpleNamespace(turn_buffer=[], pending_approvals={})
    # the pump routes frames by type
    for frame in (
        {"type": "token", "text": "hi", "seq": 1},
        {"type": "approval_request", "request_id": "appr-1", "seq": 2},
    ):
        if frame["type"] == "approval_request":
            live.pending_approvals[frame["request_id"]] = frame
        else:
            live.turn_buffer.append(frame)

    # a new turn clears the buffer; the unanswered card is untouched
    live.turn_buffer.clear()
    assert live.pending_approvals == {"appr-1": {"type": "approval_request", "request_id": "appr-1", "seq": 2}}
    assert live.turn_buffer == [], "the card must not pin the buffer's seq watermark"

    # answering it drops it
    live.pending_approvals.pop("appr-1", None)
    assert live.pending_approvals == {}


def test_a_web_sink_that_died_unnoticed_does_not_suppress_the_slack_nudge(manager: ChatManager):
    """`attended` is stamped BEFORE the fan-out — the frame_seq contract wants
    one envelope for every sink — but the fan-out is also where a dead sink is
    discovered. A browser that dropped without a clean close (sleeping laptop,
    lost mobile network) is still in `live.sinks` at stamp time, so the request
    went out marked attended, the Slack bridge stayed quiet, and that same
    broadcast then pruned the sink: the command stalled for the full timeout
    with nothing said anywhere (Devin Review on #1157).
    """

    class DeadWeb:
        """Looks card-capable, but every send fails — the silent-death case."""

        supports_approvals = True

        async def send_json(self, frame):
            raise ConnectionError("socket went away without a close frame")

    class RecordingSlack:
        def __init__(self):
            self.nudges = []

        async def send_json(self, frame):
            pass

        async def _post_approval_request(self, data):
            self.nudges.append(data)

    async def _run():
        slack = RecordingSlack()
        s = await manager.create_session(
            user_email="u@x", surface=Surface.SLACK_DM, slack_channel_id="C1", slack_thread_ts=None
        )
        live = _attach_fake_live_with_fake_handle(
            manager, s.id, "u@x", DeadWeb(), surface=Surface.SLACK_DM.value, extra_sinks=(slack,)
        )
        await _pump_one_approval_request(manager, live)

        assert slack.nudges, "the dead web sink suppressed the nudge and nobody was told"
        assert slack.nudges[0]["attended"] is False
        pending = list(live.pending_approvals.values())
        assert pending and pending[0]["attended"] is False, "the stored card still claims someone is holding it"

    asyncio.run(_run())


def test_replaying_a_pending_card_re_derives_who_is_attending(manager: ChatManager):
    """The stamp records who was attached when the request was RAISED. A Slack
    bridge seated afterwards replays the card, and off a stale `False` it would
    post its nudge even though a browser has since attached and is holding the
    buttons (Devin Review on #1157)."""

    async def _run():
        from tests.chat_fakes import FakeWS

        s = await manager.create_session(
            user_email="u@x", surface=Surface.SLACK_DM, slack_channel_id="C1", slack_thread_ts=None
        )
        live = _attach_fake_live_with_fake_handle(manager, s.id, "u@x", FakeWS(), surface=Surface.SLACK_DM.value)
        await _pump_one_approval_request(manager, live)
        pending = list(live.pending_approvals.values())
        assert pending and pending[0]["attended"] is False

        # A browser attaches: card-capable, so the replay must say attended.
        web = FakeWS()
        web.supports_approvals = True
        live.sinks.append(SinkEntry(participant_email="u@x", sink=web))

        late = FakeWS()
        await manager.add_sink(s.id, late, participant_email="u@x")
        replayed = [f for f in late.sent if f.get("type") == "approval_request"]
        assert replayed and replayed[0]["attended"] is True, "replay carried the stale stamp"

    asyncio.run(_run())


def test_confirmation_required_nudges_slack_when_no_web_client_is_watching(manager: ChatManager, monkeypatch):
    """The silent-stall bug: when the runner stops a turn at its per-turn
    tool-call budget, `app/web/static/js/chat.js` renders a visible system
    note — but that only reaches a LIVE web browser. A session whose only
    sink is the Slack bridge (no `supports_approvals` sink attached) used to
    get nothing at all: the turn just parked forever waiting on a "continue"
    nobody knew to send. The confirmation_required frame must now post a
    visible, actionable nudge to the originating Slack thread."""

    async def _run():
        from services.slack_bot import sink as sink_mod

        posts: list[str] = []

        async def fake_send(ch, ts, text):
            posts.append(text)

        monkeypatch.setattr(sink_mod, "send_thread_reply", fake_send)

        slack = sink_mod.SlackSinkBridge(channel="C1", thread_ts="1.1", chat_id="chat_1")
        s = await manager.create_session(
            user_email="u@x", surface=Surface.SLACK_DM, slack_channel_id="C1", slack_thread_ts=None
        )
        live = _attach_fake_live_with_fake_handle(manager, s.id, "u@x", slack, surface=Surface.SLACK_DM.value)

        pump = asyncio.create_task(manager._pump_subprocess_to_ws(live))
        live.handle.emit({"type": "confirmation_required", "reason": "tool_call_budget", "budget": 50})
        await _wait_until(lambda: bool(posts))
        pump.cancel()
        try:
            await pump
        except asyncio.CancelledError:
            pass

        assert posts, "the Slack-only session was told nothing when the turn stopped at its tool budget"
        assert "continue" in posts[0].lower()
        assert "50" in posts[0]

    asyncio.run(_run())


def test_confirmation_required_stays_quiet_when_a_web_client_is_watching(manager: ChatManager, monkeypatch):
    """A live web browser already renders `chat.js`'s system note — nudging
    the Slack thread too would be noise for someone actively watching."""

    async def _run():
        from services.slack_bot import sink as sink_mod

        posts: list[str] = []

        async def fake_send(ch, ts, text):
            posts.append(text)

        monkeypatch.setattr(sink_mod, "send_thread_reply", fake_send)

        slack = sink_mod.SlackSinkBridge(channel="C1", thread_ts="1.1", chat_id="chat_1")
        web = FakeWS()
        web.supports_approvals = True
        s = await manager.create_session(
            user_email="u@x", surface=Surface.SLACK_DM, slack_channel_id="C1", slack_thread_ts=None
        )
        live = _attach_fake_live_with_fake_handle(
            manager, s.id, "u@x", slack, surface=Surface.SLACK_DM.value, extra_sinks=(web,)
        )

        pump = asyncio.create_task(manager._pump_subprocess_to_ws(live))
        live.handle.emit({"type": "confirmation_required", "reason": "tool_call_budget", "budget": 50})
        await _wait_until(lambda: any(f.get("type") == "confirmation_required" for f in web.sent))
        pump.cancel()
        try:
            await pump
        except asyncio.CancelledError:
            pass

        assert posts == [], "a live web client is already showing the note; the Slack nudge is redundant"

    asyncio.run(_run())


async def _pump_one_confirmation_required(mgr: ChatManager, live):
    """Run the pump over a single confirmation_required frame and stop."""
    pump = asyncio.create_task(mgr._pump_subprocess_to_ws(live))
    live.handle.emit({"type": "confirmation_required", "reason": "tool_call_budget", "budget": 50})
    await _wait_until(lambda: live.pending_confirmation is not None)
    pump.cancel()
    try:
        await pump
    except asyncio.CancelledError:
        pass


def test_a_dead_web_sink_does_not_suppress_the_confirmation_required_nudge(manager: ChatManager):
    """Same dead-sink gap as approval/question cards (Devin Review on #1157),
    now confirmed for the tool-call-budget stall (review on #2460): a
    browser that dropped without a clean close is still in `live.sinks` at
    stamp time, so the frame went out marked attended, the Slack bridge
    stayed quiet, and the very same broadcast then pruned the dead sink."""

    class DeadWeb:
        supports_approvals = True

        async def send_json(self, frame):
            raise ConnectionError("socket went away without a close frame")

    class RecordingSlack:
        def __init__(self):
            self.nudges = []

        async def send_json(self, frame):
            pass

        async def _post_confirmation_required(self, data):
            self.nudges.append(data)

    async def _run():
        slack = RecordingSlack()
        s = await manager.create_session(
            user_email="u@x", surface=Surface.SLACK_DM, slack_channel_id="C1", slack_thread_ts=None
        )
        live = _attach_fake_live_with_fake_handle(
            manager, s.id, "u@x", DeadWeb(), surface=Surface.SLACK_DM.value, extra_sinks=(slack,)
        )
        await _pump_one_confirmation_required(manager, live)

        assert slack.nudges, "the dead web sink suppressed the nudge and nobody was told"
        assert slack.nudges[0]["attended"] is False
        assert live.pending_confirmation is not None
        assert live.pending_confirmation["attended"] is False, "the stored frame still claims someone is holding it"

    asyncio.run(_run())


@pytest.mark.parametrize(
    ("pump", "slack_method"),
    [
        pytest.param(_pump_one_confirmation_required, "_post_confirmation_required", id="confirmation_required"),
        pytest.param(_pump_one_approval_request, "_post_approval_request", id="approval_request"),
    ],
)
def test_a_browser_leaving_later_still_nudges_the_slack_thread(manager: ChatManager, pump, slack_method: str):
    class RecordingSlack:
        def __init__(self):
            self.nudges = []

        async def send_json(self, frame):
            pass

    async def _record(self, data):
        self.nudges.append(data)

    setattr(RecordingSlack, slack_method, _record)

    async def _run():
        from tests.chat_fakes import FakeWS

        web = FakeWS()
        web.supports_approvals = True
        slack = RecordingSlack()
        s = await manager.create_session(
            user_email="u@x", surface=Surface.SLACK_DM, slack_channel_id="C1", slack_thread_ts=None
        )
        live = _attach_fake_live_with_fake_handle(
            manager, s.id, "u@x", web, surface=Surface.SLACK_DM.value, extra_sinks=(slack,)
        )
        await pump(manager, live)
        assert slack.nudges == [], "a browser was watching — no nudge expected yet"

        await manager.detach_sink(s.id, web)

        assert slack.nudges, "nobody can see the stall any more and nobody was told"
        assert slack.nudges[0]["attended"] is False
        await manager.detach_sink(s.id, web)
        assert len(slack.nudges) == 1

    asyncio.run(_run())


def test_a_late_attaching_sink_is_told_about_a_pending_confirmation_required(manager: ChatManager):
    """A Slack bridge (or a fresh browser tab) attaching WHILE the turn is
    parked at its budget must learn that on attach, not stay silent until
    some later unrelated frame happens to reveal it (review on #2460,
    same posture as the approval/question card replay from #1157)."""

    async def _run():
        from tests.chat_fakes import FakeWS

        s = await manager.create_session(
            user_email="u@x", surface=Surface.SLACK_DM, slack_channel_id="C1", slack_thread_ts=None
        )
        live = _attach_fake_live_with_fake_handle(manager, s.id, "u@x", FakeWS(), surface=Surface.SLACK_DM.value)
        await _pump_one_confirmation_required(manager, live)
        assert live.pending_confirmation is not None

        late = FakeWS()
        await manager.add_sink(s.id, late, participant_email="u@x")
        replayed = [f for f in late.sent if f.get("type") == "confirmation_required"]
        assert replayed, "the newly attached sink was never told about the pending stall"

    asyncio.run(_run())


def test_a_resuming_user_message_clears_the_pending_confirmation(manager: ChatManager):
    """Unlike an approval/question card, a tool-call-budget stall has no
    decision frame to resolve it — the runner just un-parks on the user's
    NEXT message, whatever it says. `pending_confirmation` must follow that
    same rule rather than linger and cause a stale renotify later
    (review on #2460)."""

    async def _run():
        s = await manager.create_session(
            user_email="u@x", surface=Surface.SLACK_DM, slack_channel_id="C1", slack_thread_ts=None
        )
        live = _attach_fake_live_with_fake_handle(manager, s.id, "u@x", FakeWS(), surface=Surface.SLACK_DM.value)
        await _pump_one_confirmation_required(manager, live)
        assert live.pending_confirmation is not None

        await manager._deliver_local_user_message(live, "continue")
        assert live.pending_confirmation is None

    asyncio.run(_run())


def test_a_fast_continuation_during_a_slow_broadcast_does_not_resurrect_the_stall(manager: ChatManager):
    """`_broadcast` can await a slow sink for a while. `pending_confirmation`
    is registered BEFORE that fan-out (not after — see the sibling test
    above) precisely so a user message reaching `_deliver_local_user_message`
    on a DIFFERENT task, WHILE the broadcast is still stuck on the slow sink,
    can clear it right away. This test proves the other half: once the slow
    sink finally returns, the pump's post-broadcast bookkeeping must not
    write the now-stale frame back (review on #2460) — that would nudge
    someone to "continue" a turn that already has.
    """

    async def _run():
        release = asyncio.Event()
        entered = asyncio.Event()
        received: list[dict] = []

        class SlowWeb:
            supports_approvals = False

            async def send_json(self, frame):
                received.append(frame)
                if frame.get("type") == "confirmation_required":
                    entered.set()
                    await release.wait()

        s = await manager.create_session(
            user_email="u@x", surface=Surface.SLACK_DM, slack_channel_id="C1", slack_thread_ts=None
        )
        live = _attach_fake_live_with_fake_handle(manager, s.id, "u@x", SlowWeb(), surface=Surface.SLACK_DM.value)

        pump = asyncio.create_task(manager._pump_subprocess_to_ws(live))
        live.handle.emit({"type": "confirmation_required", "reason": "tool_call_budget", "budget": 50})
        await entered.wait()
        # The broadcast is stuck inside the slow sink's send_json right now.
        # Registration happens before the fan-out, so it is visible already.
        assert live.pending_confirmation is not None

        # The resuming message arrives on a DIFFERENT task while that
        # broadcast is still in flight.
        await manager._deliver_local_user_message(live, "continue")
        assert live.pending_confirmation is None, "the resuming message must clear it immediately"

        release.set()
        live.handle.emit({"type": "token", "text": "after the stall"})
        assert await _wait_until(lambda: any(f.get("text") == "after the stall" for f in received))
        assert live.pending_confirmation is None, "the finishing broadcast resurrected an already-resolved stall"

        pump.cancel()
        try:
            await pump
        except asyncio.CancelledError:
            pass

    asyncio.run(_run())


def test_the_kill_switch_is_settable_again(manager: ChatManager):
    """`docs/cloud-chat.md` advertises `AGNES_APPROVALS=off` as the operator
    kill-switch and the runner still honours it, but the sandbox environment is
    exactly the dict the manager builds — the host's is not merged in — so
    dropping the entry left the switch unsettable anywhere while the docs said
    otherwise (Devin Review on #1157)."""
    captured = {}

    class FakeHandle2(FakeHandle):
        pass

    async def fake_spawn(**kw):
        captured.update(kw)
        return FakeHandle2()

    manager._provider.spawn = fake_spawn

    async def _run():
        s = await manager.create_session(user_email="u@x", surface=Surface.WEB)
        sess = manager._repo.get_session(s.id)
        await manager._spawn_runner(sess, Path("/tmp"))
        assert captured["env"]["AGNES_APPROVALS"] == "on"

        import dataclasses

        manager._config = dataclasses.replace(manager._config, approvals_enabled=False)
        s2 = await manager.create_session(user_email="u@x", surface=Surface.WEB)
        sess2 = manager._repo.get_session(s2.id)
        await manager._spawn_runner(sess2, Path("/tmp"))
        assert captured["env"]["AGNES_APPROVALS"] == "off"

    asyncio.run(_run())


def test_a_rebuilt_slack_bridge_learns_about_a_pending_card(manager: ChatManager):
    """`_ensure_slack_sink` appends straight into `live.sinks` instead of going
    through `_seat_sink`/`add_sink`, so it missed the pending-approval replay:
    a bridge rebuilt on the cross-gateway forwarded-message path stayed silent
    about a card already waiting, and the unattended re-check skipped it too
    because the stored frame's `attended` was already latched False
    (Devin Review on #1157)."""

    async def _run():
        from tests.chat_fakes import FakeWS

        s = await manager.create_session(
            user_email="u@x", surface=Surface.SLACK_DM, slack_channel_id="C1", slack_thread_ts=None
        )
        live = _attach_fake_live_with_fake_handle(manager, s.id, "u@x", FakeWS(), surface=Surface.SLACK_DM.value)
        await _pump_one_approval_request(manager, live)
        assert live.pending_approvals, "a card should be waiting"

        seen = []

        class Bridge:
            """A real class, not a lambda: `_ensure_slack_sink` idempotence
            uses isinstance against this symbol."""

            def __init__(self, **kw):
                pass

            async def send_json(self, frame):
                seen.append(frame)

        import services.slack_bot.sink as sink_mod

        original = sink_mod.SlackSinkBridge
        sink_mod.SlackSinkBridge = Bridge
        try:
            await manager._ensure_slack_sink(live, {"channel": "C1", "thread_ts": None})
        finally:
            sink_mod.SlackSinkBridge = original

        cards = [f for f in seen if f.get("type") == "approval_request"]
        assert cards, "the rebuilt bridge never heard about the pending card"

    asyncio.run(_run())


def test_a_rebuilt_slack_bridge_does_not_replay_a_pending_confirmation(manager: ChatManager):
    """`_ensure_slack_sink`'s only caller (`_inbound_consumer_loop`) rebuilds
    the bridge because a forwarded user message is about to be delivered to
    this same session right after — the very message that resolves a
    pending tool-call-budget stall. Replaying the "reply `continue`" nudge
    here would tell the user to continue a turn their own message is about
    to resume (review on #2460). Approval/question cards are
    unaffected — their own reply doesn't resolve the gate that raised them,
    so they still replay (see the sibling test above)."""

    async def _run():
        from tests.chat_fakes import FakeWS

        s = await manager.create_session(
            user_email="u@x", surface=Surface.SLACK_DM, slack_channel_id="C1", slack_thread_ts=None
        )
        live = _attach_fake_live_with_fake_handle(manager, s.id, "u@x", FakeWS(), surface=Surface.SLACK_DM.value)
        await _pump_one_confirmation_required(manager, live)
        assert live.pending_confirmation is not None, "a stall should be waiting"

        seen = []

        class Bridge:
            def __init__(self, **kw):
                pass

            async def send_json(self, frame):
                seen.append(frame)

        import services.slack_bot.sink as sink_mod

        original = sink_mod.SlackSinkBridge
        sink_mod.SlackSinkBridge = Bridge
        try:
            await manager._ensure_slack_sink(live, {"channel": "C1", "thread_ts": None})
        finally:
            sink_mod.SlackSinkBridge = original

        replayed = [f for f in seen if f.get("type") == "confirmation_required"]
        assert not replayed, "the resolving message is about to land — the rebuilt bridge must not renudge"
        # The state itself is untouched — only the REPLAY to this one
        # rebuilt sink is skipped; the caller's very next line still clears
        # it via _deliver_local_user_message, exactly as the plain
        # already-attached-sink path does.
        assert live.pending_confirmation is not None

    asyncio.run(_run())


def test_the_rebuilt_slack_bridge_uses_the_documented_public_url(manager: ChatManager, monkeypatch):
    """`_ensure_slack_sink` read SERVER_URL directly while the ordinary Slack
    DM/mention path takes web_base from `get_public_url()` (PUBLIC_URL env >
    server.public_url). A deployment configuring only the yaml key got a
    Continue-on-web button everywhere EXCEPT this path — and the no-link nudge
    then named the wrong knob to fix (Devin Review on #1157)."""

    async def _run():
        from tests.chat_fakes import FakeWS

        s = await manager.create_session(
            user_email="u@x", surface=Surface.SLACK_DM, slack_channel_id="C1", slack_thread_ts=None
        )
        live = _attach_fake_live_with_fake_handle(manager, s.id, "u@x", FakeWS(), surface=Surface.SLACK_DM.value)

        seen = {}

        class Bridge:
            def __init__(self, **kw):
                seen.update(kw)

            async def send_json(self, frame):
                pass

        import services.slack_bot.sink as sink_mod

        original = sink_mod.SlackSinkBridge
        sink_mod.SlackSinkBridge = Bridge
        monkeypatch.delenv("SERVER_URL", raising=False)
        monkeypatch.setenv("PUBLIC_URL", "https://agnes.example.com")
        try:
            await manager._ensure_slack_sink(live, {"channel": "C1", "thread_ts": None})
        finally:
            sink_mod.SlackSinkBridge = original

        assert seen.get("web_base") == "https://agnes.example.com", (
            "the rebuilt bridge ignored the documented public-URL resolution"
        )

    asyncio.run(_run())


# ---------------------------------------------------------------------------
# Question-answer routing (AskUserQuestion round-trip — mirrors the
# approval-decision routing suite above)
# ---------------------------------------------------------------------------


def _question_answers_written(handle) -> list[dict]:
    """Every question_answer frame the manager wrote to the runner's stdin."""
    out = []
    for line in b"".join(handle._stdin_buf).decode().splitlines():
        try:
            frame = json.loads(line)
        except ValueError:
            continue
        if frame.get("type") == "question_answer":
            out.append(frame)
    return out


async def _pump_one_question_request(mgr: ChatManager, live, *, request_id: str = "ques-1"):
    """Run the pump over a single question_request frame and stop."""
    pump = asyncio.create_task(mgr._pump_subprocess_to_ws(live))
    live.handle.emit(
        {
            "type": "question_request",
            "request_id": request_id,
            "questions": [
                {
                    "question": "Which color?",
                    "header": "Color",
                    "options": [{"label": "Red"}, {"label": "Blue"}],
                    "multiSelect": False,
                }
            ],
            "timeout_seconds": 300,
        }
    )
    await _wait_until(lambda: bool(live.pending_questions))
    await _wait_until(lambda: pump.done() or live.handle.pump_parked)
    pump.cancel()
    try:
        await pump
    except asyncio.CancelledError:
        pass


def test_question_answer_local_delivery(manager: ChatManager):
    """With a live local runner, the answer is written to its stdin — no
    cross-gateway publish, and the manager-only `unattended` resolution can
    never ride a client answer."""

    async def _run():
        s = await manager.create_session(user_email="u@x", surface=Surface.WEB)
        handle = FakeHandle()
        live = MagicMock()
        live.handle = handle
        live._stdin_lock = asyncio.Lock()
        manager._live[s.id] = live
        _open_card(live, "question", "ques-1")
        with patch("app.chat.inbound.publish_control", new=AsyncMock()) as pub:
            await manager.deliver_question_answer(s.id, "ques-1", answers={"Which color?": "Red"}, sender_email="u@x")
        pub.assert_not_called()
        written = _question_answers_written(handle)
        assert written == [{"type": "question_answer", "request_id": "ques-1", "answers": {"Which color?": "Red"}}]

    asyncio.run(_run())


def test_question_answer_hardens_junk_to_dismissed(manager: ChatManager):
    """A payload with no usable str→str entries degrades to a dismissal
    rather than reaching the sandbox as-is."""

    async def _run():
        s = await manager.create_session(user_email="u@x", surface=Surface.WEB)
        handle = FakeHandle()
        live = MagicMock()
        live.handle = handle
        live._stdin_lock = asyncio.Lock()
        manager._live[s.id] = live
        _open_card(live, "question", "ques-2")
        await manager.deliver_question_answer(s.id, "ques-2", answers={"k": 42, 3: "v", "s": "   "}, sender_email="u@x")
        written = _question_answers_written(handle)
        assert written == [{"type": "question_answer", "request_id": "ques-2", "dismissed": True}]

    asyncio.run(_run())


def test_question_answer_forwarded_to_remote_owner(manager: ChatManager):
    """No local runner but another gateway owns the session → ride the inbound
    control stream (command='question'), reporting `published`."""

    async def _run():
        from app.chat.manager import DeliveryOutcome

        with (
            patch("app.chat.routing.owner_of", return_value="gw-other"),
            patch("app.chat.routing.this_gateway_id", return_value="gw-me"),
            patch("app.chat.inbound.publish_control", new=AsyncMock()) as pub,
        ):
            result = await manager.deliver_question_answer(
                "chat_remote", "ques-3", answers={"q": "a"}, sender_email="u@x"
            )
        pub.assert_awaited_once()
        assert pub.await_args.args[1] == "question"
        extra = pub.await_args.kwargs["extra"]
        assert extra["request_id"] == "ques-3"
        assert extra["answers"] == {"q": "a"}
        assert extra["dismissed"] is False
        assert result.outcome is DeliveryOutcome.PUBLISHED
        assert result.delivered is True

    asyncio.run(_run())


def test_question_answer_publish_failure_does_not_escape(manager: ChatManager):
    """Same posture as approvals: a coordination hiccup on the WS reader path
    must cost the answer, not the caller's chat window — and the caller
    still learns the publish failed via `Delivery(FAILED)`."""

    async def _run():
        from app.chat import inbound
        from app.chat.manager import DeliveryOutcome

        with (
            patch("app.chat.routing.owner_of", return_value="gw-other"),
            patch("app.chat.routing.this_gateway_id", return_value="gw-me"),
            patch(
                "app.chat.inbound.publish_control",
                new=AsyncMock(side_effect=inbound.InboundPublishFailed("down")),
            ),
        ):
            result = await manager.deliver_question_answer(
                "chat_remote", "ques-4", answers={"q": "a"}, sender_email="u@x"
            )
        assert result.outcome is DeliveryOutcome.FAILED
        assert result.delivered is False

    asyncio.run(_run())


def test_slack_origin_question_waits_for_a_client(manager: ChatManager):
    """A Slack-origin session has no card-capable sink, but the user is one
    "Continue on web" click away — the question stays pending (the gate's
    own timeout is the backstop) and rides ``pending_questions`` so a
    browser attaching later replays the card."""

    async def _run():
        from tests.chat_fakes import FakeWS

        s = await manager.create_session(
            user_email="u@x", surface=Surface.SLACK_DM, slack_channel_id="C1", slack_thread_ts=None
        )
        live = _attach_fake_live_with_fake_handle(manager, s.id, "u@x", FakeWS(), surface=Surface.SLACK_DM.value)
        await _pump_one_question_request(manager, live)

        assert _question_answers_written(live.handle) == [], "a Slack session must not be auto-resolved"
        pending = list(live.pending_questions.values())
        assert pending and pending[0]["attended"] is False

    asyncio.run(_run())


def test_agent_api_one_shot_resolves_question_unattended(manager: ChatManager):
    """The agent-API one-shot path has a HeadlessSink by construction and no
    human who could ever attach a browser — the question resolves immediately
    as `unattended`, which the runner turns into an actionable deny."""

    async def _run():
        from app.chat.headless import HeadlessSink

        s = await manager.create_session(user_email="u@x", surface=Surface.API)
        live = _attach_fake_live_with_fake_handle(manager, s.id, "u@x", HeadlessSink(), surface=Surface.API.value)
        await _pump_one_question_request(manager, live)

        assert _question_answers_written(live.handle) == [
            {"type": "question_answer", "request_id": "ques-1", "unattended": True}
        ]

    asyncio.run(_run())


def test_install_runner_retires_pending_questions(manager: ChatManager):
    """A handle swap broadcasts a question_resolved for every pending card —
    a request_id belongs to the process that raised it, and a fresh gate
    drops unknown ids silently (same rule as pending approvals)."""

    async def _run():
        from tests.chat_fakes import FakeWS

        s = await manager.create_session(user_email="u@x", surface=Surface.WEB)
        ws = FakeWS()
        live = _attach_fake_live_with_fake_handle(manager, s.id, "u@x", ws)
        live.pending_questions["ques-9"] = {"type": "question_request", "request_id": "ques-9"}
        live.approvals_shadowed = True
        await manager._install_runner(live, FakeHandle())
        assert live.pending_questions == {}
        assert live.approvals_shadowed is False
        resolved = [f for f in ws.sent if f.get("type") == "question_resolved"]
        assert resolved and resolved[0]["request_id"] == "ques-9"
        assert resolved[0]["decision"] == "cancelled"

    asyncio.run(_run())


def test_new_sink_gets_pending_question_replayed(manager: ChatManager):
    """A browser attaching mid-question receives the pending card (with
    re-derived attendance), or the AskUserQuestion call stalls invisibly."""

    async def _run():
        from tests.chat_fakes import FakeWS

        s = await manager.create_session(user_email="u@x", surface=Surface.WEB)
        live = _attach_fake_live_with_fake_handle(manager, s.id, "u@x", FakeWS())
        live.pending_questions["ques-7"] = {
            "type": "question_request",
            "request_id": "ques-7",
            "questions": [],
            "attended": False,
        }
        late = FakeWS()
        await manager._replay_pending_approvals_to(live, late)
        replayed = [f for f in late.sent if f.get("type") == "question_request"]
        assert replayed and replayed[0]["request_id"] == "ques-7"

    asyncio.run(_run())


# ---------------------------------------------------------------------------
# Capacity reclaim: a full host must not lock chat out for a week
# ---------------------------------------------------------------------------


def _paused_session(mgr, *, sandbox_id: str, paused_ago_seconds: float, email: str = "cap@test.com"):
    """A session parked on a sandbox — the row shape a reclaim targets."""
    from datetime import datetime as _dt
    from datetime import timedelta

    session = mgr._repo.create_session(user_email=email, surface=Surface.WEB)
    mgr._repo.set_sandbox_ref(session.id, sandbox_id=sandbox_id, runner_pid=123)
    mgr._repo.set_sandbox_paused_at(session.id, _dt.now(UTC) - timedelta(seconds=paused_ago_seconds))
    return session


def _capacity_provider(manager, *, fail_times: int):
    """Provider whose spawn refuses with the cap error `fail_times` times,
    then succeeds — i.e. a host that frees a slot once something is reaped."""
    from app.chat.provider import SandboxCapacityError

    destroyed: list[str] = []
    calls = {"spawn": 0}

    async def _spawn(**_kw):
        calls["spawn"] += 1
        if calls["spawn"] <= fail_times:
            raise SandboxCapacityError("docker_max_total_sandboxes reached (3/3)")
        return FakeHandle()

    async def _destroy(*, sandbox_id):
        destroyed.append(sandbox_id)

    manager._provider.spawn = _spawn
    manager._provider.destroy = _destroy
    return destroyed, calls


def test_spawn_reclaims_a_paused_sandbox_when_the_host_is_at_its_cap(manager: ChatManager):
    """#chat-cap: paused sandboxes count against docker_max_total_sandboxes but
    live until paused_ttl_seconds (7 days). A small cap plus a few parked
    conversations therefore locked every other user out of chat for a week,
    with no path back short of an operator deleting containers by hand."""

    async def _run():
        parked = _paused_session(manager, sandbox_id="sbx-parked", paused_ago_seconds=3600)
        destroyed, calls = _capacity_provider(manager, fail_times=1)

        handle = await manager._spawn_with_capacity_reclaim(workdir=Path("/tmp"), env={}, argv=["x"])

        assert handle is not None
        assert destroyed == ["sbx-parked"], "the parked sandbox should have been freed"
        assert calls["spawn"] == 2, "spawn must be retried once the slot is free"
        # The freed session keeps its transcript but must no longer claim a
        # sandbox that is gone — otherwise its next attach tries to resume it.
        assert manager._repo.get_session(parked.id).sandbox_id is None

    asyncio.run(_run())


def test_capacity_reclaim_frees_the_least_recently_paused_session(manager: ChatManager):
    """The conversation nobody has come back to is the cheapest to evict."""

    async def _run():
        _paused_session(manager, sandbox_id="sbx-recent", paused_ago_seconds=60, email="a@test.com")
        _paused_session(manager, sandbox_id="sbx-oldest", paused_ago_seconds=9000, email="b@test.com")
        _paused_session(manager, sandbox_id="sbx-middle", paused_ago_seconds=1800, email="c@test.com")
        destroyed, _ = _capacity_provider(manager, fail_times=1)

        await manager._spawn_with_capacity_reclaim(workdir=Path("/tmp"), env={}, argv=["x"])

        assert destroyed == ["sbx-oldest"]

    asyncio.run(_run())


def test_capacity_error_propagates_when_there_is_nothing_to_reclaim(manager: ChatManager):
    """A host full of ACTIVE sandboxes has no free lunch — surface the error
    rather than evicting a conversation somebody is using."""

    async def _run():
        from app.chat.provider import SandboxCapacityError

        destroyed, calls = _capacity_provider(manager, fail_times=99)

        with pytest.raises(SandboxCapacityError):
            await manager._spawn_with_capacity_reclaim(workdir=Path("/tmp"), env={}, argv=["x"])

        assert destroyed == []
        assert calls["spawn"] == 1, "no reclaim candidate means no pointless retry"

    asyncio.run(_run())


def test_capacity_reclaim_skips_a_session_that_is_mid_resume(manager: ChatManager):
    """A session inside `_resume_live` is PAUSED with its `sandbox_paused_at`
    still set for the whole `provider.resume()` + `_install_runner` window —
    seconds of real I/O — so the state check alone would let a concurrent
    capped spawn destroy the sandbox of a conversation the user is actively
    bringing back online (Devin Review on this PR). `_resume_live` holds
    `live._resume_lock` across exactly that window; a held lock means hands
    off, and the reclaim takes the next-oldest slot instead of queueing behind
    someone else's resume."""
    from types import SimpleNamespace

    async def _run():
        resuming_row = _paused_session(manager, sandbox_id="sbx-resuming", paused_ago_seconds=9000)
        resume_lock = asyncio.Lock()
        manager._live[resuming_row.id] = SimpleNamespace(state=SessionState.PAUSED, _resume_lock=resume_lock)
        parked = _paused_session(manager, sandbox_id="sbx-parked", paused_ago_seconds=60, email="other@test.com")
        destroyed, _ = _capacity_provider(manager, fail_times=1)

        async with resume_lock:  # stand in for _resume_live's body
            await manager._spawn_with_capacity_reclaim(workdir=Path("/tmp"), env={}, argv=["x"])

        assert destroyed == ["sbx-parked"], "the resuming session must be skipped despite being older"
        assert manager._repo.get_session(resuming_row.id).sandbox_id == "sbx-resuming"
        assert manager._repo.get_session(parked.id).sandbox_id is None

    asyncio.run(_run())


def test_capacity_reclaim_holds_the_resume_lock_while_it_evicts(manager: ChatManager):
    """Skipping a lock that is already held is only half of it: the eviction
    itself has to hold the same lock, or a resume starting one await later
    walks straight into a sandbox being destroyed. Asserted from inside
    `provider.destroy`, which runs in the middle of the teardown."""
    from types import SimpleNamespace

    async def _run():
        parked = _paused_session(manager, sandbox_id="sbx-parked", paused_ago_seconds=9000)
        resume_lock = asyncio.Lock()
        manager._live[parked.id] = SimpleNamespace(state=SessionState.PAUSED, _resume_lock=resume_lock)
        destroyed, _ = _capacity_provider(manager, fail_times=1)

        held: list[bool] = []
        inner_destroy = manager._provider.destroy

        async def _destroy(*, sandbox_id):
            held.append(resume_lock.locked())
            await inner_destroy(sandbox_id=sandbox_id)

        manager._provider.destroy = _destroy

        await manager._spawn_with_capacity_reclaim(workdir=Path("/tmp"), env={}, argv=["x"])

        assert destroyed == ["sbx-parked"]
        assert held == [True], "the eviction must run under the session's own resume lock"

    asyncio.run(_run())


def test_capacity_reclaim_never_evicts_a_session_being_served(manager: ChatManager):
    """A row can carry a stale sandbox_paused_at while this process is already
    serving it again; the in-memory state is the authority on 'in use'."""

    async def _run():
        serving = _paused_session(manager, sandbox_id="sbx-serving", paused_ago_seconds=9000)
        manager._live[serving.id] = MagicMock(state=SessionState.ACTIVE)
        parked = _paused_session(manager, sandbox_id="sbx-parked", paused_ago_seconds=60, email="other@test.com")
        destroyed, _ = _capacity_provider(manager, fail_times=1)

        await manager._spawn_with_capacity_reclaim(workdir=Path("/tmp"), env={}, argv=["x"])

        assert destroyed == ["sbx-parked"], "the ACTIVE session must be skipped despite being older"
        assert manager._repo.get_session(serving.id).sandbox_id == "sbx-serving"
        assert manager._repo.get_session(parked.id).sandbox_id is None

    asyncio.run(_run())


def test_a_resolved_approval_is_recorded_on_the_tool_call_it_gated():
    """Approval cards are not persisted, so the transcript had no trace that a
    human approved or denied a call — only the audit log did (issue #2161).
    The engine provider's request_id IS the tool call id, so the decision is
    stamped onto the buffered tool_call frame; `build_message_parts` carries
    it onto the persisted part."""
    from app.chat.manager import _record_approval_on_tool_call

    buffer = [
        {"type": "token", "text": "Looking…"},
        {"type": "tool_call", "tool_use_id": "call-1", "tool": "crm_search", "args": {"q": "a"}},
        {"type": "tool_call", "tool_use_id": "call-2", "tool": "crm_update", "args": {"id": 1}},
    ]
    _record_approval_on_tool_call(buffer, {"type": "approval_resolved", "request_id": "call-2", "decision": "allow"})
    assert buffer[2]["approval"] == "allow"
    assert "approval" not in buffer[1]

    # The native runner's `appr-…` ids match no call: nothing is claimed.
    _record_approval_on_tool_call(buffer, {"type": "approval_resolved", "request_id": "appr-7", "decision": "deny"})
    assert all("approval" not in f or f["tool_use_id"] == "call-2" for f in buffer if f["type"] == "tool_call")

    # …which is why the runner now sends the CLI's tool id alongside it.
    # Pair on that when it is there, and the native runner's decisions stop
    # being invisible on the transcript.
    _record_approval_on_tool_call(
        buffer,
        {"type": "approval_resolved", "request_id": "appr-8", "tool_use_id": "call-1", "decision": "deny"},
    )
    assert buffer[1]["approval"] == "deny"
    del buffer[1]["approval"]

    # A turn that ended before anyone answered says nothing on the row.
    _record_approval_on_tool_call(
        buffer, {"type": "approval_resolved", "request_id": "call-1", "decision": "cancelled"}
    )
    assert "approval" not in buffer[1]

    # Denials and timeouts are recorded too — the row says what happened.
    _record_approval_on_tool_call(buffer, {"type": "approval_resolved", "request_id": "call-1", "decision": "timeout"})
    assert buffer[1]["approval"] == "timeout"


def test_a_decision_that_beats_its_tool_call_still_lands_on_the_row(manager: ChatManager):
    """The native runner's REAL order when the gate resolves instantly:
    request, resolution, THEN the tool call.

    The gate answers inside the SDK's PreToolUse callback while the turn loop
    is still handing the same call out as a ``tool_call`` frame. A human
    takes seconds, so the call is normally buffered first — but a remembered
    "allow for session" or the unattended answer resolves at once and races
    it. Pairing only against what is already buffered dropped those
    decisions, on the persisted part and on the live card alike (Devin
    review on #2726). Held until the call lands, and stamped on the frame
    BEFORE it is broadcast, one stamp covers both.
    """

    async def _run():
        from tests.chat_fakes import FakeWS

        s = await manager.create_session(user_email="u@x", surface=Surface.WEB)
        ws = FakeWS()
        live = _attach_fake_live_with_fake_handle(manager, s.id, "u@x", ws)
        await manager.send_user_message(s.id, "go")

        pump = asyncio.create_task(manager._pump_subprocess_to_ws(live))
        try:
            live.handle.emit(
                {"type": "approval_request", "request_id": "appr-1-x", "tool": "Bash", "tool_use_id": "toolu_1"}
            )
            live.handle.emit(
                {"type": "approval_resolved", "request_id": "appr-1-x", "tool_use_id": "toolu_1", "decision": "allow"}
            )
            live.handle.emit({"type": "tool_call", "tool_use_id": "toolu_1", "tool": "Bash", "args": {"command": "ls"}})
            await _wait_until(lambda: any(f.get("type") == "tool_call" for f in live.turn_buffer))

            (buffered,) = [f for f in live.turn_buffer if f.get("type") == "tool_call"]
            assert buffered.get("approval") == "allow", "the persisted part must carry the decision"
            (sent,) = [f for f in ws.sent if f.get("type") == "tool_call"]
            assert sent.get("approval") == "allow", "the live card must be drawn with the decision on it"
            assert live.unpaired_approvals == {}, "a held decision is consumed when its call lands"
        finally:
            pump.cancel()
            try:
                await pump
            except asyncio.CancelledError:
                pass

    asyncio.run(_run())


def test_a_held_decision_does_not_outlive_its_turn(manager: ChatManager):
    """A decision whose call never arrived must not surface on a LATER turn's
    row that happens to reuse nothing but the bookkeeping."""

    async def _run():
        from tests.chat_fakes import FakeWS

        s = await manager.create_session(user_email="u@x", surface=Surface.WEB)
        live = _attach_fake_live_with_fake_handle(manager, s.id, "u@x", FakeWS())
        live.unpaired_approvals["toolu_stale"] = "deny"
        await manager.send_user_message(s.id, "next turn")
        assert live.unpaired_approvals == {}

    asyncio.run(_run())


def test_only_a_native_frame_with_a_tool_id_is_held():
    """An engine frame pairs on ``request_id`` and its call always precedes
    the card; a native frame with no ``tool_use_id`` has nothing that could
    ever pair. Holding either would only accumulate."""
    from app.chat.manager import _hold_unpaired_approval

    held: dict[str, str] = {}
    _hold_unpaired_approval(held, {"request_id": "call-9", "decision": "allow"})
    _hold_unpaired_approval(held, {"request_id": "appr-3-x", "decision": "deny"})
    _hold_unpaired_approval(held, {"tool_use_id": "toolu_2", "decision": "cancelled"})
    assert held == {}, "nothing pairable, and a cancelled card records nothing"
    _hold_unpaired_approval(held, {"request_id": "appr-4-x", "tool_use_id": "toolu_3", "decision": "timeout"})
    assert held == {"toolu_3": "timeout"}


def test_local_approval_delivery_reports_accepted_local(manager: ChatManager):
    async def _run():
        from app.chat.manager import DeliveryOutcome
        from tests.chat_fakes import FakeWS

        s = await manager.create_session(user_email="u@x", surface=Surface.WEB)
        live = _attach_fake_live_with_fake_handle(manager, s.id, "u@x", FakeWS())
        _open_card(live, "approval", "appr-1")
        result = await manager.deliver_approval_decision(s.id, "appr-1", "allow", sender_email="u@x")
        assert result.outcome is DeliveryOutcome.ACCEPTED_LOCAL
        assert result.delivered is True
        assert result.reason is None
        assert _approval_decisions_written(live.handle) == [
            {"type": "approval_decision", "request_id": "appr-1", "decision": "allow"}
        ]

        again = await manager.deliver_approval_decision(s.id, "appr-1", "deny", sender_email="u@x")
        assert again.outcome is DeliveryOutcome.FAILED
        assert again.reason == "already_answered"
        assert _approval_decisions_written(live.handle) == [
            {"type": "approval_decision", "request_id": "appr-1", "decision": "allow"}
        ]

    asyncio.run(_run())


def test_concurrent_answers_from_two_surfaces_send_one_and_tell_the_other_it_was_already_answered(
    manager: ChatManager,
):
    async def _run():
        from app.chat.manager import DeliveryOutcome
        from tests.chat_fakes import FakeWS

        s = await manager.create_session(user_email="u@x", surface=Surface.WEB)
        live = _attach_fake_live_with_fake_handle(manager, s.id, "u@x", FakeWS())
        _open_card(live, "approval", "appr-1")
        _open_card(live, "question", "ques-1")
        web, phone = await asyncio.gather(
            manager.deliver_approval_decision(s.id, "appr-1", "allow", sender_email="u@x", idempotency_key="web"),
            manager.deliver_approval_decision(s.id, "appr-1", "deny", sender_email="u@x", idempotency_key="phone"),
        )
        assert web.outcome is DeliveryOutcome.ACCEPTED_LOCAL
        assert (phone.outcome, phone.reason) == (DeliveryOutcome.FAILED, "already_answered")
        assert _approval_decisions_written(live.handle) == [
            {"type": "approval_decision", "request_id": "appr-1", "decision": "allow"}
        ]
        first, second = await asyncio.gather(
            manager.deliver_question_answer(s.id, "ques-1", answers={"Q?": "a"}, sender_email="u@x"),
            manager.deliver_question_answer(s.id, "ques-1", dismissed=True, sender_email="u@x"),
        )
        assert first.outcome is DeliveryOutcome.ACCEPTED_LOCAL
        assert (second.outcome, second.reason) == (DeliveryOutcome.FAILED, "already_answered")

    asyncio.run(_run())


def test_an_unconfirmed_first_answer_keeps_the_card_so_a_competing_answer_is_not_written(
    manager: ChatManager, monkeypatch
):
    async def _run():
        import app.chat.manager as manager_mod
        from app.chat.manager import DeliveryOutcome
        from tests.chat_fakes import FakeWS

        monkeypatch.setattr(manager_mod, "_STDIN_DELIVERY_TIMEOUT_S", 0.05)
        s = await manager.create_session(user_email="u@x", surface=Surface.WEB)
        live = _attach_fake_live_with_fake_handle(manager, s.id, "u@x", FakeWS())
        _open_card(live, "approval", "appr-1")
        written: list[bytes] = []

        class _StalledStdin:
            def write(self, b):
                written.append(b)

            async def drain(self):
                await asyncio.Event().wait()

        class _StalledHandle:
            stdin = _StalledStdin()

        live.handle = _StalledHandle()
        first = await manager.deliver_approval_decision(s.id, "appr-1", "allow", sender_email="u@x")
        assert (first.outcome, first.reason) == (DeliveryOutcome.FAILED, None)
        second = await manager.deliver_approval_decision(s.id, "appr-1", "deny", sender_email="u@x")
        assert (second.outcome, second.reason) == (DeliveryOutcome.FAILED, "already_answered")
        assert len(written) == 1

    asyncio.run(_run())


def test_a_definite_refusal_frees_the_card_but_an_in_flight_answer_is_never_evicted():
    async def _run():
        from app.chat.card_answers import FIRST, TAKEN, CardAnswers
        from app.chat.manager import Delivery, DeliveryOutcome

        book = CardAnswers(limit=2)
        release = asyncio.Event()
        calls: list[str] = []

        def deliver(name, result, wait=False):
            async def run():
                calls.append(name)
                if wait:
                    await release.wait()
                return result

            return run

        accepted = Delivery(DeliveryOutcome.ACCEPTED_LOCAL)
        held = asyncio.create_task(
            book.answer(
                ("c", "approval", "a"), sender="u", key=None, fingerprint="1", deliver=deliver("a1", accepted, True)
            )
        )
        await asyncio.sleep(0)
        for i in range(4):
            await book.answer(
                ("c", "approval", f"x{i}"), sender="u", key=None, fingerprint="1", deliver=deliver("x", accepted)
            )
        racing = asyncio.create_task(
            book.answer(("c", "approval", "a"), sender="v", key=None, fingerprint="2", deliver=deliver("a2", accepted))
        )
        await asyncio.sleep(0)
        release.set()
        assert (await held).verdict == FIRST
        assert (await racing).verdict == TAKEN
        assert calls.count("a1") == 1 and "a2" not in calls

        refused = Delivery(DeliveryOutcome.FAILED, "concurrency_cap")
        await book.answer(("c", "question", "q"), sender="u", key=None, fingerprint="1", deliver=deliver("q1", refused))
        retried = await book.answer(
            ("c", "question", "q"), sender="u", key=None, fingerprint="1", deliver=deliver("q2", accepted)
        )
        assert retried.verdict == FIRST and "q2" in calls

    asyncio.run(_run())


def test_an_answer_cancelled_before_anything_was_written_frees_the_card(manager: ChatManager):
    async def _run():
        from app.chat.manager import DeliveryOutcome
        from tests.chat_fakes import FakeWS

        s = await manager.create_session(user_email="u@x", surface=Surface.WEB)
        live = _attach_fake_live_with_fake_handle(manager, s.id, "u@x", FakeWS())
        _open_card(live, "approval", "appr-1")
        await live._stdin_lock.acquire()
        waiting = asyncio.create_task(manager.deliver_approval_decision(s.id, "appr-1", "allow", sender_email="u@x"))
        assert await _wait_until(
            lambda: manager._card_answers._get((s.id, "approval", "appr-1")) is not None, timeout=2
        )
        waiting.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await waiting
        live._stdin_lock.release()
        retried = await manager.deliver_approval_decision(s.id, "appr-1", "deny", sender_email="u@x")
        assert retried.outcome is DeliveryOutcome.ACCEPTED_LOCAL
        assert _approval_decisions_written(live.handle) == [
            {"type": "approval_decision", "request_id": "appr-1", "decision": "deny"}
        ]

    asyncio.run(_run())


def test_a_resolved_card_drops_its_unconfirmed_hold_but_keeps_a_delivered_result_for_replay(
    manager: ChatManager, monkeypatch
):
    async def _run():
        import app.chat.manager as manager_mod
        from app.chat.manager import DeliveryOutcome
        from tests.chat_fakes import FakeWS

        monkeypatch.setattr(manager_mod, "_STDIN_DELIVERY_TIMEOUT_S", 0.05)
        s = await manager.create_session(user_email="u@x", surface=Surface.WEB)
        live = _attach_fake_live_with_fake_handle(manager, s.id, "u@x", FakeWS())
        _open_card(live, "question", "ques-1")
        delivered = await manager.deliver_question_answer(
            s.id, "ques-1", dismissed=True, sender_email="u@x", idempotency_key="k-q"
        )
        _open_card(live, "approval", "appr-1")
        real_handle = live.handle

        class _StalledStdin:
            def write(self, b):
                return None

            async def drain(self):
                await asyncio.Event().wait()

        live.handle = SimpleNamespace(stdin=_StalledStdin())
        held = await manager.deliver_approval_decision(s.id, "appr-1", "allow", sender_email="u@x")
        assert (held.outcome, held.reason) == (DeliveryOutcome.FAILED, None)
        assert manager._card_answers._get((s.id, "approval", "appr-1")) is not None
        live.handle = real_handle
        live.pending_approvals.pop("appr-1")
        live.pending_questions.pop("ques-1")
        await manager._broadcast(live, {"type": "approval_resolved", "request_id": "appr-1", "decision": "timeout"})
        await manager._broadcast(live, {"type": "question_resolved", "request_id": "ques-1", "decision": "dismissed"})
        assert manager._card_answers._get((s.id, "approval", "appr-1")) is None
        replay = await manager.deliver_question_answer(
            s.id, "ques-1", dismissed=True, sender_email="u@x", idempotency_key="k-q"
        )
        assert replay == delivered

        manager._drop_run_dispatch(s.id)
        manager._live.pop(s.id)
        after_stop = await manager.deliver_question_answer(
            s.id, "ques-1", dismissed=True, sender_email="u@x", idempotency_key="k-q"
        )
        assert after_stop == delivered and after_stop.outcome is DeliveryOutcome.ACCEPTED_LOCAL

    asyncio.run(_run())


def test_answers_beyond_the_in_flight_bound_are_refused_and_an_open_hold_is_never_evicted():
    async def _run():
        from app.chat.card_answers import BUSY, FIRST, TAKEN, CardAnswers, mark_sending
        from app.chat.manager import Delivery, DeliveryOutcome

        book = CardAnswers(limit=1, pending_limit=1)
        release = asyncio.Event()
        accepted = Delivery(DeliveryOutcome.ACCEPTED_LOCAL)
        unconfirmed = Delivery(DeliveryOutcome.FAILED)

        async def stalled():
            await release.wait()
            return accepted

        async def sent_unconfirmed():
            mark_sending("c", "h")
            return unconfirmed

        async def ok():
            return accepted

        held = await book.answer(
            ("c", "approval", "h"), sender="u", key=None, fingerprint="1", deliver=sent_unconfirmed
        )
        assert held.verdict == FIRST
        for i in range(3):
            await book.answer(("c", "approval", f"x{i}"), sender="u", key=None, fingerprint="1", deliver=ok)
        again = await book.answer(("c", "approval", "h"), sender="v", key=None, fingerprint="2", deliver=ok)
        assert again.verdict == TAKEN

        blocking = asyncio.create_task(
            book.answer(("c", "approval", "b"), sender="u", key=None, fingerprint="1", deliver=stalled)
        )
        await asyncio.sleep(0)
        busy = await book.answer(("c", "approval", "n"), sender="u", key=None, fingerprint="1", deliver=ok)
        assert busy.verdict == BUSY
        release.set()
        assert (await blocking).verdict == FIRST
        assert (
            await book.answer(("c", "approval", "n"), sender="u", key=None, fingerprint="1", deliver=ok)
        ).verdict == FIRST

        book.card_closed("c", "h")
        assert (
            await book.answer(("c", "approval", "h"), sender="v", key=None, fingerprint="2", deliver=ok)
        ).verdict == FIRST

    asyncio.run(_run())


@pytest.mark.parametrize("kind", ["approval", "question"])
def test_a_forwarded_answer_after_the_card_closed_is_not_written(manager: ChatManager, monkeypatch, kind):
    async def _run():
        import functools

        import app.chat.manager as manager_mod
        from tests.chat_fakes import FakeWS

        monkeypatch.setattr(manager_mod, "_STDIN_DELIVERY_TIMEOUT_S", 0.3)
        s = await manager.create_session(user_email="u@x", surface=Surface.WEB)
        live = _attach_fake_live_with_fake_handle(manager, s.id, "u@x", FakeWS())
        rid = "appr-1" if kind == "approval" else "ques-1"
        _open_card(live, kind, rid)
        written: list[bytes] = []

        class _StalledStdin:
            def write(self, b):
                written.append(b)

            async def drain(self):
                await asyncio.Event().wait()

        live.handle = SimpleNamespace(stdin=_StalledStdin())

        def forwarded(key: str):
            entry = {"request_id": rid, "sender": "u@x", "idempotency_key": key, "decision": "deny", "dismissed": True}
            consume = (
                functools.partial(manager._consume_forwarded_approval, live, entry, "deny")
                if kind == "approval"
                else functools.partial(manager._consume_forwarded_question, live, entry, True)
            )
            return manager._answer_forwarded(s.id, kind, entry, key, consume)

        first = asyncio.create_task(forwarded("a"))
        assert await _wait_until(lambda: len(written) == 1, timeout=2)
        (live.pending_approvals if kind == "approval" else live.pending_questions).pop(rid)
        await manager._broadcast(live, {"type": f"{kind}_resolved", "request_id": rid, "decision": "deny"})
        await first
        await forwarded("b")
        assert len(written) == 1
        assert manager._card_answers._get((s.id, kind, rid)) is None

    asyncio.run(_run())


def test_a_runner_that_exits_drops_the_unconfirmed_holds_of_its_session(manager: ChatManager, tmp_path):
    async def _run():
        from app.chat.card_answers import mark_sending
        from app.chat.manager import Delivery, DeliveryOutcome
        from tests.chat_fakes import FakeWS

        s = await manager.create_session(user_email="u@x", surface=Surface.WEB)
        live = _attach_fake_live_with_fake_handle(manager, s.id, "u@x", FakeWS())

        async def sent_unconfirmed():
            mark_sending(s.id, "appr-1")
            return Delivery(DeliveryOutcome.FAILED)

        card = (s.id, "approval", "appr-1")
        await manager._card_answers.answer(card, sender="u@x", key=None, fingerprint="1", deliver=sent_unconfirmed)
        assert manager._card_answers._get(card) is not None

        async def exits_cleanly():
            return 0

        live.handle = SimpleNamespace(wait=exits_cleanly)
        await manager._wait_for_exit_and_respawn(live, tmp_path)
        assert manager._card_answers._get(card) is None

    asyncio.run(_run())


def test_a_cancelled_runner_watcher_keeps_the_hold_so_a_retry_is_not_written(manager: ChatManager, tmp_path):
    async def _run():
        from app.chat.card_answers import mark_sending
        from app.chat.manager import Delivery, DeliveryOutcome
        from tests.chat_fakes import FakeWS

        s = await manager.create_session(user_email="u@x", surface=Surface.WEB)
        live = _attach_fake_live_with_fake_handle(manager, s.id, "u@x", FakeWS())
        _open_card(live, "approval", "appr-1")

        async def sent_unconfirmed():
            mark_sending(s.id, "appr-1")
            return Delivery(DeliveryOutcome.FAILED)

        card = (s.id, "approval", "appr-1")
        await manager._card_answers.answer(card, sender="u@x", key=None, fingerprint="1", deliver=sent_unconfirmed)
        runner = live.handle
        waiting = asyncio.Event()

        async def wait_forever():
            waiting.set()
            await asyncio.Event().wait()

        live.handle = SimpleNamespace(wait=wait_forever, stdin=runner.stdin)
        watcher = asyncio.create_task(manager._wait_for_exit_and_respawn(live, tmp_path))
        await asyncio.wait_for(waiting.wait(), timeout=5)
        watcher.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await watcher
        assert manager._card_answers._get(card) is not None
        retry = await manager.deliver_approval_decision(s.id, "appr-1", "deny", sender_email="u@x")
        assert (retry.outcome, retry.reason) == (DeliveryOutcome.FAILED, "already_answered")
        assert _approval_decisions_written(runner) == []

    asyncio.run(_run())


def test_a_keyed_answer_fingerprints_only_the_bounded_change_and_an_unkeyed_one_keeps_none(manager: ChatManager):
    async def _run():
        from app.chat.manager import DeliveryOutcome
        from tests.chat_fakes import FakeWS

        s = await manager.create_session(user_email="u@x", surface=Surface.WEB)
        live = _attach_fake_live_with_fake_handle(manager, s.id, "u@x", FakeWS())
        _open_card(live, "approval", "appr-1")
        _open_card(live, "approval", "appr-2")
        first = await manager.deliver_approval_decision(
            s.id, "appr-1", "deny", sender_email="u@x", change="x" * 5000 + "y", idempotency_key="k-1"
        )
        assert first.outcome is DeliveryOutcome.ACCEPTED_LOCAL
        assert len(manager._card_answers._get((s.id, "approval", "appr-1")).fingerprint) == 64
        resent = await manager.deliver_approval_decision(
            s.id, "appr-1", "deny", sender_email="u@x", change="x" * 5000 + "z", idempotency_key="k-1"
        )
        assert resent == first
        await manager.deliver_approval_decision(s.id, "appr-2", "deny", sender_email="u@x", change="x" * 100_000)
        assert manager._card_answers._get((s.id, "approval", "appr-2")).fingerprint == ""

    asyncio.run(_run())


def test_a_delivery_can_only_mark_its_own_card_as_sending():
    async def _run():
        from app.chat.card_answers import FIRST, CardAnswers, mark_sending

        book = CardAnswers()

        async def marks_another_card():
            mark_sending("c", "other")
            mark_sending("elsewhere", "a")
            raise asyncio.CancelledError

        with contextlib.suppress(asyncio.CancelledError):
            await book.answer(("c", "approval", "a"), sender="u", key=None, fingerprint="1", deliver=marks_another_card)
        assert book._get(("c", "approval", "a")) is None

        async def ok():
            from app.chat.manager import Delivery, DeliveryOutcome

            return Delivery(DeliveryOutcome.ACCEPTED_LOCAL)

        assert (
            await book.answer(("c", "approval", "a"), sender="v", key=None, fingerprint="2", deliver=ok)
        ).verdict == FIRST

    asyncio.run(_run())


def test_a_resend_after_a_lost_response_returns_the_first_result_and_a_changed_body_is_refused(
    manager: ChatManager,
):
    async def _run():
        from app.chat.manager import DeliveryOutcome
        from tests.chat_fakes import FakeWS

        s = await manager.create_session(user_email="u@x", surface=Surface.WEB)
        live = _attach_fake_live_with_fake_handle(manager, s.id, "u@x", FakeWS())
        _open_card(live, "approval", "appr-1")
        _open_card(live, "question", "ques-1")
        sent = await manager.deliver_approval_decision(
            s.id, "appr-1", "allow", sender_email="u@x", idempotency_key="k-1"
        )
        answered = await manager.deliver_question_answer(
            s.id, "ques-1", answers={"Q?": "a"}, sender_email="u@x", idempotency_key="k-2"
        )
        live.pending_approvals.pop("appr-1")
        live.pending_questions.pop("ques-1")

        resent = await manager.deliver_approval_decision(
            s.id, "appr-1", "allow", sender_email="U@x", idempotency_key="k-1"
        )
        assert resent == sent and resent.outcome is DeliveryOutcome.ACCEPTED_LOCAL
        assert (
            await manager.deliver_question_answer(
                s.id, "ques-1", answers={"Q?": "a"}, sender_email="u@x", idempotency_key="k-2"
            )
            == answered
        )
        assert len(_approval_decisions_written(live.handle)) == 1

        changed = await manager.deliver_approval_decision(
            s.id, "appr-1", "deny", sender_email="u@x", idempotency_key="k-1"
        )
        assert changed.reason == "idempotency_key_reused"
        other = await manager.deliver_approval_decision(
            s.id, "appr-1", "allow", sender_email="v@x", idempotency_key="k-1"
        )
        assert other.reason == "unknown_request"

    asyncio.run(_run())


def test_a_failed_stdin_write_reports_failed_not_accepted(manager: ChatManager):
    """The local helper used to swallow the exception and return None, so the
    caller could not tell a delivered decision from a lost one (spec
    Decision 3)."""

    async def _run():
        from app.chat.manager import DeliveryOutcome
        from tests.chat_fakes import FakeWS

        s = await manager.create_session(user_email="u@x", surface=Surface.WEB)
        live = _attach_fake_live_with_fake_handle(manager, s.id, "u@x", FakeWS())

        class _DeadStdin:
            def write(self, b):
                raise BrokenPipeError("sandbox went away")

            async def drain(self):
                return None

        class _DeadHandle:
            stdin = _DeadStdin()

        live.handle = _DeadHandle()
        result = await manager.deliver_approval_decision(s.id, "appr-1", "allow", sender_email="u@x")
        assert result.outcome is DeliveryOutcome.FAILED
        assert result.delivered is False

    asyncio.run(_run())


def test_a_stalled_drain_is_bounded_and_reports_failed(manager: ChatManager, monkeypatch):
    """`await drain()` against a sandbox whose pipe is full blocks the HTTP
    route's own event loop for as long as the peer stays stuck. Bounded by
    `_STDIN_DELIVERY_TIMEOUT_S` (spec Decision 3)."""

    async def _run():
        import app.chat.manager as manager_mod
        from app.chat.manager import DeliveryOutcome
        from tests.chat_fakes import FakeWS

        monkeypatch.setattr(manager_mod, "_STDIN_DELIVERY_TIMEOUT_S", 0.05)

        s = await manager.create_session(user_email="u@x", surface=Surface.WEB)
        live = _attach_fake_live_with_fake_handle(manager, s.id, "u@x", FakeWS())

        class _StalledStdin:
            def write(self, b):
                return None

            async def drain(self):
                await asyncio.Event().wait()

        class _StalledHandle:
            stdin = _StalledStdin()

        live.handle = _StalledHandle()
        delivery = asyncio.create_task(manager.deliver_approval_decision(s.id, "appr-1", "allow", sender_email="u@x"))
        assert await _wait_until(delivery.done, timeout=2.5), "the patched bound did not end the stalled drain"
        assert delivery.result().outcome is DeliveryOutcome.FAILED

    asyncio.run(_run())


def test_no_live_runner_and_no_owner_reports_no_destination(manager: ChatManager):
    async def _run():
        from app.chat.manager import DeliveryOutcome

        result = await manager.deliver_approval_decision("no-such-session", "appr-1", "deny", sender_email="u@x")
        assert result.outcome is DeliveryOutcome.NO_DESTINATION
        assert result.delivered is False

    asyncio.run(_run())


def test_an_engine_id_the_handle_no_longer_holds_reports_unknown_request(manager: ChatManager):
    """Decision 5: the engine provider drops an unknown/duplicate id locally.
    The manager asks the handle first (duck-typed `knows_approval`) so the
    route reports the drop instead of an `accepted_local` for a decision that
    goes nowhere."""

    async def _run():
        from app.chat.manager import DeliveryOutcome
        from tests.chat_fakes import FakeWS

        s = await manager.create_session(user_email="u@x", surface=Surface.WEB)
        live = _attach_fake_live_with_fake_handle(manager, s.id, "u@x", FakeWS())
        real_handle = live.handle

        class _EngineHandle:
            stdin = real_handle.stdin

            def knows_approval(self, request_id: str) -> bool:
                return request_id == "call-live"

        live.handle = _EngineHandle()
        result = await manager.deliver_approval_decision(s.id, "call-gone", "allow", sender_email="u@x")
        assert result.outcome is DeliveryOutcome.FAILED
        assert result.reason == "unknown_request"
        assert _approval_decisions_written(real_handle) == [], "a dropped decision must not reach stdin"

        ok = await manager.deliver_approval_decision(s.id, "call-live", "allow", sender_email="u@x")
        assert ok.outcome is DeliveryOutcome.ACCEPTED_LOCAL

    asyncio.run(_run())


def test_an_engine_question_id_the_handle_no_longer_holds_reports_unknown_request(manager: ChatManager):
    """Devin review round 2: the engine's `_resolve_question` claims membership
    in `pending_questions` and DROPS an id it no longer holds, so reporting
    `accepted_local` left the caller waiting forever for a resolution nobody
    would emit. The manager asks the handle first (duck-typed
    `knows_question`), exactly as the approval path does."""

    async def _run():
        from app.chat.manager import DeliveryOutcome
        from tests.chat_fakes import FakeWS

        s = await manager.create_session(user_email="u@x", surface=Surface.WEB)
        live = _attach_fake_live_with_fake_handle(manager, s.id, "u@x", FakeWS())
        real_handle = live.handle

        class _EngineHandle:
            stdin = real_handle.stdin

            def knows_question(self, request_id: str) -> bool:
                return request_id == "ques-live"

        live.handle = _EngineHandle()
        gone = await manager.deliver_question_answer(
            s.id, "ques-gone", answers={"Which environment?": "staging"}, sender_email="u@x"
        )
        assert gone.outcome is DeliveryOutcome.FAILED
        assert gone.reason == "unknown_request"
        assert b"".join(real_handle._stdin_buf) == b"", "a dropped answer must not reach stdin"

        ok = await manager.deliver_question_answer(
            s.id, "ques-live", answers={"Which environment?": "staging"}, sender_email="u@x"
        )
        assert ok.outcome is DeliveryOutcome.ACCEPTED_LOCAL

    asyncio.run(_run())


def test_a_raising_knows_question_probe_falls_through_to_the_write(manager: ChatManager):
    """ "Cannot tell" is not "unknown": a broken probe must not turn a real
    answer into a false `unknown_request` (same posture as the approval
    path)."""

    async def _run():
        from app.chat.manager import DeliveryOutcome
        from tests.chat_fakes import FakeWS

        s = await manager.create_session(user_email="u@x", surface=Surface.WEB)
        live = _attach_fake_live_with_fake_handle(manager, s.id, "u@x", FakeWS())
        real_handle = live.handle

        class _BrokenProbeHandle:
            stdin = real_handle.stdin

            def knows_question(self, request_id: str) -> bool:
                raise RuntimeError("probe exploded")

        live.handle = _BrokenProbeHandle()
        result = await manager.deliver_question_answer(
            s.id, "ques-1", answers={"Which environment?": "staging"}, sender_email="u@x"
        )
        assert result.outcome is DeliveryOutcome.ACCEPTED_LOCAL
        assert b"question_answer" in b"".join(real_handle._stdin_buf)

    asyncio.run(_run())


def test_a_native_handle_without_the_probe_keeps_todays_path(manager: ChatManager):
    """The native runner handle has no `knows_question`; the manager's own
    first-answer record refuses the duplicate instead of writing it."""

    async def _run():
        from app.chat.manager import DeliveryOutcome
        from tests.chat_fakes import FakeWS

        s = await manager.create_session(user_email="u@x", surface=Surface.WEB)
        live = _attach_fake_live_with_fake_handle(manager, s.id, "u@x", FakeWS())
        assert not hasattr(live.handle, "knows_question")
        _open_card(live, "question", "ques-1")
        first = await manager.deliver_question_answer(s.id, "ques-1", dismissed=True, sender_email="u@x")
        again = await manager.deliver_question_answer(s.id, "ques-1", dismissed=True, sender_email="u@x")
        assert first.outcome is DeliveryOutcome.ACCEPTED_LOCAL
        assert (again.outcome, again.reason) == (DeliveryOutcome.FAILED, "already_answered")

    asyncio.run(_run())


def test_a_card_answered_during_its_own_fan_out_is_accepted(manager: ChatManager):
    """Devin review round 3, first half: a card is answerable the instant the
    request frame reaches a sink, so the session's card registry must be
    written BEFORE the fan-out — otherwise the fastest possible answer (this
    sink's, sent from inside its own `send_json`) comes back
    `unknown_request` for a card that is genuinely open.

    Deterministic: the answer is issued from within the fan-out itself, which
    is the earliest instant any client could manage, not after a sleep.
    """

    async def _run():
        from app.chat.manager import DeliveryOutcome

        handle = FakeHandle()
        manager._provider.spawn = AsyncMock(return_value=handle)
        s = await manager.create_session(user_email="u@x", surface=Surface.WEB)

        outcomes: list = []

        class _AnswersImmediately(FakeWS):
            supports_approvals = True

            async def send_json(self, data: dict) -> None:
                await super().send_json(data)
                if data.get("type") == "approval_request":
                    outcomes.append(
                        await manager.deliver_approval_decision(s.id, data["request_id"], "allow", sender_email="u@x")
                    )

        ws = _AnswersImmediately()
        attach_task = asyncio.create_task(manager.attach(s.id, ws))
        await _wait_until(lambda: _ws_seated(manager, s.id, ws))
        handle.emit({"type": "approval_request", "request_id": "appr-1", "tool": "Bash", "command": "ls"})
        await _wait_until(lambda: bool(outcomes))

        assert outcomes[0].outcome is DeliveryOutcome.ACCEPTED_LOCAL, outcomes[0]
        assert outcomes[0].reason is None
        assert b"appr-1" in b"".join(handle._stdin_buf), "the decision never reached the runner"

        await manager.kill(s.id, reason="test_done")
        handle.emit_eof()
        await attach_task

    asyncio.run(_run())


def test_cancel_with_an_expected_turn_id_never_cancels_the_turn_that_replaced_it(manager: ChatManager):
    """Devin review round 5: checking `turn_id` in the CALLER and cancelling
    afterwards is not atomic — `cancel` awaits `_stdin_lock`, and a
    replacement turn installs its own id while holding that same lock. The
    check therefore has to happen inside the lock.

    The interleaving is staged, not waited for: the lock is held by a fake
    "replacement turn" that swaps `live.turn_id` before letting the cancel in,
    which is precisely the window the race needs.
    """

    async def _run():
        from app.chat.manager import CANCEL_DELIVERED, CANCEL_TURN_CHANGED
        from tests.chat_fakes import FakeWS

        s = await manager.create_session(user_email="u@x", surface=Surface.WEB)
        live = _attach_fake_live_with_fake_handle(manager, s.id, "u@x", FakeWS())
        live.turn_id = "turn-a"
        live.turns_undone.append("turn-a")  # delivered, its `done` not yet in

        # A replacement turn holds the stdin lock and installs its own id —
        # exactly what `_deliver_local_user_message` does — while the cancel
        # for turn-a is already on its way in.
        stdin_lock = _CountingLock()
        live._stdin_lock = stdin_lock
        await stdin_lock.acquire()
        cancel_task = asyncio.create_task(manager.cancel(s.id, expected_turn_id="turn-a"))
        assert await _wait_until(lambda: stdin_lock.attempts >= 2)
        assert not cancel_task.done()
        # turn-a answered (its `done` popped it) and turn-b was delivered.
        live.turns_undone.clear()
        live.turn_id = "turn-b"
        live.turns_undone.append("turn-b")
        live._stdin_lock.release()

        assert await cancel_task == CANCEL_TURN_CHANGED
        assert b"cancel" not in b"".join(live.handle._stdin_buf), "the replacement turn was cancelled"

        # And the ordinary case still cancels: the id that is running.
        assert await manager.cancel(s.id, expected_turn_id="turn-b") == CANCEL_DELIVERED
        assert b"cancel" in b"".join(live.handle._stdin_buf)

    asyncio.run(_run())


def test_cancel_without_an_expected_turn_id_is_unchanged(manager: ChatManager):
    """Every existing caller (the Stop button, the cancel route, teardown)
    passes no id and keeps cancelling whatever is running."""

    async def _run():
        from app.chat.manager import CANCEL_DELIVERED
        from tests.chat_fakes import FakeWS

        s = await manager.create_session(user_email="u@x", surface=Surface.WEB)
        live = _attach_fake_live_with_fake_handle(manager, s.id, "u@x", FakeWS())
        live.turn_id = "turn-a"

        assert await manager.cancel(s.id) == CANCEL_DELIVERED
        assert b"cancel" in b"".join(live.handle._stdin_buf)

    asyncio.run(_run())


def test_a_queued_turns_span_is_not_stolen_by_a_later_delivery(manager: ChatManager):
    async def _run():
        from tests.chat_fakes import FakeWS

        s = await manager.create_session(user_email="u@x", surface=Surface.WEB)
        live = _attach_fake_live_with_fake_handle(manager, s.id, "u@x", FakeWS())

        pump_task = asyncio.create_task(manager._pump_subprocess_to_ws(live))

        await manager._deliver_local_user_message(live, "first", turn_id="turn-b")
        live.turn_tool_calls = 3

        await manager._deliver_local_user_message(live, "[Agnes: continuing delivery]", turn_id="turn-c")

        assert live.turn_tool_calls == 3, "the queued delivery must not reset the executing turn's bookkeeping"
        assert "turn-c" in live.deferred_turn_opens
        assert list(live.turns_undone) == ["turn-b", "turn-c"]

        live.handle.emit({"type": "done"})
        await _wait_until(lambda: live.handle.pump_parked)

        assert live.turn_id == "turn-c"
        assert live.turn_tool_calls == 0
        assert "turn-c" not in live.deferred_turn_opens
        assert list(live.turns_undone) == ["turn-c"]

        live.handle.emit_eof()
        await pump_task

    asyncio.run(_run())


def test_a_running_only_cancel_leaves_an_idle_session_untouched(manager: ChatManager):
    async def _run():
        from app.chat.manager import CANCEL_DELIVERED, CANCEL_NOT_RUNNING
        from tests.chat_fakes import FakeWS

        s = await manager.create_session(user_email="u@x", surface=Surface.WEB)
        live = _attach_fake_live_with_fake_handle(manager, s.id, "u@x", FakeWS())
        live.turn_id = "turn-a"

        assert await manager.cancel(s.id, running_only=True) == CANCEL_NOT_RUNNING
        assert b"cancel" not in b"".join(live.handle._stdin_buf)
        assert not any(m.tool_calls for m in manager._repo.list_messages(s.id))

        live.turns_undone.append("turn-a")
        assert await manager.cancel(s.id, running_only=True) == CANCEL_DELIVERED
        assert b"cancel" in b"".join(live.handle._stdin_buf)

    asyncio.run(_run())


def test_an_answer_for_a_card_this_session_never_raised_is_refused(manager: ChatManager):
    """Devin review round 3, second half: ONE rule for both runtimes. The
    native gate lives in another process, so the manager uses its own registry
    of published-and-unresolved cards; an id that is not in it (never raised,
    or already resolved) is `failed`/`unknown_request` — the same typed
    refusal the engine path returns — instead of an `accepted_local` for a
    write the gate will drop."""

    async def _run():
        from app.chat.manager import DeliveryOutcome
        from tests.chat_fakes import FakeWS

        s = await manager.create_session(user_email="u@x", surface=Surface.WEB)
        live = _attach_fake_live_with_fake_handle(manager, s.id, "u@x", FakeWS())

        never = await manager.deliver_approval_decision(s.id, "appr-ghost", "allow", sender_email="u@x")
        assert never.outcome is DeliveryOutcome.FAILED
        assert never.reason == "unknown_request"

        never_q = await manager.deliver_question_answer(s.id, "ques-ghost", dismissed=True, sender_email="u@x")
        assert never_q.outcome is DeliveryOutcome.FAILED
        assert never_q.reason == "unknown_request"

        assert b"".join(live.handle._stdin_buf) == b"", "a refused answer must not reach the sandbox"

        # And once a card IS retired (its resolution was broadcast), answering
        # it again gets the same refusal rather than a hollow acceptance.
        _open_card(live, "approval", "appr-1")
        assert (
            await manager.deliver_approval_decision(s.id, "appr-1", "allow", sender_email="u@x")
        ).outcome is DeliveryOutcome.ACCEPTED_LOCAL
        live.pending_approvals.pop("appr-1")
        retired = await manager.deliver_approval_decision(s.id, "appr-1", "allow", sender_email="u@x")
        assert retired.outcome is DeliveryOutcome.FAILED
        assert retired.reason == "unknown_request"

    asyncio.run(_run())


def test_question_answer_delivery_reports_accepted_local(manager: ChatManager):
    async def _run():
        from app.chat.manager import DeliveryOutcome
        from tests.chat_fakes import FakeWS

        s = await manager.create_session(user_email="u@x", surface=Surface.WEB)
        live = _attach_fake_live_with_fake_handle(manager, s.id, "u@x", FakeWS())
        _open_card(live, "question", "ques-1")
        result = await manager.deliver_question_answer(
            s.id, "ques-1", answers={"Which environment?": "staging"}, sender_email="u@x"
        )
        assert result.outcome is DeliveryOutcome.ACCEPTED_LOCAL
        written = [json.loads(line) for line in b"".join(live.handle._stdin_buf).decode().splitlines() if line.strip()]
        assert written == [
            {"type": "question_answer", "request_id": "ques-1", "answers": {"Which environment?": "staging"}}
        ]

    asyncio.run(_run())


def test_a_failed_question_stdin_write_reports_failed_not_accepted(manager: ChatManager):
    """Same as the approval twin: a lost write must report `failed`, not a
    swallowed `None` the caller cannot tell from success (spec Decision 3)."""

    async def _run():
        from app.chat.manager import DeliveryOutcome
        from tests.chat_fakes import FakeWS

        s = await manager.create_session(user_email="u@x", surface=Surface.WEB)
        live = _attach_fake_live_with_fake_handle(manager, s.id, "u@x", FakeWS())

        class _DeadStdin:
            def write(self, b):
                raise BrokenPipeError("sandbox went away")

            async def drain(self):
                return None

        class _DeadHandle:
            stdin = _DeadStdin()

        live.handle = _DeadHandle()
        result = await manager.deliver_question_answer(
            s.id, "ques-1", answers={"Which environment?": "staging"}, sender_email="u@x"
        )
        assert result.outcome is DeliveryOutcome.FAILED
        assert result.delivered is False

    asyncio.run(_run())


def test_no_live_runner_and_no_owner_reports_no_destination_for_question(manager: ChatManager):
    async def _run():
        from app.chat.manager import DeliveryOutcome

        result = await manager.deliver_question_answer(
            "no-such-session", "ques-1", answers={"q": "a"}, sender_email="u@x"
        )
        assert result.outcome is DeliveryOutcome.NO_DESTINATION
        assert result.delivered is False

    asyncio.run(_run())


def test_unattended_resolution_still_works_when_delivery_reports(manager: ChatManager):
    """`_resolve_if_unattended` ignores the new return value — the API-origin
    fast deny must be unchanged. Asserts the helper's own new bool contract
    directly (review Minor 5), not just the frame it produces, which is
    already pinned by `test_agent_api_one_shot_denies_approval_immediately`."""

    async def _run():
        from app.chat import runner
        from app.chat.streaming_sink import StreamingSink

        s = await manager.create_session(user_email="u@x", surface=Surface.API)
        live = _attach_fake_live_with_fake_handle(manager, s.id, "u@x", StreamingSink(), surface=Surface.API.value)
        assert await manager._deliver_local_approval(live, "appr-1", runner.UNATTENDED) is True
        await _pump_one_approval_request(manager, live)
        assert _approval_decisions_written(live.handle) == [
            {"type": "approval_decision", "request_id": "appr-1", "decision": "unattended"},
            {"type": "approval_decision", "request_id": "appr-1", "decision": "unattended"},
        ]

    asyncio.run(_run())


@pytest.mark.parametrize(
    ("reason", "exported"),
    [("idle_ttl", True), ("user_archive", True), ("user_delete", False)],
)
def test_only_a_permanent_delete_tears_down_without_exporting_a_transcript(
    manager: ChatManager, monkeypatch, reason, exported
):
    calls: list[str] = []
    monkeypatch.setattr("app.chat.session_export.export_chat_session_jsonl", lambda chat_id: calls.append(chat_id))

    async def _run() -> str:
        s = await manager.create_session(user_email="u@x", surface=Surface.WEB)
        _attach_fake_live_with_fake_handle(manager, s.id, "u@x", FakeWS())
        await manager.kill(s.id, reason=reason)
        return s.id

    chat_id = asyncio.run(_run())

    assert calls == ([chat_id] if exported else [])


def test_message_length_refusal_preserves_history_and_reads_live_limit(manager, monkeypatch):
    from app import instance_config

    settings = {"chat": {"max_message_chars": 5}}
    monkeypatch.setattr(instance_config, "_instance_config", settings)
    for invalid_limit in (True, 1.5):
        settings["chat"]["max_message_chars"] = invalid_limit
        assert instance_config.chat_message_max_chars() == 100000
    settings["chat"]["max_message_chars"] = 5

    async def _run():
        handle = FakeHandle()
        manager._provider.spawn = AsyncMock(return_value=handle)
        session = await manager.create_session(user_email="u@x", surface=Surface.WEB)
        ws = FakeWS()
        await manager.attach(session.id, ws)
        with pytest.raises(RuntimeError, match="^message_too_long$"):
            await manager.send_user_message(session.id, "é" * 6)
        assert not manager._repo.list_messages(session.id)
        assert any(frame.get("kind") == "message_too_long" for frame in ws.sent)
        await manager.send_user_message(session.id, "é" * 5)
        settings["chat"]["max_message_chars"] = 6
        await manager.send_user_message(session.id, "é" * 6)
        contents = [message.content for message in manager._repo.list_messages(session.id) if message.role == "user"]
        assert contents == ["é" * 5, "é" * 6]
        await manager.kill(session.id, reason="test_done")
        handle.emit_eof()

    asyncio.run(_run())


def test_forwarded_message_and_agent_inputs_share_live_character_limit(manager, monkeypatch):
    from pydantic import ValidationError

    from app import instance_config
    from app.api.agent_runtime import AgentResponseRequest
    from app.api.agent_sessions import SendSessionMessageBody
    from app.chat.manager import produce_inbound_user_message

    settings = {"chat": {"max_message_chars": 5}}
    monkeypatch.setattr(instance_config, "_instance_config", settings)

    async def _run():
        session = await manager.create_session(user_email="u@x", surface=Surface.API)
        with pytest.raises(RuntimeError, match="^message_too_long$"):
            await produce_inbound_user_message(manager._repo, manager._config, session.id, "é" * 6)
        assert not manager._repo.list_messages(session.id)
        await produce_inbound_user_message(manager._repo, manager._config, session.id, "é" * 5)
        assert [message.content for message in manager._repo.list_messages(session.id)] == ["é" * 5]

    asyncio.run(_run())
    for model in (SendSessionMessageBody, AgentResponseRequest):
        assert model(input="é" * 5).input == "é" * 5
        with pytest.raises(ValidationError) as refused:
            model(input="é" * 6)
        assert refused.value.errors()[0]["type"] == "message_too_long"
    settings["chat"]["max_message_chars"] = 6
    for model in (SendSessionMessageBody, AgentResponseRequest):
        assert model(input="é" * 6).input == "é" * 6


@pytest.mark.parametrize("code", ["run_budget_exhausted", "budget_exhausted"])
def test_broker_budget_refusal_done_returns_session_to_idle(manager: ChatManager, code: str):
    async def run():
        session = await manager.create_session(user_email="u@x", surface=Surface.WEB)
        live = _attach_fake_live_with_fake_handle(manager, session.id, "u@x", FakeWS())
        await manager.send_user_message(session.id, "Work")
        assert live.turn_in_flight
        pump = asyncio.create_task(manager._pump_subprocess_to_ws(live))
        try:
            live.handle.emit({"type": "error", "kind": code, "message": "Budget exhausted"})
            live.handle.emit({"type": "done"})
            await _wait_until(lambda: live.last_published_status == ("idle", "error"))
            assert not live.turn_in_flight
            assert not live.turns_undone
            assert live.turn_error_kind == code
        finally:
            pump.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await pump

    asyncio.run(run())


def test_release_allocated_sandbox_does_not_respawn_a_running_session(tmp_path):
    async def run():
        mgr = _make_pause_manager(tmp_path)

        class DestroyObservingProvider(FakeProvider):
            async def destroy(self, *, sandbox_id):
                waiter = mgr._live[session.id].current_wait
                await super().destroy(sandbox_id=sandbox_id)
                assert await _wait_until(lambda: waiter.done() or len(self.spawned) > 1)

            async def verify_terminated(self, *, sandbox_id):
                return all(h.killed for h in self.spawned if h.sandbox_id == sandbox_id)

        provider = DestroyObservingProvider()
        mgr._provider = provider
        session = await mgr.create_session(user_email="release@example.test", surface=Surface.WEB)
        await mgr.attach(session.id, FakeWS())
        live = mgr._live[session.id]
        try:
            assert await mgr.release_allocated_sandbox(session.id) is True
            mgr._repo.archive_session(session.id)
            assert len(provider.spawned) == 1
            assert all(h.killed for h in provider.spawned)
            assert session.id not in mgr._live
            assert mgr._repo.get_session(session.id).sandbox_id is None
            assert live.current_wait.done()
        finally:
            for handle in provider.spawned:
                await handle.kill()
                handle.emit_eof()
            for task in [*live.tasks, live.inbound_task]:
                if task is not None:
                    task.cancel()

    asyncio.run(run())


@pytest.mark.parametrize("state", ["active", "paused", "unattached"])
def test_release_allocated_sandbox_preserves_refs_until_termination_is_verified(tmp_path, state):
    async def run():
        mgr = _make_pause_manager(tmp_path)

        class VerifyingProvider(FakeProvider):
            fail_destroy = True

            async def destroy(self, *, sandbox_id):
                if self.fail_destroy:
                    raise ConnectionError("sandbox service unavailable")
                await super().destroy(sandbox_id=sandbox_id)

            async def verify_terminated(self, *, sandbox_id):
                return sandbox_id in self.destroyed

        provider = VerifyingProvider()
        mgr._provider = provider
        session = await mgr.create_session(user_email="release@example.test", surface=Surface.WEB)
        mgr._repo.append_message(session_id=session.id, role="assistant", content="preserved")
        live = None
        if state == "unattached":
            mgr._repo.set_sandbox_ref(session.id, sandbox_id="parked-sandbox", runner_pid=123)
        else:
            await mgr.attach(session.id, FakeWS())
            live = mgr._live[session.id]
            if state == "paused":
                await mgr._pause_live(live)
        before = mgr._repo.get_session(session.id)
        try:
            assert await mgr.release_allocated_sandbox(session.id) is False
            refused = mgr._repo.get_session(session.id)
            assert refused.sandbox_id == before.sandbox_id
            assert refused.archived is False
            provider.fail_destroy = False
            assert await mgr.release_allocated_sandbox(session.id) is True
            assert mgr._repo.get_session(session.id).sandbox_id is None
            assert session.id not in mgr._live
            assert mgr._repo.list_messages(session.id)[0].content == "preserved"
            assert len(provider.spawned) == (0 if state == "unattached" else 1)
        finally:
            for handle in provider.spawned:
                await handle.kill()
                handle.emit_eof()
            if live is not None:
                for task in [*live.tasks, live.inbound_task]:
                    if task is not None:
                        task.cancel()

    asyncio.run(run())


def test_continue_attachment_delivery_frame_queues_its_own_tracked_turn(manager: ChatManager):
    async def _run():
        from tests.chat_fakes import FakeWS

        s = await manager.create_session(user_email="u@x", surface=Surface.WEB)
        live = _attach_fake_live_with_fake_handle(manager, s.id, "u@x", FakeWS())
        live.turn_id = "turn-a"
        live.turns_undone.append("turn-a")

        pump_task = asyncio.create_task(manager._pump_subprocess_to_ws(live))
        live.handle.emit({"type": "continue_attachment_delivery", "text": "[Agnes: continuing delivery]"})
        await _wait_until(lambda: live.handle.pump_parked)

        assert list(live.turns_undone)[0] == "turn-a", "the real queued turn must not be displaced"
        assert len(live.turns_undone) == 2, "the continuation gets its own tracked turn"
        assert b"[Agnes: continuing delivery]" in b"".join(live.handle._stdin_buf)

        live.handle.emit_eof()
        await pump_task

    asyncio.run(_run())


def test_continue_attachment_delivery_frame_is_not_broadcast_to_sinks(manager: ChatManager):
    async def _run():
        from tests.chat_fakes import FakeWS

        s = await manager.create_session(user_email="u@x", surface=Surface.WEB)
        ws = FakeWS()
        live = _attach_fake_live_with_fake_handle(manager, s.id, "u@x", ws)

        pump_task = asyncio.create_task(manager._pump_subprocess_to_ws(live))
        live.handle.emit({"type": "continue_attachment_delivery", "text": "[Agnes: continuing delivery]"})
        await _wait_until(lambda: live.handle.pump_parked)

        assert not [f for f in ws.sent if f.get("type") == "continue_attachment_delivery"]

        live.handle.emit_eof()
        await pump_task

    asyncio.run(_run())


def test_continue_attachment_delivery_frame_stops_at_the_sender_budget(tmp_path):
    from tests.chat_fakes import FakeWS

    conn = migrated_system_db()
    repo = ChatRepository(conn)
    workdir_mgr = _make_workdir_mgr(tmp_path, repo)
    provider = MagicMock()
    provider.spawn = AsyncMock()
    cfg = ChatConfig(
        enabled=True,
        concurrency_per_user=5,
        daily_anthropic_spend_usd=1.0,
        max_session_tokens=10**9,
        rate_messages_per_hour=10**6,
    )
    mgr = ChatManager(provider=provider, workdir_mgr=workdir_mgr, repo=repo, config=cfg)

    async def _run():
        s = await mgr.create_session(user_email="u@x", surface=Surface.WEB)
        repo.append_message(session_id=s.id, role="assistant", content="hi", tokens_in=0, tokens_out=100_000)
        live = _attach_fake_live_with_fake_handle(mgr, s.id, "u@x", FakeWS())
        live.turn_id = "turn-a"
        live.turns_undone.append("turn-a")

        pump_task = asyncio.create_task(mgr._pump_subprocess_to_ws(live))
        live.handle.emit({"type": "continue_attachment_delivery", "text": "[Agnes: continuing delivery]"})
        await _wait_until(lambda: live.handle.pump_parked)

        assert list(live.turns_undone) == ["turn-a"], "the refused continuation must not queue a turn"
        assert b"[Agnes: continuing delivery]" not in b"".join(live.handle._stdin_buf)

        live.handle.emit_eof()
        await pump_task

    asyncio.run(_run())


def test_engine_continuation_obeys_message_limit(manager: ChatManager, monkeypatch):
    from app import instance_config
    from tests.chat_fakes import FakeWS

    monkeypatch.setattr(instance_config, "_instance_config", {"chat": {"max_message_chars": 5}})

    async def _run():
        session = await manager.create_session(user_email="u@x", surface=Surface.WEB)
        live = _attach_fake_live_with_fake_handle(manager, session.id, "u@x", FakeWS())
        pump = asyncio.create_task(manager._pump_subprocess_to_ws(live))
        live.handle.emit({"type": "continue_attachment_delivery", "text": "123456"})
        await _wait_until(lambda: live.handle.pump_parked)
        assert not manager._repo.list_messages(session.id)
        assert b"123456" not in b"".join(live.handle._stdin_buf)
        live.handle.emit_eof()
        await pump

    asyncio.run(_run())


class _EngineShapedProvider(FakeProvider):
    """The kai-agent provider's capability shape: it owns its credentials,
    cannot verify termination (the engine owns the sandbox lifetime) and
    says so explicitly."""

    provides_own_credentials = True
    verifies_termination = False

    async def verify_terminated(self, *, sandbox_id):
        return None

    async def resume(self, *, sandbox_id, runner_pid, env):
        if self.fail_resume:
            raise RuntimeError(f"engine unreachable for {sandbox_id}")
        handle = FakeHandle()
        handle.sandbox_id = sandbox_id
        self.spawned.append(handle)
        return handle


def test_release_allocated_sandbox_releases_an_engine_sandbox_that_cannot_be_verified(tmp_path):
    """A permanent delete on a kai-agent instance must still succeed: the
    engine provider cannot verify that its sandbox is gone, so the release
    behaves as it did before verified termination existed — destroy, clear
    the ref, report released."""

    async def run():
        mgr = _make_pause_manager(tmp_path)
        provider = _EngineShapedProvider()
        mgr._provider = provider
        session = await mgr.create_session(user_email="release@example.test", surface=Surface.WEB)
        mgr._repo.set_sandbox_ref(session.id, sandbox_id=f"kai-engine:{session.id}", runner_pid=0)

        assert await mgr.release_allocated_sandbox(session.id) is True
        assert mgr._repo.get_session(session.id).sandbox_id is None
        assert f"kai-engine:{session.id}" in provider.destroyed

    asyncio.run(run())


def test_resume_from_row_on_an_engine_provider_does_not_resolve_a_native_persona(tmp_path, monkeypatch):
    """The engine renders its own persona from the workspace tarball; the
    native persona/override resolution on resume is docker-only."""

    async def run():
        mgr = _make_pause_manager(tmp_path)
        mgr._provider = _EngineShapedProvider()

        def _never(*args, **kwargs):
            raise AssertionError("native persona resolution must not run for an engine provider")

        monkeypatch.setattr(mgr, "_resolve_native_persona", _never)
        session = await mgr.create_session(user_email="persona@example.test", surface=Surface.WEB)
        mgr._repo.set_sandbox_ref(session.id, sandbox_id=f"kai-engine:{session.id}", runner_pid=0)

        live = await mgr._resume_from_row(mgr._repo.get_session(session.id))
        assert live is not None
        await mgr.kill(session.id, reason="test_done")

    asyncio.run(run())


def test_resume_from_row_on_an_engine_provider_prepares_the_co_session_dir_only_after_resume(tmp_path, monkeypatch):
    """main's order for the engine provider: the ephemeral co-session dir is
    rebuilt fresh AFTER a successful resume, and a failed resume prepares
    nothing. The reuse-before-resume refresh is a docker-only behaviour."""

    async def run():
        mgr = _make_pause_manager(tmp_path)
        provider = _EngineShapedProvider()
        mgr._provider = provider
        monkeypatch.setattr(
            "src.grant_intersection.compute_grant_intersection",
            lambda emails, conn=None: {"marketplace_plugin": frozenset()},
        )
        s = await mgr.create_session(user_email="owner@x", surface=Surface.WEB)
        mgr._repo._conn.execute("UPDATE chat_sessions SET is_co_session = TRUE WHERE id = ?", [s.id])
        mgr._repo.add_session_participant(session_id=s.id, user_email="owner@x", user_id="u1", role="owner")
        mgr._repo.add_session_participant(session_id=s.id, user_email="peer@x", user_id="u2", role="collaborator")
        mgr._repo.set_sandbox_ref(s.id, sandbox_id=f"kai-engine:{s.id}", runner_pid=0)
        prepared: list[dict] = []
        real_prepare = mgr._workdir_mgr.prepare_ephemeral_session_dir

        def prepare(chat_id, emails, inter, **kwargs):
            prepared.append(dict(kwargs))
            return real_prepare(chat_id, emails, inter)

        monkeypatch.setattr(mgr._workdir_mgr, "prepare_ephemeral_session_dir", prepare)

        provider.fail_resume = True
        assert await mgr._resume_from_row(mgr._repo.get_session(s.id)) is None
        assert prepared == []

        provider.fail_resume = False
        mgr._repo.set_sandbox_ref(s.id, sandbox_id=f"kai-engine:{s.id}", runner_pid=0)
        live = await mgr._resume_from_row(mgr._repo.get_session(s.id))
        assert live is not None
        assert prepared == [{}]
        await mgr.kill(s.id, reason="test_done")

    asyncio.run(run())


def test_release_allocated_sandbox_releases_an_engine_sandbox_even_when_its_close_fails(tmp_path):
    """main's contract for the engine provider: a permanent delete must not
    be blocked by an engine that is unreachable. The destroy is attempted,
    its failure logged, the ref cleared and the release reported — the
    engine owns that sandbox's lifetime (its own TTL), nothing dangles on
    the Agnes side."""

    async def run():
        mgr = _make_pause_manager(tmp_path)

        class FailingEngineProvider(_EngineShapedProvider):
            async def destroy(self, *, sandbox_id):
                raise ConnectionError("engine unreachable")

        mgr._provider = FailingEngineProvider()
        session = await mgr.create_session(user_email="release@example.test", surface=Surface.WEB)
        mgr._repo.set_sandbox_ref(session.id, sandbox_id=f"kai-engine:{session.id}", runner_pid=0)

        assert await mgr.release_allocated_sandbox(session.id) is True
        assert mgr._repo.get_session(session.id).sandbox_id is None

    asyncio.run(run())


def test_resume_from_row_hands_an_engine_conversation_over_to_the_native_runtime(tmp_path, monkeypatch):
    """A session whose ref names the OTHER runtime is never resumed through
    the current provider (it cannot speak that ref). The handoff harvests
    what the old engine sandbox still exposes, spawns fresh on the current
    runtime, restores the harvested outputs into the new workspace and
    records the new ref — same chat id, history intact."""

    async def run():
        mgr = _make_pause_manager(tmp_path)
        provider = mgr._provider
        session = await mgr.create_session(user_email="handoff@example.test", surface=Surface.WEB)
        mgr._repo.append_message(session_id=session.id, role="assistant", content="answered on the engine")
        mgr._repo.set_sandbox_ref(session.id, sandbox_id=f"kai-engine:{session.id}", runner_pid=0)
        provider.resume = AsyncMock(side_effect=AssertionError("a foreign ref must not be resumed"))
        harvested: list[str] = []

        async def fake_harvest(sess):
            harvested.append(sess.id)
            return 2

        monkeypatch.setattr(mgr, "_harvest_from_engine_before_handoff", fake_harvest)
        restored: list[tuple[str, Path]] = []
        monkeypatch.setattr(
            mgr, "_restore_harvested_outputs", lambda sess, session_dir: restored.append((sess.id, session_dir)) or True
        )

        live = await mgr._resume_from_row(mgr._repo.get_session(session.id))
        assert live is not None
        assert harvested == [session.id]
        assert restored and restored[0][0] == session.id and restored[0][1] == live.session_dir
        assert len(provider.spawned) == 1
        assert mgr._repo.get_session(session.id).sandbox_id == provider.spawned[0].sandbox_id
        assert mgr._repo.list_messages(session.id)[0].content == "answered on the engine"
        await mgr.kill(session.id, reason="test_done")

    asyncio.run(run())


def test_engine_handoff_requires_verified_local_files_and_preserves_original_ref(tmp_path, monkeypatch):
    async def run():
        from app.chat.manager import SessionAwaitingImport

        monkeypatch.setenv("DATA_DIR", str(tmp_path / "data"))
        mgr = _make_pause_manager(tmp_path)
        session = await mgr.create_session(user_email="handoff@example.test", surface=Surface.WEB)
        ref = f"kai-engine:{session.id}"
        mgr._repo.set_sandbox_ref(session.id, sandbox_id=ref, runner_pid=0)
        with pytest.raises(SessionAwaitingImport) as caught:
            await mgr._resume_from_row(mgr._repo.get_session(session.id))
        assert caught.value.code == "session_awaiting_import"
        assert "verified workspace export" in str(caught.value.__cause__)
        assert mgr._repo.get_session(session.id).sandbox_id == ref
        assert not mgr._provider.spawned

    asyncio.run(run())


def test_restore_context_is_accompanied_by_the_full_transcript_when_it_truncates(tmp_path):
    """The system-prompt excerpt stays bounded; a conversation longer than
    the excerpt also gets its complete transcript staged as a file the agent
    can read, so a handoff never silently drops the older turns."""

    async def run():
        from app.chat.sandbox_staging import SANDBOX_CONTEXT_HISTORY, SANDBOX_CONTEXT_RESTORE

        mgr = _make_pause_manager(tmp_path)
        session = await mgr.create_session(user_email="long@example.test", surface=Surface.WEB)
        for i in range(12):
            mgr._repo.append_message(session_id=session.id, role="user", content=f"q{i} " + "x" * 3000)
            mgr._repo.append_message(session_id=session.id, role="assistant", content=f"a{i} " + "y" * 3000)
        staged: dict[str, str] = {}

        async def stage(path, data):
            staged[path] = data if isinstance(data, str) else data.decode()

        monkeypatch_stager = lambda handle: stage
        mgr._file_stager = monkeypatch_stager
        await mgr._stage_boot_files(FakeHandle(), mgr._repo.get_session(session.id))

        assert SANDBOX_CONTEXT_RESTORE in staged and SANDBOX_CONTEXT_HISTORY in staged
        assert SANDBOX_CONTEXT_HISTORY in staged[SANDBOX_CONTEXT_RESTORE]
        assert "q0 " in staged[SANDBOX_CONTEXT_HISTORY] and "q0 " not in staged[SANDBOX_CONTEXT_RESTORE]
        excerpt, full = mgr._build_restore_bundle(mgr._repo.get_session(session.id), history_file=False)
        assert full == staged[SANDBOX_CONTEXT_HISTORY]
        assert "q0 " not in excerpt and "q11 " in excerpt
        assert SANDBOX_CONTEXT_HISTORY not in excerpt
        assert ".agnes/history.md" not in excerpt

    asyncio.run(run())


def test_handoff_to_the_engine_releases_the_docker_sandbox_and_queues_the_history_seed(tmp_path, monkeypatch):
    """The other direction: an instance moved to the kai-agent engine finds a
    conversation whose ref names a docker container. The container is
    released best-effort, and the persisted transcript is queued as the
    engine's first-turn history seed (consumed once) — the engine has no
    transcript of its own for this chat yet."""

    async def run():
        monkeypatch.setenv("DATA_DIR", str(tmp_path / "data"))
        mgr = _make_pause_manager(tmp_path)
        mgr._provider = _EngineShapedProvider()
        session = mgr._repo.create_session(user_email="back@example.test", surface=Surface.WEB)
        mgr._repo.append_message(session_id=session.id, role="user", content="what did we conclude?")
        mgr._repo.append_message(session_id=session.id, role="assistant", content="Region A leads with 350.")
        mgr._repo.set_sandbox_ref(session.id, sandbox_id=f"agnes-chatsbx-{session.id[:8]}-deadbeef", runner_pid=0)
        released: list[str] = []

        async def fake_release(sess):
            released.append(sess.sandbox_id)

        monkeypatch.setattr(mgr, "_release_foreign_docker_sandbox", fake_release)

        live = await mgr._resume_from_row(mgr._repo.get_session(session.id))
        assert live is not None
        assert released == [f"agnes-chatsbx-{session.id[:8]}-deadbeef"]
        seed = mgr.engine_history_seed(session.id)
        assert seed and "Region A leads with 350." in seed
        assert mgr.engine_history_seed(session.id) == seed
        await mgr.kill(session.id, reason="test_done")

    asyncio.run(run())


def test_a_channel_seat_moved_to_the_engine_releases_its_docker_sandbox_before_respawning(tmp_path, monkeypatch):
    async def run():
        import dataclasses

        monkeypatch.setenv("DATA_DIR", str(tmp_path / "data"))
        mgr = _make_pause_manager(tmp_path)
        mgr._provider = _EngineShapedProvider()
        session = mgr._repo.create_session(user_email="seat@example.test", surface=Surface.WEB)
        mgr._repo.set_sandbox_ref(session.id, sandbox_id=f"agnes-chatsbx-{session.id[:8]}-cafef00d", runner_pid=0)
        released: list[str] = []
        destroyed: list[str] = []

        async def fake_release(sess):
            released.append(sess.sandbox_id)

        async def fake_destroy(sess):
            destroyed.append(sess.sandbox_id)

        monkeypatch.setattr(mgr, "_release_foreign_docker_sandbox", fake_release)
        monkeypatch.setattr(mgr, "_destroy_old_sandbox", fake_destroy)
        monkeypatch.setattr(
            mgr,
            "_prepare_channel_session_dir",
            lambda sess: mgr._workdir_mgr.prepare_session_dir(sess.user_email, sess.id),
        )
        row = dataclasses.replace(mgr._repo.get_session(session.id), channel_thread_id="thread-1")

        live = await mgr._resume_from_row(row)
        assert live is not None
        assert released == [f"agnes-chatsbx-{session.id[:8]}-cafef00d"]
        assert destroyed == []
        await mgr.kill(session.id, reason="test_done")

    asyncio.run(run())


def test_harvested_outputs_are_restored_only_on_the_first_spawn_after_a_handoff(tmp_path, monkeypatch):
    """A plain docker spawn never writes into the sandbox-owned session dir
    from the host; only the spawn that follows an engine→docker handoff
    does, once."""

    async def run():
        monkeypatch.setenv("DATA_DIR", str(tmp_path / "data"))
        mgr = _make_pause_manager(tmp_path)
        restored: list[str] = []
        monkeypatch.setattr(
            mgr, "_restore_harvested_outputs", lambda sess, session_dir: restored.append(sess.id) or True
        )
        plain = mgr._repo.create_session(user_email="plain@example.test", surface=Surface.WEB)
        await mgr.attach(plain.id, FakeWS())
        assert restored == []
        await mgr.kill(plain.id, reason="test_done")

        moved = mgr._repo.create_session(user_email="moved@example.test", surface=Surface.WEB)
        from app.chat.runtime_workspace import revision, save_workspace

        save_workspace(moved.id, {}, revision=revision(mgr._repo, moved))
        mgr._repo.set_sandbox_ref(moved.id, sandbox_id=f"kai-engine:{moved.id}", runner_pid=0)
        live = await mgr._resume_from_row(mgr._repo.get_session(moved.id))
        assert live is not None
        assert restored == [moved.id]
        await mgr.kill(moved.id, reason="test_done")

    asyncio.run(run())


def test_engine_history_seed_is_derived_from_durable_state_not_from_the_handoff(tmp_path, monkeypatch):
    """A docker-born conversation whose docker ref was already reaped (NULL
    ref) never passes through the handoff, yet the engine still has no
    transcript for it. The seed therefore follows durable facts — a
    non-uuid id, persisted messages, no engine answer yet — and stops once
    the manager has persisted the engine's first assistant turn."""

    async def run():
        monkeypatch.setenv("DATA_DIR", str(tmp_path / "data"))
        from app.chat import runtime_handoff

        mgr = _make_pause_manager(tmp_path)
        mgr._provider = _EngineShapedProvider()
        session = mgr._repo.create_session(user_email="reaped@example.test", surface=Surface.WEB)
        assert session.id.startswith("chat_")
        mgr._repo.append_message(session_id=session.id, role="user", content="q " + "x" * 5000)
        mgr._repo.append_message(session_id=session.id, role="assistant", content="Region A leads with 350.")
        assert mgr._repo.get_session(session.id).sandbox_id is None

        seed = mgr.engine_history_seed(session.id)
        assert seed and "Region A leads with 350." in seed
        assert "/tmp/agnes-history.md" not in seed

        runtime_handoff.mark(session.id, runtime_handoff.MARK_ENGINE_SEEDED)
        assert mgr.engine_history_seed(session.id) is None

        engine_born = mgr._repo.create_session(
            user_email="reaped@example.test", surface=Surface.WEB, session_id="0b8a1c9e-7d2f-4e5a-9c3b-1f2e3d4c5b6a"
        )
        mgr._repo.append_message(session_id=engine_born.id, role="assistant", content="engine's own")
        assert mgr.engine_history_seed(engine_born.id) is None
        runtime_handoff.note_native_runtime_entry(engine_born.id)
        assert "engine's own" in mgr.engine_history_seed(engine_born.id)
        mgr._note_engine_answer(engine_born.id)
        assert mgr.engine_history_seed(engine_born.id) is None
        runtime_handoff.note_native_runtime_entry(engine_born.id)
        assert "engine's own" in mgr.engine_history_seed(engine_born.id)

    asyncio.run(run())


def test_persisting_the_engines_first_answer_marks_the_seed_consumed(tmp_path, monkeypatch):
    async def run():
        monkeypatch.setenv("DATA_DIR", str(tmp_path / "data"))
        from app.chat import runtime_handoff

        mgr = _make_pause_manager(tmp_path)
        mgr._provider = _EngineShapedProvider()
        session = mgr._repo.create_session(user_email="first@example.test", surface=Surface.WEB)
        mgr._repo.append_message(session_id=session.id, role="user", content="hello")
        assert mgr.engine_history_seed(session.id)
        mgr._note_engine_answer(session.id)
        assert runtime_handoff.marked(session.id, runtime_handoff.MARK_ENGINE_SEEDED)
        assert mgr.engine_history_seed(session.id) is None

    asyncio.run(run())


def test_outputs_restore_is_decided_from_durable_state(tmp_path, monkeypatch):
    """An engine-born conversation (uuid id) whose engine ref was reaped
    before the switch still gets its harvested outputs restored on its
    first docker spawn — once — because the decision reads the id shape and
    a durable marker, not a per-process set."""

    async def run():
        monkeypatch.setenv("DATA_DIR", str(tmp_path / "data"))
        mgr = _make_pause_manager(tmp_path)
        restored: list[str] = []
        monkeypatch.setattr(
            mgr, "_restore_harvested_outputs", lambda sess, session_dir: restored.append(sess.id) or True
        )
        engine_born = mgr._repo.create_session(
            user_email="born@example.test", surface=Surface.WEB, session_id="1b8a1c9e-7d2f-4e5a-9c3b-1f2e3d4c5b6b"
        )
        await mgr.attach(engine_born.id, FakeWS())
        assert restored == [engine_born.id]
        await mgr.kill(engine_born.id, reason="first")
        await mgr.attach(engine_born.id, FakeWS())
        assert restored == [engine_born.id]
        await mgr.kill(engine_born.id, reason="second")

    asyncio.run(run())


def test_restore_excerpt_stops_at_the_first_overflow_instead_of_skipping_a_middle_turn(tmp_path):
    """The excerpt is the newest contiguous tail: once a turn does not fit,
    nothing older is added either, so an answer never appears without the
    question it answered. The complete transcript still carries everything."""

    async def run():
        mgr = _make_pause_manager(tmp_path)
        session = await mgr.create_session(user_email="tail@example.test", surface=Surface.WEB)
        mgr._repo.append_message(session_id=session.id, role="user", content="OLD-QUESTION short")
        for i in range(2100):
            mgr._repo.append_message(session_id=session.id, role="assistant", content=f"MIDDLE-{i} " + "m" * 1200)
        mgr._repo.append_message(session_id=session.id, role="user", content="NEW-QUESTION short")
        mgr._repo.append_message(
            session_id=session.id,
            role="assistant",
            content="",
            parts=[{"type": "tool", "result": "retained tool result"}],
        )
        excerpt, full = mgr._build_restore_bundle(mgr._repo.get_session(session.id))
        assert excerpt and "NEW-QUESTION" in excerpt
        assert "OLD-QUESTION" not in excerpt
        assert full and "OLD-QUESTION" in full and "NEW-QUESTION" in full
        assert "retained tool result" in full
        assert len(full) > 2 * 1024 * 1024

    asyncio.run(run())


def test_a_durably_finalized_engine_answer_also_marks_the_seed_consumed(tmp_path, monkeypatch):
    async def run():
        from app.chat import runtime_handoff
        from app.chat.durable_turns import FINALIZE_APPLIED

        monkeypatch.setenv("DATA_DIR", str(tmp_path / "data"))
        mgr = _make_pause_manager(tmp_path)
        mgr._provider = _EngineShapedProvider()
        session = mgr._repo.create_session(user_email="durable@example.test", surface=Surface.WEB)
        live = LiveSession(
            chat_id=session.id,
            user_email=session.user_email,
            state=SessionState.ACTIVE,
            handle=FakeHandle(),
            started_at=datetime.now(UTC),
            last_activity=datetime.now(UTC),
        )
        monkeypatch.setattr(mgr._durable, "tracks", lambda live, turn_id: True)
        monkeypatch.setattr(mgr._durable, "finalize", AsyncMock(return_value=SimpleNamespace(status=FINALIZE_APPLIED)))

        assert await mgr._append_assistant(live, content="answered", turn_id="turn-1") is True
        assert runtime_handoff.marked(session.id, runtime_handoff.MARK_ENGINE_SEEDED)

    asyncio.run(run())


def test_a_failed_outputs_restore_is_retried_on_the_next_spawn(tmp_path, monkeypatch):
    async def run():
        monkeypatch.setenv("DATA_DIR", str(tmp_path / "data"))
        mgr = _make_pause_manager(tmp_path)
        outcomes = iter([False, True, True])
        attempts: list[str] = []

        def restore(sess, session_dir):
            attempts.append(sess.id)
            return next(outcomes)

        monkeypatch.setattr(mgr, "_restore_harvested_outputs", restore)
        engine_born = mgr._repo.create_session(
            user_email="retry@example.test", surface=Surface.WEB, session_id="2b8a1c9e-7d2f-4e5a-9c3b-1f2e3d4c5b6c"
        )
        for reason in ("first", "second", "third"):
            await mgr.attach(engine_born.id, FakeWS())
            await mgr.kill(engine_born.id, reason=reason)
        assert attempts == [engine_born.id, engine_born.id]

    asyncio.run(run())


def test_repeated_handoff_restores_new_files_without_contacting_kai(tmp_path, monkeypatch):
    async def run():
        from app.chat import runtime_handoff
        from app.chat.runtime_workspace import revision, save_workspace

        monkeypatch.setenv("DATA_DIR", str(tmp_path / "data"))
        mgr = _make_pause_manager(tmp_path)
        session = mgr._repo.create_session(user_email="repeat@example.test", surface=Surface.WEB)
        for index in (1, 2):
            if index == 2:
                runtime_handoff.note_engine_runtime_entry(session.id)
                runtime_handoff.note_engine_answer(session.id)
            mgr._repo.append_message(session_id=session.id, role="assistant", content=f"engine round {index}")
            current = mgr._repo.get_session(session.id)
            save_workspace(session.id, {"work/result.csv": str(index).encode()}, revision=revision(mgr._repo, current))
            mgr._repo.set_sandbox_ref(session.id, sandbox_id=f"kai-engine:{session.id}", runner_pid=0)
            live = await mgr._resume_from_row(mgr._repo.get_session(session.id))
            assert (live.session_dir / "work/result.csv").read_text() == str(index)
            assert f"engine round {index}" in mgr._build_restore_context(current)
            assert runtime_handoff.runtime_state(session.id)["runtime"] == "docker"
            await mgr.kill(session.id, reason="test_done")

    asyncio.run(run())


def test_shared_workspace_survives_fresh_preparation_across_runtimes(tmp_path, monkeypatch):
    from app.chat import runtime_handoff

    monkeypatch.setenv("DATA_DIR", str(tmp_path / "data"))
    mgr = _make_pause_manager(tmp_path)
    from dataclasses import replace

    session = replace(mgr._repo.create_session(user_email="co@example.test", surface=Surface.WEB), is_co_session=True)
    root = mgr._prepare_co_session_dir(session, [session.user_email], {})
    (root / "work/result.csv").write_text("preserved")
    runtime_handoff.note_native_runtime_entry(session.id)
    mgr._provider.provides_own_credentials = True
    assert mgr._prepare_co_session_dir(session, [session.user_email], {}) == root
    assert (root / "work/result.csv").read_text() == "preserved"


def test_channel_workspace_refresh_preserves_data_without_following_instruction_link(tmp_path):
    mgr = _make_pause_manager(tmp_path)
    workdirs = mgr._workdir_mgr
    root = workdirs.prepare_channel_session_dir("chat_channeltest", "initial")
    (root / "work/result.csv").write_bytes(b"42")
    outside = tmp_path / "private.txt"
    outside.write_text("untouched")
    (root / "CLAUDE.md").unlink()
    (root / "CLAUDE.md").symlink_to(outside)
    workdirs.prepare_channel_session_dir("chat_channeltest", "updated", reuse=True)
    assert outside.read_text() == "untouched"
    assert (root / "CLAUDE.md").read_text() == "updated"
    assert (root / "work/result.csv").read_bytes() == b"42"


def test_failed_history_upload_stops_native_spawn(tmp_path):
    async def run():
        from app.chat.manager import SessionRuntimeUnavailable

        mgr = _make_pause_manager(tmp_path)
        session = await mgr.create_session(user_email="history@example.test", surface=Surface.WEB)
        mgr._repo.append_message(session_id=session.id, role="assistant", content="retain this")
        mgr._provider.stage_file = AsyncMock(side_effect=OSError("disk unavailable"))
        with pytest.raises(SessionRuntimeUnavailable, match="history could not be restored"):
            await mgr._spawn_live(session)
        assert mgr._repo.list_messages(session.id)[0].content == "retain this"
        assert session.id not in mgr._live

    asyncio.run(run())


def test_queued_first_message_can_resume_a_prepared_kai_chat_without_network(tmp_path, monkeypatch):
    async def run():
        import io
        import tarfile

        from app.chat import kai_engine_files
        from app.chat.runtime_workspace import import_workspace_archive

        monkeypatch.setenv("DATA_DIR", str(tmp_path / "data"))
        mgr = _make_pause_manager(tmp_path)
        session = mgr._repo.create_session(user_email="queued@example.test", surface=Surface.WEB)
        mgr._repo.append_message(session_id=session.id, role="assistant", content="old answer")
        archive = tmp_path / "source.tar"
        with tarfile.open(archive, "w") as tar:
            entry = tarfile.TarInfo("work/result.csv")
            entry.size = 2
            tar.addfile(entry, io.BytesIO(b"42"))
        import_workspace_archive(session, mgr._repo, archive)
        mgr._repo.set_sandbox_ref(session.id, sandbox_id=f"kai-engine:{session.id}", runner_pid=0)
        mgr._repo.append_message(session_id=session.id, role="user", content="queued follow-up")
        listing = AsyncMock(side_effect=AssertionError("native mode contacted Kai"))
        download = AsyncMock(side_effect=AssertionError("native mode contacted Kai"))
        monkeypatch.setattr(kai_engine_files, "fetch_engine_dir", listing)
        monkeypatch.setattr(kai_engine_files, "fetch_engine_file_bytes", download)
        live = await mgr._resume_from_row(mgr._repo.get_session(session.id))
        assert (live.session_dir / "work/result.csv").read_bytes() == b"42"
        assert [m.content for m in mgr._repo.list_messages(session.id)] == ["old answer", "queued follow-up"]
        listing.assert_not_called()
        download.assert_not_called()
        await mgr.kill(session.id, reason="test_done")

    asyncio.run(run())


@pytest.mark.parametrize("mode", ["fresh", "resumed", "claude", "api", "unknown", "refused", "stale_ref", "busy"])
def test_actual_runner_ready_confirms_protocol_and_prepares_only_fresh_idle_copilot(manager, monkeypatch, mode):
    import app.chat.manager as manager_mod

    policy = {"model": "claude-sonnet-5-5", "reasoning_effort": "low", "copilot_context": "live-scope"}
    monkeypatch.setattr(manager_mod, "ticket_repo", lambda: _FakeTicketRepo())
    monkeypatch.setattr(manager_mod, "copilot_runner_policy", lambda *args, **kwargs: policy)
    manager._config = dataclasses.replace(manager._config, harness="claude-code" if mode == "claude" else "copilot")

    async def run():
        handle = FakeHandle()
        manager._provider.spawn = AsyncMock(return_value=handle)
        session = await manager.create_session(user_email="u@x", surface=Surface.API if mode == "api" else Surface.WEB)
        ws = FakeWS()
        attach = asyncio.create_task(manager.attach(session.id, ws))
        try:
            await asyncio.wait_for(attach, timeout=15)
            assert _ws_seated(manager, session.id, ws)
            live = manager._live[session.id]
            assert manager._repo.get_session(session.id).relay_protocol_version is None
            if mode == "resumed":
                live.copilot_preparation_allowed = False
            if mode == "busy":
                live.turns_undone.append("accepted-question")
            if mode == "refused":
                monkeypatch.setattr(manager._repo, "confirm_runner_protocol", lambda *args, **kwargs: False)
            if mode == "stale_ref":
                manager._repo.set_sandbox_ref(session.id, sandbox_id=handle.sandbox_id, runner_pid=handle.pid + 1)
            unconfirmed = mode in ("unknown", "refused", "stale_ref")
            ready = {"type": "runner_ready"}
            if mode != "unknown":
                ready.update(
                    relay_protocol_version=RELAY_PROTOCOL_VERSION,
                    harness="claude-code" if mode == "claude" else "copilot",
                )
            handle.emit(ready)
            assert await _wait_until(lambda: handle.pump_parked)
            assert manager._repo.get_session(session.id).relay_protocol_version == (
                None if unconfirmed else RELAY_PROTOCOL_VERSION
            )
            frames = [json.loads(value) for value in handle._stdin_buf]
            assert frames[0]["type"] == "ticket_push"
            assert [frame for frame in frames if frame["type"] == "copilot_prepare"] == (
                [{"type": "copilot_prepare", **policy}] if mode == "fresh" else []
            )
            visible_ready = [frame for frame in ws.sent if frame["type"] == "runner_ready"]
            assert len(visible_ready) == (not unconfirmed)
            if visible_ready:
                assert set(visible_ready[0]) <= {"type", "seq", "id"}
            await manager._push_ticket_frame(live)
            handle.emit(ready)
            assert await _wait_until(lambda: handle.pump_parked)
            assert sum(json.loads(value)["type"] == "copilot_prepare" for value in handle._stdin_buf) == (
                mode == "fresh"
            )
        finally:
            await manager.kill(session.id, reason="test_done")
            attach.cancel()
            await asyncio.gather(attach, return_exceptions=True)

    asyncio.run(run())


def test_stale_runner_ready_cannot_attest_replacement_with_same_container_and_pid(manager, monkeypatch):
    import app.chat.manager as manager_mod

    monkeypatch.setattr(manager_mod, "ticket_repo", lambda: _FakeTicketRepo())

    async def run():
        old = FakeHandle()
        manager._provider.spawn = AsyncMock(return_value=old)
        session = await manager.create_session(user_email="u@x", surface=Surface.WEB)
        attach = asyncio.create_task(manager.attach(session.id, FakeWS()))
        try:
            assert await _wait_until(lambda: session.id in manager._live and old.pump_parked)
            live = manager._live[session.id]
            replacement = FakeHandle()
            assert (old.sandbox_id, old.pid) == (replacement.sandbox_id, replacement.pid)
            await manager._install_runner(live, replacement, fresh_runner=True)
            old.emit({"type": "runner_ready", "relay_protocol_version": RELAY_PROTOCOL_VERSION, "harness": "copilot"})
            await live.current_pump
            assert manager._repo.get_session(session.id).relay_protocol_version is None
            replacement.emit(
                {"type": "runner_ready", "relay_protocol_version": RELAY_PROTOCOL_VERSION, "harness": "claude-code"}
            )
            replacement.emit_eof()
            await manager._pump_frames(live)
            assert manager._repo.get_session(session.id).relay_protocol_version == RELAY_PROTOCOL_VERSION
        finally:
            await manager.kill(session.id, reason="test_done")
            attach.cancel()
            await asyncio.gather(attach, return_exceptions=True)

    asyncio.run(run())


@pytest.mark.parametrize("operation", ["confirm", "fresh_ref"])
def test_runner_protocol_database_wait_does_not_block_other_gateway_work(manager, monkeypatch, operation):
    import threading

    entered = threading.Event()
    release = threading.Event()
    progress_before_release = []

    async def run():
        session = await manager.create_session(user_email="u@x", surface=Surface.WEB)
        handle = FakeHandle()
        manager._repo.set_sandbox_ref(session.id, sandbox_id=handle.sandbox_id, runner_pid=handle.pid)
        live = LiveSession(
            session.id, session.user_email, SessionState.ACTIVE, handle, datetime.now(UTC), datetime.now(UTC)
        )
        name = "confirm_runner_protocol" if operation == "confirm" else "compare_and_set_runner_ref"
        original = getattr(manager._repo, name)

        def gated(*args, **kwargs):
            entered.set()
            progress_before_release.append(release.wait(timeout=2))
            return original(*args, **kwargs)

        monkeypatch.setattr(manager._repo, name, gated)

        replacement = FakeHandle()

        async def independent_work():
            assert await asyncio.to_thread(entered.wait, 2)
            try:
                assert live.handle is handle
                assert live.runner_generation == 0
            finally:
                release.set()

        work = (
            manager._confirm_runner_ready(
                live,
                handle,
                live.runner_generation,
                {"type": "runner_ready", "relay_protocol_version": RELAY_PROTOCOL_VERSION, "harness": "claude-code"},
            )
            if operation == "confirm"
            else manager._install_runner(live, replacement, fresh_runner=True)
        )
        try:
            await asyncio.gather(work, independent_work())
            assert progress_before_release == [True]
        finally:
            release.set()

    asyncio.run(run())


@pytest.mark.parametrize("failure", ["database", "cancel", "cancel_outlives", "late_cancel", "lock_cancel"])
def test_fresh_install_owns_unseated_handle_until_write_settles(manager, monkeypatch, failure):
    import threading

    entered = threading.Event()
    release = threading.Event()
    is_cancel = failure != "database"
    if failure == "cancel_outlives":
        manager._provider.sandbox_outlives_handle = True
        manager._provider.destroy = AsyncMock()

    async def run():
        session = await manager.create_session(user_email="u@x", surface=Surface.WEB)
        old, candidate = FakeHandle(), FakeHandle()
        old.sandbox_id, candidate.sandbox_id = "old", "candidate"
        if failure == "lock_cancel":
            old.sandbox_id = candidate.sandbox_id
            old.container_id, candidate.container_id = "a" * 64, "b" * 64
        manager._repo.set_sandbox_ref(session.id, sandbox_id=old.sandbox_id, runner_pid=old.pid)
        live = LiveSession(
            session.id, session.user_email, SessionState.ACTIVE, old, datetime.now(UTC), datetime.now(UTC)
        )
        manager._live[session.id] = live
        original = manager._repo.compare_and_set_runner_ref

        def blocked(*args, **kwargs):
            entered.set()
            assert release.wait(timeout=3)
            if failure == "database" and kwargs["sandbox_id"] == candidate.sandbox_id:
                raise RuntimeError("controlled write failure")
            return original(*args, **kwargs)

        monkeypatch.setattr(manager._repo, "compare_and_set_runner_ref", blocked)
        installing_entered = asyncio.Event()
        if failure == "lock_cancel":
            await live.runner_protocol_lock.acquire()

        async def install():
            installing_entered.set()
            await manager._install_runner(live, candidate, fresh_runner=True)

        installing = asyncio.create_task(install())
        try:
            if failure == "lock_cancel":
                await installing_entered.wait()
            else:
                assert await asyncio.to_thread(entered.wait, 2)
            assert live.handle is old and not old.killed
            if failure == "late_cancel":
                next(iter(manager._runner_installs)).add_done_callback(lambda task: installing.cancel())
            elif is_cancel:
                installing.cancel()
                progress = asyncio.Event()
                asyncio.get_running_loop().call_soon(progress.set)
                await progress.wait()
                assert not installing.done()
                assert manager._runner_installs
                assert not candidate.killed
            release.set()
            if failure == "lock_cancel":
                live.runner_protocol_lock.release()
            with pytest.raises(asyncio.CancelledError if is_cancel else RuntimeError):
                await installing
            assert candidate.killed
            if failure == "cancel_outlives":
                manager._provider.destroy.assert_awaited_once_with(sandbox_id=candidate.sandbox_id)
            assert not old.killed and live.handle is old
            row = manager._repo.get_session(session.id)
            if failure == "lock_cancel":
                assert row.sandbox_id == old.sandbox_id
            else:
                assert row.sandbox_id in (old.sandbox_id, None)
                assert row.sandbox_id != candidate.sandbox_id
        finally:
            release.set()
            if failure == "lock_cancel" and live.runner_protocol_lock.locked():
                live.runner_protocol_lock.release()
            if not installing.done():
                installing.cancel()
            await asyncio.gather(installing, return_exceptions=True)

    asyncio.run(run())


@pytest.mark.parametrize(
    ("provider", "chat_config", "expected"),
    [
        ("vertex", {}, {"ANTHROPIC_DEFAULT_HAIKU_MODEL": "claude-haiku-5-5"}),
        (
            "vertex",
            {"vertex_background_model": "claude-sonnet-5-5"},
            {"ANTHROPIC_DEFAULT_HAIKU_MODEL": "claude-sonnet-5-5"},
        ),
        ("anthropic", {}, {}),
    ],
)
def test_vertex_background_env_defaults_to_the_latest_haiku(monkeypatch, provider, chat_config, expected):
    import app.instance_config as ic
    from app.chat.manager import vertex_background_env

    monkeypatch.setattr(ic, "_instance_config", {"chat": chat_config})
    assert vertex_background_env(provider) == expected


class TestAssistantFrameStampingIsFailSoft:
    def _manager(self, repo):
        manager = ChatManager.__new__(ChatManager)
        manager._repo = repo
        return manager

    def _live(self):
        return SimpleNamespace(
            turn_buffer=[], chat_id="chat-1", user_email="a@example.com", profile="default", pending_turns=[]
        )

    def _frame(self):
        return {"type": "assistant_message", "content": "hi"}

    def test_a_failing_history_read_leaves_the_answer_unstamped(self):
        def fail(chat_id):
            raise RuntimeError("no database connection is free")

        manager = self._manager(SimpleNamespace(list_recent_messages=fail))
        frame = self._frame()
        frame["sources"] = {"claims": [{"kind": "table", "ref": "stale"}]}
        asyncio.run(manager._stamp_assistant_frame(self._live(), frame))
        assert frame["content"] == "hi"
        assert "sources" not in frame
        assert frame["artifacts"] == []

    def test_a_failing_record_stamp_keeps_the_rest_and_drops_unresolved_claims(self):
        manager = self._manager(SimpleNamespace(list_recent_messages=lambda chat_id: []))

        def fail(live, sources):
            raise RuntimeError("no database connection is free")

        manager._attach_record_sources = fail
        frame = self._frame()
        frame["content"] = "answer\n```sources\ntable: orders\nmemory: km_1\ndecision: dec_1\nartifact: art_1\n```"
        asyncio.run(manager._stamp_assistant_frame(self._live(), frame))
        kinds = {c["kind"] for c in frame["sources"]["claims"]}
        assert kinds == {"table"}
        assert frame["artifacts"] == []

    def test_a_failing_document_link_lookup_does_not_skip_artifact_stamping(self):
        manager = self._manager(SimpleNamespace(list_recent_messages=lambda chat_id: []))
        frame = self._frame()
        frame["content"] = "answer\n```sources\ndocument: report.pdf\n```"

        async def fail(sources, user_email):
            raise RuntimeError("no database connection is free")

        with patch("app.chat.manager._resolve_document_links_off_loop", fail):
            asyncio.run(manager._stamp_assistant_frame(self._live(), frame))
        assert any(c["kind"] == "document" for c in frame["sources"]["claims"])
        assert frame["artifacts"] == []


def test_an_answer_is_broadcast_and_persisted_when_stamping_cannot_read_history(manager: ChatManager):
    async def _run():
        from tests.chat_fakes import FakeWS

        s = await manager.create_session(user_email="u@x", surface=Surface.WEB)
        ws = FakeWS()
        live = _attach_fake_live_with_fake_handle(manager, s.id, "u@x", ws)
        await manager.send_user_message(s.id, "hello")

        def fail(chat_id):
            raise RuntimeError("no database connection is free")

        pump_task = asyncio.create_task(manager._pump_subprocess_to_ws(live))
        with patch.object(manager._repo, "list_recent_messages", fail):
            live.handle.emit({"type": "assistant_message", "content": "Hi", "tokens_in": 1, "tokens_out": 1})
            await _wait_until(lambda: not live.turn_in_flight)

        answers = [f for f in ws.sent if f.get("type") == "assistant_message"]
        assert [f["content"] for f in answers] == ["Hi"]
        assert "sources" not in answers[0]
        stored = [m for m in manager._repo.list_messages(s.id) if m.role == "assistant"]
        assert [m.content for m in stored] == ["Hi"]

        pump_task.cancel()
        try:
            await pump_task
        except asyncio.CancelledError:
            pass

    asyncio.run(_run())
