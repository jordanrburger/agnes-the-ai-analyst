"""``org_snapshots`` and ``org_snapshot_members``.

Revision ID: 0375_org_snapshot
Revises: 0374_knowledge_repository_leases
Create Date: 2026-10-18
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0375_org_snapshot"
down_revision: str | Sequence[str] | None = "0374_knowledge_repository_leases"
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
