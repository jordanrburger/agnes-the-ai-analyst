from __future__ import annotations

from urllib.parse import parse_qs, urlparse

import pytest

from tests.db_pg.test_agent_schedule_proposals_pg import _auth, _live_turn
from tests.db_pg.test_agent_schedule_proposals_pg import world as _schedule_world

schedule_world = _schedule_world

pytestmark = pytest.mark.pg_only

SIGNED_IN = "src_crm"
OTHER_TEAM = "src_payroll"
TOKEN_TWIN = "src_crm_token"


def _source(source_id: str, *members: str, auth_method: str = "oauth", url: str | None = None) -> str:
    from src.repositories import (
        mcp_source_oauth_clients_repo,
        mcp_sources_repo,
        tool_registry_repo,
        user_group_members_repo,
        user_groups_repo,
    )
    from src.repositories.tool_registry import PASSTHROUGH

    mcp_sources_repo().upsert(
        id=source_id,
        name=source_id.removeprefix("src_"),
        transport="http",
        url=url or f"https://{source_id}.example.com/mcp",
        auth_method=auth_method,
        scope="per_user",
    )
    tool_registry_repo().upsert(
        tool_id=f"{source_id}.lookup",
        source_id=source_id,
        original_name="lookup",
        exposed_name=f"{source_id}_lookup",
        mode=PASSTHROUGH,
        description="lookup",
    )
    group = user_groups_repo().create(name=f"team-{source_id}", created_by="admin1")
    tool_registry_repo().add_grant(f"{source_id}.lookup", group["id"])
    for user_id in members:
        user_group_members_repo().add_member(user_id, group["id"], source="admin", added_by="admin1")
    mcp_source_oauth_clients_repo().upsert(
        source_id,
        issuer="https://as.example.com",
        client_id="agnes-client",
        client_secret="agnes-secret",
        registration_access_token=None,
        authorization_endpoint="https://as.example.com/authorize",
        token_endpoint="https://as.example.com/token",
        scopes=None,
    )
    return group["id"]


@pytest.fixture
def world(schedule_world, seeded_app_both, monkeypatch):
    from cryptography.fernet import Fernet

    from app.api.mcp_policy import reset_rate_buckets_for_tests
    from app.secrets_vault import _reset_ephemeral_key_for_tests

    monkeypatch.setenv("AGNES_CHAT_ENABLED", "true")
    monkeypatch.setenv("AGNES_VAULT_KEY", Fernet.generate_key().decode())
    monkeypatch.setenv("PUBLIC_URL", "https://agnes.example.com")
    _reset_ephemeral_key_for_tests()
    reset_rate_buckets_for_tests()
    schedule_world.flags["agent_chat_setup"] = True
    from src.repositories import agents_repo

    agents_repo().update(schedule_world.agent_id, connections_mode="selected")
    schedule_world.admin = seeded_app_both["admin_token"]
    schedule_world.payroll_group = _source(OTHER_TEAM, "admin1")
    from app.services.mcp_member_access import set_member_access

    set_member_access(OTHER_TEAM, group_ids=[schedule_world.payroll_group], allow_writes=False, actor_id="admin1")
    _source(SIGNED_IN, "owner1")
    yield schedule_world
    _reset_ephemeral_key_for_tests()


def _agent_credential(session) -> dict:
    from app.api.broker import _mint_identity_jwt

    return _auth(_mint_identity_jwt(session.id))


def _card(world, session, **params):
    response = world.client.get("/api/v1/chat-connections/card", params=params, headers=_agent_credential(session))
    assert response.status_code == 200, response.text
    return response.json()


