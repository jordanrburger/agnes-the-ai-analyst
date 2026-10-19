"""sharepoint membership change tracking: refresh requests on membership snapshots, directory delta state

Revision ID: 0362_sp_membership_tracking
Revises: 0361_rolling_notification_counts
Create Date: 2026-10-19
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0362_sp_membership_tracking"
down_revision: str | Sequence[str] | None = "0361_rolling_notification_counts"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_TS = sa.DateTime(timezone=True)


def upgrade() -> None:
    inspector = sa.inspect(op.get_bind())
    columns = {c["name"] for c in inspector.get_columns("sp_membership_snapshots")}
    for name in ("refresh_requested_at", "attempt_started_at"):
        if name not in columns:
            op.add_column("sp_membership_snapshots", sa.Column(name, _TS, nullable=True))
    if "sp_directory_sync" not in set(inspector.get_table_names()):
        op.create_table(
            "sp_directory_sync",
            sa.Column("connection_id", sa.String(), nullable=False),
            sa.Column("resource", sa.String(), nullable=False),
            sa.Column("delta_link", sa.Text(), nullable=True),
            sa.Column("next_link", sa.Text(), nullable=True),
            sa.Column("requested_gen", sa.BigInteger(), server_default=sa.text("0"), nullable=False),
            sa.Column("completed_gen", sa.BigInteger(), server_default=sa.text("0"), nullable=False),
            sa.Column("escalated_gen", sa.BigInteger(), server_default=sa.text("0"), nullable=False),
            sa.Column("oldest_unprocessed_at", _TS, nullable=True),
            sa.Column("last_ok_at", _TS, nullable=True),
            sa.Column("last_error", sa.Text(), nullable=True),
            sa.Column("consent_denied_until", _TS, nullable=True),
            sa.Column("subscription_id", sa.String(), nullable=True),
            sa.Column("subscription_expires_at", _TS, nullable=True),
            sa.Column("client_state_fp", sa.String(), nullable=True),
            sa.CheckConstraint("resource IN ('groups', 'users')", name="ck_sp_directory_sync_resource"),
            sa.PrimaryKeyConstraint("connection_id", "resource"),
        )
        op.create_index("ix_sp_directory_sync_subscription", "sp_directory_sync", ["subscription_id"])


def downgrade() -> None:
    op.drop_index("ix_sp_directory_sync_subscription", table_name="sp_directory_sync")
    op.drop_table("sp_directory_sync")
    op.drop_column("sp_membership_snapshots", "attempt_started_at")
    op.drop_column("sp_membership_snapshots", "refresh_requested_at")
