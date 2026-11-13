from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0548_artifact_comment_asset_refs"
down_revision: str | Sequence[str] | None = "0547_mcp_source_everyone_scope"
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
    op.execute(
        "UPDATE artifact_assets a SET unused_since = now() WHERE a.state = 'ready' AND a.unused_since IS NULL "
        "AND NOT EXISTS (SELECT 1 FROM artifact_asset_refs r WHERE r.artifact_id = a.artifact_id "
        "AND r.sha256 = a.sha256)"
    )
    op.execute("ALTER TABLE artifact_asset_refs DROP CONSTRAINT ck_artifact_asset_refs_holder")
    op.execute(
        "ALTER TABLE artifact_asset_refs ADD CONSTRAINT ck_artifact_asset_refs_holder "
        "CHECK (holder_kind IN ('revision', 'working_copy'))"
    )
