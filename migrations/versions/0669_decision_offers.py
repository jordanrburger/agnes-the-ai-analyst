from __future__ import annotations

from alembic import op
import sqlalchemy as sa

revision = "0669_decision_offers"
down_revision = "0668_issue_connector_thread_url"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "decision_offers",
        sa.Column("id", sa.String(), nullable=False),
        sa.Column("item_key", sa.Text(), nullable=False),
        sa.Column("item_kind", sa.String(), nullable=False),
        sa.Column("subject", sa.Text(), nullable=False),
        sa.Column("user_id", sa.String(), nullable=False),
        sa.Column("surface", sa.String(), nullable=False),
        sa.Column("chat_id", sa.String(), nullable=True),
        sa.Column("turn_id", sa.String(), nullable=True),
        sa.Column("match", sa.String(), nullable=True),
        sa.Column("asked_by", sa.String(), nullable=True),
        sa.Column("note", sa.Text(), nullable=True),
        sa.Column(
            "offered_at", sa.DateTime(timezone=True), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False
        ),
        sa.Column("outcome", sa.String(), nullable=True),
        sa.Column("outcome_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("reading", sa.String(), nullable=True),
        sa.Column("result_ref", sa.String(), nullable=True),
        sa.CheckConstraint(
            "item_kind IN ('two_answers', 'rule_vs_definition', 'not_confirmed')", name="ck_decision_offers_kind"
        ),
        sa.CheckConstraint("surface IN ('web', 'claude_code', 'link')", name="ck_decision_offers_surface"),
        sa.CheckConstraint(
            "outcome IS NULL OR outcome IN ('settled', 'answered', 'disagreed', 'not_sure', 'asked', 'not_me', 'stopped', 'closed')",
            name="ck_decision_offers_outcome",
        ),
        sa.CheckConstraint("(outcome IS NULL) = (outcome_at IS NULL)", name="ck_decision_offers_outcome_at"),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["asked_by"], ["users.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_decision_offers_user_offered", "decision_offers", ["user_id", "offered_at"], unique=False)
    op.create_index("ix_decision_offers_item", "decision_offers", ["item_key"], unique=False)
    op.create_index(
        "uq_decision_offers_conversation",
        "decision_offers",
        ["surface", "chat_id"],
        unique=True,
        postgresql_where=sa.text("surface IN ('web', 'claude_code') AND chat_id IS NOT NULL"),
    )
    op.add_column(
        "user_preferences",
        sa.Column("decision_offers", sa.Boolean(), server_default=sa.text("true"), nullable=False),
    )


def downgrade() -> None:
    op.drop_column("user_preferences", "decision_offers")
    op.drop_index(
        "uq_decision_offers_conversation",
        table_name="decision_offers",
        postgresql_where=sa.text("surface IN ('web', 'claude_code') AND chat_id IS NOT NULL"),
    )
    op.drop_index("ix_decision_offers_item", table_name="decision_offers")
    op.drop_index("ix_decision_offers_user_offered", table_name="decision_offers")
    op.drop_table("decision_offers")
