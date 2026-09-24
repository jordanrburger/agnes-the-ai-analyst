"""``issue_reports.removed_attachment_ids`` — every tracker id support removed.

A removal can reach this instance before the upload it names has recorded its
tracker id: the file is on the tracker, support deletes it, the push arrives,
and only then does the upload's own answer come back. The tombstone matched
nothing then, and nothing would look again. Keeping the ticket's removed ids
on the report lets ``mark_upload_external`` tombstone the file the moment it
records an id support has already removed.

A union of every id seen, never replaced: a stale push carries a subset of the
history, and replacing would forget a newer removal.

Nullable with no default: a catalog change on Postgres, no table rewrite.

PG-ONLY (A3 PG-first ratchet): a column on a Postgres-only table, so Alembic
only and no ``src/db.py`` ladder step.

Revision ID: 0143_issue_removed_ids
Revises: 0142_upload_send_attempted
Create Date: 2026-09-23
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0143_issue_removed_ids"
down_revision: str | Sequence[str] | None = "0142_upload_send_attempted"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("issue_reports", sa.Column("removed_attachment_ids", postgresql.ARRAY(sa.Text()), nullable=True))


def downgrade() -> None:
    op.drop_column("issue_reports", "removed_attachment_ids")