def test_the_agent_offers_the_next_step_for_each_case(world):
    session = _live_turn(world)
    listed = world.client.get("/api/v1/chat-connections", headers=_agent_credential(session))
    assert listed.status_code == 200, listed.text
    states = {c["source_id"]: (c["state"], c["attached"]) for c in listed.json()["connections"]}
    assert states[SIGNED_IN] == ("sign_in_needed", False)
    assert states[OTHER_TEAM] == ("no_access", False)
    assert listed.json()["can_register"] is False

    connect = _card(world, session, source_id=SIGNED_IN)
    assert connect["kind"] == "connect" and connect["attach"] is True
    assert parse_qs(urlparse(connect["href"]).query) == {"origin": ["chat"], "session": [session.id]}
    _source(TOKEN_TWIN, "owner1", auth_method="bearer", url=f"https://{SIGNED_IN}.example.com/mcp")
    token = _card(world, session, source_id=TOKEN_TWIN)
    assert (token["kind"], token["redirect"], token["oauth_setup_href"]) == ("connect", False, None)
    assert _card(world, session, service="payroll")["kind"] == "request_access"
    unknown = _card(world, session, service="Notion")
    assert (unknown["kind"], unknown["admin"], unknown["href"]) == ("not_registered", False, "/admin/mcp-sources")

    world.flags["agent_chat_setup"] = False
    assert world.client.get("/api/v1/chat-connections", headers=_agent_credential(session)).status_code == 404


def test_signing_in_from_the_card_returns_to_the_chat_and_the_agent_uses_it(world, monkeypatch):
    import httpx

    from connectors.mcp import oauth_client
    from src.repositories import agents_repo

    def _provider(request: httpx.Request) -> httpx.Response:
        assert str(request.url) == "https://as.example.com/token"
        return httpx.Response(200, json={"access_token": "atok", "token_type": "Bearer", "expires_in": 3600})

    async def _no_tools(*_args, **_kwargs):
        return []

    monkeypatch.setattr(
        oauth_client,
        "build_oauth_http_client",
        lambda **_kw: httpx.AsyncClient(transport=httpx.MockTransport(_provider)),
    )
    monkeypatch.setattr("connectors.mcp.extractor.introspect_source_async", _no_tools)
    session = _live_turn(world)
    href = _card(world, session, source_id=SIGNED_IN)["href"]
    owner = _auth(world.owner)
    authorize = world.client.get(href, headers=owner, follow_redirects=False)
    assert authorize.status_code == 302, authorize.text
    state = parse_qs(urlparse(authorize.headers["location"]).query)["state"][0]

    callback = world.client.get(
        "/api/mcp/oauth-client/callback",
        params={"code": "c", "state": state},
        headers=owner,
        follow_redirects=False,
    )
    assert callback.headers["location"] == (
        f"/agents?open={world.agent_id}&session={session.id}&connected={SIGNED_IN}&attached=1"
    )
    assert ("connection", SIGNED_IN) in {
        (r["item_type"], r["item_id"]) for r in agents_repo().get_scope(world.agent_id)
    }
    assert _card(world, session, source_id=SIGNED_IN)["kind"] == "ready"

    undo = world.client.delete(
        f"/api/v1/chat-connections/{SIGNED_IN}/agent", params={"session": session.id}, headers=owner
    )
    assert undo.status_code == 204
    assert _card(world, session, source_id=SIGNED_IN)["kind"] == "attach"
    grantee = world.client.put(
        f"/api/v1/chat-connections/{SIGNED_IN}/agent", params={"session": session.id}, headers=_auth(world.grantee)
    )
    assert grantee.status_code == 403

    foreign = world.client.get(
        f"/api/mcp/sources/{SIGNED_IN}/oauth/authorize",
        params={"origin": "chat", "session": "someone-elses"},
        headers=owner,
        follow_redirects=False,
    )
    from app.auth.oauth_connect_state import verify_connect_state

    foreign_state = parse_qs(urlparse(foreign.headers["location"]).query)["state"][0]
    assert verify_connect_state(foreign_state)["origin"] == "connections"


