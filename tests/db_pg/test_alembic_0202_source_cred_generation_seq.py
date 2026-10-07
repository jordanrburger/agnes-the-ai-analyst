from __future__ import annotations

from pathlib import Path

import sqlalchemy as sa

REPO_ROOT = Path(__file__).resolve().parents[2]

_PREV = "0201_bigquery_enforcement_epoch"
_THIS = "0202_source_cred_generation_seq"


def _cfg(db_url: str):
    from alembic.config import Config

    cfg = Config(str(REPO_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(REPO_ROOT / "migrations"))
    cfg.attributes["sqlalchemy.url"] = db_url
    return cfg


def _insert(conn, user_id: str) -> None:
    conn.execute(
        sa.text(
            "INSERT INTO source_user_credentials (connection_key, user_id, access_token_enc, subject, display_key) "
            "VALUES ('bigquery', :u, 'x', 's', 'd')"
        ),
        {"u": user_id},
    )


def _generations(conn) -> dict[str, int]:
    rows = conn.execute(sa.text("SELECT user_id, generation FROM source_user_credentials")).all()
    return {r[0]: r[1] for r in rows}


def test_revision_id_fits_alembic_version():
    assert len(_THIS) <= 32


def test_existing_rows_get_distinct_generations_and_a_reinsert_never_repeats_one(pg_engine):
    from alembic import command

    cfg = _cfg(str(pg_engine.url))
    command.upgrade(cfg, _PREV)
    with pg_engine.begin() as conn:
        for uid in ("u1", "u2"):
            conn.execute(sa.text("INSERT INTO users (id, email, name) VALUES (:u, :u, :u)"), {"u": uid})
            _insert(conn, uid)
        assert set(_generations(conn).values()) == {1}

    command.upgrade(cfg, _THIS)
    with pg_engine.begin() as conn:
        migrated = _generations(conn)
        assert len(set(migrated.values())) == 2
        conn.execute(sa.text("DELETE FROM source_user_credentials WHERE user_id = 'u1'"))
        _insert(conn, "u1")
        reinserted = _generations(conn)["u1"]
    assert reinserted not in {1, *migrated.values()}

    command.downgrade(cfg, _PREV)
    with pg_engine.begin() as conn:
        conn.execute(sa.text("DELETE FROM source_user_credentials"))
        _insert(conn, "u1")
        assert _generations(conn)["u1"] == 1
