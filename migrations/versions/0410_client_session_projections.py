"""client session projection: dirty marks and the incremental projection checkpoint

Revision ID: 0410_client_session_projections
Revises: 0409_usage_turn_days_model
Create Date: 2026-10-26
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0410_client_session_projections"
down_revision: str | Sequence[str] | None = "0409_usage_turn_days_model"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("client_sessions", sa.Column("projection_dirty_from", sa.DateTime(timezone=True), nullable=True))
    op.add_column(
        "client_sessions",
        sa.Column("projection_full", sa.Boolean(), nullable=False, server_default=sa.false()),
    )
    op.create_table(
        "client_session_projections",
        sa.Column(
            "session_id",
            sa.String(),
            sa.ForeignKey("client_sessions.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("revision", sa.BigInteger(), nullable=False),
        sa.Column("checkpoint_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("session_file", sa.String(), nullable=False),
        sa.Column("owner_user_id", sa.String(), nullable=True),
        sa.Column("username", sa.String(), nullable=True),
        sa.Column("processor_version", sa.Integer(), nullable=False),
        sa.Column("lookup_fingerprint", sa.String(), nullable=False),
        sa.Column("state", postgresql.JSONB(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
    )


def downgrade() -> None:
    op.drop_table("client_session_projections")
    op.drop_column("client_sessions", "projection_full")
    op.drop_column("client_sessions", "projection_dirty_from")
