from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision: str = "0471_chat_early_admission"
down_revision: str | None = "0470_issue_comment_author_team"
branch_labels: None = None
depends_on: None = None


def upgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute("SET LOCAL statement_timeout = '120s'")
    op.add_column("chat_turns", sa.Column("user_message_id", sa.String(), nullable=True))
    op.add_column("chat_turns", sa.Column("admission_payload", JSONB(), nullable=True))
    op.create_foreign_key(
        "fk_chat_turns_user_message", "chat_turns", "chat_messages", ["user_message_id"], ["id"], ondelete="SET NULL"
    )
    op.alter_column("chat_turns", "generation", existing_type=sa.BigInteger(), nullable=True)
    op.drop_constraint("ck_chat_turns_exec_state", "chat_turns", type_="check")
    op.create_check_constraint(
        "ck_chat_turns_exec_state",
        "chat_turns",
        "exec_state IN ('pending', 'reserved', 'delivered', 'ambiguous', 'ended', 'quiesced')",
    )
    op.create_check_constraint(
        "ck_chat_turns_admission_payload",
        "chat_turns",
        "admission_payload IS NULL OR (jsonb_typeof(admission_payload) = 'object' "
        "AND octet_length(admission_payload::text) <= 16384 "
        "AND admission_payload ?& ARRAY['v', 'actor_user_id', 'request_digest', 'dispatch', 'start_deadline_at', 'client_msg_id'] "
        "AND jsonb_typeof(admission_payload->'request_digest') = 'string' "
        "AND jsonb_typeof(admission_payload->'client_msg_id') = 'string' "
        "AND admission_payload->'v' = '1'::jsonb "
        "AND jsonb_typeof(admission_payload->'dispatch') = 'object' "
        "AND jsonb_typeof(admission_payload->'actor_user_id') = 'string' "
        "AND length(admission_payload->>'actor_user_id') BETWEEN 1 AND 128 "
        "AND admission_payload->>'request_digest' ~ '^[0-9a-f]{64}$' "
        "AND length(admission_payload->>'client_msg_id') BETWEEN 1 AND 128 "
        "AND jsonb_typeof(admission_payload->'start_deadline_at') = 'string')",
    )
    op.create_check_constraint(
        "ck_chat_turns_admission_generation",
        "chat_turns",
        "(exec_state <> 'pending' OR (generation IS NULL AND sandbox_id IS NULL "
        "AND admission_payload IS NOT NULL AND outcome IS NULL AND evidence = 'unknown')) "
        "AND (generation IS NOT NULL OR (admission_payload IS NOT NULL AND sandbox_id IS NULL "
        "AND exec_state IN ('pending', 'ended')))",
    )
    op.create_index(
        "idx_chat_turns_pending",
        "chat_turns",
        ["created_at", "chat_id", "seq"],
        postgresql_where=sa.text("exec_state = 'pending' AND outcome IS NULL"),
    )
    op.create_index(
        "uq_chat_turns_admission_receipt",
        "chat_turns",
        ["chat_id", sa.text("(admission_payload->>'client_msg_id')")],
        unique=True,
        postgresql_where=sa.text("admission_payload IS NOT NULL"),
    )


def downgrade() -> None:
    if op.get_bind().execute(sa.text("SELECT 1 FROM chat_turns WHERE generation IS NULL LIMIT 1")).first():
        raise RuntimeError("Drain pending admissions and retire their unowned receipts before downgrading")
    op.drop_index("uq_chat_turns_admission_receipt", table_name="chat_turns")
    op.drop_index("idx_chat_turns_pending", table_name="chat_turns")
    op.drop_constraint("ck_chat_turns_admission_generation", "chat_turns", type_="check")
    op.drop_constraint("ck_chat_turns_admission_payload", "chat_turns", type_="check")
    op.drop_constraint("ck_chat_turns_exec_state", "chat_turns", type_="check")
    op.create_check_constraint(
        "ck_chat_turns_exec_state",
        "chat_turns",
        "exec_state IN ('reserved', 'delivered', 'ambiguous', 'ended', 'quiesced')",
    )
    op.alter_column("chat_turns", "generation", existing_type=sa.BigInteger(), nullable=False)
    op.drop_constraint("fk_chat_turns_user_message", "chat_turns", type_="foreignkey")
    op.drop_column("chat_turns", "admission_payload")
    op.drop_column("chat_turns", "user_message_id")
