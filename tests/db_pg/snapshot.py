"""Deterministic schema snapshot for round-trip and drift tests.

We don't shell out to ``pg_dump`` — it isn't always present in the test
runner, and its output format varies between PG minor versions. Instead,
read ``information_schema`` via SQLAlchemy and emit a sorted, hashable
dict that two snapshots can compare with ``==``.

Coverage:
  - tables (name + ordered columns: name, type, nullable, default)
  - primary keys
  - foreign keys (table → constrained columns → referred table/columns)
  - unique constraints
  - indexes (name + columns + unique flag)
  - check constraints (name + sqltext)

Intentionally NOT covered (yet):
  - sequences (Alembic manages them via the column DEFAULT; comparing
    sequence names per-revision adds noise without catching real drift)
  - functions / triggers (Agnes doesn't use them today)
"""

from __future__ import annotations

from typing import Any, Dict, List

import sqlalchemy as sa
from sqlalchemy.engine import Engine


def _assemble(columns, pk, fks_raw, uniques_raw, indexes_raw, checks_raw) -> Dict[str, Any]:
    """Shape reflected rows into the comparable per-table dict.

    Pure: takes what ``Inspector.get_*`` (per table) or ``get_multi_*`` (one
    query per kind for the whole schema) returned, so the two reflection
    paths cannot disagree on what a snapshot contains.
    """
    cols = [
        {
            "name": c["name"],
            "type": str(c["type"]),
            "nullable": c["nullable"],
            "default": str(c.get("default")) if c.get("default") is not None else None,
        }
        for c in columns
    ]
    cols.sort(key=lambda c: c["name"])

    pk = pk or {}
    pk_columns = sorted(pk.get("constrained_columns") or [])

    fks: List[Dict[str, Any]] = []
    for fk in fks_raw or []:
        fks.append(
            {
                "constrained_columns": sorted(fk.get("constrained_columns") or []),
                "referred_table": fk.get("referred_table"),
                "referred_columns": sorted(fk.get("referred_columns") or []),
            }
        )
    fks.sort(key=lambda f: (f["referred_table"], tuple(f["constrained_columns"])))

    uniques: List[Dict[str, Any]] = []
    for u in uniques_raw or []:
        uniques.append({"columns": sorted(u.get("column_names") or [])})
    uniques.sort(key=lambda u: tuple(u["columns"]))

    indexes: List[Dict[str, Any]] = []
    for idx in indexes_raw or []:
        # A functional/expression index (e.g. a COALESCE(...) element) has
        # ``None`` at that position in ``column_names``; the PG dialect
        # aligns a parallel ``expressions`` list with the raw SQL text for
        # every element (plain columns included), so fall back to it
        # per-position instead of sorting a list that mixes str and None.
        raw_cols = idx.get("column_names") or []
        exprs = idx.get("expressions") or raw_cols
        names = [c if c is not None else e for c, e in zip(raw_cols, exprs)]
        indexes.append(
            {
                "columns": sorted(names),
                "unique": bool(idx.get("unique")),
            }
        )
    indexes.sort(key=lambda i: (tuple(i["columns"]), i["unique"]))

    checks: List[Dict[str, Any]] = []
    for ck in checks_raw or []:
        checks.append({"sqltext": ck.get("sqltext")})
    checks.sort(key=lambda c: c.get("sqltext") or "")

    return {
        "columns": cols,
        "primary_key": pk_columns,
        "foreign_keys": fks,
        "unique_constraints": uniques,
        "indexes": indexes,
        "check_constraints": checks,
    }


def _table_snapshot(inspector, table: str) -> Dict[str, Any]:
    """One table, reflected with per-table ``get_*`` calls (reference path)."""
    return _assemble(
        inspector.get_columns(table, schema="public"),
        inspector.get_pk_constraint(table, schema="public"),
        inspector.get_foreign_keys(table, schema="public"),
        inspector.get_unique_constraints(table, schema="public"),
        inspector.get_indexes(table, schema="public"),
        inspector.get_check_constraints(table, schema="public"),
    )


def snapshot_schema(engine: Engine, exclude: tuple[str, ...] = ("alembic_version",)) -> Dict[str, Any]:
    """Return a deterministic, comparable snapshot of the PG ``public``
    schema. Excludes ``alembic_version`` by default because the row in
    that table varies by revision-of-the-moment, which is exactly what
    we're trying to vary.

    Reflection is bulk (``get_multi_*``: one catalog query per kind for the
    whole schema, not six per table) because the pairwise round-trip takes
    hundreds of snapshots of a schema with hundreds of tables. The result is
    identical to mapping ``_table_snapshot`` over the tables
    (``test_snapshot_schema.py`` asserts it).
    """
    inspector = sa.inspect(engine)
    tables = sorted(t for t in inspector.get_table_names(schema="public") if t not in exclude)
    columns = inspector.get_multi_columns(schema="public")
    pks = inspector.get_multi_pk_constraint(schema="public")
    fks = inspector.get_multi_foreign_keys(schema="public")
    uniques = inspector.get_multi_unique_constraints(schema="public")
    indexes = inspector.get_multi_indexes(schema="public")
    checks = inspector.get_multi_check_constraints(schema="public")
    out: Dict[str, Any] = {}
    for t in tables:
        key = ("public", t)
        out[t] = _assemble(
            columns.get(key, []),
            pks.get(key),
            fks.get(key, []),
            uniques.get(key, []),
            indexes.get(key, []),
            checks.get(key, []),
        )
    return out
