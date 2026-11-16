"""issue_connector_filing: the people, links and messages an Issue Connector files and comments through

Revision ID: 0559_issue_connector_filing
Revises: 0558_issue_connectors
Create Date: 2026-11-14
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0559_issue_connector_filing"
down_revision: str | Sequence[str] | None = "0558_issue_connectors"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_NOW = sa.text("CURRENT_TIMESTAMP")


def upgrade() -> None:
    op.add_column("issue_connectors", sa.Column("last_filing_overrun_at", sa.DateTime(timezone=True), nullable=True))
    op.create_table(
        "issue_connector_people",
        sa.Column(
            "connector_id", sa.String(), sa.ForeignKey("issue_connectors.id", ondelete="CASCADE"), nullable=False
        ),
        sa.Column("external_user_id", sa.String(256), nullable=False),
        sa.Column("display_name", sa.String(200), nullable=False),
        sa.Column("email", sa.String(320), nullable=True),
        sa.Column("matched_user_id", sa.String(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("first_seen_at", sa.DateTime(timezone=True), nullable=False, server_default=_NOW),
        sa.Column("last_seen_at", sa.DateTime(timezone=True), nullable=False, server_default=_NOW),
        sa.PrimaryKeyConstraint("connector_id", "external_user_id", name="pk_issue_connector_people"),
    )
    op.create_index("idx_issue_connector_people_matched", "issue_connector_people", ["matched_user_id"])
    op.create_table(
        "issue_connector_links",
        sa.Column("id", sa.String(), primary_key=True),
        sa.Column("issue_id", sa.String(), sa.ForeignKey("issue_reports.id", ondelete="CASCADE"), nullable=False),
        sa.Column(
            "connector_id", sa.String(), sa.ForeignKey("issue_connectors.id", ondelete="CASCADE"), nullable=False
        ),
        sa.Column("role", sa.String(), nullable=False),
        sa.Column("thread_ref", sa.String(512), nullable=False),
        sa.Column("reporter_external_user_id", sa.String(256), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=_NOW),
        sa.Column("last_acked_event_id", sa.String(), nullable=True),
        sa.Column("last_acked_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint("role IN ('origin', 'mirror', 'responder')", name="ck_issue_connector_links_role"),
        sa.UniqueConstraint("connector_id", "thread_ref", name="uq_issue_connector_links_thread"),
        sa.UniqueConstraint("issue_id", "connector_id", name="uq_issue_connector_links_issue"),
    )
    op.create_index(
        "uq_issue_connector_links_origin",
        "issue_connector_links",
        ["issue_id"],
        unique=True,
        postgresql_where=sa.text("role = 'origin'"),
    )
    op.create_index("idx_issue_connector_links_created", "issue_connector_links", ["connector_id", "created_at"])
    op.create_table(
        "issue_connector_messages",
        sa.Column(
            "connector_id", sa.String(), sa.ForeignKey("issue_connectors.id", ondelete="CASCADE"), nullable=False
        ),
        sa.Column("external_message_id", sa.String(512), nullable=False),
        sa.Column("issue_id", sa.String(), sa.ForeignKey("issue_reports.id", ondelete="CASCADE"), nullable=False),
        sa.Column("comment_id", sa.String(), sa.ForeignKey("issue_comments.id", ondelete="CASCADE"), nullable=True),
        sa.Column("event_id", sa.String(), nullable=True),
        sa.Column("direction", sa.String(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=_NOW),
        sa.CheckConstraint("direction IN ('in', 'out')", name="ck_issue_connector_messages_direction"),
        sa.PrimaryKeyConstraint("connector_id", "external_message_id", name="pk_issue_connector_messages"),
    )
    op.create_index("idx_issue_connector_messages_comment", "issue_connector_messages", ["comment_id"])
    op.create_index(
        "uq_issue_connector_messages_event",
        "issue_connector_messages",
        ["connector_id", "event_id"],
        unique=True,
        postgresql_where=sa.text("event_id IS NOT NULL"),
    )
    op.create_index(
        "idx_issue_connector_messages_in",
        "issue_connector_messages",
        ["connector_id", "created_at"],
        postgresql_where=sa.text("direction = 'in'"),
    )


def downgrade() -> None:
    op.drop_index("idx_issue_connector_messages_in", table_name="issue_connector_messages")
    op.drop_index("uq_issue_connector_messages_event", table_name="issue_connector_messages")
    op.drop_index("idx_issue_connector_messages_comment", table_name="issue_connector_messages")
    op.drop_table("issue_connector_messages")
    op.drop_index("idx_issue_connector_links_created", table_name="issue_connector_links")
    op.drop_index("uq_issue_connector_links_origin", table_name="issue_connector_links")
    op.drop_table("issue_connector_links")
    op.drop_index("idx_issue_connector_people_matched", table_name="issue_connector_people")
    op.drop_table("issue_connector_people")
    op.drop_column("issue_connectors", "last_filing_overrun_at")
