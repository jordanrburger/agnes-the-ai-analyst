from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import pytest
import sqlalchemy as sa

from app.chat.types import Surface
from src.duckdb_conn import _open_duckdb
from src.source_access.principal import PassthroughHuman
from src.source_access.refusals import SourceAccessRefusal

REPO_ROOT = Path(__file__).resolve().parents[2]
STARTER = PassthroughHuman(user_id="u_s", email="s@x.com")
AGENTS = {
    "mine": {"id": "ag_own", "owner_user_id": "u_s", "slug": "mine", "token_budget_monthly": None},
    "theirs": {"id": "ag_shared", "owner_user_id": "u_o", "slug": "theirs", "token_budget_monthly": None},
}


class _Agents:
    def get_runnable_by_slug(self, user_id, slug):
        return dict(AGENTS[slug]) if slug in AGENTS else None


class _Usage:
    def usage_breakdown_for_month(self, agent_id, year_month):
        return {"total_tokens": 0}


@pytest.fixture
def deleg(pg_engine_at_head, monkeypatch, tmp_path):
    monkeypatch.setenv("DATABASE_URL", str(pg_engine_at_head.url))
    from app.chat import manager as manager_mod
    from app.chat.config import ChatConfig
    from app.chat.manager import ChatManager
    from app.chat.persistence import ChatRepository
    from app.coordination.factory import reset_coordination_for_tests
    from tests.chat_fakes import FakeHandle
    from tests.test_agent_delegation import _make_workdir_mgr

    reset_coordination_for_tests()
    repo = ChatRepository(_open_duckdb(":memory:"))
    assert repo._sessions_pg is not None
    with pg_engine_at_head.begin() as conn:
        conn.execute(sa.text("INSERT INTO users (id, email) VALUES ('u_s', 's@x.com'), ('u_o', 'o@x.com')"))
        conn.execute(
            sa.text(
                "INSERT INTO agents (id, owner_user_id, name, slug, status) VALUES "
                "('ag_own', 'u_s', 'mine', 'mine', 'ready'), ('ag_shared', 'u_o', 'Their Helper', 'theirs', 'ready')"
            )
        )
    from src.repositories import resource_grants_repo, user_group_members_repo, user_groups_repo

    group = user_groups_repo().create(name="deleg-privacy-share", created_by="u_o")
    user_group_members_repo().add_member("u_s", group["id"], source="admin", added_by="u_o")
    resource_grants_repo().create(group["id"], "agent", "ag_shared", assigned_by="u_o")
    monkeypatch.setattr("src.repositories.chat_session_repo", lambda: repo)
    monkeypatch.setattr(manager_mod, "agents_repo", lambda: _Agents())
    monkeypatch.setattr(manager_mod, "llm_usage_repo", lambda: _Usage())
    audits: list[dict] = []
    monkeypatch.setattr(manager_mod, "write_audit", lambda **kw: audits.append(kw))
    provider = MagicMock()
    provider.spawn = AsyncMock(side_effect=lambda **kwargs: FakeHandle())
    mgr = ChatManager(
        provider=provider,
        workdir_mgr=_make_workdir_mgr(tmp_path, repo),
        repo=repo,
        config=ChatConfig(enabled=True, concurrency_per_user=5, provider="docker"),
    )
    yield {"mgr": mgr, "repo": repo, "engine": pg_engine_at_head, "audits": audits}
    reset_coordination_for_tests()


def _live_parent(deleg, **kwargs):
    from app.chat.manager import LiveSession
    from app.chat.types import SessionState

    parent = deleg["repo"].create_session(user_email="s@x.com", origin="session", **kwargs)
    deleg["mgr"]._live[parent.id] = LiveSession(
        chat_id=parent.id,
        user_email="s@x.com",
        state=SessionState.ACTIVE,
        handle=None,
        started_at=datetime.now(UTC),
        last_activity=datetime.now(UTC),
    )
    return parent


def _claim(session_id):
    from src.source_access.session_audience import claim_private

    claim_private(session_id, STARTER)


def _delegate(deleg, parent_id, slug, *, before_answer=None):
    from tests.test_agent_delegation import _drive_one_child_to_answer

    mgr = deleg["mgr"]

    async def _run():
        task = asyncio.create_task(
            mgr.handle_delegation(
                parent_id, target_slug=slug, message="from A", caller_user_id="u_s", caller_email="s@x.com"
            )
        )
        child = await _drive_child(mgr, parent_id, before_answer, _drive_one_child_to_answer)
        return await task, child

    return asyncio.run(_run())


async def _drive_child(mgr, parent_id, before_answer, drive):
    from tests.chat_fakes import _wait_until

    if before_answer is not None:
        await _wait_until(lambda: any(live.chat_id != parent_id for live in mgr.list_live()))
        child = next(live for live in mgr.list_live() if live.chat_id != parent_id)
        await asyncio.to_thread(before_answer, child.chat_id)
    return await drive(mgr, parent_id, "rows from B")


def test_a_private_session_delegates_to_the_starters_own_agent_into_a_private_child(deleg):
    parent = _live_parent(deleg, surface=Surface.WEB)
    _claim(parent.id)
    result, child = _delegate(deleg, parent.id, "mine")
    assert result["status"] == "ok", result
    assert result["answer"] == "rows from B"
    stored = deleg["repo"].get_session(child.chat_id)
    assert stored.private_since is not None
    assert stored.delegated_from == parent.id
    _claim(child.chat_id)


def test_a_private_session_cannot_delegate_to_someone_elses_agent(deleg):
    parent = _live_parent(deleg, surface=Surface.WEB)
    _claim(parent.id)
    mgr = deleg["mgr"]

    async def _run():
        return await mgr.handle_delegation(
            parent.id, target_slug="their helper", message="from A", caller_user_id="u_s", caller_email="s@x.com"
        )

    result = asyncio.run(_run())
    assert result["status"] == "denied"
    assert result["reason"] == "session_private"
    assert result["answer"] is None
    assert "your own agents" in result["message"]
    assert [live.chat_id for live in mgr.list_live()] == [parent.id]
    with deleg["engine"].connect() as conn:
        children = conn.execute(
            sa.text("SELECT count(*) FROM chat_sessions WHERE delegated_from = :p"), {"p": parent.id}
        ).scalar()
    assert children == 0
    assert deleg["audits"][-1]["details"]["reason"] == "session_private"


def test_a_child_under_a_parent_on_someone_elses_agent_cannot_read_as_the_starter(deleg):
    parent = _live_parent(deleg, surface=Surface.API, agent_id="ag_shared")
    result, child = _delegate(deleg, parent.id, "mine")
    assert result["status"] == "ok", result
    stored = deleg["repo"].get_session(child.chat_id)
    assert stored.private_since is None
    assert stored.delegated_from == parent.id
    with pytest.raises(SourceAccessRefusal) as exc:
        _claim(child.chat_id)
    assert exc.value.reason == "session_not_private"
    assert deleg["repo"].get_session(parent.id).private_since is None


def test_an_answer_from_a_private_child_never_reaches_a_parent_that_is_not_private(deleg):
    parent = _live_parent(deleg, surface=Surface.API, agent_id="ag_shared")

    def _child_goes_private(child_id):
        with deleg["engine"].begin() as conn:
            conn.execute(sa.text("UPDATE chat_sessions SET private_since = now() WHERE id = :id"), {"id": child_id})

    result, _child = _delegate(deleg, parent.id, "mine", before_answer=_child_goes_private)
    assert result["status"] == "denied", result
    assert result["reason"] == "session_not_private"
    assert result["answer"] is None
