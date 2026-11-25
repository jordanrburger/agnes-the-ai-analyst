"""artifact_access_ends: one end date per access target of an artifact (public link, Everyone, a group, a person).

Revision ID: 0526_artifact_access_ends
Revises: 0525_artifact_owner_transfers
Create Date: 2026-11-11
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import UUID

revision: str = "0526_artifact_access_ends"
down_revision: str | Sequence[str] | None = "0525_artifact_owner_transfers"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_TABLE = "artifact_access_ends"


def upgrade() -> None:
    op.create_table(
        _TABLE,
        sa.Column("artifact_id", sa.String(), sa.ForeignKey("artifacts.id", ondelete="CASCADE"), nullable=False),
        sa.Column("target_kind", sa.String(), nullable=False),
        sa.Column("target_id", sa.Text(), nullable=False),
        sa.Column("ends_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("schedule_id", UUID(as_uuid=False), nullable=False),
        sa.Column("set_by", sa.String(), nullable=True),
        sa.Column("set_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
        sa.Column("ended_recorded_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("reminded_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.PrimaryKeyConstraint("artifact_id", "target_kind", "target_id"),
        sa.CheckConstraint(
            "target_kind IN ('public_link', 'everyone', 'group', 'user')",
            name="ck_artifact_access_ends_kind",
        ),
        sa.CheckConstraint(
            "(target_kind IN ('public_link', 'everyone')) = (target_id = '')",
            name="ck_artifact_access_ends_target",
        ),
        sa.CheckConstraint(
            "ends_at > '-infinity'::timestamptz AND ends_at < 'infinity'::timestamptz",
            name="ck_artifact_access_ends_finite",
        ),
    )
    op.create_index("ix_artifact_access_ends_ends_at", _TABLE, ["ends_at"])


def downgrade() -> None:
    bind = op.get_bind()
    if _TABLE in set(sa.inspect(bind).get_table_names()):
        op.drop_index("ix_artifact_access_ends_ends_at", table_name=_TABLE)
        op.drop_table(_TABLE)
