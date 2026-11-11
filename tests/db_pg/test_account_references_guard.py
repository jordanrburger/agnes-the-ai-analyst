from __future__ import annotations

import sqlalchemy as sa

from src.accounts.catalog import candidate_user_columns, fk_user_id_columns
from src.accounts.references import HANDLERS, NOT_A_USER_REFERENCE, REFS

_HANDLERS_REGISTERED_BY_TASK_6 = {"artifact_authorship"}


def test_every_user_reference_column_is_classified(pg_engine_at_head):
    with pg_engine_at_head.connect() as conn:
        fks = set(fk_user_id_columns(conn))
        candidates = candidate_user_columns(conn)
    classified = {(ref.table, ref.column) for ref in REFS}
    classified |= {(ref.table, ref.principal_type_column) for ref in REFS if ref.kind == "principal"}
    missing = sorted(f"{table}.{column}" for table, column in candidates if (table, column) not in fks | classified)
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
        if (
            ref.kind in ("user_id", "email", "principal")
            and ref.reason != NOT_A_USER_REFERENCE
            and columns.get(key) not in ("character varying", "text")
        ):
            problems.append(f"{ref.table}.{ref.column}: a plain reference needs a varchar/text column")
        if ref.kind == "handler" and ref.handler not in HANDLERS and ref.handler not in _HANDLERS_REGISTERED_BY_TASK_6:
            problems.append(f"{ref.table}.{ref.column}: handler {ref.handler!r} is not in HANDLERS")
    assert not problems, "\n".join(problems)
