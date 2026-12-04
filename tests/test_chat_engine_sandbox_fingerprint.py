import asyncio
from unittest.mock import AsyncMock

import pytest

from tests.test_agent_memory_materialize import _fake_handle, _surface_web, spawn_env  # noqa: F401


@pytest.mark.parametrize(
    "with_history, outlives, stored, expected",
    [
        (True, True, "absent", None),
        (True, True, "old", "old"),
        (False, True, "absent", "current"),
        (True, False, "absent", "current"),
    ],
)
def test_respawn_records_the_tool_set_the_persistent_engine_sandbox_was_spawned_with(
    spawn_env,  # noqa: F811
    monkeypatch,
    with_history,
    outlives,
    stored,
    expected,
):
    mgr, repo = spawn_env
    mgr._provider.sandbox_outlives_handle = outlives
    monkeypatch.setattr("app.chat.manager._current_tool_fingerprint", lambda *_: "current")

    async def _run():
        handle = _fake_handle()
        mgr._provider.spawn = AsyncMock(return_value=handle)
        session = repo.create_session(user_email="u1@x.com", surface=_surface_web())
        if with_history:
            repo.append_message(session_id=session.id, role="user", content="hi")
        if stored != "absent":
            mgr._engine_tool_fingerprint[session.id] = stored
        live = await mgr._spawn_live(session)
        try:
            assert live.tool_set_fingerprint == expected
        finally:
            await mgr.kill(session.id, reason="test_done")
            handle.emit_eof()

    asyncio.run(_run())
