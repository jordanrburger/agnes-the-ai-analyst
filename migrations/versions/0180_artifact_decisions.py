from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision: str = "0180_artifact_decisions"
down_revision: str | None = "0179_agent_runs_attention_tool"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_TABLE = "artifact_decisions"


def upgrade() -> None:
    bind = op.get_bind()
    if _TABLE in set(sa.inspect(bind).get_table_names()):
        return
    op.create_table(
        _TABLE,
        sa.Column("id", sa.String(), primary_key=True),
        sa.Column("artifact_id", sa.String(), sa.ForeignKey("artifacts.id", ondelete="CASCADE"), nullable=False),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("statement", sa.Text(), nullable=False, server_default=sa.text("''")),
        sa.Column("rationale", sa.Text(), nullable=False, server_default=sa.text("''")),
        sa.Column("outcome", sa.String(), nullable=False),
        sa.Column("decided_by_user_id", sa.String(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("decided_by_name", sa.Text(), nullable=True),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("version_number", sa.Integer(), nullable=True),
        sa.Column("source_thread_ids", JSONB(), nullable=False, server_default=sa.text("'[]'::jsonb")),
        sa.Column("supersedes_id", sa.String(), sa.ForeignKey(f"{_TABLE}.id", ondelete="SET NULL"), nullable=True),
        sa.Column("recorded_by", sa.String(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")
        ),
        sa.CheckConstraint("outcome IN ('accepted', 'rejected', 'deferred')", name="ck_artifact_decisions_outcome"),
    )
    op.create_index("ix_artifact_decisions_artifact", _TABLE, ["artifact_id", "decided_at"])
    op.create_index(
        "uq_artifact_decisions_supersedes",
        _TABLE,
        ["supersedes_id"],
        unique=True,
        postgresql_where=sa.text("supersedes_id IS NOT NULL"),
    )


def downgrade() -> None:
    bind = op.get_bind()
    if _TABLE in set(sa.inspect(bind).get_table_names()):
        op.drop_index("uq_artifact_decisions_supersedes", table_name=_TABLE)
        op.drop_index("ix_artifact_decisions_artifact", table_name=_TABLE)
        op.drop_table(_TABLE)
