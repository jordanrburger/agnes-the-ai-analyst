"""Agent credential vault — credentials an agent holds in its own right

Until now an agent forwarded every upstream call under its OWNER's
credential; it held none of its own. An unattended coding agent must act
under its own identity (its own bot token for a ticket system, its own
GitHub token), so this adds one encrypted credential per
``(agent, binding kind, binding target)``. §A of
``docs/superpowers/specs/2026-09-23-autonomous-coding-agents-design.md``.

``secret_value_enc`` holds a Fernet token whose plaintext is an envelope
naming the row's own ``agent_id`` / ``binding_kind`` / ``binding_ref``; the
repository refuses a value whose envelope disagrees with its columns, so a
ciphertext copied onto another row reads as "no credential" rather than
lending one agent's token to another.

``updated_by`` is not in the spec's column list but its API returns it; the
last writer is otherwise unrecoverable once a credential is rotated.

PG-ONLY (A3 PG-first ratchet): no ``src/db.py`` ladder step, no DuckDB
sibling. ``SCHEMA_VERSION`` does not move.

Revision ID: 0148_agent_credentials
Revises: 0147_facet_embedding_model
Create Date: 2026-09-23
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0148_agent_credentials"
down_revision: str | None = "0147_facet_embedding_model"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "agent_credentials",
        sa.Column("id", sa.String(), nullable=False),
        sa.Column("agent_id", sa.String(), nullable=False),
        sa.Column("binding_kind", sa.String(), nullable=False),
        sa.Column("binding_ref", sa.String(), nullable=False),
        sa.Column("secret_value_enc", sa.LargeBinary(), nullable=False),
        sa.Column("config_json", sa.Text(), server_default=sa.text("'{}'"), nullable=False),
        sa.Column("created_by", sa.String(), nullable=False),
        sa.Column("updated_by", sa.String(), nullable=True),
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
        sa.PrimaryKeyConstraint("id"),
        sa.ForeignKeyConstraint(
            ["agent_id"],
            ["agents.id"],
            name="fk_agent_credentials_agent",
            ondelete="CASCADE",
        ),
        sa.CheckConstraint(
            "binding_kind IN ('mcp_source', 'git')",
            name="ck_agent_credentials_binding_kind",
        ),
        sa.UniqueConstraint(
            "agent_id",
            "binding_kind",
            "binding_ref",
            name="uq_agent_credentials_binding",
        ),
    )


def downgrade() -> None:
    op.drop_table("agent_credentials")
