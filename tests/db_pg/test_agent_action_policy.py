from __future__ import annotations

import asyncio
import uuid
from unittest.mock import AsyncMock, patch

import pytest

pytest.importorskip("mcp", reason="mcp SDK not installed")


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture(autouse=True)
def _vault_key(monkeypatch):
    from cryptography.fernet import Fernet

    monkeypatch.setenv("AGNES_VAULT_KEY", Fernet.generate_key().decode())


def _client(backend, tmp_path, monkeypatch, pg_engine):
    from tests.db_pg._parity_sweep_util import build_seeded_client

    return build_seeded_client(backend, tmp_path, monkeypatch, pg_engine)


def _tool(tag: str, name: str = "create", *, mutating: bool = False, scope: str = "per_user") -> dict:
    from src.repositories import mcp_sources_repo, tool_registry_repo
    from src.repositories.tool_registry import PASSTHROUGH

    source_id = f"src_{tag}"
    mcp_sources_repo().upsert(
        id=source_id,
        name=f"Tracker {tag}",
        transport="http",
        url=f"https://{tag}.example.com/mcp",
        auth_method="bearer",
        scope=scope,
    )
    tool_id = f"{source_id}.{name}"
    tool_registry_repo().upsert(
        tool_id=tool_id,
        source_id=source_id,
        original_name=name,
        exposed_name=f"{name}_{tag}",
        mode=PASSTHROUGH,
        description="tool",
        mutating=mutating,
        read_only_hint=True if not mutating else None,
    )
    return {"source_id": source_id, "tool_id": tool_id}


def _person(role: str) -> dict:
    from src.repositories import users_repo

    uid = f"{role}_{uuid.uuid4().hex[:6]}"
    users_repo().create(id=uid, email=f"{uid}@test.com", name=role)
    return {"id": uid, "email": f"{uid}@test.com"}


def _grant_everyone(tool_ids: list[str], *people: dict) -> None:
    from src.repositories import tool_registry_repo, user_group_members_repo, user_groups_repo

    group = user_groups_repo().create(name=f"g-{uuid.uuid4().hex[:6]}", description="g")
    for person in people:
        user_group_members_repo().add_member(person["id"], group["id"], source="admin")
    for tool_id in tool_ids:
        tool_registry_repo().add_grant(tool_id, group["id"])


def _agent(owner: dict, policy: dict | None = None, *, selected: bool = False) -> str:
    from src.repositories import agent_action_policy_repo, agents_repo

    agent_id = str(uuid.uuid4())
    mode = "selected" if selected else "all"
    agents_repo().create(
        id=agent_id,
        owner_user_id=owner["id"],
        name="Template",
        slug=f"tpl-{uuid.uuid4().hex[:8]}",
        plugins_mode=mode,
        connections_mode="all",
        tables_mode=mode,
        memory_mode=mode,
    )
    if policy is not None:
        agent_action_policy_repo().replace(agent_id, policy, owner["id"])
    return agent_id


def _session(agent_id: str, reader: dict, *, action: bool):
    from app.chat.types import Surface
    from src.repositories import chat_session_repo

    extra = {"profile": "agent-action", "profile_context": {"agent_id": agent_id}} if action else {}
    return chat_session_repo().create_session(
        user_email=reader["email"], surface=Surface.API, agent_id=agent_id, **extra
    )


def _principal(session_id: str):
    from app.auth.access import mint_agent_session_jwt
    from app.auth.pat_resolver import resolve_token_to_user

    principal, reason = resolve_token_to_user(None, mint_agent_session_jwt(session_id))
    assert principal is not None, reason
    return principal


def _forward(tool: dict, principal, arguments: dict):
    from app.api.mcp.tools_generator import _forward_with_gates
    from connectors.mcp.client import ToolCallResult
    from src.repositories import mcp_sources_repo

    upstream = AsyncMock(return_value=ToolCallResult(text="ok", data=None, is_error=False))
    with patch("app.api.mcp.tools_generator.call_tool_async", new=upstream):
        asyncio.run(
            _forward_with_gates(
                source=mcp_sources_repo().get(tool["source_id"]),
                original_name=tool["tool_id"].split(".", 1)[1],
                arguments=arguments,
                caller=principal,
                tool_id=tool["tool_id"],
            )
        )
    return upstream


