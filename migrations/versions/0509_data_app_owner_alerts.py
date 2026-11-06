"""data_app_owner_alerts

Revision ID: 0509_data_app_owner_alerts
Revises: 0508_mcp_sources_display_name
Create Date: 2026-11-05
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0509_data_app_owner_alerts"
down_revision: str | Sequence[str] | None = "0508_mcp_sources_display_name"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_TABLES = (
    "data_app_alert_deliveries",
    "data_app_alert_events",
    "data_app_alert_webhooks",
    "data_app_alert_slack_channels",
    "data_app_alert_settings",
)
_DEFAULT_EVENTS = '["deploy_succeeded","deploy_failed","app_error"]'


def _app_fk() -> sa.ForeignKey:
    return sa.ForeignKey("data_apps.id", ondelete="CASCADE")


def _created_at() -> sa.Column:
    return sa.Column(
        "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")
    )


def upgrade() -> None:
    existing = set(sa.inspect(op.get_bind()).get_table_names())
    if "data_app_alert_settings" not in existing:
        op.create_table(
            "data_app_alert_settings",
            sa.Column("app_id", sa.String(), _app_fk(), primary_key=True),
            sa.Column(
                "events", postgresql.JSONB(), nullable=False, server_default=sa.text(f"'{_DEFAULT_EVENTS}'::jsonb")
            ),
            sa.Column("bell", sa.Boolean(), nullable=False, server_default=sa.text("true")),
            sa.Column("telegram", sa.Boolean(), nullable=False, server_default=sa.text("false")),
            sa.Column("updated_by", sa.String(), nullable=True),
            sa.Column(
                "updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")
            ),
        )
    if "data_app_alert_slack_channels" not in existing:
        op.create_table(
            "data_app_alert_slack_channels",
            sa.Column("id", sa.String(), primary_key=True),
            sa.Column("app_id", sa.String(), _app_fk(), nullable=False),
            sa.Column("channel_id", sa.String(), nullable=False),
            sa.Column("created_by", sa.String(), nullable=True),
            _created_at(),
            sa.UniqueConstraint("app_id", "channel_id", name="uq_data_app_alert_slack_channels_app_channel"),
        )
    if "data_app_alert_webhooks" not in existing:
        op.create_table(
            "data_app_alert_webhooks",
            sa.Column("id", sa.String(), primary_key=True),
            sa.Column("app_id", sa.String(), _app_fk(), nullable=False),
            sa.Column("url", sa.Text(), nullable=False),
            sa.Column("signing_key_enc", sa.LargeBinary(), nullable=False),
            sa.Column(
                "events", postgresql.JSONB(), nullable=False, server_default=sa.text(f"'{_DEFAULT_EVENTS}'::jsonb")
            ),
            sa.Column("active", sa.Boolean(), nullable=False, server_default=sa.text("true")),
            sa.Column("failures", sa.Integer(), nullable=False, server_default=sa.text("0")),
            sa.Column("disabled_reason", sa.Text(), nullable=True),
            sa.Column("created_by", sa.String(), nullable=True),
            _created_at(),
        )
        op.create_index("ix_data_app_alert_webhooks_app", "data_app_alert_webhooks", ["app_id"])
    if "data_app_alert_events" not in existing:
        op.create_table(
            "data_app_alert_events",
            sa.Column("id", sa.String(), primary_key=True),
            sa.Column("app_id", sa.String(), _app_fk(), nullable=False),
            sa.Column("event", sa.String(), nullable=False),
            sa.Column("dedupe_key", sa.String(), nullable=False, unique=True),
            sa.Column("reason_key", sa.String(), nullable=True),
            sa.Column("deploy_trigger", sa.String(), nullable=True),
            sa.Column("deployment_id", sa.String(), nullable=True),
            sa.Column("suppressed", sa.Boolean(), nullable=False, server_default=sa.text("false")),
            _created_at(),
        )
        op.create_index(
            "ix_data_app_alert_events_cooldown",
            "data_app_alert_events",
            ["app_id", "event", "reason_key", "created_at"],
        )
    if "data_app_alert_deliveries" not in existing:
        op.create_table(
            "data_app_alert_deliveries",
            sa.Column("id", sa.String(), primary_key=True),
            sa.Column("event_id", sa.String(), nullable=False),
            sa.Column("app_id", sa.String(), _app_fk(), nullable=False),
            sa.Column("event", sa.String(), nullable=False),
            sa.Column("channel", sa.String(), nullable=False),
            sa.Column("target_id", sa.String(), nullable=True),
            sa.Column("status", sa.String(), nullable=False),
            sa.Column("error", sa.Text(), nullable=True),
            sa.Column("attempts", sa.Integer(), nullable=False, server_default=sa.text("0")),
            _created_at(),
            sa.CheckConstraint(
                "channel IN ('bell', 'telegram', 'slack', 'webhook')", name="ck_data_app_alert_deliveries_channel"
            ),
            sa.CheckConstraint(
                "status IN ('sent', 'failed', 'skipped', 'suppressed', 'pending')",
                name="ck_data_app_alert_deliveries_status",
            ),
        )
        op.create_index("ix_data_app_alert_deliveries_app", "data_app_alert_deliveries", ["app_id", "created_at"])


def downgrade() -> None:
    existing = set(sa.inspect(op.get_bind()).get_table_names())
    for table in _TABLES:
        if table in existing:
            op.drop_table(table)
