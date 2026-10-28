"""Lineage of a workflow version saved by restoring an older one

Revision ID: 0423_workflow_version_restored_from
Revises: 0422_mcp_source_instructions
Create Date: 2026-10-28
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0423_workflow_version_restored_from"
down_revision: str | Sequence[str] | None = "0422_mcp_source_instructions"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("workflow_versions", sa.Column("restored_from", sa.Integer(), nullable=True))


def downgrade() -> None:
    op.drop_column("workflow_versions", "restored_from")
