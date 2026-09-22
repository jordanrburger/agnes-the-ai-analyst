"""artifacts wave 2 — honest snapshot freshness and a race-proof read window.

Two fixes on the ``0123_artifacts_live_data`` tables:

- ``artifact_data_snapshots.last_attempt_at`` — when a refresh last TRIED
  this query. ``refreshed_at`` now means the last SUCCESSFUL refresh only:
  a failed query keeps its previous ``refreshed_at`` (and its previous
  object), so "data as of …" never claims fresh data it does not have.
  ``refreshed_at`` becomes nullable because a query whose very first run
  failed has no successful refresh at all.
- ``artifact_reads.window_bucket`` plus the unique index
  ``ux_artifact_reads_window`` — the fixed window slot a read falls in. The
  repository's sliding ``NOT EXISTS`` check alone let two concurrent serves
  both insert; the unique index makes a same-slot duplicate impossible and
  ``ON CONFLICT DO NOTHING`` turns it back into the ordinary ``False``
  answer. Rows written before this revision keep a NULL bucket, which the
  index treats as distinct, so no backfill is needed.

PG-ONLY (A3 PG-first ratchet): Alembic is the only schema step, no
``_vN_to_v(N+1)`` in ``src/db.py``.

Revision ID: 0124_artifacts_snapshot_attempts
Revises: 0123_artifacts_live_data
Create Date: 2026-09-22
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0124_artifacts_snapshot_attempts"
down_revision: str | None = "0123_artifacts_live_data"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_READS_INDEX = "ux_artifact_reads_window"


def upgrade() -> None:
    bind = op.get_bind()
    insp = sa.inspect(bind)
    tables = set(insp.get_table_names())

    if "artifact_data_snapshots" in tables:
        cols = {c["name"] for c in insp.get_columns("artifact_data_snapshots")}
        if "last_attempt_at" not in cols:
            op.add_column(
                "artifact_data_snapshots",
                sa.Column("last_attempt_at", sa.DateTime(timezone=True), nullable=True),
            )
        op.alter_column("artifact_data_snapshots", "refreshed_at", nullable=True)

    if "artifact_reads" in tables:
        cols = {c["name"] for c in insp.get_columns("artifact_reads")}
        if "window_bucket" not in cols:
            op.add_column("artifact_reads", sa.Column("window_bucket", sa.DateTime(timezone=True), nullable=True))
        existing = {ix["name"] for ix in insp.get_indexes("artifact_reads")}
        if _READS_INDEX not in existing:
            op.execute(
                f"CREATE UNIQUE INDEX {_READS_INDEX} ON artifact_reads "
                "(publication_id, COALESCE(user_id, ''), COALESCE(guest_id, ''), anonymous, window_bucket)"
            )


def downgrade() -> None:
    bind = op.get_bind()
    insp = sa.inspect(bind)
    tables = set(insp.get_table_names())

    if "artifact_reads" in tables:
        existing = {ix["name"] for ix in insp.get_indexes("artifact_reads")}
        if _READS_INDEX in existing:
            op.drop_index(_READS_INDEX, table_name="artifact_reads")
        if "window_bucket" in {c["name"] for c in insp.get_columns("artifact_reads")}:
            op.drop_column("artifact_reads", "window_bucket")

    if "artifact_data_snapshots" in tables:
        op.execute("UPDATE artifact_data_snapshots SET refreshed_at = COALESCE(refreshed_at, last_attempt_at, now())")
        op.alter_column("artifact_data_snapshots", "refreshed_at", nullable=False)
        if "last_attempt_at" in {c["name"] for c in insp.get_columns("artifact_data_snapshots")}:
            op.drop_column("artifact_data_snapshots", "last_attempt_at")
