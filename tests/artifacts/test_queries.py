"""``queries.json`` validation — the gate an artifact's SQL passes twice.

Publish time and execution time call the SAME :func:`validate_manifest`, so
these tests are the whole contract for both: if a statement is refused here
it can never run, and if the catalog moves under a published bundle the
re-validation refuses it then instead. No database and no query engine —
validation is a pure function of (document, ``remote_allowed``, catalog).
"""

from __future__ import annotations

import hashlib
import json

import pytest
from cachetools import LRUCache

import src.artifacts.queries as queries_module
from src.artifacts.queries import (
    HARD_MAX_ROWS,
    InvalidQueries,
    Manifest,
    parse_manifest,
    validate_manifest,
)

CATALOG = [
    {"id": "orders", "query_mode": "local"},
    {"id": "web_sessions", "query_mode": "remote"},
]


@pytest.fixture(autouse=True)
def _fresh_verdict_caches(monkeypatch):
    for name in ("_SQL_ERROR_CACHE", "_REMOTE_REFERENCE_CACHE"):
        monkeypatch.setattr(queries_module, name, LRUCache(maxsize=queries_module._VERDICT_CACHE_SIZE))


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


def test_an_unknown_schema_version_is_refused_rather_than_guessed():
    with pytest.raises(InvalidQueries) as exc:
        _validate({"schema": 2, "queries": []})
    assert "schema" in exc.value.message


@pytest.mark.parametrize(
    "document",
    [{}, {"schema": 1}, {"schema": 1, "query": [_q()]}, {"fetchs": [], "queries": []}, {"queries": False}],
)
def test_a_document_without_a_queries_list_or_with_an_unknown_field_is_refused(document):
    with pytest.raises(InvalidQueries) as exc:
        _validate(document)
    assert exc.value.code == "invalid_queries" and exc.value.status == 422


def test_an_explicit_empty_queries_list_is_still_an_empty_manifest():
    assert _validate({"schema": 1, "queries": []}).queries == ()


@pytest.mark.parametrize(
    "name",
    ["Revenue", "1revenue", "revenue-by-region", "revenue by region", "", "a" * 65, "../escape"],
)
def test_a_name_outside_the_grammar_is_refused(name):
    findings = _findings([_q(name=name)])
    assert findings[0]["error"].startswith("name must match")


def test_duplicate_names_are_refused_because_the_name_is_the_key():
    findings = _findings([_q(), _q(sql="SELECT 2 AS n")])
    assert findings[0]["error"] == "duplicate query name"


def test_every_bad_query_is_reported_not_just_the_first():
    findings = _findings([_q(name="A"), _q(name="b", sql=""), _q(name="c")])
    assert [f["index"] for f in findings] == [0, 1]


def test_an_undeclared_max_rows_stays_undeclared_and_a_declared_one_is_capped_at_the_hard_ceiling():
    assert _validate([_q()]).queries[0].max_rows is None
    assert "max_rows" not in _validate([_q()]).as_dict()["queries"][0]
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


# -- remote tables -------------------------------------------------------


def test_a_remote_table_is_refused_unless_the_artifact_allows_it():
    findings = _findings([_q(sql="SELECT * FROM web_sessions")])
    assert "web_sessions" in findings[0]["error"]
    assert "remote" in findings[0]["error"]

    allowed = _validate([_q(sql="SELECT * FROM web_sessions")], remote_allowed=True)
    assert allowed.names == ["revenue"]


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


def test_a_bundle_stored_with_the_old_default_keeps_its_bytes_and_hash():
    stored = (
        b'{"queries":[{"description":null,"max_rows":5000,"name":"orders_default",'
        b'"sql":"SELECT order_id FROM orders"}],"schema":1}'
    )
    manifest = parse_manifest(json.loads(stored))
    assert manifest.to_json() == stored
    assert manifest.hash == hashlib.sha256(stored).hexdigest()
    assert manifest.queries[0].max_rows == 5000


