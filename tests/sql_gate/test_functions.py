import re

import duckdb
import pytest

from src.sql_gate import functions


@pytest.mark.parametrize("name", ["upper", "count_star", "row_number", "+", "~~", "list_transform", "struct_pack", "date_trunc", "json_extract"])
def test_ordinary_scalar_allowed(name):
    assert functions.function_allowed(name, "scalar")


@pytest.mark.parametrize("name", ["getenv", "current_setting", "json_execute_serialized_sql", "glob", "read_csv", "which_secret", "checkpoint", "bigquery_query", "write_log", "sleep_ms", "pg_sleep", "get_block_size", "format_type", "in_search_path", "stats"])
def test_dangerous_refused(name):
    assert not functions.function_allowed(name, "scalar")
    assert not functions.function_allowed(name, "table")


@pytest.mark.parametrize("name", ["unnest", "range", "generate_series"])
def test_table_allowlist(name):
    assert functions.function_allowed(name, "table")


@pytest.mark.parametrize("name", ["read_parquet", "query", "query_table", "pragma_table_info", "parquet_scan", "duckdb_tables", "sniff_csv"])
def test_other_table_functions_refused(name):
    assert not functions.function_allowed(name, "table")


def test_dual_registered_names_are_scalar_only():
    assert functions.function_allowed("repeat", "scalar")
    assert not functions.function_allowed("repeat", "table")
    assert functions.function_allowed("range", "scalar")


def test_allowlist_loaded_from_package():
    assert functions.ALLOWED
    assert functions.DENIED


def test_unknown_function_refused():
    assert not functions.function_allowed("agnes_internal_udf_that_does_not_exist", "scalar")


def test_case_insensitive():
    assert functions.function_allowed("UPPER", "scalar")


def test_every_engine_function_is_classified():
    conn = duckdb.connect()
    for extension in functions.GATE_EXTENSIONS:
        conn.execute(f"LOAD {extension}")
    unclassified = functions.inventory(conn) - functions.ALLOWED - functions.DENIED
    assert not unclassified, (
        f"{len(unclassified)} DuckDB functions are neither allowed nor denied, e.g. {sorted(unclassified)[:20]}. "
        "Add any that reach files, network, settings or the engine to src/sql_gate/functions_denied.txt, "
        "then run scripts/dev/generate_sql_gate_functions.py."
    )


def test_lists_do_not_overlap():
    assert not functions.ALLOWED & functions.DENIED


def test_refused_lists_from_query_py_are_denied():
    from app.api import query

    for name in query._REFUSED_FUNCTIONS:
        assert name in functions.DENIED, name
    conn = duckdb.connect()
    for extension in functions.GATE_EXTENSIONS:
        conn.execute(f"LOAD {extension}")
    for name in functions.inventory(conn):
        if name.startswith(query._REFUSED_FUNCTION_PREFIXES) or name.endswith(query._REFUSED_FUNCTION_SUFFIXES):
            assert name in functions.DENIED, name


def test_allowed_macros_have_no_subquery():
    conn = duckdb.connect()
    for extension in functions.GATE_EXTENSIONS:
        conn.execute(f"LOAD {extension}")
    rows = conn.execute(
        "SELECT DISTINCT lower(function_name), macro_definition FROM duckdb_functions() WHERE function_type = 'macro'"
    ).fetchall()
    offenders = [
        name
        for name, definition in rows
        if name in functions.ALLOWED and re.search(r"\b(select|from)\b", definition or "", re.IGNORECASE)
    ]
    assert not offenders, offenders
