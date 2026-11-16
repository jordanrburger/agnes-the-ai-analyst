"""A log of who joined, left, moved unit, changed manager or changed title.

Revision ID: 0574_directory_changes
Revises: 0573_agent_question_handover
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0574_directory_changes"
down_revision: str | None = "0573_agent_question_handover"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE directory_changes (
            id bigserial PRIMARY KEY,
            email varchar NOT NULL,
            kind varchar NOT NULL,
            before jsonb,
            after jsonb,
            source varchar,
            at timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT ck_directory_changes_kind CHECK (kind IN ('joined', 'left', 'moved', 'manager', 'title'))
        )
        """
    )
    op.execute("CREATE INDEX ix_directory_changes_at ON directory_changes (at)")


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS ix_directory_changes_at")
    op.execute("DROP TABLE IF EXISTS directory_changes")
