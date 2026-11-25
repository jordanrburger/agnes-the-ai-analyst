from __future__ import annotations

from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from src.workflows import activation as act
from src.workflows import data_sources
from src.workflows import service as workflows
from src.workflows.actions import data_reads
from src.workflows.actions.errors import ActionBlocked, ActionRefused
from src.workflows.engine.executors import AttemptRef, StepContext
from src.workflows.readiness import readiness
from tests.db_pg.test_workflow_actions_pg import FakeBudget
from tests.db_pg.test_workflows_pg import OWNER, _artifacts_env, _running_run, svc  # noqa: F401

pytestmark = pytest.mark.pg_only

ON = {"agent_workflows"}
ATTEMPT = AttemptRef("inv", "att", 1, False)


@pytest.fixture
def state(monkeypatch):
    from app import switches

    real = switches.switch_value
    holder = {"on": set(ON)}
    monkeypatch.setattr(
        switches,
        "switch_value",
        lambda name, *a, **k: name in holder["on"] if name in ON else real(name, *a, **k),
    )
    return holder


def _definition(collection: str) -> dict:
    return {
        "workflow": "data-brief",
        "goal": "Brief the team from current orders",
        "owner": "owner@example.com",
        "trigger": "manual",
        "budget": {"usd": 5},
        "bindings": {"docs": {"collection": collection}},
        "do": [
            {"orders_q": {"call": "agnes.query", "input": {"sql": "select id from orders"}}},
            {
                "kb": {
                    "call": "agnes.search_collection",
                    "input": {"collection": "$bindings.docs", "query": "Rows: $orders_q.output.rows", "top_k": 3},
                }
            },
        ],
    }


def _register(table_id: str, name: str) -> None:
    from src.repositories import table_registry_repo

    table_registry_repo().register(id=table_id, name=name, source_type="keboola", query_mode="local")


@pytest.fixture
def world(svc, state):  # noqa: F811
    from src.db import SYSTEM_ADMIN_GROUP
    from src.repositories import file_corpora_repo, user_group_members_repo, user_groups_repo

    admin = user_groups_repo().get_by_name(SYSTEM_ADMIN_GROUP)
    user_group_members_repo().add_member(OWNER, admin["id"], source="system_seed")
    collection = file_corpora_repo().create(name="Notes", slug="notes", description=None, created_by=OWNER)
    _register("t_orders", "orders")
    return SimpleNamespace(svc=svc, collection=collection)


def _save(world, raw: dict | None = None) -> str:
    saved = workflows.create_workflow(
        actor={"id": OWNER},
        title=None,
        raw=raw or _definition(world.collection),
        artifacts_service=world.svc,
    )
    return saved["artifact_id"]


def _activate(artifact_id: str) -> dict:
    return act.activate(user_id=OWNER, artifact_id=artifact_id, version_number=1, acknowledged=[], prober=None)


def _ctx(run: dict, step: str, body: dict, resolved: dict, bindings: dict | None = None) -> StepContext:
    return StepContext(
        run_id=run["id"],
        root_run_id=run["root_run_id"],
        depth=0,
        artifact_id=run["artifact_id"],
        activation_id=run["activation_id"],
        owner_user_id=OWNER,
        initiator_user_id=OWNER,
        mode="live",
        authority_epoch=run["authority_epoch"],
        step_run_id="sr",
        step_name=step,
        step_path=f"do[0].{step}",
        branch="",
        iteration=0,
        attempt=1,
        max_attempts=1,
        invocation_key=f"do[0].{step}#0",
        kind="call",
        body=body,
        resolved=resolved,
        bindings=bindings or {},
        execution_snapshot={},
        worker="w",
        budget=FakeBudget(),
    )


def _query_ctx(run: dict) -> StepContext:
    sql = "select id from orders"
    return _ctx(run, "orders_q", {"call": "agnes.query", "input": {"sql": sql}}, {"input": {"sql": sql}})