def test_an_access_request_reaches_the_admins_and_approval_lets_the_person_connect(world):
    from app.services.chat_connections import grants_access
    from src.repositories import user_group_members_repo, users_repo

    session = _live_turn(world)
    owner = _auth(world.owner)
    filed = world.client.post(
        "/api/v1/connection-access-requests", json={"source_id": OTHER_TEAM, "session_id": session.id}, headers=owner
    )
    assert filed.status_code == 201, filed.text
    again = world.client.post(
        "/api/v1/connection-access-requests", json={"source_id": OTHER_TEAM, "session_id": session.id}, headers=owner
    )
    assert again.status_code == 200 and again.json()["id"] == filed.json()["id"]
    assert _card(world, session, source_id=OTHER_TEAM)["kind"] == "requested"

    admin = _auth(world.admin)
    inbox = world.client.get("/api/notifications", params={"section": "needs_you"}, headers=admin).json()["items"]
    notice = next(item for item in inbox if item["kind"] == "connection_access_request")
    assert notice["target_id"] == filed.json()["id"]

    decided = world.client.patch(
        f"/api/admin/connection-access-requests/{filed.json()['id']}", json={"decision": "approve"}, headers=admin
    )
    assert decided.status_code == 200, decided.text
    assert decided.json()["group_name"] == f"Connection: Payroll ({OTHER_TEAM})"
    assert user_group_members_repo().has_membership("owner1", decided.json()["group_id"])
    assert not user_group_members_repo().has_membership("owner1", world.payroll_group)
    assert grants_access(OTHER_TEAM, users_repo().get_by_id("owner1"))
    assert _card(world, session, source_id=OTHER_TEAM)["kind"] == "connect"
    updates = world.client.get("/api/notifications", headers=owner).json()["items"]
    decision = next(item for item in updates if item["kind"] == "connection_access_decision")
    assert decision["url"] == f"/agents?open={world.agent_id}&session={session.id}"
    still_open = world.client.get("/api/notifications", params={"section": "needs_you"}, headers=admin).json()["items"]
    assert all(item["kind"] != "connection_access_request" for item in still_open)
    assert (
        world.client.post(
            "/api/v1/connection-access-requests", json={"source_id": OTHER_TEAM}, headers=owner
        ).status_code
        == 409
    )

    from app.services.mcp_member_access import set_member_access

    set_member_access(OTHER_TEAM, group_ids=[world.payroll_group], allow_writes=False, actor_id="admin1")
    grantee = _auth(world.grantee)
    second = world.client.post("/api/v1/connection-access-requests", json={"source_id": OTHER_TEAM}, headers=grantee)
    assert second.status_code == 201, second.text
    refused = world.client.patch(
        f"/api/admin/connection-access-requests/{second.json()['id']}", json={"decision": "approve"}, headers=admin
    )
    assert refused.status_code == 409
    assert not grants_access(OTHER_TEAM, users_repo().get_by_id("grantee1"))


