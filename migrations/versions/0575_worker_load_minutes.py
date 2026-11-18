from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0575_worker_load_minutes"
down_revision: str | Sequence[str] | None = "0574_resolve_stale_review_holds"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _count(name: str, big: bool = False) -> sa.Column:
    return sa.Column(name, sa.BigInteger() if big else sa.Integer(), server_default="0", nullable=False)


def _ms(name: str) -> sa.Column:
    return sa.Column(name, sa.Float(), server_default="0", nullable=False)


def upgrade() -> None:
    tables = set(sa.inspect(op.get_bind()).get_table_names())
    if "worker_route_minutes" not in tables:
        op.create_table(
            "worker_route_minutes",
            sa.Column("minute", sa.DateTime(timezone=True), nullable=False),
            sa.Column("replica", sa.String(), nullable=False),
            sa.Column("method", sa.String(), nullable=False),
            sa.Column("route", sa.String(), nullable=False),
            _count("requests", big=True),
            _ms("wall_ms_sum"),
            _ms("wall_ms_max"),
            _ms("loop_cpu_ms_sum"),
            _ms("thread_cpu_ms_sum"),
            _ms("cpu_ms_max"),
            sa.PrimaryKeyConstraint("minute", "replica", "method", "route"),
        )
    if "worker_load_minutes" not in tables:
        op.create_table(
            "worker_load_minutes",
            sa.Column("minute", sa.DateTime(timezone=True), nullable=False),
            sa.Column("replica", sa.String(), nullable=False),
            _count("lag_samples"),
            _ms("lag_ms_sum"),
            _ms("lag_ms_max"),
            _ms("process_cpu_ms"),
            _ms("loop_thread_cpu_ms"),
            _ms("background_thread_cpu_ms"),
            _count("pool_acquires", big=True),
            _count("pool_waits", big=True),
            _ms("pool_wait_ms_sum"),
            _ms("pool_wait_ms_max"),
            _count("pool_timeouts"),
            _count("pool_in_use_max"),
            _count("pool_capacity"),
            sa.PrimaryKeyConstraint("minute", "replica"),
        )


def downgrade() -> None:
    op.drop_table("worker_load_minutes")
    op.drop_table("worker_route_minutes")
