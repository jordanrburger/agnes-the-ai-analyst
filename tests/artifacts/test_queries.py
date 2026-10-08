"""``queries.json`` validation — the gate an artifact's SQL passes twice.

Publish time and execution time call the SAME :func:`validate_manifest`, so
these tests are the whole contract for both: if a statement is refused here
it can never run, and if the catalog moves under a published bundle the
re-validation refuses it then instead. No database and no query engine —
validation is a pure function of (document, ``remote_allowed``, catalog).
"""

from __future__ import annotations

import json

import pytest

from src.artifacts.queries import (
    DEFAULT_MAX_ROWS,
    EMPTY,
    HARD_MAX_ROWS,
    MAX_QUERIES,
    InvalidQueries,
    Manifest,
    parse_manifest,
    validate_manifest,
)

CATALOG = [
    {"id": "orders", "query_mode": "local"},
    {"id": "web_sessions", "query_mode": "remote"},
]


def _q(**over) -> dict:
    query = {"name": "revenue", "sql": "SELECT 1 AS n FROM orders", "description": "d"}
    query.update(over)
    return query


def _validate(queries, *, remote_allowed: bool = False, catalog=CATALOG) -> Manifest:
    return validate_manifest(queries, remote_allowed=remote_allowed, catalog=catalog)


def _findings(queries, **kw) -> list[dict]:
    with pytest.raises(InvalidQueries) as exc:
        _validate(queries, **kw)
    assert exc.value.code == "invalid_queries"
    assert exc.value.status == 422
    return exc.value.findings


# -- shape ---------------------------------------------------------------


def test_a_bare_list_and_a_document_validate_identically():
    """The API takes a list, the stored object is a document."""
    as_list = _validate([_q()])
    as_document = _validate({"schema": 1, "queries": [_q()]})
    assert as_list == as_document
    assert as_list.hash == as_document.hash


def test_no_queries_is_an_empty_manifest_not_an_error():
    assert _validate(None) == EMPTY
    assert _validate([]) == EMPTY
    assert not _validate([])


def test_an_unknown_schema_version_is_refused_rather_than_guessed():
    with pytest.raises(InvalidQueries) as exc:
        _validate({"schema": 2, "queries": []})
    assert "schema" in exc.value.message


@pytest.mark.parametrize(
    "name",
    ["Revenue", "1revenue", "revenue-by-region", "revenue by region", "", "a" * 65, "../escape"],
)
def test_a_name_outside_the_grammar_is_refused(name):
    findings = _findings([_q(name=name)])
    assert findings[0]["error"].startswith("name must match")


@pytest.mark.parametrize("name", ["r", "revenue_by_region", "q1", "a" * 64])
def test_a_name_inside_the_grammar_is_accepted(name):
    assert _validate([_q(name=name)]).names == [name]


def test_duplicate_names_are_refused_because_the_name_is_the_key():
    findings = _findings([_q(), _q(sql="SELECT 2 AS n")])
    assert findings[0]["error"] == "duplicate query name"


def test_every_bad_query_is_reported_not_just_the_first():
    findings = _findings([_q(name="A"), _q(name="b", sql=""), _q(name="c")])
    assert [f["index"] for f in findings] == [0, 1]


def test_at_most_fifty_queries():
    over = [_q(name=f"q{i}") for i in range(MAX_QUERIES + 1)]
    with pytest.raises(InvalidQueries) as exc:
        _validate(over)
    assert str(MAX_QUERIES) in exc.value.message
    assert len(_validate(over[:MAX_QUERIES]).queries) == MAX_QUERIES


def test_max_rows_defaults_and_is_capped_at_the_hard_ceiling():
    assert _validate([_q()]).queries[0].max_rows == DEFAULT_MAX_ROWS
    assert _validate([_q(max_rows=10)]).queries[0].max_rows == 10
    assert _findings([_q(max_rows=HARD_MAX_ROWS + 1)])[0]["error"].endswith(str(HARD_MAX_ROWS))
    assert _findings([_q(max_rows=0)])[0]["error"].startswith("max_rows must be")
    assert _findings([_q(max_rows=True)])[0]["error"].startswith("max_rows must be")


# -- the SQL allowlist ---------------------------------------------------


