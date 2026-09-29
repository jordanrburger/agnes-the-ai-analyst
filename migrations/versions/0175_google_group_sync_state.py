"""``google_group_sync_state`` — when each user's Workspace groups were last synced.

A user's ``source='google_sync'`` memberships used to be refreshed only at
Google sign-in (sessions last 30 days) and by the on-denial self-heal, so a
Workspace change — including a removal, which never produces a denial — could
take up to a month to reach Agnes. ``app/auth/group_resync.py`` now resyncs a
user in the background once their last attempt is older than 15 minutes; this
table is the persisted, replica-shared clock that decision reads.

One row per user. ``attempted_at`` is stamped on every attempt whatever the
outcome (it is also the claim that keeps two replicas from calling the Admin
SDK for the same user at once); ``synced_at`` only when the sync applied;
``applied_fetch_at`` records when the fetch behind the applied snapshot
started, so a slower, older fetch cannot overwrite a newer snapshot.
Deleting the row is harmless: the next request simply resyncs. Deleting the
user deletes the row (``ON DELETE CASCADE``).

PG-ONLY (A3 PG-first ratchet — ``CLAUDE.md`` -> "Dual-backend discipline"):
no ``src/db.py`` step, no DuckDB repository sibling. On the DuckDB backend the
background resync is a no-op and the self-heal keeps its in-process cooldown.

Revision ID: 0175_google_group_sync_state
Revises: 0174_process_restart_requests
Create Date: 2026-09-25
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0175_google_group_sync_state"
down_revision: str | Sequence[str] | None = "0174_process_restart_requests"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "google_group_sync_state",
        sa.Column("user_id", sa.String(), sa.ForeignKey("users.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("attempted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("synced_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_outcome", sa.String(), nullable=True),
        # When the fetch behind the snapshot currently in user_group_members
        # started (DB clock). A write whose fetch started earlier is refused,
        # so an older Admin SDK answer can never overwrite a newer one.
        sa.Column("applied_fetch_at", sa.DateTime(timezone=True), nullable=True),
        # Set only by a Google OAuth sign-in: the provenance the request-path
        # resync requires. The explicit refresh endpoint writes rows too, so a
        # row on its own proves nothing.
        sa.Column("google_sign_in", sa.Boolean(), nullable=False, server_default=sa.text("FALSE")),
    )


def downgrade() -> None:
    op.drop_table("google_group_sync_state")
