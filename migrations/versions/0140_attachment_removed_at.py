"""``removed_at`` on both comment-file tables: a tombstone, not a delete.

Support removes a file in the tracker, the tracker's changelog names the id,
and the push carries it as ``removed_attachments``. The receiver unlinks the
bytes and stamps this column; **the row stays**, because the row is what
lets the thread say a file was there and has gone ("Removed by support",
filename kept) instead of silently closing the gap as if it never existed.

On ``issue_comment_uploads`` it also records the uploader's own delete of a
file that never left the instance. The two are told apart by
``external_attachment_id``, not by a second column: a tombstone can only
match a row the tracker gave an id to, and a local delete is only allowed on
a row it has not.

``send_claimed_until`` on ``issue_comment_uploads`` is the other half of the
uploader's delete: the lease a send holds while the file's bytes are on the
wire, which the delete refuses under. A row lease rather than a session lock,
the shape ``issue_comments.delivery_claimed_until`` has, so no pooled
connection is held across the request.

Nullable with no default, so each ``ADD COLUMN`` is a catalog change on
Postgres and rewrites no table.

PG-ONLY (A3 PG-first ratchet): columns on two Postgres-only tables, so
Alembic only and no ``src/db.py`` ladder step.

Revision ID: 0140_attachment_removed_at
Revises: 0139_comment_uploads_pending
Create Date: 2026-09-23
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0140_attachment_removed_at"
down_revision: str | Sequence[str] | None = "0139_comment_uploads_pending"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_TABLES = ("issue_comment_attachments", "issue_comment_uploads")


def upgrade() -> None:
    for table in _TABLES:
        op.add_column(table, sa.Column("removed_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("issue_comment_uploads", sa.Column("send_claimed_until", sa.DateTime(timezone=True), nullable=True))


def downgrade() -> None:
    op.drop_column("issue_comment_uploads", "send_claimed_until")
    for table in _TABLES:
        op.drop_column(table, "removed_at")
