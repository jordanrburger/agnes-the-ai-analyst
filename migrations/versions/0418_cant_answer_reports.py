from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision: str = "0418_cant_answer_reports"
down_revision: str | Sequence[str] | None = "0417_workflow_approval_decisions"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

OPEN_DATA_REQUEST = "target_kind = 'data_request' AND status IN ('drafted', 'evaluating', 'unverified', 'verified')"


def upgrade() -> None:
    op.create_table(
        "cant_answer_reports",
        sa.Column("id", sa.String(), primary_key=True),
        sa.Column("user_id", sa.String(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("agent_id", sa.String(), nullable=True),
        sa.Column("credential", sa.String(), nullable=False),
        sa.Column("surface", sa.String(), nullable=False),
        sa.Column("session_kind", sa.String(), nullable=True),
        sa.Column("session_id", sa.String(), nullable=True),
        sa.Column("missing", sa.String(), nullable=False),
        sa.Column("question", sa.Text(), nullable=False),
        sa.Column("question_key", sa.Text(), nullable=False),
        sa.Column("what", sa.Text(), nullable=False),
        sa.Column("request_key", sa.Text(), nullable=False),
        sa.Column("detail", sa.Text(), server_default="", nullable=False),
        sa.Column("table_ids", JSONB(), server_default=sa.text("'[]'::jsonb"), nullable=False),
        sa.Column("connector", sa.String(), nullable=True),
        sa.Column("sources", JSONB(), server_default=sa.text("'[]'::jsonb"), nullable=False),
        sa.Column("destination_kind", sa.String(), nullable=False),
        sa.Column("destination_id", sa.String(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint("missing IN ('data', 'definition')", name="ck_cant_answer_reports_missing"),
        sa.CheckConstraint(
            "destination_kind IN ('data_request', 'semantic_feedback')", name="ck_cant_answer_reports_destination"
        ),
    )
    op.create_index("ix_cant_answer_reports_user_created", "cant_answer_reports", ["user_id", "created_at"])
    op.create_index("ix_cant_answer_reports_session", "cant_answer_reports", ["session_id", "question_key"])
    op.create_index("ix_cant_answer_reports_destination", "cant_answer_reports", ["destination_kind", "destination_id"])
    op.create_index(
        "uq_improvement_proposals_open_data_request",
        "improvement_proposals",
        [sa.text("(payload ->> 'request_key')")],
        unique=True,
        postgresql_where=sa.text(OPEN_DATA_REQUEST),
    )


def downgrade() -> None:
    op.drop_index("uq_improvement_proposals_open_data_request", table_name="improvement_proposals")
    op.drop_index("ix_cant_answer_reports_destination", table_name="cant_answer_reports")
    op.drop_index("ix_cant_answer_reports_session", table_name="cant_answer_reports")
    op.drop_index("ix_cant_answer_reports_user_created", table_name="cant_answer_reports")
    op.drop_table("cant_answer_reports")
