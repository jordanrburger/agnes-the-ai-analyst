"""chat_message_feedback.session_id FK → chat_sessions.id ON DELETE CASCADE

The permanent delete removes the session row and then, in the same
transaction, deletes that session's feedback by hand. Under READ COMMITTED
those are two statements against two snapshots: a feedback write that had
already passed its own session check can commit in between, and nothing
rejected the insert — leaving a rating and a free-text comment attached to a
conversation that no longer exists (Devin Review on #2529, round 20).

The database is the only place that can refuse such a row, so the missing
constraint becomes a real foreign key with ``ON DELETE CASCADE``: a late
insert for a deleted session now fails, and the explicit child delete in
``ChatSessionPgRepository.hard_delete_session`` becomes belt-and-braces
rather than the whole guarantee. ``chat_messages`` and
``chat_session_participants`` have carried exactly this constraint since
migrations 0015 / 0017; this table simply never got one.

Orphans first: a row whose ``session_id`` names no session cannot satisfy
the constraint, and any that already exist are precisely the ones this
migration exists to stop being created. They are deleted rather than
re-parented — there is nothing to re-parent them to.

PG-ONLY (A3 PG-first ratchet — ``CLAUDE.md`` → "Dual-backend discipline"):
Alembic-only, no ``_vN_to_v(N+1)`` step in ``src/db.py``. The DuckDB sibling
has no ``chat_message_feedback`` table at all (the feedback endpoint is
Postgres-only and answers a typed 501 on that backend), so there is no
DuckDB half to keep in step — while the DuckDB delete still removes any such
rows explicitly, inside its own lifecycle-locked sequence, if a future build
ever adds them.

Revision ID: 0130_chat_feedback_session_fk
Revises: 0129_sync_state_key_kind
Create Date: 2026-09-19
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0130_chat_feedback_session_fk"
down_revision: str | Sequence[str] | None = "0129_sync_state_key_kind"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_FK_NAME = "fk_chat_message_feedback_session"


def upgrade() -> None:
    bind = op.get_bind()
    existing = {fk["name"] for fk in op.get_context().dialect.get_foreign_keys(bind, "chat_message_feedback")}
    if _FK_NAME in existing:
        return
    op.execute(
        "DELETE FROM chat_message_feedback f "
        "WHERE NOT EXISTS (SELECT 1 FROM chat_sessions s WHERE s.id = f.session_id)"
    )
    op.create_foreign_key(
        _FK_NAME,
        "chat_message_feedback",
        "chat_sessions",
        ["session_id"],
        ["id"],
        ondelete="CASCADE",
    )


def downgrade() -> None:
    op.drop_constraint(_FK_NAME, "chat_message_feedback", type_="foreignkey")
