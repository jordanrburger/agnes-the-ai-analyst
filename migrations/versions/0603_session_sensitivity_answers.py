"""session sensitivity: built-in answer cache keyed on chunk hash, model and questions version

Revision ID: 0603_session_sensitivity_answers
Revises: 0602_artifact_response_receipts
Create Date: 2026-11-19
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0603_session_sensitivity_answers"
down_revision: str | Sequence[str] | None = "0602_artifact_response_receipts"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "session_sensitivity_answers",
        sa.Column("sha256", sa.String(), nullable=False),
        sa.Column("model", sa.String(), nullable=False),
        sa.Column("questions", sa.Integer(), nullable=False),
        sa.Column("scores", postgresql.JSONB(), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")
        ),
        sa.PrimaryKeyConstraint("sha256", "model", "questions"),
    )


def downgrade() -> None:
    op.drop_table("session_sensitivity_answers")
