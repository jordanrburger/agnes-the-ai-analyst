import itertools
import re

import duckdb
import pytest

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
    c.execute("CREATE TEMP TABLE _agnes_local_views AS SELECT 1 AS a")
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
