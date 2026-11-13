from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0546_artifact_comment_asset_refs"
down_revision: str | Sequence[str] | None = "0545_jobs_finished_idx"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("ALTER TABLE artifact_asset_refs DROP CONSTRAINT ck_artifact_asset_refs_holder")
    op.execute(
        "ALTER TABLE artifact_asset_refs ADD CONSTRAINT ck_artifact_asset_refs_holder "
        "CHECK (holder_kind IN ('revision', 'working_copy', 'comment_thread', 'comment_reply'))"
    )


def downgrade() -> None:
    op.execute("DELETE FROM artifact_asset_refs WHERE holder_kind IN ('comment_thread', 'comment_reply')")
    op.execute("ALTER TABLE artifact_asset_refs DROP CONSTRAINT ck_artifact_asset_refs_holder")
    op.execute(
        "ALTER TABLE artifact_asset_refs ADD CONSTRAINT ck_artifact_asset_refs_holder "
        "CHECK (holder_kind IN ('revision', 'working_copy'))"
    )
