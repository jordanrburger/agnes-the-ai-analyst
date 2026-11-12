from __future__ import annotations

import sqlalchemy as sa

from tests.db_pg import _clone_db


def test_a_database_name_with_a_quote_is_created_and_dropped(_pg_engine_session):
    name = 'clone"quoted'
    _clone_db._create(_pg_engine_session, name, "empty")
    try:
        with _pg_engine_session.connect() as conn:
            found = conn.execute(sa.text("SELECT 1 FROM pg_database WHERE datname = :n"), {"n": name}).scalar()
        assert found == 1
    finally:
        _clone_db._ddl(_pg_engine_session, f"DROP DATABASE IF EXISTS {_clone_db.quote_ident(name)} WITH (FORCE)")
