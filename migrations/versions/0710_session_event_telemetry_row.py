"""client_session_events.telemetry_row: the telemetry row a transcript row took over, restored when the transcript is retracted

Revision ID: 0710_session_event_telemetry_row
Revises: 0709_artifact_prepared_numbers
Create Date: 2026-12-01
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision: str = "0710_session_event_telemetry_row"
down_revision: str | Sequence[str] | None = "0709_artifact_prepared_numbers"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("client_session_events", sa.Column("telemetry_row", JSONB(), nullable=True))


def downgrade() -> None:
    op.drop_column("client_session_events", "telemetry_row")
