from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from datetime import timedelta
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import pytest
import sqlalchemy as sa

pytest.importorskip("mcp", reason="mcp SDK not installed")

from connectors.mcp import client as mcp_client
from tests.db_pg._schema_replay import migrate_to_head

REPO_ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture
def repo(pg_engine, monkeypatch):
    from alembic.config import Config

    cfg = Config(str(REPO_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(REPO_ROOT / "migrations"))
    cfg.attributes["sqlalchemy.url"] = str(pg_engine.url)
    migrate_to_head(cfg)
    from cryptography.fernet import Fernet

    monkeypatch.setenv("AGNES_VAULT_KEY", Fernet.generate_key().decode())
    monkeypatch.setattr("src.repositories.use_pg", lambda: True)
    monkeypatch.setattr("src.repositories._pg_engine", lambda: pg_engine)

    from src.repositories.wallet_access_pg import WalletAccessPgRepository

    return WalletAccessPgRepository(pg_engine)


def _open_access(repo, key="k1"):
    cred, _ = repo.open_operation(
        adapter="apify",
        buying_agent_id="a1",
        funding_user_id="u1",
        idempotency_key=key,
        fingerprint="f1",
        amount_atomic=1_000_000,
        share_everyone=False,
        group_ids=[],
        renew_access_id=None,
        lease_s=120,
        lifetime=timedelta(days=14),
    )
    return repo.get_access(cred["access_id"])["mcp_source_id"]


class _Spies:
    def __init__(self, monkeypatch):
        self.calls: list[str] = []
        spies = self

        def _cm(label, streams):
            @asynccontextmanager
            async def cm(*args, **kwargs):
                spies.calls.append(label)
                yield streams

            return cm

        session = MagicMock(name="session")
        session.initialize = AsyncMock()
        session_cm = MagicMock(name="session_cm")
        session_cm.__aenter__ = AsyncMock(return_value=session)
        session_cm.__aexit__ = AsyncMock(return_value=False)
        self.headers: list = []

        def _http(url, http_client=None, **kw):
            authorization = http_client.headers.get("Authorization") if http_client is not None else None
            spies.headers.append({"Authorization": authorization} if authorization else None)
            return _cm("http", (MagicMock(), MagicMock()))(url, http_client=http_client, **kw)

        def _agent_credential(agent_id, source_id):
            spies.calls.append("agent_credential")
            return "agent-secret-value"

        async def _oauth(source, *, caller_user_id=None, **kw):
            spies.calls.append("oauth")
            return "oauth-access-token"

        def _stdio_params(**kw):
            spies.calls.append("stdio_params")
            return MagicMock()

        monkeypatch.setattr(mcp_client, "streamable_http_client", _http)
        monkeypatch.setattr(mcp_client, "sse_client", _cm("sse", (MagicMock(), MagicMock())))
        monkeypatch.setattr(mcp_client, "stdio_client", _cm("stdio", (MagicMock(), MagicMock())))
        monkeypatch.setattr(mcp_client, "StdioServerParameters", _stdio_params)
        monkeypatch.setattr(mcp_client, "BoundedClientSession", MagicMock(return_value=session_cm))
        monkeypatch.setattr(mcp_client, "_resolve_oauth_access_token", _oauth)
        monkeypatch.setattr("src.agent_credentials.agent_mcp_credential", _agent_credential)
        monkeypatch.setattr("app.api.mcp_policy.enforce_source_url_runtime_policy", lambda source: None)
        monkeypatch.setenv("AGNES_MCP_SESSION_POOL", "0")


def _shapes(source_id):
    return [
        {"id": source_id, "transport": "stdio", "command": "upstream", "auth_secret_env": "UPSTREAM_TOKEN"},
        {
            "id": source_id,
            "transport": "http",
            "url": "https://mcp.example.com/mcp",
            "auth_method": "bearer",
            "auth_secret_env": "UPSTREAM_TOKEN",
        },
        {
            "id": source_id,
            "transport": "sse",
            "url": "https://mcp.example.com/sse",
            "auth_method": "bearer",
            "auth_secret_env": "UPSTREAM_TOKEN",
        },
        {"id": source_id, "transport": "http", "url": "https://mcp.example.com/mcp", "auth_method": "oauth"},
        {
            "id": source_id,
            "transport": "http",
            "url": "https://mcp.example.com/mcp",
            "auth_method": "bearer",
            "_preview_secret": "preview-secret-value",
        },
        {
            "id": source_id,
            "transport": "http",
            "url": "https://mcp.example.com/mcp",
            "auth_method": "bearer",
            "scope": "per_user",
            "auth_secret_env": "UPSTREAM_TOKEN",
        },
    ]


def _drive(source, **kw):
    async def run():
        async with mcp_client._open_session(source, **kw):
            pass

    asyncio.run(run())


def test_generic_dispatch_refuses_purchased_source(repo, monkeypatch):
    from src.repositories import per_user_secrets_repo, shared_secrets_repo
    from src.wallet.access_classify import PurchasedSourceRequiresExecutor, is_purchased_source

    source_id = _open_access(repo)
    shared_secrets_repo().upsert(source_id, "shared-secret-value")
    per_user_secrets_repo().upsert(source_id, "u1", "user-secret-value")
    monkeypatch.setenv("UPSTREAM_TOKEN", "env-secret-value")
    spies = _Spies(monkeypatch)

    assert is_purchased_source(source_id) is True
    for source in _shapes(source_id):
        for caller in ({}, {"caller_user_id": "u1"}, {"caller_agent_id": "a1", "caller_user_id": "u1"}):
            with pytest.raises(PurchasedSourceRequiresExecutor):
                _drive(source, **caller)
            with pytest.raises(PurchasedSourceRequiresExecutor):
                mcp_client.resolve_source_credential(source, **caller)
            with pytest.raises(PurchasedSourceRequiresExecutor):
                mcp_client.credential_origin(source, **caller)
            with pytest.raises(PurchasedSourceRequiresExecutor):
                asyncio.run(mcp_client.call_tool_async(source, "any", {}, **caller))
            with pytest.raises(PurchasedSourceRequiresExecutor):
                asyncio.run(mcp_client.list_tools_async(source, **caller))
    assert spies.calls == []


def test_classification_failure_refuses_generic_dispatch(repo, monkeypatch):
    from src.repositories import shared_secrets_repo
    from src.repositories.wallet_access_pg import WalletAccessPgRepository
    from src.wallet.access_classify import (
        SourceClassificationUnavailable,
        is_purchased_source,
        purchased_source_ids,
    )

    shared_secrets_repo().upsert("ordinary-src", "shared-secret-value")
    spies = _Spies(monkeypatch)

    def _down(*a, **kw):
        raise sa.exc.OperationalError("SELECT 1", {}, Exception("connection refused"))

    monkeypatch.setattr(WalletAccessPgRepository, "is_source_purchased", _down)
    monkeypatch.setattr(WalletAccessPgRepository, "purchased_source_ids", _down)

    with pytest.raises(SourceClassificationUnavailable):
        purchased_source_ids()
    with pytest.raises(SourceClassificationUnavailable):
        is_purchased_source("ordinary-src")
    for source in _shapes("ordinary-src"):
        with pytest.raises(SourceClassificationUnavailable):
            _drive(source, caller_agent_id="a1", caller_user_id="u1")
        with pytest.raises(SourceClassificationUnavailable):
            mcp_client.resolve_source_credential(source)
    assert spies.calls == []


def test_untyped_factory_failure_is_not_the_duckdb_condition(repo, monkeypatch):
    from src.wallet.access_classify import SourceClassificationUnavailable, is_purchased_source

    def _broken():
        raise KeyError("no repository")

    monkeypatch.setattr("src.wallet.access_classify.wallet_access_repo", _broken)
    with pytest.raises(SourceClassificationUnavailable):
        is_purchased_source("ordinary-src")


def test_source_classified_purchased_before_projection_exists(repo, pg_engine, monkeypatch):
    from src.repositories import mcp_sources_repo
    from src.wallet.access_classify import PurchasedSourceRequiresExecutor, purchased_source_ids

    source_id = _open_access(repo)
    assert repo.get_access(_access_id(pg_engine, source_id))["status"] == "provisioning"
    with pg_engine.begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO mcp_sources (id, name, transport, url, auth_method)"
                " VALUES (:id, :name, 'http', 'https://mcp.example.com/mcp', 'bearer')"
            ),
            {"id": source_id, "name": "hand-made"},
        )
    spies = _Spies(monkeypatch)

    assert source_id in purchased_source_ids()
    row = mcp_sources_repo().get(source_id)
    with pytest.raises(PurchasedSourceRequiresExecutor):
        _drive(row, caller_user_id="u1")
    assert spies.calls == []


