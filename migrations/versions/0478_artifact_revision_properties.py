from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0478_artifact_revision_properties"
down_revision: str | None = "0477_artifact_revision_outlines"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("ALTER TABLE artifact_versions ADD COLUMN IF NOT EXISTS properties jsonb NOT NULL DEFAULT '{}'::jsonb")
    op.execute(
        "ALTER TABLE artifact_page_versions ADD COLUMN IF NOT EXISTS properties jsonb NOT NULL DEFAULT '{}'::jsonb"
    )


def downgrade() -> None:
    bind = op.get_bind()
    for table, key in (("artifact_versions", "artifact_id"), ("artifact_page_versions", "page_id")):
        rows = bind.execute(
            sa.text(f"SELECT {key}, number FROM {table} WHERE properties <> '{{}}'::jsonb ORDER BY {key}, number LIMIT 20")
        ).all()
        if rows:
            named = ", ".join(f"{owner}:v{number}" for owner, number in rows)
            raise RuntimeError(
                f"cannot downgrade 0478_artifact_revision_properties: revisions carry properties ({named})"
            )
    op.execute("ALTER TABLE artifact_page_versions DROP COLUMN IF EXISTS properties")
    op.execute("ALTER TABLE artifact_versions DROP COLUMN IF EXISTS properties")
