from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0495_artifact_visits_reader"
down_revision: str | None = "0494_artifact_origin"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("ALTER TABLE artifact_visits ADD COLUMN user_id text REFERENCES users (id) ON DELETE SET NULL")
    op.execute("ALTER TABLE artifact_visits ADD COLUMN reader_binding jsonb")


def downgrade() -> None:
    op.execute("ALTER TABLE artifact_visits DROP COLUMN IF EXISTS reader_binding")
    op.execute("ALTER TABLE artifact_visits DROP COLUMN IF EXISTS user_id")
