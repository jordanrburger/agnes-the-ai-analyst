"""Agent switchboard: permanent agent extensions, locked agents, personal phone PINs, DTMF failures.

Revision ID: 0238_agent_switchboard
Revises: 0231_drop_legacy_memory_items
Create Date: 2026-10-08
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0238_agent_switchboard"
down_revision: str | Sequence[str] | None = "0231_drop_legacy_memory_items"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _ts(name: str) -> sa.Column:
    return sa.Column(name, sa.DateTime(timezone=True), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False)


def upgrade() -> None:
    op.create_table(
        "agent_voice_extensions",
        sa.Column("extension", sa.Integer(), autoincrement=False, nullable=False),
        sa.Column("agent_id", sa.String(), nullable=False),
        _ts("assigned_at"),
        sa.PrimaryKeyConstraint("extension"),
        sa.CheckConstraint("extension BETWEEN 1000 AND 9999", name="ck_agent_voice_extensions_range"),
        sa.UniqueConstraint("agent_id", name="uq_agent_voice_extensions_agent"),
    )
    op.add_column(
        "agent_voice_settings",
        sa.Column("require_pin", sa.Boolean(), server_default=sa.text("false"), nullable=False),
    )
    op.create_table(
        "user_phone_pins",
        sa.Column("user_id", sa.String(), nullable=False),
        sa.Column("pin_hash", sa.String(), nullable=False),
        _ts("updated_at"),
        sa.Column("locked_at", sa.DateTime(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint("user_id"),
    )
    op.create_table(
        "voice_dtmf_failures",
        sa.Column("call_sid", sa.String(), nullable=False),
        sa.Column("kind", sa.String(), nullable=False),
        sa.Column("seq", sa.Integer(), autoincrement=False, nullable=False),
        sa.Column("caller_number", sa.String(), nullable=True),
        sa.Column("user_id", sa.String(), nullable=True),
        sa.Column("agent_id", sa.String(), nullable=True),
        _ts("created_at"),
        sa.PrimaryKeyConstraint("call_sid", "kind", "seq", name="pk_voice_dtmf_failures"),
        sa.CheckConstraint("kind IN ('extension', 'pin')", name="ck_voice_dtmf_failures_kind"),
    )
    op.create_index("ix_voice_dtmf_failures_kind_created", "voice_dtmf_failures", ["kind", "created_at"])
    op.create_index(
        "ix_voice_dtmf_failures_caller_created", "voice_dtmf_failures", ["caller_number", "kind", "created_at"]
    )
    op.create_index("ix_voice_dtmf_failures_user_created", "voice_dtmf_failures", ["user_id", "kind", "created_at"])
    op.execute(
        sa.text(
            "INSERT INTO agent_voice_extensions (extension, agent_id) "
            "SELECT 999 + row_number() OVER (ORDER BY agent_id), agent_id "
            "FROM agent_voice_settings WHERE enabled"
        )
    )


def downgrade() -> None:
    op.drop_index("ix_voice_dtmf_failures_user_created", table_name="voice_dtmf_failures")
    op.drop_index("ix_voice_dtmf_failures_caller_created", table_name="voice_dtmf_failures")
    op.drop_index("ix_voice_dtmf_failures_kind_created", table_name="voice_dtmf_failures")
    op.drop_table("voice_dtmf_failures")
    op.drop_table("user_phone_pins")
    op.drop_column("agent_voice_settings", "require_pin")
    op.drop_table("agent_voice_extensions")