def _search_ctx(run: dict, collection: str, *, query="terms", top_k=3, raw_query="terms") -> StepContext:
    return _ctx(
        run,
        "kb",
        {
            "call": "agnes.search_collection",
            "input": {"collection": "$bindings.docs", "query": raw_query, "top_k": top_k},
        },
        {"input": {"collection": collection, "query": query, "top_k": top_k}},
        {"docs": {"kind": "collection", "value": collection}},
    )


@pytest.fixture
def ran(monkeypatch):
    calls: list[dict] = []

    def fake(sql, *, user, max_rows, timeout_s, **kwargs):
        calls.append({"sql": sql, "user": user["id"], "max_rows": max_rows})
        return SimpleNamespace(columns=["id"], rows=[[1], [2]], truncated=False)

    monkeypatch.setattr(data_sources, "in_scope_runner", lambda: fake)
    return calls


@pytest.fixture
def running(world):
    artifact_id = _save(world)
    return _running_run(_activate(artifact_id)), artifact_id


def test_a_query_runs_as_the_owner_over_the_tables_pinned_at_activation(running, ran):
    run, _ = running
    from src.repositories import workflow_activations_repo

    pins = workflow_activations_repo().get(run["activation_id"])["pins"]
    assert list(pins["tables"]) == ["orders_q"] and pins["tables"]["orders_q"][0].startswith("t_orders@")
    assert pins["collections"]["docs"]

    ctx = _query_ctx(run)
    executor = data_reads.AgnesQuery()
    plan = executor.plan(ctx)
    result = executor.send(ctx, plan, ATTEMPT)
    assert result.outcome == "accepted"
    assert result.output["rows"] == [[1], [2]] and result.output["sources"] == ["agnes_table:t_orders"]
    assert ran == [{"sql": "select id from orders", "user": OWNER, "max_rows": 1000}]


def test_a_name_that_now_means_another_table_is_refused_before_anything_runs(running, ran):
    from src.repositories import table_registry_repo

    run, _ = running
    executor = data_reads.AgnesQuery()
    ctx = _query_ctx(run)
    plan = executor.plan(ctx)

    table_registry_repo().unregister("t_orders")
    _register("t_other", "orders")
    with pytest.raises(ActionRefused) as renamed:
        executor.plan(ctx)
    assert renamed.value.code == "tables_changed"
    result = executor.send(ctx, plan, ATTEMPT)
    assert result.outcome == "rejected" and ran == []


def test_a_table_registered_again_under_the_same_id_is_not_the_pinned_table(running, ran):
    from src.repositories import table_registry_repo

    run, _ = running
    executor = data_reads.AgnesQuery()
    ctx = _query_ctx(run)
    plan = executor.plan(ctx)
    table_registry_repo().unregister("t_orders")
    _register("t_orders", "orders")
    assert executor.send(ctx, plan, ATTEMPT).outcome == "rejected"
    assert ran == []


def test_an_activation_without_table_pins_refuses_the_query(world, ran):
    from src.repositories import workflow_activations_repo, workflows_repo
    from src.workflows.contracts import fingerprints_for

    artifact_id = _save(world)
    version = workflows_repo().get_version(artifact_id, 1)
    activation = workflow_activations_repo().activate(
        artifact_id=artifact_id,
        version_number=1,
        expected_digest=version["digest"],
        activated_by=OWNER,
        expected_epoch=workflows_repo().get(artifact_id)["authority_epoch"],
        expect_current=None,
        pins={"contracts": fingerprints_for({"agnes.query", "agnes.search_collection"})},
        execution_snapshot={},
        acknowledgements=[],
    )
    run = _running_run(activation)
    with pytest.raises(ActionRefused) as refused:
        data_reads.AgnesQuery().plan(_query_ctx(run))
    assert refused.value.code == "tables_not_pinned"


