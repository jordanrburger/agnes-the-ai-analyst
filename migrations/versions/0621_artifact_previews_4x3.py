"""Re-take the artifact screenshots that were letterboxed into 1200x630 so they come back in 4:3.

Revision ID: 0621_artifact_previews_4x3
Revises: 0620_remove_maintainer_ops
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0621_artifact_previews_4x3"
down_revision: str | None = "0620_remove_maintainer_ops"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        "UPDATE artifact_previews SET status = 'superseded', outcome = 'superseded_shape' "
        "WHERE status = 'done' AND finished_at < now()"
    )


def downgrade() -> None:
    pass
