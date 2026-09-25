"""Inbound agent triggers — signed webhooks that start an agent run

§C of ``docs/superpowers/specs/2026-09-23-autonomous-coding-agents-design.md``
(amending §6 of ``2026-09-09-agent-operations-surface-design.md``): an
external system POSTs a signed delivery to ``/api/v1/triggers/{id}/fire`` and
Agnes enqueues one unattended ``agent_response`` run as the agent's owner.

- ``agent_triggers`` — one row per trigger. The signing secret is stored
  ENCRYPTED (Fernet, ``app.secrets_vault``), not hashed: an HMAC verifier
  needs the key itself.
- ``agent_trigger_deliveries`` — one row per ``(trigger, delivery id)``: the
  dedupe key a redelivery collides on, the per-trigger rate-limit count, and
  the recent-deliveries history. Pruned after 30 days.

PG-ONLY (A3 PG-first ratchet): no ``src/db.py`` ladder step, no DuckDB
sibling. ``SCHEMA_VERSION`` does not move.

Revision ID: 0150_agent_triggers
Revises: 0149_agent_tool_approvals
Create Date: 2026-09-23
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0150_agent_triggers"
down_revision: str | None = "0149_agent_tool_approvals"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "agent_triggers",
        sa.Column("id", sa.String(), nullable=False),
        sa.Column("agent_id", sa.String(), nullable=False),
        sa.Column("name", sa.String(), nullable=False),
        sa.Column("verifier", sa.String(), nullable=False),
        sa.Column("secret_enc", sa.LargeBinary(), nullable=False),
        sa.Column("event_filter", sa.Text(), server_default=sa.text("'[]'"), nullable=False),
        sa.Column("prompt_template", sa.Text(), nullable=False),
        sa.Column("enabled", sa.Boolean(), server_default=sa.text("TRUE"), nullable=False),
        sa.Column("rate_limit_per_hour", sa.Integer(), server_default=sa.text("60"), nullable=False),
        sa.Column("last_fired_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_status", sa.String(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.Column("created_by", sa.String(), nullable=False),
        sa.CheckConstraint("verifier IN ('agnes', 'github', 'linear')", name="ck_agent_triggers_verifier"),
        sa.ForeignKeyConstraint(["agent_id"], ["agents.id"], name="fk_agent_triggers_agent", ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("agent_id", "name", name="uq_agent_triggers_agent_name"),
    )
    op.create_table(
        "agent_trigger_deliveries",
        sa.Column("trigger_id", sa.String(), nullable=False),
        sa.Column("delivery_id", sa.String(), nullable=False),
        sa.Column(
            "received_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.Column("status", sa.String(), nullable=False),
        sa.Column("run_id", sa.String(), nullable=True),
        sa.ForeignKeyConstraint(
            ["trigger_id"],
            ["agent_triggers.id"],
            name="fk_agent_trigger_deliveries_trigger",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("trigger_id", "delivery_id"),
    )
    # The rate-limit count and the history listing both scan one trigger's
    # recent rows; the prune scans by age.
    op.create_index(
        "idx_agent_trigger_deliveries_trigger_received",
        "agent_trigger_deliveries",
        ["trigger_id", "received_at"],
        unique=False,
    )
    op.create_index(
        "idx_agent_trigger_deliveries_received",
        "agent_trigger_deliveries",
        ["received_at"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index("idx_agent_trigger_deliveries_received", table_name="agent_trigger_deliveries")
    op.drop_index("idx_agent_trigger_deliveries_trigger_received", table_name="agent_trigger_deliveries")
    op.drop_table("agent_trigger_deliveries")
    op.drop_table("agent_triggers")
