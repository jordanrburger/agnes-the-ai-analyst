from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0398_agent_instruction_revisions"
down_revision: str | Sequence[str] | None = "0397_session_topic_findings"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_TABLE = "agent_instruction_revisions"


def upgrade() -> None:
    op.create_table(
        _TABLE,
        sa.Column("id", sa.String(), primary_key=True),
        sa.Column("agent_id", sa.String(), sa.ForeignKey("agents.id", ondelete="CASCADE"), nullable=False),
        sa.Column("previous_revision_id", sa.String(), nullable=True),
        sa.Column("text", sa.Text(), nullable=False),
        sa.Column("source", sa.String(), nullable=False),
        sa.Column("proposal_id", sa.String(), nullable=True),
        sa.Column("restored_from_id", sa.String(), nullable=True),
        sa.Column("created_by", sa.String(), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")
        ),
        sa.CheckConstraint(
            "source IN ('manual', 'proposal', 'rollback', 'import')", name="ck_agent_instruction_revisions_source"
        ),
    )
    op.create_index("ix_agent_instruction_revisions_agent", _TABLE, ["agent_id", "created_at"])
    op.execute(
        f"""
        INSERT INTO {_TABLE} (id, agent_id, previous_revision_id, text, source, created_at)
        SELECT gen_random_uuid()::text, id, NULL, system_prompt, 'import', COALESCE(updated_at, CURRENT_TIMESTAMP)
        FROM agents
        WHERE system_prompt IS NOT NULL AND btrim(system_prompt) <> ''
        """
    )


def downgrade() -> None:
    op.drop_index("ix_agent_instruction_revisions_agent", table_name=_TABLE)
    op.drop_table(_TABLE)
