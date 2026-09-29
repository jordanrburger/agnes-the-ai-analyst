"""chat_sessions: the server-owned binding of a companion conversation.

An ``artifact-companion`` session (Ask Agnes phase 2, spec §5.4) is bound
at creation to ONE artifact reference, ONE published version and the agent
pinned on the artifact at that moment. ``profile_subject_id`` (0145) holds
only the bare reference — enough for the rail exclusion and the "find my
conversation again" lookup, not enough to refuse a turn once the version is
gone or the pin has moved. ``profile_context`` is that binding as JSON:
``{"artifact_id": <reference as given>, "version": <int>, "agent_id":
<pin or null>}``. Nothing else — no rendered prompt, no grant, no cached
authorization — so the row can never stand in for the per-turn re-check that
reads the live artifact and agent.

Server-owned: the client sends only ``{artifact_id, version}``; the server
resolves ``latest`` once and derives the pin from the same artifact snapshot,
then stores the tuple. A stored ``latest`` is never re-resolved, and a missing
or malformed binding refuses the session rather than being rebuilt from the
artifact's current settings.

PG-ONLY under the A3 ratchet: no ``src/db.py`` step, no DuckDB sibling. On
the frozen DuckDB app-state backend the persistence facade refuses to store a
binding at all (typed ``RequiresPostgresBackend`` → 501), so a companion
session cannot exist there half-bound.

Revision ID: 0171_chat_profile_context
Revises: 0170_artifact_chat
Create Date: 2026-09-28
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision: str = "0171_chat_profile_context"
down_revision: str | None = "0170_artifact_chat"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    bind = op.get_bind()
    insp = sa.inspect(bind)
    if "chat_sessions" not in set(insp.get_table_names()):
        return
    existing = {c["name"] for c in insp.get_columns("chat_sessions")}
    if "profile_context" not in existing:
        op.add_column("chat_sessions", sa.Column("profile_context", JSONB(), nullable=True))


def downgrade() -> None:
    bind = op.get_bind()
    insp = sa.inspect(bind)
    if "chat_sessions" not in set(insp.get_table_names()):
        return
    existing = {c["name"] for c in insp.get_columns("chat_sessions")}
    if "profile_context" in existing:
        op.drop_column("chat_sessions", "profile_context")
