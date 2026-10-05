from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest

import app.chat.data_overview_source as src

AS_OF = datetime(2026, 9, 30, 8, 0, tzinfo=UTC)
USER = {"id": "u1", "email": "analyst@example.com"}

REGISTRY = [
    {
        "id": "orders",
        "name": "orders",
        "query_mode": "materialized",
        "source_type": "keboola",
        "description": "Orders.",
    },
    {
        "id": "customers",
        "name": "customers",
        "query_mode": "local",
        "source_type": "keboola",
        "description": "Customers.",
    },
    {"id": "events", "name": "events", "query_mode": "remote", "source_type": "bigquery", "description": "Events."},
    {"id": "secret", "name": "secret", "query_mode": "local", "source_type": "keboola", "description": "Not for you."},
    {
        "id": "aaa",
        "name": "aaa",
        "query_mode": "local",
        "source_type": "keboola",
        "description": "Alphabetically first.",
    },
]


@pytest.fixture
def world(monkeypatch):
    calls = SimpleNamespace(ranking=[], schema=[])
    state = SimpleNamespace(
        allowed=["orders", "customers", "events", "aaa"],
        own=[
            {"table_id": "customers", "queries": 9, "failed": 0, "registered": True},
            {"table_id": "orders", "queries": 5, "failed": 0, "registered": True},
            {"table_id": "events", "queries": 2, "failed": 0, "registered": True},
        ],
        everyone=[],
        metrics=[],
        models=[],
    )

    def ranking(*, since, until, user_id=None):
        calls.ranking.append((since, until, user_id))
        return list(state.own if user_id is not None else state.everyone)

    def schema(conn, user, table_id):
        calls.schema.append(table_id)
        return [{"name": "id", "type": "BIGINT", "description": f"{table_id} id"}]

    monkeypatch.setattr(src, "_accessible_table_ids", lambda user, conn: state.allowed)
    monkeypatch.setattr(src, "_registry_rows", lambda: list(REGISTRY))
    monkeypatch.setattr(src, "_ranking", ranking)
    monkeypatch.setattr(src, "_columns_for", schema)
    monkeypatch.setattr(src, "_metrics_for", lambda user, conn: list(state.metrics))
    monkeypatch.setattr(src, "_models_for", lambda user, conn: list(state.models))
    return SimpleNamespace(calls=calls, state=state)


def test_tables_are_ordered_by_the_callers_own_usage(world):
    out = src.gather_overview_inputs(USER, None, as_of=AS_OF)
    assert out.ranking == "user"
    assert [t.id for t in out.detailed] == ["customers", "orders", "events"]
    assert [t.id for t in out.listed] == ["aaa"]
    assert "secret" not in [t.id for t in (*out.detailed, *out.listed)]


def test_the_window_is_the_90_days_before_the_session_started(world):
    src.gather_overview_inputs(USER, None, as_of=AS_OF)
    since, until, user_id = world.calls.ranking[0]
    assert (since, until, user_id) == (AS_OF - timedelta(days=90), AS_OF, "u1")


def test_a_remote_table_gets_no_columns_and_costs_no_schema_call(world):
    out = src.gather_overview_inputs(USER, None, as_of=AS_OF)
    by_id = {t.id: t for t in out.detailed}
    assert by_id["events"].columns is None
    assert by_id["events"].sql_flavor == "bigquery"
    assert by_id["orders"].columns[0].name == "id"
    assert "events" not in world.calls.schema


def test_a_caller_with_little_history_is_topped_up_from_the_instance(world):
    world.state.own = [{"table_id": "orders", "queries": 1, "failed": 0, "registered": True}]
    world.state.everyone = [
        {"table_id": "secret", "queries": 99, "failed": 0, "registered": True},
        {"table_id": "aaa", "queries": 50, "failed": 0, "registered": True},
        {"table_id": "orders", "queries": 40, "failed": 0, "registered": True},
        {"table_id": "customers", "queries": 30, "failed": 0, "registered": True},
    ]
    out = src.gather_overview_inputs(USER, None, as_of=AS_OF)
    assert out.ranking == "instance"
    assert [t.id for t in out.detailed] == ["orders", "aaa", "customers"], "own first, then the instance's order"
    assert "secret" not in [t.id for t in (*out.detailed, *out.listed)]


def test_no_history_anywhere_falls_back_to_alphabetical_one_liners(world):
    world.state.own = []
    out = src.gather_overview_inputs(USER, None, as_of=AS_OF)
    assert out.ranking == "none"
    assert out.detailed == ()
    assert [t.id for t in out.listed] == ["aaa", "customers", "events", "orders"]
    assert world.calls.schema == []


def test_ranked_rows_for_unregistered_or_inaccessible_tables_are_ignored(world):
    world.state.own = [
        {"table_id": "kbc.gone", "queries": 50, "failed": 0, "registered": False},
        {"table_id": "secret", "queries": 40, "failed": 0, "registered": True},
        {"table_id": "orders", "queries": 3, "failed": 0, "registered": True},
        {"table_id": "customers", "queries": 2, "failed": 0, "registered": True},
        {"table_id": "aaa", "queries": 1, "failed": 0, "registered": True},
    ]
    out = src.gather_overview_inputs(USER, None, as_of=AS_OF)
    assert [t.id for t in out.detailed] == ["orders", "customers", "aaa"]


