"""Partial indexes for the outbound support send queue

The support mirror has no queue table — **the absence of a delivery marker IS
the queue** — so the two selection queries behind it
(``IssueReportsPgRepository.list_pending_reports`` /
``list_pending_comments``) filter on columns being NULL.

That shape is exactly what a partial index is for, and it gets worse with
time rather than better: a row LEAVES the pending set permanently once it is
filed or stamped with an error, so the result set stays near-empty while both
tables grow without bound. Unindexed, every retry tick (default 15 minutes,
``support_config.DEFAULT_RETRY_INTERVAL_SECONDS``) is a sequential scan of a
whole table plus a sort, to find — almost always — nothing.

Note what the existing index on ``external_comment_id`` does NOT cover:
migration ``0124``'s ``uq_issue_comments_external_id`` is partial ``WHERE
external_comment_id IS NOT NULL``, i.e. it indexes precisely the rows the
send queue excludes. It is the deduplication guard for INBOUND pushes and
cannot serve this query.

The reports index carries its ORDER BY columns in order, so the planner
satisfies that sort from the index.

**The comments index does not, and the docstring should not pretend
otherwise.** That query orders by ``MIN(created_at) OVER (PARTITION BY
issue_id)`` — the index can feed the window's partitioning, but the outer sort
is on the window's OUTPUT, so the matching set is sorted before ``LIMIT``
applies. What keeps it cheap is the partial predicate holding that set to the
handful of genuinely pending comments, not the ordering.

``author_kind = 'reporter'`` is a literal in both the predicate and the query,
which is what lets Postgres prove the index applies; it is not a parameter.

PG-ONLY (A3 PG-first ratchet): no ``src/db.py`` ladder step, no DuckDB
sibling. ``SCHEMA_VERSION`` does not move.

Revision ID: 0125_issue_send_queue_indexes
Revises: 0124_issue_reports_external
Create Date: 2026-09-18
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0125_issue_send_queue_indexes"
down_revision: str | None = "0124_issue_reports_external"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_REPORTS_INDEX = "idx_issue_reports_send_pending"
_COMMENTS_INDEX = "idx_issue_comments_send_pending"


def upgrade() -> None:
    op.create_index(
        _REPORTS_INDEX,
        "issue_reports",
        ["created_at", "number"],
        unique=False,
        postgresql_where=sa.text("external_key IS NULL AND external_error IS NULL"),
    )
    op.create_index(
        _COMMENTS_INDEX,
        "issue_comments",
        ["issue_id", "created_at", "id"],
        unique=False,
        postgresql_where=sa.text("author_kind = 'reporter' AND external_comment_id IS NULL AND external_error IS NULL"),
    )


def downgrade() -> None:
    op.drop_index(_COMMENTS_INDEX, table_name="issue_comments")
    op.drop_index(_REPORTS_INDEX, table_name="issue_reports")
