"""MCP source last check and creator

Revision ID: 0223_mcp_source_status
Revises: 0222_agent_scope_plugin_ids
Create Date: 2026-10-08
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0223_mcp_source_status"
down_revision: str | None = "0222_agent_scope_plugin_ids"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "mcp_source_status",
        sa.Column("source_id", sa.String(), nullable=False),
        sa.Column("created_by_kind", sa.String(), nullable=True),
        sa.Column("created_by_id", sa.String(), nullable=True),
        sa.Column("funded_by_user_id", sa.String(), nullable=True),
        sa.Column("config_fingerprint", sa.String(), nullable=True),
        sa.Column("observations_reset_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_checked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_outcome", sa.String(), nullable=True),
        sa.Column("last_ok_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_error_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_error_phase", sa.String(), nullable=True),
        sa.Column("last_error_class", sa.String(), nullable=True),
        sa.Column("last_error_http_status", sa.Integer(), nullable=True),
        sa.Column("last_error_message", sa.Text(), nullable=True),
        sa.ForeignKeyConstraint(["source_id"], ["mcp_sources.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("source_id", name="pk_mcp_source_status"),
    )
    op.execute(
        sa.text(
            "INSERT INTO mcp_source_status (source_id, created_by_kind, created_by_id) "
            "SELECT s.id, 'user', first_create.user_id FROM mcp_sources s "
            "JOIN LATERAL (SELECT a.user_id FROM audit_log a "
            "WHERE a.action = 'mcp_source.create' AND a.resource = 'mcp_source:' || s.id "
            "AND a.user_id IS NOT NULL ORDER BY a.timestamp ASC, a.id ASC LIMIT 1) first_create ON TRUE"
        )
    )
    op.execute(
        sa.text(
            "INSERT INTO mcp_source_status (source_id, created_by_kind, created_by_id, funded_by_user_id) "
            "SELECT p.mcp_source_id, 'agent', p.buying_agent_id, p.funding_user_id FROM purchased_access p "
            "JOIN mcp_sources s ON s.id = p.mcp_source_id "
            "ON CONFLICT (source_id) DO UPDATE SET created_by_kind = EXCLUDED.created_by_kind, "
            "created_by_id = EXCLUDED.created_by_id, funded_by_user_id = EXCLUDED.funded_by_user_id"
        )
    )


def downgrade() -> None:
    op.drop_table("mcp_source_status")
