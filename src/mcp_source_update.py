from __future__ import annotations

import asyncio
from collections.abc import Callable
from typing import Any, TypeVar

from src.agent_credentials import BINDING_MCP_SOURCE
from src.repositories.mcp_sources import source_target_changed

T = TypeVar("T")

PURGED_SECRETS = "vault_secrets"
PURGED_OAUTH = "oauth_client_and_tokens"
PURGED_AGENT_CREDENTIALS = "agent_credentials"


class McpSourceGone(LookupError):
    pass


class McpSourceChanged(RuntimeError):
    pass


def require_unchanged_source(seen: dict[str, Any], current: dict[str, Any] | None) -> None:
    if current is None:
        raise McpSourceGone(str(seen.get("id")))
    if source_target_changed(seen, current):
        raise McpSourceChanged(str(seen.get("id")))


async def run_source_write(write: Callable[..., T], *args: Any, **kwargs: Any) -> T:
    from src.repositories import use_pg

    if use_pg():
        return await asyncio.to_thread(write, *args, **kwargs)
    return write(*args, **kwargs)


def _missed_update(sources: Any, source_id: str) -> Exception:
    return McpSourceChanged(source_id) if sources.get(source_id) is not None else McpSourceGone(source_id)


def _write_then_purge_in_transaction(
    fields: dict[str, Any],
    *,
    expected_updated_at: Any,
    purge_secrets: bool,
    purge_oauth: bool,
    drop_agent_credentials: bool,
) -> list[str]:
    from src.repositories import (
        agent_credentials_repo,
        mcp_oauth_flows_repo,
        mcp_source_oauth_clients_repo,
        mcp_sources_repo,
        mcp_user_oauth_tokens_repo,
        per_user_secrets_repo,
        shared_secrets_repo,
    )

    source_id = fields["id"]
    sources = mcp_sources_repo()
    credentials = agent_credentials_repo()
    purged: list[str] = []
    with credentials.begin() as conn:
        if not sources.update(**fields, expected_updated_at=expected_updated_at, conn=conn):
            raise _missed_update(sources, source_id)
        if purge_secrets:
            shared_secrets_repo().delete(source_id, conn=conn)
            per_user_secrets_repo().delete_for_source(source_id, conn=conn)
            purged.append(PURGED_SECRETS)
        if purge_oauth:
            mcp_user_oauth_tokens_repo().delete_for_source(source_id, conn=conn)
            mcp_oauth_flows_repo().delete_for_source(source_id, conn=conn)
            mcp_source_oauth_clients_repo().delete(source_id, conn=conn)
            purged.append(PURGED_OAUTH)
        if drop_agent_credentials and credentials.delete_for_binding(BINDING_MCP_SOURCE, source_id, conn=conn):
            purged.append(PURGED_AGENT_CREDENTIALS)
    return purged


def _purge_then_write(
    fields: dict[str, Any],
    *,
    expected_updated_at: Any,
    purge_secrets: bool,
    purge_oauth: bool,
    drop_agent_credentials: bool,
) -> list[str]:
    from src.repositories import (
        mcp_oauth_flows_repo,
        mcp_source_oauth_clients_repo,
        mcp_sources_repo,
        mcp_user_oauth_tokens_repo,
        per_user_secrets_repo,
        shared_secrets_repo,
    )

    source_id = fields["id"]
    sources = mcp_sources_repo()
    current = sources.get(source_id)
    if current is None:
        raise McpSourceGone(source_id)
    if expected_updated_at is not None and current.get("updated_at") != expected_updated_at:
        raise McpSourceChanged(source_id)
    purged: list[str] = []
    if purge_secrets:
        shared_secrets_repo().delete(source_id)
        per_user_secrets_repo().delete_for_source(source_id)
        purged.append(PURGED_SECRETS)
    if purge_oauth:
        mcp_user_oauth_tokens_repo().delete_for_source(source_id)
        mcp_oauth_flows_repo().delete_for_source(source_id)
        mcp_source_oauth_clients_repo().delete(source_id)
        purged.append(PURGED_OAUTH)
    if not sources.update(**fields, expected_updated_at=expected_updated_at):
        raise _missed_update(sources, source_id)
    return purged


async def apply_mcp_source_update(
    fields: dict[str, Any],
    *,
    expected_updated_at: Any,
    purge_secrets: bool,
    purge_oauth: bool,
    drop_agent_credentials: bool,
) -> list[str]:
    from src.repositories import use_pg

    return await run_source_write(
        _write_then_purge_in_transaction if use_pg() else _purge_then_write,
        fields,
        expected_updated_at=expected_updated_at,
        purge_secrets=purge_secrets,
        purge_oauth=purge_oauth,
        drop_agent_credentials=drop_agent_credentials,
    )
