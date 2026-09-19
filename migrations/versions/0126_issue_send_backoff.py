"""Fair retry scheduling and screenshot-aware deferral for the send queue

Two failure modes the send queue could not express with the columns it had,
both found by review on the sender PR and both silent when they fire.

**A wedged prefix starved the queue.** The window is oldest-first with a
``LIMIT``, and a transient failure deliberately writes no marker — so a report
the tracker keeps refusing retryably stays at the head of the queue for ever.
Fifty of them occupy every future batch and report fifty-one is never
attempted: outbound support stops entirely, for exactly the newest reports,
with nothing in the log to say so. ``next_attempt_at`` gives a failing row a
future timestamp so it yields its slot, and ``external_attempts`` is what
makes the backoff bounded rather than fixed.

**A report awaiting its screenshot was indistinguishable from any other.** The
attachment rides the file operation — there is no "attach it later" — and the
upload is a separate request the client cannot start until it holds the 201.
The write path waits, but that wait is in-process, so a worker tick landing in
the gap filed the ticket bare and recorded a key, which takes the row out of
the queue for good. ``screenshot_expected`` lets the queue itself defer, and
the sender bounds that deferral so a capture that never arrives costs a delay
and not the report.

**All three are NOT NULL with a server default**, unlike every other column on
this table. They are read by the queue's ``WHERE`` and ``ORDER BY`` on every
tick, and a nullable ordering column forces ``COALESCE`` into the sort, which
no plain index can satisfy. Existing rows default to "eligible now, never
attempted, no screenshot coming", which is what they were.

``idx_issue_reports_send_pending`` is rebuilt on ``next_attempt_at`` for the
same reason: it exists to serve this query's sort, and the sort column moved.
The partial predicate is unchanged — a row still leaves the pending set for
good once it is filed or stamped.

PG-ONLY (A3 PG-first ratchet): no ``src/db.py`` ladder step, no DuckDB
sibling. ``SCHEMA_VERSION`` does not move.

Revision ID: 0126_issue_send_backoff
Revises: 0125_issue_send_queue_indexes
Create Date: 2026-09-18
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0126_issue_send_backoff"
down_revision: str | None = "0125_issue_send_queue_indexes"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_INDEX = "idx_issue_reports_send_pending"
_PREDICATE = "external_key IS NULL AND external_error IS NULL"


def upgrade() -> None:
    op.add_column(
        "issue_reports",
        sa.Column(
            "next_attempt_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("CURRENT_TIMESTAMP"),
        ),
    )
    op.add_column(
        "issue_reports",
        sa.Column("external_attempts", sa.Integer(), nullable=False, server_default=sa.text("0")),
    )
    op.add_column(
        "issue_reports",
        sa.Column("screenshot_expected", sa.Boolean(), nullable=False, server_default=sa.text("false")),
    )
    # The queue's sort column moved, so the index that served it moves too.
    op.drop_index(_INDEX, table_name="issue_reports")
    op.create_index(
        _INDEX,
        "issue_reports",
        ["next_attempt_at", "number"],
        unique=False,
        postgresql_where=sa.text(_PREDICATE),
    )


def downgrade() -> None:
    op.drop_index(_INDEX, table_name="issue_reports")
    op.create_index(
        _INDEX,
        "issue_reports",
        ["created_at", "number"],
        unique=False,
        postgresql_where=sa.text(_PREDICATE),
    )
    op.drop_column("issue_reports", "screenshot_expected")
    op.drop_column("issue_reports", "external_attempts")
    op.drop_column("issue_reports", "next_attempt_at")
