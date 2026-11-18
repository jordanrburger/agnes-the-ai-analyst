from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0579_claim_values"
down_revision: str | Sequence[str] | None = "0578_identity_admin_notified"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    if "claim_values" in set(sa.inspect(op.get_bind()).get_table_names()):
        return
    op.create_table(
        "claim_values",
        sa.Column("claim_id", sa.String(), sa.ForeignKey("claims.id", ondelete="CASCADE"), nullable=False),
        sa.Column("key", sa.Text(), nullable=False),
        sa.Column("ord", sa.SmallInteger(), nullable=False),
        sa.Column("num", sa.Numeric(), nullable=True),
        sa.Column("day", sa.Date(), nullable=True),
        sa.Column("at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("unit", sa.Text(), nullable=True),
        sa.Column("item", sa.Text(), nullable=True),
        sa.PrimaryKeyConstraint("claim_id", "key", "ord"),
    )
    for name, column in (("num", "num"), ("day", "day"), ("at", "at"), ("item", "item")):
        op.create_index(
            f"ix_claim_values_{name}",
            "claim_values",
            ["key", column],
            postgresql_include=["claim_id"],
            postgresql_where=sa.text(f"{column} IS NOT NULL"),
        )


def downgrade() -> None:
    op.drop_table("claim_values")
