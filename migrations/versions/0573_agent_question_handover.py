"""Hand an unanswered agent question over to the backup and up the manager line.

`agent_question_hops` lists every person a question was addressed to, in order: hop 0 is the original
addressee. `agent_questions.handover_at` is when the next hand-over is due (null when the question is not
handed over) and `answered_by_user_id` is who answered it.

Revision ID: 0573_agent_question_handover
Revises: 0572_agent_responsibilities
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0573_agent_question_handover"
down_revision: str | None = "0572_agent_responsibilities"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE agent_question_hops (
            question_id varchar NOT NULL REFERENCES agent_questions (id) ON DELETE CASCADE,
            seq integer NOT NULL,
            user_id varchar NOT NULL REFERENCES users (id) ON DELETE CASCADE,
            role varchar NOT NULL,
            reason text,
            handed_at timestamptz NOT NULL DEFAULT now(),
            card_message_id varchar,
            PRIMARY KEY (question_id, seq),
            CONSTRAINT ck_agent_question_hops_role CHECK (role IN ('owner', 'backup', 'manager'))
        )
        """
    )
    op.execute("CREATE INDEX ix_agent_question_hops_user ON agent_question_hops (user_id)")
    op.execute("CREATE INDEX ix_agent_question_hops_message ON agent_question_hops (card_message_id)")
    op.execute(
        "ALTER TABLE agent_questions ADD COLUMN answered_by_user_id varchar REFERENCES users (id) ON DELETE SET NULL"
    )
    op.execute("ALTER TABLE agent_questions ADD COLUMN handover_at timestamptz")
    op.execute(
        "CREATE INDEX ix_agent_questions_handover ON agent_questions (handover_at) "
        "WHERE state = 'open' AND handover_at IS NOT NULL"
    )


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS ix_agent_questions_handover")
    op.execute("ALTER TABLE agent_questions DROP COLUMN IF EXISTS handover_at")
    op.execute("ALTER TABLE agent_questions DROP COLUMN IF EXISTS answered_by_user_id")
    op.execute("DROP TABLE IF EXISTS agent_question_hops")
