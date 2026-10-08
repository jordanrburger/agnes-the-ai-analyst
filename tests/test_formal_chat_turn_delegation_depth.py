"""Formal-model replay for the depth-1 delegation guard
(``ChatManager.handle_delegation``).

``DepthAtMostOne`` (``formal/chat_turn/DelegationDepth.tla``): the depth-1 tag
used to live only on the in-memory ``LiveSession`` (set once by
``_spawn_live`` from a pending per-process tag). Every other way a
LiveSession is rebuilt - ``_resume_from_row`` after a restart,
``_takeover_foreign_session``, or ``_spawn_live`` without the pending tag -
started at depth 0, so a delegate child whose session outlives its
LiveSession could delegate again. The depth is now derived from durable state
on every rebuild (``ChatManager._delegation_depth_of``).

Real ``ChatManager`` code throughout; only the sandbox is faked. The app-state
backend here is DuckDB, which has no ``delegation_depth`` column (A3): a
rebuild in a new process therefore cannot learn the depth and must fail
closed for an agent-API session (the only kind a delegation creates), while
any other session is safely depth 0. The Postgres twin, where the depth is
read back from the row, is ``tests/db_pg/test_chat_delegation_depth_pg.py``.
"""

from __future__ import annotations

import asyncio
from pathlib import Path

import duckdb
import pytest

from app.chat.config import ChatConfig
from app.chat.manager import ChatManager
from app.chat.persistence import ChatRepository
from app.chat.types import Surface
from app.chat.workdir import WorkdirManager
from app.coordination.factory import reset_coordination_for_tests
from src.db import _ensure_schema
from tests.chat_fakes import FakeProvider, FakeWS, _wait_until


@pytest.fixture(autouse=True)
def _reset_coordination():
    reset_coordination_for_tests()
    yield
    reset_coordination_for_tests()


def _parts(tmp_path: Path):
    conn = duckdb.connect(":memory:")
    _ensure_schema(conn)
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
    return repo, workdir_mgr, FakeProvider()


def _mgr(repo, workdir_mgr, provider) -> ChatManager:
    return ChatManager(
        provider=provider,
        workdir_mgr=workdir_mgr,
        repo=repo,
        config=ChatConfig(enabled=True, concurrency_per_user=5, provider="docker"),
    )


async def _delegation_reason(mgr: ChatManager, chat_id: str) -> str:
    """The reason handle_delegation gives. Everything past the depth and
    per-turn guards (the agent lookup, which needs the Postgres backend here)
    means the guards let the request through."""
    try:
        result = await mgr.handle_delegation(
            chat_id, target_slug="other-agent", message="help", caller_user_id="u1", caller_email="u@x"
        )
    except Exception as exc:  # noqa: BLE001 - past the guards, whatever it is
        return f"passed_guards ({type(exc).__name__})"
    return (
        result["reason"]
        if result["reason"] in ("depth_exceeded", "already_delegated_this_turn")
        else (f"passed_guards ({result['reason']})")
    )


async def _process_exit(mgr: ChatManager) -> None:
    """The old process is gone: its LiveSessions and their tasks vanish,
    only the rows and the sandbox provider remain. Without this the first
    manager's crash-respawn loop keeps answering for the same session while
    the second one rebuilds it, and never lets the event loop close."""
    tasks = []
    for live in list(mgr._live.values()):
        tasks += [*live.tasks, live.current_pump, live.current_wait, live.linger_task, live.inbound_task]
    mgr._live.clear()
    tasks = [t for t in tasks if t is not None and not t.done()]
    for t in tasks:
        t.cancel()
    await asyncio.gather(*tasks, return_exceptions=True)


def test_a_delegate_child_stays_depth_one_after_its_live_session_is_rebuilt(tmp_path):
    repo, workdir_mgr, provider = _parts(tmp_path)
    mgr1 = _mgr(repo, workdir_mgr, provider)

    async def _run():
        # Exactly what handle_delegation does for child B: create it at
        # depth 1, then attach.
        child = await mgr1.create_session(user_email="u@x", surface=Surface.API, agent_id="agent-b", delegation_depth=1)
        await mgr1.attach(child.id, FakeWS())
        depth_before = mgr1._live[child.id].delegation_depth
        refused_before = await _delegation_reason(mgr1, child.id)
        await _process_exit(mgr1)

        # Process restart (deploy): a new ChatManager over the same rows and
        # sandbox provider. The caller keeps talking to the child session.
        mgr2 = _mgr(repo, workdir_mgr, provider)
        await mgr2.attach(child.id, FakeWS())
        await _wait_until(lambda: child.id in mgr2._live)
        depth_after = mgr2._live[child.id].delegation_depth
        reason_after = await _delegation_reason(mgr2, child.id)
        await mgr2.kill(child.id, reason="test_done")
        return depth_before, refused_before, depth_after, reason_after

    depth_before, refused_before, depth_after, reason_after = asyncio.run(_run())
    assert depth_before == 1 and refused_before == "depth_exceeded"
    assert reason_after == "depth_exceeded", (
        f"after the child's LiveSession was rebuilt its depth is {depth_after} and a delegation "
        f"request from it {reason_after} - the depth-1 limit is lost"
    )


