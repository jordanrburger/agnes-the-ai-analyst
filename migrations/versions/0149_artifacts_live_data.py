"""artifacts wave 2 — live data, readership, change webhooks, guest proposals.

Spec ``docs/superpowers/specs/2026-09-22-artifacts-wave2-design.md`` §5,
plan ``docs/superpowers/plans/2026-09-22-artifacts-wave2.md`` Task 1.

Extends the wave-1 tables (``0148_artifacts``) and adds three:
``artifact_data_snapshots`` (one stored result per artifact query),
``artifact_reads`` (opt-in readership) and ``artifact_webhooks`` (per-artifact
change notifications).

PG-ONLY (A3 PG-first ratchet — ``CLAUDE.md`` -> "Dual-backend discipline"):
Alembic is the only schema step, there is no matching ``_vN_to_v(N+1)`` in
``src/db.py``, and the three new repositories have no DuckDB sibling.

Two notes worth keeping next to the DDL:

- ``artifacts.share_generation`` is the fencing counter for data tokens.
  Every act that should cut live-data access — link rotation, trashing, a
  sharing change — bumps it, and a token minted under an older generation is
  refused, which is what makes revocation immediate rather than "within the
  token's 15 minutes".
- ``artifacts.data_generation`` moves only when what PRODUCES the live data
  changes — the data mode, the backing account, ``remote_allowed`` — and
  ``artifact_data_snapshots.data_generation`` records the value a stored
  result was produced under. A snapshot is served only while the two are
  equal (and ``refreshed_by`` is the current backing account). Without it,
  changing the backing account and then widening the sharing handed the
  wider audience the previous account's rows. It is deliberately NOT
  ``share_generation``: sharing, link rotation and trash/restore change who
  may READ, which the audience rule checks at serve time, and must not blank
  a dashboard.
- ``artifact_reads`` has NO unique constraint expressing "one row per reader
  per 15 minutes". The window slides, so no fixed key can state it; the
  repository's ``record`` enforces it with a guarded INSERT and returns
  ``False`` for a duplicate, because "already counted" must be an ordinary
  answer on a document-serving path and never an integrity error to catch.

Revision ID: 0149_artifacts_live_data
Revises: 0148_artifacts
Create Date: 2026-09-22
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0149_artifacts_live_data"
down_revision: str | None = "0148_artifacts"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


#: ``(table, column, type, kwargs)`` for every column added to an existing
#: table. Kept as data so ``upgrade`` and ``downgrade`` walk the same list and
#: cannot drift.
_ADDED_COLUMNS: tuple[tuple[str, str, object, dict], ...] = (
    ("artifacts", "data_mode", sa.String(), {"nullable": False, "server_default": sa.text("'none'")}),
    ("artifacts", "data_identity_user_id", sa.String(), {"nullable": True}),
    ("artifacts", "refresh_min_interval_s", sa.Integer(), {"nullable": False, "server_default": sa.text("3600")}),
    ("artifacts", "remote_allowed", sa.Boolean(), {"nullable": False, "server_default": sa.text("false")}),
    ("artifacts", "readership_enabled", sa.Boolean(), {"nullable": False, "server_default": sa.text("false")}),
    ("artifacts", "share_generation", sa.Integer(), {"nullable": False, "server_default": sa.text("0")}),
    ("artifacts", "data_generation", sa.Integer(), {"nullable": False, "server_default": sa.text("0")}),
    ("artifacts", "public_snapshot_allowed", sa.Boolean(), {"nullable": False, "server_default": sa.text("false")}),
    ("artifact_versions", "queries_key", sa.Text(), {"nullable": True}),
    ("artifact_versions", "queries_hash", sa.String(), {"nullable": True}),
    ("artifact_invitations", "may_propose", sa.Boolean(), {"nullable": False, "server_default": sa.text("true")}),
    ("users", "artifact_audience_group_ids", postgresql.JSONB(astext_type=sa.Text()), {"nullable": True}),
)

_NEW_TABLES: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("artifact_webhooks", ("ix_artifact_webhooks_pub",)),
    ("artifact_reads", ("ix_artifact_reads_pub_read_at",)),
    ("artifact_data_snapshots", ()),
)


def upgrade() -> None:
    bind = op.get_bind()
    insp = sa.inspect(bind)
    tables = set(insp.get_table_names())

    for table, column, type_, kwargs in _ADDED_COLUMNS:
        if table not in tables:
            continue
        if column in {c["name"] for c in insp.get_columns(table)}:
            continue
        op.add_column(table, sa.Column(column, type_, **kwargs))

    if "artifact_data_snapshots" not in tables:
        op.create_table(
            "artifact_data_snapshots",
            sa.Column(
                "artifact_id",
                sa.String(),
                sa.ForeignKey("artifacts.id", ondelete="CASCADE"),
                primary_key=True,
            ),
            sa.Column("query_name", sa.String(), primary_key=True),
            sa.Column("generation", sa.Integer(), nullable=False, server_default=sa.text("0")),
            sa.Column("version_number", sa.Integer(), nullable=False),
            sa.Column("queries_hash", sa.String(), nullable=False),
            sa.Column("object_key", sa.Text(), nullable=False),
            sa.Column("row_count", sa.Integer(), nullable=False, server_default=sa.text("0")),
            sa.Column("bytes", sa.BigInteger(), nullable=False, server_default=sa.text("0")),
            sa.Column("columns", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
            sa.Column(
                "refreshed_at",
                sa.DateTime(timezone=True),
                nullable=False,
                server_default=sa.text("CURRENT_TIMESTAMP"),
            ),
            sa.Column("refreshed_by", sa.String(), nullable=True),
            sa.Column("last_error", sa.Text(), nullable=True),
            sa.Column("truncated", sa.Boolean(), nullable=False, server_default=sa.text("false")),
            # The artifact's ``data_generation`` the row was produced under.
            # Served only while it still equals the artifact's, so a change
            # of backing account, data mode or remote_allowed retires every
            # snapshot the old authority produced, atomically with the write.
            sa.Column("data_generation", sa.Integer(), nullable=False, server_default=sa.text("0")),
        )

    if "artifact_reads" not in tables:
        op.create_table(
            "artifact_reads",
            sa.Column("id", sa.String(), primary_key=True),
            sa.Column(
                "artifact_id",
                sa.String(),
                sa.ForeignKey("artifacts.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column("version_number", sa.Integer(), nullable=False),
            sa.Column("user_id", sa.String(), nullable=True),
            sa.Column("guest_id", sa.String(), nullable=True),
            sa.Column("anonymous", sa.Boolean(), nullable=False, server_default=sa.text("false")),
            sa.Column("source", sa.String(), nullable=False, server_default=sa.text("'page'")),
            sa.Column(
                "read_at",
                sa.DateTime(timezone=True),
                nullable=False,
                server_default=sa.text("CURRENT_TIMESTAMP"),
            ),
        )
        op.create_index(
            "ix_artifact_reads_pub_read_at",
            "artifact_reads",
            ["artifact_id", sa.text("read_at DESC")],
        )

    if "artifact_webhooks" not in tables:
        op.create_table(
            "artifact_webhooks",
            sa.Column("id", sa.String(), primary_key=True),
            sa.Column(
                "artifact_id",
                sa.String(),
                sa.ForeignKey("artifacts.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column("url", sa.Text(), nullable=False),
            sa.Column("secret_hash", sa.Text(), nullable=False),
            sa.Column("events", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
            sa.Column("active", sa.Boolean(), nullable=False, server_default=sa.text("true")),
            sa.Column("created_by", sa.String(), nullable=False),
            sa.Column(
                "created_at",
                sa.DateTime(timezone=True),
                nullable=False,
                server_default=sa.text("CURRENT_TIMESTAMP"),
            ),
            sa.Column("failures", sa.Integer(), nullable=False, server_default=sa.text("0")),
        )
        op.create_index("ix_artifact_webhooks_pub", "artifact_webhooks", ["artifact_id"])


def downgrade() -> None:
    bind = op.get_bind()
    insp = sa.inspect(bind)
    present = set(insp.get_table_names())

    for table, indexes in _NEW_TABLES:
        if table not in present:
            continue
        existing = {ix["name"] for ix in insp.get_indexes(table)}
        for index in indexes:
            if index in existing:
                op.drop_index(index, table_name=table)
        op.drop_table(table)

    for table, column, _type, _kwargs in reversed(_ADDED_COLUMNS):
        if table not in present:
            continue
        if column not in {c["name"] for c in insp.get_columns(table)}:
            continue
        op.drop_column(table, column)
