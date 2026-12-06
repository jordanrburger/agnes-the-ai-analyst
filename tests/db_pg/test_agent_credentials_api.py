"""Agent credential vault — the management API and the forward it changes.

§A of docs/superpowers/specs/2026-09-23-autonomous-coding-agents-design.md.
Postgres-only (A3); the DuckDB half asserts the typed 501.

Pinned:
- the owner writes, lists and removes an agent's credentials; the value
  never comes back, not even to the owner;
- a non-owner cannot see the agent, an admin may read but not write, and a
  sandbox-derived (chat-session) token cannot touch any of it;
- validation: OAuth sources refused, unknown source 404, a source outside the
  agent's connection scope refused, git bindings need an allowed_repos list;
- audit rows are written without the value;
- the forward: a call made in the agent's session rides the AGENT's token,
  the owner's own call rides the owner's; a per_user source is satisfied by
  the agent's credential;
- the credential dies with the agent.
"""

from __future__ import annotations

from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]

_SECRET = "agent-super-secret-value-123"


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def vault_key(monkeypatch):
    from cryptography.fernet import Fernet

    monkeypatch.setenv("AGNES_VAULT_KEY", Fernet.generate_key().decode())


@pytest.fixture
def pg(tmp_path, monkeypatch, pg_engine, vault_key):
    from tests.db_pg._parity_sweep_util import build_seeded_client

    client, admin_token = build_seeded_client("pg", tmp_path, monkeypatch, pg_engine)
    from app.auth.jwt import create_access_token
    from src.repositories import users_repo

    users_repo().create(id="owner1", email="owner@test.com", name="Owner")
    return {
        "client": client,
        "admin": admin_token,
        "owner": create_access_token("owner1", "owner@test.com"),
        "analyst": create_access_token("analyst1", "analyst@test.com"),
    }


def _create_agent(client, token, name="Coder", *, passthrough=True) -> str:
    """An API-created agent defaults to every mode 'selected' with an empty
    scope. ``passthrough=True`` widens all four to 'all' — the shape whose
    brokered calls ride a plain owner JWT carrying ``chat_session_id``."""
    r = client.post("/api/v1/agents", json={"name": name}, headers=_auth(token))
    assert r.status_code == 201, r.text
    agent_id = r.json()["id"]
    if passthrough:
        modes = {m: "all" for m in ("plugins_mode", "connections_mode", "tables_mode", "memory_mode")}
        u = client.put(f"/api/v1/agents/{agent_id}", json=modes, headers=_auth(token))
        assert u.status_code == 200, u.text
    return agent_id


def _source(source_id="src_bot", *, auth_method="bearer", scope="shared", transport="http"):
    from src.repositories import mcp_sources_repo

    kwargs = {"url": "https://mcp.example.com/mcp"} if transport != "stdio" else {"command": "/bin/true"}
    mcp_sources_repo().upsert(
        id=source_id,
        name=f"name-{source_id}",
        transport=transport,
        auth_method=auth_method,
        scope=scope,
        **kwargs,
    )
    return source_id


def _put(client, token, agent_id, kind, ref, body):
    return client.put(f"/api/v1/agents/{agent_id}/credentials/{kind}/{ref}", json=body, headers=_auth(token))


