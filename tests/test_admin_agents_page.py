"""/admin/agents — the cross-owner agent inventory, and the two admin actions
behind it (TCRD-282 / TCRD-283 item 5).

Before this page an admin could GRANT an agent (`agent` is a `ResourceType`)
but not list one they did not own, and a leaver's agents — with the agent PATs
minted for them — were invisible. The page exists to make those visible and
actionable; the tests below hold it to exactly that.
"""

from __future__ import annotations

import json
import uuid

import pytest


def _auth(token: str, html: bool = False) -> dict:
    h = {"Authorization": f"Bearer {token}"}
    if html:
        h["Accept"] = "text/html"
    return h


@pytest.fixture
def world(seeded_app_fresh):
    """Two owners, four agents: Ada (active) owns her seeded default plus a
    shared, token-bearing analyst; Bo (deactivated — the leaver) owns one agent
    with a live token; plus a scratch preview identity nobody should see."""
    from src.repositories import access_token_repo, agents_repo, resource_grants_repo, user_groups_repo, users_repo

    users_repo().create(id="ada", email="ada@test.com", name="Ada")
    users_repo().create(id="bo", email="bo@test.com", name="Bo")
    users_repo().update("bo", active=False)

    repo = agents_repo()
    default = repo.get_or_create_default("ada")
    repo.create(
        id="ada-analyst",
        owner_user_id="ada",
        name="Revenue analyst",
        slug="revenue-analyst",
        role="Answers revenue questions",
        status="ready",
    )
    repo.create(id="bo-reviewer", owner_user_id="bo", name="Ticket reviewer", slug="ticket-reviewer", status="ready")
    repo.create(id="bo-scratch", owner_user_id="bo", name="Preview", slug="preview", status="scratch")

    everyone = next(g for g in user_groups_repo().list_all() if g["name"] == "Everyone")
    resource_grants_repo().create(everyone["id"], "agent", "ada-analyst", assigned_by="ada")

    tokens = access_token_repo()
    for i, agent_id in enumerate(["ada-analyst", "bo-reviewer", "bo-reviewer"]):
        tokens.create(
            id=f"tok-{i}",
            user_id="ada" if agent_id == "ada-analyst" else "bo",
            name=f"t{i}",
            token_hash=f"h{i}",
            prefix=f"p{i}",
            agent_id=agent_id,
        )
    # A revoked token must not count.
    tokens.create(id="tok-dead", user_id="bo", name="dead", token_hash="hd", prefix="pd", agent_id="bo-reviewer")
    tokens.revoke("tok-dead")

    return {**seeded_app_fresh, "default_id": default["id"], "everyone_id": everyone["id"]}


# ─── the page ────────────────────────────────────────────────────────────────


def test_a_platform_agent_cannot_be_deleted_even_by_an_admin(world):
    from src.repositories import agents_repo, users_repo

    users_repo().create(id="sys-curator", email="memory-curator@system.local", name="Memory Curator")
    agents_repo().create(id="ag-curator", owner_user_id="sys-curator", name="Memory Curator", slug="memory-curator")
    resp = world["client"].delete("/api/admin/agents/ag-curator", headers=_auth(world["admin_token"]))
    assert resp.status_code == 400 and resp.json()["detail"]["code"] == "system_agent_undeletable"
    assert agents_repo().get_by_id("ag-curator")["deleted_at"] is None


def test_a_non_admin_cannot_use_the_admin_verbs(world):
    c = world["client"]
    assert c.delete("/api/admin/agents/bo-reviewer", headers=_auth(world["analyst_token"])).status_code == 403
    assert (
        c.post("/api/admin/agents/bo-reviewer/revoke-tokens", headers=_auth(world["analyst_token"])).status_code == 403
    )


def test_revoking_tokens_kills_live_ones_and_keeps_the_agent(world):
    from src.repositories import access_token_repo, agents_repo, audit_repo

    resp = world["client"].post("/api/admin/agents/bo-reviewer/revoke-tokens", headers=_auth(world["admin_token"]))
    assert resp.status_code == 200, resp.text
    assert resp.json() == {"agent_id": "bo-reviewer", "revoked": 2}
    assert access_token_repo().list_for_agent("bo-reviewer", include_revoked=False) == []
    assert agents_repo().get_by_id("bo-reviewer")["deleted_at"] is None
    rows, _ = audit_repo().query(action_in=["agent.admin_tokens_revoke"])
    assert rows and rows[0]["resource"] == "agent:bo-reviewer"


def test_revoking_reports_only_tokens_that_were_live(world):
    """An expired-but-unrevoked row is debris: it is revoked with the rest, but
    it is not something the admin just switched off, so it is not counted —
    the answer and the audit row agree with the inventory's own number."""
    from datetime import datetime, timedelta, timezone

    from src.repositories import access_token_repo

    access_token_repo().create(
        id="tok-expired",
        user_id="bo",
        name="old",
        token_hash="hx",
        prefix="px",
        agent_id="bo-reviewer",
        expires_at=datetime.now(timezone.utc) - timedelta(days=1),
    )
    resp = world["client"].post("/api/admin/agents/bo-reviewer/revoke-tokens", headers=_auth(world["admin_token"]))
    assert resp.status_code == 200 and resp.json()["revoked"] == 2
    assert access_token_repo().list_for_agent("bo-reviewer", include_revoked=False) == []


