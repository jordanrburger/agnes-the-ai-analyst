from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0237_voice_phone_user_fk"
down_revision: str | Sequence[str] | None = "0231_drop_legacy_memory_items"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_TABLES = (
    ("user_phone_numbers", "user_phone_numbers_user_id_fkey"),
    ("phone_enrolment_challenges", "phone_enrolment_challenges_user_id_fkey"),
)


def upgrade() -> None:
    for table, constraint in _TABLES:
        op.execute(sa.text(f"DELETE FROM {table} t WHERE NOT EXISTS (SELECT 1 FROM users u WHERE u.id = t.user_id)"))
        op.create_foreign_key(constraint, table, "users", ["user_id"], ["id"], ondelete="CASCADE")
    op.execute(
        sa.text(
            "DELETE FROM voice_call_transcript_chunks t USING voice_calls c "
            "WHERE t.call_id = c.id AND c.caller_user_id IS NOT NULL "
            "AND NOT EXISTS (SELECT 1 FROM users u WHERE u.id = c.caller_user_id)"
        )
    )
    op.execute(
        sa.text(
            "UPDATE voice_calls c SET caller_user_id = NULL, caller_number = NULL "
            "WHERE c.caller_user_id IS NOT NULL AND NOT EXISTS (SELECT 1 FROM users u WHERE u.id = c.caller_user_id)"
        )
    )


def downgrade() -> None:
    for table, constraint in reversed(_TABLES):
        op.drop_constraint(constraint, table, type_="foreignkey")