class TestOwnerLifecycle:
    def test_set_list_delete_never_returns_the_value(self, pg):
        c = pg["client"]
        agent_id = _create_agent(c, pg["owner"])
        sid = _source()
        r = _put(c, pg["owner"], agent_id, "mcp_source", sid, {"value": _SECRET})
        assert r.status_code == 204, r.text
        assert _SECRET not in r.text

        listed = c.get(f"/api/v1/agents/{agent_id}/credentials", headers=_auth(pg["owner"]))
        assert listed.status_code == 200, listed.text
        assert _SECRET not in listed.text
        rows = listed.json()["data"]
        assert len(rows) == 1
        row = rows[0]
        assert row["kind"] == "mcp_source"
        assert row["ref"] == sid
        assert row["label"] == f"name-{sid}"
        assert row["config"] == {}
        assert row["updated_by"] == "owner1"
        assert row["updated_at"]
        assert "value" not in row and "secret" not in row

        d = c.delete(f"/api/v1/agents/{agent_id}/credentials/mcp_source/{sid}", headers=_auth(pg["owner"]))
        assert d.status_code == 204, d.text
        again = c.delete(f"/api/v1/agents/{agent_id}/credentials/mcp_source/{sid}", headers=_auth(pg["owner"]))
        assert again.status_code == 404
        assert c.get(f"/api/v1/agents/{agent_id}/credentials", headers=_auth(pg["owner"])).json()["data"] == []

    def test_git_binding_keeps_its_allowed_repos(self, pg):
        c = pg["client"]
        agent_id = _create_agent(c, pg["owner"])
        r = _put(
            c,
            pg["owner"],
            agent_id,
            "git",
            "github.com",
            {"value": _SECRET, "config": {"allowed_repos": ["acme/app", "acme/*"]}},
        )
        assert r.status_code == 204, r.text
        rows = c.get(f"/api/v1/agents/{agent_id}/credentials", headers=_auth(pg["owner"])).json()["data"]
        assert rows[0]["kind"] == "git"
        assert rows[0]["ref"] == "github.com"
        assert rows[0]["label"] == "github.com"
        assert rows[0]["config"] == {"allowed_repos": ["acme/app", "acme/*"]}

    def test_github_app_binding_is_checked_against_github(self, pg, monkeypatch):
        import httpx
        from cryptography.hazmat.primitives import serialization
        from cryptography.hazmat.primitives.asymmetric import rsa

        from app import switches
        from src import github_app

        pem = (
            rsa.generate_private_key(public_exponent=65537, key_size=2048)
            .private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption())
            .decode()
        )
        installations = {789: "acme"}

        def github(request: httpx.Request) -> httpx.Response:
            if request.url.path == "/app":
                return httpx.Response(200, json={"slug": "agnes-bot"})
            login = installations.get(int(request.url.path.rsplit("/", 1)[1]))
            if login is None:
                return httpx.Response(404, json={"message": "Not Found"})
            return httpx.Response(200, json={"account": {"login": login}})

        monkeypatch.setattr(github_app, "_TRANSPORT", httpx.MockTransport(github))
        c = pg["client"]
        agent_id = _create_agent(c, pg["owner"])

        def put(value, installation_id=789, repos=("acme/app",)):
            config = {
                "allowed_repos": list(repos),
                "github_app": {"app_id": "123456", "installation_id": installation_id},
            }
            return _put(c, pg["owner"], agent_id, "git", "github.com", {"value": value, "config": config})

        off = put(pem)
        assert off.status_code == 409, off.text
        assert off.json()["detail"]["code"] == "github_app_credentials_disabled"

        real = switches.switch_value
        monkeypatch.setattr(
            switches, "switch_value", lambda name: True if name == "agent_git_github_app" else real(name)
        )
        bad = put(_SECRET)
        assert bad.status_code == 422, bad.text
        assert _SECRET not in bad.text

        missing = put(pem, installation_id=111)
        assert missing.status_code == 422, missing.text
        assert missing.json()["detail"]["code"] == "github_app_not_installed"
        assert "https://github.com/apps/agnes-bot/installations/new" in missing.text

        elsewhere = put(pem, repos=("acme/app", "other-org/tool"))
        assert elsewhere.status_code == 422, elsewhere.text
        assert elsewhere.json()["detail"]["code"] == "github_app_owner_mismatch"

        ok = put(pem)
        assert ok.status_code == 204, ok.text
        listed = c.get(f"/api/v1/agents/{agent_id}/credentials", headers=_auth(pg["owner"]))
        assert "PRIVATE KEY" not in listed.text
        assert listed.json()["data"][0]["config"]["github_app"] == {"app_id": "123456", "installation_id": 789}

    def test_deleting_the_agent_removes_its_credentials(self, pg):
        c = pg["client"]
        agent_id = _create_agent(c, pg["owner"])
        _put(c, pg["owner"], agent_id, "mcp_source", _source(), {"value": _SECRET})
        assert c.delete(f"/api/v1/agents/{agent_id}", headers=_auth(pg["owner"])).status_code == 204
        from src.repositories import agent_credentials_repo

        assert agent_credentials_repo().list_for_agent(agent_id) == []

    def test_switching_the_source_to_oauth_removes_the_agents_credential(self, pg):
        c = pg["client"]
        agent_id = _create_agent(c, pg["owner"])
        sid = _source(scope="per_user")
        assert _put(c, pg["owner"], agent_id, "mcp_source", sid, {"value": _SECRET}).status_code == 204

        r = c.put(f"/api/admin/mcp-sources/{sid}", json={"auth_method": "oauth"}, headers=_auth(pg["admin"]))
        assert r.status_code == 200, r.text

        from src.repositories import agent_credentials_repo, audit_repo

        assert agent_credentials_repo().list_for_agent(agent_id) == []
        rows, _ = audit_repo().query(action="mcp_source.update", limit=5)
        assert "agent_credentials" in repr(rows[0]["params"])

    @pytest.mark.parametrize(
        ("auth_method", "change"),
        [("bearer", {"url": "https://moved.example.com/mcp"}), ("oauth", {"auth_method": "bearer"})],
        ids=["url_change", "oauth_to_bearer"],
    )
    def test_repointing_or_leaving_oauth_removes_the_agents_credential(self, pg, auth_method, change):
        from src.repositories import agent_credentials_repo, audit_repo, per_user_secrets_repo

        c = pg["client"]
        agent_id = _create_agent(c, pg["owner"])
        sid = _source(auth_method=auth_method, scope="per_user")
        agent_credentials_repo().upsert(agent_id, "mcp_source", sid, _SECRET, actor_id="owner1")
        per_user_secrets_repo().upsert(sid, "owner1", "personal-token")

        r = c.put(f"/api/admin/mcp-sources/{sid}", json=change, headers=_auth(pg["admin"]))
        assert r.status_code == 200, r.text

        assert agent_credentials_repo().list_for_agent(agent_id) == []
        assert per_user_secrets_repo().has(sid, "owner1") is ("url" not in change)
        rows, _ = audit_repo().query(action="mcp_source.update", limit=5)
        assert "agent_credentials" in repr(rows[0]["params"])

    def test_updating_a_source_deleted_meanwhile_does_not_recreate_it(self, pg, monkeypatch):
        import app.api.admin_mcp as admin_mcp
        from src.repositories import mcp_sources_repo

        sid = _source()
        validate = admin_mcp.validate_source_fields

        def delete_then_validate(**fields):
            mcp_sources_repo().delete(sid)
            validate(**fields)

        monkeypatch.setattr(admin_mcp, "validate_source_fields", delete_then_validate)
        r = pg["client"].put(f"/api/admin/mcp-sources/{sid}", json={"enabled": False}, headers=_auth(pg["admin"]))

        assert r.status_code == 404, r.text
        assert r.json()["detail"] == "mcp_source_not_found"
        assert mcp_sources_repo().get(sid) is None

    def test_an_update_that_loses_to_another_writes_and_discards_nothing(self, pg, monkeypatch):
        import app.api.admin_mcp as admin_mcp
        from src.repositories import (
            agent_credentials_repo,
            mcp_sources_repo,
            per_user_secrets_repo,
            shared_secrets_repo,
        )

        agent_id = _create_agent(pg["client"], pg["owner"])
        sid = _source()
        agent_credentials_repo().upsert(agent_id, "mcp_source", sid, _SECRET, actor_id="owner1")
        shared_secrets_repo().upsert(sid, "shared-token")
        per_user_secrets_repo().upsert(sid, "owner1", "personal-token")
        validate = admin_mcp.validate_source_fields

        def disable_then_validate(**fields):
            row = mcp_sources_repo().get(sid)
            kept = {k: v for k, v in row.items() if k not in ("created_at", "updated_at", "enabled")}
            assert mcp_sources_repo().update(**kept, enabled=False)
            validate(**fields)

        monkeypatch.setattr(admin_mcp, "validate_source_fields", disable_then_validate)
        r = pg["client"].put(
            f"/api/admin/mcp-sources/{sid}", json={"url": "https://moved.example.com/mcp"}, headers=_auth(pg["admin"])
        )

        assert r.status_code == 409, r.text
        assert r.json()["detail"] == "mcp_source_changed"
        row = mcp_sources_repo().get(sid)
        assert (row["url"], row["enabled"]) == ("https://mcp.example.com/mcp", False)
        assert shared_secrets_repo().has(sid) and per_user_secrets_repo().has(sid, "owner1")
        assert len(agent_credentials_repo().list_for_agent(agent_id)) == 1

    @pytest.mark.parametrize(
        ("change", "code"),
        [
            ({"url": "https://moved.example.com/mcp"}, "mcp_source_changed"),
            ({"auth_method": "oauth"}, "oauth_source_not_supported"),
        ],
        ids=["url_change", "to_oauth"],
    )
    def test_a_credential_save_in_flight_during_a_source_change_waits_and_is_refused(self, pg, change, code):
        import threading

        from src.repositories import agent_credentials_repo, mcp_sources_repo

        c = pg["client"]
        agent_id = _create_agent(c, pg["owner"])
        sid = _source(scope="per_user")
        credentials, sources = agent_credentials_repo(), mcp_sources_repo()
        fields = {
            "id": sid,
            "name": f"name-{sid}",
            "transport": "http",
            "url": "https://mcp.example.com/mcp",
            "auth_method": "bearer",
            "scope": "per_user",
            **change,
        }
        answers: list[tuple[int, str]] = []

        def save():
            r = _put(c, pg["owner"], agent_id, "mcp_source", sid, {"value": _SECRET})
            answers.append((r.status_code, r.json()["detail"]["code"]))

        writer = threading.Thread(target=save)

        with credentials.begin() as conn:
            assert sources.update(**fields, conn=conn)
            writer.start()
            writer.join(0.25)
            assert writer.is_alive()
        writer.join(10)

        assert answers == [(409, code)]
        assert credentials.list_for_agent(agent_id) == []


