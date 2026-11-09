from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0505_connection_access_requests"
down_revision: str | Sequence[str] | None = "0504_agent_settings_changes"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "connection_access_requests",
        sa.Column("id", sa.String(), nullable=False),
        sa.Column("source_id", sa.String(), nullable=False),
        sa.Column("requested_by", sa.String(), nullable=False),
        sa.Column("session_id", sa.String(), nullable=True),
        sa.Column("status", sa.String(), server_default=sa.text("'pending'"), nullable=False),
        sa.Column("granted_group_id", sa.String(), nullable=True),
        sa.Column("decided_by", sa.String(), nullable=True),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(["source_id"], ["mcp_sources.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["requested_by"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("idx_connection_access_requests_status", "connection_access_requests", ["status"])
    op.create_index(
        "uq_connection_access_requests_pending",
        "connection_access_requests",
        ["source_id", "requested_by"],
        unique=True,
        postgresql_where=sa.text("status IN ('pending', 'approving')"),
    )


def downgrade() -> None:
    op.drop_index("uq_connection_access_requests_pending", table_name="connection_access_requests")
    op.drop_index("idx_connection_access_requests_status", table_name="connection_access_requests")
    op.drop_table("connection_access_requests")
