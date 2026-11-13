from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0549_session_classification"
down_revision: str | Sequence[str] | None = "0548_artifact_comment_asset_refs"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "session_classification",
        sa.Column("source", sa.String(), nullable=False),
        sa.Column("thread_id", sa.String(), nullable=False),
        sa.Column("user_id", sa.String(), nullable=True),
        sa.Column("scores", postgresql.JSONB(), nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("reasons", postgresql.JSONB(), nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("decision", sa.String(), nullable=False),
        sa.Column("thresholds_version", sa.Integer(), nullable=False),
        sa.Column("model", sa.String(), nullable=True),
        sa.Column("prompt_version", sa.Integer(), nullable=True),
        sa.Column("conversation_end", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "classified_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")
        ),
        sa.Column("override_decision", sa.String(), nullable=True),
        sa.Column("override_by", sa.String(), nullable=True),
        sa.Column("override_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("purged_at", sa.DateTime(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint("source", "thread_id"),
        sa.CheckConstraint(
            "decision in ('normal', 'restricted', 'not_saved')", name="ck_session_classification_decision"
        ),
        sa.CheckConstraint(
            "override_decision is null or override_decision in ('normal', 'restricted', 'not_saved')",
            name="ck_session_classification_override",
        ),
    )
    op.create_index("ix_session_classification_decision", "session_classification", ["decision"])


def downgrade() -> None:
    op.drop_index("ix_session_classification_decision", table_name="session_classification")
    op.drop_table("session_classification")
