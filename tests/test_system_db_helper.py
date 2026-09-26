"""``tests/_system_db.py::migrated_system_db`` yields the same database ``_ensure_schema`` builds."""

from __future__ import annotations

import ast
import re
from pathlib import Path

import duckdb
import pytest

from src.db import _ensure_schema
from tests import conftest as harness
from tests._system_db import migrated_system_db

_CATALOG = {
    "tables": "SELECT schema_name, table_name FROM duckdb_tables() WHERE database_name = current_database()",
    "columns": (
        "SELECT table_name, column_name, data_type, is_nullable, column_default "
        "FROM information_schema.columns WHERE table_catalog = current_database()"
    ),
    "indexes": "SELECT table_name, index_name, sql FROM duckdb_indexes() WHERE database_name = current_database()",
    "constraints": (
        "SELECT table_name, constraint_type, constraint_text FROM duckdb_constraints() "
        "WHERE database_name = current_database()"
    ),
    "macros": (
        "SELECT schema_name, function_name FROM duckdb_functions() "
        "WHERE database_name = current_database() AND function_type LIKE '%macro%'"
    ),
    "seed rows": "SELECT name, is_system FROM user_groups",
    "version": "SELECT version FROM schema_version",
}


def _catalog(conn: duckdb.DuckDBPyConnection) -> dict:
    return {name: sorted(map(tuple, conn.execute(sql).fetchall())) for name, sql in _CATALOG.items()}


@pytest.fixture
def built() -> dict:
    conn = duckdb.connect(":memory:")
    _ensure_schema(conn)
    try:
        return _catalog(conn)
    finally:
        conn.close()


@pytest.fixture(autouse=True)
def _needs_the_template():
    if harness._system_db_template() is None:
        pytest.skip("template could not be built in this environment")


def test_an_in_memory_copy_matches_a_built_schema(built):
    conn = migrated_system_db()
    try:
        assert _catalog(conn) == built
    finally:
        conn.close()


def test_a_file_copy_matches_a_built_schema(built, tmp_path):
    conn = migrated_system_db(tmp_path / "state" / "system.duckdb")
    try:
        assert _catalog(conn) == built
    finally:
        conn.close()


def test_an_existing_file_is_migrated_not_overwritten(tmp_path):
    path = tmp_path / "old.duckdb"
    conn = duckdb.connect(str(path))
    conn.execute("CREATE TABLE keep_me (x INTEGER)")
    conn.close()

    conn = migrated_system_db(path)
    try:
        assert conn.execute("SELECT count(*) FROM duckdb_tables() WHERE table_name = 'keep_me'").fetchone()[0] == 1
        assert conn.execute("SELECT count(*) FROM schema_version").fetchone()[0] >= 1
    finally:
        conn.close()


def test_a_disabled_template_builds_from_scratch(monkeypatch):
    import src.db

    calls = []
    real = src.db._ensure_schema
    monkeypatch.setattr(harness, "_TEMPLATE_ENABLED", False)
    monkeypatch.setattr(harness, "_system_db_template", lambda: pytest.fail("template used while disabled"))
    monkeypatch.setattr(src.db, "_ensure_schema", lambda conn: (calls.append(conn), real(conn)))

    conn = migrated_system_db()
    try:
        assert calls == [conn]
    finally:
        conn.close()


_SCHEMA_INSPECTION = re.compile(
    r"PRAGMA table_info|information_schema\.columns|duckdb_(columns|indexes|constraints|tables)\(\)"
)


def test_no_schema_test_takes_its_schema_from_the_template():
    """A function that inspects the schema must build it with ``_ensure_schema``, not copy the template."""
    tests_dir = Path(__file__).parent
    offenders = []
    for path in sorted(tests_dir.rglob("test_*.py")):
        if path.name == Path(__file__).name:
            continue
        text = path.read_text(encoding="utf-8", errors="replace")
        if "migrated_system_db(" not in text:
            continue
        for node in ast.walk(ast.parse(text)):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                body = ast.get_source_segment(text, node) or ""
                if "migrated_system_db(" in body and _SCHEMA_INSPECTION.search(body):
                    offenders.append(f"{path.relative_to(tests_dir)}::{node.name}")
    assert not offenders, f"these inspect the schema but copy it from the template: {offenders}"
