from __future__ import annotations

import os
from pathlib import Path

import pytest
import sqlalchemy as sa

from src.record_mentions import MentionIndex
from src.sharepoint_access.scope import read_scope_for_user
from src.source_anchors import NotOrganisationalMemory, SourceAnchorsDisabled
from tests.db_pg import test_source_anchors_pg as anchor_tests
from tests.db_pg.test_record_route_pg import _anchored, _metric, _node, _sweep, _table
from tests.db_pg.test_source_anchors_pg import (
    ADMIN,
    OWNER,
    READER,
    _anchors,
    _engine,
    _grant_table,
    _user,
    _write_config,
)

pytestmark = pytest.mark.pg_only

repo = anchor_tests.repo

ON = "  record_route: true\n  record_skills_memory: true\ncorporate_memory_v2:\n  enabled: true\n"
OTHER = "stranger"


@pytest.fixture(autouse=True)
def _object_store(monkeypatch):
    from tests.artifacts.fakes import FakeObjectStore

    monkeypatch.setattr("src.artifacts.store.artifacts_object_store", lambda: FakeObjectStore())


@pytest.fixture
def stranger(repo):
    from src.repositories import users_repo

    users_repo().create(id=OTHER, email=f"{OTHER}@test.com", name=OTHER)
    return OTHER


def _on() -> None:
    _write_config(True, extra=ON)


def _scope(user_id: str):
    return read_scope_for_user(_user(user_id))


def _data_dir() -> Path:
    return Path(os.environ["DATA_DIR"])


def _plugin(name: str = "tools", *, skill: str = "orders-guide", body: str = "Use `gold_orders`.") -> str:
    from src.repositories import marketplace_plugins_repo, marketplace_registry_repo

    registry = marketplace_registry_repo()
    if registry.get("mk") is None:
        registry.register(id="mk", name="Market", url="https://example.invalid/mk.git")
    plugins = marketplace_plugins_repo()
    current = [{"name": row["name"], "version": "1"} for row in plugins.list_all() if row["name"] != name]
    plugins.replace_for_marketplace("mk", [*current, {"name": name, "version": "1"}])
    skill_dir = _data_dir() / "marketplaces" / "mk" / "plugins" / name / "skills" / skill
    skill_dir.mkdir(parents=True, exist_ok=True)
    (skill_dir / "SKILL.md").write_text(f"---\nname: {skill}\ndescription: d\n---\n{body}\n")
    return f"curated/mk/{name}/skill/{skill}"


def _grant_plugin(user_id: str, name: str = "tools") -> None:
    from app.resource_types import ResourceType
    from src.repositories import resource_grants_repo, user_group_members_repo, user_groups_repo

    group = user_groups_repo().create(name=f"plugin-{user_id}-{name}", description=None, created_by="test")
    user_group_members_repo().add_member(user_id, group["id"], source="admin", added_by="test")
    resource_grants_repo().create(group["id"], ResourceType.MARKETPLACE_PLUGIN.value, f"mk/{name}", assigned_by="test")


def _store_skill(*, status: str = "approved", owner: str = OWNER, body: str = "Reads gold_orders.") -> str:
    from src.repositories import store_entities_repo

    entity_id = f"e{abs(hash((status, owner, body))) % 10**10}"
    store_entities_repo().create(
        id=entity_id,
        owner_user_id=owner,
        owner_username=owner,
        type="skill",
        name=f"skill-{entity_id}",
        description="d",
        category=None,
        version="1",
        visibility_status=status,
    )
    tree = _data_dir() / "store" / entity_id / "plugin" / "skills" / "s"
    tree.mkdir(parents=True, exist_ok=True)
    (tree / "SKILL.md").write_text(f"---\nname: s\n---\n{body}\n")
    return entity_id


def _item(
    item_id: str = "mem_1",
    *,
    scope: str = "all",
    statement: str = "Revenue comes from gold_orders.",
    entities: list[str] | None = None,
    title: str = "Revenue source",
) -> str:
    from src.repositories import memory_items_repo

    memory_items_repo().create_item(
        item_id=item_id,
        title=title,
        statement=statement,
        entities=entities,
        scope=scope,
        domain_ids=[],
        provenance="proposal",
        proposal_id=None,
        created_by=None,
    )
    return item_id