def test_the_hash_moves_when_anything_executable_moves():
    base = _validate([_q()])
    assert base.hash != _validate([_q(sql="SELECT 2 AS n FROM orders")]).hash
    assert base.hash != _validate([_q(max_rows=10)]).hash
    assert base.hash != _validate([_q(name="revenue_2")]).hash
    assert base.hash != _validate([_q(), _q(name="other")]).hash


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
    from collections import Counter

    import src.artifacts.queries as queries_module
    from tests._wait import wait_until

    workers = 8
    calls: list[str] = []
    arrivals: Counter[str] = Counter()
    arrivals_lock = threading.Lock()
    real_memoized = queries_module._memoized_allowance
    real_sql_error = queries_module._sql_error

    def counting_memoized(cache, key, compute):
        if cache is queries_module._SQL_ERROR_CACHE:
            with arrivals_lock:
                arrivals[key[0]] += 1
        return real_memoized(cache, key, compute)

    def gated_sql_error(sql):
        calls.append(sql)
        wait_until(lambda: arrivals[sql] == workers, timeout=5)
        return real_sql_error(sql)

    monkeypatch.setattr(queries_module, "_memoized_allowance", counting_memoized)
    monkeypatch.setattr(queries_module, "_sql_error", gated_sql_error)
    manifest = [_q(name=f"q{i}", sql=f"SELECT {40 + i} AS n FROM orders") for i in range(3)]
    results: list[Manifest] = []
    threads = [threading.Thread(target=lambda: results.append(_validate(manifest))) for _ in range(workers)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=10)

    assert not any(thread.is_alive() for thread in threads)
    assert len(results) == workers
    assert arrivals == Counter({q["sql"]: workers for q in manifest})
    assert sorted(calls) == sorted(q["sql"] for q in manifest)


RANGE_SQL = "SELECT SUM(n) AS n FROM orders WHERE day BETWEEN $from AND $to"
RANGE = [
    {"name": "from", "type": "date", "min": {"days_ago": 365}, "default": {"days_ago": 30}},
    {"name": "to", "type": "date", "min": {"days_ago": 365}, "max": "today", "default": "today"},
]


def _with_gate(queries, **kw) -> Manifest:
    return validate_manifest(queries, remote_allowed=False, catalog=CATALOG, **kw)


@pytest.mark.parametrize(
    ("sql", "parameters", "error"),
    [
        ("SELECT * FROM $from", RANGE[:1], "only stand for a value"),
        (RANGE_SQL, [{**RANGE[0], "default": None}, RANGE[1]], "needs a default"),
        (RANGE_SQL, [{**RANGE[0], "min": None}, RANGE[1]], "needs a min"),
        (RANGE_SQL, [{**RANGE[0], "default": {"days_ago": -1}}, RANGE[1]], "days_ago"),
        (RANGE_SQL, [{**RANGE[0], "default": "today"}, {**RANGE[1], "default": {"days_ago": 3}}], "after"),
        ("SELECT n FROM web_sessions WHERE day BETWEEN $from AND $to", RANGE, "remote table"),
        ("SELECT n FROM orders WHERE account = $p", [{"name": "p", "type": "string[]", "default": []}], "IN ($p)"),
        ("SELECT n FROM orders WHERE x IN ($p)", [{"name": "p", "type": "int[]", "default": [], "min": 0}], "list"),
        ("SELECT n FROM orders WHERE x IN ($p)", [{"name": "p", "type": "string[]", "default": ["a\\b"]}], "backslash"),
        (
            "SELECT n FROM orders WHERE x IN ($p)",
            [{"name": "p", "type": "string[]", "default": [], "allowed": ["ok", "a\nb"]}],
            "control character",
        ),
        ("SELECT n FROM orders WHERE x = $p", [{"name": "p", "type": "string", "default": "a\\b"}], "backslash"),
        ("SELECT n FROM orders WHERE x IN ($p)", [{"name": "p", "type": "float[]", "default": []}], "type must be"),
    ],
)
def test_reader_parameters_are_declared_like_a_certified_query_and_unsafe_ones_are_refused(sql, parameters, error):
    with pytest.raises(InvalidQueries) as exc:
        _with_gate([_q(sql=sql, parameters=parameters)])
    assert error in exc.value.findings[0]["error"]


def test_reader_parameters_are_stored_as_written():
    manifest = _with_gate([_q(sql=RANGE_SQL, parameters=RANGE)])
    assert manifest.as_dict()["queries"][0]["parameters"] == RANGE
    assert parse_manifest(json.loads(manifest.to_json())).queries[0].parameters == tuple(RANGE)
    assert "certified query" in _findings([_q(params={"from": "2026-01-01"})])[0]["error"]


