"""Issue triage: a responder and triage state per issue report, the assignment history, the rubric

Revision ID: 0430_issue_triage
Revises: 0429_workflow_activation_note
Create Date: 2026-10-28
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0430_issue_triage"
down_revision: str | Sequence[str] | None = "0429_workflow_activation_note"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "issue_triage",
        sa.Column("issue_id", sa.String(), nullable=False),
        sa.Column("state", sa.String(), nullable=False),
        sa.Column("responder_id", sa.String(), nullable=True),
        sa.Column("responder_kind", sa.String(), nullable=True),
        sa.Column("confidence", sa.Float(), nullable=True),
        sa.Column("set_at", sa.DateTime(timezone=True), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False),
        sa.Column("set_by", sa.String(), nullable=True),
        sa.CheckConstraint("state IN ('waiting', 'decided', 'skipped', 'failed')", name="ck_issue_triage_state"),
        sa.CheckConstraint(
            "(state = 'waiting') = (responder_id IS NULL) AND (responder_id IS NULL) = (responder_kind IS NULL)",
            name="ck_issue_triage_responder",
        ),
        sa.ForeignKeyConstraint(["issue_id"], ["issue_reports.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("issue_id"),
    )
    op.create_index(
        "idx_issue_triage_waiting",
        "issue_triage",
        ["set_at"],
        postgresql_where=sa.text("state = 'waiting'"),
    )
    op.create_table(
        "issue_responder_moves",
        sa.Column("id", sa.String(), nullable=False),
        sa.Column("issue_id", sa.String(), nullable=False),
        sa.Column("move", sa.String(), nullable=False),
        sa.Column("from_responder_id", sa.String(), nullable=True),
        sa.Column("to_responder_id", sa.String(), nullable=False),
        sa.Column("to_responder_kind", sa.String(), nullable=False),
        sa.Column("confidence", sa.Float(), nullable=True),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.Column("actor_id", sa.String(), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False
        ),
        sa.ForeignKeyConstraint(["issue_id"], ["issue_reports.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("idx_issue_responder_moves_issue", "issue_responder_moves", ["issue_id", "created_at"])
    op.create_table(
        "issue_triage_rubric",
        sa.Column("id", sa.String(), nullable=False),
        sa.Column(
            "responders",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
        sa.Column("coordinators_group_id", sa.String(), nullable=True),
        sa.Column("enabled", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("enabled_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False
        ),
        sa.Column("updated_by", sa.String(), nullable=True),
        sa.CheckConstraint("id = 'instance'", name="ck_issue_triage_rubric_singleton"),
        sa.CheckConstraint("enabled = (enabled_at IS NOT NULL)", name="ck_issue_triage_rubric_enabled_at"),
        sa.PrimaryKeyConstraint("id"),
    )


def downgrade() -> None:
    op.drop_table("issue_triage_rubric")
    op.drop_index("idx_issue_responder_moves_issue", table_name="issue_responder_moves")
    op.drop_table("issue_responder_moves")
    op.drop_index("idx_issue_triage_waiting", table_name="issue_triage")
    op.drop_table("issue_triage")
