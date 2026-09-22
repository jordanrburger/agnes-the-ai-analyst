"""chat_sessions: remember which builder a session belongs to

An authoring profile (the agent builder and its siblings) was spawn-time only
— an in-memory map plus a shared-KV entry read once at spawn — so nothing on
the row said a conversation was a builder's. Two consequences, both reported
from a live instance:

Every builder conversation landed in the user's chat rail beside their real
ones, four "Agent builder · Untitled" rows for four drafts, indistinguishable
downstream (the chat-corpus facet extractor reads ``chat_sessions`` with no
exclusion, so a builder session is billed an LLM call like a conversation).

And the conversation could not be found again. The page reused a session only
while its own JavaScript state lived; reopening the draft started a fresh
session, leaving the previous transcript reachable only from the rail — the
one place it was noise rather than history.

``profile`` is the slug the session was created with, ``profile_subject_id``
what it is authoring (today the ``agents.id`` the builder is editing). Both
NULL for an ordinary conversation, which is the overwhelming majority of rows
and the reason neither is indexed: the rail's own predicate is
``user_email``-first (idx_chat_sessions_user), and the lookup this enables is
one row by owner + profile + subject.

PG-only under the A3 ratchet: no ``src/db.py`` step, no DuckDB sibling. On the
frozen DuckDB app-state backend both read back as NULL and the behaviour is
exactly what it is today — the rail shows builder sessions and the builder
opens a fresh one. Degraded, never broken.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision: str = "0137_chat_sessions_profile"
down_revision: str | None = "0136_session_facets_llm_failure"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("chat_sessions", sa.Column("profile", sa.String(), nullable=True))
    op.add_column("chat_sessions", sa.Column("profile_subject_id", sa.String(), nullable=True))


def downgrade() -> None:
    op.drop_column("chat_sessions", "profile_subject_id")
    op.drop_column("chat_sessions", "profile")
