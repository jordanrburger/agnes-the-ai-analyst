from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0489_artifact_original_dates"
down_revision: str | None = "0488_artifact_page_tree"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    for table in ("artifacts", "artifact_pages"):
        op.execute(
            f"ALTER TABLE {table} ADD COLUMN original_created_at timestamptz, "
            "ADD COLUMN original_updated_at timestamptz, ADD COLUMN last_edited_at timestamptz"
        )
    op.execute(
        "ALTER TABLE artifacts ADD CONSTRAINT ck_artifacts_last_edited_original "
        "CHECK (last_edited_at IS NULL OR original_updated_at IS NOT NULL)"
    )
    op.execute(
        "ALTER TABLE artifact_pages ADD CONSTRAINT ck_artifact_pages_last_edited_original "
        "CHECK (last_edited_at IS NULL OR original_updated_at IS NOT NULL)"
    )
    op.execute(
        "CREATE INDEX ix_artifacts_effective_created ON artifacts (COALESCE(original_created_at, created_at))"
    )
    op.execute(
        "CREATE INDEX ix_artifacts_effective_updated ON artifacts "
        "(COALESCE(last_edited_at, original_updated_at, updated_at))"
    )


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS ix_artifacts_effective_updated")
    op.execute("DROP INDEX IF EXISTS ix_artifacts_effective_created")
    op.execute("ALTER TABLE artifact_pages DROP CONSTRAINT IF EXISTS ck_artifact_pages_last_edited_original")
    op.execute("ALTER TABLE artifacts DROP CONSTRAINT IF EXISTS ck_artifacts_last_edited_original")
    for table in ("artifact_pages", "artifacts"):
        op.execute(
            f"ALTER TABLE {table} DROP COLUMN IF EXISTS last_edited_at, "
            "DROP COLUMN IF EXISTS original_updated_at, DROP COLUMN IF EXISTS original_created_at"
        )