def _group_with(user_id: str) -> str:
    from src.repositories import user_group_members_repo, user_groups_repo

    group = user_groups_repo().create(name=f"memory-{user_id}", description=None, created_by="test")
    user_group_members_repo().add_member(user_id, group["id"], source="admin", added_by="test")
    return group["id"]


def _readable(repo, user_id: str, node: str | None) -> bool:
    from src.repositories.graph_pg import SubjectNotFound

    try:
        return bool(repo.claims(_scope(user_id), node)["claims"])
    except SubjectNotFound:
        return False


def _claims_row_count() -> int:
    with _engine().connect() as conn:
        return conn.execute(
            sa.text("SELECT count(*) FROM claims WHERE starts_with(corpus_id, 'anchor_memory')")
        ).scalar()


def test_a_plugin_skill_follows_the_plugin_grant_and_an_admin_gets_no_shortcut(repo):
    _on()
    _table("gold_orders")
    source = _plugin()
    _grant_plugin(READER)
    _sweep()
    node = _node("skill", source)

    assert _readable(repo, READER, node)
    assert not _readable(repo, OWNER, node)

    admin = _scope(ADMIN)
    assert not admin.unrestricted
    assert admin.anchors.reads.every_kind_all is False
    assert "orders-guide" not in str(repo.search(admin, q="orders-guide", type="skill"))

    _grant_plugin(ADMIN)
    assert "orders-guide" in str(repo.search(_scope(ADMIN), q="orders-guide", type="skill"))


def test_a_switched_off_plugin_hides_its_skills_and_comes_back(repo):
    from src.repositories import marketplace_plugins_repo

    _on()
    source = _plugin()
    _grant_plugin(READER)
    _sweep()
    node = _node("skill", source)
    assert _readable(repo, READER, node)

    marketplace_plugins_repo().set_admin_disabled("mk", "tools", True)
    assert _sweep(kinds=("skill",))["skill"]["deleted"] == 0
    assert not _readable(repo, READER, node)

    marketplace_plugins_repo().set_admin_disabled("mk", "tools", False)
    assert _readable(repo, READER, node)


def test_a_store_skill_reader_and_the_listing_route_share_one_rule(repo, stranger):
    from app.resource_types import ResourceType
    from app.store_audience import readable_store_entity_ids, store_audience
    from src.repositories import resource_grants_repo, store_entities_repo

    _on()
    approved = _store_skill(body="approved gold_orders")
    hidden = _store_skill(status="hidden", body="hidden gold_orders")
    pending = _store_skill(status="pending", body="pending gold_orders")
    group = _group_with(READER)
    resource_grants_repo().create(group, ResourceType.STORE_ENTITY.value, hidden, assigned_by="test")

    for user_id, expected in (
        (OTHER, {approved}),
        (READER, {approved, hidden}),
        (OWNER, {approved, hidden, pending}),
    ):
        user = _user(user_id)
        assert readable_store_entity_ids(user, "skill") == expected
        audience = store_audience(user)
        listed, _ = store_entities_repo().list(
            limit=100,
            type="skill",
            visibility_status=audience.statuses,
            include_owner_id=audience.owner_id,
            include_ids=list(audience.granted_ids),
        )
        assert {row["id"] for row in listed} == expected

    _sweep()
    node = _node("skill", f"flea/{hidden}")
    assert _readable(repo, READER, node)
    assert not _readable(repo, OTHER, node)


def test_memory_follows_its_audience_and_the_quote_is_the_statement(repo, stranger):
    _on()
    _table("gold_orders")
    open_item = _item("mem_all")
    group_item = _item("mem_group", scope=f"group:{_group_with(READER)}", statement="Group gold_orders fact.")
    _sweep()

    assert [c["quote"] for c in repo.claims(_scope(OTHER), _node("memory", open_item))["claims"]] == [
        "Revenue comes from gold_orders."
    ]
    assert _readable(repo, READER, _node("memory", group_item))
    assert not _readable(repo, OTHER, _node("memory", group_item))
    assert "Group gold_orders fact." not in str(repo.edges(_scope(OTHER), edge_type="mentions", include_claims=3))


