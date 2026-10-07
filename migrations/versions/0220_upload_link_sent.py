"""``issue_comment_uploads.link_sent_at``, and the send-queue index skips files sent as links.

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


_PENDING_INDEX = "idx_issue_comment_uploads_pending"
_PENDING_WHERE = "external_attachment_id IS NULL AND external_error IS NULL"


def _pending_index(where: str) -> None:
    op.drop_index(_PENDING_INDEX, table_name="issue_comment_uploads")
    op.create_index(
        _PENDING_INDEX, "issue_comment_uploads", ["next_attempt_at", "created_at"], postgresql_where=sa.text(where)
    )


def upgrade() -> None:
    op.add_column("issue_comment_uploads", sa.Column("link_sent_at", sa.DateTime(timezone=True), nullable=True))
    _pending_index(f"{_PENDING_WHERE} AND size_bytes <= 3500000")


def downgrade() -> None:
    _pending_index(_PENDING_WHERE)
    op.drop_column("issue_comment_uploads", "link_sent_at")
