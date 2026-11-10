from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0510_otlp_refusal_sender"
down_revision: str | Sequence[str] | None = "0509_chat_turn_outputs"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLE = "otlp_rejected_token_minutes"
PKEY = "otlp_rejected_token_minutes_pkey"
OLD_KEY = ["minute", "replica", "token_id", "user_id", "reason"]


def upgrade() -> None:
    op.add_column(TABLE, sa.Column("scheme", sa.String(), nullable=False, server_default=""))
    op.add_column(TABLE, sa.Column("user_agent", sa.String(), nullable=False, server_default=""))
    op.drop_constraint(PKEY, TABLE, type_="primary")
    op.create_primary_key(PKEY, TABLE, [*OLD_KEY, "scheme", "user_agent"])


def downgrade() -> None:
    op.drop_constraint(PKEY, TABLE, type_="primary")
    op.execute(
        "create temporary table otlp_rejected_merge as "
        "select minute, replica, token_id, user_id, "
        "case when reason in ('no_header', 'malformed_header') then 'no_token' else reason end as reason, "
        f"sum(requests)::bigint as requests from {TABLE} group by 1, 2, 3, 4, 5"
    )
    op.execute(f"delete from {TABLE}")
    op.drop_column(TABLE, "user_agent")
    op.drop_column(TABLE, "scheme")
    op.execute(
        f"insert into {TABLE} (minute, replica, token_id, user_id, reason, requests) "
        "select minute, replica, token_id, user_id, reason, requests from otlp_rejected_merge"
    )
    op.execute("drop table otlp_rejected_merge")
    op.create_primary_key(PKEY, TABLE, OLD_KEY)
