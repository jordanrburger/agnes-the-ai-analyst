"""The send-queue index on ``issue_comment_uploads``, beside its first reader.

``0137`` created the table and deliberately left this out: until the sender
existed nothing set ``external_attachment_id``, so the partial predicate below
matched every row and the index would have been a second full copy maintained
on every upload and read by nothing. The sender is what gives it a reader —
``list_pending_uploads`` — and the predicate a subset that stays small: a row
leaves it for good once the tracker holds the file or it is stamped.

The same shape as ``idx_issue_comment_attachments_pending`` (``0134``), for
the same starvation reason: ordered by the schedule first, so a file that
keeps failing yields its slot instead of heading the window for ever.

PG-ONLY (A3 PG-first ratchet): an index on a Postgres-only table, so Alembic
only and no ``src/db.py`` ladder step.

Revision ID: 0138_comment_uploads_pending
Revises: 0137_issue_comment_uploads
Create Date: 2026-09-23
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0138_comment_uploads_pending"
down_revision: str | Sequence[str] | None = "0137_issue_comment_uploads"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # CONCURRENTLY, the note ``0137`` left for this step: the table already
    # holds customer files on an instance running step 2, and a plain
    # ``CREATE INDEX`` would block every upload while it builds. Postgres
    # refuses CONCURRENTLY inside a transaction, hence the autocommit block.
    with op.get_context().autocommit_block():
        op.create_index(
            "idx_issue_comment_uploads_pending",
            "issue_comment_uploads",
            ["next_attempt_at", "created_at"],
            postgresql_where=sa.text("external_attachment_id IS NULL AND external_error IS NULL"),
            postgresql_concurrently=True,
            if_not_exists=True,
        )


def downgrade() -> None:
    with op.get_context().autocommit_block():
        op.drop_index(
            "idx_issue_comment_uploads_pending",
            table_name="issue_comment_uploads",
            postgresql_concurrently=True,
            if_exists=True,
        )
