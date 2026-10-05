"""merge source access and chat upload storage

Revision ID: 0186_merge_source_access
Revises: 0184_chat_upload_storage, 0185_chat_session_origin
Create Date: 2026-10-02
"""

from __future__ import annotations

from collections.abc import Sequence

revision: str = "0186_merge_source_access"
down_revision: str | Sequence[str] | None = (
    "0184_chat_upload_storage",
    "0185_chat_session_origin",
)
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
