"""``issue_comment_uploads.link_sent_at``: a file that reached the ticket as a link.

Revision ID: 0220_upload_link_sent
Revises: 0219_sso_preset
Create Date: 2026-10-07
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0220_upload_link_sent"
down_revision: str | Sequence[str] | None = "0219_sso_preset"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("issue_comment_uploads", sa.Column("link_sent_at", sa.DateTime(timezone=True), nullable=True))


def downgrade() -> None:
    op.drop_column("issue_comment_uploads", "link_sent_at")
