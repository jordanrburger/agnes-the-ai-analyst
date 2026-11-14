"""issue_connectors: the Issue Connectors registered on this instance, one service account each

Revision ID: 0558_issue_connectors
Revises: 0557_graph_match_key_sources
Create Date: 2026-11-14
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import ARRAY

revision: str = "0558_issue_connectors"
down_revision: str | Sequence[str] | None = "0557_graph_match_key_sources"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "issue_connectors",
        sa.Column("id", sa.String(), primary_key=True),
        sa.Column("name", sa.String(), nullable=False),
        sa.Column("service_account_id", sa.String(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column("opens_threads", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("match_email_domains", ARRAY(sa.Text()), nullable=False, server_default=sa.text("'{}'::text[]")),
        sa.Column("filing_cap_per_min", sa.Integer(), nullable=False, server_default=sa.text("20")),
        sa.Column("comment_cap_per_min", sa.Integer(), nullable=False, server_default=sa.text("120")),
        sa.Column("filing_paused_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("filing_paused_reason", sa.Text(), nullable=True),
        sa.Column("cursor_epoch", sa.Integer(), nullable=False, server_default=sa.text("1")),
        sa.Column("last_feed_read_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_feed_position", sa.BigInteger(), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")
        ),
        sa.Column("created_by", sa.String(), nullable=True),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")
        ),
        sa.CheckConstraint("filing_cap_per_min > 0 AND comment_cap_per_min > 0", name="ck_issue_connectors_caps"),
        sa.UniqueConstraint("service_account_id", name="uq_issue_connectors_service_account"),
    )
    op.create_index("uq_issue_connectors_name", "issue_connectors", [sa.text("lower(name)")], unique=True)


def downgrade() -> None:
    op.drop_index("uq_issue_connectors_name", table_name="issue_connectors")
    op.drop_table("issue_connectors")
