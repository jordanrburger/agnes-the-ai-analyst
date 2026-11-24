from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0642_artifact_certified_locks"
down_revision = "0641_cq_recertified_notices"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "artifact_certified_locks",
        sa.Column("artifact_id", sa.String(), nullable=False),
        sa.Column("query_name", sa.String(), nullable=False),
        sa.Column("certified_query_id", sa.String(), nullable=False),
        sa.Column("certification_id", sa.String(), nullable=False),
        sa.Column("definition_hash", sa.String(), nullable=False),
        sa.Column("sql", sa.Text(), nullable=False),
        sa.Column("parameters", postgresql.JSONB(), nullable=False),
        sa.Column("inputs", postgresql.JSONB(), nullable=False),
        sa.Column("locked_by", sa.String(), nullable=True),
        sa.Column("locked_at", sa.DateTime(timezone=True), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False),
        sa.ForeignKeyConstraint(["artifact_id"], ["artifacts.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["certified_query_id"], ["certified_queries.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["certification_id"], ["certified_query_certifications.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("artifact_id", "query_name", "certified_query_id", name="pk_artifact_certified_locks"),
    )
    op.create_index(
        "ix_artifact_certified_locks_certified_query_id", "artifact_certified_locks", ["certified_query_id"]
    )


def downgrade() -> None:
    op.drop_index("ix_artifact_certified_locks_certified_query_id", table_name="artifact_certified_locks")
    op.drop_table("artifact_certified_locks")
