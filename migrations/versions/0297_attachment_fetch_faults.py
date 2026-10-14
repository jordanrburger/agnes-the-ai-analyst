"""``fetch_faults`` on ``issue_comment_attachments``: the failures a give-up counts.

Revision ID: 0297_attachment_fetch_faults
Revises: 0296_memory_signal_consumption
Create Date: 2026-10-14
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0297_attachment_fetch_faults"
down_revision: str | Sequence[str] | None = "0296_memory_signal_consumption"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "issue_comment_attachments",
        sa.Column("fetch_faults", sa.Integer(), server_default=sa.text("0"), nullable=False),
    )


def downgrade() -> None:
    op.drop_column("issue_comment_attachments", "fetch_faults")
