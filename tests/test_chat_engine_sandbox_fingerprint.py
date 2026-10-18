import asyncio
from unittest.mock import AsyncMock

import pytest

from tests.test_agent_memory_materialize import _fake_handle, _surface_web, spawn_env  # noqa: F401


@pytest.mark.parametrize(
    "with_history, outlives, expect_unknown", [(True, True, True), (False, True, False), (True, False, False)]
)
def test_respawn_of_a_turned_conversation_on_a_persistent_engine_sandbox_has_unknown_tools(
    spawn_env,
    monkeypatch,
    with_history,
    outlives,
    expect_unknown,  # noqa: F811
):
    mgr, repo = spawn_env
    mgr._provider.sandbox_outlives_handle = outlives
    monkeypatch.setattr("app.chat.manager._current_tool_fingerprint", lambda: "current")

    async def _run():
        handle = _fake_handle()
        mgr._provider.spawn = AsyncMock(return_value=handle)
        session = repo.create_session(user_email="u1@x.com", surface=_surface_web())
        if with_history:
            repo.append_message(session_id=session.id, role="user", content="hi")
        live = await mgr._spawn_live(session)
        try:
            assert (live.tool_set_fingerprint is None) is expect_unknown
        finally:
            await mgr.kill(session.id, reason="test_done")
            handle.emit_eof()

    asyncio.run(_run())
