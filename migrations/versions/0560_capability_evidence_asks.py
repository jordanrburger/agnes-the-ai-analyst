"""The piece of work each Capability evidence ask is about, so an open ask stays answerable.

Revision ID: 0560_capability_evidence_asks
Revises: 0559_users_lower_email_index
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0560_capability_evidence_asks"
down_revision: str | None = "0559_users_lower_email_index"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE capability_evidence_asks (
            id varchar PRIMARY KEY,
            evidence_key varchar NOT NULL UNIQUE,
            receiver_user_id varchar NOT NULL REFERENCES users (id) ON DELETE CASCADE,
            holder_kind varchar NOT NULL,
            holder_id varchar NOT NULL,
            kind varchar NOT NULL,
            ref varchar(200) NOT NULL,
            occurred_at timestamptz NOT NULL,
            thread_id varchar,
            asked_at timestamptz NOT NULL DEFAULT now()
        )
        """
    )
    op.execute(
        "CREATE INDEX ix_capability_evidence_asks_receiver ON capability_evidence_asks (receiver_user_id, asked_at)"
    )


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS capability_evidence_asks")