def _refusal(tool: dict, principal, arguments: dict) -> str:
    from app.api.mcp.tools_generator import PassthroughRefusal

    with pytest.raises(PassthroughRefusal) as raised:
        _forward(tool, principal, arguments)
    return str(raised.value)


class TestPolicyApi:
    def test_roundtrip_through_the_agent_api_and_cascade(self, tmp_path, monkeypatch, pg_engine):
        from src.repositories import agent_action_policy_repo

        client, token = _client("pg", tmp_path, monkeypatch, pg_engine)
        tool = _tool(uuid.uuid4().hex[:6])
        created = client.post("/api/v1/agents", json={"name": "Notifier"}, headers=_auth(token))
        assert created.status_code == 201, created.text
        agent_id = created.json()["id"]
        assert created.json()["action_policy"] == {}

        policy = {tool["tool_id"]: {"channel_id": {"fixed": "C1"}, "team": {"allowed": ["a", "b"]}}}
        put = client.put(f"/api/v1/agents/{agent_id}", json={"action_policy": policy}, headers=_auth(token))
        assert put.status_code == 200, put.text
        assert put.json()["action_policy"] == policy
        assert client.get(f"/api/v1/agents/{agent_id}", headers=_auth(token)).json()["action_policy"] == policy

        cleared = client.put(f"/api/v1/agents/{agent_id}", json={"action_policy": {}}, headers=_auth(token))
        assert cleared.json()["action_policy"] == {}

        client.put(f"/api/v1/agents/{agent_id}", json={"action_policy": policy}, headers=_auth(token))
        assert client.delete(f"/api/v1/agents/{agent_id}", headers=_auth(token)).status_code in (200, 204)
        assert agent_action_policy_repo().policy_for_agent(agent_id) == {}

    @pytest.mark.parametrize(
        "bad",
        [
            {"no.such.tool": {}},
            "not-an-object",
        ],
    )
    def test_unknown_tools_and_malformed_policies_are_refused(self, bad, tmp_path, monkeypatch, pg_engine):
        client, token = _client("pg", tmp_path, monkeypatch, pg_engine)
        agent_id = client.post("/api/v1/agents", json={"name": "N"}, headers=_auth(token)).json()["id"]
        resp = client.put(f"/api/v1/agents/{agent_id}", json={"action_policy": bad}, headers=_auth(token))
        assert resp.status_code in (400, 422), resp.text

    def test_a_malformed_constraint_is_refused(self, tmp_path, monkeypatch, pg_engine):
        client, token = _client("pg", tmp_path, monkeypatch, pg_engine)
        tool = _tool(uuid.uuid4().hex[:6])
        agent_id = client.post("/api/v1/agents", json={"name": "N"}, headers=_auth(token)).json()["id"]
        resp = client.put(
            f"/api/v1/agents/{agent_id}",
            json={"action_policy": {tool["tool_id"]: {"channel": {"fixed": "C1", "allowed": ["C2"]}}}},
            headers=_auth(token),
        )
        assert resp.status_code == 400, resp.text
        assert resp.json()["detail"]["code"] == "invalid_action_policy"

    def test_a_constraint_on_an_argument_the_tool_does_not_have_is_refused(self, tmp_path, monkeypatch, pg_engine):
        from src.repositories import tool_registry_repo

        client, token = _client("pg", tmp_path, monkeypatch, pg_engine)
        tool = _tool(uuid.uuid4().hex[:6])
        tool_registry_repo().upsert(
            tool_id=tool["tool_id"],
            source_id=tool["source_id"],
            original_name="create",
            exposed_name="create_x",
            mode="passthrough",
            description="tool",
            input_schema={"type": "object", "properties": {"channel_id": {"type": "string"}}},
        )
        no_args = _tool(uuid.uuid4().hex[:6], "ping")
        tool_registry_repo().upsert(
            tool_id=no_args["tool_id"],
            source_id=no_args["source_id"],
            original_name="ping",
            exposed_name="ping_x",
            mode="passthrough",
            description="tool",
            input_schema={"type": "object", "properties": {}},
        )
        agent_id = client.post("/api/v1/agents", json={"name": "N"}, headers=_auth(token)).json()["id"]
        bad = client.put(
            f"/api/v1/agents/{agent_id}",
            json={"action_policy": {tool["tool_id"]: {"chanel": {"fixed": "C1"}}}},
            headers=_auth(token),
        )
        assert bad.status_code == 422, bad.text
        assert "channel_id" in bad.json()["detail"]["message"]
        good = client.put(
            f"/api/v1/agents/{agent_id}",
            json={"action_policy": {tool["tool_id"]: {"channel_id": {"fixed": "C1"}}}},
            headers=_auth(token),
        )
        assert good.status_code == 200, good.text
        empty = client.put(
            f"/api/v1/agents/{agent_id}",
            json={"action_policy": {no_args["tool_id"]: {"channel_id": {"fixed": "C1"}}}},
            headers=_auth(token),
        )
        assert empty.status_code == 422, empty.text

    def test_a_value_of_the_wrong_type_for_the_argument_is_refused(self, tmp_path, monkeypatch, pg_engine):
        from src.repositories import tool_registry_repo

        client, token = _client("pg", tmp_path, monkeypatch, pg_engine)
        tool = _tool(uuid.uuid4().hex[:6])
        tool_registry_repo().upsert(
            tool_id=tool["tool_id"],
            source_id=tool["source_id"],
            original_name="create",
            exposed_name="create_x",
            mode="passthrough",
            description="tool",
            input_schema={
                "type": "object",
                "properties": {
                    "limit": {"type": "integer"},
                    "channel": {"type": "string"},
                    "priority": {"type": "string", "enum": ["low", "high"]},
                    "level": {"enum": [1, 2]},
                    "labels": {"type": "array", "items": {"type": "string"}},
                },
            },
        )
        agent_id = client.post("/api/v1/agents", json={"name": "N"}, headers=_auth(token)).json()["id"]

        def put(constraints):
            return client.put(
                f"/api/v1/agents/{agent_id}",
                json={"action_policy": {tool["tool_id"]: constraints}},
                headers=_auth(token),
            )

        for bad in (
            {"limit": {"fixed": "5"}},
            {"limit": {"fixed": 2.5}},
            {"limit": {"fixed": True}},
            {"channel": {"allowed": ["C1", 7]}},
            {"priority": {"fixed": "medium"}},
            {"labels": {"fixed": "bug"}},
        ):
            resp = put(bad)
            assert resp.status_code == 422, (bad, resp.text)
            assert resp.json()["detail"]["code"] == "action_argument_type_mismatch", resp.text
        good = {"limit": {"fixed": 5}, "channel": {"allowed": ["C1", "C2"]}, "priority": {"fixed": "high"}}
        assert put(good).status_code == 200
        assert put({"limit": {"fixed": 5.0}}).status_code == 200
        assert put({"level": {"fixed": 1.0}}).status_code == 200
        assert put({"level": {"fixed": True}}).status_code == 422
        from src.agent_action_policy import argument_violation

        assert argument_violation({"limit": {"fixed": 5.0}}, {"limit": 5}) is None
        assert argument_violation({"limit": {"fixed": 1}}, {"limit": True}) is not None

    def test_the_action_tools_list_shows_reachable_tools_to_the_owner_only(self, tmp_path, monkeypatch, pg_engine):
        from app.auth.jwt import create_access_token
        from src.repositories import tool_registry_repo, users_repo

        client, token = _client("pg", tmp_path, monkeypatch, pg_engine)
        tool = _tool(uuid.uuid4().hex[:6])
        tool_registry_repo().upsert(
            tool_id=tool["tool_id"],
            source_id=tool["source_id"],
            original_name="create",
            exposed_name="create_x",
            mode="passthrough",
            description="tool",
            mutating=True,
            input_schema={"type": "object", "properties": {"channel": {"type": "string"}}},
        )
        sibling = _tool(uuid.uuid4().hex[:6], "sibling")
        shared = _tool(uuid.uuid4().hex[:6], "shared", scope="shared")
        _grant_everyone([t["tool_id"] for t in (tool, sibling, shared)], {"id": "admin1"})
        agent_id = client.post("/api/v1/agents", json={"name": "N"}, headers=_auth(token)).json()["id"]
        scoped = client.put(
            f"/api/v1/agents/{agent_id}",
            json={"connections": [t["source_id"] for t in (tool, sibling, shared)]},
            headers=_auth(token),
        )
        assert scoped.status_code == 200, scoped.text
        listed = client.get(f"/api/v1/agents/{agent_id}/action-tools", headers=_auth(token))
        assert listed.status_code == 200, listed.text
        row = next(t for t in listed.json()["tools"] if t["tool_id"] == tool["tool_id"])
        assert row["mutating"] is True
        assert row["input_schema"]["properties"] == {"channel": {"type": "string"}}

        saved = client.put(
            f"/api/v1/agents/{agent_id}",
            json={"action_policy": {tool["tool_id"]: {}}},
            headers=_auth(token),
        )
        assert saved.status_code == 200, saved.text
        again = client.get(f"/api/v1/agents/{agent_id}/action-tools", headers=_auth(token)).json()["tools"]
        by_id = {t["tool_id"]: t for t in again}
        assert sibling["tool_id"] in by_id
        assert by_id[sibling["tool_id"]]["usable_in_action_mode"] is True
        assert by_id[shared["tool_id"]]["usable_in_action_mode"] is False
        refused_shared = client.put(
            f"/api/v1/agents/{agent_id}",
            json={"action_policy": {shared["tool_id"]: {}}},
            headers=_auth(token),
        )
        assert refused_shared.status_code == 422, refused_shared.text
        assert refused_shared.json()["detail"]["code"] == "action_tool_needs_personal_sign_in"
        unsafe = client.put(
            f"/api/v1/agents/{agent_id}",
            json={"action_policy": {tool["tool_id"]: {"n": {"fixed": 2**60}}}},
            headers=_auth(token),
        )
        assert unsafe.status_code == 400, unsafe.text

        users_repo().create(id="other1", email="other@test.com", name="Other")
        other = create_access_token("other1", "other@test.com")
        refused = client.get(f"/api/v1/agents/{agent_id}/action-tools", headers=_auth(other))
        assert refused.status_code == 404, refused.text

    def test_duckdb_answers_the_typed_501(self, tmp_path, monkeypatch, pg_engine):
        client, token = _client("duckdb", tmp_path, monkeypatch, pg_engine)
        agent_id = client.post("/api/v1/agents", json={"name": "N"}, headers=_auth(token)).json()["id"]
        resp = client.put(f"/api/v1/agents/{agent_id}", json={"action_policy": {"x.y": {}}}, headers=_auth(token))
        assert resp.status_code == 501, resp.text
        assert resp.json()["error"] == "requires_postgres_backend"