def _wide(count: int) -> dict:
    names = [f"p{i}" for i in range(count)]
    return _q(
        sql=f"SELECT COUNT(*) AS n FROM orders WHERE n IN ({', '.join('$' + n for n in names)})",
        parameters=[{"name": n, "type": "int", "default": i} for i, n in enumerate(names)],
    )


def test_the_parameter_cap_is_the_instance_setting_at_publish_and_never_breaks_a_published_query(monkeypatch):
    from app import instance_config
    from src.artifacts import reader_params

    monkeypatch.setitem(instance_config._ARTIFACTS_LIMIT_DEFAULTS, "max_parameters_per_query", 20)
    error = _findings([_wide(25)])[0]["error"]
    assert "at most 20 parameters" in error and "max_parameters_per_query" in error

    monkeypatch.setitem(instance_config._ARTIFACTS_LIMIT_DEFAULTS, "max_parameters_per_query", 40)
    stored = json.loads(_with_gate([_wide(25)]).to_json())

    monkeypatch.setitem(instance_config._ARTIFACTS_LIMIT_DEFAULTS, "max_parameters_per_query", 10)
    query = validate_manifest(stored, remote_allowed=False, catalog=CATALOG, trusted=True).queries[0]
    assert len(reader_params.projection(query) or []) == 25
    assert "IN (0, 1, 2" in reader_params.default_sql(query)
    chosen = reader_params.decode({f"p{i}": 100 + i for i in range(25)})
    assert "IN (100, 101, 102" in reader_params.bind_entry(query, chosen).sql
    assert "at most 10 parameters" in _findings([stored["queries"][0]])[0]["error"]


def test_no_setting_lets_a_query_or_a_reader_pass_the_code_ceiling(monkeypatch):
    from app import instance_config
    from src.artifacts import reader_params
    from src.artifacts.errors import ArtifactError
    from src.semantic.certified_query import HARD_MAX_PARAMETERS

    monkeypatch.setitem(instance_config._ARTIFACTS_LIMIT_DEFAULTS, "max_parameters_per_query", 1000)
    assert reader_params.declared_cap() == HARD_MAX_PARAMETERS
    assert f"at most {HARD_MAX_PARAMETERS} parameters" in _findings([_wide(HARD_MAX_PARAMETERS + 1)])[0]["error"]
    with pytest.raises(ArtifactError) as raised:
        reader_params.decode({f"p{i}": i for i in range(HARD_MAX_PARAMETERS + 1)})
    assert raised.value.code == "invalid_parameter_value"


class _FetchGate:
    def __init__(self, *, enabled: bool = True) -> None:
        self.enabled = enabled
        self.admitted: list[Manifest] = []

    def require_enabled(self) -> None:
        if not self.enabled:
            from src.artifacts.errors import ArtifactError

            raise ArtifactError("fetches_disabled", 422, "off")

    def admit(self, manifest: Manifest) -> None:
        self.admitted.append(manifest)


def _fetch(**over) -> dict:
    fetch = {
        "name": "issues",
        "source": "github",
        "tool": "search_issues",
        "arguments": {"q": "is:open", "perPage": 50},
        "rows_path": "items",
        "columns": [
            {"name": "id", "path": "id", "type": "BIGINT"},
            {"name": "login", "path": "user.login", "type": "VARCHAR", "required": True},
        ],
    }
    fetch.update(over)
    return fetch


def _over(**over) -> dict:
    query = {"name": "open_issues", "sql": "SELECT count(*) AS n FROM issues", "over": "fetches"}
    query.update(over)
    return query


def _bundle(fetches=None, queries=None) -> dict:
    return {
        "schema": 1,
        "fetches": [_fetch()] if fetches is None else fetches,
        "queries": [_over()] if queries is None else queries,
    }


def _fetch_validate(raw, gate=None) -> Manifest:
    return validate_manifest(raw, remote_allowed=False, catalog=CATALOG, fetch_gate=gate or _FetchGate())


def _fetch_findings(raw) -> list[dict]:
    with pytest.raises(InvalidQueries) as exc:
        _fetch_validate(raw)
    return exc.value.findings


