"""Formal-model replay: an aborted submit orphans its client_msg_id claim.

Counterexample from ``formal/chat_turn/SubmitClaim.tla`` (invariant
``NoOrphanClaim``, config ``SubmitClaim_PgAbort.cfg``) — the model itself is
part of a separate formal-verification pilot (issue #2856) and lands in its
own follow-up PR rather than here; this file is the runnable replay of the
counterexample it found, kept alongside the fix it drove:

1. ``send_user_message(..., client_msg_id=X)`` awaits ``claim_user_message``,
   whose ``asyncio.to_thread(lease_acquire)`` takes the claim.
2. The task is cancelled while awaiting that thread (server shutdown/drain
   cancelling the WS handler, or any caller that cancels a send). The thread
   still completes the acquire; the coroutine raises ``CancelledError``, a
   ``BaseException``, so neither ``release_user_message_claim`` (only on an
   ``Exception`` from ``append_message``) nor anything else hands it back.
   No row was written.
3. The "Not sent" bubble's Resend carries the ORIGINAL client_msg_id. Its
   claim is refused, no row exists, so it raises ``UserMessageClaimBusy``;
   ``poll_busy_claim`` answers ``busy`` (the claim's holder is the constant
   "accepted", so an orphan is indistinguishable from a live producer) until
   the 3600 s TTL lapses. The WS route turns that into ``delivery_failed``.

Real code: ``ChatManager.send_user_message`` / ``poll_busy_claim`` and the
in-memory coordination backend. The only instrumentation is a gate that
holds the backend's real ``lease_acquire`` in its worker thread long enough
to cancel the awaiting coroutine at exactly that point. Was RED on
``origin/main`` before ``claim_user_message``'s cancellation handling below;
now a regression guard for it.
"""

from __future__ import annotations

import asyncio
import threading
from datetime import UTC, datetime
from pathlib import Path

import duckdb
import pytest

from app.chat.config import ChatConfig
from app.chat.manager import ChatManager, LiveSession, SinkEntry, UserMessageClaimBusy
from app.chat.persistence import ChatRepository
from app.chat.types import SessionState, Surface
from app.chat.workdir import WorkdirManager
from app.coordination.factory import coordination, reset_coordination_for_tests
from src.db import _ensure_schema
from tests._wait import wait_until
from tests.chat_fakes import FakeHandle, FakeWS


@pytest.fixture(autouse=True)
def _reset_coordination():
    reset_coordination_for_tests()
    yield
    reset_coordination_for_tests()


def _manager(tmp_path: Path) -> ChatManager:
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
    from unittest.mock import AsyncMock, MagicMock

    provider = MagicMock()
    provider.spawn = AsyncMock()
    return ChatManager(
        provider=provider,
        workdir_mgr=workdir_mgr,
        repo=repo,
        config=ChatConfig(enabled=True, concurrency_per_user=2, provider="docker"),
    )


def test_a_cancelled_submit_does_not_block_its_resend(tmp_path, monkeypatch):
    mgr = _manager(tmp_path)
    backend = coordination()
    real_acquire = backend.lease_acquire
    in_acquire = threading.Event()
    let_go = threading.Event()
    gated_acquires_done: list[str] = []

    def gated_acquire(name, holder_id, *, ttl_s):
        if name.startswith("chat-msg-claim:") and not let_go.is_set():
            in_acquire.set()
            let_go.wait(5)
            try:
                return real_acquire(name, holder_id, ttl_s=ttl_s)
            finally:
                gated_acquires_done.append(name)
        return real_acquire(name, holder_id, ttl_s=ttl_s)

    monkeypatch.setattr(backend, "lease_acquire", gated_acquire)

    async def _run():
        s = await mgr.create_session(user_email="u@x", surface=Surface.WEB)
        ws = FakeWS()
        mgr._live[s.id] = LiveSession(
            chat_id=s.id,
            user_email="u@x",
            state=SessionState.ACTIVE,
            handle=FakeHandle(),
            started_at=datetime.now(UTC),
            last_activity=datetime.now(UTC),
            surface=Surface.WEB.value,
            sinks=[SinkEntry(participant_email="u@x", sink=ws)],
        )

        # 1-2. The original send is cancelled while its claim is being taken.
        send = asyncio.create_task(mgr.send_user_message(s.id, "hello", sender_email="u@x", client_msg_id="m-1"))
        assert await asyncio.to_thread(in_acquire.wait, 5)
        send.cancel()
        let_go.set()
        with pytest.raises(asyncio.CancelledError):
            await send
        await asyncio.to_thread(
            wait_until, lambda: gated_acquires_done and backend.lease_owner(gated_acquires_done[0]) is None
        )

        rows = [m for m in mgr._repo.list_messages(s.id) if m.role == "user"]
        assert rows == [], "precondition: the cancelled submit persisted nothing"

        # 3. Resend under the ORIGINAL client_msg_id.
        try:
            message_id = await mgr.send_user_message(s.id, "hello", sender_email="u@x", client_msg_id="m-1")
            outcome = f"persisted {message_id}"
        except UserMessageClaimBusy:
            outcome = f"UserMessageClaimBusy (poll_busy_claim -> {await mgr.poll_busy_claim(s.id, 'm-1')})"
        await mgr.kill(s.id, reason="test_done")
        return outcome

    outcome = asyncio.run(_run())
    assert outcome.startswith("persisted"), (
        f"the Resend of a submit that was never persisted was refused: {outcome}; "
        "the aborted send's claim is orphaned for the claim TTL (3600 s)"
    )
