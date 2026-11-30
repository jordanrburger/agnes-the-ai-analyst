from __future__ import annotations

import datetime
from concurrent.futures import ThreadPoolExecutor

import duckdb
import pytest
from fastapi import HTTPException

from src.query_inputs import ARROW_TYPES, InputRelation
from tests.conftest import create_mock_extract
from tests.test_query_ducklake import _DUCKLAKE_EXTENSION_AVAILABLE

SUM_SQL = "SELECT sum(o.total::BIGINT * c.n) AS total FROM orders o CROSS JOIN crm_mrr c"
TYPED_VALUES = {
    "VARCHAR": "a",
    "BIGINT": 3,
    "DOUBLE": 1.5,
    "BOOLEAN": True,
    "DATE": datetime.date(2026, 1, 1),
    "TIMESTAMP": datetime.datetime(2026, 1, 1, 12, 30),  # noqa: DTZ001
    "JSON": '{"count":3}',
}


def _input(*values: int) -> dict[str, InputRelation]:
    return {"crm_mrr": InputRelation(columns=(("n", "BIGINT"),), rows=tuple((v,) for v in values))}


@pytest.fixture(params=["legacy", "ducklake"])
def backend(request, tmp_path, monkeypatch):
    if request.param == "ducklake" and not _DUCKLAKE_EXTENSION_AVAILABLE:
        pytest.skip("the DuckDB ducklake extension cannot be loaded here")
    import src.analytics_backend as ab
    import src.ducklake_session as ds
    from src.db import SYSTEM_ADMIN_GROUP, close_system_db
    from src.orchestrator import SyncOrchestrator
    from src.repositories import table_registry_repo, user_group_members_repo, user_groups_repo, users_repo

    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("JWT_SECRET_KEY", "test-secret-key-minimum-32-characters!!")
    if request.param == "ducklake":
        monkeypatch.setenv("AGNES_ANALYTICS_BACKEND", "ducklake")
    else:
        monkeypatch.delenv("AGNES_ANALYTICS_BACKEND", raising=False)
    for var in ("AGNES_DUCKLAKE_CATALOG_DSN", "AGNES_DUCKLAKE_DATA_PATH"):
        monkeypatch.delenv(var, raising=False)
    for sub in ("extracts", "analytics", "state"):
        (tmp_path / sub).mkdir()
    ab.reset_analytics_backend_cache()
    ds.close_ducklake_sessions()
    close_system_db()
    table_registry_repo().register(
        id="keboola.orders", name="orders", source_type="keboola", bucket="bucket", source_table="orders"
    )
    create_mock_extract(tmp_path / "extracts", "keboola", [{"name": "orders", "data": [{"id": "1", "total": "2"}]}])
    SyncOrchestrator(analytics_db_path=str(tmp_path / "analytics" / "server.duckdb")).rebuild()
    users_repo().create(id="admin1", email="admin@test.com", name="Admin")
    admins = user_groups_repo().get_by_name(SYSTEM_ADMIN_GROUP)
    user_group_members_repo().add_member("admin1", admins["id"], source="system_seed")
    yield users_repo().get_by_id("admin1")
    ds.close_ducklake_sessions()
    ab.reset_analytics_backend_cache()


def _run(admin, sql: str, inputs: dict[str, InputRelation]):
    from app.api.query import run_catalog_query

    return run_catalog_query(sql, user=admin, inputs=inputs)


def test_runs_with_the_same_input_name_each_read_only_their_own_rows(backend):
    from src import query_inputs
    from src.db import get_analytics_db_readonly

    first, second = get_analytics_db_readonly(), get_analytics_db_readonly()
    try:
        query_inputs.register(first, _input(1, 2))
        query_inputs.register(second, _input(10, 20))
        assert first.execute(SUM_SQL).fetchall() == [(6,)]
        assert second.execute(SUM_SQL).fetchall() == [(60,)]
        query_inputs.unregister(first, ["crm_mrr"])
        with pytest.raises(duckdb.CatalogException):
            first.execute(SUM_SQL)
        assert second.execute(SUM_SQL).fetchall() == [(60,)]
    finally:
        first.close()
        second.close()

    expected = {n: 2 * n * 3 for n in range(1, 13)}
    with ThreadPoolExecutor(max_workers=6) as pool:
        futures = {n: pool.submit(_run, backend, SUM_SQL, _input(n, n, n)) for n in expected}
        totals = {n: future.result().rows for n, future in futures.items()}
    assert totals == {n: [[total]] for n, total in expected.items()}


def test_an_input_relation_has_the_declared_type_of_every_column(backend):
    from src import query_inputs
    from src.db import get_analytics_db_readonly

    columns = tuple((kind.lower(), kind) for kind in ARROW_TYPES)
    handle = get_analytics_db_readonly()
    try:
        for name, rows in (("filled", (tuple(TYPED_VALUES[kind] for kind in ARROW_TYPES),)), ("empty", ())):
            query_inputs.register(handle, {name: InputRelation(columns=columns, rows=rows)})
            described = handle.execute(f"DESCRIBE SELECT * FROM {name}").fetchall()
            assert [(row[0], row[1]) for row in described] == list(columns)
        assert handle.execute("SELECT to_json(json) FROM filled").fetchone()[0] == '{"count":3}'
    finally:
        handle.close()


def test_inputs_are_refused_on_the_internal_tables_and_remote_engine_paths(backend):
    from src.repositories import table_registry_repo

    table_registry_repo().register(id="dbx_orders", name="dbx_orders", source_type="databricks", query_mode="remote")
    for sql in (
        "SELECT c.n FROM crm_mrr c JOIN agnes_audit a ON true",
        "SELECT c.n FROM crm_mrr c JOIN dbx_orders d ON true",
    ):
        with pytest.raises(HTTPException) as refused:
            _run(backend, sql, _input(1))
        assert (refused.value.status_code, refused.value.detail["error"]) == (422, "inputs_not_local")