@pytest.mark.parametrize("scope", ["user:someone", "agent:a1", "agent:a1/user:someone"])
def test_a_personal_item_is_never_written_whichever_path_tries(repo, scope):
    from src.repositories import graph_repo

    _on()
    personal = _item("mem_personal", scope=scope)
    _item("mem_org", statement="Organisation fact.")
    report = _sweep()
    assert report["memory"]["created"] == 1
    assert _anchored("memory") == {"mem_org"}

    anchors = _anchors()
    with pytest.raises(NotOrganisationalMemory):
        anchors.ensure_source_anchor(kind="memory", source_id=personal, name="t", source_hash="h")
    with pytest.raises(NotOrganisationalMemory):
        anchors.write_record(kind="memory", source_id=personal, name="t", source_hash="h", quote="Revenue")
    before = _claims_row_count()
    org = anchors.ensure_source_anchor(kind="memory", source_id="mem_org", name="Revenue source", source_hash="h")
    with pytest.raises(NotOrganisationalMemory):
        graph_repo().add_claim(
            fact_id=_node("memory", "mem_org"),
            corpus_file_id=org["corpus_file_id"],
            corpus_id=org["corpus_id"],
            file_sha256="h",
            quote="Text the item never said",
        )
    assert _claims_row_count() == before
    assert _anchored("memory") == {"mem_org"}


def test_a_retired_item_goes_at_once_and_the_sweep_catches_a_missed_hook(repo, monkeypatch):
    from src.corporate_memory.review import retire_item
    from src.repositories import memory_items_repo

    _on()
    _item("mem_a", statement="First gold_orders fact.", title="First fact")
    _item("mem_b", statement="Second gold_orders fact.", title="Second fact")
    _sweep()
    assert _anchored("memory") == {"mem_a", "mem_b"}

    retire_item("mem_a", actor_id=ADMIN)
    assert _anchored("memory") == {"mem_b"}

    memory_items_repo().retire("mem_b", by=ADMIN)
    assert _sweep()["memory"]["deleted"] == 1
    assert _anchored("memory") == set()


def test_an_edit_replaces_the_claim_and_an_unchanged_item_is_left_alone(repo):
    from src.repositories import memory_items_repo

    _on()
    _item("mem_edit", statement="Old gold_orders fact.")
    assert _sweep()["memory"]["created"] == 1
    assert _sweep()["memory"]["unchanged"] == 1

    memory_items_repo().add_revision(
        "mem_edit",
        title="Revenue source",
        statement="New fact, no table.",
        entities=None,
        scope="all",
        domain_ids=[],
        proposal_id=None,
        created_by=None,
    )
    assert _sweep()["memory"]["updated"] == 1
    assert [c["quote"] for c in repo.claims(_scope(READER), _node("memory", "mem_edit"))["claims"]] == [
        "New fact, no table."
    ]


def test_a_memory_edge_quotes_the_items_title_never_the_other_ends_name(repo):
    _on()
    _table("secret_table")
    _item("mem_secret", statement="Revenue comes from secret_table.", title="Revenue source")
    _sweep()

    scope = _scope(READER)
    edges = repo.edges(scope, edge_type="mentions", include_claims=3)
    assert len(edges["edges"]) == 1
    assert "secret_table" not in str(edges)
    assert "secret_table" not in str(repo.search(scope, q="secret_table", type="table"))
    node = repo.claims(scope, _node("memory", "mem_secret"))
    assert [c["quote"] for c in node["claims"]] == ["Revenue comes from secret_table."]


