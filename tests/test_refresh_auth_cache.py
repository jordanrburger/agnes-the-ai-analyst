from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from types import SimpleNamespace

from mcp import types

from connectors.mcp import client
from connectors.mcp.bounded_session import BoundedClientSession
from src import refresh_auth_cache
from src.refresh_auth_cache import refresh_cached, refresh_scope


def _person(user_id: str, **extra) -> dict:
    return {"id": user_id, "email": f"{user_id}@example.com", "kind": "person", **extra}


def _counting():
    reads: list[int] = []

    def read() -> dict:
        reads.append(1)
        return {"read": len(reads)}

    return reads, read


def test_a_refresh_never_serves_one_persons_authorization_rows_to_another_principal():
    reads, read = _counting()
    with refresh_scope(_person("u1")):
        first = refresh_cached(("row", "u1"), read, principal="u1")
        again = refresh_cached(("row", "u1"), read, principal="u1")
        asked_for_another = refresh_cached(("row", "u1"), read, principal="u2")
        with refresh_scope(_person("u2")):
            inside_another = refresh_cached(("row", "u1"), read, principal="u1")
        with refresh_scope(_person("u1", pat_kind="agent_pat")):
            agent_token = refresh_cached(("row", "u1"), read, principal="u1")
    assert first == again == {"read": 1}
    assert (asked_for_another, inside_another, agent_token) == ({"read": 2}, {"read": 3}, {"read": 4})
    with refresh_scope(_person("u1", pat_kind="agent_pat")):
        refresh_cached(("row", "u1"), read, principal="u1")
        refresh_cached(("row", "u1"), read, principal="u1")
    assert len(reads) == 6


def test_nothing_is_reused_after_ten_minutes_or_once_the_refresh_ends(monkeypatch):
    now = [1000.0]
    monkeypatch.setattr(refresh_auth_cache, "time", SimpleNamespace(monotonic=lambda: now[0]))
    reads, read = _counting()
    with refresh_scope(_person("u1")):
        store = refresh_auth_cache._store.get()
        refresh_cached("shared", read)
        now[0] += refresh_auth_cache.MAX_AGE_S - 1
        assert refresh_cached("shared", read) == {"read": 1}
        now[0] += 1
        assert refresh_cached("shared", read) == {"read": 2}
        assert refresh_cached("shared", read) == {"read": 3}
    assert store is not None
    with refresh_scope(_person("u1")):
        refresh_cached("shared", read)
    now[0] = 0.0
    assert store.lookup(("refresh_auth", "shared"), read) == {"read": 5}
    assert store.lookup(("refresh_auth", "shared"), read) == {"read": 6}
    assert refresh_cached("shared", read) == {"read": 7}
    assert refresh_cached("shared", read) == {"read": 8}


def test_a_readers_table_access_is_computed_once_per_refresh_and_never_across_modes_or_principals(monkeypatch):
    from app import instance_config
    from app.auth import elevation, super_admin
    from app.auth.session_principal import AgentPrincipal
    from src.source_access.principal import READ_ACTOR_KEY

    mode = {"paused": False, "admin": False, "private": True}
    monkeypatch.setattr(elevation, "elevation_paused", lambda user_id=None: mode["paused"])
    monkeypatch.setattr(elevation, "admin_reach", lambda subject, conn=None: mode["admin"])
    monkeypatch.setattr(super_admin, "user_reaches_private_content", lambda user_id, conn=None: mode["private"])
    monkeypatch.setattr(instance_config, "get_stack_auto_membership", lambda: True)
    reads: list[int] = []

    def compute() -> list[str]:
        reads.append(1)
        return [f"t{len(reads)}"]

    def tables(user) -> list[str]:
        return refresh_auth_cache.reader_stack_tables(user, None, compute)

    reader = _person("u1")
    viewed_as = _person("u1", **{READ_ACTOR_KEY: {"actor_user_id": "u9", "subject_user_id": "u1"}})
    agent = AgentPrincipal(
        session_id="s1", agent_id="a1", owner_user_id="u1", owner_email="u1@example.com", intersection={}
    )
    with refresh_scope(reader):
        tables(reader).append("mutated")
        assert tables(reader) == tables(reader) == ["t1"]
        assert tables(_person("u1", credential_surface="stack")) == ["t2"]
        for flag in ("paused", "admin", "private"):
            mode[flag] = not mode[flag]
            assert tables(reader) == [f"t{len(reads)}"]
            mode[flag] = not mode[flag]
        assert len(reads) == 5
        for other in (viewed_as, _person("u2"), _person("u1", pat_kind="agent_pat"), agent, agent):
            tables(other)
        with refresh_auth_cache.without_refresh_cache():
            tables(reader)
        assert len(reads) == 11
        assert tables(reader) == ["t1"]
    tables(reader)
    assert len(reads) == 12


class _ListingSession(BoundedClientSession):
    def __init__(self, listings: list[int]) -> None:
        self._tool_output_schemas = {}
        self._listings = listings

    async def list_tools(self):
        self._listings.append(1)
        self._tool_output_schemas = {"probe": None}


def test_a_refresh_lists_tools_once_per_caller_and_credential(monkeypatch):
    listings: list[int] = []
    headers = {"Authorization": "Bearer one"}

    async def resolved(source, **_):
        return dict(headers)

    @asynccontextmanager
    async def opened(transport, url, sent, probe):
        yield _ListingSession(listings)

    monkeypatch.setattr(client, "_resolve_http_headers_async", resolved)
    monkeypatch.setattr(client, "_open_remote", opened)
    monkeypatch.setattr("src.wallet.access_classify.refuse_purchased_source", lambda source: None)
    monkeypatch.setattr("app.api.mcp_policy.enforce_source_url_runtime_policy", lambda source: None)
    source = {"id": "crm", "transport": "http", "url": "https://mcp.example.com/mcp", "scope": "per_user"}

    async def call(user_id: str) -> None:
        async with client._open_session(source, caller_user_id=user_id) as session:
            await session.validate_tool_result("probe", types.CallToolResult(content=[]))

    def calls(*user_ids: str) -> int:
        before = len(listings)
        for user_id in user_ids:
            asyncio.run(call(user_id))
        return len(listings) - before

    assert calls("u1", "u1") == 2
    with refresh_scope(_person("u1")):
        assert calls("u1", "u1") == 1
        assert calls("u2") == 1
        headers["Authorization"] = "Bearer two"
        assert calls("u1", "u1") == 1
    assert calls("u1") == 1
