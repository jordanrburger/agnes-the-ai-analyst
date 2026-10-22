"""artifact_webhooks / artifact_watch_channels: one optional encrypted auth header

Revision ID: 0375_artifact_auth_headers
Revises: 0374_knowledge_repository_leases
Create Date: 2026-10-21
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0375_artifact_auth_headers"
down_revision: str | Sequence[str] | None = "0374_knowledge_repository_leases"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_WEBHOOKS = "artifact_webhooks"
_CHANNELS = "artifact_watch_channels"
_PAIR = "(auth_header_name IS NULL) = (auth_header_value_enc IS NULL)"
_WEBHOOK_PAIR = "ck_artifact_webhooks_auth_header"
_CHANNEL_PAIR = "ck_artifact_watch_channels_auth_header"
_CHANNEL_URL = "ck_artifact_watch_channels_auth_header_url"


def _columns(table: str) -> set[str]:
    return {c["name"] for c in sa.inspect(op.get_bind()).get_columns(table)}


def _checks(table: str) -> set[str]:
    return {c["name"] for c in sa.inspect(op.get_bind()).get_check_constraints(table)}


def _tables() -> set[str]:
    return set(sa.inspect(op.get_bind()).get_table_names())


def upgrade() -> None:
    tables = _tables()
    for table, pair in ((_WEBHOOKS, _WEBHOOK_PAIR), (_CHANNELS, _CHANNEL_PAIR)):
        if table not in tables:
            continue
        existing = _columns(table)
        if "auth_header_name" not in existing:
            op.add_column(table, sa.Column("auth_header_name", sa.Text(), nullable=True))
        if "auth_header_value_enc" not in existing:
            op.add_column(table, sa.Column("auth_header_value_enc", postgresql.BYTEA(), nullable=True))
        if pair not in _checks(table):
            op.create_check_constraint(pair, table, _PAIR)
    if _CHANNELS in tables and _CHANNEL_URL not in _checks(_CHANNELS):
        op.create_check_constraint(_CHANNEL_URL, _CHANNELS, "auth_header_name IS NULL OR target_kind = 'url'")


def downgrade() -> None:
    tables = _tables()
    if _CHANNELS in tables:
        op.execute(sa.text(f"ALTER TABLE {_CHANNELS} DROP CONSTRAINT IF EXISTS {_CHANNEL_URL}"))
    for table, pair in ((_CHANNELS, _CHANNEL_PAIR), (_WEBHOOKS, _WEBHOOK_PAIR)):
        if table not in tables:
            continue
        op.execute(sa.text(f"ALTER TABLE {table} DROP CONSTRAINT IF EXISTS {pair}"))
        existing = _columns(table)
        if "auth_header_value_enc" in existing:
            op.drop_column(table, "auth_header_value_enc")
        if "auth_header_name" in existing:
            op.drop_column(table, "auth_header_name")