def test_an_admin_sees_in_the_browser_what_their_chat_can_use_and_lets_themselves_in(world, monkeypatch):
    from app.services.mcp_member_access import set_member_access
    from src.repositories import user_groups_repo, users_repo

    monkeypatch.setenv("AGNES_CHAT_PROVIDER", "docker")
    session = _live_turn(world, email=users_repo().get_by_id("admin1")["email"], user_id="admin1")
    admin = _auth(world.admin)

    def in_browser() -> dict:
        response = world.client.get(
            "/api/v1/chat-connections/card", params={"source_id": SIGNED_IN, "session": session.id}, headers=admin
        )
        assert response.status_code == 200, response.text
        return response.json()

    from app.auth.elevation import ELEVATION_COOKIE, PAUSED

    def in_paused_browser() -> dict:
        return world.client.get(
            "/api/v1/chat-connections/card",
            params={"source_id": SIGNED_IN, "session": session.id},
            headers={**admin, "Cookie": f"{ELEVATION_COOKIE}={PAUSED}"},
        ).json()

    not_set_up = in_browser()
    setup = f"/admin/mcp-sources/{SIGNED_IN}"
    assert (not_set_up["kind"], not_set_up["admin"], not_set_up["href"]) == ("setup_needed", True, setup)
    assert _card(world, session, source_id=SIGNED_IN) == not_set_up
    paused = in_paused_browser()
    assert (paused["kind"], paused["admin"], paused["href"]) == ("setup_needed", False, "/settings/access#admin-mode")
    listed = world.client.get("/api/v1/chat-connections", params={"session": session.id}, headers=admin).json()
    assert listed["can_register"] is True
    assert {c["source_id"]: c["state"] for c in listed["connections"]}[SIGNED_IN] == "no_access"

    crm_team = user_groups_repo().get_by_name(f"team-{SIGNED_IN}")["id"]
    set_member_access(SIGNED_IN, group_ids=[crm_team], allow_writes=False, actor_id="admin1")
    assert (in_browser()["kind"], in_browser()["admin"], in_browser()["href"]) == ("request_access", True, None)
    in_chat = _card(world, session, source_id=SIGNED_IN)
    assert (in_chat["kind"], in_chat["admin"]) == ("request_access", False)
    paused = in_paused_browser()
    assert (paused["kind"], paused["admin"]) == ("request_access", False)
    filed = world.client.post(
        "/api/v1/connection-access-requests", json={"source_id": SIGNED_IN, "session_id": session.id}, headers=admin
    )
    assert filed.status_code == 201, filed.text
    approved = world.client.patch(
        f"/api/admin/connection-access-requests/{filed.json()['id']}", json={"decision": "approve"}, headers=admin
    )
    assert approved.status_code == 200, approved.text
    assert in_browser()["kind"] == "connect"
    _source(TOKEN_TWIN, "admin1", auth_method="bearer", url=f"https://{SIGNED_IN}.example.com/mcp")
    token = world.client.get(
        "/api/v1/chat-connections/card", params={"source_id": TOKEN_TWIN, "session": session.id}, headers=admin
    ).json()
    assert (token["kind"], token["redirect"], token["oauth_setup_href"]) == ("connect", False, setup)


def test_the_owner_attaches_a_connection_from_a_terminal_but_no_connector_or_agent_run_can(world):
    from src.repositories import agents_repo
    from tests.helpers.auth import mint_mcp_oauth_token

    made = world.client.post(
        "/auth/tokens", headers=_auth(world.owner), json={"name": "cli", "expires_in_days": 5, "surface": "stack"}
    )
    terminal = _auth(made.json()["token"])
    target = f"/api/v1/chat-connections/{SIGNED_IN}/agent"
    agent = {"agent": world.agent_id}

    listed = world.client.get("/api/v1/chat-connections", headers=terminal, params=agent)
    assert listed.status_code == 200, listed.text
    assert {c["source_id"]: c["attached"] for c in listed.json()["connections"]}[SIGNED_IN] is False
    connector = _auth(mint_mcp_oauth_token("owner1", "owner@test.com"))
    assert world.client.put(target, headers=connector, params=agent).status_code == 403
    assert world.client.put(target, headers=_agent_credential(_live_turn(world)), params=agent).status_code == 403
    assert world.client.put(target, headers=terminal, params=agent).status_code == 200
    assert SIGNED_IN in {row["item_id"] for row in agents_repo().get_scope(world.agent_id)}
    assert world.client.delete(target, headers=terminal, params=agent).status_code == 204
    agents_repo().add_scope_item(world.agent_id, "connection", "gone-source", granted_by="owner1")
    gone = "/api/v1/chat-connections/gone-source/agent"
    assert world.client.delete(gone, headers=terminal, params=agent).status_code == 204
    assert "gone-source" not in {row["item_id"] for row in agents_repo().get_scope(world.agent_id)}
    world.flags["agent_chat_setup"] = False
    agents_repo().add_scope_item(world.agent_id, "connection", "gone-source", granted_by="owner1")
    assert world.client.delete(gone, headers=terminal, params=agent).status_code == 204
    assert "gone-source" not in {row["item_id"] for row in agents_repo().get_scope(world.agent_id)}
