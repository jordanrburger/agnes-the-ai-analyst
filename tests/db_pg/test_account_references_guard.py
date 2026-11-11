from __future__ import annotations

import sqlalchemy as sa

from src.accounts.catalog import _BASE_TABLE_COLUMNS, candidate_user_columns, fk_user_id_columns
from src.accounts.references import HANDLERS, REFS


def test_every_user_reference_column_is_classified(pg_engine_at_head):
    with pg_engine_at_head.connect() as conn:
        fks = set(fk_user_id_columns(conn))
        candidates = candidate_user_columns(conn)
    classified = {(ref.table, ref.column) for ref in REFS}
    classified |= {(ref.table, ref.principal_type_column) for ref in REFS if ref.kind == "principal"}
    known = fks | classified
    missing = sorted(f"{table}.{column}" for table, column in candidates if (table, column) not in known)
    assert not missing, (
        f"{len(missing)} column(s) may reference an account; classify it in "
        "src/accounts/references.py (move/keep with a reason):\n" + "\n".join(missing)
    )


def test_every_registry_entry_names_a_real_column(pg_engine_at_head):
    with pg_engine_at_head.connect() as conn:
        columns = {
            (row.table_name, row.column_name): row.data_type
            for row in conn.execute(
                sa.text(
                    "SELECT table_name, column_name, data_type FROM information_schema.columns "
                    "WHERE table_schema = 'public'"
                )
            )
        }
    problems = []
    seen = set()
    for ref in REFS:
        key = (ref.table, ref.column)
        if key in seen:
            problems.append(f"{ref.table}.{ref.column}: listed twice")
        seen.add(key)
        if key not in columns:
            problems.append(f"{ref.table}.{ref.column}: no such column")
        if ref.policy == "keep" and not ref.reason:
            problems.append(f"{ref.table}.{ref.column}: keep without a reason")
        if ref.kind == "principal" and (
            (ref.table, ref.principal_type_column) not in columns or not ref.principal_user_value
        ):
            problems.append(f"{ref.table}.{ref.column}: principal ref needs a real type column and user value")
        if ref.countable and columns.get(key) not in ("character varying", "text"):
            problems.append(f"{ref.table}.{ref.column}: a counted reference needs a varchar/text column")
        if ref.kind == "handler" and ref.handler not in HANDLERS:
            problems.append(f"{ref.table}.{ref.column}: handler {ref.handler!r} is not in HANDLERS")
    assert not problems, "\n".join(problems)


def _pair_ids(column: str) -> tuple[str, ...]:
    if column in ("kind", "type"):
        return ("value",)
    for suffix in ("_kind", "_type"):
        if column.endswith(suffix):
            prefix = column[: -len(suffix)]
            return (f"{prefix}_id", f"{prefix}_ref", f"{prefix}_value")
    return ()


def test_every_polymorphic_pair_is_classified(pg_engine_at_head):
    with pg_engine_at_head.connect() as conn:
        columns: dict[str, set[str]] = {}
        for table, column, _data_type in conn.execute(_BASE_TABLE_COLUMNS):
            columns.setdefault(table, set()).add(column)
    classified = {(ref.table, ref.column) for ref in REFS}
    missing = sorted(
        {
            f"{table}.{id_column} (next to {column})"
            for table, names in columns.items()
            for column in names
            for id_column in _pair_ids(column)
            if id_column in names and (table, id_column) not in classified
        }
    )
    assert not missing, (
        f"{len(missing)} polymorphic id column(s) may name an account through their kind column; classify each in "
        "src/accounts/references.py (a principal ref for a user kind, or not a user reference):\n" + "\n".join(missing)
    )
