from __future__ import annotations

import pytest
from fastapi import HTTPException

from app.api.query import _assert_select_only
from src.sql_gate import Refusal, parse_sql
from src.sql_gate.functions import function_allowed

INSPECTION_LIMIT_BYTES = 1 << 20
LONG_STATEMENT_CHARS = 16 * 1024


def _refused_function_call(sql: str) -> str | None:
    parsed = parse_sql(sql, max_bytes=INSPECTION_LIMIT_BYTES)
    if isinstance(parsed, Refusal):
        return parsed.code
    return next((f.name for f in parsed.functions if not function_allowed(f.name, f.kind)), None)


def _refused_by_select_only_or_gate(sql: str) -> bool:
    try:
        _assert_select_only(sql.strip().lower())
    except HTTPException as exc:
        assert exc.status_code == 400
        return True
    return _refused_function_call(sql) is not None


PADAK_STATEMENT = "SELECT * FROM glob ('*')"

SPACING_VARIANTS = [
    PADAK_STATEMENT,
    "SELECT * FROM glob\t('*')",
    "SELECT * FROM glob\n('*')",
    "SELECT * FROM glob\u200b('*')",
    "SELECT * FROM glob/**/('*')",
    "SELECT * FROM \"glob\"('*')",
    "SELECT * FROM \"GLOB\" ('*')",
    "SELECT * FROM GLOB ('*')",
    "SELECT * FROM main.glob ('*')",
]

REFUSED = [
    *SPACING_VARIANTS,
    "SELECT * FROM read_text ('pyproject.toml')",
    "SELECT * FROM read_text\u200b('pyproject.toml')",
    "SELECT * FROM \"read_blob\" ('pyproject.toml')",
    "SELECT * FROM read_csv_auto ('x.csv')",
    "SELECT * FROM read_json_objects ('x.json')",
    "SELECT * FROM read_ndjson_auto ('x.json')",
    "SELECT * FROM read_xlsx ('x.xlsx')",
    "SELECT * FROM read_duckdb ('x.duckdb')",
    "SELECT * FROM read_avro ('x.avro')",
    "SELECT * FROM sniff_csv ('x.csv')",
    "SELECT * FROM parquet_file_metadata ('x.parquet')",
    "SELECT * FROM parquet_kv_metadata ('x.parquet')",
    "SELECT * FROM parquet_full_metadata ('x.parquet')",
    "SELECT * FROM parquet_bloom_probe ('x.parquet', 'c', 1)",
    "SELECT * FROM iceberg_metadata ('x')",
    "SELECT * FROM delta_list_files ('x', 1, true, true)",
    "SELECT * FROM ducklake_list_files ('x', 't', NULL, NULL, NULL)",
    "SELECT * FROM sqlite_scan ('x.db', 't')",
    "SELECT * FROM duckdb_extensions ()",
    "SELECT * FROM duckdb_temporary_files ()",
    "SELECT * FROM duckdb_secrets ()",
    "SELECT * FROM which_secret ('s3://b/k', 's3')",
    "SELECT json_execute_serialized_sql ('{}')",
    "SELECT * FROM query\u200b('select 1')",
    "SELECT * FROM t WHERE x IN (SELECT file FROM glob ('*'))",
    "WITH a AS (SELECT * FROM glob ('*')) SELECT * FROM a",
    "SELECT * FROM t WHERE EXISTS (FROM glob ('*'))",
]

ALLOWED = [
    "SELECT * FROM customers",
    "SELECT * FROM range (3)",
    "SELECT * FROM generate_series (1, 3)",
    "SELECT unnest ([1, 2])",
    "SELECT * FROM customers WHERE name GLOB '*.csv'",
    "SELECT 'glob (x)' AS note",
    "SELECT read_count, glob_pattern FROM job_history",
    "SELECT count(*) FROM customers",
]


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


@pytest.mark.parametrize("sql", SPACING_VARIANTS)
def test_analyst_cannot_list_the_server_working_directory(seeded_app, sql):
    r = seeded_app["client"].post("/api/query", json={"sql": sql}, headers=_auth(seeded_app["analyst_token"]))

    assert r.status_code == 403, r.text
    assert "pyproject.toml" not in r.text
    assert "not allowed" in r.text


@pytest.mark.parametrize("sql", REFUSED)
def test_select_only_guard_or_gate_refuses_file_and_engine_table_functions(sql):
    assert _refused_by_select_only_or_gate(sql)


@pytest.mark.parametrize("sql", ALLOWED)
def test_ordinary_sql_is_still_accepted(sql):
    _assert_select_only(sql.strip().lower())
    assert _refused_function_call(sql.lower()) is None


def test_unparseable_statement_is_refused_by_the_gate():
    assert _refused_function_call("select * from glob\u200b('*') where )(") == "sql_not_parseable"
    assert _refused_function_call("select * from \"read_text\" ('x') where )(") == "sql_not_parseable"


