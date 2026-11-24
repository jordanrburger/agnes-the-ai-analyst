"""Formal-model replay for the one-delegation-per-turn guard (ChatManager.handle_delegation).

``OneDelegationPerTurn`` (``formal/chat_turn/ChatTurn.tla``): the
one-delegation-per-turn flag ``LiveSession.delegated_this_turn`` was reset by
``_deliver_local_user_message`` - i.e. when the NEXT message is DELIVERED - but
the runner keeps executing the current turn and buffers the new message behind
it. A message delivered mid-turn (a second agent-session POST after an idle
timeout, a co-driver, a forwarded message) therefore handed the still-running
turn a second delegation.

Real ``ChatManager`` code throughout; only the sandbox is faked.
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
from tests.chat_fakes import FakeProvider, FakeWS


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


def test_a_message_delivered_mid_turn_does_not_grant_the_running_turn_a_second_delegation(tmp_path, e2e_env):
    from src.repositories import agents_repo

    agents_repo().create(
        id="ag_other",
        owner_user_id="u1",
        name="other-agent",
        slug="other-agent",
        tables_mode="all",
        plugins_mode="all",
        connections_mode="all",
        memory_mode="all",
        token_budget_monthly=0,
    )
    repo, workdir_mgr, provider = _parts(tmp_path)
    mgr = _mgr(repo, workdir_mgr, provider)

    async def _run():
        s = await mgr.create_session(user_email="u@x", surface=Surface.API)
        await mgr.attach(s.id, FakeWS())
        await mgr.send_user_message(s.id, "question 1", sender_email="u@x")

        # Turn 1 (the one the runner executes) delegates once...
        first = await _delegation_reason(mgr, s.id)
        # ...a second message is delivered while turn 1 is still running (no
        # `done` was emitted - the runner buffers it behind turn 1)...
        await mgr.send_user_message(s.id, "question 2", sender_email="u@x")
        # ...and turn 1, still the one executing, delegates again.
        second = await _delegation_reason(mgr, s.id)
        await mgr.kill(s.id, reason="test_done")
        return first, second

    first, second = asyncio.run(_run())
    assert first.startswith("passed_guards"), first
    assert second == "already_delegated_this_turn", (
        f"the still-running turn got a second delegation ({second}) because a delivered-but-queued "
        "message reset delegated_this_turn"
    )
