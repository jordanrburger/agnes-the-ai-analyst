"""``migrated_system_db``: a DuckDB connection already at the current system schema.

- Copies the per-process template (``tests/conftest.py::_system_db_template``) instead of
  running ``_ensure_schema``'s full ladder (~26 ms vs ~340 ms locally); tables, columns,
  indexes, constraints, macros and seed rows are identical.
- Falls back to ``_ensure_schema`` when the template is off (``AGNES_TEST_DB_TEMPLATE=0``) or
  missing, or when ``path`` already exists.
- For setup only: a test of the schema or the migrations must call ``_ensure_schema`` itself
  (``tests/test_system_db_helper.py`` rejects a file that inspects the schema and uses this).
"""

from __future__ import annotations

import shutil
from pathlib import Path

import duckdb


def migrated_system_db(path: str | Path = ":memory:") -> duckdb.DuckDBPyConnection:
    """Open ``path`` (in-memory by default) at the current system schema."""
    import tests.conftest as harness
    from src.db import _ensure_schema
    from src.duckdb_conn import _open_duckdb

    template = harness._system_db_template() if harness._TEMPLATE_ENABLED else None
    target = str(path)
    if template is None or (target != ":memory:" and Path(target).exists()):
        conn = _open_duckdb(target)
        _ensure_schema(conn)
        return conn
    if target != ":memory:":
        Path(target).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(template, target)
        return _open_duckdb(target)
    conn = _open_duckdb(target)
    conn.execute(f"ATTACH '{template}' AS agnes_template (READ_ONLY)")
    try:
        conn.execute("COPY FROM DATABASE agnes_template TO memory")
    finally:
        conn.execute("DETACH agnes_template")
    return conn
