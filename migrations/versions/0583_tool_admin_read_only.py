"""tool registry: the class an admin set by hand

Revision ID: 0583_tool_admin_read_only
Revises: 0582_service_problem_posts
Create Date: 2026-11-18
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0583_tool_admin_read_only"
down_revision: str | Sequence[str] | None = "0582_service_problem_posts"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("tool_registry", sa.Column("admin_read_only", sa.Boolean(), nullable=True))


def downgrade() -> None:
    op.drop_column("tool_registry", "admin_read_only")
