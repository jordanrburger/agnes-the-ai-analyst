"""``chat_messages.client_msg_id`` — the submit id the web client sent a user
message under (TEAG-126, Devin Review on #2701, round 6).

A tab that loses its socket while a submit is in flight asks the server what
it persisted after the last row it had seen. Matching those rows by text
alone mistook another tab's identical prompt (same user, same conversation)
for this tab's, and the lost one was never restored. Storing the id makes
that reconciliation exact; a row without one — written by an older server,
or by a surface that has no client id (Slack, the agent API) — still falls
back to text.

PG-ONLY (A3 PG-first ratchet — ``CLAUDE.md`` -> "Dual-backend discipline"):
a schema CHANGE on an existing frozen pair, Alembic-only, no matching
``_vN_to_v(N+1)`` step; the DuckDB sibling accepts the keyword and drops it
(the ``turn_id`` / cache-token precedent, migrations ``0117`` / ``0092``).

Revision ID: 0133_chat_messages_client_msg_id
Revises: 0132_merge_dpkg_issue_extkey
Create Date: 2026-09-21
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0133_chat_messages_client_msg_id"
down_revision: str | Sequence[str] | None = "0132_merge_dpkg_issue_extkey"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("chat_messages", sa.Column("client_msg_id", sa.String(), nullable=True))


def downgrade() -> None:
    op.drop_column("chat_messages", "client_msg_id")
