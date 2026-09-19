"""Alembic 0129 — `sync_state.key_kind`, the provenance backfill (#2606).

Neither branch is provable after the fact, so the migration stamps `'name'`
only where the label cannot attach the row to anything: a key matching
NEITHER a `table_registry.id` NOR a `table_registry.name`. Such a row is an
orphan under either reading, which is exactly what the manifest's and the
mirror's omit-an-orphan policy keys on.

Everything else stays `'unknown'` and keeps the resolution it has today:

- a key matching a registry ID is the ambiguous case the issue is about;
- a key matching a registry NAME is not provably name-keyed either — a table
  registered with `id != name` writes an ID-keyed row, and `unregister_table`
  used to clear `sync_state` by name alone, so that row outlived its
  registration. Stamping it `'name'` would hand it to whichever live table is
  now NAMED that string (Devin Review on #2633).
"""

from __future__ import annotations

from pathlib import Path

import sqlalchemy as sa

REPO_ROOT = Path(__file__).resolve().parents[2]

_PREV = "0128_issue_comment_queue_index"
_THIS = "0129_sync_state_key_kind"


def _alembic_config(db_url: str):
    from alembic.config import Config

    cfg = Config(str(REPO_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(REPO_ROOT / "migrations"))
    cfg.attributes["sqlalchemy.url"] = db_url
    return cfg


def _seed(conn) -> None:
    for rid, name in (("sales", "Sales"), ("sales_v2", "old_sales")):
        conn.execute(
            sa.text("INSERT INTO table_registry (id, name, registered_at) VALUES (:id, :name, now())"),
            {"id": rid, "name": name},
        )
    # `sales`      matches a registry id   -> ambiguous.
    # `Sales`      matches a registry name -> could be `sales`'s legacy
    #                                         name-keyed row, or the id-keyed
    #                                         row of a since-removed table.
    # `old_sales`  matches a registry name -> the Devin counterexample: the
    #                                         id-keyed leftover of a removed
    #                                         `id='old_sales'` table, which
    #                                         `sales_v2` is now NAMED.
    # `ghost`      matches nothing         -> an orphan either way.
    for tid in ("sales", "Sales", "old_sales", "ghost"):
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
    # Matches a registry NAME -> also unprovable, and stamping it would be
    # actively harmful for `old_sales`, whose label would attach a removed
    # table's leftover row to the live `sales_v2`. Both stay unknown, which
    # is the resolution they already have.
    assert kinds["Sales"] == "unknown"
    assert kinds["old_sales"] == "unknown"
    # Matches nothing -> an orphan under either reading. Safe to label, and
    # labelling it is what makes the manifest and the mirror drop it.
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
