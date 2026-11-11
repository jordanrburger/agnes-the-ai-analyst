"""sync_state: the disk-wait columns of the disk guard.

Revision ID: 0524_sync_state_disk_wait
Revises: 0523_data_app_jobs
Create Date: 2026-11-11
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision: str = "0524_sync_state_disk_wait"
down_revision: str | Sequence[str] | None = "0523_data_app_jobs"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_COLUMNS: tuple[tuple[str, sa.types.TypeEngine], ...] = (
    ("wait_until", sa.DateTime(timezone=True)),
    ("wait_state", JSONB()),
    ("scratch_peak_bytes", sa.BigInteger()),
)


def upgrade() -> None:
    bind = op.get_bind()
    insp = sa.inspect(bind)
    if "sync_state" not in set(insp.get_table_names()):
        return
    present = {c["name"] for c in insp.get_columns("sync_state")}
    for name, column_type in _COLUMNS:
        if name not in present:
            op.add_column("sync_state", sa.Column(name, column_type, nullable=True))


def downgrade() -> None:
    bind = op.get_bind()
    insp = sa.inspect(bind)
    if "sync_state" not in set(insp.get_table_names()):
        return
    present = {c["name"] for c in insp.get_columns("sync_state")}
    for name, _column_type in reversed(_COLUMNS):
        if name in present:
            op.drop_column("sync_state", name)
