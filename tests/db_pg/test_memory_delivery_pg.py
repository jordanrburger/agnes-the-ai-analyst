from __future__ import annotations

from datetime import UTC, datetime

import pytest

pytestmark = pytest.mark.pg


@pytest.fixture
def world(pg_engine_with_schema, monkeypatch, tmp_path):
    monkeypatch.setenv("AGNES_DB_URL", str(pg_engine_with_schema.url))
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    from src import db_pg

    db_pg.dispose()
    db_pg.get_engine()
    from tests.db_pg._parity_sweep_util import _seed_pg_system_groups

    _seed_pg_system_groups(pg_engine_with_schema)
    from src.repositories import (
        improvement_proposals_repo,
        memory_domains_repo,
        resource_grants_repo,
        user_group_members_repo,
        user_groups_repo,
        users_repo,
    )

    for domain_id, slug in (("md_finance", "finance"), ("md_sales", "sales")):
        memory_domains_repo().ensure_seed(domain_id=domain_id, slug=slug, name=slug.title())
    users_repo().create(id="fin1", email="fin1@example.com", name="Fin")
    users_repo().create(id="both1", email="both1@example.com", name="Both")
    finance = user_groups_repo().create("Finance", created_by="test")
    sales = user_groups_repo().create("Sales", created_by="test")
    user_group_members_repo().add_member("fin1", finance["id"], "admin", "test")
    user_group_members_repo().add_member("both1", finance["id"], "admin", "test")
    user_group_members_repo().add_member("both1", sales["id"], "admin", "test")
    resource_grants_repo().create(finance["id"], "memory_domain", "md_finance", assigned_by="test")
    resource_grants_repo().create(sales["id"], "memory_domain", "md_sales", assigned_by="test")

    def approve(statement, *, domains, audience="all"):
        from src.corporate_memory.review import decide

        proposal = improvement_proposals_repo().create(
            action="create",
            subject=statement[:40],
            payload={
                "title": statement[:40],
                "statement": statement,
                "entities": [],
                "scope": audience,
                "domain_ids": list(domains),
                "conflict_item_ids": [],
            },
        )
        return decide(proposal["id"], decision="approve", actor_id="admin1")["item"]["id"]

    return approve


def _ids(items):
    return [i["id"] for i in items]


def _gid(name):
    from src.repositories import user_groups_repo

    return user_groups_repo().get_by_name(name)["id"]


def _group(name):
    return f"group:{_gid(name)}"


def test_a_user_receives_items_in_their_granted_domains_and_groups(world):
    from src.corporate_memory.delivery import audience_for, select_items

    finance_item = world("Payroll closes on day three.", domains=["md_finance"])
    sales_item = world("Discounts above eighteen percent need approval.", domains=["md_sales"])
    sales_group_item = world("Sales targets are set quarterly.", domains=["md_finance"], audience=_group("Sales"))
    fin1 = audience_for({"id": "fin1", "email": "fin1@example.com"})
    both1 = audience_for({"id": "both1", "email": "both1@example.com"})
    assert _gid("Finance") in fin1.reader.group_ids and _gid("Sales") not in fin1.reader.group_ids
    assert _ids(select_items(fin1)) == [finance_item]
    assert set(_ids(select_items(both1))) == {finance_item, sales_item, sales_group_item}
    assert _ids(select_items(both1, domain_id="md_sales")) == [sales_item]


def test_an_item_approved_for_a_group_id_reaches_its_members_after_a_rename(world):
    from src.corporate_memory.delivery import audience_for, select_items
    from src.repositories import user_groups_repo

    item_id = world("Sales targets are set quarterly.", domains=["md_finance"], audience=_group("Sales"))
    both1 = {"id": "both1", "email": "both1@example.com"}
    assert _ids(select_items(audience_for(both1))) == [item_id]
    user_groups_repo().update(_gid("Sales"), name="Revenue")
    assert _ids(select_items(audience_for(both1))) == [item_id]
    assert _ids(select_items(audience_for({"id": "fin1", "email": "fin1@example.com"}))) == []


def test_an_unknown_caller_receives_nothing(world):
    from src.corporate_memory.delivery import audience_for, select_items

    world("Payroll closes on day three.", domains=["md_finance"])
    world("Company holidays follow the national calendar.", domains=[])
    assert select_items(audience_for({})) == []
    assert select_items(audience_for({"id": "nobody"})) == []


def test_an_agent_principal_is_narrowed_to_its_scope_and_both_peoples_groups(world):
    from app.auth.session_principal import AgentPrincipal
    from src.corporate_memory.delivery import audience_for, select_items

    finance_item = world("Payroll closes on day three.", domains=["md_finance"])
    world("Discounts above eighteen percent need approval.", domains=["md_sales"])
    world("Finance close calendar is shared.", domains=["md_finance"], audience=_group("Sales"))
    world("Company holidays follow the national calendar.", domains=[])
    agent = AgentPrincipal(
        session_id="s1",
        agent_id="a1",
        owner_user_id="both1",
        owner_email="both1@example.com",
        intersection={"memory_domain": frozenset({"md_finance"})},
        caller_user_id="fin1",
        caller_email="fin1@example.com",
    )
    audience = audience_for(agent)
    assert audience.restricted is True
    assert _gid("Finance") in audience.reader.group_ids and _gid("Sales") not in audience.reader.group_ids
    assert _ids(select_items(audience)) == [finance_item]