class TestToolAndArgumentEnforcement:
    def _setup(self, tmp_path, monkeypatch, pg_engine, *, action: bool):
        self.client, _ = _client("pg", tmp_path, monkeypatch, pg_engine)
        tag = uuid.uuid4().hex[:6]
        allowed, other = _tool(tag, "create"), _tool(tag + "x", "delete")
        owner, reader = _person("owner"), _person("reader")
        _grant_everyone([allowed["tool_id"], other["tool_id"]], owner, reader)
        agent_id = _agent(owner, {allowed["tool_id"]: {"channel_id": {"fixed": "C1"}, "team": {"allowed": ["a", "b"]}}})
        principal = _principal(_session(agent_id, reader, action=action).id)
        return allowed, other, owner, reader, agent_id, principal

    def test_a_tool_outside_the_policy_is_neither_listed_nor_callable(self, tmp_path, monkeypatch, pg_engine):
        from app.api.mcp.tools_generator import _allowed_passthrough_names
        from app.api.mcp_passthrough import _visible_passthrough_tools
        from src.repositories import per_user_secrets_repo

        allowed, other, owner, reader, agent_id, principal = self._setup(tmp_path, monkeypatch, pg_engine, action=False)
        for tool in (allowed, other):
            per_user_secrets_repo().upsert(tool["source_id"], owner["id"], "tok")
        listed = {t["tool_id"] for t in _visible_passthrough_tools(principal)}
        assert listed == {allowed["tool_id"]}
        assert _allowed_passthrough_names(principal) == {f"create_{allowed['tool_id'].split('.')[0][4:]}"}
        assert "not allowed by this agent's action policy" in _refusal(other, principal, {})

    def test_a_forbidden_argument_value_is_refused_before_forwarding(self, tmp_path, monkeypatch, pg_engine):
        from src.repositories import per_user_secrets_repo

        allowed, _, owner, reader, _, principal = self._setup(tmp_path, monkeypatch, pg_engine, action=False)
        per_user_secrets_repo().upsert(allowed["source_id"], owner["id"], "tok")
        per_user_secrets_repo().upsert(allowed["source_id"], reader["id"], "tok")
        for arguments in (
            {"channel_id": "C9", "team": "a"},
            {"team": "a"},
            {"channel_id": "C1", "team": "z"},
            {"channel_id": "C1"},
        ):
            assert _refusal(allowed, principal, arguments).startswith("argument ")
        upstream = _forward(allowed, principal, {"channel_id": "C1", "team": "b"})
        upstream.assert_awaited_once()

    def test_the_rest_seam_refuses_the_same_way(self, tmp_path, monkeypatch, pg_engine):
        from app.auth.access import mint_agent_session_jwt
        from connectors.mcp.client import ToolCallResult
        from src.repositories import per_user_secrets_repo

        allowed, other, owner, reader, agent_id, _ = self._setup(tmp_path, monkeypatch, pg_engine, action=False)
        per_user_secrets_repo().upsert(allowed["source_id"], owner["id"], "tok")
        per_user_secrets_repo().upsert(allowed["source_id"], reader["id"], "tok")
        session = _session(agent_id, reader, action=False)
        headers = _auth(mint_agent_session_jwt(session.id))
        client = self.client
        upstream = AsyncMock(return_value=ToolCallResult(text="ok", data=None, is_error=False))
        with patch("app.api.mcp_passthrough.call_tool_async", new=upstream):
            wrong_tool = client.post(f"/api/mcp/passthrough/tools/{other['tool_id']}/call", json={}, headers=headers)
            wrong_arg = client.post(
                f"/api/mcp/passthrough/tools/{allowed['tool_id']}/call",
                json={"arguments": {"channel_id": "C9", "team": "a"}},
                headers=headers,
            )
            fine = client.post(
                f"/api/mcp/passthrough/tools/{allowed['tool_id']}/call",
                json={"arguments": {"channel_id": "C1", "team": "a"}},
                headers=headers,
            )
        assert wrong_tool.status_code == 403, wrong_tool.text
        assert wrong_arg.status_code == 403, wrong_arg.text
        assert fine.status_code == 200, fine.text
        assert upstream.await_count == 1