def _paused_child(tmp_path):
    """A delegate child created and spawned by one manager whose sandbox is
    then paused, so a later manager can resume or take it over."""
    repo, workdir_mgr, provider = _parts(tmp_path)
    mgr1 = _mgr(repo, workdir_mgr, provider)

    async def _make():
        child = await mgr1.create_session(user_email="u@x", surface=Surface.API, agent_id="agent-b", delegation_depth=1)
        await mgr1.attach(child.id, FakeWS())
        await mgr1._pause_live(mgr1._live[child.id])
        await _process_exit(mgr1)
        return child

    return repo, workdir_mgr, provider, _make


@pytest.mark.parametrize("path", ["resume_from_row", "takeover"])
def test_every_rebuild_path_keeps_a_delegate_child_at_depth_one(tmp_path, path):
    repo, workdir_mgr, provider, make = _paused_child(tmp_path)

    async def _run():
        child = await make()
        mgr2 = _mgr(repo, workdir_mgr, provider)
        if path == "resume_from_row":
            live = await mgr2._resume_from_row(repo.get_session(child.id))
        else:
            live = await mgr2._takeover_foreign_session(child.id, "another-gateway")
        assert live is not None
        reason = await _delegation_reason(mgr2, child.id)
        await mgr2.kill(child.id, reason="test_done")
        return live.delegation_depth, reason

    depth, reason = asyncio.run(_run())
    assert depth == 1 and reason == "depth_exceeded", (depth, reason)


def test_an_ordinary_session_created_in_this_process_may_still_delegate(tmp_path):
    """Fail-closed must not over-reach: a depth-0 session this process created
    and spawned keeps its one hop, on a backend that cannot persist it too."""
    repo, workdir_mgr, provider = _parts(tmp_path)
    mgr = _mgr(repo, workdir_mgr, provider)

    async def _run():
        s = await mgr.create_session(user_email="u@x", surface=Surface.API)
        await mgr.attach(s.id, FakeWS())
        reason = await _delegation_reason(mgr, s.id)
        await mgr.kill(s.id, reason="test_done")
        return mgr._live.get(s.id), reason

    _, reason = asyncio.run(_run())
    assert reason.startswith("passed_guards"), reason


@pytest.mark.parametrize(
    ("surface", "agent_id", "expect_refused"),
    [
        (Surface.WEB, None, False),
        (Surface.API, None, False),
        (Surface.WEB, "agent-a", False),
        # The only shape a delegate child has: unknown depth fails closed.
        (Surface.API, "agent-a", True),
    ],
)
def test_a_session_of_unknown_depth_rebuilt_by_a_new_process(tmp_path, surface, agent_id, expect_refused):
    """DuckDB cannot persist the depth, so a new process never knows it. A
    session that cannot be a delegate child keeps its one hop; an agent-API
    session, which might be one, is refused."""
    repo, workdir_mgr, provider = _parts(tmp_path)
    mgr1 = _mgr(repo, workdir_mgr, provider)

    async def _run():
        s = await mgr1.create_session(user_email="u@x", surface=surface, agent_id=agent_id)
        mgr2 = _mgr(repo, workdir_mgr, provider)
        await mgr2.attach(s.id, FakeWS())
        await _wait_until(lambda: s.id in mgr2._live)
        reason = await _delegation_reason(mgr2, s.id)
        await mgr2.kill(s.id, reason="test_done")
        return reason

    reason = asyncio.run(_run())
    if expect_refused:
        assert reason == "depth_exceeded", reason
    else:
        assert reason.startswith("passed_guards"), reason


def test_only_a_depth_the_fallback_would_get_wrong_is_kept_in_process(tmp_path):
    """DuckDB keeps no column, so the manager remembers depths in-process —
    but only an agent-API session at depth 0 needs it; every other session
    resolves correctly without an entry, so none accumulates for it."""
    repo, workdir_mgr, provider = _parts(tmp_path)
    mgr = _mgr(repo, workdir_mgr, provider)

    async def _run():
        web = await mgr.create_session(user_email="u@x", surface=Surface.WEB)
        child = await mgr.create_session(user_email="u@x", surface=Surface.API, agent_id="a", delegation_depth=1)
        agent_api = await mgr.create_session(user_email="u@x", surface=Surface.API, agent_id="a")
        return agent_api.id

    agent_api = asyncio.run(_run())
    assert mgr._unpersisted_delegation_depth == {agent_api: 0}
