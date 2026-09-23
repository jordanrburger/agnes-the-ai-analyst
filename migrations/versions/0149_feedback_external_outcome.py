"""chat_message_feedback: external outcomes beside human thumbs

Session analysis could only learn whether a conversation succeeded from a
person's thumb, a recorded error, or the transcript. An autonomous agent's
run has a better signal that arrives days later: what became of its work — a
pull request merged, closed unmerged, reverted. The agent-runs outcome
endpoint (``POST /api/v1/agents/{slug}/runs/{run_id}/outcome``) records it as
a feedback row on the run's last turn, and this migration is what lets such a
row be told apart from a thumb:

* ``source`` — ``'user'`` (a person; every existing row, and the default) or
  ``'external_outcome'``. The reconcile ladder puts the two on different
  rungs (human thumb first, external outcome second), so the distinction is
  load-bearing, not a label. A CHECK keeps the vocabulary closed.
* ``external_ref`` — the outcome's reference (the pull request URL), NULL for
  a thumb.

No new unique key: an external row's ``user_id`` is ``external:<kind>``, so
the existing ``(turn_id, user_id)`` constraint already makes a re-report of
the same outcome kind an UPDATE rather than a second row — which is exactly
the endpoint's idempotency contract.

PG-ONLY (A3 PG-first ratchet): ``chat_message_feedback`` is a Postgres-only
table, so there is no ``src/db.py`` ladder step and ``SCHEMA_VERSION`` does
not move.

Revision ID: 0149_feedback_external_outcome
Revises: 0148_agent_execution_profiles
Create Date: 2026-09-23
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0149_feedback_external_outcome"
down_revision: str | None = "0148_agent_execution_profiles"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_CHECK_NAME = "ck_chat_message_feedback_source"


def upgrade() -> None:
    op.add_column(
        "chat_message_feedback",
        sa.Column("source", sa.String(), nullable=False, server_default=sa.text("'user'")),
    )
    op.add_column("chat_message_feedback", sa.Column("external_ref", sa.Text(), nullable=True))
    op.create_check_constraint(
        _CHECK_NAME,
        "chat_message_feedback",
        "source IN ('user', 'external_outcome')",
    )


def downgrade() -> None:
    # Downgrading loses the distinction, so an external outcome would read as
    # a person's thumb afterwards — drop those rows rather than relabel them.
    op.execute("DELETE FROM chat_message_feedback WHERE source <> 'user'")
    op.drop_constraint(_CHECK_NAME, "chat_message_feedback", type_="check")
    op.drop_column("chat_message_feedback", "external_ref")
    op.drop_column("chat_message_feedback", "source")
