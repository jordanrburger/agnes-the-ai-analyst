import itertools
import re

import duckdb
import pytest

from src.db import snapshot_local_views
from src.sql_gate.catalog_view import CatalogView, resolve
from src.sql_gate.parse import ParsedSql, parse_sql


@pytest.fixture
def conn(tmp_path):
    default = tmp_path / "server.duckdb"
    c = duckdb.connect(str(default))
    c.execute("CREATE TABLE main.orders(a INT)")
    c.execute("CREATE SCHEMA jira")
    c.execute("CREATE TABLE jira.issues(a INT)")
    for extract in ("jira", "sales"):
        path = tmp_path / f"{extract}.duckdb"
        e = duckdb.connect(str(path))
        e.execute("CREATE TABLE main.issues(a INT)")
        e.execute("CREATE TABLE main.orders(a INT)")
        e.close()
        c.execute(f"ATTACH '{path}' AS {extract} (READ_ONLY)")
    snapshot_local_views(c)
    yield c
    c.close()


def _bound_table(conn, sql):
    plan = "\n".join(row[1] for row in conn.execute("EXPLAIN " + sql).fetchall())
    match = re.search(r"Table:\s*│\s*\n\s*│\s*(\S+)", plan)
    return match.group(1).replace('"', "").lower() if match else None


NAMES = ["orders", "issues", "ORDERS", '"Issues"']
PREFIXES = ["", "main.", "jira.", "sales.", "server.main.", "jira.main.", "server.jira.", "Main.", '"jira".']


@pytest.mark.parametrize(("prefix", "name"), list(itertools.product(PREFIXES, NAMES)))
def test_gate_resolves_like_duckdb(conn, prefix, name):
    sql = f"SELECT * FROM {prefix}{name}"
    try:
        bound = _bound_table(conn, sql)
    except (duckdb.CatalogException, duckdb.BinderException):
        bound = None
    view = CatalogView.from_connection(conn, extra_default_names=[])
    parsed = parse_sql(sql, max_bytes=1 << 20)
    assert isinstance(parsed, ParsedSql)
    resolved = resolve(parsed.relations[0], view)
    if bound is None:
        assert resolved.place in {"unknown", "system"}, (sql, resolved)
    else:
        assert resolved.place != "unknown", (sql, bound)
        assert (resolved.catalog, resolved.schema, resolved.name) == tuple(bound.split(".")), (sql, bound, resolved)


def test_bound_table_reads_the_scanned_table_from_the_plan(conn):
    assert _bound_table(conn, "SELECT * FROM orders") == "server.main.orders"
    assert _bound_table(conn, "SELECT * FROM sales.issues") == "sales.main.issues"


def test_cte_shadow_matches_duckdb(conn):
    sql = "WITH x AS (SELECT * FROM orders), orders AS (SELECT 2 AS a) SELECT * FROM x"
    parsed = parse_sql(sql, max_bytes=1 << 20)
    assert [r.name for r in parsed.relations] == ["orders"]
    assert _bound_table(conn, sql) is not None


def _ducklake_available() -> bool:
    probe = duckdb.connect()
    try:
        probe.execute("INSTALL ducklake")
        probe.execute("LOAD ducklake")
        return True
    except duckdb.Error:
        return False
    finally:
        probe.close()


@pytest.fixture
def lake_conn(tmp_path):
    if not _ducklake_available():
        pytest.skip("DuckDB 'ducklake' extension cannot be loaded in this environment")
    c = duckdb.connect()
    c.execute("LOAD ducklake")
    c.execute(f"ATTACH 'ducklake:{tmp_path}/meta.ducklake' AS lake (DATA_PATH '{tmp_path}/data')")
    c.execute("CREATE SCHEMA lake.jira")
    for place in ("lake.main.orders", "lake.main.issues", "lake.jira.issues", "memory.main.orders", "memory.main.x"):
        c.execute(f"CREATE TABLE {place}(origin VARCHAR)")
        c.execute(f"INSERT INTO {place} VALUES ('{place}')")
    c.execute("USE lake")
    snapshot_local_views(c)
    yield c
    c.close()


def _bound_origin(conn, sql):
    try:
        row = conn.execute(sql).fetchone()
    except (duckdb.CatalogException, duckdb.BinderException):
        return None
    return row[0] if row else None


LAKE_PREFIXES = ["", "main.", "jira.", "lake.", "lake.main.", "lake.jira.", "Main.", '"lake".']


@pytest.mark.parametrize(("prefix", "name"), list(itertools.product(LAKE_PREFIXES, NAMES)))
def test_gate_resolves_like_duckdb_on_a_ducklake_cursor(lake_conn, prefix, name):
    sql = f"SELECT origin FROM {prefix}{name}"
    bound = _bound_origin(lake_conn, sql)
    view = CatalogView.from_connection(lake_conn, extra_default_names=[])
    parsed = parse_sql(sql, max_bytes=1 << 20)
    assert isinstance(parsed, ParsedSql)
    resolved = resolve(parsed.relations[0], view)
    if bound is None:
        assert resolved.place in {"unknown", "system"}, (sql, resolved)
    else:
        assert resolved.place == "default", (sql, bound, resolved)
        assert f"{resolved.catalog}.{resolved.schema}.{resolved.name}" == bound, (sql, bound, resolved)


@pytest.mark.parametrize(
    "reference",
    ["memory.main.orders", "memory.orders", "memory.main.x", "__ducklake_metadata_lake.main.ducklake_table"],
)
def test_ducklake_side_catalogs_resolve_to_system(lake_conn, reference):
    lake_conn.execute(f"SELECT * FROM {reference} LIMIT 0")
    view = CatalogView.from_connection(lake_conn, extra_default_names=[])
    parsed = parse_sql(f"SELECT * FROM {reference}", max_bytes=1 << 20)
    assert isinstance(parsed, ParsedSql)
    assert resolve(parsed.relations[0], view).place == "system"