@pytest.mark.parametrize(
    "sql",
    [
        "DELETE FROM orders",
        "INSERT INTO orders VALUES (1)",
        "CREATE TABLE t AS SELECT 1",
        "SELECT 1; SELECT 2",
        "ATTACH 'x.duckdb' AS x",
        "INSTALL httpfs",
        "LOAD httpfs",
        "COPY orders TO 'out.csv'",
        "SELECT * FROM read_csv_auto('/etc/passwd')",
        "SELECT * FROM read_parquet('/data/x.parquet')",
        "SELECT * FROM glob('/data/*')",
        "SELECT * FROM parquet_scan('/data/x.parquet')",
        "SELECT * FROM 'https://evil.example/x.parquet'",
        "SELECT * FROM 's3://bucket/x.parquet'",
    ],
)
def test_anything_outside_read_only_catalog_sql_is_refused(sql):
    assert _findings([_q(sql=sql)])[0]["error"]


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT export_date, read_count FROM orders",
        "WITH x AS (SELECT 1 AS n) SELECT n FROM x",
        "SELECT count(*) AS c FROM orders WHERE note = 'copy that'",
        "SELECT 1 AS n",
    ],
)
def test_ordinary_catalog_sql_is_accepted(sql):
    """The guard matches statements, not English — a column named
    ``export_date`` is not an EXPORT."""
    assert _validate([_q(sql=sql)]).queries[0].sql == sql


def test_a_bad_query_is_reported_with_its_own_index_and_name():
    findings = _findings([_q(), _q(name="bad", sql="DELETE FROM orders")])
    assert [(f["index"], f["name"]) for f in findings] == [(1, "bad")]


# -- remote tables -------------------------------------------------------


def test_a_remote_table_is_refused_unless_the_artifact_allows_it():
    findings = _findings([_q(sql="SELECT * FROM web_sessions")])
    assert "web_sessions" in findings[0]["error"]
    assert "remote" in findings[0]["error"]

    allowed = _validate([_q(sql="SELECT * FROM web_sessions")], remote_allowed=True)
    assert allowed.names == ["revenue"]


def test_a_local_table_is_never_mistaken_for_the_remote_one():
    assert _validate([_q(sql="SELECT * FROM orders")]).names == ["revenue"]


def test_the_catalog_may_be_a_repository_or_a_list():
    class Repo:
        def list_all(self):
            return CATALOG

    assert _findings([_q(sql="SELECT * FROM web_sessions")], catalog=Repo())
    assert _validate([_q()], catalog=Repo()).names == ["revenue"]


def test_an_empty_catalog_refuses_nothing_for_remoteness():
    assert _validate([_q(sql="SELECT * FROM web_sessions")], catalog=[]).names == ["revenue"]


#: A catalog whose remote rows carry what the query path matches on: the
#: display name (which may differ from the id) and the physical path.
WAREHOUSE_CATALOG = [
    {"id": "orders", "name": "orders", "query_mode": "local", "source_type": "keboola"},
    {
        "id": "bq_sales_orders",
        "name": "sales_orders",
        "query_mode": "remote",
        "source_type": "bigquery",
        "bucket": "sales",
        "source_table": "orders",
    },
    {
        "id": "dbx_events",
        "name": "events",
        "query_mode": "remote",
        "source_type": "databricks",
        "bucket": "main.web",
        "source_table": "events",
    },
]

REMOTE_STATEMENTS = [
    pytest.param("SELECT COUNT(*) FROM bq_sales_orders", id="registry-id"),
    pytest.param("SELECT COUNT(*) FROM sales_orders", id="display-name"),
    pytest.param("SELECT COUNT(*) FROM bq.sales.orders", id="bq-path"),
    pytest.param('SELECT COUNT(*) FROM "bq"."sales"."orders"', id="bq-quoted-path"),
    pytest.param("SELECT COUNT(*) FROM `my-project.sales.orders`", id="bq-backtick-path"),
    pytest.param('SELECT COUNT(*) FROM dbx."main.web"."events"', id="databricks-path"),
    pytest.param("SELECT COUNT(*) FROM events", id="databricks-name"),
    pytest.param("SELECT COUNT(*) FROM bq.sales.unregistered", id="unregistered-bq-path"),
    pytest.param('SELECT COUNT(*) FROM kbc."in.c-main"."orders"', id="keboola-attach-path"),
    pytest.param('SELECT COUNT(*) FROM sf."public"."orders"', id="snowflake-attach-path"),
]


@pytest.mark.parametrize("sql", REMOTE_STATEMENTS)
def test_every_remote_execution_path_honours_the_opt_out(sql):
    """Eleventh review: the opt-out scanned for remote registry IDS only,
    while the query path also runs registered physical warehouse paths
    (``bq."ds"."t"``, a full backtick path, ``dbx.…``) and display names on
    the remote engine — so an artifact that said "no remote tables" could
    still start warehouse jobs on every reader's visit."""
    findings = _findings([_q(sql=sql)], catalog=WAREHOUSE_CATALOG)
    assert "allow remote tables" in findings[0]["error"]

    allowed = _validate([_q(sql=sql)], remote_allowed=True, catalog=WAREHOUSE_CATALOG)
    assert allowed.names == ["revenue"]


def test_a_local_table_sharing_a_remote_rows_source_table_is_not_refused():
    assert _validate([_q(sql="SELECT * FROM orders")], catalog=WAREHOUSE_CATALOG).names == ["revenue"]


