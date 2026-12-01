"""artifact_data_snapshots.result_duration_ms, last_attempt_duration_ms and last_attempt_status: how long the run behind a shared result took, and the latest attempt

Revision ID: 0719_artifact_query_timing
Revises: 0718_session_event_telemetry_row
Create Date: 2026-12-01
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0719_artifact_query_timing"
down_revision: str | Sequence[str] | None = "0718_session_event_telemetry_row"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.add_column("artifact_data_snapshots", sa.Column("result_duration_ms", sa.Integer(), nullable=True))
    op.add_column("artifact_data_snapshots", sa.Column("last_attempt_duration_ms", sa.Integer(), nullable=True))
    op.add_column("artifact_data_snapshots", sa.Column("last_attempt_status", sa.String(), nullable=True))


def downgrade() -> None:
    op.drop_column("artifact_data_snapshots", "last_attempt_status")
    op.drop_column("artifact_data_snapshots", "last_attempt_duration_ms")
    op.drop_column("artifact_data_snapshots", "result_duration_ms")
