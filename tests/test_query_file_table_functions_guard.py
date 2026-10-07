from __future__ import annotations

import pytest
from fastapi import HTTPException

from app.api.query import _assert_select_only, _refused_function_call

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

    assert r.status_code == 400, r.text
    assert "pyproject.toml" not in r.text
    assert "not allowed" in r.text


@pytest.mark.parametrize("sql", REFUSED)
def test_select_only_guard_refuses_file_and_engine_table_functions(sql):
    with pytest.raises(HTTPException) as exc:
        _assert_select_only(sql.strip().lower())
    assert exc.value.status_code == 400


@pytest.mark.parametrize("sql", ALLOWED)
def test_ordinary_sql_is_still_accepted(sql):
    _assert_select_only(sql.strip().lower())
    assert _refused_function_call(sql.lower()) is None


def test_unparseable_statement_falls_back_to_a_text_scan():
    assert _refused_function_call("select * from glob\u200b('*') where )(") == "glob"
    assert _refused_function_call("select * from \"read_text\" ('x') where )(") == "read_text"


def test_a_string_literal_naming_the_function_is_data_on_the_fallback_too():
    assert _refused_function_call("select 'glob (x)' where )(") is None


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
    from src.remote_query import RemoteQueryError, _validate_sql

    with pytest.raises(RemoteQueryError):
        _validate_sql(PADAK_STATEMENT)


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
def test_long_statement_with_a_parenthesised_glob_operand_is_refused(sql):
    from app.api.query import _MAX_ORACLE_SQL_CHARS

    assert len(sql) > _MAX_ORACLE_SQL_CHARS
    assert _refused_function_call(sql.lower()) == "glob"


@pytest.mark.parametrize("sql", FALLBACK_BARE_OPERATOR_USES)
def test_long_statement_with_a_bare_glob_operand_is_accepted(sql):
    from app.api.query import _MAX_ORACLE_SQL_CHARS

    assert len(sql) > _MAX_ORACLE_SQL_CHARS
    assert _refused_function_call(sql.lower()) is None


@pytest.mark.parametrize("sql", FALLBACK_CALLS)
def test_long_statement_calling_glob_is_still_refused(sql):
    from app.api.query import _MAX_ORACLE_SQL_CHARS

    assert len(sql) > _MAX_ORACLE_SQL_CHARS
    assert _refused_function_call(sql.lower()) == "glob"


def test_oracle_that_stops_naming_scalar_calls_hands_over_to_the_text_scan(monkeypatch):
    import app.api.query as query_module

    unguarded = query_module._sql_called_function_names_unguarded

    def drops_scalar_names(sql):
        names = unguarded(sql)
        return None if names is None else names - {"json_execute_serialized_sql"}

    monkeypatch.setattr(query_module, "_sql_called_function_names_unguarded", drops_scalar_names)
    monkeypatch.setattr(query_module, "_FUNCTION_ORACLE_HEALTHY", None)

    assert _refused_function_call("select json_execute_serialized_sql('{}')") == "json_execute_serialized_sql"