def test_a_query_the_gate_refuses_after_access_was_revoked_is_rejected_with_its_reason(running, monkeypatch):
    run, _ = running

    def refused(sql, **kwargs):
        raise HTTPException(status_code=403, detail="table_not_granted")

    monkeypatch.setattr(data_sources, "in_scope_runner", lambda: refused)
    ctx = _query_ctx(run)
    executor = data_reads.AgnesQuery()
    result = executor.send(ctx, executor.plan(ctx), ATTEMPT)
    assert result.outcome == "rejected" and "403" in result.error and "table_not_granted" in result.error


def test_workflows_turned_off_between_plan_and_send_stops_the_query(running, ran, state):
    run, _ = running
    executor = data_reads.AgnesQuery()
    ctx = _query_ctx(run)
    plan = executor.plan(ctx)
    state["on"].discard("agent_workflows")
    with pytest.raises(ActionBlocked) as blocked:
        executor.send(ctx, plan, ATTEMPT)
    assert blocked.value.code == "feature_disabled" and ran == []
    with pytest.raises(ActionBlocked):
        executor.plan(ctx)


def test_a_search_reads_only_the_bound_collection_and_labels_its_source(running, monkeypatch):
    run, _ = running
    from src.repositories import workflow_activations_repo

    collection = workflow_activations_repo().get(run["activation_id"])["pins"]["collections"]["docs"]
    seen: list[dict] = []

    def fake(user_id, collection_id, query, top_k):
        seen.append({"user": user_id, "collection": collection_id, "query": query, "top_k": top_k})
        return [{"text": "a passage", "filename": "a.md", "score": 0.9}]

    monkeypatch.setattr(data_sources, "search_collection", fake)
    executor = data_reads.AgnesSearchCollection()
    ctx = _search_ctx(run, collection, query="what changed", raw_query="$orders_q.output.rows")
    result = executor.send(ctx, executor.plan(ctx), ATTEMPT)
    assert result.outcome == "accepted"
    assert result.output["results"][0]["text"] == "a passage"
    assert result.output["sources"] == [f"collection:{collection}"]
    assert seen == [{"user": OWNER, "collection": collection, "query": "what changed", "top_k": 3}]


@pytest.mark.parametrize("top_k", [0, 21, "many", True, -1])
def test_a_search_asks_for_at_most_twenty_results(running, top_k):
    run, _ = running
    from src.repositories import workflow_activations_repo

    collection = workflow_activations_repo().get(run["activation_id"])["pins"]["collections"]["docs"]
    with pytest.raises(ActionRefused) as refused:
        data_reads.AgnesSearchCollection().plan(_search_ctx(run, collection, top_k=top_k))
    assert refused.value.code == "invalid_input"


def test_a_search_refuses_a_collection_other_than_the_pinned_one(running):
    run, _ = running
    with pytest.raises(ActionRefused) as refused:
        data_reads.AgnesSearchCollection().plan(_search_ctx(run, "col_somewhere_else"))
    assert refused.value.code in {"destination_changed", "collection_changed"}


def test_a_collection_the_owner_can_no_longer_read_is_rejected(running, monkeypatch):
    run, _ = running
    from src.repositories import workflow_activations_repo

    collection = workflow_activations_repo().get(run["activation_id"])["pins"]["collections"]["docs"]
    executor = data_reads.AgnesSearchCollection()
    ctx = _search_ctx(run, collection)
    plan = executor.plan(ctx)
    monkeypatch.setattr(data_sources, "owner_can_read_collection", lambda user_id, collection_id: False)
    result = executor.send(ctx, plan, ATTEMPT)
    assert result.outcome == "rejected"