class TestValidation:
    def test_oauth_source_is_refused(self, pg):
        c = pg["client"]
        agent_id = _create_agent(c, pg["owner"])
        sid = _source("src_oauth", auth_method="oauth", scope="per_user")
        r = _put(c, pg["owner"], agent_id, "mcp_source", sid, {"value": _SECRET})
        assert r.status_code == 409, r.text
        assert r.json()["detail"]["code"] == "oauth_source_not_supported"

    def test_source_without_credentials_is_refused(self, pg):
        c = pg["client"]
        agent_id = _create_agent(c, pg["owner"])
        sid = _source("src_anon", auth_method="none")
        r = _put(c, pg["owner"], agent_id, "mcp_source", sid, {"value": _SECRET})
        assert r.status_code == 409, r.text

    def test_unknown_source_is_404(self, pg):
        c = pg["client"]
        agent_id = _create_agent(c, pg["owner"])
        r = _put(c, pg["owner"], agent_id, "mcp_source", "src_nope", {"value": _SECRET})
        assert r.status_code == 404, r.text

    def test_source_outside_the_agents_connection_scope_is_refused(self, pg):
        c = pg["client"]
        # Admin-owned so the scope PUT may name the connection at all (a scope
        # item must be something the owner can reach).
        agent_id = _create_agent(c, pg["admin"], passthrough=False)
        in_scope = _source("src_in")
        out_scope = _source("src_out")
        scope = c.put(
            f"/api/v1/agents/{agent_id}/scope",
            json={"items": [{"item_type": "connection", "item_id": in_scope}]},
            headers=_auth(pg["admin"]),
        )
        assert scope.status_code == 200, scope.text
        assert _put(c, pg["admin"], agent_id, "mcp_source", in_scope, {"value": _SECRET}).status_code == 204
        r = _put(c, pg["admin"], agent_id, "mcp_source", out_scope, {"value": _SECRET})
        assert r.status_code == 409, r.text
        assert r.json()["detail"]["code"] == "source_not_in_agent_scope"

    @pytest.mark.parametrize(
        "config",
        [None, {}, {"allowed_repos": []}, {"allowed_repos": ["not a repo"]}, {"allowed_repos": ["a/b"], "x": 1}],
    )
    def test_git_binding_needs_a_valid_allowed_repos(self, pg, config):
        c = pg["client"]
        agent_id = _create_agent(c, pg["owner"])
        body = {"value": _SECRET}
        if config is not None:
            body["config"] = config
        r = _put(c, pg["owner"], agent_id, "git", "github.com", body)
        assert r.status_code == 422, r.text

    def test_unknown_git_host_and_kind(self, pg):
        c = pg["client"]
        agent_id = _create_agent(c, pg["owner"])
        body = {"value": _SECRET, "config": {"allowed_repos": ["a/b"]}}
        assert _put(c, pg["owner"], agent_id, "git", "gitlab.example.com", body).status_code == 422
        assert _put(c, pg["owner"], agent_id, "slack", "x", {"value": _SECRET}).status_code == 422

    def test_empty_value_is_refused(self, pg):
        c = pg["client"]
        agent_id = _create_agent(c, pg["owner"])
        assert _put(c, pg["owner"], agent_id, "mcp_source", _source(), {"value": ""}).status_code == 422

    def test_missing_vault_key_is_409(self, pg, monkeypatch):
        c = pg["client"]
        agent_id = _create_agent(c, pg["owner"])
        sid = _source()
        monkeypatch.delenv("AGNES_VAULT_KEY", raising=False)
        monkeypatch.delenv("LOCAL_DEV_MODE", raising=False)
        r = _put(c, pg["owner"], agent_id, "mcp_source", sid, {"value": _SECRET})
        assert r.status_code == 409, r.text
        assert r.json()["detail"]["code"] == "vault_key_not_configured"


