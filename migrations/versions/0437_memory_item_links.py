"""memory_item_links: a promoted note's private link to the signal it submitted, withdrawn with the signal

Revision ID: 0437_memory_item_links
Revises: 0436_usage_session_started_idx
Create Date: 2026-10-21
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0437_memory_item_links"
down_revision: str | Sequence[str] | None = "0436_usage_session_started_idx"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_FUNCTION = """
CREATE OR REPLACE FUNCTION withdraw_memory_item_links() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'DELETE' OR (NEW.withdrawn_at IS NOT NULL AND OLD.withdrawn_at IS NULL) THEN
        UPDATE memory_item_links
           SET status = 'withdrawn', decided_at = now()
         WHERE signal_id = OLD.id AND status = 'submitted';
    END IF;
    RETURN NULL;
END
$$
"""


def upgrade() -> None:
    op.create_table(
        "memory_item_links",
        sa.Column("id", sa.String(), primary_key=True),
        sa.Column(
            "personal_item_id",
            sa.String(),
            sa.ForeignKey("memory_items.id", ondelete="CASCADE", name="fk_memory_item_links_item"),
            nullable=False,
        ),
        sa.Column("signal_id", sa.String(), nullable=False),
        sa.Column("status", sa.String(), nullable=False, server_default="submitted"),
        sa.Column("target_kind", sa.String(), nullable=True),
        sa.Column("target_action", sa.String(), nullable=True),
        sa.Column("target_ref", sa.String(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "status IN ('submitted', 'applied', 'not_applied', 'withdrawn')", name="ck_memory_item_links_status"
        ),
    )
    op.create_index("idx_memory_item_links_item", "memory_item_links", ["personal_item_id"])
    op.create_index("idx_memory_item_links_signal", "memory_item_links", ["signal_id"])
    op.create_index(
        "uq_memory_item_links_one_submitted",
        "memory_item_links",
        ["personal_item_id"],
        unique=True,
        postgresql_where=sa.text("status = 'submitted'"),
    )
    op.create_index(
        "idx_memory_item_links_submitted",
        "memory_item_links",
        ["created_at", "id"],
        postgresql_where=sa.text("status = 'submitted'"),
    )
    op.execute(_FUNCTION)
    op.execute(
        "CREATE TRIGGER trg_memory_signals_withdraw_links AFTER DELETE OR UPDATE OF withdrawn_at ON memory_signals "
        "FOR EACH ROW EXECUTE FUNCTION withdraw_memory_item_links()"
    )


def downgrade() -> None:
    op.execute("DROP TRIGGER IF EXISTS trg_memory_signals_withdraw_links ON memory_signals")
    op.execute("DROP FUNCTION IF EXISTS withdraw_memory_item_links()")
    op.drop_table("memory_item_links")