def test_a_tiered_collection_whose_text_is_withheld_returns_no_passages(world, monkeypatch):
    monkeypatch.setattr(
        "src.ingest.retrieval.search_with_meta",
        lambda scope, query, k=10, path_prefix=None: {
            "results": [{"text": "secret", "corpus_id": world.collection, "score": 1.0}],
            "truncated": False,
        },
    )
    monkeypatch.setattr("src.audience_classes.text_withheld_collection_ids", lambda caller, ids: frozenset(ids))
    assert data_sources.search_collection(OWNER, world.collection, "anything", 5) == []
    monkeypatch.setattr("src.audience_classes.text_withheld_collection_ids", lambda caller, ids: frozenset())
    assert data_sources.search_collection(OWNER, world.collection, "anything", 5)[0]["text"] == "secret"


def test_managed_document_collections_cannot_be_read_into_workflow_outputs(world, monkeypatch):
    from src.repositories import document_reader_access_repo, source_connections_repo

    assert data_sources.owner_can_read_collection(OWNER, world.collection)
    source_connections_repo().create(id="managed-source", name="Managed source", source_type="test", config={})
    assert document_reader_access_repo().reserve_collection("managed-source", world.collection)
    assert not data_sources.owner_can_read_collection(OWNER, world.collection)
    monkeypatch.setattr("src.ingest.retrieval.search_with_meta", lambda *args, **kwargs: pytest.fail("read pilot"))
    with pytest.raises(ActionRefused) as refused:
        data_sources.search_collection(OWNER, world.collection, "anything", 5)
    assert refused.value.code == "collection_not_readable"


def _red(report) -> set[str]:
    return {c.code for c in report.checks if c.status == "red"}


def test_readiness_pins_the_tables_and_collections_and_names_what_is_wrong(world, monkeypatch):
    artifact_id = _save(world)
    report = readiness(artifact_id, 1, probe=False)
    assert report.ready, _red(report)
    assert report.pins["tables"]["orders_q"][0].startswith("t_orders@")
    assert report.pins["collections"] == {"docs": world.collection}

    with monkeypatch.context() as patched:
        patched.setattr(data_sources, "owner_can_read_table", lambda user_id, table_id: False)
        assert "data_table_access" in _red(readiness(artifact_id, 1, probe=False))

    with monkeypatch.context() as patched:
        patched.setattr(data_sources, "owner_can_read_collection", lambda user_id, collection_id: False)
        assert "binding_collection" in _red(readiness(artifact_id, 1, probe=False))


def test_readiness_describes_the_owner_even_when_the_caller_is_narrowed(world):
    from app.auth import admin_gate, elevation

    artifact_id = _save(world)
    assert readiness(artifact_id, 1, probe=False).ready

    gate = admin_gate.close_for_request(OWNER)
    paused = elevation.set_paused_for_request(True)
    caller = elevation.set_caller_for_request(OWNER)
    try:
        report = readiness(artifact_id, 1, probe=False)
        assert report.ready, _red(report)
        assert not data_sources.owner_can_read_table("someone_else", "t_orders")
        assert admin_gate.is_admin_closed_subject(OWNER)
        assert elevation.elevation_paused(OWNER)
    finally:
        elevation.reset_caller_for_request(caller)
        elevation.reset_for_request(paused)
        admin_gate.reset_for_request(gate)


def test_readiness_is_red_for_a_table_that_is_not_registered_and_for_a_missing_collection(world):
    raw = _definition(world.collection)
    raw["do"][0]["orders_q"]["input"]["sql"] = 'select * from bq."ds"."missing"'
    assert "data_tables_unresolved" in _red(readiness(_save(world, raw), 1, probe=False))

    missing = _save(world, _definition("col_missing"))
    assert "binding_collection" in _red(readiness(missing, 1, probe=False))


def test_a_bare_table_that_is_not_registered_is_red_and_a_table_free_select_is_ready(world):
    missing = _definition(world.collection)
    missing["do"][0]["orders_q"]["input"]["sql"] = "select * from definitely_missing_table"
    report = readiness(_save(world, missing), 1, probe=False)
    assert "data_tables_unresolved" in _red(report)

    free = _definition(world.collection)
    free["do"][0]["orders_q"]["input"]["sql"] = "select 1 as one"
    report = readiness(_save(world, free), 1, probe=False)
    assert report.ready, _red(report)
    assert report.pins["tables"]["orders_q"] == []


