"""home pins of kind app and the last value read from the app

Revision ID: 0725_home_pin_app_numbers
Revises: 0724_brief_document_subject
Create Date: 2026-12-01
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0725_home_pin_app_numbers"
down_revision: str | Sequence[str] | None = "0724_brief_document_subject"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.drop_constraint("ck_home_pins_kind", "home_pins", type_="check")
    op.create_check_constraint("ck_home_pins_kind", "home_pins", "kind IN ('artifact', 'usage', 'metric', 'app')")
    if not op.get_context().as_sql:
        inspector = sa.inspect(op.get_bind())
        if inspector.has_table("home_pin_values"):
            have = {column["name"] for column in inspector.get_columns("home_pin_values")}
            missing = [name for name in ("app_id", "source") if name not in have]
            for name in missing:
                op.add_column("home_pin_values", sa.Column(name, sa.String(), nullable=True))
            if missing:
                op.execute("DELETE FROM home_pin_values")
            return
    op.create_table(
        "home_pin_values",
        sa.Column("pin_id", sa.String(), sa.ForeignKey("home_pins.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("value", sa.Float(), nullable=True),
        sa.Column("previous", sa.Float(), nullable=True),
        sa.Column("period", sa.String(), nullable=True),
        sa.Column("target", sa.Float(), nullable=True),
        sa.Column("unit", sa.String(), nullable=True),
        sa.Column("app_id", sa.String(), nullable=True),
        sa.Column("source", sa.String(), nullable=True),
        sa.Column("fetched_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("attempted_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_error", sa.String(), nullable=True),
    )


def downgrade() -> None:
    op.drop_table("home_pin_values")
    op.execute("DELETE FROM home_pins WHERE kind = 'app'")
    op.drop_constraint("ck_home_pins_kind", "home_pins", type_="check")
    op.create_check_constraint("ck_home_pins_kind", "home_pins", "kind IN ('artifact', 'usage', 'metric')")
