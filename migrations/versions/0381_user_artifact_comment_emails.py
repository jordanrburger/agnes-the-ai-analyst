from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0381_user_artifact_comment_emails"
down_revision: str | Sequence[str] | None = "0380_knowledge_repository_index"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("user_preferences", sa.Column("artifact_comment_emails", sa.String(), nullable=True))
    op.create_check_constraint(
        "ck_user_preferences_artifact_comment_emails",
        "user_preferences",
        "artifact_comment_emails IN ('all', 'mentions', 'none')",
    )


def downgrade() -> None:
    op.drop_constraint("ck_user_preferences_artifact_comment_emails", "user_preferences", type_="check")
    op.drop_column("user_preferences", "artifact_comment_emails")
