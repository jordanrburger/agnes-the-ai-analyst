"""``agent_artifacts.turn_id`` — which turn produced a harvested file.

A harvested file was attributed to a session but never to the turn that
made it, so a chat reload had no server-side data to re-attach a file chip
to the message that produced it (it appeared only in the side "Session
files" drawer). This is the missing link: the id of the turn the harvest
ran for, carried on every row that batch writes, so the message-history API
can group a session's files by `turn_id` and hand each assistant message
back the ones it produced.

Same shape as `chat_messages.turn_id` (`migrations/versions/0117_llm_
observability.py`): nullable, no backfill for rows written before this
column existed.

PG-ONLY (A3 PG-first ratchet — see `CLAUDE.md` -> "Dual-backend
discipline"): `agent_artifacts` is a frozen pre-A3 DuckDB<->Postgres pair
(`src/repositories/agent_artifacts.py` / `src/repositories/agent_
artifacts_pg.py`), and the freeze does not care whether the table predates
the ratchet — a genuine schema change on an existing pair is still
Alembic-only, no matching `_vN_to_v(N+1)` step in `src/db.py`.
`src/models/agents.py`'s `AgentArtifact` (`Base.metadata`) gains the
matching column so `test_alembic_roundtrip.py` stays green.

Revision ID: 0180_agent_artifacts_turn_id
Revises: 0179_agent_runs_attention_tool
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision: str = "0180_agent_artifacts_turn_id"
down_revision: str | None = "0179_agent_runs_attention_tool"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("agent_artifacts", sa.Column("turn_id", sa.String(), nullable=True))


def downgrade() -> None:
    op.drop_column("agent_artifacts", "turn_id")
