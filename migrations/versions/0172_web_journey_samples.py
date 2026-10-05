"""web_journey_samples — client-side web-chat journey timings (#2951 phase 1).

The browser measures four chat journeys (page load, new chat, opening a past
session, first streamed token) and posts one row per sample:
``journey``, ``duration_ms``, and two cost-of-render signals (``long_tasks``/
``long_task_ms`` — main-thread tasks over 50ms observed during the journey,
``layout_shift`` — summed layout-shift value excluding entries with recent
user input). No user id, no session id, no content — an admin reads
aggregated p50/p75/p95 per journey, never a single user's timeline.

PG-ONLY (A3 PG-first ratchet — ``CLAUDE.md`` -> "Dual-backend discipline").
This table lands after the DuckDB app-state backend was frozen: no
``src/db.py`` step, no DuckDB repository sibling, registered ``PG``-only in
``src.repositories._REGISTRY``.

Revision ID: 0172_web_journey_samples
Revises: 0171_chat_profile_context
Create Date: 2026-09-28
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0172_web_journey_samples"
down_revision: str | None = "0171_chat_profile_context"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "web_journey_samples",
        sa.Column("id", sa.String(), nullable=False),
        sa.Column(
            "recorded_at", sa.DateTime(timezone=True), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False
        ),
        sa.Column("journey", sa.String(), nullable=False),
        sa.Column("duration_ms", sa.Float(), nullable=False),
        sa.Column("long_tasks", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("long_task_ms", sa.Float(), server_default=sa.text("0"), nullable=False),
        sa.Column("layout_shift", sa.Float(), server_default=sa.text("0"), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("idx_web_journey_samples_journey_time", "web_journey_samples", ["journey", "recorded_at"])
    op.create_index("idx_web_journey_samples_recorded", "web_journey_samples", ["recorded_at"])


def downgrade() -> None:
    op.drop_index("idx_web_journey_samples_recorded", table_name="web_journey_samples")
    op.drop_index("idx_web_journey_samples_journey_time", table_name="web_journey_samples")
    op.drop_table("web_journey_samples")
