from __future__ import annotations

import duckdb
import pytest

from app.api.query import _materialized_hint_for_query_error, _query_error_for_caller, _table_swap_message
from src.db import get_analytics_db_readonly
from src.orchestrator import SyncOrchestrator
from src.query_error_hints import without_catalog_suggestion
from src.repositories import table_registry_repo
from tests.conftest import grant_table_via_package

HIDDEN_VIEW = "payroll_secret_2026"
NOT_READY_TABLE = "payroll_secret_2025"
HIDDEN_MATERIALIZED_TABLE = "hidden_materialized_export"
READY_MATERIALIZED_TABLE = "ready_materialized_export"


@pytest.fixture
def catalog(seeded_app, mock_extract_factory):
    env = seeded_app["env"]
    mock_extract_factory(
        "keboola", [{"name": name, "data": [{"id": "1"}]} for name in (HIDDEN_VIEW, READY_MATERIALIZED_TABLE)]
    )
    SyncOrchestrator(analytics_db_path=env["analytics_db"]).rebuild()
    repo = table_registry_repo()
    repo.register(id=HIDDEN_VIEW, name=HIDDEN_VIEW, source_type="keboola", query_mode="local")
    repo.register(id=NOT_READY_TABLE, name=NOT_READY_TABLE, source_type="keboola", query_mode="local")
    repo.register(
        id=HIDDEN_MATERIALIZED_TABLE,
        name=HIDDEN_MATERIALIZED_TABLE,
        source_type="bigquery",
        query_mode="materialized",
        source_query='SELECT 1 FROM bq."secret_ds"."secret_export"',
        bucket="secret_ds",
        source_table="secret_export",
    )
    repo.register(
        id=READY_MATERIALIZED_TABLE,
        name=READY_MATERIALIZED_TABLE,
        source_type="bigquery",
        query_mode="materialized",
        source_query='SELECT 1 FROM bq."ds"."ready"',
    )
    grant_table_via_package(None, NOT_READY_TABLE, "analyst1", group_name="fresh_table_readers")
    return seeded_app


def _query_detail(app, token: str, sql: str, **body) -> str:
    response = app["client"].post("/api/query", json={"sql": sql, **body}, headers={"Authorization": f"Bearer {token}"})
    assert response.status_code == 400, response.text
    return str(response.json()["detail"])


@pytest.mark.parametrize("body", [{}, {"dry_run": True}], ids=["run", "dry_run"])
def test_a_readable_table_not_yet_in_the_views_answers_not_ready(catalog, body):
    detail = _query_detail(catalog, catalog["analyst_token"], f"SELECT count(*) FROM {NOT_READY_TABLE}", **body)
    assert "not ready to query yet" in detail
    assert HIDDEN_VIEW not in detail
    assert "Catalog Error" not in detail


def test_a_hidden_materialized_table_named_in_the_statement_is_not_described(catalog):
    sql = f"SELECT '{HIDDEN_MATERIALIZED_TABLE}' FROM {NOT_READY_TABLE}"
    detail = _query_detail(catalog, catalog["analyst_token"], sql)
    assert "not ready to query yet" in detail
    assert "secret_ds" not in detail


def test_a_view_that_exists_is_not_called_not_ready(catalog):
    analytics = get_analytics_db_readonly(attach_remote=False)
    try:
        hint = _materialized_hint_for_query_error(
            analytics,
            f"SELECT * FROM {HIDDEN_VIEW}",
            f"Catalog Error: Table with name {HIDDEN_VIEW} does not exist!",
            [HIDDEN_VIEW],
        )
        literal_hint = _materialized_hint_for_query_error(
            analytics,
            f"SELECT '{READY_MATERIALIZED_TABLE}', '{HIDDEN_MATERIALIZED_TABLE}' FROM {NOT_READY_TABLE}",
            f"Catalog Error: Table with name {NOT_READY_TABLE} does not exist!",
            [READY_MATERIALIZED_TABLE, HIDDEN_MATERIALIZED_TABLE, NOT_READY_TABLE],
        )
        schema_hint = _materialized_hint_for_query_error(
            analytics,
            f"SELECT '{HIDDEN_MATERIALIZED_TABLE}' FROM {HIDDEN_VIEW}",
            "Catalog Error: Schema with name gone does not exist!",
            [HIDDEN_MATERIALIZED_TABLE, HIDDEN_VIEW],
        )
    finally:
        analytics.close()
    assert hint is None
    assert schema_hint is None
    assert "not ready to query yet" in literal_hint


def test_a_view_in_an_attached_extract_does_not_count_as_ready(catalog):
    analytics = duckdb.connect()
    try:
        analytics.execute("ATTACH ':memory:' AS other_extract")
        analytics.execute(f"CREATE VIEW other_extract.main.{NOT_READY_TABLE} AS SELECT 1 AS id")
        hint = _materialized_hint_for_query_error(
            analytics,
            f"SELECT * FROM {NOT_READY_TABLE}",
            f"Catalog Error: Table with name {NOT_READY_TABLE} does not exist!",
            [NOT_READY_TABLE],
        )
    finally:
        analytics.close()
    assert "not ready to query yet" in hint


def test_an_admin_keeps_the_full_suggestion():
    error = f'Catalog Error: Table with name zz does not exist!\nDid you mean "{HIDDEN_VIEW}"?'
    assert _query_error_for_caller(error, None) == error
    assert _query_error_for_caller(error, []) == without_catalog_suggestion(error)


def test_every_catalog_suggestion_shape_is_removed():
    for error in (
        'Catalog Error: Table with name zz does not exist!\nDid you mean "secret.hidden"?\n\nLINE 1: from zz',
        'Catalog Error: Schema with name zz does not exist!\nDid you mean "hidden"?',
        'Invalid Input Error: wrapped\nDid you mean "hidden"?',
        'Catalog Error: unrecognized configuration parameter "zz"\n\nDid you mean: "hidden"',
    ):
        assert "hidden" not in without_catalog_suggestion(error)


def test_a_function_suggestion_stays():
    error = 'Catalog Error: Scalar Function with name sumx does not exist!\nDid you mean "sum"?'
    assert without_catalog_suggestion(error) == error


@pytest.mark.parametrize(
    "raw",
    [
        'IO Error: No files found that match the pattern "/data/extracts/collection_col_1a/data/collection_col_1a_sales_9f.parquet"',
        'IO Error: Cannot open file "/data/extracts/collection_col_1a/data/collection_col_1a_sales_9f.parquet": No such file or directory',
    ],
)
def test_missing_parquet_error_names_the_table_not_the_server_path(raw):
    message = _table_swap_message(None, None, raw)
    assert "collection_col_1a_sales_9f" in message and "not ready to query yet" in message
    assert "/data/extracts" not in message and "IO Error" not in message


def test_an_io_error_that_is_not_a_missing_file_keeps_its_own_text():
    raw = 'IO Error: Cannot open file "/data/extracts/keboola/data/orders.parquet": Permission denied'
    assert _table_swap_message(None, None, raw) is None
