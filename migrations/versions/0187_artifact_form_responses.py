from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0187_artifact_form_responses"
down_revision: str | None = "0186_x402_services"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "artifacts",
        sa.Column("form_responses", sa.Boolean(), nullable=False, server_default=sa.text("false")),
    )
    op.add_column(
        "artifact_comment_threads",
        sa.Column("origin", sa.Text(), nullable=False, server_default=sa.text("'comment'")),
    )
    op.create_check_constraint(
        "ck_pub_comment_threads_origin", "artifact_comment_threads", "origin IN ('comment', 'form')"
    )


def downgrade() -> None:
    op.drop_constraint("ck_pub_comment_threads_origin", "artifact_comment_threads", type_="check")
    op.drop_column("artifact_comment_threads", "origin")
    op.drop_column("artifacts", "form_responses")
