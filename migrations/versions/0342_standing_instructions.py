from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0342_standing_instructions"
down_revision: str | None = "0341_agent_topics"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "standing_instructions",
        sa.Column("id", sa.String(), primary_key=True),
        sa.Column("agent_id", sa.String(), sa.ForeignKey("agents.id", ondelete="CASCADE"), nullable=False),
        sa.Column("person_user_id", sa.String(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("current_revision_id", sa.String(), nullable=True),
        sa.Column("status", sa.String(), nullable=False, server_default=sa.text("'active'")),
        sa.Column("shared_revision_id", sa.String(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
        sa.CheckConstraint("status IN ('active', 'removed')", name="ck_standing_instructions_status"),
    )
    op.create_index(
        "ix_standing_instructions_pair", "standing_instructions", ["agent_id", "person_user_id", "status"]
    )
    op.create_table(
        "standing_instruction_revisions",
        sa.Column("id", sa.String(), primary_key=True),
        sa.Column(
            "instruction_id",
            sa.String(),
            sa.ForeignKey("standing_instructions.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("previous_revision_id", sa.String(), nullable=True),
        sa.Column("action", sa.String(), nullable=False),
        sa.Column("text", sa.Text(), nullable=False),
        sa.Column("source", sa.String(), nullable=False),
        sa.Column("source_session_id", sa.String(), nullable=True),
        sa.Column("source_message_id", sa.String(), nullable=True),
        sa.Column("span_start", sa.Integer(), nullable=True),
        sa.Column("span_end", sa.Integer(), nullable=True),
        sa.Column("legacy_rule_id", sa.String(), nullable=True),
        sa.Column("created_by_user_id", sa.String(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
        sa.Column("undone_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint("action IN ('add', 'update', 'remove')", name="ck_standing_instruction_revisions_action"),
        sa.CheckConstraint(
            "source IN ('chat', 'web', 'cli', 'migration')", name="ck_standing_instruction_revisions_source"
        ),
    )
    op.create_index(
        "ix_standing_instruction_revisions_instruction",
        "standing_instruction_revisions",
        ["instruction_id", "created_at"],
    )
    op.create_index(
        "ix_standing_instruction_revisions_message",
        "standing_instruction_revisions",
        ["source_session_id", "source_message_id"],
        postgresql_where=sa.text("source_message_id IS NOT NULL"),
    )
    op.create_index(
        "uq_standing_instruction_revisions_legacy",
        "standing_instruction_revisions",
        ["legacy_rule_id"],
        unique=True,
        postgresql_where=sa.text("legacy_rule_id IS NOT NULL"),
    )


def downgrade() -> None:
    op.drop_index("uq_standing_instruction_revisions_legacy", table_name="standing_instruction_revisions")
    op.drop_index("ix_standing_instruction_revisions_message", table_name="standing_instruction_revisions")
    op.drop_index("ix_standing_instruction_revisions_instruction", table_name="standing_instruction_revisions")
    op.drop_table("standing_instruction_revisions")
    op.drop_index("ix_standing_instructions_pair", table_name="standing_instructions")
    op.drop_table("standing_instructions")
