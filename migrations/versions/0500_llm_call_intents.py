from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0500_llm_call_intents"
down_revision = "0499_copilot_gateway_foreground"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "llm_call_intents",
        sa.Column("call_id", sa.String(), primary_key=True),
        sa.Column("session_id", sa.String(), sa.ForeignKey("chat_sessions.id", ondelete="CASCADE"), nullable=False),
        sa.Column("turn_id", sa.String(), nullable=False),
        sa.Column("policy_source", sa.String(), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False
        ),
        sa.CheckConstraint("policy_source IN ('auto', 'fixed')", name="ck_llm_call_intents_policy"),
    )
    op.create_index("idx_llm_call_intents_session_turn", "llm_call_intents", ["session_id", "turn_id"])


def downgrade() -> None:
    op.drop_index("idx_llm_call_intents_session_turn", table_name="llm_call_intents")
    op.drop_table("llm_call_intents")
