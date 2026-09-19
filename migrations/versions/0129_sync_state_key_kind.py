"""sync_state.key_kind — provenance for the row's ``table_id``

``sync_state.table_id`` holds EITHER a ``table_registry.id`` OR a bare table
name, decided at write time by ``src/sync_state_key.py``: the registry id
when the name resolved to a registered row, otherwise the name unchanged.
The row recorded nothing about which of the two it was, and the two meanings
collide when one table's NAME equals a different table's ID:

- a stale ``_meta`` row named ``sales`` on a disconnected source writes
  ``sync_state.table_id='sales'`` through the name fallback;
- a live, never-synced registry row has ``id='sales'``, ``name='Sales
  Report'``.

Every reader resolved ids before names, so the orphan's row was served under
the live table's identity — the manifest advertising ``Sales Report`` with
the orphan's hash and a parquet stem that does not exist (#2606). No cleanup
or reader could fix that from the row alone: deleting it costs a live table
its manifest entry until its next sync, keeping it mis-advertises.

``key_kind`` is the missing provenance: ``'id'`` or ``'name'``, written by
the resolver that took the branch. ``'unknown'`` is the legacy value for a
row that predates this column.

PG-ONLY (A3 PG-first ratchet — ``CLAUDE.md`` -> "Dual-backend discipline",
``docs/migrations.md`` -> "Extending an EXISTING (frozen pre-A3) pair"):
Alembic-only, with no matching ``_vN_to_v(N+1)`` step in ``src/db.py``,
although ``sync_state`` is an existing DuckDB<->PG pair. The DuckDB sibling
does not gain the column and keeps the legacy id-first/name-second
resolution; its rows read back without the key, which every reader treats as
``'unknown'``.

Backfill
--------

The backfill stamps ``'name'`` on exactly the rows where it changes nothing
it could get wrong: those matching NEITHER a ``table_registry.id`` NOR a
``table_registry.name``. Such a row resolves to no live table under either
reading, so calling it name-keyed cannot hand it to one — it only marks it
as the orphan it already is, which is what the manifest's and the
distribution mirror's omit-an-orphan policy keys on.

Every other row is left ``'unknown'``, which reads back as the pre-existing
id-first/name-second resolution, and its next sync rewrites the provenance
authoritatively. Two distinct histories make that necessary, and neither is
distinguishable from the row:

- a key matching a registry ID is the ambiguous case the issue describes (a
  live table's own row, or an orphan named after that table's id);
- a key matching a registry NAME is not provably name-keyed either. A table
  registered with ``id != name`` writes an ID-keyed row, and
  ``unregister_table`` used to clear ``sync_state`` by NAME only, so the
  id-keyed row outlived the registration. Stamping such a key ``'name'``
  would hand that stale row to whichever live table is now NAMED it — a
  mis-attribution this migration would have created rather than found (Devin
  Review on #2633). ``unregister_table`` now clears by both id and name, so
  the orphan stops being produced; the ones already on disk stay
  ``'unknown'`` and keep the behaviour they have today.

Revision ID: 0129_sync_state_key_kind
Revises: 0128_issue_comment_queue_index
Create Date: 2026-09-18
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0129_sync_state_key_kind"
down_revision: str | None = "0128_issue_comment_queue_index"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    bind = op.get_bind()
    insp = sa.inspect(bind)
    if "sync_state" not in set(insp.get_table_names()):
        return
    if "key_kind" in {c["name"] for c in insp.get_columns("sync_state")}:
        return
    op.add_column(
        "sync_state",
        sa.Column("key_kind", sa.String(), nullable=False, server_default=sa.text("'unknown'")),
    )
    # See "Backfill" above: 'name' only where the key resolves to no live
    # table under EITHER reading, so the stamp cannot attach the row to one.
    op.execute(
        """
        UPDATE sync_state
           SET key_kind = 'name'
         WHERE NOT EXISTS (
                   SELECT 1 FROM table_registry r
                    WHERE r.id = sync_state.table_id
                       OR r.name = sync_state.table_id
               )
        """
    )


def downgrade() -> None:
    bind = op.get_bind()
    insp = sa.inspect(bind)
    if "sync_state" not in set(insp.get_table_names()):
        return
    if "key_kind" not in {c["name"] for c in insp.get_columns("sync_state")}:
        return
    op.drop_column("sync_state", "key_kind")
