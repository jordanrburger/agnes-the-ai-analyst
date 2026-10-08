"""The comment-attachment sender's two schema needs: its queue index and its claim.

``0137`` created the table and deliberately left this out: until the sender
existed nothing set ``external_attachment_id``, so the partial predicate below
matched every row and the index would have been a second full copy maintained
on every upload and read by nothing. The sender is what gives it a reader —
``list_pending_uploads`` — and the predicate a subset that stays small: a row
leaves it for good once the tracker holds the file or it is stamped.

The same shape as ``idx_issue_comment_attachments_pending`` (``0134``), for
the same starvation reason: ordered by the schedule first, so a file that
keeps failing yields its slot instead of heading the window for ever.

``issue_comments.delivery_claimed_until`` is the per-comment delivery claim: a
lease in the row, taken and released in two short transactions. Two deliveries
of one comment would each post their own file list under one idempotency key,
so only one may run. It is a lease rather than a session advisory lock because
a delivery spends minutes waiting on the tracker and a session lock would hold
a pooled connection for all of it; and a lease expires on its own if the
process holding it dies. Nullable with no default, so adding it is a catalog
change and does not rewrite the table.

PG-ONLY (A3 PG-first ratchet): Postgres-only tables, so Alembic only and no
``src/db.py`` ladder step.

Revision ID: 0139_comment_uploads_pending
Revises: 0138_session_annotations
Create Date: 2026-09-23
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0139_comment_uploads_pending"
down_revision: str | Sequence[str] | None = "0138_session_annotations"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("issue_comments", sa.Column("delivery_claimed_until", sa.DateTime(timezone=True), nullable=True))
    # **A plain CREATE INDEX, deliberately not CONCURRENTLY.** Migrations run
    # under `src/db_pg.py`'s `_PG_MIGRATE_LOCK_KEY`, and a second replica
    # booting at the same moment waits for that lock INSIDE an open
    # transaction. CONCURRENTLY waits for every older transaction to finish —
    # including that waiter's — while the waiter waits for this migration:
    # neither ever finishes (`test_ensure_concurrent_callers_serialize` hangs
    # on exactly this). The table holds a handful of rows per report, so the
    # brief lock a plain build takes is the smaller cost, as for `0134`.
    op.create_index(
        "idx_issue_comment_uploads_pending",
        "issue_comment_uploads",
        ["next_attempt_at", "created_at"],
        postgresql_where=sa.text("external_attachment_id IS NULL AND external_error IS NULL"),
    )


def downgrade() -> None:
    op.drop_index("idx_issue_comment_uploads_pending", table_name="issue_comment_uploads")
    op.drop_column("issue_comments", "delivery_claimed_until")
