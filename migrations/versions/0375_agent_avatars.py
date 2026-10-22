from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0375_agent_avatars"
down_revision: str | Sequence[str] | None = "0374_knowledge_repository_leases"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    existing = set(sa.inspect(op.get_bind()).get_table_names())
    if "agent_avatars" in existing:
        return
    op.create_table(
        "agent_avatars",
        sa.Column("agent_id", sa.String(), primary_key=True),
        sa.Column("colour", sa.String(), nullable=False),
        sa.Column("accessory", sa.String(), nullable=False),
        sa.Column("role", sa.String(), nullable=True),
        sa.Column("source", sa.String(), nullable=False, server_default=sa.text("'auto'")),
        sa.Column("basis", sa.String(), nullable=True),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")
        ),
    )


def downgrade() -> None:
    op.drop_table("agent_avatars")
