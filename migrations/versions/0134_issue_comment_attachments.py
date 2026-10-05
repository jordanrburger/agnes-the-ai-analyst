"""``issue_comment_attachments`` — the files that came with a synced comment.

A support agent who replies with a screenshot used to reach the reporter as
the literal word ``[image]`` with nothing saying an attachment had existed,
while the reporter's own screenshot travelled the other way intact. This is
the table that closes that asymmetry: the tracker push names each file as a
REF (id, filename, media type, size) and the bytes are fetched afterwards,
once, and stored beside the report — never proxied on every view, and never
carried on the push itself, where a thread with three screenshots would blow
the body limit.

Three columns encode the whole lifecycle, and the shape is deliberately the
one ``issue_reports`` already uses for its outbound send:

* ``stored_path`` NULL means the bytes are not here yet. **Its absence is the
  fetch queue** — exactly as the absence of ``external_key`` is the send
  queue — so a transient failure needs no flag and no cleanup: the next tick
  simply tries again, and the tracker's fetch operation is idempotent.
* ``fetch_error`` is for the genuinely non-retryable only (a file past the
  tracker's response ceiling, a file deleted over there). Set it on a blip
  and that attachment is stranded for ever.
* ``next_attempt_at`` + ``attempts`` keep a wedged prefix from starving the
  queue, the same starvation migration ``0126`` fixed for reports: the window
  is ``ORDER BY next_attempt_at LIMIT n``, so without it a handful of
  permanently failing rows occupy every future batch.

The unique index is per COMMENT rather than per issue, because one file can
legitimately be referenced by two comments (an agent quoting their own
earlier screenshot).

**It backstops a duplicate inside ONE payload, not a re-push.** A re-pushed
snapshot cannot reach it: a comment already held is skipped before the
attachment loop runs, and two concurrent pushes mint different comment ids,
so ``uq_issue_comments_external_id`` fires first. What is left is a sender
naming the same file twice on one comment, which ``app/api/support.py``
refuses at parse so the caller is told which payload was wrong; this is the
database saying so as well, for any path that ever bypasses it.

PG-ONLY (A3 PG-first ratchet — ``CLAUDE.md`` -> "Dual-backend discipline"):
a NEW app-state table, so Alembic only, no ``src/db.py`` ladder step and no
DuckDB repository sibling.

Revision ID: 0134_issue_comment_attachments
Revises: 0133_chat_messages_client_msg_id
Create Date: 2026-09-22
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0134_issue_comment_attachments"
down_revision: str | Sequence[str] | None = "0133_chat_messages_client_msg_id"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "issue_comment_attachments",
        sa.Column("id", sa.String(), primary_key=True),
        sa.Column(
            "comment_id",
            sa.String(),
            sa.ForeignKey("issue_comments.id", ondelete="CASCADE"),
            nullable=False,
        ),
        # Denormalized from the comment so the serve route can authorize with
        # the report it has already read, rather than joining back through
        # the thread on every image the page loads.
        sa.Column(
            "issue_id",
            sa.String(),
            sa.ForeignKey("issue_reports.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("external_attachment_id", sa.Text(), nullable=False),
        sa.Column("filename", sa.Text(), nullable=False),
        sa.Column("media_type", sa.Text(), nullable=False),
        sa.Column("size_bytes", sa.BigInteger(), nullable=False),
        sa.Column("stored_path", sa.Text(), nullable=True),
        sa.Column("fetch_error", sa.Text(), nullable=True),
        sa.Column(
            "next_attempt_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("CURRENT_TIMESTAMP"),
        ),
        sa.Column("attempts", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("CURRENT_TIMESTAMP"),
        ),
    )
    op.create_index(
        "uq_issue_comment_attachments_ref",
        "issue_comment_attachments",
        ["comment_id", "external_attachment_id"],
        unique=True,
    )
    # The fetch queue. Partial for the same reason the send queue's index is:
    # a row leaves the pending set permanently once its bytes land or it is
    # stamped, so the indexed subset stays small while the table grows.
    op.create_index(
        "idx_issue_comment_attachments_pending",
        "issue_comment_attachments",
        ["next_attempt_at", "created_at"],
        postgresql_where=sa.text("stored_path IS NULL AND fetch_error IS NULL"),
    )
    # How the serve route finds one file: the report it just authorized, plus
    # the id in the URL.
    op.create_index(
        "idx_issue_comment_attachments_lookup",
        "issue_comment_attachments",
        ["issue_id", "external_attachment_id"],
    )


def downgrade() -> None:
    op.drop_index("idx_issue_comment_attachments_lookup", table_name="issue_comment_attachments")
    op.drop_index("idx_issue_comment_attachments_pending", table_name="issue_comment_attachments")
    op.drop_index("uq_issue_comment_attachments_ref", table_name="issue_comment_attachments")
    op.drop_table("issue_comment_attachments")
