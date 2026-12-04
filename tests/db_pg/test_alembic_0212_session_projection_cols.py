from __future__ import annotations

from pathlib import Path

import sqlalchemy as sa

REPO_ROOT = Path(__file__).resolve().parents[2]

_PREV = "0205_merge_stored_result_bases"
_THIS = "0212_session_projection_cols"


def _cfg(db_url: str):
    from alembic.config import Config

    cfg = Config(str(REPO_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(REPO_ROOT / "migrations"))
    cfg.attributes["sqlalchemy.url"] = db_url
    return cfg


def _column(engine, table: str, name: str):
    return next((c for c in sa.inspect(engine).get_columns(table) if c["name"] == name), None)


def _insert_summary(engine, session_file: str, username: str | None) -> None:
    with engine.begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO usage_session_summary (session_file, session_id, username, processor_version) "
                "VALUES (:sf, 's', :u, 1)"
            ),
            {"sf": session_file, "u": username},
        )


def test_upgrade_adds_the_columns_and_downgrade_restores_username_not_null(pg_engine):
    from alembic import command

    cfg = _cfg(str(pg_engine.url))
    command.upgrade(cfg, _PREV)
    assert _column(pg_engine, "usage_session_summary", "origin") is None

    command.upgrade(cfg, _THIS)
    assert _column(pg_engine, "usage_session_summary", "origin")["nullable"] is True
    assert _column(pg_engine, "usage_session_summary", "username")["nullable"] is True
    assert _column(pg_engine, "usage_turns", "agent")["nullable"] is True
    assert _column(pg_engine, "client_sessions", "projected_revision")["nullable"] is True

    _insert_summary(pg_engine, "telemetry/a.jsonl", None)
    _insert_summary(pg_engine, "u1/b.jsonl", "a@x")

    command.downgrade(cfg, _PREV)
    assert _column(pg_engine, "usage_session_summary", "username")["nullable"] is False
    assert _column(pg_engine, "usage_session_summary", "origin") is None
    assert _column(pg_engine, "usage_turns", "agent") is None
    assert _column(pg_engine, "client_sessions", "projected_revision") is None
    with pg_engine.connect() as conn:
        files = [r[0] for r in conn.execute(sa.text("SELECT session_file FROM usage_session_summary"))]
    assert files == ["u1/b.jsonl"]

    command.upgrade(cfg, "heads")


def test_a_cutover_from_a_source_without_the_columns_copies_and_verifies(pg_engine):
    import uuid

    from alembic import command

    from scripts.db_state_migrator import alembic_upgrade_head, copy_pg_to_pg, verify_pg_row_counts
    from src.sql_ident import quote_ident

    source_db = f"src_{uuid.uuid4().hex[:12]}"
    admin = pg_engine.execution_options(isolation_level="AUTOCOMMIT")
    with admin.connect() as conn:
        conn.execute(sa.text(f"CREATE DATABASE {quote_ident(source_db)}"))
    source_url = pg_engine.url.set(database=source_db)
    source = sa.create_engine(source_url)
    try:
        source_str = source_url.render_as_string(hide_password=False)
        command.upgrade(_cfg(source_str), _PREV)
        _insert_summary(source, "alice/s.jsonl", "alice")
        target_url = pg_engine.url.render_as_string(hide_password=False)
        alembic_upgrade_head(target_url)
        copy_pg_to_pg(source_str, target_url)
        with pg_engine.connect() as conn:
            assert conn.execute(sa.text("SELECT username, origin FROM usage_session_summary")).all() == [
                ("alice", None)
            ]
        diffs = verify_pg_row_counts(source_str, target_url)
        assert [d for d in diffs if d["table"] == "usage_session_summary"] == []
    finally:
        source.dispose()
        with admin.connect() as conn:
            conn.execute(sa.text(f"DROP DATABASE IF EXISTS {quote_ident(source_db)} WITH (FORCE)"))
