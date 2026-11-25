from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0549_artifact_content_kind"
down_revision: str | Sequence[str] | None = "0548_artifact_comment_asset_refs"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "artifacts",
        sa.Column("content_kind", sa.String(), server_default=sa.text("'document'"), nullable=False),
    )
    op.create_check_constraint("ck_artifacts_content_kind", "artifacts", "content_kind IN ('document', 'sheet')")
    op.add_column("artifact_versions", sa.Column("workbook_key", sa.Text(), nullable=True))
    op.add_column(
        "artifact_versions",
        sa.Column("workbook_bytes", sa.BigInteger(), server_default=sa.text("0"), nullable=False),
    )


def downgrade() -> None:
    op.drop_column("artifact_versions", "workbook_bytes")
    op.drop_column("artifact_versions", "workbook_key")
    op.drop_constraint("ck_artifacts_content_kind", "artifacts", type_="check")
    op.drop_column("artifacts", "content_kind")