def test_a_co_session_gets_only_items_every_participant_may_see(world):
    from app.auth.session_principal import SessionPrincipal
    from src.corporate_memory.delivery import audience_for, select_items

    finance_item = world("Payroll closes on day three.", domains=["md_finance"])
    world("Finance close calendar is shared.", domains=["md_finance"], audience=_group("Sales"))
    world("Discounts above eighteen percent need approval.", domains=["md_sales"])
    co_session = SessionPrincipal(
        session_id="co1",
        participant_user_ids=["fin1", "both1"],
        participant_emails=["fin1@example.com", "both1@example.com"],
        intersection={"memory_domain": frozenset({"md_finance"})},
    )
    audience = audience_for(co_session)
    assert audience.restricted is True
    assert _gid("Finance") in audience.reader.group_ids and _gid("Sales") not in audience.reader.group_ids
    assert _ids(select_items(audience)) == [finance_item]


def test_the_agent_bundle_keeps_its_shape_and_its_budget(world):
    from src.corporate_memory.delivery import agent_bundle

    item_id = world("Payroll closes on day three.", domains=["md_finance"])
    bundle = agent_bundle({"id": "fin1"}, budget_tokens=6000, now=datetime(2026, 10, 9, tzinfo=UTC))
    assert bundle["mandatory"] == []
    assert [i["id"] for i in bundle["approved"]] == [item_id]
    assert bundle["approved"][0]["revision"] == 1
    assert bundle["token_budget"] == 6000
    assert 0 < bundle["token_estimate"] <= 6000


def test_the_domain_bundle_renders_the_selection(world):
    from src.corporate_memory.delivery import audience_for, domain_bundle
    from src.repositories import memory_domains_repo

    item_id = world("Payroll closes on day three.", domains=["md_finance"])
    body, items = domain_bundle(audience_for({"id": "fin1"}), memory_domains_repo().get("md_finance"))
    assert _ids(items) == [item_id]
    assert f"_Memory item {item_id}, revision 1_" in body


def test_a_shared_agent_carries_its_owners_domain_scope(world):
    from app.auth.session_principal import AgentPrincipal
    from src.corporate_memory.delivery import audience_for, select_items
    from src.repositories import user_group_members_repo, user_groups_repo, users_repo

    users_repo().create(id="sales2", email="sales2@example.com", name="Sales Two")
    sales = user_groups_repo().get_by_name("Sales")
    user_group_members_repo().add_member("sales2", sales["id"], "admin", "test")
    open_item = world("Payroll closes on day three.", domains=["md_finance"])
    world("Finance close calendar is restricted.", domains=["md_finance"], audience=_group("Finance"))
    agent = AgentPrincipal(
        session_id="s2",
        agent_id="a2",
        owner_user_id="both1",
        owner_email="both1@example.com",
        intersection={"memory_domain": frozenset({"md_finance"})},
        caller_user_id="sales2",
        caller_email="sales2@example.com",
    )
    audience = audience_for(agent)
    assert audience.reader.group_ids == frozenset({_gid("Sales")})
    assert audience.domain_ids == frozenset({"md_finance"})
    assert _ids(select_items(audience)) == [open_item]


def test_an_admin_gets_every_domain_but_only_their_groups(world):
    from src.corporate_memory.delivery import audience_for, select_items
    from src.repositories import user_group_members_repo, user_groups_repo

    admin_group = user_groups_repo().get_by_name("Admin")
    user_group_members_repo().add_member("fin1", admin_group["id"], "admin", "test")
    open_item = world("Discounts above eighteen percent need approval.", domains=["md_sales"])
    world("Sales targets are set quarterly.", domains=["md_sales"], audience=_group("Sales"))
    audience = audience_for({"id": "fin1", "email": "fin1@example.com"})
    assert audience.domain_ids is None
    assert _ids(select_items(audience)) == [open_item]


def test_an_admin_who_paused_admin_mode_gets_only_their_groups_domains(world):
    from app.auth import elevation
    from src.corporate_memory.delivery import audience_for, select_items
    from src.repositories import user_group_members_repo, user_groups_repo

    admin_group = user_groups_repo().get_by_name("Admin")
    user_group_members_repo().add_member("fin1", admin_group["id"], "admin", "test")
    finance_item = world("Invoices are paid within thirty days.", domains=["md_finance"])
    sales_item = world("Discounts above eighteen percent need approval.", domains=["md_sales"])
    fin1 = {"id": "fin1", "email": "fin1@example.com"}

    paused = elevation.set_paused_for_request(True)
    caller = elevation.set_caller_for_request("fin1")
    try:
        audience = audience_for(fin1)
    finally:
        elevation.reset_caller_for_request(caller)
        elevation.reset_for_request(paused)
    assert audience.domain_ids == frozenset({"md_finance"})
    assert _ids(select_items(audience)) == [finance_item]

    assert sorted(_ids(select_items(audience_for(fin1)))) == sorted([finance_item, sales_item])


def test_domain_views_list_and_count_only_what_the_caller_receives(world, monkeypatch):
    from app.api.stack_views import domain_detail_payload
    from src.corporate_memory import delivery
    from src.corporate_memory.delivery import audience_for
    from src.corporate_memory.domain_items import counts_by_domain

    open_item = world("Payroll closes on day three.", domains=["md_finance"])
    world("Sales targets are set quarterly.", domains=["md_finance"], audience=_group("Sales"))
    fin1 = {"id": "fin1", "email": "fin1@example.com"}
    assert counts_by_domain() == {}
    assert domain_detail_payload("md_finance", fin1)["items"] == []

    monkeypatch.setattr(
        delivery,
        "get_memory_config",
        lambda: {"enabled": True, "approval_policy": "review", "min_distinct_users": 2},
    )
    assert [i["id"] for i in domain_detail_payload("md_finance", fin1)["items"]] == [open_item]
    assert counts_by_domain(audience_for(fin1)) == {"md_finance": 1}
    assert counts_by_domain() == {"md_finance": 2}