def test_deleting_removes_the_agent_its_tokens_and_its_grants(world):
    from src.repositories import access_token_repo, agents_repo, audit_repo, resource_grants_repo

    resp = world["client"].delete("/api/admin/agents/ada-analyst", headers=_auth(world["admin_token"]))
    assert resp.status_code == 204, resp.text
    assert agents_repo().get_by_id("ada-analyst")["deleted_at"] is not None
    assert access_token_repo().list_for_agent("ada-analyst", include_revoked=False) == []
    assert [
        g for g in resource_grants_repo().list_all(resource_type="agent") if g["resource_id"] == "ada-analyst"
    ] == []
    rows, _ = audit_repo().query(action_in=["agent.admin_delete"])
    assert rows and rows[0]["resource"] == "agent:ada-analyst"
    listed = world["client"].get("/api/admin/agents", headers=_auth(world["admin_token"])).json()
    assert "ada-analyst" not in {row["id"] for row in listed["rows"]}


def test_a_half_finished_delete_can_be_retried_to_completion(world, monkeypatch):
    """The delete is several independent writes. If one fails after the
    soft-delete, the agent must not be stranded as a tombstone the route then
    404s on: the caller gets a retryable error, the audit row says cleanup was
    incomplete, and the retry finishes the job."""
    import app.api.agents_admin as owner_mod
    from src.repositories import agents_repo, audit_repo, resource_grants_repo

    calls = {"n": 0}

    def _flaky_cascade(agent_id):
        calls["n"] += 1
        if calls["n"] == 1:
            raise RuntimeError("object store down")

    monkeypatch.setattr(owner_mod, "_cascade_delete_agent_resources", _flaky_cascade)
    h = _auth(world["admin_token"])
    first = world["client"].delete("/api/admin/agents/ada-analyst", headers=h)
    assert first.status_code == 500 and first.json()["detail"]["code"] == "agent_cleanup_incomplete"
    assert agents_repo().get_by_id("ada-analyst")["deleted_at"] is not None  # tokens are dead from here
    def _params(row):
        raw = row["params"]
        return json.loads(raw) if isinstance(raw, str) else (raw or {})

    rows, _ = audit_repo().query(action_in=["agent.admin_delete"])
    assert rows and _params(rows[0])["cleanup_complete"] is False
    # The grant survived the failed attempt…
    assert [g for g in resource_grants_repo().list_all(resource_type="agent") if g["resource_id"] == "ada-analyst"]
    # …and the retry is accepted on the tombstone and finishes it.
    second = world["client"].delete("/api/admin/agents/ada-analyst", headers=h)
    assert second.status_code == 204
    assert not [g for g in resource_grants_repo().list_all(resource_type="agent") if g["resource_id"] == "ada-analyst"]
    rows, _ = audit_repo().query(action_in=["agent.admin_delete"])
    assert _params(rows[0])["cleanup_complete"] is True


def test_reach_is_decided_by_the_scope_modes_not_by_attachments():
    """The runtime passes an all-'all' agent straight through whatever its
    knowledge JSON says (`agent_is_passthrough`); the builder flips a mode to
    'selected' when something is attached. So a legacy row with attachments
    but open modes reaches everything its owner has, and must say so."""
    from app.services.admin_agents_inventory import reach_of

    open_modes = dict(plugins_mode="all", connections_mode="all", tables_mode="all", memory_mode="all")
    assert reach_of({**open_modes, "knowledge": ["pkg-1"], "plugins": []})["kind"] == "all"
    assert reach_of({**open_modes, "tables_mode": "selected", "knowledge": ["pkg-1"]}) == {
        "kind": "narrowed",
        "knowledge": 1,
        "plugins": 0,
        "tables_mode": "selected",
        "plugins_mode": "all",
        "connections_mode": "all",
        "memory_mode": "all",
    }


def test_reach_counts_connections_as_tools():
    from app.services.admin_agents_inventory import reach_of

    open_modes = dict(plugins_mode="selected", connections_mode="selected", tables_mode="selected", memory_mode="selected")
    assert reach_of({**open_modes, "knowledge": [], "plugins": [], "connections": ["asana", "jira"]}) == {
        "kind": "narrowed",
        "knowledge": 0,
        "plugins": 2,
        "tables_mode": "selected",
        "plugins_mode": "selected",
        "connections_mode": "selected",
        "memory_mode": "selected",
    }


def test_reach_modes_default_to_selected_when_unset():
    from app.services.admin_agents_inventory import reach_of

    reach = reach_of({})
    assert {reach[k] for k in ("tables_mode", "plugins_mode", "connections_mode", "memory_mode")} == {"selected"}


def test_the_default_agent_cannot_be_deleted_even_by_an_admin(world):
    resp = world["client"].delete(f"/api/admin/agents/{world['default_id']}", headers=_auth(world["admin_token"]))
    assert resp.status_code == 400
    assert resp.json()["detail"]["code"] == "default_agent_undeletable"


def test_an_unknown_or_deleted_agent_is_a_404(world):
    c, h = world["client"], _auth(world["admin_token"])
    assert c.delete(f"/api/admin/agents/{uuid.uuid4()}", headers=h).status_code == 404
    assert c.post(f"/api/admin/agents/{uuid.uuid4()}/revoke-tokens", headers=h).status_code == 404


# ─── edges ───────────────────────────────────────────────────────────────────


def test_the_spa_shell_is_refused_to_a_non_admin(world):
    resp = world["client"].get("/admin/agents", headers=_auth(world["analyst_token"], html=True))
    assert resp.status_code != 200
    assert "Ticket reviewer" not in resp.text
