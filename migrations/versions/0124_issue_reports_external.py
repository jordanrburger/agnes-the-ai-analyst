"""issue_reports/issue_comments external-tracker mirror columns

An instance can mirror its issue reports to a configured external tracker
and apply that tracker's changes back (``POST /api/support/changes``). These
columns are the local half of that: what was filed where, what came back,
and what failed in a way retrying cannot fix.

Deliberately vendor-neutral (``CONTRIBUTING.md`` -> "Vendor-agnostic public
repo"): ``external_*``, never a product name. An instance with no tracker
configured leaves every one of them NULL for ever and the feature is simply
absent.

Two columns here are load-bearing in a way their names do not advertise:

``external_updated_at`` is the ordering fence, and it exists SEPARATELY from
``updated_at`` because the two measure different clocks. ``updated_at`` is
bumped by every local write (``IssueReportsPgRepository._update``,
``add_comment``, ``resolve``), so it reflects this instance's activity. The
fence has to compare the external tracker's own timestamp against the last
external timestamp applied; reusing ``updated_at`` would mean the first
local comment made it newer than every subsequent snapshot and every
inbound change was ignored from then on. The sender keeps no state to order
its own pushes with, so the receiver is the only side that can.

``external_comment_id`` is both the echo guard and the deduplication key.
The inbound payload carries the FULL external thread, not a delta, which is
what makes it self-healing; the receiver skips ids it already holds. That
read and the insert are two steps, so the partial unique index below makes
the deduplication total under concurrent pushes rather than merely likely.
It is partial because a locally authored comment has no external id, and
several such NULLs on one issue are the ordinary case.

PG-ONLY (A3 PG-first ratchet): no ``src/db.py`` ladder step, no DuckDB
sibling. ``SCHEMA_VERSION`` does not move.

Revision ID: 0124_issue_reports_external
Revises: 0123_knowledge_item_follow_ups
Create Date: 2026-09-17
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0124_issue_reports_external"
down_revision: str | None = "0123_knowledge_item_follow_ups"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

#: Every column is nullable with no default, and that is the retry
#: mechanism rather than laziness: the ABSENCE of a delivery marker is the
#: queue. A report whose send failed leaves ``external_key`` NULL and the
#: next worker tick picks it up again, which is safe because the receiving
#: side keys idempotency on the Agnes id. ``external_error`` is reserved for
#: genuinely non-retryable failures and must stay clearable, or one
#: transient blip strands a report for ever.
_REPORT_COLUMNS: tuple[tuple[str, sa.types.TypeEngine], ...] = (
    # The tracker's own human-facing identifier for the filed item.
    ("external_key", sa.Text()),
    # When this instance successfully filed it. Distinct from created_at:
    # a report created before the instance's cutover is never filed at all.
    ("external_filed_at", sa.DateTime(timezone=True)),
    ("external_error", sa.Text()),
    # The tracker's classification AFTER triage. NULL means nobody has
    # classified it yet and renders as nothing, never as a default.
    ("external_category", sa.Text()),
    # The ordering fence. See the module docstring.
    ("external_updated_at", sa.DateTime(timezone=True)),
)

_COMMENT_COLUMNS: tuple[tuple[str, sa.types.TypeEngine], ...] = (
    ("external_comment_id", sa.Text()),
    ("external_error", sa.Text()),
    # Who wrote it, as the tracker names them. Agnes has only two author
    # kinds, so the kind decides which side of the conversation a comment
    # renders on and this carries the actual attribution. Without it a
    # synced reply shows no author at all: the page falls back to
    # author_email then author_id, and a synced comment has neither.
    ("author_display_name", sa.Text()),
)

_DEDUP_INDEX = "uq_issue_comments_external_id"


def upgrade() -> None:
    for name, type_ in _REPORT_COLUMNS:
        op.add_column("issue_reports", sa.Column(name, type_, nullable=True))
    for name, type_ in _COMMENT_COLUMNS:
        op.add_column("issue_comments", sa.Column(name, type_, nullable=True))

    op.create_index(
        _DEDUP_INDEX,
        "issue_comments",
        ["issue_id", "external_comment_id"],
        unique=True,
        postgresql_where=sa.text("external_comment_id IS NOT NULL"),
    )


def downgrade() -> None:
    op.drop_index(_DEDUP_INDEX, table_name="issue_comments")
    for name, _ in reversed(_COMMENT_COLUMNS):
        op.drop_column("issue_comments", name)
    for name, _ in reversed(_REPORT_COLUMNS):
        op.drop_column("issue_reports", name)
