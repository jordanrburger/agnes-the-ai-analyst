"""artifact_working_copies.assistant_chat: the editor assistant conversation saved with a private draft

Revision ID: 0415_artifact_working_copy_chat
Revises: 0414_agents_runtime
Create Date: 2026-10-27
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision: str = "0415_artifact_working_copy_chat"
down_revision: str | Sequence[str] | None = "0414_agents_runtime"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _columns() -> set[str]:
    return {c["name"] for c in sa.inspect(op.get_bind()).get_columns("artifact_working_copies")}


def upgrade() -> None:
    if "assistant_chat" not in _columns():
        op.add_column("artifact_working_copies", sa.Column("assistant_chat", JSONB(), nullable=True))


def downgrade() -> None:
    if "assistant_chat" in _columns():
        op.drop_column("artifact_working_copies", "assistant_chat")
