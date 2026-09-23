"""Named filter sets for the analyst-sessions browser

The sessions page carries ten filters and a window. The combinations an
operator returns to are few and specific, and re-deriving one from memory
every morning is how a review habit dies. This gives one a name.

Its own table rather than a scope encoded inside `user_observability_views`:
that table's `UNIQUE (user_id, name)` is one namespace, so a pre-existing
audit view named `sessions:Failed` and a sessions view named `Failed` would
be the same row and the second would silently replace the first. A scope is
a column, and a column there would need a `src/db.py` ladder step the A3
ratchet forbids.

PG-ONLY (A3 PG-first ratchet): no ``src/db.py`` ladder step, no DuckDB
sibling. ``SCHEMA_VERSION`` does not move.

Revision ID: 0139_session_saved_views
Revises: 0138_session_annotations
Create Date: 2026-09-22
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0139_session_saved_views"
down_revision: str | None = "0138_session_annotations"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "session_saved_views",
        sa.Column("id", sa.String(), nullable=False),
        sa.Column("user_id", sa.String(), nullable=False),
        sa.Column("name", sa.String(), nullable=False),
        sa.Column("query", sa.JSON(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id"),
        # Saving a name twice replaces it rather than growing a second copy
        # the dropdown cannot tell apart.
        sa.UniqueConstraint("user_id", "name", name="uq_session_saved_views_user_name"),
    )
    op.create_index(
        "idx_session_saved_views_user",
        "session_saved_views",
        ["user_id", "created_at"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index("idx_session_saved_views_user", table_name="session_saved_views")
    op.drop_table("session_saved_views")