def test_a_manifest_with_fetches_round_trips_through_its_canonical_json_and_hash():
    gate = _FetchGate()
    manifest = _fetch_validate(_bundle(), gate)
    assert gate.admitted == [manifest]
    stored = json.loads(manifest.to_json())
    assert stored["fetches"][0]["columns"][0] == {"name": "id", "path": "id", "type": "BIGINT", "required": False}
    assert stored["fetches"][0]["max_pages"] == 1
    assert stored["queries"][0]["over"] == "fetches"
    trusted = parse_manifest(stored)
    assert trusted.hash == manifest.hash
    assert trusted.queries[0].over_fetches and trusted.fetch_names == ["issues"]
    rechecked = validate_manifest(stored, remote_allowed=False, catalog=CATALOG, trusted=True)
    assert rechecked.hash == manifest.hash


def test_a_manifest_without_fetches_keeps_its_old_bytes_and_hash():
    stored = b'{"queries":[{"description":"d","name":"revenue","sql":"SELECT 1 AS n FROM orders"}],"schema":1}'
    manifest = _validate(json.loads(stored))
    assert manifest.to_json() == stored
    assert manifest.hash == hashlib.sha256(stored).hexdigest()
    assert "fetches" not in manifest.as_dict()


def test_missing_rows_are_empty_is_stored_only_when_true_so_older_bundles_keep_their_hash():
    base = _fetch_validate(_bundle())
    explicit_false = _fetch_validate(_bundle(fetches=[_fetch(missing_rows_are_empty=False)]))
    assert explicit_false.to_json() == base.to_json()
    assert "missing_rows_are_empty" not in json.loads(base.to_json())["fetches"][0]
    opted_in = _fetch_validate(_bundle(fetches=[_fetch(missing_rows_are_empty=True)]))
    stored = json.loads(opted_in.to_json())
    assert stored["fetches"][0]["missing_rows_are_empty"] is True
    assert opted_in.hash != base.hash
    assert parse_manifest(stored).hash == opted_in.hash
    assert parse_manifest(stored).fetches[0].missing_rows_are_empty is True


def test_key_column_is_stored_only_when_set_so_bundles_without_it_keep_their_hash():
    base = _fetch_validate(_bundle())
    assert base.hash == "c6075cede0eaafd976adb3d9de9bcdeaddc4dee8706710a30de63c94984d7a26"
    paged = _fetch(
        paging={"page_arg": "page", "per_page_arg": "perPage"}, max_pages=5, dedupe_on="id", missing_rows_are_empty=True
    )
    assert (
        _fetch_validate(_bundle(fetches=[paged])).hash
        == "431118f987fa6b570b07508429deb955e8b300d19609eb819249c075249eb83c"
    )
    assert "key_column" not in json.loads(base.to_json())["fetches"][0]
    keyed = _fetch_validate(
        _bundle(
            fetches=[
                _fetch(
                    rows_path="series.total",
                    key_column="month",
                    dedupe_on="month",
                    columns=[{"name": "new_accounts", "path": "movements.Net New.accounts", "type": "BIGINT"}],
                )
            ]
        )
    )
    stored = json.loads(keyed.to_json())
    assert stored["fetches"][0]["key_column"] == "month"
    assert stored["fetches"][0]["columns"][0]["path"] == "movements.Net New.accounts"
    assert _fetch_validate(_bundle(fetches=[_fetch(key_column="month")])).hash != base.hash
    assert parse_manifest(stored).hash == keyed.hash
    assert parse_manifest(stored).fetches[0].key_column == "month"


def test_total_path_is_stored_only_when_declared_so_page_paging_bundles_keep_their_hash():
    paging = {"page_arg": "page", "per_page_arg": "perPage", "start": 1}
    base = _fetch_validate(_bundle(fetches=[_fetch(paging=paging, max_pages=5)]))
    assert "total_path" not in json.loads(base.to_json())["fetches"][0]["paging"]
    hinted = _fetch_validate(_bundle(fetches=[_fetch(paging={**paging, "total_path": "total_count"}, max_pages=5)]))
    stored = json.loads(hinted.to_json())
    assert stored["fetches"][0]["paging"]["total_path"] == "total_count"
    assert hinted.hash != base.hash
    assert parse_manifest(stored).hash == hinted.hash


def test_the_hash_moves_when_a_fetch_argument_moves():
    base = _fetch_validate(_bundle())
    moved = _fetch_validate(_bundle(fetches=[_fetch(arguments={"q": "is:closed", "perPage": 50})]))
    assert base.hash != moved.hash


