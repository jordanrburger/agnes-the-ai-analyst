"""``support``, the third comment author kind: backfill, and widen the queue index

Three parties share a comment thread, not two. ``reporter`` filed the report.
``admin`` is an administrator of THIS instance, who on a customer-run instance
is the customer's own staff. ``support`` is whoever answers on the support
tracker. One word for the last two badged a tracker agent's reply **Admin** to
a reporter who has no account on anything that person administers, and it is
about to get worse in the other direction: this release also lets an admin's
own reply reach the tracker, so the two stop being distinguishable by where
they came from.

**The backfill's discriminator is sound exactly once, which is here.** A row
that is ``author_kind = 'admin'`` with an ``external_comment_id`` and no
``author_id`` can only be a tracker agent's comment synced in, because until
this release nothing written locally was ever sent. The moment the code in
this release runs, a locally written admin comment gets an
``external_comment_id`` too and the same test starts lying. Migrations run
before the app serves, so this reads the column while it still means one
thing. The same expression was **rejected** as a runtime badge rule for
precisely the reason it is safe as a one-time one.

**The index.** ``idx_issue_comments_send_pending`` was partial on
``author_kind = 'reporter'``, and the outbound queue now reads
``IN ('reporter', 'admin')``. A predicate narrower than the query no longer
serves it, so it is rebuilt to match. The literal is written out in both the
predicate and the query (``issue_reports_pg.list_pending_comments``,
``oldest_pending_comment_id``) rather than interpolated from
``OUTBOUND_AUTHOR_KINDS``, because the planner proves a query predicate
implies an index predicate only for literals it can read. That is the same
convention migration 0125 set.

What it keeps: a kind outside the predicate is excluded from the outbound
queue for free. It used to be `admin` that this bought; now it is `support`,
which is the one kind that must never be pushed back to the tracker it came
from.

No column changes. One index rebuild and one UPDATE, which writes only the
rows it relabels but reads the table to find them: nothing indexes
``author_kind`` outside a partial predicate that excludes exactly these rows.
It is one pass over a table that holds one instance's support conversation.

PG-ONLY (A3 PG-first ratchet — ``CLAUDE.md`` -> "Dual-backend discipline"):
``issue_comments`` is a PG-only table, so no ``src/db.py`` ladder step and no
DuckDB sibling. ``SCHEMA_VERSION`` does not move.

Revision ID: 0135_issue_comment_support_kind
Revises: 0134_issue_comment_attachments
Create Date: 2026-09-22
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0135_issue_comment_support_kind"
down_revision: str | None = "0134_issue_comment_attachments"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_INDEX = "idx_issue_comments_send_pending"
_COLUMNS = ["issue_id", "created_at", "id", "next_attempt_at"]
_OLD_PREDICATE = "author_kind = 'reporter' AND external_comment_id IS NULL AND external_error IS NULL"
_NEW_PREDICATE = (
    "author_kind IN ('reporter', 'admin') AND external_comment_id IS NULL AND external_error IS NULL"
)

#: Synced from the tracker, and only that. `author_id IS NULL` is what makes
#: it exact rather than merely likely: every locally written comment carries
#: the author's user id, and `apply_external_change` inserts NULL for it.
_BACKFILL = sa.text(
    """
    UPDATE issue_comments
       SET author_kind = 'support'
     WHERE author_kind = 'admin'
       AND external_comment_id IS NOT NULL
       AND author_id IS NULL
    """
)

#: The exact inverse, and it stays exact: a `support` row can only have got
#: there by arriving from the tracker, whichever release wrote it.
_UNDO = sa.text(
    """
    UPDATE issue_comments
       SET author_kind = 'admin'
     WHERE author_kind = 'support'
    """
)


def _create(predicate: str) -> None:
    """Build the queue index on one predicate.

    One function for both directions so the column list and the uniqueness
    flag cannot drift between them. The predicate is the only thing that
    differs, and it is the only thing either caller passes.
    """
    op.create_index(
        _INDEX,
        "issue_comments",
        _COLUMNS,
        unique=False,
        postgresql_where=sa.text(predicate),
    )


def upgrade() -> None:
    _relabel(_BACKFILL, _NEW_PREDICATE)


def downgrade() -> None:
    # Back to the two kinds the older code knows. It re-creates the badge this
    # migration fixed, which is what downgrading to that code means.
    _relabel(_UNDO, _OLD_PREDICATE)


def _relabel(statement: sa.TextClause, predicate: str) -> None:
    """Drop the index, rewrite the kinds, build the index back.

    **The index goes first, and that ordering is the point.** ``author_kind``
    is in the index's predicate, and Postgres counts a predicate column in the
    attribute set that blocks a HOT update, so every relabelled row would
    re-insert into all four of this table's indexes while the index stood.
    Dropping first leaves ``author_kind`` indexed nowhere for the duration and
    makes the rewrite HOT-eligible. Alembic wraps the whole step in one
    transaction, so nothing can observe the gap.
    """
    op.drop_index(_INDEX, table_name="issue_comments")
    op.execute(statement)
    _create(predicate)
