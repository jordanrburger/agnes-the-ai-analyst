from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0410_otlp_outcome_ledger"
down_revision: str | Sequence[str] | None = "0409_usage_turn_days_model"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

BUCKETS = 8


def _counter(name: str, big: bool = False) -> sa.Column:
    return sa.Column(name, sa.BigInteger() if big else sa.Integer(), server_default="0", nullable=False)


def upgrade() -> None:
    bind = op.get_bind()
    tables = set(sa.inspect(bind).get_table_names())
    if "otlp_outcome_minutes" not in tables:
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
    if "otlp_rejected_token_minutes" not in tables:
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
    elif "replica" not in {c["name"] for c in sa.inspect(bind).get_columns("otlp_rejected_token_minutes")}:
        op.add_column(
            "otlp_rejected_token_minutes", sa.Column("replica", sa.String(), nullable=False, server_default="")
        )
        op.alter_column("otlp_rejected_token_minutes", "replica", server_default=None)
        op.drop_constraint("otlp_rejected_token_minutes_pkey", "otlp_rejected_token_minutes", type_="primary")
        op.create_primary_key(
            "otlp_rejected_token_minutes_pkey",
            "otlp_rejected_token_minutes",
            ["minute", "replica", "token_id", "user_id", "reason"],
        )
    if "otlp_lock_wait_minutes" not in tables:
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