def test_fetches_without_a_gate_or_with_the_switch_off_are_refused_before_their_shape():
    with pytest.raises(InvalidQueries) as exc:
        validate_manifest(_bundle(), remote_allowed=False, catalog=CATALOG)
    assert "not supported here" in exc.value.message
    from src.artifacts.errors import ArtifactError

    with pytest.raises(ArtifactError) as off:
        _fetch_validate({"schema": 1, "fetches": "broken", "queries": [_over()]}, _FetchGate(enabled=False))
    assert off.value.code == "fetches_disabled"
    with pytest.raises(ArtifactError) as over_only:
        _fetch_validate([_over()], _FetchGate(enabled=False))
    assert over_only.value.code == "fetches_disabled"


@pytest.mark.parametrize(
    ("fetch", "error"),
    [
        (_fetch(extra=1), "extra is not a fetch field"),
        (_fetch(name="Issues"), "name must match"),
        (_fetch(source="bad source"), "source must be"),
        (_fetch(tool="a/b"), "tool must be"),
        (_fetch(arguments=[1]), "arguments must be an object"),
        (_fetch(rows_path=None), "rows_path is required"),
        (_fetch(rows_path=""), "rows_path is required"),
        (_fetch(columns=[]), "columns must be a list of 1 to 64"),
        (_fetch(columns=[{"name": f"c{i}", "path": "x", "type": "JSON"} for i in range(65)]), "1 to 64"),
        (_fetch(columns=[{"name": "id", "path": "id", "type": "INTEGER"}]), "type must be one of"),
        (_fetch(columns=[{"name": "id", "path": "id", "type": "BIGINT", "alias": "x"}]), "alias is not a column"),
        (_fetch(columns=[{"name": "id", "type": "BIGINT"}]), "needs a path"),
        (_fetch(columns=[{"name": "id", "path": "id", "type": "BIGINT"}] * 2), "duplicate column name id"),
        (_fetch(columns=[{"name": "id", "path": "id", "type": "BIGINT", "required": "yes"}]), "required must be"),
        (_fetch(incomplete_path=None), "incomplete_path must be"),
        (_fetch(max_pages=2), "max_pages above 1 needs paging"),
        (_fetch(paging={"cursor_arg": "after", "next_cursor_path": "cursor"}), "max_pages is required"),
        (_fetch(paging={"cursor_arg": "a", "page_arg": "p"}, max_pages=2), "not both"),
        (_fetch(paging={"cursor_arg": "q", "next_cursor_path": "c"}, max_pages=2), "leave it out of arguments"),
        (_fetch(paging={"cursor_arg": "after"}, max_pages=2), "next_cursor_path"),
        (_fetch(paging={"page_arg": "page", "per_page_arg": "size"}, max_pages=2), "positive integer in arguments"),
        (_fetch(paging={"page_arg": "page", "per_page_arg": "perPage", "start": -1}, max_pages=2), "paging.start"),
        (_fetch(paging={"page_arg": "page", "per_page_arg": "perPage", "x": 1}, max_pages=2), "paging.x"),
        (
            _fetch(paging={"page_arg": "page", "per_page_arg": "perPage", "total_path": "a..b"}, max_pages=2),
            "paging.total_path",
        ),
        (
            _fetch(paging={"cursor_arg": "after", "next_cursor_path": "c", "total_path": "n"}, max_pages=2),
            "paging.total_path is not a cursor paging field",
        ),
        (_fetch(paging={"size": 1}, max_pages=2), "needs cursor_arg"),
        (_fetch(paging={"page_arg": "page", "per_page_arg": "perPage"}, max_pages=11), "max_pages must be"),
        (_fetch(max_pages=True), "max_pages must be"),
        (_fetch(dedupe_on="missing"), "dedupe_on must name"),
        (_fetch(dedupe_on=None), "dedupe_on must name"),
        (_fetch(arguments={"q": {"$where": "1"}}), "$where is reserved"),
        (_fetch(arguments={"q": {"$relative_date": "today", "x": 1}}), "is reserved"),
        (_fetch(arguments={"since": {"$relative_date": {"days_ago": -1}}}), "days_ago must be"),
        (_fetch(arguments={"since": {"$relative_date": {"days_ago": True}}}), "days_ago must be"),
        (_fetch(arguments={"since": {"$relative_date": "yesterday"}}), "$relative_date takes"),
        (_fetch(arguments={"since": {"$relative_date": {"days_ago": 1, "format": "epoch"}}}), "$relative_date takes"),
        (_fetch(arguments={"q": {"$concat": []}}), "$concat takes"),
        (_fetch(arguments={"q": {"$concat": ["a"] * 17}}), "$concat takes"),
        (_fetch(arguments={"q": {"$concat": [1]}}), "$concat parts"),
        (_fetch(arguments={"q": {"$concat": ["a" * 1991, {"$relative_date": "today"}]}}), "longer than 2000"),
        (
            _fetch(
                arguments={"q": {"$concat": ["a" * 1981, {"$relative_date": {"days_ago": 1, "format": "datetime"}}]}}
            ),
            "longer than 2000",
        ),
        (_fetch(dedupe_on=["id"]), "dedupe_on must name"),
        (_fetch(missing_rows_are_empty=1), "missing_rows_are_empty must be true or false"),
        (_fetch(missing_rows_are_empty="true"), "missing_rows_are_empty must be true or false"),
        (_fetch(missing_rows_are_empty=None), "missing_rows_are_empty must be true or false"),
        (_fetch(dedupe_on={"id": 1}), "dedupe_on must name"),
        (_fetch(arguments={"$relative_date": "today"}), "is reserved"),
        (_fetch(arguments={"$concat": ["a"]}), "is reserved"),
        (_fetch(name="issues\n"), "name must match"),
        (_fetch(source="github\n"), "source must be"),
        (_fetch(tool="search_issues\n"), "tool must be"),
        (_fetch(rows_path="items\n"), "rows_path is required"),
        (_fetch(incomplete_path="incomplete\n"), "incomplete_path must be"),
        (_fetch(columns=[{"name": "id\n", "path": "id", "type": "BIGINT"}]), "a column name must match"),
        (_fetch(columns=[{"name": "id", "path": "id\n", "type": "BIGINT"}]), "needs a path"),
        (_fetch(paging={"cursor_arg": "after\n", "next_cursor_path": "c"}, max_pages=2), "paging.cursor_arg"),
        (_fetch(paging={"cursor_arg": "after", "next_cursor_path": "c\n"}, max_pages=2), "next_cursor_path"),
        (_fetch(paging={"page_arg": "page\n", "per_page_arg": "perPage"}, max_pages=2), "paging.page_arg"),
        (_fetch(arguments={"limit": float("nan")}), "no NaN"),
        (_fetch(key_column="Month"), "key_column must match"),
        (_fetch(key_column=None), "key_column must match"),
        (_fetch(key_column=["month"]), "key_column must match"),
        (_fetch(key_column="login"), "key_column login is also a declared column name"),
        (
            _fetch(
                key_column="month", columns=[{"name": f"c{n}", "path": f"c{n}", "type": "BIGINT"} for n in range(64)]
            ),
            "at most 64 columns",
        ),
        (
            _fetch(key_column="month", dedupe_on="day"),
            "dedupe_on must name one of the declared columns or the key_column",
        ),
        (_fetch(columns=[{"name": "n", "path": "movements. Net New", "type": "BIGINT"}]), "needs a path"),
        (_fetch(columns=[{"name": "n", "path": "movements.Net New ", "type": "BIGINT"}]), "needs a path"),
        (_fetch(rows_path=" series.total"), "rows_path is required"),
        (_fetch(arguments={"q": "x" * 20000}), "larger than"),
    ],
)
def test_every_malformed_fetch_is_refused_with_its_reason(fetch, error):
    findings = _fetch_findings(_bundle(fetches=[fetch]))
    fetch_findings = [f for f in findings if f.get("kind") == "fetch"]
    assert fetch_findings and error in fetch_findings[0]["error"], findings