def test_question_three_answers_the_true_set(repo):
    _on()
    _table("gold_orders")
    _table("gold_people")
    _table("order")
    _metric("monthly_arr", display_name="monthly_arr")
    skill = _plugin(body="Reads `gold_orders` and monthly_arr, in priority order.")
    other = _plugin(name="other", skill="people-guide", body="Reads gold_people only.")
    store = _store_skill(body="Reads gold_orders.")
    _item("mem_text", statement="Revenue comes from gold_orders.", title="Text mention")
    _item("mem_entity", statement="No name here.", entities=["gold_orders"], title="Entity mention")
    _item("mem_none", statement="Orders ship in order.", title="No mention")
    _grant_plugin(ADMIN)
    _grant_plugin(ADMIN, "other")
    _grant_table("gold_orders", READER)
    _grant_plugin(READER)
    _grant_plugin(READER, "other")
    _sweep()

    table = _node("table", "gold_orders")
    found = repo.edges(_scope(READER), edge_type="mentions", dst_id=table, limit=100)
    assert {edge["src"] for edge in found["edges"]} == {
        _node("skill", skill),
        _node("skill", f"flea/{store}"),
        _node("memory", "mem_text"),
        _node("memory", "mem_entity"),
    }
    assert _node("skill", other) not in {edge["src"] for edge in found["edges"]}
    order = _node("table", "order")
    assert repo.edges(_scope(ADMIN), edge_type="mentions", dst_id=order, limit=100)["edges"] == []


def test_a_reader_of_the_skill_never_learns_a_table_it_cannot_read(repo):
    _on()
    _table("secret_table")
    source = _plugin(body="Reads secret_table for the board.")
    _grant_plugin(READER)
    _sweep()

    scope = _scope(READER)
    node = _node("skill", source)
    table = _node("table", "secret_table")
    found = repo.neighbors(scope, node, depth=1, include_claims=3)
    assert table in {row["id"] for row in found["nodes"]}
    assert "secret_table" not in str(found)
    assert "secret_table" not in str(repo.edges(scope, edge_type="mentions", include_claims=3))
    assert "secret_table" not in str(repo.search(scope, q="secret_table", type="table"))
    assert [c["quote"] for c in repo.claims(scope, found["edges"][0]["id"])["claims"]] == ["orders-guide"]


@pytest.mark.parametrize(
    ("target", "kind", "seed"),
    [
        ("src.marketplace_filter.readable_plugin_keys", "skill", "plugin"),
        ("app.store_audience.readable_store_entity_ids", "skill", "plugin"),
        ("src.corporate_memory.delivery.audience_for", "memory", "memory"),
    ],
)
def test_a_failing_reader_hides_its_claims(repo, monkeypatch, target, kind, seed):
    _on()
    if seed == "plugin":
        source = _plugin()
        _grant_plugin(READER)
    else:
        source = _item("mem_fail")
    _sweep()
    node = _node(kind, source)
    assert _readable(repo, READER, node)

    def broken(*_args, **_kwargs):
        raise RuntimeError("reader down")

    monkeypatch.setattr(target, broken)
    assert not _readable(repo, READER, node)


def test_the_switch_off_skips_the_sweep_hides_the_claims_and_refuses_a_write(repo):
    from src.record_route import forget_source_record

    _on()
    _item("mem_switch")
    source = _plugin()
    _grant_plugin(READER)
    _sweep()
    item_node, skill_node = _node("memory", "mem_switch"), _node("skill", source)

    _write_config(True, extra="  record_route: true\ncorporate_memory_v2:\n  enabled: true\n")
    report = _sweep()
    assert report["skill"]["status"] == report["memory"]["status"] == "skipped"
    assert _anchored("memory") == {"mem_switch"}
    assert not _readable(repo, READER, item_node)
    assert not _readable(repo, READER, skill_node)
    with pytest.raises(SourceAnchorsDisabled):
        _anchors().write_record(kind="memory", source_id="mem_switch", name="t", source_hash="h", quote="q")

    forget_source_record("memory", "mem_switch")
    assert _anchored("memory") == set()


