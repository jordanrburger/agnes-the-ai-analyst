from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0189_artifact_content_systems"
down_revision: str | None = "0188_artifact_ds_ref_contract"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("artifacts", sa.Column("content_system_ref", sa.String(), nullable=True))
    op.add_column("artifact_versions", sa.Column("content_system_ref", sa.String(), nullable=True))
    op.add_column("artifact_versions", sa.Column("content_system_digest", sa.String(), nullable=True))
    op.create_check_constraint(
        "ck_artifact_versions_content_system_pinned",
        "artifact_versions",
        "(content_system_ref IS NULL) = (content_system_digest IS NULL)",
    )


def downgrade() -> None:
    op.drop_constraint("ck_artifact_versions_content_system_pinned", "artifact_versions", type_="check")
    op.drop_column("artifact_versions", "content_system_digest")
    op.drop_column("artifact_versions", "content_system_ref")
    op.drop_column("artifacts", "content_system_ref")