def test_concat_counts_each_relative_date_by_its_format():
    for parts in (
        ["a" * 1990, {"$relative_date": "today"}],
        ["a" * 1980, {"$relative_date": {"days_ago": 0, "format": "datetime"}}],
    ):
        assert _fetch_validate(_bundle(fetches=[_fetch(arguments={"q": {"$concat": parts}})])).fetch_names == ["issues"]


@pytest.mark.parametrize("name", [["x"], {"a": 1}, 7, None])
def test_a_query_name_that_is_not_a_string_is_a_finding_not_a_crash(name):
    assert _findings([_q(name=name)])[0]["error"].startswith("name must match")
    findings = _fetch_findings(_bundle(queries=[_over(name=name), _over()]))
    assert findings[0]["error"].startswith("name must match")


def test_an_explicit_null_fetches_is_a_finding_and_needs_the_gate():
    findings = _fetch_findings({"schema": 1, "fetches": None, "queries": [_over()]})
    assert "fetches must be a list" in findings[0]["error"]
    from src.artifacts.errors import ArtifactError

    with pytest.raises(ArtifactError) as off:
        _fetch_validate({"schema": 1, "fetches": None, "queries": [_q()]}, _FetchGate(enabled=False))
    assert off.value.code == "fetches_disabled"
    assert _validate({"schema": 1, "queries": [_q()]}).names == ["revenue"]


