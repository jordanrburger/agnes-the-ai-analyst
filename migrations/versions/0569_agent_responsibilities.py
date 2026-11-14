"""What an agent answers for: ordered Responsibilities with who proposed and who approved each.

Revision ID: 0569_agent_responsibilities
Revises: 0568_directory_imports
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0569_agent_responsibilities"
down_revision: str | None = "0568_directory_imports"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE agent_responsibilities (
            agent_id varchar NOT NULL REFERENCES agents (id) ON DELETE CASCADE,
            position integer NOT NULL,
            text varchar(300) NOT NULL,
            proposed_by varchar,
            approved_by varchar REFERENCES users (id) ON DELETE SET NULL,
            approved_at timestamptz,
            PRIMARY KEY (agent_id, position),
            CONSTRAINT ck_agent_responsibilities_text CHECK (char_length(btrim(text)) BETWEEN 1 AND 300)
        )
        """
    )


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS agent_responsibilities")
