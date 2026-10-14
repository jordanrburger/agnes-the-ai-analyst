"""private client sessions: session ids their owner marked private, refused by telemetry ingest

Revision ID: 0307_private_client_sessions
Revises: 0306_artifact_follows_and_events
Create Date: 2026-10-12
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0307_private_client_sessions"
down_revision: str | Sequence[str] | None = "0306_artifact_follows_and_events"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "private_client_sessions",
        sa.Column("client_session_id", sa.String(), nullable=False),
        sa.Column("user_id", sa.String(), nullable=False),
        sa.Column("marked_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("client_session_id", "user_id"),
    )
    op.create_index("ix_private_client_sessions_user", "private_client_sessions", ["user_id"])


def downgrade() -> None:
    op.drop_index("ix_private_client_sessions_user", table_name="private_client_sessions")
    op.drop_table("private_client_sessions")
