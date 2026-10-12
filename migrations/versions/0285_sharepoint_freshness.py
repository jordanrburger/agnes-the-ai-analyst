"""sharepoint freshness: walk fence, content stream columns, folder tree, binding parents

Revision ID: 0285_sharepoint_freshness
Revises: 0280_sharepoint_permission_store
Create Date: 2026-10-12
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0285_sharepoint_freshness"
down_revision: str | Sequence[str] | None = "0280_sharepoint_permission_store"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_BIGINT_COLUMNS = ("walk_epoch", "content_lease_epoch", "content_completed_gen")
_TIMESTAMP_COLUMNS = ("content_read_at", "acl_read_at", "acl_gap_since", "reconciled_at")


def upgrade() -> None:
    for name in _BIGINT_COLUMNS:
        op.add_column("sp_drives", sa.Column(name, sa.BigInteger(), server_default=sa.text("0"), nullable=False))
    for name in _TIMESTAMP_COLUMNS:
        op.add_column("sp_drives", sa.Column(name, sa.DateTime(timezone=True), nullable=True))
    op.add_column("sp_file_bindings", sa.Column("parent_item_id", sa.String(), nullable=True))
    op.create_index(
        "ix_sp_file_bindings_parent",
        "sp_file_bindings",
        ["connection_id", "drive_id", "parent_item_id"],
        unique=False,
    )
    op.create_table(
        "sp_drive_folders",
        sa.Column("connection_id", sa.String(), nullable=False),
        sa.Column("drive_id", sa.String(), nullable=False),
        sa.Column("item_id", sa.String(), nullable=False),
        sa.Column("parent_item_id", sa.String(), nullable=True),
        sa.ForeignKeyConstraint(
            ["connection_id", "drive_id"],
            ["sp_drives.connection_id", "sp_drives.drive_id"],
            name="fk_sp_drive_folders_drive",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("connection_id", "drive_id", "item_id"),
    )
    op.create_index(
        "ix_sp_drive_folders_parent",
        "sp_drive_folders",
        ["connection_id", "drive_id", "parent_item_id"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_table("sp_drive_folders")
    op.drop_index("ix_sp_file_bindings_parent", table_name="sp_file_bindings")
    op.drop_column("sp_file_bindings", "parent_item_id")
    for name in reversed(_TIMESTAMP_COLUMNS):
        op.drop_column("sp_drives", name)
    for name in reversed(_BIGINT_COLUMNS):
        op.drop_column("sp_drives", name)
