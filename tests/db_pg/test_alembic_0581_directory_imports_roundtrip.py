from __future__ import annotations

from pathlib import Path

import sqlalchemy as sa

REPO_ROOT = Path(__file__).resolve().parents[2]

_PREV = "0606_directory_source_rows"
_THIS = "0607_directory_imports"

_INSERT = (
    "INSERT INTO directory_imports (id, source, mode, status, base_version, content_sha256, summary, changes, guards, "
    "before_rows, incoming_rows, channel, applied_by, applied_at, idempotency_key, reverts) VALUES "
    "(:id, 'hr', 'replace', :status, 1, 'abc', CAST(:summary AS jsonb), CAST('[{\"email\": \"a@x.com\"}]' AS jsonb), "
    "CAST('[]' AS jsonb), :before, :incoming, 'cli', 'adm1', now(), :key, :reverts)"
)


def _cfg(db_url: str):
    from alembic.config import Config

    cfg = Config(str(REPO_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(REPO_ROOT / "migrations"))
    cfg.attributes["sqlalchemy.url"] = db_url
    return cfg


def _dump(engine):
    with engine.connect() as conn:
        return conn.execute(
            sa.text(
                "SELECT id, status, summary, changes, before_rows, incoming_rows, applied_by, idempotency_key, reverts "
                "FROM directory_imports ORDER BY id"
            )
        ).all()


def test_the_import_history_and_its_undo_data_survive_a_downgrade_and_upgrade(pg_engine):
    from alembic import command

    cfg = _cfg(str(pg_engine.url))
    command.upgrade(cfg, _THIS)
    with pg_engine.begin() as conn:
        conn.execute(
            sa.text(_INSERT),
            {
                "id": "i1",
                "status": "applied",
                "summary": '{"added": 2}',
                "before": b"\x00\x01before",
                "incoming": None,
                "key": "k1",
                "reverts": None,
            },
        )
        conn.execute(
            sa.text(_INSERT),
            {
                "id": "i2",
                "status": "planned",
                "summary": "{}",
                "before": None,
                "incoming": b"incoming\xff",
                "key": None,
                "reverts": "i1",
            },
        )
    before = _dump(pg_engine)

    command.downgrade(cfg, _PREV)
    with pg_engine.connect() as conn:
        assert conn.execute(sa.text("SELECT to_regclass('directory_imports')")).scalar() is None
    command.upgrade(cfg, _THIS)

    assert _dump(pg_engine) == before
    with pg_engine.connect() as conn:
        assert conn.execute(sa.text("SELECT to_regclass('directory_downgrade_stash')")).scalar() is None