def test_a_missing_plugin_folder_keeps_its_anchors_and_a_big_drop_stops_the_sweep(repo):
    import shutil

    from src.repositories import marketplace_plugins_repo

    _on()
    sources = {_plugin(name=f"p{i}", skill=f"skill-{i}") for i in range(8)}
    assert _sweep(kinds=("skill",))["skill"]["created"] == 8

    shutil.rmtree(_data_dir() / "marketplaces" / "mk" / "plugins" / "p0")
    assert _sweep(kinds=("skill",))["skill"]["deleted"] == 0
    assert _anchored("skill") == sources

    marketplace_plugins_repo().replace_for_marketplace("mk", [])
    stopped = _sweep(kinds=("skill",))["skill"]
    assert stopped["status"] == "stopped_large_delete"
    assert _anchored("skill") == sources


def test_the_sweep_after_a_sync_is_safe_to_rerun_and_never_raises(repo, monkeypatch):
    from src.record_route import sweep_skills_after_sync

    _on()
    source = _plugin()
    sweep_skills_after_sync()
    first = _anchors().anchor_hashes("skill")
    assert set(first) == {source}
    sweep_skills_after_sync()
    assert _anchors().anchor_hashes("skill") == first

    def broken(**_kwargs):
        raise RuntimeError("sweep down")

    monkeypatch.setattr("src.record_route.run_reconcile", broken)
    sweep_skills_after_sync()


def test_a_title_starting_with_a_bracket_gets_a_node_and_a_bare_mark_does_not(repo):
    _on()
    assert _anchors().anchor_hashes("memory") == {}
    _item("mem_bracket", title="[Draft] revenue source", statement="Fact one.")
    _item("mem_mark", title="/", statement="Fact two.")
    report = _sweep()
    assert report["memory"]["below_floor"] == 1
    assert _anchored("memory") == {"mem_bracket"}
    assert _readable(repo, READER, _node("memory", "mem_bracket"))


def test_a_citation_opens_each_new_kind_at_its_own_page(repo):
    _on()
    plugin = _plugin()
    store = _store_skill()
    _grant_plugin(READER)
    _item("mem_cite")
    _sweep()

    def record(kind: str, source: str) -> dict:
        return repo.claims(_scope(READER), _node(kind, source))["claims"][0]["source_record"]

    assert record("skill", plugin)["url"] == f"/marketplace/{plugin}"
    assert record("skill", plugin)["id"] == plugin
    assert record("skill", f"flea/{store}")["url"] == f"/marketplace/flea/{store}"
    assert record("memory", "mem_cite") == {
        "kind": "memory",
        "id": "mem_cite",
        "url": "/memory/items#mem_cite",
        "label": "memory",
    }


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Reads gold_orders daily.", True),
        ("Reads (gold_orders), daily.", True),
        ("In the source_gold_orders table.", False),
        ("See in.c-crm.gold_orders.", False),
        ("GOLD_ORDERS is different.", False),
    ],
)
def test_a_distinctive_name_matches_whole_and_exact(text, expected):
    index = MentionIndex()
    index.add_table("gold_orders", "t1")
    assert bool(index.in_text(text)) is expected


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Steps run in order. Then stop.", False),
        ("Sort by order date.", False),
        ("Join `order` on id.", True),
        ("Use order.total_amount here.", True),
        ("Use order.total_amount.", True),
        ("Host order.example.com is down.", False),
    ],
)
def test_a_common_word_table_needs_code_form(text, expected):
    index = MentionIndex()
    index.add_table("order", "t1")
    assert bool(index.in_text(text)) is expected


def test_a_common_word_metric_needs_backticks_and_entities_match_exactly():
    index = MentionIndex()
    index.add_metric("churn", "m1")
    index.add_table("order", "t1")
    assert not index.in_text("Track churn and mrr.churn here.")
    assert index.in_text("Track `churn` here.")
    assert {e.dst_id for e in index.in_entities(["churn", "order.arr", "Order", "ARR"])} == {"m1", "t1"}


