from __future__ import annotations

import pytest

from tests.remote._client import brief, json_or_none

pytestmark = pytest.mark.remote

REFUSED_STATUSES = (400, 403)
ROW_LIMIT = 5
RANGE_ROWS = 20


@pytest.fixture(scope="module")
def viewer(seeder, personas):
    return seeder.client("viewer")


def _query(client, sql: str, **extra):
    return client.post("/api/query", json={"sql": sql, **extra})


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT table_name FROM information_schema.tables",
        "SELECT table_name FROM duckdb_tables()",
    ],
    ids=["information_schema", "duckdb_tables"],
)
def test_catalog_metadata_views_are_refused(viewer, seeded_tables, sql):
    response = _query(viewer, sql)
    assert response.status_code in REFUSED_STATUSES, (
        f"metadata guard: a viewer must not read catalog metadata views; {brief(response)}"
    )
    names_private_table = seeded_tables.private_hr in response.text
    assert not names_private_table, "metadata guard: response names the private HR table"


def test_query_row_limit_is_applied(viewer):
    response = _query(viewer, f"SELECT * FROM range({RANGE_ROWS})", limit=ROW_LIMIT)
    assert response.status_code == 200, f"query limit: a table-free query must run; {brief(response)}"
    body = json_or_none(response) or {}
    assert len(body.get("rows") or []) == ROW_LIMIT, (
        f"query limit: limit={ROW_LIMIT} must cap rows, got row_count={body.get('row_count')}"
    )
    assert body.get("truncated") is True, "query limit: truncated must be true when more rows existed"
