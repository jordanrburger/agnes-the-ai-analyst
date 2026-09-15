"""ChatManager multi-sink fan-out, stdin serialization, sender_email (Phase 5a).

Uses asyncio.run() per the project convention (see tests/test_chat_manager.py).
"""

import asyncio
import json
from datetime import UTC
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import duckdb
import pytest

from app.chat.config import ChatConfig
from app.chat.manager import ChatManager, LiveSession, SessionNotFound, SinkEntry
from app.chat.persistence import ChatRepository
from app.chat.types import SessionState, Surface
from app.chat.workdir import WorkdirManager
from src.db import _ensure_schema


class FakeSink:
    """Duck-typed sink: records frames and a participant_email."""

    def __init__(self):
        self.frames = []
        self.closed = False

    async def send_json(self, frame):
        self.frames.append(frame)

    async def close(self):
        self.closed = True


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
    conn = duckdb.connect(":memory:")
    _ensure_schema(conn)
    repo = ChatRepository(conn)
    workdir_mgr = _make_workdir_mgr(tmp_path, repo)
    provider = MagicMock()
    provider.spawn = AsyncMock()
    return ChatManager(
        provider=provider,
        workdir_mgr=workdir_mgr,
        repo=repo,
        config=ChatConfig(enabled=True, concurrency_per_user=5),
    )


def _attach_fake_live(manager: ChatManager, chat_id: str, user_email: str, sink) -> LiveSession:
    """Insert a LiveSession with a fake handle + one sink, bypassing _spawn_runner."""
    from datetime import datetime

    handle = MagicMock()
    handle.stdin = MagicMock()
    handle.stdin.drain = AsyncMock()
    live = LiveSession(
        chat_id=chat_id,
        user_email=user_email,
        state=SessionState.ACTIVE,
        handle=handle,
        started_at=datetime.now(UTC),
        last_activity=datetime.now(UTC),
        sinks=[SinkEntry(participant_email=user_email, sink=sink)],
    )
    manager._live[chat_id] = live
    return live


def test_pump_broadcasts_to_all_sinks_persist_once(manager: ChatManager):
    async def _run():
        s = await manager.create_session(user_email="o@x", surface=Surface.WEB)
        s1, s2 = FakeSink(), FakeSink()
        live = _attach_fake_live(manager, s.id, "o@x", s1)
        live.sinks.append(SinkEntry(participant_email="c@x", sink=s2))

        frames = [
            json.dumps({"type": "assistant_message", "content": "hello", "tokens_in": 1, "tokens_out": 2}).encode()
            + b"\n",
            b"",  # EOF
        ]
        live.handle.stdout = MagicMock()
        live.handle.stdout.readline = AsyncMock(side_effect=frames)

        await manager._pump_subprocess_to_ws(live)

        # Both sinks received the assistant frame.
        assert any(f.get("type") == "assistant_message" for f in s1.frames)
        assert any(f.get("type") == "assistant_message" for f in s2.frames)
        # Persistence is singular: exactly one assistant row.
        msgs = manager._repo.list_messages(s.id)
        assert sum(1 for m in msgs if m.role == "assistant") == 1

    asyncio.run(_run())


def test_send_user_message_records_sender_email(manager: ChatManager):
    async def _run():
        s = await manager.create_session(user_email="o@x", surface=Surface.WEB)
        _attach_fake_live(manager, s.id, "o@x", FakeSink())
        await manager.send_user_message(s.id, "hi from collaborator", sender_email="c@x")
        rows = manager._repo.list_messages(s.id)
        user_rows = [m for m in rows if m.role == "user"]
        assert user_rows[-1].sender_email == "c@x"

    asyncio.run(_run())


def test_send_user_message_defaults_sender_to_owner(manager: ChatManager):
    async def _run():
        s = await manager.create_session(user_email="o@x", surface=Surface.WEB)
        _attach_fake_live(manager, s.id, "o@x", FakeSink())
        await manager.send_user_message(s.id, "hi")
        user_rows = [m for m in manager._repo.list_messages(s.id) if m.role == "user"]
        assert user_rows[-1].sender_email == "o@x"

    asyncio.run(_run())


