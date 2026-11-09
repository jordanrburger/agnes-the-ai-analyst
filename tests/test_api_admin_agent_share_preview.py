"""GET /api/admin/agents/{id}/share-preview: what a group would get."""

from __future__ import annotations

import uuid

import pytest

from src.repositories import (
    agents_repo,
    data_packages_repo,
    mcp_sources_repo,
    resource_grants_repo,
    table_registry_repo,
    tool_registry_repo,
    user_group_members_repo,
    user_groups_repo,
    users_repo,
)
from src.repositories.tool_registry import PASSTHROUGH


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _url(agent_id: str, group_id: str) -> str:
    return f"/api/admin/agents/{agent_id}/share-preview?group_id={group_id}"


@pytest.fixture
def world(seeded_app):
    users_repo().create(id="dana", email="dana@test.com", name="Dana Novak")
    owners = user_groups_repo().create(name="Owners", description="")["id"]
    sales = user_groups_repo().create(name="Sales", description="")["id"]
    user_group_members_repo().add_member("dana", owners, source="admin")

    tables = []
    for name in ("gl_entries", "gl_accounts", "fx_rates", "budgets"):
        tid = f"t_{name}"
        table_registry_repo().register(id=tid, name=name)
        tables.append(tid)
    pkg = data_packages_repo().create(
        name="Finance", slug="finance", description=None, icon=None, color=None, created_by="dana"
    )
    for tid in tables:
        data_packages_repo().add_table(pkg, tid, added_by="dana")
    resource_grants_repo().create(owners, "data_package", pkg, assigned_by="dana")

    tag = uuid.uuid4().hex[:6]
    source_id = f"src_{tag}"
    mcp_sources_repo().upsert(
        id=source_id,
        name="Tracker",
        transport="http",
        url=f"https://{tag}.example.com/mcp",
        auth_method="bearer",
        scope="per_user",
    )
    for suffix, mutating in (("read", False), ("write", True)):
        tool_id = f"{source_id}.{suffix}"
        tool_registry_repo().upsert(
            tool_id=tool_id,
            source_id=source_id,
            original_name=suffix,
            exposed_name=f"{suffix}_{tag}",
            mode=PASSTHROUGH,
            description="",
            mutating=mutating,
        )
        tool_registry_repo().add_grant(tool_id, owners, allow_mutating=mutating)

    agent_id = str(uuid.uuid4())
    agents_repo().create(
        id=agent_id,
        owner_user_id="dana",
        name="Analyst",
        slug="analyst",
        status="ready",
        tables_mode="selected",
        plugins_mode="selected",
        connections_mode="selected",
        memory_mode="selected",
    )
    agents_repo().set_scope(agent_id, [("data_package", pkg), ("connection", source_id)])
    return {**seeded_app, "agent_id": agent_id, "pkg": pkg, "sales": sales, "owners": owners, "source_id": source_id}


def _get(world, group_id, token="admin_token"):
    return world["client"].get(_url(world["agent_id"], group_id), headers=_auth(world[token]))


def test_non_admin_is_refused(world):
    assert _get(world, world["sales"], "analyst_token").status_code == 403


def test_unknown_agent_and_group_are_404(world):
    r = world["client"].get(_url("nope", world["sales"]), headers=_auth(world["admin_token"]))
    assert r.status_code == 404
    assert _get(world, "no-such-group").status_code == 404


def test_attached_items_are_typed_and_described(world):
    body = _get(world, world["sales"]).json()
    assert body["everything_areas"] == []
    by_type = {i["type"]: i for i in body["items"]}
    assert set(by_type) == {"data_package", "connection"}
    pkg = by_type["data_package"]
    assert pkg["name"] == "Finance"
    assert pkg["href"] == "/catalog/p/finance"
    assert pkg["detail"] == "4 tables"
    assert pkg["table_count"] == 4
    assert len(pkg["tables"]) == 4
    assert pkg["group_has"] is False
    conn = by_type["connection"]
    assert conn["name"] == "Tracker"
    assert conn["detail"] == "1 read tool, 1 write tool"
    assert conn["can_change_data"] is True
    assert conn["href"] == f"/connections/{world['source_id']}"
    assert {"new_for_group", "can_change_data"} <= set(body["flags"])


