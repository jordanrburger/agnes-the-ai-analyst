from __future__ import annotations

import uuid
from pathlib import Path

import sqlalchemy as sa

REPO_ROOT = Path(__file__).resolve().parents[2]
SOURCE_REVISION = "0206_grant_requirement_default"


def _alembic_config(db_url: str):
    from alembic.config import Config

    cfg = Config(str(REPO_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(REPO_ROOT / "migrations"))
    cfg.attributes["sqlalchemy.url"] = db_url
    return cfg


def test_a_source_without_payload_filter_copies_and_verifies(pg_engine):
    from alembic import command

    from scripts.db_state_migrator import alembic_upgrade_head, copy_pg_to_pg, verify_pg_row_counts

    source_db = f"src_{uuid.uuid4().hex[:12]}"
    admin = pg_engine.execution_options(isolation_level="AUTOCOMMIT")
    with admin.connect() as conn:
        conn.execute(sa.text(f'CREATE DATABASE "{source_db}"'))
    source_url = pg_engine.url.set(database=source_db)
    source = sa.create_engine(source_url)
    try:
        source_str = source_url.render_as_string(hide_password=False)
        command.upgrade(_alembic_config(source_str), SOURCE_REVISION)
        with source.connect() as conn:
            source_cols = {c["name"] for c in sa.inspect(conn).get_columns("agent_triggers")}
        assert "payload_filter" not in source_cols

        target_url = pg_engine.url.render_as_string(hide_password=False)
        alembic_upgrade_head(target_url)
        copy_pg_to_pg(source_str, target_url)
        diffs = verify_pg_row_counts(source_str, target_url)

        assert [d for d in diffs if d["table"] == "agent_triggers"] == []
    finally:
        source.dispose()
        with admin.connect() as conn:
            conn.execute(sa.text(f'DROP DATABASE IF EXISTS "{source_db}" WITH (FORCE)'))
