from __future__ import annotations

import pytest

from app.api.admin_agents import AdminAgentTransferred


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def world(seeded_app):
    from src.repositories import (
        access_token_repo,
        agent_webhooks_repo,
        agents_repo,
        resource_grants_repo,
        user_groups_repo,
        users_repo,
    )

    users_repo().create(id="bo", email="bo@test.com", name="Bo")
    users_repo().update("bo", active=False)
    users_repo().create(id="cy", email="cy@test.com", name="Cy")
    users_repo().create(id="di", email="di@test.com", name="Di")
    users_repo().update("di", active=False)
    repo = agents_repo()
    repo.get_or_create_default("bo")
    repo.create(id="bo-reviewer", owner_user_id="bo", name="Ticket reviewer", slug="ticket-reviewer", status="ready")
    everyone = next(g for g in user_groups_repo().list_all() if g["name"] == "Everyone")
    resource_grants_repo().create(everyone["id"], "agent", "bo-reviewer", assigned_by="bo")
    access_token_repo().create(id="tok-bo", user_id="bo", name="t", token_hash="h", prefix="p", agent_id="bo-reviewer")
    agent_webhooks_repo().create(
        id="wh-bo", agent_id="bo-reviewer", owner_user_id="bo", url="https://example.com/hook", secret="s", events="[]"
    )
    users_repo().create(id="sys-curator", email="memory-curator@system.local", name="Memory Curator")
    repo.create(id="ag-curator", owner_user_id="sys-curator", name="Memory Curator", slug="memory-curator")
    return seeded_app


def _transfer(world, agent_id: str, to: str, token_key: str = "admin_token"):
    return world["client"].post(
        f"/api/admin/agents/{agent_id}/transfer-ownership",
        json={"new_owner_user_id": to},
        headers=_auth(world[token_key]),
    )


def test_an_admin_moves_a_leavers_agent_to_a_colleague(world, monkeypatch):
    from src.repositories import access_token_repo, agent_webhooks_repo, agents_repo, audit_repo, resource_grants_repo

    sent = []
    monkeypatch.setattr(
        "app.notifications.publish_notification", lambda user, payload, **_: sent.append((user, payload))
    )

    r = _transfer(world, "bo-reviewer", "cy")
    assert r.status_code == 200, r.text
    body = r.json()
    assert AdminAgentTransferred.model_validate(body).model_dump() == body
    assert body == {
        "agent_id": "bo-reviewer",
        "owner_id": "cy",
        "owner_name": "Cy",
        "slug": "ticket-reviewer",
        "previous_owner_id": "bo",
        "revoked_tokens": 1,
        "shared_groups": 1,
        "detached_agents": [],
        "detached_from": None,
    }
    row = agents_repo().get_by_id("bo-reviewer")
    assert (row["owner_user_id"], row["slug"]) == ("cy", "ticket-reviewer")
    assert all(t.get("revoked_at") for t in access_token_repo().list_for_agent("bo-reviewer", include_revoked=True))
    assert any(g["resource_id"] == "bo-reviewer" for g in resource_grants_repo().list_all(resource_type="agent"))
    assert agent_webhooks_repo().list_for_agent("bo-reviewer") == []
    [(user, payload)] = [s for s in sent if s[1]["kind"] == "agent_transferred"]
    assert user == "cy"
    assert payload["url"] == "/agents?open=bo-reviewer"
    assert payload["title"] == "Ticket reviewer"
    logged, _ = audit_repo().query(action="agent.admin_transfer", limit=5)
    assert [(e["resource"], e["user_id"]) for e in logged] == [("agent:bo-reviewer", "admin1")]


def test_the_address_moves_aside_when_the_new_owner_already_uses_it(world):
    from src.repositories import agents_repo

    agents_repo().create(id="cy-own", owner_user_id="cy", name="Mine", slug="ticket-reviewer")
    r = _transfer(world, "bo-reviewer", "cy")
    assert r.status_code == 200, r.text
    assert r.json()["slug"] == "ticket-reviewer-2"
    assert agents_repo().get_by_slug("cy", "ticket-reviewer")["id"] == "cy-own"


def test_a_non_admin_cannot_transfer(world):
    r = _transfer(world, "bo-reviewer", "cy", token_key="analyst_token")
    assert r.status_code == 403
    from src.repositories import agents_repo

    assert agents_repo().get_by_id("bo-reviewer")["owner_user_id"] == "bo"


def _default_id() -> str:
    from src.repositories import agents_repo

    return agents_repo().get_or_create_default("bo")["id"]


@pytest.mark.parametrize(
    ("agent", "to", "status", "code"),
    [
        ("bo-reviewer", "nobody", 404, "user_not_found"),
        ("bo-reviewer", "di", 409, "user_inactive"),
        ("bo-reviewer", "bo", 409, "already_owner"),
        ("default", "cy", 400, "default_agent_untransferable"),
        ("ag-curator", "cy", 400, "system_agent_untransferable"),
        ("missing", "cy", 404, "agent_not_found"),
    ],
)
def test_transfer_refuses_what_it_must_not_move(world, agent, to, status, code):
    agent_id = _default_id() if agent == "default" else agent
    r = _transfer(world, agent_id, to)
    assert r.status_code == status, r.text
    assert r.json()["detail"]["code"] == code
