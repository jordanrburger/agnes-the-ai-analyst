from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from types import SimpleNamespace

import pytest

RTYPE = "marketplace_plugin"
RID = "acme/memo"


@pytest.fixture
def granted(seeded_app_both, monkeypatch):
    from app.auth import access
    from app.auth.group_sync import ensure_everyone_membership
    from src.repositories import resource_grants_repo, user_groups_repo

    group = user_groups_repo().get_by_name("Everyone")["id"]
    ensure_everyone_membership("analyst1", added_by="test")
    grant_id = resource_grants_repo().create(group_id=group, resource_type=RTYPE, resource_id=RID, assigned_by="t")
    calls = []
    repo_type = type(resource_grants_repo())
    real = repo_type.has_grant
    monkeypatch.setattr(
        repo_type, "has_grant", lambda self, *args, **kwargs: calls.append(1) or real(self, *args, **kwargs)
    )
    return SimpleNamespace(
        grant_id=grant_id,
        group=group,
        calls=calls,
        reaches=lambda: access.has_explicit_grant("analyst1", RTYPE, RID),
    )


def _scope(method: str = "GET"):
    from src.request_memo import read_memo_scope

    return asynccontextmanager(read_memo_scope)(SimpleNamespace(method=method))


def test_a_grant_changed_within_the_request_is_not_stale(granted):
    from src.repositories import resource_grants_repo

    async def run():
        async with _scope():
            assert granted.reaches() and granted.reaches()
            assert len(granted.calls) == 1
            resource_grants_repo().delete(granted.grant_id)
            assert granted.reaches() is False
            resource_grants_repo().create(group_id=granted.group, resource_type=RTYPE, resource_id=RID, assigned_by="t")
            assert granted.reaches() is True

    asyncio.run(run())


def test_nothing_is_remembered_by_a_mutating_request_or_after_the_scope_closes(granted):
    async def run():
        async with _scope("POST"):
            assert granted.reaches() and granted.reaches()
        assert len(granted.calls) == 2
        closed = asyncio.Event()

        async def outlives():
            await closed.wait()
            return granted.reaches() and granted.reaches()

        async with _scope():
            assert granted.reaches()
            task = asyncio.create_task(outlives())
            await asyncio.sleep(0)
        before = len(granted.calls)
        closed.set()
        assert await task
        assert len(granted.calls) == before + 2

    asyncio.run(run())


def test_a_remembered_admin_answer_does_not_reach_a_view_as_subject(granted):
    from app.auth import access, view_as

    ticket = view_as.ViewAsTicket(
        viewer_user_id="analyst1", viewer_email="v@test.com", target_user_id="admin1", target_email="admin@test.com"
    )

    async def run():
        async with _scope():
            assert access.can_access("admin1", RTYPE, "acme/ungranted") is True
            token = view_as.set_active_for_request(ticket)
            try:
                assert access.can_access("admin1", RTYPE, "acme/ungranted") is False
                assert access.has_explicit_grant("admin1", RTYPE, "acme/ungranted") is False
            finally:
                view_as.reset_for_request(token)

    asyncio.run(run())