def test_fetch_names_are_unique_and_never_shadow_a_query():
    findings = _fetch_findings(_bundle(fetches=[_fetch(), _fetch()]))
    assert findings[0]["error"] == "duplicate fetch name"
    clash = _fetch_findings(_bundle(fetches=[_fetch(name="open_issues")]))
    assert clash[0]["error"] == "a fetch and a query may not share a name"


def test_fetches_need_a_query_over_them_and_a_query_over_fetches_needs_fetches():
    unread = _fetch_findings(_bundle(queries=[_q()]))
    assert "no query reads these fetches" in unread[-1]["error"]
    orphan = _fetch_findings({"schema": 1, "queries": [_over()]})
    assert "needs a top-level fetches list" in orphan[0]["error"]


def test_more_fetches_than_the_instance_allows_are_refused():
    many = [_fetch(name=f"f{i}") for i in range(11)]
    with pytest.raises(InvalidQueries) as exc:
        _fetch_validate(_bundle(fetches=many))
    assert "at most 10 fetches" in exc.value.message


@pytest.mark.parametrize(
    ("query", "error"),
    [
        (_over(over="catalog"), 'over must be "fetches"'),
        (_over(over=None), 'over must be "fetches"'),
        (_over(sql=None, metric="m", time_range={"last": "30d"}), "only applies to a sql query"),
        (_over(sql=None, certified_query="slug"), "only applies to a sql query"),
        (_over(parameters=[]), "parameters is not supported on a query over fetches"),
        (_over(reader_filters=["x"]), "reader_filters is not supported"),
        (_over(pin={"table": "orders"}), "set by Agnes"),
        (_over(sql="SELECT * FROM orders"), "orders is not a fetch of this artifact"),
        (_over(sql="SELECT * FROM main.issues"), "main.issues is not a fetch"),
        (_over(sql="SELECT * FROM range(10)"), "range() is a table function"),
        (_over(sql="SELECT * FROM read_csv('/etc/passwd')"), "not allowed"),
        (_over(sql="ATTACH 'x.db'"), ""),
    ],
)
def test_a_query_over_fetches_is_plain_sql_over_its_fetches_only(query, error):
    findings = _fetch_findings(_bundle(queries=[query]))
    assert any(error in f["error"] for f in findings), findings


def test_a_query_over_fetches_may_join_its_fetches_and_use_ctes():
    sql = (
        "WITH recent AS (SELECT * FROM issues) "
        "SELECT r.login, count(*) AS n FROM recent r JOIN web_sessions w ON w.id = r.id GROUP BY 1"
    )
    raw = _bundle(fetches=[_fetch(), _fetch(name="web_sessions")], queries=[_over(sql=sql)])
    assert _fetch_validate(raw).fetch_names == ["issues", "web_sessions"]


def test_relative_dates_and_concat_resolve_and_literal_strings_stay_literal():
    from datetime import date

    from src.artifacts.queries import resolve_fetch_arguments

    resolved = resolve_fetch_arguments(
        {
            "literal": "today",
            "since": {"$relative_date": {"days_ago": 7}},
            "until": {"$relative_date": {"days_ago": 0, "format": "datetime"}},
            "q": {"$concat": ["updated:>=", {"$relative_date": "today"}]},
            "nested": [{"day": {"$relative_date": "today"}}],
        },
        date(2026, 3, 1),
    )
    assert resolved == {
        "literal": "today",
        "since": "2026-02-22",
        "until": "2026-03-01T00:00:00Z",
        "q": "updated:>=2026-03-01",
        "nested": [{"day": "2026-03-01"}],
    }
    with pytest.raises(ValueError):
        resolve_fetch_arguments({"x": {"$now": 1}}, date(2026, 3, 1))
