from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import pytest

from app.chat import manager as manager_module
from app.chat.config import ChatConfig
from app.chat.manager import ChatManager
from app.chat.persistence import ChatRepository
from app.chat.types import Surface
from app.coordination.factory import reset_coordination_for_tests
from tests._system_db import migrated_system_db
from tests.chat_fakes import FakeWS, _wait_until
from tests.test_chat_manager import _attach_fake_live_with_fake_handle, _make_workdir_mgr, _stdin_user_texts


@pytest.fixture(autouse=True)
def _reset_coordination():
    reset_coordination_for_tests()
    yield
    reset_coordination_for_tests()


@pytest.fixture
def untold(monkeypatch):
    rows: list[dict] = []
    monkeypatch.setattr(
        manager_module.chat_reactions,
        "untold",
        lambda chat_id, keys=None: [row for row in rows if keys is None or _key(row) in keys],
    )
    monkeypatch.setattr(
        manager_module.chat_reactions, "mark_told", lambda chat_id, told: [rows.remove(row) for row in told]
    )
    monkeypatch.setattr(manager_module, "_REACTION_TURN_SETTLE_SEC", 0.05)
    return rows


def _row(emoji: str, excerpt: str) -> dict:
    return {
        "id": excerpt,
        "turn_id": "t-" + excerpt,
        "anchor": "b1",
        "emoji": emoji,
        "excerpt": excerpt,
        "updated_at": datetime.now(UTC),
    }


def _key(row: dict) -> tuple[str, str, str]:
    return (row["turn_id"], row["anchor"], row["emoji"])


async def _settled(live) -> None:
    await asyncio.gather(*[task for task in live.tasks if task.get_name().startswith("reaction-turn:")])


def test_a_reaction_in_an_idle_chat_starts_one_silent_turn(tmp_path: Path, untold):
    repo = ChatRepository(migrated_system_db())
    provider = MagicMock()
    provider.spawn = AsyncMock()
    manager = ChatManager(
        provider=provider,
        workdir_mgr=_make_workdir_mgr(tmp_path, repo),
        repo=repo,
        config=ChatConfig(enabled=True, concurrency_per_user=2, provider="docker"),
    )
    ws = FakeWS()

    async def _run():
        s = await manager.create_session(user_email="u@x", surface=Surface.WEB)
        live = _attach_fake_live_with_fake_handle(manager, s.id, "u@x", ws)
        offer = _row("👍", "Shall I build an artifact from this?")
        untold.append(offer)
        manager.queue_reaction_turn(s.id, _key(offer))
        manager.queue_reaction_turn(s.id, _key(offer))
        await _settled(live)
        busy = _row("❤️", "Thanks")
        untold.append(busy)
        manager.queue_reaction_turn(s.id, _key(busy))
        await _settled(live)
        pump = asyncio.create_task(manager._pump_subprocess_to_ws(live))
        for text in ("NO", "_REP", "LY"):
            live.handle.emit({"type": "token", "text": text})
        live.handle.emit(
            {"type": "assistant_message", "content": "NO_REPLY", "parts": [{"type": "text", "text": "NO_REPLY"}]}
        )
        live.handle.emit({"type": "done"})
        await _wait_until(lambda: not live.turn_in_flight and live.handle.pump_parked)
        later = _row("🎉", "Revenue grew 8 %.")
        untold.append(later)
        manager.queue_reaction_turn(s.id, _key(later))
        await _settled(live)
        pump.cancel()
        live.turn_in_flight = False
        live.turns_undone.clear()
        working = type(live.handle)

        class _Broken(working):
            @property
            def stdin(self):
                raise BrokenPipeError

        live.handle.__class__ = _Broken
        stopped = _row("👍", "Shall I email it?")
        untold.append(stopped)
        manager.queue_reaction_turn(s.id, _key(stopped))
        assert manager.drop_reaction_turn(s.id)
        await asyncio.gather(
            *[task for task in live.tasks if task.get_name().startswith("reaction-turn:")], return_exceptions=True
        )
        untold.remove(stopped)
        failed = _row("🚀", "Shall I share it with Finance?")
        untold.append(failed)
        manager.queue_reaction_turn(s.id, _key(failed))
        await _settled(live)
        live.handle.__class__ = working
        return s.id, _stdin_user_texts(live.handle)

    chat_id, texts = asyncio.run(_run())
    assert len(texts) == 2
    assert "👍" in texts[0] and "Shall I build an artifact from this?" in texts[0] and "NO_REPLY" in texts[0]
    fresh, earlier = texts[1].split("Earlier reactions")
    assert "🎉" in fresh and "❤️" not in fresh
    assert "❤️" in earlier and "do not act on them" in texts[1]
    cues = [f["emoji"] for f in ws.sent if f.get("type") == "activity" and f.get("kind") == "reaction"]
    assert cues == ["👍", "🎉", "🚀", None]
    assert [f for f in ws.sent if f.get("type") == "token"] == []
    assert [f["content"] for f in ws.sent if f.get("type") == "assistant_message"] == [""]
    messages = repo.list_messages(chat_id)
    assert [m.role for m in messages] == ["assistant"] and messages[0].content == ""
    assert [row["emoji"] for row in untold] == ["🚀"]
