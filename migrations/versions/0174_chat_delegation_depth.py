"""chat_sessions: persist the delegation depth of a session

The depth-1 agent-delegation limit ("an agent you were delegated to cannot
itself delegate") was enforced from a field that lived only on the in-memory
LiveSession, set once when the delegating gateway first spawned the child.
Every other way a LiveSession is built — a resume after a restart or deploy,
a cross-gateway takeover, a fresh spawn after the runner was reaped — started
at depth 0, so a delegate child the caller kept talking to could delegate
again. The depth now lives on the row, written when the child is created, and
every rebuild reads it back.

Backfill: existing rows get 0, except an agent-API session (``surface =
'api'`` with an ``agent_id``) — the only kind a delegation creates — whose
depth is unknowable after the fact and is left NULL. The guard treats NULL as
"may not delegate" (fail closed), so such a pre-existing conversation loses
delegation rather than possibly regaining a second hop. New sessions carry an
explicit value; inserts that do not name the column (co-session forks) get the
server default 0.

PG-only under the A3 ratchet: no ``src/db.py`` step, no DuckDB sibling. On the
frozen DuckDB app-state backend the value reads back as NULL and the manager
keeps it in-process for sessions it created itself; any other agent-API session
there is refused delegation, by the same rule as this backfill.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision: str = "0174_chat_delegation_depth"
down_revision: str | None = "0173_artifact_reader_menu_hidden"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "chat_sessions",
        sa.Column("delegation_depth", sa.Integer(), server_default=sa.text("0"), nullable=True),
    )
    op.execute("UPDATE chat_sessions SET delegation_depth = NULL WHERE surface = 'api' AND agent_id IS NOT NULL")


def downgrade() -> None:
    op.drop_column("chat_sessions", "delegation_depth")