def _connection_item(world):
    return next(i for i in _get(world, world["sales"]).json()["items"] if i["type"] == "connection")


def test_connection_carries_its_catalog_logo(world):
    # An instance-local URL is not in the catalog: no slug, so the SPA falls back to a monogram.
    conn = _connection_item(world)
    assert conn["catalog_slug"] is None
    assert conn["has_icon"] is False
    assert conn["display_name"] == "Tracker"
    # Registered at a catalog endpoint with a shipped logo.
    mcp_sources_repo().upsert(
        id=world["source_id"],
        name="Slack",
        transport="http",
        url="https://mcp.slack.com/mcp/",
        auth_method="bearer",
        scope="per_user",
    )
    conn = _connection_item(world)
    assert conn["catalog_slug"] == "slack"
    assert conn["has_icon"] is True
    assert conn["display_name"] == "Slack"
    # Non-connection rows never carry one.
    pkg = next(i for i in _get(world, world["sales"]).json()["items"] if i["type"] == "data_package")
    assert pkg["catalog_slug"] is None
    assert pkg["has_icon"] is False


def test_connection_in_the_catalog_without_a_logo_says_so(world, monkeypatch):
    from src import mcp_catalog

    entry = {
        **mcp_catalog.load_catalog()[0],
        "slug": "no-such-logo-xyz",
        "endpoint": "https://logo-less.example.com/mcp",
    }
    monkeypatch.setattr(mcp_catalog, "load_catalog", lambda: [entry])
    mcp_sources_repo().upsert(
        id=world["source_id"],
        name="Tracker",
        transport="http",
        url="https://logo-less.example.com/mcp",
        auth_method="bearer",
        scope="per_user",
    )
    conn = _connection_item(world)
    assert conn["catalog_slug"] == "no-such-logo-xyz"
    assert conn["has_icon"] is False


def test_group_has_reflects_an_existing_grant(world):
    resource_grants_repo().create(world["sales"], "data_package", world["pkg"], assigned_by="dana")
    body = _get(world, world["sales"]).json()
    pkg = next(i for i in body["items"] if i["type"] == "data_package")
    assert pkg["group_has"] is True


def test_connection_identity_follows_sign_in_mode(world, monkeypatch):
    import app.api.mcp_policy as policy

    monkeypatch.setattr(policy, "agent_sign_in_modes", lambda _a: {world["source_id"]: "owner"})
    body = _get(world, world["sales"]).json()
    conn = next(i for i in body["items"] if i["type"] == "connection")
    assert conn["acts_as_owner"] is True
    assert conn["detail"] == "1 read tool, 1 write tool"  # the row's own marks say whose login it is
    assert "acts_as_owner" in body["flags"]

    monkeypatch.setattr(policy, "agent_sign_in_modes", lambda _a: {})
    conn = next(i for i in _get(world, world["sales"]).json()["items"] if i["type"] == "connection")
    assert conn["acts_as_owner"] is False

    monkeypatch.setattr(policy, "agent_sign_in_modes", lambda _a: None)
    conn = next(i for i in _get(world, world["sales"]).json()["items"] if i["type"] == "connection")
    assert conn["acts_as_owner"] is None


def test_everything_mode_lists_what_the_owner_reaches_today(world):
    agents_repo().update(world["agent_id"], tables_mode="all")
    body = _get(world, world["sales"]).json()
    assert body["everything_areas"] == ["data"]
    assert "all_data" in body["flags"]
    packages = [i for i in body["items"] if i["type"] == "data_package"]
    assert [p["id"] for p in packages] == [world["pkg"]]


def test_everything_mode_is_capped(world, monkeypatch):
    import app.services.agent_share_preview as svc

    monkeypatch.setattr(svc, "EVERYTHING_CAP", 1)
    pkg2 = data_packages_repo().create(
        name="Ops", slug="ops", description=None, icon=None, color=None, created_by="dana"
    )
    resource_grants_repo().create(world["owners"], "data_package", pkg2, assigned_by="dana")
    agents_repo().update(world["agent_id"], tables_mode="all")
    body = _get(world, world["sales"]).json()
    assert len([i for i in body["items"] if i["area"] == "data"]) == 1
    assert body["truncated"] == {"data": 1}
    # The split counts everything the area reaches, not just the rows shown.
    counts = body["area_counts"]["data"]
    assert counts["total"] == 2
    assert counts["new"] + counts["has"] + counts["unknown"] == 2
    assert counts["new"] == 2


