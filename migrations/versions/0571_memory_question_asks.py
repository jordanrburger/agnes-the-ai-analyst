from __future__ import annotations

from alembic import op
import sqlalchemy as sa

revision = "0571_memory_question_asks"
down_revision = "0570_artifact_composed_parts"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "memory_question_asks",
        sa.Column("id", sa.String(), nullable=False),
        sa.Column("question_id", sa.String(), nullable=False),
        sa.Column("question_key", sa.Text(), nullable=False),
        sa.Column("subject", sa.Text(), nullable=False),
        sa.Column("user_id", sa.String(), nullable=False),
        sa.Column("channel", sa.String(), nullable=False),
        sa.Column("chat_id", sa.String(), nullable=True),
        sa.Column("turn_id", sa.String(), nullable=True),
        sa.Column("match", sa.String(), nullable=True),
        sa.Column("routed_as", sa.String(), nullable=True),
        sa.Column("asked_at", sa.DateTime(timezone=True), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False),
        sa.Column("outcome", sa.String(), nullable=True),
        sa.Column("outcome_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("answer_signal_id", sa.String(), nullable=True),
        sa.CheckConstraint("channel IN ('inbox', 'chat')", name="ck_memory_question_asks_channel"),
        sa.CheckConstraint(
            "outcome IS NULL OR outcome IN ('answered', 'not_me', 'dismissed', 'expired')",
            name="ck_memory_question_asks_outcome",
        ),
        sa.CheckConstraint("(outcome IS NULL) = (outcome_at IS NULL)", name="ck_memory_question_asks_outcome_at"),
        sa.CheckConstraint(
            "routed_as IS NULL OR routed_as IN ('metric_owner', 'teacher', 'curator', 'admin')",
            name="ck_memory_question_asks_routed_as",
        ),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_memory_question_asks_user_asked", "memory_question_asks", ["user_id", "asked_at"], unique=False)
    op.create_index("ix_memory_question_asks_question", "memory_question_asks", ["question_key"], unique=False)
    op.create_index(
        "uq_memory_question_asks_chat",
        "memory_question_asks",
        ["chat_id"],
        unique=True,
        postgresql_where=sa.text("channel = 'chat'"),
    )
    op.add_column(
        "user_preferences",
        sa.Column("question_offers", sa.Boolean(), server_default=sa.text("true"), nullable=False),
    )


def downgrade() -> None:
    op.drop_column("user_preferences", "question_offers")
    op.drop_index(
        "uq_memory_question_asks_chat", table_name="memory_question_asks", postgresql_where=sa.text("channel = 'chat'")
    )
    op.drop_index("ix_memory_question_asks_question", table_name="memory_question_asks")
    op.drop_index("ix_memory_question_asks_user_asked", table_name="memory_question_asks")
    op.drop_table("memory_question_asks")
