"""artifacts — feedback (one long Markdown contribution to one version).

``artifact_feedback`` holds document-level feedback: a reader (or a guest
with an open invitation) sends ONE Markdown body about one version of an
artifact — not a version, not an anchored comment. The owner (or a manager)
later marks it ``addressed`` in the version that incorporated it, or
``dismissed``; the submitter may withdraw their own open feedback (it is
recorded as ``dismissed`` with a note, never deleted).

``author_label`` is the author's display name AT SUBMIT TIME, so a list read
by a reader-host link holder never needs the raw user id, and a renamed or
deleted account does not rewrite who said what.

The publication FK cascades (purging an artifact drops its feedback); the
author ids carry no FK, same as the comment tables — a guest id is an
invitation id and an account can be deleted without erasing its feedback.

PG-ONLY (A3 PG-first ratchet): Alembic is the only schema step, no
``_vN_to_v(N+1)`` in ``src/db.py``.

Revision ID: 0127_artifact_feedback
Revises: 0126_artifact_summaries
Create Date: 2026-09-23
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0127_artifact_feedback"
down_revision: str | None = "0126_artifact_summaries"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_TABLE = "artifact_feedback"
_INDEX = "ix_artifact_feedback_pub_status_created"


def upgrade() -> None:
    bind = op.get_bind()
    if _TABLE in set(sa.inspect(bind).get_table_names()):
        return
    op.create_table(
        _TABLE,
        sa.Column("id", sa.String(), primary_key=True),
        sa.Column("publication_id", sa.String(), sa.ForeignKey("publications.id", ondelete="CASCADE"), nullable=False),
        sa.Column("version_number", sa.Integer(), nullable=False),
        sa.Column("author_user_id", sa.String(), nullable=True),
        sa.Column("author_guest_id", sa.String(), nullable=True),
        sa.Column("author_label", sa.Text(), nullable=False),
        sa.Column("title", sa.Text(), nullable=True),
        sa.Column("body_markdown", sa.Text(), nullable=False),
        sa.Column("status", sa.String(), nullable=False, server_default=sa.text("'open'")),
        sa.Column("addressed_in_version", sa.Integer(), nullable=True),
        sa.Column("status_note", sa.Text(), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")
        ),
        sa.CheckConstraint("status IN ('open', 'addressed', 'dismissed')", name="ck_artifact_feedback_status"),
        sa.CheckConstraint(
            "author_user_id IS NOT NULL OR author_guest_id IS NOT NULL", name="ck_artifact_feedback_author"
        ),
        sa.CheckConstraint(
            "(status = 'addressed') = (addressed_in_version IS NOT NULL)", name="ck_artifact_feedback_addressed"
        ),
    )
    # The one read shape: "this artifact's feedback, optionally only the open
    # ones, newest first".
    op.create_index(_INDEX, _TABLE, ["publication_id", "status", "created_at"])


def downgrade() -> None:
    bind = op.get_bind()
    if _TABLE in set(sa.inspect(bind).get_table_names()):
        op.drop_index(_INDEX, table_name=_TABLE)
        op.drop_table(_TABLE)
