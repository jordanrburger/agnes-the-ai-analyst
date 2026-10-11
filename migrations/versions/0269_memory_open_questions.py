"""memory open questions: decisions on grouped knowledge_missing signals, and the open_question signal key

Revision ID: 0269_memory_open_questions
Revises: 0268_marketplace_token_expiry
Create Date: 2026-10-11
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0269_memory_open_questions"
down_revision: str | Sequence[str] | None = "0268_marketplace_token_expiry"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "memory_open_questions",
        sa.Column("question_key", sa.Text(), primary_key=True),
        sa.Column("question_id", sa.String(), nullable=False, unique=True),
        sa.Column("status", sa.String(), nullable=False),
        sa.Column("decided_by", sa.String(), nullable=True),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
        sa.Column("answer_signal_id", sa.String(), nullable=True),
        sa.Column("note", sa.Text(), nullable=True),
        sa.Column("considered_threads", postgresql.JSONB(), nullable=False, server_default=sa.text("'[]'::jsonb")),
        sa.CheckConstraint("status IN ('answered', 'dismissed')", name="ck_memory_open_questions_status"),
    )
    op.create_index(
        "uq_memory_signals_open_question",
        "memory_signals",
        ["source", "thread_id", "capture_id"],
        unique=True,
        postgresql_where=sa.text("origin = 'open_question'"),
    )


def downgrade() -> None:
    op.drop_index("uq_memory_signals_open_question", table_name="memory_signals")
    op.drop_table("memory_open_questions")