# -- the hash ------------------------------------------------------------


def test_the_hash_is_stable_across_equal_manifests_and_key_order():
    a = _validate([{"name": "revenue", "sql": "SELECT 1 AS n", "max_rows": 10, "description": None}])
    b = _validate([{"description": None, "max_rows": 10, "sql": "SELECT 1 AS n", "name": "revenue"}])
    assert a.hash == b.hash == _validate(a.as_dict()).hash
    assert len(a.hash) == 64


def test_the_hash_moves_when_anything_executable_moves():
    base = _validate([_q()])
    assert base.hash != _validate([_q(sql="SELECT 2 AS n FROM orders")]).hash
    assert base.hash != _validate([_q(max_rows=10)]).hash
    assert base.hash != _validate([_q(name="revenue_2")]).hash
    assert base.hash != _validate([_q(), _q(name="other")]).hash


def test_the_stored_bytes_round_trip_through_parse_manifest():
    manifest = _validate([_q(), _q(name="other", sql="SELECT 2 AS n")])
    assert parse_manifest(json.loads(manifest.to_json())) == manifest
    assert parse_manifest(None) == EMPTY


def test_get_and_names_address_queries_by_name():
    manifest = _validate([_q(), _q(name="other", sql="SELECT 2 AS n")])
    assert manifest.names == ["revenue", "other"]
    assert manifest.get("other").sql == "SELECT 2 AS n"
    assert manifest.get("missing") is None


def test_the_error_body_carries_the_findings_for_the_author():
    body = _findings([_q(name="Bad")])
    with pytest.raises(InvalidQueries) as exc:
        _validate([_q(name="Bad")])
    assert exc.value.as_dict()["findings"] == body
    assert exc.value.as_dict()["error"] == "invalid_queries"


def test_live_data_introspection_is_refused():
    findings = _findings([_q(sql="SELECT current_setting('temp_directory')")])
    assert "Catalog/metadata" in findings[0]["error"]


def test_revalidating_an_unchanged_manifest_reuses_the_sql_verdicts(monkeypatch):
    import src.artifacts.queries as queries_module

    calls: list[str] = []
    real_sql_error = queries_module._sql_error
    monkeypatch.setattr(queries_module, "_sql_error", lambda sql: calls.append(sql) or real_sql_error(sql))
    manifest = [_q(name="first", sql="SELECT 11 AS n FROM orders"), _q(name="second", sql="SELECT 12 AS n FROM orders")]

    _validate(manifest)
    _validate(manifest)
    assert len(calls) == 2

    moved = [*CATALOG, {"id": "orders_remote", "query_mode": "remote"}]
    assert _findings([_q(sql="SELECT 13 AS n FROM orders_remote")], catalog=moved)
    assert _validate([_q(sql="SELECT 13 AS n FROM orders_remote")], remote_allowed=True, catalog=moved).names == [
        "revenue"
    ]


def test_a_refusal_is_recomputed_so_a_transient_parser_fallback_does_not_stick(monkeypatch):
    import src.artifacts.queries as queries_module

    verdicts = iter(["transient refusal", None])
    monkeypatch.setattr(queries_module, "_sql_error", lambda sql: next(verdicts))
    manifest = [_q(sql="SELECT 21 AS n FROM orders")]

    assert _findings(manifest)
    assert _validate(manifest).names == ["revenue"]


def test_the_remote_verdict_is_reused_until_the_catalog_moves(monkeypatch):
    import src.artifacts.queries as queries_module

    calls: list[str] = []
    real_remote_reference = queries_module._remote_reference
    monkeypatch.setattr(
        queries_module,
        "_remote_reference",
        lambda sql, rows: calls.append(sql) or real_remote_reference(sql, rows),
    )
    manifest = [_q(sql="SELECT 31 AS n FROM orders")]

    _validate(manifest)
    _validate(manifest)
    assert len(calls) == 1

    moved = [{"id": "orders", "query_mode": "remote"}]
    assert _findings(manifest, catalog=moved)
    assert len(calls) == 2


def test_concurrent_cold_validations_compute_each_verdict_once(monkeypatch):
    import threading
    import time

    import src.artifacts.queries as queries_module

    calls: list[str] = []
    real_sql_error = queries_module._sql_error

    def slow_sql_error(sql):
        calls.append(sql)
        time.sleep(0.05)
        return real_sql_error(sql)

    monkeypatch.setattr(queries_module, "_sql_error", slow_sql_error)
    manifest = [_q(name=f"q{i}", sql=f"SELECT {40 + i} AS n FROM orders") for i in range(3)]
    threads = [threading.Thread(target=_validate, args=(manifest,)) for _ in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert sorted(calls) == sorted(q["sql"] for q in manifest)