def test_a_marketplace_sync_sweeps_skills_only_after_it_succeeds(repo, monkeypatch):
    import src.marketplace as marketplace
    from src.repositories import marketplace_registry_repo

    _on()
    source = _plugin()
    assert marketplace_registry_repo().get("mk") is not None
    monkeypatch.setattr(marketplace, "_sync_spec", lambda _spec: {"commit": "abc", "manifest_dir": None})
    monkeypatch.setattr(marketplace, "_refresh_plugin_cache", lambda *_a, **_k: 1)
    marketplace.sync_one("mk")
    assert _anchored("skill") == {source}

    def failing(_spec):
        raise RuntimeError("clone failed")

    other = _plugin(name="other", skill="people-guide")
    monkeypatch.setattr(marketplace, "_sync_spec", failing)
    with pytest.raises(RuntimeError):
        marketplace.sync_one("mk")
    assert _anchored("skill") == {source}
    assert other not in _anchored("skill")


def test_a_decided_retire_and_a_resolved_conflict_remove_the_records_after_commit(repo):
    from src.corporate_memory.review import decide
    from src.repositories import improvement_proposals_repo

    _on()
    for item_id in ("mem_keep", "mem_retire", "mem_loser"):
        _item(item_id, statement=f"Fact {item_id}.", title=f"Title {item_id}")
    _sweep()
    assert _anchored("memory") == {"mem_keep", "mem_retire", "mem_loser"}

    payload = {"statement": "Fact mem_keep.", "title": "Title mem_keep", "scope": "all", "domain_ids": []}
    proposals = improvement_proposals_repo()
    retire = proposals.create(action="retire", subject="s", target_id="mem_retire", payload=payload)
    decide(retire["id"], decision="approve", actor_id=ADMIN)
    assert _anchored("memory") == {"mem_keep", "mem_loser"}

    conflict = proposals.create(
        action="resolve_conflict",
        subject="s",
        target_id="mem_keep",
        payload={**payload, "conflict_item_ids": ["mem_keep", "mem_loser"]},
    )
    decide(conflict["id"], decision="approve", actor_id=ADMIN)
    assert _anchored("memory") == {"mem_keep"}


def test_a_service_account_gets_no_plugin_through_an_everyone_grant(repo):
    from app.resource_types import ResourceType
    from src.marketplace_filter import readable_plugin_keys
    from src.repositories import resource_grants_repo

    _on()
    _plugin()
    grants = resource_grants_repo()
    grants.create(_group_with(READER), ResourceType.MARKETPLACE_PLUGIN.value, "mk/tools", assigned_by="test", scope="everyone")
    assert ("mk", "tools") in readable_plugin_keys(_user(OWNER))

    with _engine().begin() as conn:
        conn.execute(sa.text("UPDATE users SET kind = 'service' WHERE id = :id"), {"id": OWNER})
    assert readable_plugin_keys(_user(OWNER)) == frozenset()


def _session(intersection: dict) -> object:
    from app.auth.session_principal import SessionPrincipal

    return SessionPrincipal(
        session_id="chat_1",
        participant_user_ids=[READER, OWNER],
        participant_emails=[f"{READER}@test.com", f"{OWNER}@test.com"],
        intersection=intersection,
    )


def _agent(intersection: dict, *, agent_id: str = "agent-1") -> object:
    from app.auth.session_principal import AgentPrincipal

    return AgentPrincipal(
        session_id="chat_1",
        agent_id=agent_id,
        owner_user_id=OWNER,
        owner_email=f"{OWNER}@test.com",
        intersection=intersection,
        caller_user_id=READER,
    )


def test_a_session_reads_only_what_its_live_intersection_holds(repo):
    from app.store_audience import readable_store_entity_ids
    from src.marketplace_filter import readable_plugin_keys

    _on()
    _plugin()
    _plugin(name="other", skill="people-guide")
    store = _store_skill()
    hidden = _store_skill(status="hidden", body="hidden")
    empty = _session({})
    assert readable_plugin_keys(empty) == frozenset()
    assert readable_store_entity_ids(empty, "skill") == frozenset()

    held = _session({"marketplace_plugin": frozenset({"mk/tools"}), "store_entity": frozenset({store, hidden})})
    assert readable_plugin_keys(held) == {("mk", "tools")}
    assert readable_store_entity_ids(held, "skill") == {store}


