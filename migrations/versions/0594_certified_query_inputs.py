"""certified queries: declared MCP inputs

Revision ID: 0594_certified_query_inputs
Revises: 0593_directory_names
Create Date: 2026-11-19
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0594_certified_query_inputs"
down_revision: str | Sequence[str] | None = "0593_directory_names"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "certified_queries",
        sa.Column("inputs", postgresql.JSONB(), nullable=False, server_default=sa.text("'[]'::jsonb")),
    )


def downgrade() -> None:
    op.drop_column("certified_queries", "inputs")
