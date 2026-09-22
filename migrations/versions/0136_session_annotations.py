"""What a human decided about a session: tags, a note, review state, a rating

The sessions browser could say what a session DID (counters) and what a model
concluded about it (`session_facets`). Nothing carried a person's own reading
of it, so a review — "looked at this, it's fine", "tagged billing, ask Dana"
— lived in memory or in Slack, and the next person started from scratch.

One row per session keyed on `usage_session_summary.session_file`, deliberately
without a foreign key: an annotation is allowed to outlive the summary row a
retention prune removes, because losing a reviewer's note to re-ingest would be
worse than an orphan nobody reads.

PG-ONLY (A3 PG-first ratchet): no ``src/db.py`` ladder step, no DuckDB
sibling. ``SCHEMA_VERSION`` does not move.

Revision ID: 0136_session_annotations
Revises: 0135_issue_comment_support_kind
Create Date: 2026-09-21
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0136_session_annotations"
down_revision: str | None = "0135_issue_comment_support_kind"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "session_annotations",
        sa.Column("session_file", sa.String(), nullable=False),
        sa.Column("tags", sa.JSON(), nullable=True),
        sa.Column("note", sa.Text(), nullable=True),
        sa.Column("review_state", sa.String(), nullable=True),
        sa.Column("rating", sa.String(), nullable=True),
        sa.Column("updated_by", sa.String(), nullable=True),
        sa.Column("updated_by_email", sa.String(), nullable=True),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("session_file"),
    )
    # The review queue's own read: "what still needs a look", newest first.
    op.create_index(
        "idx_session_annotations_review",
        "session_annotations",
        ["review_state", "updated_at"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index("idx_session_annotations_review", table_name="session_annotations")
    op.drop_table("session_annotations")