def test_everyone_target_has_no_group_has_and_flags_everyone(world):
    body = _get(world, "everyone").json()
    assert body["is_everyone"] is True
    assert "everyone" in body["flags"]
    assert all(i["group_has"] is None for i in body["items"])


def test_draft_and_deactivated_owner_are_flagged(world):
    agents_repo().update(world["agent_id"], status="draft")
    users_repo().update("dana", active=False)
    flags = _get(world, world["sales"]).json()["flags"]
    assert {"draft", "owner_deactivated"} <= set(flags)


def test_a_failing_sub_read_degrades_instead_of_failing(world, monkeypatch):
    import app.services.agent_share_preview as svc

    def _boom(*_a, **_k):
        raise RuntimeError("down")

    monkeypatch.setattr(svc, "_grant_audiences", _boom)
    monkeypatch.setattr("src.agent_scope_intersection.resolve_agent_authority", _boom)
    r = _get(world, world["sales"])
    assert r.status_code == 200, r.text
    pkg = next(i for i in r.json()["items"] if i["type"] == "data_package")
    assert pkg["group_has"] is None
    body = r.json()
    assert body["severity"] == "blocked"
    assert body["severity_reasons"] == ["unverified"]
    assert "Couldn't check" in body["why"]


def test_all_data_mode_lists_tables_outside_any_package(world):
    table_registry_repo().register(id="t_loose", name="loose_table", description="A table nobody packaged")
    resource_grants_repo().create(world["owners"], "table", "t_loose", assigned_by="dana")
    agents_repo().update(world["agent_id"], tables_mode="all")
    body = _get(world, world["sales"]).json()
    tables = [i for i in body["items"] if i["type"] == "table"]
    assert [t["id"] for t in tables] == ["t_loose"]
    assert tables[0]["name"] == "loose_table"
    assert tables[0]["href"] == "/catalog/t/t_loose"
    assert tables[0]["detail"] == "A table nobody packaged"
    # Package members are not repeated as loose tables.
    assert not any(i["id"] == "t_gl_entries" for i in body["items"])


def _store_rows():
    return [{"id": "ent-1", "name": "pdf-reader", "type": "skill", "description": "Reads PDFs"}]


def test_skills_include_the_owners_store_installs(world, monkeypatch):
    import app.services.agent_share_preview as svc

    monkeypatch.setattr(svc, "_store_installs", lambda _owner: _store_rows())
    agents_repo().update(world["agent_id"], plugins_mode="all")
    skills = [i for i in _get(world, world["sales"]).json()["items"] if i["type"] == "skill"]
    assert [(s["id"], s["name"], s["group_has"]) for s in skills] == [("ent-1", "pdf-reader", None)]

    # Selected: only an install the scope names, by id or store/<name>.
    agents_repo().update(world["agent_id"], plugins_mode="selected")
    assert not [i for i in _get(world, world["sales"]).json()["items"] if i["type"] == "skill"]
    agents_repo().set_scope(world["agent_id"], [("plugin", "store/pdf-reader")])
    skills = [i for i in _get(world, world["sales"]).json()["items"] if i["type"] == "skill"]
    assert [s["id"] for s in skills] == ["ent-1"]


def test_owner_only_connections_are_left_out_and_named(world, monkeypatch):
    import app.api.mcp_policy as policy

    monkeypatch.setattr(policy, "agent_sign_in_modes", lambda _a: {world["source_id"]: "owner_only"})
    body = _get(world, world["sales"]).json()
    assert not [i for i in body["items"] if i["type"] == "connection"]
    assert body["owner_only_connections"] == ["Tracker"]
    assert "acts_as_owner" not in body["flags"]
    assert "can_change_data" not in body["flags"]


def test_a_selected_connection_the_owner_can_no_longer_use_is_not_new_access(world, monkeypatch):
    import app.api.mcp_passthrough as passthrough

    assert [i for i in _get(world, world["sales"]).json()["items"] if i["type"] == "connection"]
    monkeypatch.setattr(passthrough, "_visible_passthrough_tools", lambda _caller: [])
    body = _get(world, world["sales"]).json()
    assert not [i for i in body["items"] if i["type"] == "connection"]
    assert "connections" not in body["area_counts"]


