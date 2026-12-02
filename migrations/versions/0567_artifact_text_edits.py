from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0567_artifact_text_edits"
down_revision: str | None = "0566_monitored_indicators"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "artifact_text_edits",
        sa.Column("artifact_id", sa.String(), nullable=False),
        sa.Column("publish_token", sa.Text(), nullable=False),
        sa.Column("request_sha256", sa.Text(), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column("replacements", sa.Integer(), nullable=False),
        sa.Column("companion", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint("companion IN ('none', 'patched')", name="ck_artifact_text_edits_companion"),
        sa.ForeignKeyConstraint(
            ["artifact_id"], ["artifacts.id"], name="fk_artifact_text_edits_artifact", ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("artifact_id", "publish_token"),
    )


def downgrade() -> None:
    op.drop_table("artifact_text_edits")
