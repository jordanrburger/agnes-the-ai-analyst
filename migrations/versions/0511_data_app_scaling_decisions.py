from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision: str = "0511_data_app_scaling_decisions"
down_revision: str | Sequence[str] | None = "0510_data_app_criticality"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_TABLE = "data_app_scaling_decisions"
_INDEX = "ix_data_app_scaling_decisions_app_created"


def upgrade() -> None:
    bind = op.get_bind()
    if _TABLE in set(sa.inspect(bind).get_table_names()):
        return
    op.create_table(
        _TABLE,
        sa.Column("id", sa.String(), primary_key=True),
        sa.Column("app_id", sa.String(), sa.ForeignKey("data_apps.id", ondelete="CASCADE"), nullable=False),
        sa.Column("run_id", sa.String(), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")
        ),
        sa.Column("mode", sa.String(), nullable=False),
        sa.Column("criticality", sa.Integer(), nullable=False),
        sa.Column("classification", sa.String(), nullable=False),
        sa.Column("action", sa.String(), nullable=False),
        sa.Column("reason", sa.String(), nullable=False),
        sa.Column("from_size", sa.String(), nullable=False),
        sa.Column("to_size", sa.String(), nullable=True),
        sa.Column("applied", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("signals", JSONB(), nullable=False, server_default=sa.text("'{}'::jsonb")),
    )
    op.create_index(_INDEX, _TABLE, ["app_id", "created_at"])


def downgrade() -> None:
    bind = op.get_bind()
    if _TABLE in set(sa.inspect(bind).get_table_names()):
        op.drop_index(_INDEX, table_name=_TABLE)
        op.drop_table(_TABLE)
