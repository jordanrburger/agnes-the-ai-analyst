"""An agent's own MCP credential fails closed (autonomous-coding-agents §A).

When the agent holds a credential for a source that cannot be read — a
ciphertext bound to another row, an undecryptable value, or a lookup that
errors — the forward must fail under the agent's identity. Falling through to
the user/shared chain would let an unattended agent act upstream as its owner.
"""

from __future__ import annotations

import pytest

from src import agent_credentials as ac
from src.repositories import RequiresPostgresBackend

_SOURCE = {"id": "src_gh", "name": "github", "scope": "shared", "auth_method": "bearer", "transport": "http"}


class _Repo:
    def __init__(self, *, secret=None, row=None, error=None):
        self.secret, self.row, self.error = secret, row, error

    def get_secret(self, agent_id, kind, ref):
        if self.error:
            raise self.error
        return self.secret

    def get(self, agent_id, kind, ref):
        return self.row


def _use(monkeypatch, repo):
    import src.repositories as repos

    monkeypatch.setattr(repos, "agent_credentials_repo", lambda: repo)


def test_a_readable_credential_is_returned(monkeypatch):
    _use(monkeypatch, _Repo(secret="agent-token", row={"kind": "mcp_source"}))
    assert ac.agent_mcp_credential("ag_1", "src_gh") == "agent-token"


def test_no_binding_is_none_and_the_regular_chain_runs(monkeypatch):
    _use(monkeypatch, _Repo(secret=None, row=None))
    assert ac.agent_mcp_credential("ag_1", "src_gh") is None


def test_a_binding_that_cannot_be_read_raises(monkeypatch):
    _use(monkeypatch, _Repo(secret=None, row={"kind": "mcp_source"}))
    with pytest.raises(ac.AgentCredentialUnavailable):
        ac.agent_mcp_credential("ag_1", "src_gh")


def test_a_failed_lookup_raises(monkeypatch):
    _use(monkeypatch, _Repo(error=RuntimeError("db down")))
    with pytest.raises(ac.AgentCredentialUnavailable):
        ac.agent_mcp_credential("ag_1", "src_gh")


def test_the_duckdb_backend_is_no_credential(monkeypatch):
    _use(monkeypatch, _Repo(error=RequiresPostgresBackend("agent_credentials")))
    assert ac.agent_mcp_credential("ag_1", "src_gh") is None


def test_the_forward_never_falls_back_to_the_owners_shared_credential(monkeypatch):
    from connectors.mcp import client

    _use(monkeypatch, _Repo(secret=None, row={"kind": "mcp_source"}))
    import src.repositories as repos

    class _Shared:
        def get(self, source_id):
            return "OWNER-SHARED-TOKEN"

    monkeypatch.setattr(repos, "shared_secrets_repo", lambda: _Shared())
    with pytest.raises(ac.AgentCredentialUnavailable):
        client.resolve_source_credential(_SOURCE, caller_user_id="u_owner", caller_agent_id="ag_1")
    # The audit label names the agent's credential, never the owner's.
    assert client.credential_origin(_SOURCE, caller_user_id="u_owner", caller_agent_id="ag_1") == "agent"


def test_without_an_agent_the_shared_chain_is_unchanged(monkeypatch):
    import src.repositories as repos
    from connectors.mcp import client

    class _Shared:
        def get(self, source_id):
            return "shared-token"

    monkeypatch.setattr(repos, "shared_secrets_repo", lambda: _Shared())
    assert client.resolve_source_credential(_SOURCE, caller_user_id="u_owner") == ("shared-token", "shared")


_OAUTH_SOURCE = {**_SOURCE, "auth_method": "oauth"}


def _owner_oauth_must_not_be_used(monkeypatch):
    from connectors.mcp import client

    async def _owner_token(source, caller_user_id):
        raise AssertionError("an agent with its own credential must never ride its owner's OAuth token")

    monkeypatch.setattr(client, "_resolve_oauth_access_token", _owner_token)
    return client


def test_an_oauth_source_uses_the_agents_own_credential(monkeypatch):
    import asyncio

    client = _owner_oauth_must_not_be_used(monkeypatch)
    _use(monkeypatch, _Repo(secret="agent-token", row={"kind": "mcp_source"}))
    headers = asyncio.run(
        client._resolve_http_headers_async(_OAUTH_SOURCE, caller_user_id="u_owner", caller_agent_id="ag_1")
    )
    assert headers == {"Authorization": "Bearer agent-token"}
    assert client.credential_origin(_OAUTH_SOURCE, caller_user_id="u_owner", caller_agent_id="ag_1") == "agent"


def test_an_oauth_source_with_an_unreadable_agent_credential_fails_closed(monkeypatch):
    import asyncio

    client = _owner_oauth_must_not_be_used(monkeypatch)
    _use(monkeypatch, _Repo(secret=None, row={"kind": "mcp_source"}))
    with pytest.raises(ac.AgentCredentialUnavailable):
        asyncio.run(client._resolve_http_headers_async(_OAUTH_SOURCE, caller_user_id="u_owner", caller_agent_id="ag_1"))
    assert client.credential_origin(_OAUTH_SOURCE, caller_user_id="u_owner", caller_agent_id="ag_1") == "agent"


def test_an_oauth_source_without_an_agent_binding_keeps_the_callers_token(monkeypatch):
    import asyncio

    from connectors.mcp import client

    async def _owner_token(source, caller_user_id):
        return "user-oauth"

    monkeypatch.setattr(client, "_resolve_oauth_access_token", _owner_token)
    _use(monkeypatch, _Repo(secret=None, row=None))
    headers = asyncio.run(
        client._resolve_http_headers_async(_OAUTH_SOURCE, caller_user_id="u1", caller_agent_id="ag_1")
    )
    assert headers == {"Authorization": "Bearer user-oauth"}
