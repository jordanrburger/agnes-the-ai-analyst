from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0243_chat_durable_turns"
down_revision: str | None = "0242_share_requests_owner_seen"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "chat_owner",
        sa.Column("chat_id", sa.String(), nullable=False),
        sa.Column("owner_gateway", sa.String(), nullable=False),
        sa.Column("generation", sa.BigInteger(), server_default=sa.text("1"), nullable=False),
        sa.Column("lease_expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("quiesce_generation", sa.BigInteger(), nullable=True),
        sa.Column("quiesce_sandbox_id", sa.String(), nullable=True),
        sa.Column("quiesce_started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(["chat_id"], ["chat_sessions.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("chat_id"),
    )
    op.create_table(
        "chat_turns",
        sa.Column("chat_id", sa.String(), nullable=False),
        sa.Column("turn_id", sa.String(), nullable=False),
        sa.Column("seq", sa.BigInteger(), nullable=False),
        sa.Column("generation", sa.BigInteger(), nullable=False),
        sa.Column("sandbox_id", sa.String(), nullable=True),
        sa.Column("user_email", sa.String(), nullable=False),
        sa.Column("exec_state", sa.String(), server_default=sa.text("'reserved'"), nullable=False),
        sa.Column("exec_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("outcome", sa.String(), nullable=True),
        sa.Column("outcome_reason", sa.String(), nullable=True),
        sa.Column("outcome_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("assistant_message_id", sa.String(), nullable=True),
        sa.Column("evidence", sa.String(), server_default=sa.text("'unknown'"), nullable=False),
        sa.Column("evidence_source", sa.String(), nullable=True),
        sa.Column("evidence_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(["chat_id"], ["chat_sessions.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("chat_id", "turn_id"),
        sa.CheckConstraint(
            "exec_state IN ('reserved', 'delivered', 'ambiguous', 'ended', 'quiesced')",
            name="ck_chat_turns_exec_state",
        ),
        sa.CheckConstraint(
            "evidence IN ('unknown', 'unverified', 'verified')",
            name="ck_chat_turns_evidence",
        ),
    )
    op.create_index("idx_chat_turns_chat_seq", "chat_turns", ["chat_id", "seq"], unique=False)
    op.create_index(
        "idx_chat_turns_open",
        "chat_turns",
        ["chat_id", "seq"],
        unique=False,
        postgresql_where=sa.text("exec_state IN ('reserved', 'delivered', 'ambiguous')"),
    )


def downgrade() -> None:
    op.drop_index("idx_chat_turns_open", table_name="chat_turns")
    op.drop_index("idx_chat_turns_chat_seq", table_name="chat_turns")
    op.drop_table("chat_turns")
    op.drop_table("chat_owner")
