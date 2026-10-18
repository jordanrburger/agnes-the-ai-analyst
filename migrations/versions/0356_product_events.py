"""product events: the outbox table, its delivery state and the MCP client names

Revision ID: 0356_product_events
Revises: 0355_agent_runs_stuck_dismissed
Create Date: 2026-10-18
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision: str = "0356_product_events"
down_revision: str | Sequence[str] | None = "0355_agent_runs_stuck_dismissed"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_TS = sa.DateTime(timezone=True)


def upgrade() -> None:
    existing = set(sa.inspect(op.get_bind()).get_table_names())
    if "product_events" not in existing:
        op.create_table(
            "product_events",
            sa.Column("event_id", sa.String(), primary_key=True),
            sa.Column("occurred_at", _TS, nullable=False),
            sa.Column("recorded_at", _TS, nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
            sa.Column("instance", sa.String(), nullable=False),
            sa.Column("crm_account_id", sa.String(), nullable=True),
            sa.Column("person_id", sa.String(), nullable=True),
            sa.Column("email_domain", sa.String(), nullable=True),
            sa.Column("actor_kind", sa.String(), nullable=False),
            sa.Column("section", sa.String(), nullable=False),
            sa.Column("event", sa.String(), nullable=False),
            sa.Column("client_kind", sa.String(), nullable=False),
            sa.Column("client_name", sa.String(), nullable=True),
            sa.Column("object_id", sa.String(), nullable=True),
            sa.Column("agent_slug", sa.String(), nullable=True),
            sa.Column("tool_name", sa.String(), nullable=True),
            sa.Column("duration_ms", sa.BigInteger(), nullable=True),
            sa.Column("ok", sa.Boolean(), nullable=True),
            sa.Column("error_type", sa.String(), nullable=True),
            sa.Column("trigger", sa.String(), nullable=True),
            sa.Column("attrs", JSONB, nullable=False, server_default=sa.text("'{}'::jsonb")),
            sa.Column("schema_version", sa.Integer(), nullable=False, server_default=sa.text("1")),
            sa.Column("sent_at", _TS, nullable=True),
            sa.Column("attempts", sa.Integer(), nullable=False, server_default=sa.text("0")),
            sa.Column("next_attempt_at", _TS, nullable=True),
            sa.Column("last_error", sa.Text(), nullable=True),
        )
        op.create_index("ix_product_events_sent_next", "product_events", ["sent_at", "next_attempt_at"])
        op.create_index("ix_product_events_occurred", "product_events", ["occurred_at"])
        op.create_index("ix_product_events_person_occurred", "product_events", ["person_id", "occurred_at"])
        op.create_index("ix_product_events_event_occurred", "product_events", ["event", "occurred_at"])
    if "product_events_state" not in existing:
        state = op.create_table(
            "product_events_state",
            sa.Column("id", sa.String(), primary_key=True),
            sa.Column("last_success_at", _TS, nullable=True),
            sa.Column("last_error", sa.Text(), nullable=True),
            sa.Column("paused", sa.Boolean(), nullable=False, server_default=sa.text("false")),
            sa.Column("consecutive_exhausted_batches", sa.Integer(), nullable=False, server_default=sa.text("0")),
            sa.Column("rejected_records", sa.BigInteger(), nullable=False, server_default=sa.text("0")),
            sa.Column("live_since", _TS, nullable=True),
            sa.Column("last_flush_at", _TS, nullable=True),
            sa.Column("updated_at", _TS, nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
        )
        op.bulk_insert(state, [{"id": "default"}])
    if "mcp_client_names" not in existing:
        op.create_table(
            "mcp_client_names",
            sa.Column("credential_key", sa.String(), primary_key=True),
            sa.Column("client_name", sa.String(), nullable=True),
            sa.Column("client_version", sa.String(), nullable=True),
            sa.Column("user_agent", sa.String(), nullable=True),
            sa.Column("first_seen_at", _TS, nullable=False),
            sa.Column("last_seen_at", _TS, nullable=False),
        )


def downgrade() -> None:
    op.drop_table("mcp_client_names")
    op.drop_table("product_events_state")
    op.drop_table("product_events")