class TestWhoMay:
    def test_a_stranger_cannot_see_or_write(self, pg):
        c = pg["client"]
        agent_id = _create_agent(c, pg["owner"])
        sid = _source()
        assert c.get(f"/api/v1/agents/{agent_id}/credentials", headers=_auth(pg["analyst"])).status_code == 404
        assert _put(c, pg["analyst"], agent_id, "mcp_source", sid, {"value": _SECRET}).status_code == 404
        d = c.delete(f"/api/v1/agents/{agent_id}/credentials/mcp_source/{sid}", headers=_auth(pg["analyst"]))
        assert d.status_code == 404

    def test_admin_may_read_but_not_write(self, pg):
        c = pg["client"]
        agent_id = _create_agent(c, pg["owner"])
        sid = _source()
        assert _put(c, pg["owner"], agent_id, "mcp_source", sid, {"value": _SECRET}).status_code == 204
        listed = c.get(f"/api/v1/agents/{agent_id}/credentials", headers=_auth(pg["admin"]))
        assert listed.status_code == 200
        assert _SECRET not in listed.text
        assert _put(c, pg["admin"], agent_id, "mcp_source", sid, {"value": "admin-val"}).status_code == 403

    def test_a_grantee_cannot_see_or_write(self, pg):
        c = pg["client"]
        agent_id = _create_agent(c, pg["owner"])
        sid = _source()
        from app.resource_types import ResourceType
        from src.repositories import resource_grants_repo, user_group_members_repo, user_groups_repo

        group = user_groups_repo().create(name="cred-share", created_by="admin1")
        user_group_members_repo().add_member("analyst1", group["id"], source="admin", added_by="admin1")
        resource_grants_repo().create(
            group_id=group["id"], resource_type=ResourceType.AGENT.value, resource_id=agent_id, assigned_by="admin1"
        )
        # The share is real: the grantee may read the agent itself.
        assert c.get(f"/api/v1/agents/{agent_id}", headers=_auth(pg["analyst"])).status_code == 200
        assert c.get(f"/api/v1/agents/{agent_id}/credentials", headers=_auth(pg["analyst"])).status_code == 404
        assert _put(c, pg["analyst"], agent_id, "mcp_source", sid, {"value": _SECRET}).status_code == 404

    def test_a_sandbox_derived_chat_token_cannot_touch_credentials(self, pg):
        c = pg["client"]
        agent_id = _create_agent(c, pg["owner"])
        sid = _source()
        from app.auth.jwt import create_access_token

        chat_token = create_access_token(
            "owner1", "owner@test.com", extra_claims={"scope": "chat", "chat_session_id": "cs_anything"}
        )
        assert _put(c, chat_token, agent_id, "mcp_source", sid, {"value": _SECRET}).status_code == 403
        assert c.get(f"/api/v1/agents/{agent_id}/credentials", headers=_auth(chat_token)).status_code == 403
        d = c.delete(f"/api/v1/agents/{agent_id}/credentials/mcp_source/{sid}", headers=_auth(chat_token))
        assert d.status_code == 403


