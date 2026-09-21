"""``chat_messages.client_msg_id`` — the submit id the web client sent a user
message under (TEAG-126, Devin Review on #2701, rounds 6 and 9).

A tab that loses its socket while a submit is in flight asks the server what
it persisted after the last row it had seen. Matching those rows by text
alone mistook another tab's identical prompt (same user, same conversation)
for this tab's, and the lost one was never restored. Storing the id makes
that reconciliation exact; a row without one — written by an older server,
or by a surface that has no client id (Slack, the agent API) — still falls
back to text.

The partial unique index is what makes "a resend never lands twice" durable:
the coordination claim that guards a submit id lives one hour and the
process-local cache behind it holds 2 048 entries, while a "Not sent" bubble
stays actionable for as long as the tab is open — a Resend after both had
forgotten the id used to insert a second row and start a second turn. Rows
without an id (NULL) are outside the index, so nothing changes for Slack, the
agent API or an older web client.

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
    op.create_index(
        "uq_chat_messages_session_client_msg_id",
        "chat_messages",
        ["session_id", "client_msg_id"],
        unique=True,
        postgresql_where=sa.text("client_msg_id IS NOT NULL"),
    )


def downgrade() -> None:
    op.drop_index("uq_chat_messages_session_client_msg_id", table_name="chat_messages")
    op.drop_column("chat_messages", "client_msg_id")
