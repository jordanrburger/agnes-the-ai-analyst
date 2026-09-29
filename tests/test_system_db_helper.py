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


@pytest.fixture
def _needs_the_template():
    if harness._system_db_template() is None:
        pytest.skip("template could not be built in this environment")


def test_an_in_memory_copy_matches_a_built_schema(built, _needs_the_template):
    conn = migrated_system_db()
    try:
        assert _catalog(conn) == built
    finally:
        conn.close()


def test_a_file_copy_matches_a_built_schema(built, tmp_path, _needs_the_template):
    conn = migrated_system_db(tmp_path / "state" / "system.duckdb")
    try:
        assert _catalog(conn) == built
    finally:
        conn.close()


def test_an_existing_file_is_migrated_not_overwritten(tmp_path, _needs_the_template):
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


def _functions(tree: ast.AST):
    return [n for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))]


def _is_fixture(node) -> bool:
    return any("fixture" in ast.unparse(d) for d in node.decorator_list)


def test_no_schema_test_takes_its_schema_from_the_template():
    """A function that inspects the schema must build it with ``_ensure_schema``, not copy the template.

    - Flags a function that calls ``migrated_system_db()`` and inspects the schema itself.
    - Flags a test that inspects the schema of a fixture (same file or a conftest) that calls it.
    """
    tests_dir = Path(__file__).parent
    sources = {path: path.read_text(encoding="utf-8", errors="replace") for path in sorted(tests_dir.rglob("*.py"))}
    trees = {
        path: ast.parse(text)
        for path, text in sources.items()
        if "migrated_system_db(" in text or path.name == "conftest.py"
    }

    def helper_fixtures(path: Path) -> set[str]:
        names = set()
        for scope in [p for p in trees if p.name == "conftest.py" and p.parent in (path.parent, *path.parents)] + [
            path
        ]:
            if scope not in trees:
                continue
            for node in _functions(trees[scope]):
                if _is_fixture(node) and "migrated_system_db(" in (ast.get_source_segment(sources[scope], node) or ""):
                    names.add(node.name)
        return names

    offenders = []
    for path, text in sources.items():
        if not path.name.startswith("test_") or path.name == Path(__file__).name or not _SCHEMA_INSPECTION.search(text):
            continue
        tree = trees.get(path) or ast.parse(text)
        fixtures = helper_fixtures(path)
        for node in _functions(tree):
            body = ast.get_source_segment(text, node) or ""
            if not _SCHEMA_INSPECTION.search(body):
                continue
            takes = {a.arg for a in node.args.args} & fixtures
            if "migrated_system_db(" in body or takes:
                offenders.append(
                    f"{path.relative_to(tests_dir)}::{node.name}" + (f" (via {sorted(takes)})" if takes else "")
                )
    assert not offenders, f"these inspect the schema but copy it from the template: {offenders}"
