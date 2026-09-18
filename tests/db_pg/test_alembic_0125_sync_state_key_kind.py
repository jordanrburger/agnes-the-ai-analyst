"""Alembic 0125 — `sync_state.key_kind`, the provenance backfill (#2606).

Only one of the two branches that write `sync_state.table_id` is provable
after the fact, and the migration must claim exactly that much:

- a key NO `table_registry.id` matches can only have come from the name
  fallback -> `'name'`, which is what makes an orphan already on a deployed
  instance stop resolving onto a live table;
- a key a registry id DOES match is the ambiguous case the issue is about
  (it is either that table's own row or an orphan named after its id), and is
  left `'unknown'` — the reader behaviour it already had, until its next sync
  rewrites it.

A migration that guessed on the second case would either delete a live
table's manifest entry or launder the status quo into a claim. It does
neither.
"""

from __future__ import annotations

from pathlib import Path

import sqlalchemy as sa

REPO_ROOT = Path(__file__).resolve().parents[2]

_PREV = "0124_issue_reports_external"
_THIS = "0125_sync_state_key_kind"


def _alembic_config(db_url: str):
    from alembic.config import Config

    cfg = Config(str(REPO_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(REPO_ROOT / "migrations"))
    cfg.attributes["sqlalchemy.url"] = db_url
    return cfg


def _seed(conn) -> None:
    conn.execute(
        sa.text("INSERT INTO table_registry (id, name, registered_at) VALUES (:id, :name, now())"),
        {"id": "sales", "name": "Sales"},
    )
    for tid in ("sales", "Sales", "ghost"):
        conn.execute(
            sa.text("INSERT INTO sync_state (table_id, rows, hash, status) VALUES (:t, 1, 'h', 'ok')"),
            {"t": tid},
        )


def _kinds(conn) -> dict:
    return {r[0]: r[1] for r in conn.execute(sa.text("SELECT table_id, key_kind FROM sync_state")).fetchall()}


def test_backfill_stamps_only_what_it_can_prove(pg_engine):
    from alembic import command

    cfg = _alembic_config(str(pg_engine.url))
    command.upgrade(cfg, _PREV)
    with pg_engine.begin() as conn:
        _seed(conn)

    command.upgrade(cfg, _THIS)

    with pg_engine.connect() as conn:
        kinds = _kinds(conn)

    # Matches a registry id -> ambiguous by construction, so no claim.
    assert kinds["sales"] == "unknown"
    # Matches no registry id -> can only be the name fallback. `Sales` is the
    # live table's own legacy name-keyed row; `ghost` is a true orphan. The
    # migration cannot and need not tell them apart — `'name'` is true of
    # both, and the readers resolve the difference.
    assert kinds["Sales"] == "name"
    assert kinds["ghost"] == "name"


def test_backfill_is_idempotent_and_reversible(pg_engine):
    from alembic import command

    cfg = _alembic_config(str(pg_engine.url))
    command.upgrade(cfg, _PREV)
    with pg_engine.begin() as conn:
        _seed(conn)

    command.upgrade(cfg, _THIS)
    command.downgrade(cfg, _PREV)

    with pg_engine.connect() as conn:
        cols = {c["name"] for c in sa.inspect(conn).get_columns("sync_state")}
    assert "key_kind" not in cols

    command.upgrade(cfg, _THIS)
    with pg_engine.connect() as conn:
        assert _kinds(conn)["ghost"] == "name"


def test_new_rows_default_to_unknown_not_null(pg_engine):
    """The column is NOT NULL with a server default, so a writer that has not
    been taught about it — or a raw INSERT — leaves the row unresolved rather
    than producing a NULL every reader would then have to special-case."""
    from alembic import command

    cfg = _alembic_config(str(pg_engine.url))
    command.upgrade(cfg, _THIS)
    with pg_engine.begin() as conn:
        conn.execute(sa.text("INSERT INTO sync_state (table_id, rows, hash, status) VALUES ('fresh', 1, 'h', 'ok')"))
    with pg_engine.connect() as conn:
        assert _kinds(conn)["fresh"] == "unknown"
