"""``issue_comment_uploads.send_attempted_at`` — the durable "may have crossed".

Stamped right before a file's request goes out, and never cleared by the send
itself. It is what the uploader's delete consults: a send whose answer was
lost, or whose process died after the request left, records neither a
tracker id nor a failed attempt, and the file must still count as possibly on
the tracker. ``send_claimed_until`` (``0141``) is only the exclusion lock and
is released normally; before this column it had to double as this record,
and a later send that reclaimed and released it erased the evidence.

Nullable with no default: a catalog change on Postgres, no table rewrite.

PG-ONLY (A3 PG-first ratchet): a column on a Postgres-only table, so Alembic
only and no ``src/db.py`` ladder step.

Revision ID: 0142_upload_send_attempted
Revises: 0141_upload_send_claim
Create Date: 2026-09-23
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0142_upload_send_attempted"
down_revision: str | Sequence[str] | None = "0141_upload_send_claim"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("issue_comment_uploads", sa.Column("send_attempted_at", sa.DateTime(timezone=True), nullable=True))


def downgrade() -> None:
    op.drop_column("issue_comment_uploads", "send_attempted_at")