def test_a_table_only_ever_queried_unsuccessfully_is_not_one_you_use(world):
    world.state.own = [
        {"table_id": "orders", "queries": 4, "failed": 4, "registered": True},
        {"table_id": "customers", "queries": 3, "failed": 0, "registered": True},
        {"table_id": "aaa", "queries": 2, "failed": 0, "registered": True},
        {"table_id": "events", "queries": 1, "failed": 0, "registered": True},
    ]
    out = src.gather_overview_inputs(USER, None, as_of=AS_OF)
    assert "orders" not in [t.id for t in out.detailed]


def test_admin_sees_every_table(world):
    world.state.allowed = None
    out = src.gather_overview_inputs(USER, None, as_of=AS_OF)
    assert "secret" in [t.id for t in (*out.detailed, *out.listed)]


def test_no_accessible_table_and_no_model_means_no_overview(world):
    world.state.allowed = []
    world.state.models = []
    assert src.gather_overview_inputs(USER, None, as_of=AS_OF) is None


def test_a_caller_who_can_read_a_model_but_no_table_still_gets_the_model(world):
    world.state.allowed = []
    world.state.models = [{"slug": "finance", "description": "Finance model"}]
    out = src.gather_overview_inputs(USER, None, as_of=AS_OF)
    assert out is not None
    assert (out.detailed, out.listed) == ((), ())
    assert [m.slug for m in out.models] == ["finance"]


def test_a_failing_schema_lookup_costs_that_table_its_columns_only(world, monkeypatch):
    def schema(conn, user, table_id):
        if table_id == "orders":
            raise RuntimeError("parquet missing")
        return [{"name": "id", "type": "BIGINT", "description": ""}]

    monkeypatch.setattr(src, "_columns_for", schema)
    out = src.gather_overview_inputs(USER, None, as_of=AS_OF)
    by_id = {t.id: t for t in out.detailed}
    assert by_id["orders"].columns is None
    assert by_id["customers"].columns is not None


def test_a_failing_ranking_degrades_to_alphabetical(world, monkeypatch):
    def boom(**kw):
        raise RuntimeError("audit_log unavailable")

    monkeypatch.setattr(src, "_ranking", boom)
    out = src.gather_overview_inputs(USER, None, as_of=AS_OF)
    assert out.ranking == "none"
    assert [t.id for t in out.listed] == ["aaa", "customers", "events", "orders"]


def test_metrics_carry_sql_only_without_variants(world):
    world.state.metrics = [
        {
            "category": "revenue",
            "name": "mrr",
            "description": "MRR",
            "sql": "SELECT 1",
            "sql_variants": None,
            "updated_at": "2026-09-02",
        },
        {
            "category": "revenue",
            "name": "arr",
            "description": "ARR",
            "sql": "SELECT 2",
            "sql_variants": {"by_company": "SELECT 3"},
            "updated_at": "2026-09-20",
        },
    ]
    out = src.gather_overview_inputs(USER, None, as_of=AS_OF)
    assert [(m.id, m.sql) for m in out.metrics] == [("revenue/arr", None), ("revenue/mrr", "SELECT 1")]


def test_models_are_passed_through(world):
    world.state.models = [{"slug": "finance", "description": "Finance model"}]
    out = src.gather_overview_inputs(USER, None, as_of=AS_OF)
    assert [(m.slug, m.description) for m in out.models] == [("finance", "Finance model")]


def test_the_real_registry_ranking_and_schema_feed_the_overview(tmp_path, monkeypatch):
    import importlib

    import duckdb

    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    import src.db as db_module

    importlib.reload(db_module)
    conn = db_module.get_system_db()

    from src.db import SYSTEM_ADMIN_GROUP
    from src.repositories.table_registry import TableRegistryRepository
    from src.repositories.user_group_members import UserGroupMembersRepository
    from src.repositories.users import UserRepository

    UserRepository(conn).create(id="admin1", email="admin1@example.com", name="Admin")
    admin_gid = conn.execute("SELECT id FROM user_groups WHERE name = ?", [SYSTEM_ADMIN_GROUP]).fetchone()[0]
    UserGroupMembersRepository(conn).add_member("admin1", admin_gid, source="system_seed")

    registry = TableRegistryRepository(conn)
    registry.register(id="orders", name="orders", source_type="keboola", query_mode="local", description="Orders.")
    registry.register(id="customers", name="customers", source_type="keboola", query_mode="local")

    data_dir = tmp_path / "extracts" / "keboola" / "data"
    data_dir.mkdir(parents=True)
    duckdb.connect().execute(
        f"COPY (SELECT 1::BIGINT AS order_id, 9.5::DOUBLE AS amount) TO '{data_dir / 'orders.parquet'}' (FORMAT PARQUET)"
    )

    for n in range(3):
        conn.execute(
            "INSERT INTO audit_log (id, timestamp, user_id, action, resource, result) VALUES (?, ?, ?, ?, ?, ?)",
            [f"a{n}", AS_OF - timedelta(hours=n + 1), "admin1", "query.local", "table:orders", "success"],
        )

    out = src.gather_overview_inputs({"id": "admin1", "email": "admin1@example.com"}, conn, as_of=AS_OF)

    assert out.ranking == "user"
    assert [t.id for t in out.detailed] == ["orders"]
    assert [(c.name, c.type) for c in out.detailed[0].columns] == [("order_id", "BIGINT"), ("amount", "DOUBLE")]
    assert out.detailed[0].description == "Orders."
    assert [t.id for t in out.listed] == ["customers"]