class TestActionModeCredentials:
    def _setup(self, tmp_path, monkeypatch, pg_engine, *, policy_args: dict | None = None):
        _client("pg", tmp_path, monkeypatch, pg_engine)
        tool = _tool(uuid.uuid4().hex[:6], mutating=False)
        owner, reader = _person("owner"), _person("reader")
        _grant_everyone([tool["tool_id"]], owner, reader)
        agent_id = _agent(owner, {tool["tool_id"]: policy_args or {}}, selected=True)
        principal = _principal(_session(agent_id, reader, action=True).id)
        return tool, owner, reader, agent_id, principal

    def test_the_session_resolves_to_an_action_principal_even_for_a_passthrough_owner_agent(
        self, tmp_path, monkeypatch, pg_engine
    ):
        _client("pg", tmp_path, monkeypatch, pg_engine)
        tool = _tool(uuid.uuid4().hex[:6])
        owner = _person("owner")
        _grant_everyone([tool["tool_id"]], owner)
        agent_id = _agent(owner, {tool["tool_id"]: {}})
        principal = _principal(_session(agent_id, owner, action=True).id)
        assert principal.action_mode is True

    def test_a_reader_without_a_personal_credential_gets_a_connect_error_not_the_owners(
        self, tmp_path, monkeypatch, pg_engine
    ):
        from src.repositories import per_user_secrets_repo

        tool, owner, reader, agent_id, principal = self._setup(tmp_path, monkeypatch, pg_engine)
        per_user_secrets_repo().upsert(tool["source_id"], owner["id"], "owner-token")
        message = _refusal(tool, principal, {})
        assert "not connected" in message.lower()
        assert tool["source_id"] in message

    def test_a_connected_reader_is_forwarded_with_their_own_identity_and_no_agent_credential(
        self, tmp_path, monkeypatch, pg_engine
    ):
        from src.repositories import per_user_secrets_repo

        tool, owner, reader, agent_id, principal = self._setup(tmp_path, monkeypatch, pg_engine)
        per_user_secrets_repo().upsert(tool["source_id"], owner["id"], "owner-token")
        per_user_secrets_repo().upsert(tool["source_id"], reader["id"], "reader-token")
        upstream = _forward(tool, principal, {})
        kwargs = upstream.await_args.kwargs
        assert kwargs["caller_user_id"] == reader["id"]
        assert kwargs["caller_agent_id"] is None
        assert kwargs["reader_credential_only"] is True

    def test_a_connection_that_does_not_sign_in_per_person_is_refused(self, tmp_path, monkeypatch, pg_engine):
        _client("pg", tmp_path, monkeypatch, pg_engine)
        tool = _tool(uuid.uuid4().hex[:6], scope="shared")
        owner, reader = _person("owner"), _person("reader")
        _grant_everyone([tool["tool_id"]], owner, reader)
        agent_id = _agent(owner, {tool["tool_id"]: {}}, selected=True)
        principal = _principal(_session(agent_id, reader, action=True).id)
        from app.api.mcp_passthrough import _visible_passthrough_tools

        assert _visible_passthrough_tools(principal) == []
        assert "own account" in _refusal(tool, principal, {})

    def test_an_agent_without_a_policy_has_no_tools_in_action_mode(self, tmp_path, monkeypatch, pg_engine):
        from app.api.mcp_passthrough import _visible_passthrough_tools
        from src.repositories import per_user_secrets_repo

        _client("pg", tmp_path, monkeypatch, pg_engine)
        tool = _tool(uuid.uuid4().hex[:6])
        owner, reader = _person("owner"), _person("reader")
        _grant_everyone([tool["tool_id"]], owner, reader)
        per_user_secrets_repo().upsert(tool["source_id"], reader["id"], "reader-token")
        agent_id = _agent(owner, None, selected=True)
        principal = _principal(_session(agent_id, reader, action=True).id)
        assert _visible_passthrough_tools(principal) == []
        assert "no action policy" in _refusal(tool, principal, {})

    def test_the_client_never_falls_back_to_an_agent_credential_or_anonymous(self):
        from connectors.mcp.client import ReaderCredentialRequired, call_tool_async

        source = {"id": "src_x", "transport": "http", "url": "https://x.example.com/mcp", "scope": "per_user"}
        with pytest.raises(ReaderCredentialRequired):
            asyncio.run(
                call_tool_async(source, "t", {}, caller_user_id=None, caller_agent_id="a1", reader_credential_only=True)
            )


