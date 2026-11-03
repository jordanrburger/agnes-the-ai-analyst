"""data apps — personal labels (private per-user labels on apps).

Revision ID: 0467_data_app_user_tags
Revises: 0466_artifact_space_rename
Create Date: 2026-10-30
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0467_data_app_user_tags"
down_revision: str | Sequence[str] | None = "0466_artifact_space_rename"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_TABLE = "data_app_user_tags"
_TAG_INDEX = "ix_data_app_user_tags_user_tag"


def upgrade() -> None:
    bind = op.get_bind()
    if _TABLE in set(sa.inspect(bind).get_table_names()):
        return
    op.create_table(
        _TABLE,
        sa.Column("user_id", sa.String(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("app_id", sa.String(), sa.ForeignKey("data_apps.id", ondelete="CASCADE"), nullable=False),
        sa.Column("tag", sa.String(), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")
        ),
        sa.PrimaryKeyConstraint("user_id", "app_id", "tag"),
    )
    op.create_index(_TAG_INDEX, _TABLE, ["user_id", "tag"])


def downgrade() -> None:
    bind = op.get_bind()
    if _TABLE in set(sa.inspect(bind).get_table_names()):
        op.drop_index(_TAG_INDEX, table_name=_TABLE)
        op.drop_table(_TABLE)
