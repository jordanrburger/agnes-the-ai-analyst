"""push notifications: device bindings and the delivery ledger

Revision ID: 0362_push_notifications
Revises: 0361_rolling_notification_counts
Create Date: 2026-10-19
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0362_push_notifications"
down_revision: str | Sequence[str] | None = "0361_rolling_notification_counts"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_TS = sa.DateTime(timezone=True)


def _now() -> sa.TextClause:
    return sa.text("CURRENT_TIMESTAMP")


def upgrade() -> None:
    existing = set(sa.inspect(op.get_bind()).get_table_names())
    if "push_devices" not in existing:
        op.create_table(
            "push_devices",
            sa.Column("id", sa.String(), primary_key=True),
            sa.Column("user_id", sa.String(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
            sa.Column("token_jti", sa.String(), nullable=False),
            sa.Column("platform", sa.String(), nullable=False, server_default=sa.text("'ios'")),
            sa.Column("topic", sa.String(), nullable=False),
            sa.Column("environment", sa.String(), nullable=False),
            sa.Column("device_token", sa.String(), nullable=False),
            sa.Column("binding_generation", sa.Integer(), nullable=False, server_default=sa.text("1")),
            sa.Column("created_at", _TS, nullable=False, server_default=_now()),
            sa.Column("bound_at", _TS, nullable=False, server_default=_now()),
            sa.Column("last_seen_at", _TS, nullable=False, server_default=_now()),
            sa.Column("disabled_at", _TS, nullable=True),
            sa.Column("disabled_reason", sa.String(), nullable=True),
        )
        op.create_index(
            "uq_push_devices_active_binding",
            "push_devices",
            ["topic", "environment", "device_token"],
            unique=True,
            postgresql_where=sa.text("disabled_at IS NULL"),
        )
        op.create_index(
            "ix_push_devices_user_active",
            "push_devices",
            ["user_id"],
            postgresql_where=sa.text("disabled_at IS NULL"),
        )
        op.create_index("ix_push_devices_token_jti", "push_devices", ["token_jti"])
    if "push_deliveries" not in existing:
        op.create_table(
            "push_deliveries",
            sa.Column("id", sa.String(), primary_key=True),
            sa.Column("event_key", sa.String(), nullable=False),
            sa.Column("kind", sa.String(), nullable=False),
            sa.Column("user_id", sa.String(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
            sa.Column("device_id", sa.String(), sa.ForeignKey("push_devices.id", ondelete="CASCADE"), nullable=False),
            sa.Column("binding_generation", sa.Integer(), nullable=False),
            sa.Column("session_id", sa.String(), nullable=False),
            sa.Column("target_id", sa.String(), nullable=True),
            sa.Column("expires_at", _TS, nullable=True),
            sa.Column("status", sa.String(), nullable=False, server_default=sa.text("'queued'")),
            sa.Column("attempts", sa.Integer(), nullable=False, server_default=sa.text("0")),
            sa.Column("apns_id", sa.String(), nullable=True),
            sa.Column("last_status", sa.BigInteger(), nullable=True),
            sa.Column("last_reason", sa.String(), nullable=True),
            sa.Column("created_at", _TS, nullable=False, server_default=_now()),
            sa.Column("updated_at", _TS, nullable=False, server_default=_now()),
            sa.Column("sent_at", _TS, nullable=True),
            sa.Column("claimed_at", _TS, nullable=True),
            sa.Column("claim_token", sa.String(), nullable=True),
            sa.Column("arm_generation", sa.Integer(), nullable=False, server_default=sa.text("0")),
        )
        op.create_index(
            "ix_push_deliveries_open",
            "push_deliveries",
            ["status", "updated_at"],
            postgresql_where=sa.text("status IN ('queued', 'retry', 'sending')"),
        )
        op.create_index("uq_push_deliveries_event_device", "push_deliveries", ["event_key", "device_id"], unique=True)
        op.create_index(
            "ix_push_deliveries_device_session_sent",
            "push_deliveries",
            ["device_id", "session_id", "kind", "sent_at"],
        )
        op.create_index("ix_push_deliveries_created", "push_deliveries", ["created_at"])


def downgrade() -> None:
    op.drop_table("push_deliveries")
    op.drop_table("push_devices")
