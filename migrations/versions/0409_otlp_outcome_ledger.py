"""OTLP outcome ledger: per-minute counts of how the receiver answered, the tokens it refused and database lock waits

Revision ID: 0409_otlp_outcome_ledger
Revises: 0408_session_events_ref_idx
Create Date: 2026-10-27
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0409_otlp_outcome_ledger"
down_revision: str | Sequence[str] | None = "0408_session_events_ref_idx"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

BUCKETS = 8


def _counter(name: str, big: bool = False) -> sa.Column:
    return sa.Column(name, sa.BigInteger() if big else sa.Integer(), server_default="0", nullable=False)


def upgrade() -> None:
    op.create_table(
        "otlp_outcome_minutes",
        sa.Column("minute", sa.DateTime(timezone=True), nullable=False),
        sa.Column("replica", sa.String(), nullable=False),
        sa.Column("signal", sa.String(), nullable=False),
        sa.Column("outcome", sa.String(), nullable=False),
        _counter("requests", big=True),
        _counter("wait_ms_sum", big=True),
        _counter("wait_ms_max"),
        _counter("busy_ms_sum", big=True),
        _counter("ingest_ms_sum", big=True),
        _counter("ingest_ms_max"),
        *[_counter(f"wait_h{i}") for i in range(BUCKETS)],
        *[_counter(f"ingest_h{i}") for i in range(BUCKETS)],
        sa.PrimaryKeyConstraint("minute", "replica", "signal", "outcome"),
    )
    op.create_table(
        "otlp_rejected_token_minutes",
        sa.Column("minute", sa.DateTime(timezone=True), nullable=False),
        sa.Column("replica", sa.String(), nullable=False),
        sa.Column("token_id", sa.String(), nullable=False),
        sa.Column("user_id", sa.String(), nullable=False),
        sa.Column("reason", sa.String(), nullable=False),
        _counter("requests", big=True),
        sa.PrimaryKeyConstraint("minute", "replica", "token_id", "user_id", "reason"),
    )
    op.create_table(
        "otlp_lock_wait_minutes",
        sa.Column("minute", sa.DateTime(timezone=True), nullable=False),
        sa.Column("replica", sa.String(), nullable=False),
        _counter("waiters_max"),
        _counter("longest_ms_max"),
        sa.PrimaryKeyConstraint("minute", "replica"),
    )


def downgrade() -> None:
    op.drop_table("otlp_lock_wait_minutes")
    op.drop_table("otlp_rejected_token_minutes")
    op.drop_table("otlp_outcome_minutes")