class TestBrokerAndWorkspace:
    def test_the_broker_path_allowlist(self):
        from app.api.broker import _ACTION_MODE_PATH

        for ok in (
            "/api/mcp/passthrough/tools",
            "/api/mcp/passthrough/tools/src.create/call",
            "/api/mcp/passthrough/sources/src",
        ):
            assert _ACTION_MODE_PATH.match(ok)
        for bad in ("/api/query", "/api/catalog", "/api/mcp/passthrough/tools/a/b/call", "/api/admin/users"):
            assert not _ACTION_MODE_PATH.match(bad)

    def test_action_mode_runner_options_have_no_builtin_tools_or_extra_servers(self):
        from app.chat import runner

        servers = {"agnes": {"type": "stdio"}, "agnes-delegation": {}, "agnes-foundation": {}, "agnes-wallet": {}}
        options = runner._action_mode_options(servers)
        assert options["tools"] == []
        assert options["strict_mcp_config"] is True
        assert options["setting_sources"] == []
        assert set(options["mcp_servers"]) == {"agnes"}

    def test_the_runner_hook_denies_everything_but_agnes_mcp_tools(self):
        from app.chat import runner

        for name in ("Bash", "WebFetch", "mcp__other__post", "mcp__agnes-foundation__query_data", "Task"):
            out = asyncio.run(runner._action_mode_hook({"tool_name": name}, "id", None))
            assert out["hookSpecificOutput"]["permissionDecision"] == "deny", name
        assert asyncio.run(runner._action_mode_hook({"tool_name": "mcp__agnes__create_x"}, "id", None)) == {}

    def test_only_a_provider_that_enforces_it_may_run_an_action_session(self):
        from app.chat.action_mode import ActionModeRefused, require_enforcing_provider
        from app.chat.docker_provider import DockerSandboxProvider
        from app.chat.kai_engine_provider import KaiEngineProvider

        require_enforcing_provider(DockerSandboxProvider)
        with pytest.raises(ActionModeRefused) as raised:
            require_enforcing_provider(KaiEngineProvider)
        assert raised.value.code == "action_mode_unsupported_provider"

    def test_the_action_workspace_carries_nothing_from_the_users_workspace(self, tmp_path):
        from app.chat.workdir import WorkdirManager

        manager = WorkdirManager.__new__(WorkdirManager)
        manager._data_dir = tmp_path
        stale = tmp_path / "action_sessions" / "chat_1"
        (stale / "memory").mkdir(parents=True)
        (stale / "uploads").mkdir()
        (stale / "uploads" / "secret.csv").write_text("x")
        directory = manager.prepare_action_session_dir("chat_1", "# Action\n")
        names = {p.name for p in directory.rglob("*")}
        assert not names & {"memory", "uploads", "secret.csv", "skills", "plugins"}
        assert manager.existing_action_session_dir("chat_1") == directory
        (directory / "work" / "note.txt").write_text("kept")
        assert manager.existing_action_session_dir("chat_1") == directory
        assert (directory / "work" / "note.txt").read_text() == "kept"
        outside = tmp_path / "outside.txt"
        outside.write_text("x")
        (directory / "work" / "link").symlink_to(outside)
        assert manager.existing_action_session_dir("chat_1") is None
        assert directory.parent.name == "action_sessions"


class TestCliValues:
    def test_numbers_and_booleans_keep_their_type_and_words_stay_strings(self):
        import typer

        from cli.commands.agent import _scalar
        from src.agent_action_policy import argument_violation

        assert [_scalar(v) for v in ("1", "true", "C1", '"7"')] == [1, True, "C1", "7"]
        for bad in ("NaN", "Infinity", "1e309"):
            with pytest.raises(typer.BadParameter):
                _scalar(bad)
        assert argument_violation({"count": {"fixed": _scalar("1")}}, {"count": 1}) is None
        assert argument_violation({"count": {"fixed": _scalar("1")}}, {"count": "1"}) is not None
