"""process_restart_requests — admin-triggered restarts of Agnes's own processes.

One row per request an admin makes from ``/admin/server-config`` or
``agnes admin process restart``. Every app process polls for rows newer than
the baseline it read at start and restarts itself when a row addresses its
role; the scheduler does the same over HTTP. ``acks`` records each process
that answered. Design:
``docs/superpowers/specs/2026-09-29-admin-process-restart-design.md``.

PG-ONLY (A3 PG-first ratchet — ``CLAUDE.md`` -> "Dual-backend discipline"):
Alembic is the only schema step, no ``_vN_to_v(N+1)`` in ``src/db.py``.

Revision ID: 0174_process_restart_requests
Revises: 0173_artifact_reader_menu_hidden
Create Date: 2026-09-29
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision: str = "0174_process_restart_requests"
down_revision: str | None = "0173_artifact_reader_menu_hidden"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "process_restart_requests",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("target", sa.String(), nullable=False),
        sa.Column("lane", sa.String(), nullable=True),
        sa.Column("requested_by", sa.String(), nullable=False),
        sa.Column(
            "requested_at", sa.DateTime(timezone=True), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False
        ),
        sa.Column("acks", JSONB(), server_default=sa.text("'[]'::jsonb"), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("idx_process_restart_requests_target_time", "process_restart_requests", ["target", "requested_at"])


def downgrade() -> None:
    op.drop_index("idx_process_restart_requests_target_time", table_name="process_restart_requests")
    op.drop_table("process_restart_requests")
