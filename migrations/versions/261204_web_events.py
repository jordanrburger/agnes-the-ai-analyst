"""web_events: pageviews, actions, errors and timings the browser reports

Revision ID: 261204_web_events
Revises: 261203_chat_model_provider, 261203_wf_task_delivered
Create Date: 2026-12-04
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "261204_web_events"
down_revision: str | Sequence[str] | None = ("261203_chat_model_provider", "261203_wf_task_delivered")
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "web_events",
        sa.Column("id", sa.String(), nullable=False),
        sa.Column(
            "recorded_at", sa.DateTime(timezone=True), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False
        ),
        sa.Column("user_id", sa.String(), nullable=True),
        sa.Column("visit_id", sa.String(), nullable=False),
        sa.Column("kind", sa.String(), nullable=False),
        sa.Column("path", sa.String(), nullable=False),
        sa.Column("route", sa.String(), nullable=False),
        sa.Column("name", sa.String(), nullable=True),
        sa.Column("detail", sa.String(), nullable=True),
        sa.Column("status", sa.Integer(), nullable=True),
        sa.Column("duration_ms", sa.Float(), nullable=True),
        sa.Column("client_event_id", sa.String(), nullable=True),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("idx_web_events_recorded", "web_events", ["recorded_at"])
    op.create_index("idx_web_events_kind_time", "web_events", ["kind", "recorded_at"])
    op.create_index("idx_web_events_user_time", "web_events", ["user_id", "recorded_at"])
    op.create_index("uq_web_events_client_event_id", "web_events", ["client_event_id"], unique=True)


def downgrade() -> None:
    op.drop_index("uq_web_events_client_event_id", table_name="web_events")
    op.drop_index("idx_web_events_user_time", table_name="web_events")
    op.drop_index("idx_web_events_kind_time", table_name="web_events")
    op.drop_index("idx_web_events_recorded", table_name="web_events")
    op.drop_table("web_events")
