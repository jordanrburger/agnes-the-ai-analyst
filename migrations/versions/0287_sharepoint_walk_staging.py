"""sharepoint walk staging: a resumable, time-sliced permission walk

Revision ID: 0287_sharepoint_walk_staging
Revises: 0286_sharepoint_permission_store
Create Date: 2026-10-13
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0287_sharepoint_walk_staging"
down_revision: str | Sequence[str] | None = "0286_sharepoint_permission_store"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _staging_keys() -> list[sa.Column]:
    return [
        sa.Column("connection_id", sa.String(), nullable=False),
        sa.Column("drive_id", sa.String(), nullable=False),
        sa.Column("epoch", sa.BigInteger(), nullable=False),
        sa.Column("item_id", sa.String(), nullable=False),
    ]


def upgrade() -> None:
    op.add_column("sp_drives", sa.Column("walk_checkpoint", postgresql.JSONB(), nullable=True))
    op.create_table(
        "sp_walk_items",
        *_staging_keys(),
        sa.Column("parent_id", sa.String(), nullable=True),
        sa.Column("kind", sa.String(), nullable=False),
        sa.Column("shared", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.CheckConstraint("kind IN ('root', 'folder', 'file', 'other')", name="ck_sp_walk_items_kind"),
        sa.ForeignKeyConstraint(
            ["connection_id", "drive_id"],
            ["sp_drives.connection_id", "sp_drives.drive_id"],
            ondelete="CASCADE",
            name="fk_sp_walk_items_drive",
        ),
        sa.PrimaryKeyConstraint("connection_id", "drive_id", "epoch", "item_id"),
    )
    op.create_table(
        "sp_walk_reads",
        *_staging_keys(),
        sa.Column("status", sa.String(), nullable=False),
        sa.Column("principals", postgresql.JSONB(), nullable=True),
        sa.Column("exclusions", postgresql.JSONB(), nullable=True),
        sa.Column("site_group_entries", postgresql.JSONB(), nullable=True),
        sa.Column("error", sa.Text(), nullable=True),
        sa.CheckConstraint("status IN ('set', 'not_root', 'failed')", name="ck_sp_walk_reads_status"),
        sa.ForeignKeyConstraint(
            ["connection_id", "drive_id"],
            ["sp_drives.connection_id", "sp_drives.drive_id"],
            ondelete="CASCADE",
            name="fk_sp_walk_reads_drive",
        ),
        sa.PrimaryKeyConstraint("connection_id", "drive_id", "epoch", "item_id"),
    )


def downgrade() -> None:
    op.drop_table("sp_walk_reads")
    op.drop_table("sp_walk_items")
    op.drop_column("sp_drives", "walk_checkpoint")
