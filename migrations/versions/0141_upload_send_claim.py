"""``issue_comment_uploads.send_claimed_until`` — the lease a file's send holds.

The other half of the uploader's delete (``0140``): while a send has a file's
bytes on the wire the delete must refuse, and a claim a crashed send never
released is the only record the bytes may have gone. A row lease rather than
a session lock, the shape ``issue_comments.delivery_claimed_until`` has, so no
pooled connection is held across the request.

Its own revision rather than folded into ``0140``, which had already been
pushed: a database stamped at ``0140`` would otherwise never get the column.

Nullable with no default: a catalog change on Postgres, no table rewrite.

PG-ONLY (A3 PG-first ratchet): a column on a Postgres-only table, so Alembic
only and no ``src/db.py`` ladder step.

Revision ID: 0141_upload_send_claim
Revises: 0140_attachment_removed_at
Create Date: 2026-09-23
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0141_upload_send_claim"
down_revision: str | Sequence[str] | None = "0140_attachment_removed_at"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("issue_comment_uploads", sa.Column("send_claimed_until", sa.DateTime(timezone=True), nullable=True))


def downgrade() -> None:
    op.drop_column("issue_comment_uploads", "send_claimed_until")
