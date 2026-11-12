"""artifact_certified_query_usage: which certified queries artifacts use

Revision ID: 0260_certified_query_usage
Revises: 0259_certified_queries
Create Date: 2026-10-10
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0260_certified_query_usage"
down_revision: str | Sequence[str] | None = "0259_certified_queries"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "artifact_certified_query_usage",
        sa.Column("artifact_id", sa.String(), nullable=False),
        sa.Column("query_name", sa.String(), nullable=False),
        sa.Column("certified_query_id", sa.String(), nullable=False),
        sa.Column("certification_id", sa.String(), nullable=False),
        sa.ForeignKeyConstraint(["artifact_id"], ["artifacts.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["certified_query_id"], ["certified_queries.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["certification_id"], ["certified_query_certifications.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("artifact_id", "query_name", name="pk_artifact_certified_query_usage"),
    )
    op.create_index(
        "ix_artifact_certified_query_usage_certified_query_id",
        "artifact_certified_query_usage",
        ["certified_query_id"],
    )


def downgrade() -> None:
    op.drop_index("ix_artifact_certified_query_usage_certified_query_id", table_name="artifact_certified_query_usage")
    op.drop_table("artifact_certified_query_usage")