class TestAudit:
    def test_rows_are_written_without_the_value(self, pg):
        c = pg["client"]
        agent_id = _create_agent(c, pg["owner"])
        sid = _source()
        _put(c, pg["owner"], agent_id, "mcp_source", sid, {"value": _SECRET})
        c.get(f"/api/v1/agents/{agent_id}/credentials", headers=_auth(pg["owner"]))
        c.delete(f"/api/v1/agents/{agent_id}/credentials/mcp_source/{sid}", headers=_auth(pg["owner"]))

        from src.repositories import audit_repo

        rows, _ = audit_repo().query(action_prefix="agent.credential.", limit=50)
        actions = {r["action"] for r in rows}
        assert {"agent.credential.set", "agent.credential.read", "agent.credential.delete"} <= actions
        for r in rows:
            assert _SECRET not in repr(r)
        set_row = next(r for r in rows if r["action"] == "agent.credential.set")
        assert set_row["user_id"] == "owner1"
        assert agent_id in (set_row.get("resource") or "")


class TestForward:
    """What the upstream sees. ``call_tool_async`` is replaced by a probe that
    builds the exact Authorization header the real client would send."""

    def _probe(self, monkeypatch):
        import app.api.mcp_passthrough as mp
        from connectors.mcp.client import ToolCallResult, _build_http_headers

        seen: dict = {}

        async def _fake(source, tool_name, arguments=None, *, caller_user_id=None, caller_agent_id=None):
            seen["headers"] = _build_http_headers(
                source, caller_user_id=caller_user_id, caller_agent_id=caller_agent_id
            )
            return ToolCallResult(text="ok", data=None, is_error=False)

        monkeypatch.setattr(mp, "call_tool_async", _fake)
        return seen

    def _tool(self, source_id):
        from src.repositories import tool_registry_repo
        from src.repositories.tool_registry import PASSTHROUGH

        tool_registry_repo().upsert(
            tool_id=f"{source_id}.do",
            source_id=source_id,
            original_name="do",
            exposed_name="do",
            mode=PASSTHROUGH,
        )
        # Granted to admin1's own group explicitly: an agent never takes its
        # owner's admin short-circuit (``agent_call_authority``), so without
        # this grant the agent-session call would be refused by the gate.
        from src.db import SYSTEM_ADMIN_GROUP
        from src.repositories import user_groups_repo

        tool_registry_repo().add_grant(f"{source_id}.do", user_groups_repo().get_by_name(SYSTEM_ADMIN_GROUP)["id"])
        return f"{source_id}.do"

    def _agent_session_token(self, agent_id):
        from app.auth.jwt import create_access_token
        from app.chat.types import Surface
        from src.repositories import chat_session_repo

        session = chat_session_repo().create_session(
            user_email="admin@test.com", surface=Surface.WEB, agent_id=agent_id
        )
        # Exactly what the broker mints for a passthrough agent's owner.
        return create_access_token(
            "admin1", "admin@test.com", extra_claims={"scope": "chat", "chat_session_id": session.id}
        )

    def test_agent_session_rides_the_agent_token_owner_rides_their_own(self, pg, monkeypatch):
        c = pg["client"]
        seen = self._probe(monkeypatch)
        sid = _source("src_fwd", scope="per_user")
        tool_id = self._tool(sid)
        # admin1 owns the agent and the tool is granted to admin1's group, so
        # the only variable here is the credential.
        agent_id = _create_agent(c, pg["admin"])
        from src.repositories import per_user_secrets_repo

        per_user_secrets_repo().upsert(sid, "admin1", "owner-token")
        assert _put(c, pg["admin"], agent_id, "mcp_source", sid, {"value": "agent-token"}).status_code == 204

        own = c.post(f"/api/mcp/passthrough/tools/{tool_id}/call", json={"arguments": {}}, headers=_auth(pg["admin"]))
        assert own.status_code == 200, own.text
        assert seen["headers"] == {"Authorization": "Bearer owner-token"}

        agent_token = self._agent_session_token(agent_id)
        r = c.post(f"/api/mcp/passthrough/tools/{tool_id}/call", json={"arguments": {}}, headers=_auth(agent_token))
        assert r.status_code == 200, r.text
        assert seen["headers"] == {"Authorization": "Bearer agent-token"}

        from src.repositories import audit_repo

        rows, _ = audit_repo().query(action="mcp.passthrough_call", limit=10)
        creds = sorted((r.get("params") or {}).get("credential") for r in rows)
        assert creds == ["agent", "user"]
        for row in rows:
            assert "agent-token" not in repr(row) and "owner-token" not in repr(row)

    def test_per_user_source_is_satisfied_by_the_agent_credential(self, pg, monkeypatch):
        c = pg["client"]
        seen = self._probe(monkeypatch)
        sid = _source("src_pu", scope="per_user")
        tool_id = self._tool(sid)
        agent_id = _create_agent(c, pg["admin"])
        # The owner has NO per-user secret; without the agent's own credential
        # the call would be refused with the connect remedy.
        own = c.post(f"/api/mcp/passthrough/tools/{tool_id}/call", json={"arguments": {}}, headers=_auth(pg["admin"]))
        assert own.status_code == 403
        assert _put(c, pg["admin"], agent_id, "mcp_source", sid, {"value": "agent-token"}).status_code == 204
        r = c.post(
            f"/api/mcp/passthrough/tools/{tool_id}/call",
            json={"arguments": {}},
            headers=_auth(self._agent_session_token(agent_id)),
        )
        assert r.status_code == 200, r.text
        assert seen["headers"] == {"Authorization": "Bearer agent-token"}

    def test_a_colleague_without_the_tool_is_refused_even_with_the_agents_own_credential(self, pg, monkeypatch):
        from app.auth.access import mint_agent_session_jwt
        from app.chat.types import Surface
        from src.repositories import (
            chat_session_repo,
            tool_registry_repo,
            user_group_members_repo,
            user_groups_repo,
        )
        from src.repositories.tool_registry import PASSTHROUGH

        c = pg["client"]
        seen = self._probe(monkeypatch)
        sid = _source("src_shared_agent")
        tool_id = f"{sid}.do"
        tool_registry_repo().upsert(
            tool_id=tool_id, source_id=sid, original_name="do", exposed_name="do", mode=PASSTHROUGH
        )
        owners = user_groups_repo().create(name="agent-owners", description="owners")
        user_group_members_repo().add_member("owner1", owners["id"], source="admin")
        tool_registry_repo().add_grant(tool_id, owners["id"])
        agent_id = _create_agent(c, pg["owner"])
        assert _put(c, pg["owner"], agent_id, "mcp_source", sid, {"value": "agent-token"}).status_code == 204
        session = chat_session_repo().create_session(
            user_email="analyst@test.com", surface=Surface.WEB, agent_id=agent_id
        )
        colleague = _auth(mint_agent_session_jwt(session.id))

        refused = c.post(f"/api/mcp/passthrough/tools/{tool_id}/call", json={"arguments": {}}, headers=colleague)
        assert refused.status_code == 403, refused.text
        assert "no grant" in refused.text
        assert "headers" not in seen

        colleagues = user_groups_repo().create(name="agent-colleagues", description="colleagues")
        user_group_members_repo().add_member("analyst1", colleagues["id"], source="admin")
        tool_registry_repo().add_grant(tool_id, colleagues["id"])
        r = c.post(f"/api/mcp/passthrough/tools/{tool_id}/call", json={"arguments": {}}, headers=colleague)
        assert r.status_code == 200, r.text
        assert seen["headers"] == {"Authorization": "Bearer agent-token"}


class TestDuckDB:
    def test_every_route_answers_the_typed_501(self, tmp_path, monkeypatch, pg_engine, vault_key):
        from tests.db_pg._parity_sweep_util import build_seeded_client

        client, admin_token = build_seeded_client("duckdb", tmp_path, monkeypatch, pg_engine)
        agent_id = _create_agent(client, admin_token)
        for resp in (
            client.get(f"/api/v1/agents/{agent_id}/credentials", headers=_auth(admin_token)),
            _put(client, admin_token, agent_id, "mcp_source", "src_x", {"value": _SECRET}),
            client.delete(f"/api/v1/agents/{agent_id}/credentials/mcp_source/src_x", headers=_auth(admin_token)),
        ):
            assert resp.status_code == 501, resp.text
            assert resp.json()["error"] == "requires_postgres_backend"
