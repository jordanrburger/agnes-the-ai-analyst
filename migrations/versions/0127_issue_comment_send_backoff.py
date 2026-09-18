"""Fair retry scheduling for the outbound comment queue

The mirror of ``0126``, for the half it did not cover. Reports got
``next_attempt_at`` because a wedged prefix of an ordered, LIMITed window
starves everything behind it; comments are selected exactly the same way
(``list_pending_comments`` orders threads by their oldest pending comment and
caps the window) and had no schedule at all, so the same starvation was still
reachable one table over: enough threads whose oldest comment the tracker
keeps refusing fill every tick and a newer thread's reply is never attempted.

The per-issue cap does not help here. It bounds how many comments ONE issue
may take, not how many issues; a hundred issues holding one stuck comment each
never reach it.

**Where this deliberately differs from the report side.** A comment's schedule
governs which THREADS the queue offers, never the order within one. Ordering
inside a thread is not a fairness question but a correctness one — nothing
reorders a tracker thread after the fact, so a comment that jumped an older
unsent sibling is wrong permanently. ``oldest_pending_comment_id``, which is
the ordering guard, therefore keeps ignoring the schedule entirely and still
sees every unsent reporter comment.

NOT NULL with server defaults, for the same reason as ``0126``: they are read
by the queue's ``WHERE`` and ``ORDER BY``, and a nullable ordering column
forces ``COALESCE`` into the sort where no plain index can serve it. Existing
rows default to "eligible now, never attempted".

The send-queue index gains ``next_attempt_at`` ahead of the ordering columns
so the eligibility filter is served by the same partial index.

PG-ONLY (A3 PG-first ratchet): no ``src/db.py`` ladder step, no DuckDB
sibling. ``SCHEMA_VERSION`` does not move.

Revision ID: 0127_issue_comment_send_backoff
Revises: 0126_issue_send_backoff
Create Date: 2026-09-18
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0127_issue_comment_send_backoff"
down_revision: str | None = "0126_issue_send_backoff"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_INDEX = "idx_issue_comments_send_pending"
_PREDICATE = "author_kind = 'reporter' AND external_comment_id IS NULL AND external_error IS NULL"


def upgrade() -> None:
    op.add_column(
        "issue_comments",
        sa.Column(
            "next_attempt_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("CURRENT_TIMESTAMP"),
        ),
    )
    op.add_column(
        "issue_comments",
        sa.Column("external_attempts", sa.Integer(), nullable=False, server_default=sa.text("0")),
    )
    op.drop_index(_INDEX, table_name="issue_comments")
    op.create_index(
        _INDEX,
        "issue_comments",
        ["next_attempt_at", "issue_id", "created_at", "id"],
        unique=False,
        postgresql_where=sa.text(_PREDICATE),
    )


def downgrade() -> None:
    op.drop_index(_INDEX, table_name="issue_comments")
    op.create_index(
        _INDEX,
        "issue_comments",
        ["issue_id", "created_at", "id"],
        unique=False,
        postgresql_where=sa.text(_PREDICATE),
    )
    op.drop_column("issue_comments", "external_attempts")
    op.drop_column("issue_comments", "next_attempt_at")