def test_a_string_literal_naming_the_function_is_data_not_a_call():
    assert _refused_function_call("select 'glob (x)' where )(") == "sql_not_parseable"
    assert _refused_function_call("select 'glob (x)' as note") is None


def test_duckdb_serializes_a_table_function_call_with_its_name():
    import json

    import duckdb

    document = json.loads(duckdb.connect().execute("SELECT json_serialize_sql(?)", [PADAK_STATEMENT]).fetchone()[0])
    names = set()
    stack = [document]
    while stack:
        node = stack.pop()
        if isinstance(node, dict):
            if "function_name" in node:
                names.add(node["function_name"])
            stack.extend(node.values())
        elif isinstance(node, list):
            stack.extend(node)
    assert "glob" in names


def test_hybrid_engine_refuses_the_spaced_call():
    import duckdb

    from src.db import snapshot_local_views
    from src.remote_query import RemoteQueryEngine, RemoteQueryError

    conn = duckdb.connect()
    try:
        snapshot_local_views(conn)
        with pytest.raises(RemoteQueryError) as refused:
            RemoteQueryEngine(conn, bq_access=object()).execute(PADAK_STATEMENT)
        assert refused.value.details["error"] == "sql_function_not_allowed"
    finally:
        conn.close()


def test_access_policy_body_refuses_the_spaced_call():
    from src.access_policy_validate import PolicyValidationError, validate_policy_sql

    with pytest.raises(PolicyValidationError):
        validate_policy_sql(
            "SELECT * FROM invoices WHERE cost_center IN (SELECT file FROM glob ('*'))",
            table_id="invoices",
            table_name="invoices",
            mapping_table_names=set(),
            for_remote=False,
        )


LONG_PADDING = " AND " + " AND ".join(f"c{i} = {i}" for i in range(2500))

FALLBACK_PARENTHESISED_OPERATOR_USES = [
    "SELECT * FROM t WHERE filename GLOB ('*.csv')" + LONG_PADDING,
    "SELECT * FROM t WHERE \"filename\" GLOB ('*.csv')" + LONG_PADDING,
    "SELECT * FROM t WHERE (filename) GLOB ('*.csv')" + LONG_PADDING,
    "SELECT * FROM t WHERE filename /* c */ GLOB ('*.csv')" + LONG_PADDING,
]

FALLBACK_BARE_OPERATOR_USES = [
    "SELECT * FROM t WHERE filename GLOB '*.csv'" + LONG_PADDING,
    "SELECT * FROM t WHERE (filename GLOB '*.csv')" + LONG_PADDING,
]

FALLBACK_CALLS = [
    "SELECT * FROM glob ('*') WHERE TRUE" + LONG_PADDING,
    "SELECT * FROM t, glob ('*') WHERE TRUE" + LONG_PADDING,
    "SELECT * FROM t JOIN LATERAL glob ('*') ON TRUE WHERE TRUE" + LONG_PADDING,
    "SELECT * FROM t WHERE x IN (FROM glob ('*'))" + LONG_PADDING,
    "SELECT * FROM t WHERE x IN (SELECT * FROM/**/glob\u200b('*'))" + LONG_PADDING,
    "SELECT * FROM t AS \"glob\" ('*')" + LONG_PADDING,
    "SELECT * FROM t WHERE x = 'a' AND y IN (SELECT file FROM \"glob\"('*'))" + LONG_PADDING,
    "SELECT * FROM t WHERE x = glob ('*')" + LONG_PADDING,
    "SELECT * FROM (SELECT 1) AS s, glob ('*') WHERE TRUE" + LONG_PADDING,
    "SELECT * FROM (SELECT 1) s(a), (glob ('*')) WHERE TRUE" + LONG_PADDING,
]


@pytest.mark.parametrize("sql", FALLBACK_PARENTHESISED_OPERATOR_USES)
def test_long_statement_with_a_parenthesised_glob_operand_is_read_as_the_operator(sql):
    assert len(sql) > LONG_STATEMENT_CHARS
    assert _refused_function_call(sql.lower()) is None


@pytest.mark.parametrize("sql", FALLBACK_BARE_OPERATOR_USES)
def test_long_statement_with_a_bare_glob_operand_is_accepted(sql):
    assert len(sql) > LONG_STATEMENT_CHARS
    assert _refused_function_call(sql.lower()) is None


@pytest.mark.parametrize("sql", FALLBACK_CALLS)
def test_long_statement_calling_glob_is_still_refused(sql):
    assert len(sql) > LONG_STATEMENT_CHARS
    assert _refused_function_call(sql.lower()) in ("glob", "sql_not_parseable")


def test_a_scalar_call_is_refused_by_the_gate():
    assert _refused_function_call("select json_execute_serialized_sql('{}')") == "json_execute_serialized_sql"
