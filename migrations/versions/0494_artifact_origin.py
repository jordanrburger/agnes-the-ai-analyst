from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0494_artifact_origin"
down_revision: str | None = "0493_artifact_original_dates"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("ALTER TABLE artifacts ADD COLUMN origin text NOT NULL DEFAULT 'person'")
    op.execute("UPDATE artifacts SET origin = 'agent' WHERE created_by_agent_id IS NOT NULL")
    op.execute(
        "ALTER TABLE artifacts ADD CONSTRAINT ck_artifacts_origin CHECK (origin ~ '^[a-z][a-z0-9_]{0,31}$')"
    )


def downgrade() -> None:
    op.execute("ALTER TABLE artifacts DROP CONSTRAINT IF EXISTS ck_artifacts_origin")
    op.execute("ALTER TABLE artifacts DROP COLUMN IF EXISTS origin")
