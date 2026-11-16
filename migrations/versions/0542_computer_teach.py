from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0542_computer_teach"
down_revision: str | None = "0541_computer_logins"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE computer_recordings (
            id text PRIMARY KEY,
            computer_id text NOT NULL REFERENCES computers (id) ON DELETE CASCADE,
            owner_user_id text NOT NULL,
            status text NOT NULL DEFAULT 'recording',
            stop_reason text,
            steps jsonb NOT NULL DEFAULT '[]'::jsonb,
            skill_name text,
            skill_entity_id text,
            test_status text NOT NULL DEFAULT 'none',
            test_report jsonb NOT NULL DEFAULT '[]'::jsonb,
            started_at timestamptz NOT NULL DEFAULT now(),
            stopped_at timestamptz,
            updated_at timestamptz NOT NULL DEFAULT now()
        )
        """
    )
    op.execute("CREATE INDEX ix_computer_recordings_computer ON computer_recordings (computer_id, started_at)")


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS ix_computer_recordings_computer")
    op.execute("DROP TABLE IF EXISTS computer_recordings")
