"""``org_snapshots`` and ``org_snapshot_members`` — an imported org snapshot.

An admin pushes the company's reporting structure (manager, tribe, team,
STeam leader, title per person) from an outside directory through
``POST /api/admin/org-snapshot``. Each import replaces the rows of its
``source``; rows whose email matches no Agnes user are counted, not stored.
The Activity center leaderboard groups people by these org units when a
snapshot exists. Deleting a user deletes their row (``ON DELETE CASCADE``).

PG-ONLY (A3 PG-first ratchet — ``CLAUDE.md`` -> "Dual-backend discipline"):
no ``src/db.py`` step, no DuckDB repository sibling.

Revision ID: 0354_org_snapshot
Revises: 0353_channel_msg_mentions
Create Date: 2026-10-18
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0354_org_snapshot"
down_revision: str | Sequence[str] | None = "0353_channel_msg_mentions"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "org_snapshots",
        sa.Column("source", sa.String(), primary_key=True),
        sa.Column("generated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("imported_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("imported_by", sa.String(), nullable=True),
        sa.Column("row_count", sa.Integer(), nullable=False),
        sa.Column("matched_count", sa.Integer(), nullable=False),
        sa.Column("unmatched_count", sa.Integer(), nullable=False),
    )
    op.create_table(
        "org_snapshot_members",
        sa.Column("user_id", sa.String(), sa.ForeignKey("users.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("source", sa.String(), sa.ForeignKey("org_snapshots.source", ondelete="CASCADE"), nullable=False),
        sa.Column("manager_email", sa.String(), nullable=True),
        sa.Column("manager_name", sa.String(), nullable=True),
        sa.Column("tribe", sa.String(), nullable=True),
        sa.Column("team", sa.String(), nullable=True),
        sa.Column("leader", sa.String(), nullable=True),
        sa.Column("title", sa.String(), nullable=True),
        sa.Column("generated_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_org_snapshot_members_source", "org_snapshot_members", ["source"])


def downgrade() -> None:
    op.drop_index("ix_org_snapshot_members_source", table_name="org_snapshot_members")
    op.drop_table("org_snapshot_members")
    op.drop_table("org_snapshots")
