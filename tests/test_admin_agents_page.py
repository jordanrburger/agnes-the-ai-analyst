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


def test_a_non_admin_cannot_open_the_inventory(world):
    resp = world["client"].get("/_legacy/admin/agents", headers=_auth(world["analyst_token"], html=True))
    assert resp.status_code != 200
    assert "Ticket reviewer" not in resp.text


def test_an_admin_sees_every_agent_whoever_owns_it(world):
    resp = world["client"].get("/_legacy/admin/agents", headers=_auth(world["admin_token"], html=True))
    assert resp.status_code == 200, resp.text
    body = resp.text
    for name in ("Revenue analyst", "Ticket reviewer"):
        assert name in body
    # Owners are named and linked to their People page.
    assert 'href="/admin/users/ada"' in body and 'href="/admin/users/bo"' in body
    # The scratch preview identity is machinery, not an agent anyone made.
    assert 'data-agent-id="bo-scratch"' not in body
    # It is a Content page (things people made), with its own sidebar row.
    assert "page_hero_title" not in body  # the set-variable is consumed, never printed
    assert "<h1" in body and ">Agents<" in body and 'href="/admin/agents"' in body


def test_a_platform_agent_is_named_and_cannot_be_deleted_even_by_an_admin(world):
    """The memory curator runs as an agent owned by a synthetic system account.
    It is part of the platform, not a person's leftover — the row says so and
    the admin verb refuses, server-side, not only in the markup."""
    from src.repositories import agents_repo, users_repo

    users_repo().create(id="sys-curator", email="memory-curator@system.local", name="Memory Curator")
    agents_repo().create(id="ag-curator", owner_user_id="sys-curator", name="Memory Curator", slug="memory-curator")
    body = world["client"].get("/_legacy/admin/agents", headers=_auth(world["admin_token"], html=True)).text
    row = body.split('data-agent-id="ag-curator"', 1)[1].split("</tr>", 1)[0]
    assert 'data-owner="System"' in row and ">System<" in row
    assert "Part of the platform" in row and 'data-adm-ag-delete="ag-curator"' not in row
    resp = world["client"].delete("/api/admin/agents/ag-curator", headers=_auth(world["admin_token"]))
    assert resp.status_code == 400 and resp.json()["detail"]["code"] == "system_agent_undeletable"
    assert agents_repo().get_by_id("ag-curator")["deleted_at"] is None


def test_a_share_on_a_leavers_agent_is_shown_as_paused(world):
    """The resolver refuses every session on an agent whose owner is
    deactivated, so a group named beside such an agent cannot actually use it;
    the cell must not read as a working share."""
    from src.repositories import resource_grants_repo

    resource_grants_repo().create(world["everyone_id"], "agent", "bo-reviewer", assigned_by="bo")
    body = world["client"].get("/_legacy/admin/agents", headers=_auth(world["admin_token"], html=True)).text
    row = body.split('data-agent-id="bo-reviewer"', 1)[1].split("</tr>", 1)[0]
    assert "paused while the owner is deactivated" in row
    ada = body.split('data-agent-id="ada-analyst"', 1)[1].split("</tr>", 1)[0]
    assert "paused while" not in ada


def test_default_agents_are_not_listed_unless_a_leaver_left_a_live_token_on_one(world):
    from src.repositories import access_token_repo, agents_repo

    bo_default = agents_repo().get_or_create_default("bo")
    body = world["client"].get("/_legacy/admin/agents", headers=_auth(world["admin_token"], html=True)).text
    assert f'data-agent-id="{world["default_id"]}"' not in body
    assert f'data-agent-id="{bo_default["id"]}"' not in body
    assert "1 agent belongs to people who have left" in body

    access_token_repo().create(
        id="tok-bo-default", user_id="bo", name="d", token_hash="hdd", prefix="pdd", agent_id=bo_default["id"]
    )
    body = world["client"].get("/_legacy/admin/agents", headers=_auth(world["admin_token"], html=True)).text
    row = body.split(f'data-agent-id="{bo_default["id"]}"', 1)[1].split("</tr>", 1)[0]
    assert 'data-owner="Left"' in row and 'data-leaver="on"' in row
    assert f'data-agent-id="{world["default_id"]}"' not in body