def test_a_metric_with_notes_or_validation_sends_the_agent_to_metric_get(world):
    base = {
        "category": "revenue",
        "description": "",
        "sql": "SELECT 1",
        "sql_variants": None,
        "updated_at": "2026-09-02",
    }
    world.state.metrics = [
        {**base, "name": "plain"},
        {**base, "name": "noted", "notes": ["Excludes trial subscriptions"]},
        {**base, "name": "checked", "validation": {"expected": 1}},
    ]
    out = src.gather_overview_inputs(USER, None, as_of=AS_OF)
    assert {m.id: m.sql for m in out.metrics} == {
        "revenue/plain": "SELECT 1",
        "revenue/noted": None,
        "revenue/checked": None,
    }


def test_a_caller_with_no_table_still_gets_the_metrics_they_may_see(world):
    world.state.allowed = []
    world.state.models = []
    world.state.metrics = [
        {
            "category": "ops",
            "name": "headcount",
            "description": "",
            "sql": "SELECT 1",
            "sql_variants": None,
            "updated_at": "2026-09-02",
        }
    ]
    out = src.gather_overview_inputs(USER, None, as_of=AS_OF)
    assert out is not None
    assert [m.id for m in out.metrics] == ["ops/headcount"]


BIGQUERY_COPIES = [
    {
        "id": "bq_local",
        "name": "bq_local",
        "query_mode": "local",
        "source_type": "bigquery",
        "bucket": "fin",
        "source_table": "bq_local",
        "description": "A BigQuery table read on the server.",
    },
    {
        "id": "bq_mat",
        "name": "bq_mat",
        "query_mode": "materialized",
        "source_type": "bigquery",
        "bucket": "fin",
        "source_table": "bq_mat",
        "description": "A materialized BigQuery result.",
    },
]


@pytest.fixture
def bigquery_world(world, monkeypatch):
    monkeypatch.setattr(src, "_registry_rows", lambda: [*REGISTRY, *BIGQUERY_COPIES])
    world.state.allowed = None
    world.state.own = [
        {"table_id": "bq_local", "queries": 9, "failed": 0, "registered": True},
        {"table_id": "bq_mat", "queries": 8, "failed": 0, "registered": True},
        {"table_id": "orders", "queries": 5, "failed": 0, "registered": True},
    ]
    return world


def _snapshot_in(monkeypatch, mode: str) -> None:
    from src.source_access import modes

    snapshot = modes.EnforcementSnapshot(
        [*REGISTRY, *BIGQUERY_COPIES],
        modes.ConnectionView(by_id={}, default={"id": "bq", "config": {"enforcement_mode": mode}}),
        default_project="data-prj",
    )
    monkeypatch.setattr(modes, "current_snapshot", lambda: snapshot)


def test_passthrough_withholds_bigquery_columns_without_a_service_schema_read(bigquery_world, monkeypatch):
    _snapshot_in(monkeypatch, "passthrough")
    out = src.gather_overview_inputs(USER, None, as_of=AS_OF)
    by_id = {t.id: t for t in out.detailed}
    assert by_id["bq_local"].columns is None
    assert by_id["bq_mat"].columns is None
    assert by_id["orders"].columns[0].name == "id"
    assert bigquery_world.calls.schema == ["orders"]


def test_an_unresolvable_enforcement_mode_withholds_bigquery_columns(bigquery_world, monkeypatch):
    from src.source_access import modes
    from src.source_access.refusals import EnforcementUnresolvable

    def unreadable():
        raise EnforcementUnresolvable("registry_unreadable")

    monkeypatch.setattr(modes, "current_snapshot", unreadable)
    out = src.gather_overview_inputs(USER, None, as_of=AS_OF)
    by_id = {t.id: t for t in out.detailed}
    assert by_id["bq_local"].columns is None
    assert by_id["bq_mat"].columns is None
    assert bigquery_world.calls.schema == ["orders"]


def test_service_mode_bigquery_columns_are_still_listed(bigquery_world, monkeypatch):
    _snapshot_in(monkeypatch, "service")
    out = src.gather_overview_inputs(USER, None, as_of=AS_OF)
    by_id = {t.id: t for t in out.detailed}
    assert by_id["bq_local"].columns[0].name == "id"
    assert by_id["bq_mat"].columns[0].name == "id"
    assert bigquery_world.calls.schema == ["bq_local", "bq_mat", "orders"]
