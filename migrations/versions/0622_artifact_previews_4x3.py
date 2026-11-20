from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0622_artifact_previews_4x3"
down_revision: str | None = "0621_semantic_translator_version"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        "UPDATE artifact_previews SET status = 'superseded', outcome = 'superseded_shape' "
        "WHERE status = 'done' AND finished_at < now()"
    )


def downgrade() -> None:
    pass