def test_an_agent_reads_a_plugin_only_when_its_owner_holds_it_and_its_scope_names_it(repo, monkeypatch):
    from app.store_audience import readable_store_entity_ids
    from src.marketplace_filter import readable_plugin_keys
    from src.repositories import user_curated_subscriptions_repo

    _on()
    _plugin()
    store = _store_skill()
    held = {"marketplace_plugin": frozenset({"mk/tools"}), "store_entity": frozenset({store})}
    assert readable_plugin_keys(_agent(held)) == frozenset()
    assert readable_store_entity_ids(_agent(held), "skill") == frozenset()
    monkeypatch.setattr("src.agent_scope_intersection.agent_scope_filter", lambda *_a: None)

    _grant_plugin(OWNER)
    user_curated_subscriptions_repo().subscribe(OWNER, "mk", "tools")
    assert readable_plugin_keys(_agent(held)) == {("mk", "tools")}
    assert readable_plugin_keys(_agent({"store_entity": frozenset({store})})) == frozenset()
    assert readable_store_entity_ids(_agent(held), "skill") == {store}

    monkeypatch.setattr(
        "src.agent_scope_intersection.agent_scope_filter", lambda *_a: frozenset({"something-else"})
    )
    assert readable_store_entity_ids(_agent(held), "skill") == frozenset()


def test_a_paused_admin_and_a_non_super_admin_do_not_reach_someone_elses_hidden_skill(repo, monkeypatch):
    from app.store_audience import readable_store_entity_ids

    _on()
    approved = _store_skill()
    hidden = _store_skill(status="hidden", body="hidden")
    own = _store_skill(status="hidden", owner=ADMIN, body="mine")
    admin = _user(ADMIN, is_admin=True)
    assert readable_store_entity_ids(admin, "skill") == {approved, hidden, own}

    with monkeypatch.context() as patch:
        patch.setattr("app.auth.elevation.elevation_paused", lambda *_a: True)
        assert readable_store_entity_ids(admin, "skill") == {approved, own}

    monkeypatch.setattr("app.auth.super_admin.super_admin_mode", lambda: True)
    monkeypatch.setattr("app.auth.super_admin.is_super_admin", lambda *_a, **_k: False)
    assert readable_store_entity_ids(admin, "skill") == {approved, own}


def test_a_name_of_only_underscores_has_no_letter_or_digit():
    from src.record_route import is_usable_name

    assert is_usable_name("[Draft] plan")
    assert is_usable_name("Q3")
    assert not is_usable_name("___")
    assert not is_usable_name("...")
    assert not is_usable_name("x")


def test_with_the_route_on_and_this_switch_off_nothing_is_written_and_admins_keep_the_fast_path(repo):
    from src.source_anchors import read_kind

    _write_config(True, extra="  record_route: true\ncorporate_memory_v2:\n  enabled: true\n")
    _table("gold_orders")
    _plugin()
    _store_skill()
    _item("mem_off")
    _grant_plugin(READER)

    report = _sweep()
    assert report["table"]["created"] == 1
    assert report["skill"]["status"] == report["memory"]["status"] == "skipped"
    with _engine().connect() as conn:
        anchors = conn.execute(sa.text("SELECT id FROM file_corpora WHERE starts_with(id, 'anchor_')")).scalars().all()
    assert set(anchors) == {"anchor_table"}
    assert read_kind("skill", _user(READER)) == frozenset()
    assert read_kind("memory", _user(READER)) == frozenset()
    assert _scope(ADMIN).anchors.reads.every_kind_all is True
    with pytest.raises(SourceAnchorsDisabled):
        _anchors().ensure_source_anchor(kind="skill", source_id="flea/x", name="x name", source_hash="h")