def test_all_param_lifts_the_cap(world, monkeypatch):
    import app.services.agent_share_preview as svc

    monkeypatch.setattr(svc, "EVERYTHING_CAP", 1)
    pkg2 = data_packages_repo().create(
        name="Ops", slug="ops", description=None, icon=None, color=None, created_by="dana"
    )
    resource_grants_repo().create(world["owners"], "data_package", pkg2, assigned_by="dana")
    agents_repo().update(world["agent_id"], tables_mode="all")
    url = _url(world["agent_id"], world["sales"]) + "&all=1"
    body = world["client"].get(url, headers=_auth(world["admin_token"])).json()
    assert len([i for i in body["items"] if i["area"] == "data"]) == 2
    assert body["truncated"] == {}


def test_every_table_name_of_a_package_is_sent(world, monkeypatch):
    for n in range(60):
        tid = f"extra_{n}"
        table_registry_repo().register(id=tid, name=f"extra_{n:02d}")
        data_packages_repo().add_table(world["pkg"], tid, added_by="dana")
    body = _get(world, world["sales"]).json()
    pkg = next(i for i in body["items"] if i["type"] == "data_package")
    assert pkg["table_count"] == 64
    assert len(pkg["tables"]) == 64


def test_flags_see_rows_beyond_the_display_cap(world, monkeypatch):
    import app.services.agent_share_preview as svc

    monkeypatch.setattr(svc, "EVERYTHING_CAP", 1)
    extra = [
        data_packages_repo().create(
            name=f"P{n}", slug=f"p{n}", description=None, icon=None, color=None, created_by="dana"
        )
        for n in range(3)
    ]
    for pkg in extra:
        resource_grants_repo().create(world["owners"], "data_package", pkg, assigned_by="dana")
    everything = [world["pkg"], *extra]
    # The group holds every package but one, whichever one that is.
    for pkg in sorted(everything)[1:]:
        resource_grants_repo().create(world["sales"], "data_package", pkg, assigned_by="dana")
    agents_repo().update(world["agent_id"], tables_mode="all")
    body = _get(world, world["sales"]).json()
    assert len([i for i in body["items"] if i["area"] == "data"]) == 1
    assert "new_for_group" in body["flags"]


def test_connection_group_has_needs_the_source_to_be_visible(world):
    from src.repositories import tool_registry_repo as tools

    for suffix in ("read", "write"):
        tools().add_grant(f"{world['source_id']}.{suffix}", world["sales"])
    conn = lambda: next(i for i in _get(world, world["sales"]).json()["items"] if i["type"] == "connection")  # noqa: E731
    assert conn()["group_has"] is True
    resource_grants_repo().create(world["owners"], "mcp_source", world["source_id"], assigned_by="dana")
    assert conn()["group_has"] is False
    resource_grants_repo().create(world["sales"], "mcp_source", world["source_id"], assigned_by="dana")
    assert conn()["group_has"] is True


def test_other_access_names_what_else_the_owner_carries(world):
    resource_grants_repo().create(world["owners"], "recipe", "r1", assigned_by="dana")
    body = _get(world, world["sales"]).json()
    assert "recipes" in body["other_access"]
    assert "chats" not in body["other_access"]


def test_area_counts_split_every_area_for_the_group(world):
    body = _get(world, world["sales"]).json()
    assert body["area_counts"]["data"] == {"total": 1, "new": 1, "has": 0, "unknown": 0}
    assert body["area_counts"]["connections"]["total"] == 1
    everyone = _get(world, "everyone").json()
    assert everyone["area_counts"]["data"] == {"total": 1, "new": 0, "has": 0, "unknown": 1}


def test_descriptions_are_sent_whole():
    from app.services.agent_share_preview import _short

    long = "word " * 60
    assert _short(f"  {long}\n") == long.strip()
    assert _short("") is None


def test_summary_for_the_requests_list_reads_off_the_preview(world):
    from app.services.agent_share_preview import summarize_share_preview

    summary = summarize_share_preview(_get(world, world["sales"]).json())
    assert summary["new_count"] == 2  # the package and the connection
    assert summary["total_count"] == 2
    assert summary["can_change_data"] is True
    everyone = summarize_share_preview(_get(world, "everyone").json())
    assert everyone["new_count"] is None  # Everyone says nothing about what a group holds