def test_a_table_replaced_while_the_query_reads_fails_the_step_and_returns_no_rows(running, monkeypatch):
    from src.repositories import table_registry_repo

    run, _ = running

    def replaces_the_table(sql, *, user, max_rows, timeout_s, **kwargs):
        table_registry_repo().unregister("t_orders")
        _register("t_orders", "orders")
        return SimpleNamespace(columns=["id"], rows=[[1]], truncated=False)

    monkeypatch.setattr(data_sources, "in_scope_runner", lambda: replaces_the_table)
    ctx = _query_ctx(run)
    executor = data_reads.AgnesQuery()
    result = executor.send(ctx, executor.plan(ctx), ATTEMPT)
    assert result.outcome == "rejected" and not result.output
    assert "changed" in result.error


def test_a_registered_bigquery_backtick_path_is_ready_and_pinned(world):
    from src.repositories import table_registry_repo

    table_registry_repo().register(
        id="bq_orders",
        name="bq_orders",
        source_type="bigquery",
        bucket="sales",
        source_table="orders",
        query_mode="remote",
    )
    raw = _definition(world.collection)
    raw["do"][0]["orders_q"]["input"]["sql"] = "select count(*) from `my-project.sales.orders`"
    report = readiness(_save(world, raw), 1, probe=False)
    assert report.ready, _red(report)
    assert report.pins["tables"]["orders_q"][0].startswith("bq_orders@")


def _register_bigquery(table_id: str, bucket: str, table: str) -> None:
    from src.repositories import table_registry_repo

    table_registry_repo().register(
        id=table_id, name=table_id, source_type="bigquery", bucket=bucket, source_table=table, query_mode="remote"
    )


def _report_for(world, sql: str):
    raw = _definition(world.collection)
    raw["do"][0]["orders_q"]["input"]["sql"] = sql
    return readiness(_save(world, raw), 1, probe=False)


def _messages(report) -> str:
    return " ".join(c.message for c in report.checks if c.status == "red")


def test_a_backtick_query_that_also_reads_a_missing_table_is_red(world):
    _register_bigquery("bq_orders", "sales", "orders")
    report = _report_for(
        world, "select count(*) from `my-project.sales.orders` as o cross join definitely_missing_table as m"
    )
    assert "data_tables_unresolved" in _red(report)
    assert "full dataset paths" in _messages(report)


def test_a_bigquery_array_join_needs_an_explicit_unnest(world):
    _register_bigquery("bq_orders", "sales", "orders")
    bare = _report_for(world, "select o.id from `my-project.sales.orders` as o left join o.items on true")
    assert "data_tables_unresolved" in _red(bare)
    assert "UNNEST" in _messages(bare)
    unnest = _report_for(
        world, "select o.id from `my-project.sales.orders` as o left join unnest(o.items) as i on true"
    )
    assert unnest.ready, _red(unnest)


def test_a_cte_in_a_bigquery_query_is_refused_even_when_it_hides_a_missing_table(world):
    _register_bigquery("bq_orders", "sales", "orders")
    report = _report_for(
        world,
        "select * from `my-project.sales.orders` as o where o.id in "
        "(with x as (select 1 as id from missing) select id from x)",
    )
    assert "data_tables_unresolved" in _red(report)
    assert "CTEs are not supported" in _messages(report)


def test_two_part_and_three_part_bigquery_paths_both_pin_their_tables(world):
    _register_bigquery("bq_orders", "sales", "orders")
    _register_bigquery("bq_users", "crm", "users")
    report = _report_for(
        world,
        "select * from `my-project.sales.orders` as o join `crm.users` as u on o.user = u.id",
    )
    assert report.ready, _red(report)
    pinned = {item.partition("@")[0] for item in report.pins["tables"]["orders_q"]}
    assert pinned == {"bq_orders", "bq_users"}
