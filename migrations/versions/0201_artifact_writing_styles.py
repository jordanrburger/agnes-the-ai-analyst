from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0201_artifact_writing_styles"
down_revision: str | None = "0200_client_sessions_identity_ix"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("artifacts", sa.Column("writing_style_ref", sa.String(), nullable=True))
    op.add_column("artifact_versions", sa.Column("writing_style_ref", sa.String(), nullable=True))
    op.add_column("artifact_versions", sa.Column("writing_style_digest", sa.String(), nullable=True))
    op.create_check_constraint(
        "ck_artifact_versions_writing_style_pinned",
        "artifact_versions",
        "(writing_style_ref IS NULL) = (writing_style_digest IS NULL)",
    )


def downgrade() -> None:
    op.drop_constraint("ck_artifact_versions_writing_style_pinned", "artifact_versions", type_="check")
    op.drop_column("artifact_versions", "writing_style_digest")
    op.drop_column("artifact_versions", "writing_style_ref")
    op.drop_column("artifacts", "writing_style_ref")
