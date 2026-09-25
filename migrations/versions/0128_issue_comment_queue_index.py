"""Re-shape the comment send-queue index for how the query actually reads

``0127`` put ``next_attempt_at`` at the head of
``idx_issue_comments_send_pending``, because the eligibility filter was then a
per-row ``WHERE c.next_attempt_at <= current_timestamp``.

That filter was wrong and is gone. A thread's eligibility is its OLDEST pending
comment's schedule, not each row's own: filtering per row removed only the
backed-off oldest comment and left its later siblings in the window, where the
delivery layer refuses every one of them for not being the thread's oldest
unsent comment — so the thread occupied its whole per-issue slice each tick
while sending nothing. The schedule is now carried across the partition with
``FIRST_VALUE`` and applied to the thread.

So the query no longer filters on ``next_attempt_at`` at all; it partitions and
orders by ``(issue_id, created_at, id)`` and reads the schedule as a window
value. Leading the index on an unfiltered column serves nothing, while those
three in order serve both the partitioning and the sort. ``next_attempt_at``
rides along at the end so the window value comes from the index rather than a
heap fetch.

Index-only. No column changes, no data movement.

PG-ONLY (A3 PG-first ratchet): no ``src/db.py`` ladder step, no DuckDB
sibling. ``SCHEMA_VERSION`` does not move.

Revision ID: 0128_issue_comment_queue_index
Revises: 0127_issue_comment_send_backoff
Create Date: 2026-09-18
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0128_issue_comment_queue_index"
down_revision: str | None = "0127_issue_comment_send_backoff"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_INDEX = "idx_issue_comments_send_pending"
_PREDICATE = "author_kind = 'reporter' AND external_comment_id IS NULL AND external_error IS NULL"


def upgrade() -> None:
    op.drop_index(_INDEX, table_name="issue_comments")
    op.create_index(
        _INDEX,
        "issue_comments",
        ["issue_id", "created_at", "id", "next_attempt_at"],
        unique=False,
        postgresql_where=sa.text(_PREDICATE),
    )


def downgrade() -> None:
    op.drop_index(_INDEX, table_name="issue_comments")
    op.create_index(
        _INDEX,
        "issue_comments",
        ["next_attempt_at", "issue_id", "created_at", "id"],
        unique=False,
        postgresql_where=sa.text(_PREDICATE),
    )