def test_stdin_writes_are_serialized(manager: ChatManager):
    """Two concurrent sends must not interleave: each write+drain pair is
    atomic w.r.t. the event loop under _stdin_lock. We assert the bytes
    written are whole JSON lines (no partial-line interleaving)."""

    async def _run():
        s = await manager.create_session(user_email="o@x", surface=Surface.WEB)
        live = _attach_fake_live(manager, s.id, "o@x", FakeSink())
        written: list[bytes] = []
        live.handle.stdin.write = lambda b: written.append(b)

        async def slow_drain():
            await asyncio.sleep(0)  # yield, inviting interleave if unlocked

        live.handle.stdin.drain = slow_drain
        await asyncio.gather(
            manager.send_user_message(s.id, "AAAA", sender_email="a@x"),
            manager.send_user_message(s.id, "BBBB", sender_email="b@x"),
        )
        # Each written chunk is exactly one complete JSON line.
        for chunk in written:
            line = chunk.decode().rstrip("\n")
            json.loads(line)  # raises if a chunk is a partial line
        assert len(written) == 2

    asyncio.run(_run())


def test_add_sink_replays_history_before_appending(manager: ChatManager):
    async def _run():
        s = await manager.create_session(user_email="o@x", surface=Surface.WEB)
        manager._repo.append_message(session_id=s.id, role="user", content="q", sender_email="o@x")
        manager._repo.append_message(session_id=s.id, role="assistant", content="a")
        live = _attach_fake_live(manager, s.id, "o@x", FakeSink())

        late = FakeSink()
        await manager.add_sink(s.id, late, "c@x")

        # Late joiner saw the persisted history + a ready frame, and is now in sinks.
        assert "a" in [f.get("content") for f in late.frames if f.get("content")]
        assert any(f.get("type") == "ready" for f in late.frames)
        assert any(e.sink is late for e in live.sinks)

    asyncio.run(_run())


# ---------------------------------------------------------------------------
# Devin Review on #2466 — add_sink's replay_history / ensure_live kwargs,
# added so the web client's co-drive join (ws_join in app/api/chat.py) can
# skip the legacy persisted-history replay (it already loaded history via
# REST) and can open a session its owner hasn't started yet.
# ---------------------------------------------------------------------------


def test_add_sink_replay_history_false_skips_persisted_messages(manager: ChatManager):
    """The web join path passes replay_history=False because it already
    loaded history via REST — add_sink must not send it again."""

    async def _run():
        s = await manager.create_session(user_email="o@x", surface=Surface.WEB)
        manager._repo.append_message(session_id=s.id, role="user", content="q", sender_email="o@x")
        manager._repo.append_message(session_id=s.id, role="assistant", content="a")
        live = _attach_fake_live(manager, s.id, "o@x", FakeSink())

        joiner = FakeSink()
        await manager.add_sink(s.id, joiner, "c@x", replay_history=False)

        types = [f.get("type") for f in joiner.frames]
        assert "assistant_message" not in types
        assert "user_msg" not in types
        # Still seated and still gets a ready frame — only the persisted
        # replay is skipped, nothing else about joining changes.
        assert any(f.get("type") == "ready" for f in joiner.frames)
        assert any(e.sink is joiner for e in live.sinks)

    asyncio.run(_run())


def test_add_sink_ready_frame_carries_turn_in_flight(manager: ChatManager):
    """_seat_sink's ready frame already corrects a ticket's pre-socket
    turn_in_flight guess (#1973); add_sink's must too, or a participant who
    reconnects mid-answer sees no spinner/Stop control (Devin Review)."""

    async def _run():
        s = await manager.create_session(user_email="o@x", surface=Surface.WEB)
        live = _attach_fake_live(manager, s.id, "o@x", FakeSink())
        live.turn_in_flight = True

        joiner = FakeSink()
        await manager.add_sink(s.id, joiner, "c@x")

        ready = next(f for f in joiner.frames if f.get("type") == "ready")
        assert ready["turn_in_flight"] is True

    asyncio.run(_run())


def test_add_sink_ensure_live_spawns_a_cold_session(manager: ChatManager, tmp_path):
    """A participant may open a shared session before its owner ever has —
    no LiveSession exists yet. Plain add_sink (ensure_live=False, the
    default) still 404s; ensure_live=True must spawn one instead, the same
    way attach() would for the owner (Devin Review on #2466)."""

    async def _run():
        from tests.chat_fakes import FakeHandle

        s = await manager.create_session(user_email="o@x", surface=Surface.WEB)
        # No _attach_fake_live call — s.id has no LiveSession at all.
        assert s.id not in manager._live

        manager._provider.spawn = AsyncMock(return_value=FakeHandle())

        joiner = FakeSink()
        with pytest.raises(SessionNotFound):
            await manager.add_sink(s.id, joiner, "c@x")

        joiner2 = FakeSink()
        await manager.add_sink(s.id, joiner2, "c@x", ensure_live=True)

        assert s.id in manager._live
        assert any(f.get("type") == "ready" for f in joiner2.frames)
        assert any(e.sink is joiner2 for e in manager._live[s.id].sinks)

        await manager.kill(s.id, reason="test_done")

    asyncio.run(_run())