# ─── the actions ─────────────────────────────────────────────────────────────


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


def test_when_the_users_read_fails_owners_read_as_unknown_not_gone(world, monkeypatch):
    """A failed users read must not turn every owner into a departed one: the
    rows say "unknown", nobody is counted as a leaver, and the page still lists
    the agents — the fact the admin came for."""
    import app.services.admin_agents_inventory as inv

    real = inv.build_inventory

    def _broken_users():
        from src.repositories import users_repo as _users_repo

        repo = _users_repo()
        monkeypatch.setattr(type(repo), "list_all", lambda self: (_ for _ in ()).throw(RuntimeError("users down")))
        return real()

    monkeypatch.setattr(inv, "build_inventory", _broken_users)
    body = world["client"].get("/_legacy/admin/agents", headers=_auth(world["admin_token"], html=True)).text
    assert 'data-agent-id="bo-reviewer"' in body
    assert "Owner unknown" in body and 'data-owner="Unknown"' in body
    assert 'data-owner="Account gone"' not in body  # the facet OPTION may exist; no row may carry it
    assert "belong to people who have left" not in body and "belongs to people who have left" not in body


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
    # Gone from the inventory too.
    body = world["client"].get("/_legacy/admin/agents", headers=_auth(world["admin_token"], html=True)).text
    assert 'data-agent-id="ada-analyst"' not in body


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


def _reach_row(reach: dict, **row) -> dict:
    base = {"kind": "narrowed", "knowledge": 0, "plugins": 0}
    return {"owner_name": "Dana Smith", "owner_state": "active", **row, "reach": {**base, **reach}}


@pytest.mark.parametrize(
    "reach, row, text, extra, facet",
    [
        ({"kind": "all"}, {}, "Everything Dana can reach", None, "Everything the owner can reach"),
        (
            {"knowledge": 3, "plugins": 3, "packages": 2, "collections": 1, "skills": 2, "connections": 1},
            {},
            "Only what Dana attached: 3 data sources, 2 skills, 1 connection",
            None,
            "Only what was attached",
        ),
        ({}, {}, "Nothing attached yet", None, "Nothing attached yet"),
        (
            {"tables_mode": "all", "memory_mode": "all"},
            {},
            "Everything Dana can reach in data and memory, nothing else",
            None,
            "Everything in some areas",
        ),
        (
            {"skills": 1, "plugins": 1, "tables_mode": "all"},
            {},
            "Only what Dana attached: 1 skill",
            "Plus everything Dana can reach in data",
            "Only what was attached",
        ),
        ({"knowledge": 2}, {}, "Only what Dana attached: 2 items", None, "Only what was attached"),
        (
            {"kind": "all"},
            {"owner_name": "Memory Curator", "owner_state": "system"},
            "Everything Memory Curator can reach",
            None,
            "Everything the owner can reach",
        ),
        (
            {"kind": "all"},
            {"owner_name": None},
            "Everything the owner can reach",
            None,
            "Everything the owner can reach",
        ),
    ],
)
def test_reach_words_match_the_react_admin_list(reach, row, text, extra, facet):
    from app.services.admin_agents_inventory import reach_words

    assert reach_words(_reach_row(reach, **row)) == {"text": text, "extra": extra, "facet": facet}


def test_the_page_says_reach_in_plain_words(world):
    from src.repositories import agents_repo

    closed = {"plugins_mode": "selected", "connections_mode": "selected", "memory_mode": "selected"}
    agents_repo().create(
        id="ada-empty", owner_user_id="ada", name="Empty", slug="empty", tables_mode="selected", **closed
    )
    agents_repo().create(id="ada-tables", owner_user_id="ada", name="Tables", slug="tables", **closed)
    body = world["client"].get("/_legacy/admin/agents", headers=_auth(world["admin_token"], html=True)).text

    def row(agent_id: str) -> str:
        return body.split(f'data-agent-id="{agent_id}"', 1)[1].split("</tr>", 1)[0]

    assert "<span>Everything Ada can reach</span>" in row("ada-analyst")
    assert 'data-reach="Everything the owner can reach"' in row("ada-analyst")
    assert "<span>Nothing attached yet</span>" in row("ada-empty")
    assert 'data-reach="Nothing attached yet"' in row("ada-empty")
    assert "<span>Everything Ada can reach in data, nothing else</span>" in row("ada-tables")
    assert 'data-reach="Everything in some areas"' in row("ada-tables")
    assert "Narrowed" not in body and "pinned scope" not in body
    for facet in ("Everything the owner can reach", "Only what was attached", "Everything in some areas"):
        assert f'value="{facet}"' in body