# ---------------------------------------------------------------------------
# Identity-aware "new", the shared counts, severity and the summary lines.
# ---------------------------------------------------------------------------


def _hold_everything(world):
    """The group already holds the package and both of the connection's tools."""
    resource_grants_repo().create(world["sales"], "data_package", world["pkg"], assigned_by="dana")
    for suffix in ("read", "write"):
        tool_registry_repo().add_grant(f"{world['source_id']}.{suffix}", world["sales"])


def _owner_login(monkeypatch, world):
    import app.api.mcp_policy as policy

    monkeypatch.setattr(policy, "agent_sign_in_modes", lambda _a: {world["source_id"]: "owner"})


def test_a_connection_run_as_the_owner_is_new_even_when_the_group_holds_it(world, monkeypatch):
    _hold_everything(world)
    conn = lambda: next(i for i in _get(world, world["sales"]).json()["items"] if i["type"] == "connection")  # noqa: E731
    assert conn()["group_has"] is True
    assert conn()["uses_own_login_today"] is False

    _owner_login(monkeypatch, world)
    body = _get(world, world["sales"]).json()
    item = next(i for i in body["items"] if i["type"] == "connection")
    assert item["acts_as_owner"] is True
    assert item["group_has"] is False
    assert item["uses_own_login_today"] is True
    assert body["summary"]["new_access"]["new_count"] == 1
    assert body["summary"]["new_access"]["has_count"] == 1
    assert body["area_counts"]["connections"]["new"] == 1
    assert "new_for_group" in body["flags"]


def test_counts_leave_memory_out_and_count_it_on_its_own(world):
    from src.repositories import memory_domains_repo

    domain = memory_domains_repo().create(
        name="Finance memory", slug="fin-mem", description="x", icon=None, color=None, created_by="dana"
    )
    domain_id = domain["id"] if isinstance(domain, dict) else domain
    resource_grants_repo().create(world["owners"], "memory_domain", domain_id, assigned_by="dana")
    agents_repo().set_scope(
        world["agent_id"],
        [("data_package", world["pkg"]), ("connection", world["source_id"]), ("memory_domain", domain_id)],
    )
    na = _get(world, world["sales"]).json()["summary"]["new_access"]
    assert (na["total_count"], na["new_count"], na["memory_count"]) == (2, 2, 1)
    summary = __import__("app.services.agent_share_preview", fromlist=["x"]).summarize_share_preview(
        _get(world, world["sales"]).json()
    )
    assert (summary["total_count"], summary["new_count"], summary["memory_count"]) == (2, 2, 1)


def test_summary_lines_come_from_the_server(world, monkeypatch):
    body = _get(world, world["sales"]).json()
    s = body["summary"]
    assert s["who"] == {"people": 0, "group_name": "Sales", "is_everyone": False}
    assert s["whose_login"]["owner_connections"] == []
    assert s["whose_login"]["each_person"] is True
    assert s["can_change"] == [f"Tracker · write"]
    _owner_login(monkeypatch, world)
    s = _get(world, world["sales"]).json()["summary"]
    assert s["whose_login"]["owner_connections"] == ["Tracker"]
    assert s["whose_login"]["each_person"] is False


def test_shared_service_logins_are_named(world):
    mcp_sources_repo().upsert(
        id=world["source_id"],
        name="Tracker",
        transport="http",
        url="https://x.example.com/mcp",
        auth_method="bearer",
        scope="shared",
    )
    s = _get(world, world["sales"]).json()["summary"]["whose_login"]
    assert s["shared_connections"] == ["Tracker"]
    assert s["each_person"] is False


def test_write_tools_are_named_in_human_words():
    from app.services.agent_share_preview import humanise_tool

    assert humanise_tool("update_deal_stage", "HubSpot") == "update deal stage"
    assert humanise_tool("hubspot_update_deal", "HubSpot") == "update deal"
    assert humanise_tool("createIssue", "Tracker") == "create issue"
    assert humanise_tool("hubspot", "HubSpot") == "hubspot"


