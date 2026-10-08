"""``issue_comment_uploads`` — the files a REPORTER attaches to a comment.

The mirror image of ``0134``, and deliberately not the same table. Inbound,
the tracker names a file first and the bytes are fetched afterwards, so
``external_attachment_id`` is ``NOT NULL`` and ``stored_path IS NULL`` is the
fetch queue. Outbound the lifecycle is inverted: the bytes originate here and
land before the row exists, so ``stored_path`` is ``NOT NULL`` and the
absence of ``external_attachment_id`` is the **send** queue.

**The reason to split is the columns, not the indexes.** A ``direction``
column would give each partial index a single meaning again, so that is not
the argument; what does not survive is the pair of ``NOT NULL`` constraints,
which are ``NOT NULL`` in one direction and meaningless in the other. Merging
turns both into per-direction ``CHECK``s the database can no longer enforce
as simply, and puts ``AND direction = 'inbound'`` on every already-shipped
query in ``app/api/support.py`` and ``app/services/support_sender.py`` — a
clause that is invisible when it is missing.

The columns the SENDER reads (``external_attachment_id``, ``external_error``,
``next_attempt_at``, ``attempts``) are created here although nothing writes
them yet. They cost an empty column each and they are what makes step 3 a
code change rather than a second migration against a table that is already
carrying customer files.

**Retention is for the life of the report**, which is the one place this does
not mirror inbound. Inbound fetches once because the bytes live on the
tracker and it is authoritative; here Agnes is the only place they ever were,
so deleting after delivery would leave a broken image on the reporter's own
thread — the surface the feature exists to fill.

``issue_comments.attachments_expected`` is the other half, and it is on the
comment rather than on this table because it records something no row here
can: how many files the client SAID are coming. The uploads land on requests
the client cannot start until it holds the comment's 201, so a sender that
runs in that gap files the comment naming pictures the tracker does not have.
It is ``_screenshot_expected`` on ``issue_reports`` solved a second time for
the same reason, with the same deadline.

PG-ONLY (A3 PG-first ratchet — ``CLAUDE.md`` -> "Dual-backend discipline"):
a NEW app-state table and a column on a PG-only one, so Alembic only, no
``src/db.py`` ladder step and no DuckDB repository sibling.

Revision ID: 0137_issue_comment_uploads
Revises: 0136_session_facets_llm_failure
Create Date: 2026-09-22
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0137_issue_comment_uploads"
down_revision: str | Sequence[str] | None = "0136_session_facets_llm_failure"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "issue_comments",
        sa.Column("attachments_expected", sa.Integer(), nullable=False, server_default=sa.text("0")),
    )
    op.create_table(
        "issue_comment_uploads",
        sa.Column("id", sa.String(), primary_key=True),
        sa.Column(
            "comment_id",
            sa.String(),
            sa.ForeignKey("issue_comments.id", ondelete="CASCADE"),
            nullable=False,
        ),
        # Denormalized from the comment for the same reason 0134 gives: the
        # serve route authorizes with the report it has already read, rather
        # than joining back through the thread for every image on the page.
        sa.Column(
            "issue_id",
            sa.String(),
            sa.ForeignKey("issue_reports.id", ondelete="CASCADE"),
            nullable=False,
        ),
        # All three come from the browser, so all three are untrusted. The
        # filename is a column and never part of a path; the media type
        # decides only allowlist questions (served inline or as a download).
        sa.Column("filename", sa.Text(), nullable=False),
        sa.Column("media_type", sa.Text(), nullable=False),
        sa.Column("size_bytes", sa.BigInteger(), nullable=False),
        # NOT NULL, unlike inbound's: the row is written after the bytes land.
        sa.Column("stored_path", sa.Text(), nullable=False),
        # NULL until the tracker has it. **The absence is the send queue.**
        sa.Column("external_attachment_id", sa.Text(), nullable=True),
        sa.Column("external_error", sa.Text(), nullable=True),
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
    # **No send-queue index yet, deliberately.** The obvious one — partial on
    # ``external_attachment_id IS NULL AND external_error IS NULL``, ordered
    # by ``next_attempt_at`` — has no reader until step 3, and until something
    # sets ``external_attachment_id`` its predicate matches every row in the
    # table, so the "the indexed subset stays small" argument runs backwards:
    # it would be a second full index maintained on every upload and read by
    # nothing. The columns are here now because ALTERing a table that already
    # holds customer files is the expensive part; an index is not, because
    # ``CREATE INDEX CONCURRENTLY`` on a populated table is no rewrite. Step 3
    # creates it beside its first query.
    #
    # How the serve route finds one file: the report it just authorized, plus
    # the id in the URL.
    op.create_index("idx_issue_comment_uploads_lookup", "issue_comment_uploads", ["issue_id", "id"])
    # How the deferral counts what has landed for one comment.
    op.create_index("idx_issue_comment_uploads_comment", "issue_comment_uploads", ["comment_id"])
    # NO uniqueness beyond the primary key, deliberately: a reporter may
    # legitimately attach two files with the same name to one comment, and
    # the id is minted here rather than supplied.


def downgrade() -> None:
    op.drop_index("idx_issue_comment_uploads_comment", table_name="issue_comment_uploads")
    op.drop_index("idx_issue_comment_uploads_lookup", table_name="issue_comment_uploads")
    op.drop_table("issue_comment_uploads")
    op.drop_column("issue_comments", "attachments_expected")
