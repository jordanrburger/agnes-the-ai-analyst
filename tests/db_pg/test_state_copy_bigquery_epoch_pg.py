from __future__ import annotations

import uuid
from pathlib import Path

import pytest
import sqlalchemy as sa

REPO_ROOT = Path(__file__).resolve().parents[2]
PRE_EPOCH_REVISION = "0205_cs_example_imports"


def _alembic_config(db_url: str):
    from alembic.config import Config

    cfg = Config(str(REPO_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(REPO_ROOT / "migrations"))
    cfg.attributes["sqlalchemy.url"] = db_url
    return cfg


@pytest.fixture
def source_db(pg_engine):
    name = f"src_{uuid.uuid4().hex[:12]}"
    admin = pg_engine.execution_options(isolation_level="AUTOCOMMIT")
    with admin.connect() as conn:
        conn.execute(sa.text(f'CREATE DATABASE "{name}"'))
    url = pg_engine.url.set(database=name)
    engine = sa.create_engine(url)
    try:
        yield engine, url.render_as_string(hide_password=False)
    finally:
        engine.dispose()
        with admin.connect() as conn:
            conn.execute(sa.text(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))


def _epoch_row(engine) -> tuple[str, int]:
    with engine.connect() as conn:
        token, epoch = conn.execute(sa.text("SELECT token, epoch FROM bigquery_enforcement_epoch WHERE id = 1")).one()
    return str(token), int(epoch)


def _insert_bigquery_row(engine) -> None:
    with engine.begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO table_registry (id, name, source_type, query_mode) "
                "VALUES ('orders', 'orders', 'bigquery', 'remote')"
            )
        )


def test_cutover_with_bigquery_rows_rotates_the_target_epoch(pg_engine, source_db):
    from scripts.db_state_migrator import (
        alembic_upgrade_head,
        copy_pg_to_pg,
        verify_pg_row_counts,
    )

    source, source_url = source_db
    target_url = pg_engine.url.render_as_string(hide_password=False)
    alembic_upgrade_head(source_url)
    _insert_bigquery_row(source)
    source_token, source_epoch = _epoch_row(source)
    assert source_epoch >= 1

    alembic_upgrade_head(target_url)
    target_token_before, target_epoch_before = _epoch_row(pg_engine)

    copy_pg_to_pg(source_url, target_url)

    token_after, epoch_after = _epoch_row(pg_engine)
    assert token_after not in {source_token, target_token_before}
    assert epoch_after > target_epoch_before
    with pg_engine.connect() as conn:
        copied = conn.execute(sa.text("SELECT source_type FROM table_registry WHERE id = 'orders'")).scalar()
    assert copied == "bigquery"
    drift = [d for d in verify_pg_row_counts(source_url, target_url) if d["table"] == "bigquery_enforcement_epoch"]
    assert drift == []


def test_cutover_from_a_source_without_the_epoch_table_rotates_the_target_epoch(pg_engine, source_db):
    from alembic import command

    from scripts.db_state_migrator import alembic_upgrade_head, copy_pg_to_pg

    source, source_url = source_db
    command.upgrade(_alembic_config(source_url), PRE_EPOCH_REVISION)
    _insert_bigquery_row(source)
    with source.connect() as conn:
        assert not sa.inspect(conn).has_table("bigquery_enforcement_epoch")

    target_url = pg_engine.url.render_as_string(hide_password=False)
    alembic_upgrade_head(target_url)
    target_token_before, target_epoch_before = _epoch_row(pg_engine)

    copy_pg_to_pg(source_url, target_url)

    token_after, epoch_after = _epoch_row(pg_engine)
    assert token_after != target_token_before
    assert epoch_after > target_epoch_before


def test_rotation_recreates_a_missing_epoch_row(pg_engine):
    from scripts.db_state_migrator import (
        alembic_upgrade_head,
        rotate_bigquery_enforcement_epoch,
    )

    alembic_upgrade_head(pg_engine.url.render_as_string(hide_password=False))
    with pg_engine.begin() as conn:
        conn.execute(sa.text("DELETE FROM bigquery_enforcement_epoch"))

    rotate_bigquery_enforcement_epoch(pg_engine)

    token, epoch = _epoch_row(pg_engine)
    assert token
    assert epoch == 1
