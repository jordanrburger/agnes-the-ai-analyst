from __future__ import annotations

import asyncio
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import pytest

from app.api import agent_settings_outcomes
from app.chat.config import ChatConfig
from app.chat.manager import ChatManager
from app.chat.persistence import ChatRepository
from app.chat.types import Surface
from app.coordination.factory import reset_coordination_for_tests
from tests._system_db import migrated_system_db
from tests.chat_fakes import FakeWS
from tests.test_chat_manager import _attach_fake_live_with_fake_handle, _make_workdir_mgr, _stdin_user_texts


@pytest.fixture(autouse=True)
def _reset_coordination():
    reset_coordination_for_tests()
    yield
    reset_coordination_for_tests()


def test_a_resumed_approval_carries_no_outcome_note_and_the_next_prompt_does(tmp_path: Path, monkeypatch):
    def fake_outcomes_turn(chat_id, told):
        if "c-1" in told:
            return {}, ""
        return {"c-1": "applied"}, "SETTINGS-OUTCOME-NOTE"

    monkeypatch.setattr(agent_settings_outcomes, "outcomes_turn", fake_outcomes_turn)
    conn = migrated_system_db()
    repo = ChatRepository(conn)
    provider = MagicMock()
    provider.spawn = AsyncMock()
    provider.provides_own_credentials = False
    manager = ChatManager(
        provider=provider,
        workdir_mgr=_make_workdir_mgr(tmp_path, repo),
        repo=repo,
        config=ChatConfig(enabled=True, concurrency_per_user=2, provider="docker"),
    )

    async def _run():
        s = await manager.create_session(user_email="u@x", surface=Surface.WEB)
        live = _attach_fake_live_with_fake_handle(manager, s.id, "u@x", FakeWS())
        await manager._deliver_local_user_message(
            live, "approved", approval_resume={"tool_use_id": "t-1", "decision": "allow"}
        )
        told_after_resume = dict(live.settings_card_outcomes_told)
        await manager._deliver_local_user_message(live, "what changed?")
        await manager._deliver_local_user_message(live, "thanks")
        return told_after_resume, dict(live.settings_card_outcomes_told), _stdin_user_texts(live.handle)

    told_after_resume, told, texts = asyncio.run(_run())
    assert told_after_resume == {}
    assert texts[0] == "approved"
    assert texts[1] == "SETTINGS-OUTCOME-NOTE\nwhat changed?"
    assert told == {"c-1": "applied"}
    assert texts[2] == "thanks"
