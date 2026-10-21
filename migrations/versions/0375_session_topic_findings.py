"""session analysis: Topic Findings over Conversation Topics and Categories

Revision ID: 0375_session_topic_findings
Revises: 0374_knowledge_repository_leases
Create Date: 2026-10-21
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0375_session_topic_findings"
down_revision: str | Sequence[str] | None = "0374_knowledge_repository_leases"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "session_topic_findings",
        sa.Column("id", sa.String(), primary_key=True),
        sa.Column(
            "node_id",
            sa.String(),
            sa.ForeignKey("session_taxonomy_nodes.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("kind", sa.String(), nullable=False),
        sa.Column("window_start", sa.DateTime(timezone=True), nullable=False),
        sa.Column("window_end", sa.DateTime(timezone=True), nullable=False),
        sa.Column("metrics", postgresql.JSONB(), nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("evidence", postgresql.JSONB(), nullable=False, server_default=sa.text("'[]'::jsonb")),
        sa.Column("status", sa.String(), nullable=False, server_default=sa.text("'open'")),
        sa.Column(
            "proposal_id",
            sa.String(),
            sa.ForeignKey("improvement_proposals.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("detected_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("dismissed_by", sa.String(), nullable=True),
        sa.CheckConstraint(
            "kind IN ('low_success', 'recurring_missing_knowledge', 'repeated_teaching')",
            name="ck_session_topic_findings_kind",
        ),
        sa.CheckConstraint(
            "status IN ('open', 'acted', 'dismissed', 'resolved')", name="ck_session_topic_findings_status"
        ),
    )
    op.create_index(
        "ux_session_topic_findings_open",
        "session_topic_findings",
        ["node_id", "kind"],
        unique=True,
        postgresql_where=sa.text("status = 'open'"),
    )
    op.create_index("ix_session_topic_findings_node_kind", "session_topic_findings", ["node_id", "kind", "detected_at"])
    op.create_index("ix_session_topic_findings_status", "session_topic_findings", ["status", "kind"])


def downgrade() -> None:
    op.drop_index("ix_session_topic_findings_status", table_name="session_topic_findings")
    op.drop_index("ix_session_topic_findings_node_kind", table_name="session_topic_findings")
    op.drop_index("ux_session_topic_findings_open", table_name="session_topic_findings")
    op.drop_table("session_topic_findings")
