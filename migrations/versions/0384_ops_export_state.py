"""ops_export_state: provisioning marker, run outcome and per-table watermarks of the ops export

Revision ID: 0384_ops_export_state
Revises: 0383_artifact_working_copies
Create Date: 2026-10-23
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision: str = "0384_ops_export_state"
down_revision: str | Sequence[str] | None = "0383_artifact_working_copies"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_TS = sa.DateTime(timezone=True)


def upgrade() -> None:
    if "ops_export_state" in set(sa.inspect(op.get_bind()).get_table_names()):
        return
    state = op.create_table(
        "ops_export_state",
        sa.Column("id", sa.String(), primary_key=True),
        sa.Column("provisioned_at", _TS, nullable=True),
        sa.Column("provisioned_slug", sa.String(), nullable=True),
        sa.Column("run_claim_holder", sa.String(), nullable=True),
        sa.Column("run_claim_until", _TS, nullable=True),
        sa.Column("last_attempt_at", _TS, nullable=True),
        sa.Column("last_success_at", _TS, nullable=True),
        sa.Column("last_error_class", sa.String(), nullable=True),
        sa.Column("consecutive_failures", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("paused", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("tables", JSONB, nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("updated_at", _TS, nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
    )
    op.bulk_insert(state, [{"id": "default"}])


def downgrade() -> None:
    op.drop_table("ops_export_state")