def test_an_unreadable_or_oversized_store_skill_keeps_its_links_and_reports_an_error(repo):
    _on()
    _table("gold_orders")
    _table("late_table")
    broken = _store_skill(body="Reads gold_orders.")
    grown = _store_skill(body="Also reads gold_orders.")
    late = _store_skill(body=f"{'x ' * 450_000}Reads late_table.")
    _sweep()
    for entity in (broken, grown):
        assert repo.edges(_scope(READER), edge_type="mentions", src_id=_node("skill", f"flea/{entity}"))["edges"]
    found = repo.edges(_scope(READER), edge_type="mentions", src_id=_node("skill", f"flea/{late}"))
    assert found["edges"][0]["dst"] == _node("table", "late_table")

    broken_md = _data_dir() / "store" / broken / "plugin" / "skills" / "s" / "SKILL.md"
    broken_md.unlink()
    broken_md.symlink_to(broken_md.parent / "missing.md")
    grown_md = _data_dir() / "store" / grown / "plugin" / "skills" / "s" / "SKILL.md"
    grown_md.write_text(f"---\nname: s\n---\n{'x ' * 600_000}\n")

    report = _sweep(kinds=("skill",))["skill"]
    assert report["status"] == "partial" and report["errors"] == 2 and report["deleted"] == 0
    for entity in (broken, grown):
        assert repo.edges(_scope(READER), edge_type="mentions", src_id=_node("skill", f"flea/{entity}"))["edges"]


def test_removing_a_kind_returns_admins_to_the_fast_path_and_leaves_no_claim_behind(repo):
    from src.record_route import RecordSwitchOn, remove_records
    from src.repositories import graph_repo

    off = "  record_route: true\ncorporate_memory_v2:\n  enabled: true\n"
    _write_config(True, extra=ON)
    _table("gold_orders")
    source = _plugin(body="Reads gold_orders.")
    _item("mem_gone", statement="Reads gold_orders.")
    _grant_plugin(READER)
    _sweep()
    skill_node, item_node = _node("skill", source), _node("memory", "mem_gone")
    assert _scope(ADMIN).anchors.reads.every_kind_all is False

    with pytest.raises(RecordSwitchOn):
        remove_records("skill")
    assert _anchored("skill") == {source}

    _write_config(True, extra=off)
    assert _scope(ADMIN).anchors.reads.every_kind_all is False
    assert remove_records("skill")["anchors_removed"] == 1
    assert _scope(ADMIN).anchors.reads.every_kind_all is False
    removed = remove_records("memory")
    assert removed["anchors_removed"] == 1 and removed["collection_removed"] is True
    admin = _scope(ADMIN)
    assert admin.anchors.reads.every_kind_all is True and admin.unrestricted

    with _engine().connect() as conn:
        for table in (
            "claims",
            "corpus_files",
            "corpus_file_sources",
            "node_alias_sources",
            "node_collection_membership",
            "edge_collection_membership",
            "node_collection_type_counts",
            "graph_collection_stats",
        ):
            left = conn.execute(
                sa.text(f"SELECT count(*) FROM {table} WHERE corpus_id IN ('anchor_skill', 'anchor_memory')")
            ).scalar()
            assert left == 0, table
    assert not _readable(repo, READER, skill_node)
    assert not _readable(repo, READER, item_node)
    assert "mentions" not in str(graph_repo().count_visible_edges_by_type(_scope(READER)))

    assert remove_records("skill") == {
        "kind": "skill",
        "anchors_removed": 0,
        "collection_removed": False,
        "orphans_deleted": 0,
        "orphan_sweep_skipped": False,
    }

    _write_config(True, extra=ON)
    assert _sweep()["skill"]["created"] == 1
    assert _readable(repo, READER, _node("skill", source))


def test_an_emptied_kind_stops_changing_an_admins_scope_before_the_collection_goes(repo):
    from src.record_route import forget_source_record

    _on()
    _item("mem_empty")
    _sweep()
    assert _scope(ADMIN).anchors.reads.every_kind_all is False
    forget_source_record("memory", "mem_empty")
    assert _anchored("memory") == set()
    assert _scope(ADMIN).anchors.reads.every_kind_all is True
