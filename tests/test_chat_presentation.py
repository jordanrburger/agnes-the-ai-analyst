from __future__ import annotations

import asyncio
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import pytest

from app.chat import presentation
from app.chat.config import ChatConfig
from app.chat.manager import ChatManager
from app.chat.persistence import ChatRepository
from app.chat.types import Surface
from app.coordination.factory import reset_coordination_for_tests
from tests._system_db import migrated_system_db
from tests.chat_fakes import FakeHandle, FakeWS, _wait_until
from tests.test_chat_manager import _attach_fake_live_with_fake_handle, _make_workdir_mgr, _stdin_user_texts


@pytest.fixture(autouse=True)
def _reset_coordination():
    reset_coordination_for_tests()
    yield
    reset_coordination_for_tests()


def _manager(tmp_path: Path) -> tuple[ChatManager, ChatRepository]:
    repo = ChatRepository(migrated_system_db())
    provider = MagicMock()
    provider.spawn = AsyncMock()
    manager = ChatManager(
        provider=provider,
        workdir_mgr=_make_workdir_mgr(tmp_path, repo),
        repo=repo,
        config=ChatConfig(enabled=True, concurrency_per_user=2, provider="docker"),
    )
    return manager, repo


def test_only_the_phone_turn_of_a_default_workspace_conversation_gets_the_rails(tmp_path: Path):
    manager, repo = _manager(tmp_path)

    async def _run():
        handle = FakeHandle()
        manager._provider.spawn = AsyncMock(return_value=handle)
        s = await manager.create_session(user_email="u@x", surface=Surface.WEB)
        attach_task = asyncio.create_task(manager.attach(s.id, FakeWS()))
        await _wait_until(lambda: s.id in manager._live)
        await manager.send_user_message(s.id, "how many orders today", presentation=presentation.MOBILE)
        await manager.send_user_message(s.id, "and yesterday")
        await manager.send_user_message(s.id, "and last week", presentation="tablet")
        texts = _stdin_user_texts(handle)
        await manager.kill(s.id, reason="test_done")
        handle.emit_eof()
        await attach_task
        return s.id, texts

    sid, texts = asyncio.run(_run())
    assert texts[0].endswith(presentation.MOBILE_RAILS + "how many orders today")
    assert presentation.MOBILE_RAILS not in texts[1] and texts[1].endswith("and yesterday")
    assert presentation.MOBILE_RAILS not in texts[2] and texts[2].endswith("and last week")
    stored = [m.content for m in repo.list_messages(sid) if m.role == "user"]
    assert stored == ["how many orders today", "and yesterday", "and last week"]
    assert repo.get_session(sid).surface == Surface.WEB


def test_an_agent_conversation_gets_the_rails_for_the_phone_turn_only(tmp_path: Path):
    manager, repo = _manager(tmp_path)

    async def _run():
        s = await manager.create_session(user_email="u@x", surface=Surface.WEB)
        live = _attach_fake_live_with_fake_handle(manager, s.id, "u@x", FakeWS())
        live.agent_id = "agent-1"
        await manager._deliver_local_user_message(live, "revenue this month", presentation=presentation.MOBILE)
        await manager._deliver_local_user_message(live, "split by region")
        return s.id, _stdin_user_texts(live.handle)

    sid, texts = asyncio.run(_run())
    assert texts[0].endswith(presentation.MOBILE_RAILS + "revenue this month")
    assert presentation.MOBILE_RAILS not in texts[1] and texts[1].endswith("split by region")
    assert repo.get_session(sid).surface == Surface.WEB


@pytest.mark.parametrize("raw", [None, "", "tablet", "MOBILE", 1, {"kind": "mobile"}])
def test_an_unknown_presentation_value_is_ignored(raw):
    assert presentation.parse(raw) is None
    assert presentation.turn_note(presentation.parse(raw)) == ""