def test_the_default_agent_cannot_be_deleted_even_by_an_admin(world):
    resp = world["client"].delete(f"/api/admin/agents/{world['default_id']}", headers=_auth(world["admin_token"]))
    assert resp.status_code == 400
    assert resp.json()["detail"]["code"] == "default_agent_undeletable"


def test_an_unknown_or_deleted_agent_is_a_404(world):
    c, h = world["client"], _auth(world["admin_token"])
    assert c.delete(f"/api/admin/agents/{uuid.uuid4()}", headers=h).status_code == 404
    assert c.post(f"/api/admin/agents/{uuid.uuid4()}/revoke-tokens", headers=h).status_code == 404


# ─── edges ───────────────────────────────────────────────────────────────────


def test_an_agent_whose_owner_account_is_gone_is_shown_apart_from_a_leaver(world):
    """A hard-deleted account leaves its agents behind with an owner id that
    resolves to nobody. That is a different state from a deactivated owner
    (nothing can authenticate as a missing account), so it gets its own pill
    and its own facet value — and still counts in the leaver strip."""
    from src.repositories import agents_repo

    agents_repo().create(id="orphan", owner_user_id="ghost-user", name="Orphaned helper", slug="orphaned-helper")
    body = world["client"].get("/_legacy/admin/agents", headers=_auth(world["admin_token"], html=True)).text
    row = body.split('data-agent-id="orphan"', 1)[1].split("</tr>", 1)[0]
    assert 'data-owner="Account gone"' in row
    assert ">Account gone<" in row
    assert "ghost-user" in row  # the raw id is the only thing left to show
    assert "2 agents belong to people who have left" in body


def test_show_only_these_filters_on_the_same_verdict_the_strip_counted(world):
    """The strip's link used to tick the two non-active Owner facets, which is
    a WIDER set than the strip counts: a leaver's tokenless default agent has
    an Owner of `Left` but offers no action, so the strip excludes it — and
    "Show only these" listed it anyway. One agent claimed, two shown.

    Both now read the same per-row verdict, rendered by the server from the
    predicate that produces `leaver_count`."""
    from src.repositories import agents_repo

    default = agents_repo().get_or_create_default("bo")
    body = world["client"].get("/_legacy/admin/agents", headers=_auth(world["admin_token"], html=True)).text

    def row_for(agent_id: str) -> str:
        return body.split(f'data-agent-id="{agent_id}"', 1)[1].split("</tr>", 1)[0]

    assert f'data-agent-id="{default["id"]}"' not in body

    # Bo's token-bearing agent: counted, and in the filtered set.
    assert 'data-leaver="on"' in row_for("bo-reviewer")

    # Ada is active — never a leaver whatever her tokens say.
    assert 'data-leaver=""' in row_for("ada-analyst")

    # The strip drives one facet, not two, and the engine owns the filtering.
    assert 'input type="checkbox" data-facet="leaver" value="on"' in body
    assert "{ key: 'leaver', attr: 'data-leaver', label: 'Left behind only', toggle: true }" in body
    strip_filter = body.split("function applyLeaverFilter()", 1)[1].split("\n  }", 1)[0]
    assert 'data-facet="leaver"' in strip_filter
    assert "'Account gone'" not in strip_filter, (
        "ticking the Owner facets is the wider set the strip does not count"
    )

    # And the number the strip states is still only the actionable one.
    assert "1 agent belongs to people who have left" in body


def test_the_spa_shell_is_refused_to_a_non_admin(world):
    resp = world["client"].get("/admin/agents", headers=_auth(world["analyst_token"], html=True))
    assert resp.status_code != 200
    assert "Ticket reviewer" not in resp.text