def test_ordinary_source_on_postgres_unaffected(repo, monkeypatch):
    from src.repositories import shared_secrets_repo
    from src.wallet.access_classify import is_purchased_source

    _open_access(repo)
    shared_secrets_repo().upsert("ordinary-src", "shared-secret-value")
    spies = _Spies(monkeypatch)
    source = {
        "id": "ordinary-src",
        "transport": "http",
        "url": "https://mcp.example.com/mcp",
        "auth_method": "bearer",
    }

    assert is_purchased_source("ordinary-src") is False
    _drive(source)
    assert spies.calls == ["http"]
    assert spies.headers == [{"Authorization": "Bearer shared-secret-value"}]


def _access_id(engine, source_id):
    with engine.connect() as conn:
        return conn.execute(
            sa.text("SELECT id FROM purchased_access WHERE mcp_source_id = :s"), {"s": source_id}
        ).scalar_one()


def test_classification_read_does_not_block_the_event_loop(repo, monkeypatch):
    import time

    from src.repositories.wallet_access_pg import WalletAccessPgRepository
    from src.wallet.access_classify import PurchasedSourceRequiresExecutor

    source_id = _open_access(repo)
    real = WalletAccessPgRepository.is_source_purchased

    def _slow(self, mcp_source_id):
        time.sleep(0.5)
        return real(self, mcp_source_id)

    monkeypatch.setattr(WalletAccessPgRepository, "is_source_purchased", _slow)
    source = {"id": source_id, "transport": "http", "url": "https://mcp.example.com/mcp", "auth_method": "bearer"}

    async def run():
        ticks = 0

        async def ticker():
            nonlocal ticks
            while True:
                ticks += 1
                await asyncio.sleep(0.01)

        task = asyncio.create_task(ticker())
        await asyncio.sleep(0)
        with pytest.raises(PurchasedSourceRequiresExecutor):
            async with mcp_client._open_session(source):
                pass
        task.cancel()
        return ticks

    assert asyncio.run(run()) >= 10
