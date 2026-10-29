"""Agent credential resolution at the MCP forward seam (§A "Resolution").

The behavioural change of the agent credential vault: when a forward runs on
behalf of an agent that holds its own credential for the source, the
upstream sees THAT credential — regardless of the source's scope — and
otherwise the pre-existing user / shared / env chain runs unchanged.

Repository reads are monkeypatched so this file needs no database; the
Postgres round trip is covered by tests/db_pg/test_agent_credentials_pg.py
and tests/db_pg/test_agent_credentials_api.py.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

import src.repositories as repos
from app.auth.session_principal import AgentPrincipal


class _AgentCreds:
    def __init__(self, table: dict | None = None, *, raises: Exception | None = None):
        self.table = table or {}
        self.raises = raises

    def get_secret(self, agent_id, kind, ref):
        if self.raises is not None:
            raise self.raises
        return self.table.get((agent_id, kind, ref))

    def get(self, agent_id, kind, ref):
        # Metadata read: a row exists exactly when a value was stored.
        return {"kind": kind, "ref": ref} if (agent_id, kind, ref) in self.table else None


class _PerUser:
    def __init__(self, table: dict | None = None):
        self.table = table or {}

    def get(self, source_id, user_id):
        return self.table.get((source_id, user_id))


class _Shared:
    def __init__(self, table: dict | None = None):
        self.table = table or {}

    def get(self, source_id):
        return self.table.get(source_id)


@pytest.fixture
def vault(monkeypatch):
    state = SimpleNamespace(agent=_AgentCreds(), per_user=_PerUser(), shared=_Shared())
    monkeypatch.setattr(repos, "agent_credentials_repo", lambda: state.agent)
    monkeypatch.setattr(repos, "per_user_secrets_repo", lambda: state.per_user)
    monkeypatch.setattr(repos, "shared_secrets_repo", lambda: state.shared)
    return state


def _source(scope="shared", auth_method="bearer", **kw):
    return {"id": "src_x", "name": "X", "scope": scope, "auth_method": auth_method, "transport": "http", **kw}


class TestClientLookup:
    def test_agent_credential_wins_on_a_shared_source(self, vault):
        from connectors.mcp.client import _build_http_headers

        vault.agent.table[("ag_1", "mcp_source", "src_x")] = "agent-tok"
        vault.shared.table["src_x"] = "shared-tok"
        headers = _build_http_headers(_source("shared"), caller_user_id="u_owner", caller_agent_id="ag_1")
        assert headers == {"Authorization": "Bearer agent-tok"}

    def test_agent_credential_wins_on_a_per_user_source(self, vault):
        from connectors.mcp.client import _build_http_headers

        vault.agent.table[("ag_1", "mcp_source", "src_x")] = "agent-tok"
        vault.per_user.table[("src_x", "u_owner")] = "owner-tok"
        headers = _build_http_headers(_source("per_user"), caller_user_id="u_owner", caller_agent_id="ag_1")
        assert headers == {"Authorization": "Bearer agent-tok"}

    def test_without_an_agent_the_owner_token_is_used(self, vault):
        from connectors.mcp.client import _build_http_headers

        vault.agent.table[("ag_1", "mcp_source", "src_x")] = "agent-tok"
        vault.per_user.table[("src_x", "u_owner")] = "owner-tok"
        headers = _build_http_headers(_source("per_user"), caller_user_id="u_owner")
        assert headers == {"Authorization": "Bearer owner-tok"}

    def test_an_agent_without_a_credential_falls_through_unchanged(self, vault):
        from connectors.mcp.client import _build_http_headers

        vault.per_user.table[("src_x", "u_owner")] = "owner-tok"
        headers = _build_http_headers(_source("per_user"), caller_user_id="u_owner", caller_agent_id="ag_1")
        assert headers == {"Authorization": "Bearer owner-tok"}

    def test_another_agents_credential_is_never_used(self, vault):
        from connectors.mcp.client import _build_http_headers

        vault.agent.table[("ag_2", "mcp_source", "src_x")] = "other-agent-tok"
        vault.shared.table["src_x"] = "shared-tok"
        headers = _build_http_headers(_source("shared"), caller_user_id="u_owner", caller_agent_id="ag_1")
        assert headers == {"Authorization": "Bearer shared-tok"}

    def test_duckdb_backend_falls_through_to_the_chain(self, vault):
        from connectors.mcp.client import _build_http_headers

        vault.agent = _AgentCreds(raises=repos.RequiresPostgresBackend("agent_credentials"))
        vault.shared.table["src_x"] = "shared-tok"
        headers = _build_http_headers(_source("shared"), caller_user_id="u_owner", caller_agent_id="ag_1")
        assert headers == {"Authorization": "Bearer shared-tok"}

    def test_basic_auth_encodes_the_agent_credential(self, vault):
        import base64

        from connectors.mcp.client import _build_http_headers

        vault.agent.table[("ag_1", "mcp_source", "src_x")] = "bot:pw"
        headers = _build_http_headers(_source("shared", "basic"), caller_user_id="u", caller_agent_id="ag_1")
        assert headers == {"Authorization": "Basic " + base64.b64encode(b"bot:pw").decode()}

    @pytest.mark.parametrize(
        ("setup", "kwargs", "expected"),
        [
            ({"agent": "a"}, {"caller_user_id": "u_owner", "caller_agent_id": "ag_1"}, "agent"),
            ({"user": "u"}, {"caller_user_id": "u_owner", "caller_agent_id": "ag_1"}, "user"),
            ({"shared": "s"}, {"caller_user_id": None, "caller_agent_id": None}, "shared"),
            ({}, {"caller_user_id": None, "caller_agent_id": None}, "none"),
        ],
    )
    def test_credential_origin(self, vault, setup, kwargs, expected):
        from connectors.mcp.client import credential_origin

        if "agent" in setup:
            vault.agent.table[("ag_1", "mcp_source", "src_x")] = setup["agent"]
        if "user" in setup:
            vault.per_user.table[("src_x", "u_owner")] = setup["user"]
        if "shared" in setup:
            vault.shared.table["src_x"] = setup["shared"]
        scope = "per_user" if "user" in setup else "shared"
        assert credential_origin(_source(scope), **kwargs) == expected

    def test_credential_origin_env(self, vault, monkeypatch):
        from connectors.mcp.client import credential_origin

        monkeypatch.setenv("X_TOKEN_FOR_TEST", "e")
        assert credential_origin(_source("shared", auth_secret_env="X_TOKEN_FOR_TEST")) == "env"

    def test_credential_origin_for_an_unauthenticated_source(self, vault):
        from connectors.mcp.client import credential_origin

        vault.agent.table[("ag_1", "mcp_source", "src_x")] = "a"
        assert credential_origin(_source("shared", "none"), caller_agent_id="ag_1") == "none"


class TestPerUserEnforcement:
    def test_an_agent_credential_satisfies_a_per_user_source(self, vault):
        from app.api.mcp_policy import enforce_per_user_credential

        vault.agent.table[("ag_1", "mcp_source", "src_x")] = "agent-tok"
        assert enforce_per_user_credential(_source("per_user"), "u_owner", agent_id="ag_1") is None

    def test_without_an_agent_credential_it_still_fails_closed(self, vault):
        from app.api.mcp_policy import PerUserCredentialMissing, enforce_per_user_credential

        with pytest.raises(PerUserCredentialMissing):
            enforce_per_user_credential(_source("per_user"), "u_owner", agent_id="ag_1")

    def test_positional_callers_are_unchanged(self, vault):
        from app.api.mcp_policy import PerUserCredentialMissing, enforce_per_user_credential

        vault.agent.table[("ag_1", "mcp_source", "src_x")] = "agent-tok"
        with pytest.raises(PerUserCredentialMissing):
            enforce_per_user_credential(_source("per_user"), "u_owner")

    def test_an_oauth_source_is_not_satisfied_by_an_agent_credential(self, vault, monkeypatch):
        import app.api.mcp_policy as policy

        vault.agent.table[("ag_1", "mcp_source", "src_x")] = "agent-tok"
        monkeypatch.setattr(policy, "_oauth_credential_missing", lambda sid, uid: True)
        with pytest.raises(policy.PerUserCredentialMissing):
            policy.enforce_per_user_credential(_source("per_user", "oauth"), "u_owner", agent_id="ag_1")


class _Sessions:
    def __init__(self, sessions: dict):
        self.sessions = sessions

    def get_session(self, sid):
        return self.sessions.get(sid)


class _Agents:
    def __init__(self, agents: dict):
        self.agents = agents

    def get_by_id(self, aid, include_managed=False):
        return self.agents.get(aid)


@pytest.fixture
def sessions(monkeypatch):
    state = SimpleNamespace(
        sessions=_Sessions(
            {
                "cs_own": SimpleNamespace(agent_id="ag_1", is_co_session=False),
                "cs_none": SimpleNamespace(agent_id=None, is_co_session=False),
                "cs_co": SimpleNamespace(agent_id="ag_1", is_co_session=True),
                "cs_dead": SimpleNamespace(agent_id="ag_dead", is_co_session=False),
            }
        ),
        agents=_Agents(
            {
                "ag_1": {"id": "ag_1", "owner_user_id": "u_owner", "deleted_at": None},
                "ag_dead": {"id": "ag_dead", "owner_user_id": "u_owner", "deleted_at": "2026-09-01"},
            }
        ),
    )
    monkeypatch.setattr(repos, "chat_session_repo", lambda: state.sessions)
    monkeypatch.setattr(repos, "agents_repo", lambda: state.agents)
    return state


class TestCredentialAgentId:
    def test_an_agent_principal_is_its_agent(self, sessions):
        from app.api.mcp_policy import credential_agent_id

        p = AgentPrincipal(
            session_id="cs_x", agent_id="ag_9", owner_user_id="u_owner", owner_email="o@x", intersection={}
        )
        assert credential_agent_id(p) == "ag_9"

    def test_owner_jwt_with_a_session_of_their_own_agent(self, sessions):
        from app.api.mcp_policy import credential_agent_id

        assert credential_agent_id({"id": "u_owner"}, chat_session_id="cs_own") == "ag_1"
        assert credential_agent_id("u_owner", chat_session_id="cs_own") == "ag_1"

    def test_a_user_who_does_not_own_the_agent_gets_nothing(self, sessions):
        from app.api.mcp_policy import credential_agent_id

        assert credential_agent_id({"id": "u_someone"}, chat_session_id="cs_own") is None

    @pytest.mark.parametrize("sid", [None, "cs_none", "cs_co", "cs_dead", "cs_missing"])
    def test_no_agent_resolved(self, sessions, sid):
        from app.api.mcp_policy import credential_agent_id

        assert credential_agent_id({"id": "u_owner"}, chat_session_id=sid) is None

    def test_no_caller(self, sessions):
        from app.api.mcp_policy import credential_agent_id

        assert credential_agent_id(None, chat_session_id="cs_own") is None


class _Access:
    def __init__(self, token: str) -> None:
        self.token = token


class TestStreamableTransportAgent:
    """The kai engine bridge (/api/kai/mcp) mints an owner JWT carrying a
    chat_session_id claim for a passthrough agent; the Streamable transport
    resolves the agent from it through the same helper as REST."""

    def test_owner_token_with_a_session_claim_resolves_the_agent(self, sessions, monkeypatch):
        pytest.importorskip("mcp", reason="mcp SDK not installed")
        import app.api.mcp_streamable as ms
        from app.auth.jwt import create_access_token

        token = create_access_token(
            "u_owner", "o@x.test", extra_claims={"scope": "mcp-oauth", "chat_session_id": "cs_own"}
        )
        monkeypatch.setattr(ms, "get_access_token", lambda: _Access(token))
        assert ms._current_caller_agent_id() == "ag_1"

    def test_plain_client_token_resolves_no_agent(self, sessions, monkeypatch):
        pytest.importorskip("mcp", reason="mcp SDK not installed")
        import app.api.mcp_streamable as ms
        from app.auth.jwt import create_access_token

        monkeypatch.setattr(ms, "get_access_token", lambda: _Access(create_access_token("u_owner", "o@x.test")))
        assert ms._current_caller_agent_id() is None

    def test_someone_elses_token_resolves_no_agent(self, sessions, monkeypatch):
        pytest.importorskip("mcp", reason="mcp SDK not installed")
        import app.api.mcp_streamable as ms
        from app.auth.jwt import create_access_token

        token = create_access_token("u_other", "x@x.test", extra_claims={"chat_session_id": "cs_own"})
        monkeypatch.setattr(ms, "get_access_token", lambda: _Access(token))
        assert ms._current_caller_agent_id() is None