def _facts(**kw):
    from app.services.agent_share_preview import ShareFacts

    return ShareFacts(**{"owner_name": "Dana Novak", "new_count": 0, "total_count": 3, **kw})


@pytest.mark.parametrize(
    "facts, severity, reason",
    [
        ({"owner_state": "deactivated"}, "blocked", "owner_deactivated"),
        ({"owner_state": "missing"}, "blocked", "owner_deactivated"),
        ({"is_everyone": True, "new_count": None}, "high", "everyone"),
        ({"all_data": True}, "high", "open_data"),
        ({"all_connections": True}, "high", "open_connections"),
        ({"acts_as_owner": True, "writes_as_owner": True}, "high", "writes_as_owner"),
        ({"acts_as_owner": True}, "review", "acts_as_owner"),
        ({"new_count": 2}, "review", "new_access"),
        ({"draft": True}, "review", "draft"),
        ({"can_change_data": True}, "review", "can_change_data"),
        ({"unchecked": True}, "review", "unchecked"),
        ({}, "low", None),
    ],
)
def test_severity_matrix(facts, severity, reason):
    from app.services.agent_share_preview import compute_severity

    got, reasons, why = compute_severity(_facts(**facts))
    assert got == severity
    if reason:
        assert reason in reasons
    else:
        assert reasons == []
    assert why


def test_blocked_beats_everything_and_high_beats_review():
    from app.services.agent_share_preview import compute_severity

    assert compute_severity(_facts(owner_state="deactivated", is_everyone=True))[0] == "blocked"
    assert compute_severity(_facts(all_data=True, new_count=4, draft=True))[0] == "high"


def test_why_lines_read_like_the_list():
    from app.services.agent_share_preview import compute_severity

    why = lambda **kw: compute_severity(_facts(**kw))[2]  # noqa: E731
    assert why(acts_as_owner=True, owner_connection_names=["Keboola"], new_count=5) == "Keboola as Dana · 5 new"
    assert (
        why(acts_as_owner=True, owner_connection_names=["Keboola"], new_count=1, new_owner_connections=1)
        == "Keboola as Dana · nothing else new"
    )
    assert (
        why(acts_as_owner=True, writes_as_owner=True, write_as_owner_names=["HubSpot"], new_count=18)
        == "Changes HubSpot as Dana · 18 new"
    )
    assert why(all_data=True, new_count=62) == "All of Dana’s data · 62 new"
    assert (
        why(is_everyone=True, new_count=None, all_data=True, all_connections=True)
        == "Everyone · all of Dana’s data and connections"
    )
    assert why(draft=True, new_count=3) == "Draft · 3 new"
    assert why() == "Gets the agent · nothing new"
    assert why(owner_state="deactivated") == "Owner deactivated. Decline it."
    for line in (why(all_data=True), why(draft=True, new_count=1), why(acts_as_owner=True)):
        assert " he " not in f" {line.lower()} " and " his " not in f" {line.lower()} "


def test_the_preview_rates_the_request(world, monkeypatch):
    body = _get(world, world["sales"]).json()
    assert body["severity"] == "review"
    assert "new_access" in body["severity_reasons"] and "can_change_data" in body["severity_reasons"]
    assert body["why"] == "2 new"
    assert _get(world, "everyone").json()["severity"] == "high"
    _owner_login(monkeypatch, world)
    high = _get(world, world["sales"]).json()
    assert high["severity"] == "high"  # a write tool runs as the owner
    assert high["why"].startswith("Changes Tracker as Dana")
    users_repo().update("dana", active=False)
    blocked = _get(world, world["sales"]).json()
    assert (blocked["severity"], blocked["why"]) == ("blocked", "Owner deactivated. Decline it.")


def test_a_group_that_holds_everything_read_only_is_low(world):
    tool_registry_repo().upsert(
        tool_id=f"{world['source_id']}.write",
        source_id=world["source_id"],
        original_name="write",
        exposed_name="write_x",
        mode=PASSTHROUGH,
        description="",
        mutating=False,
    )
    _hold_everything(world)
    body = _get(world, world["sales"]).json()
    assert body["severity"] == "low", body["severity_reasons"]
    assert body["why"] == "Gets the agent · nothing new"
    assert body["summary"]["can_change"] == []
