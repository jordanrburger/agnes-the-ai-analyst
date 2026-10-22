"""``org_sources`` and ``user_org_attributes`` replace ``org_snapshots`` and ``org_snapshot_members``.

Revision ID: 0377_directory_attributes
Revises: 0376_org_snapshot
Create Date: 2026-10-21
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0377_directory_attributes"
down_revision: str | Sequence[str] | None = "0376_org_snapshot"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "org_sources",
        sa.Column("source", sa.String(), primary_key=True),
        sa.Column("generated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("imported_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("imported_by", sa.String(), nullable=True),
        sa.Column("row_count", sa.Integer(), nullable=False),
        sa.Column("matched_count", sa.Integer(), nullable=False),
        sa.Column("unmatched_count", sa.Integer(), nullable=False),
    )
    op.create_table(
        "user_org_attributes",
        sa.Column("email", sa.String(), primary_key=True),
        sa.Column("source", sa.String(), sa.ForeignKey("org_sources.source", ondelete="CASCADE"), nullable=False),
        sa.Column("unit", sa.String(), nullable=True),
        sa.Column("unit_path", postgresql.JSONB(), nullable=True),
        sa.Column("manager_email", sa.String(), nullable=True),
        sa.Column("title", sa.String(), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
    )
    op.create_index("ix_user_org_attributes_source", "user_org_attributes", ["source"])
    op.create_index("ix_user_org_attributes_unit", "user_org_attributes", ["unit"])
    op.execute(
        """INSERT INTO org_sources
             (source, generated_at, imported_at, imported_by, row_count, matched_count, unmatched_count)
           SELECT source, generated_at, imported_at, imported_by, row_count, matched_count, unmatched_count
           FROM org_snapshots"""
    )
    op.execute(
        """INSERT INTO user_org_attributes (email, source, unit, unit_path, manager_email, title, updated_at)
           SELECT DISTINCT ON (lower(trim(u.email)))
                  lower(trim(u.email)), m.source, COALESCE(m.team, m.tribe),
                  CASE
                    WHEN m.tribe IS NOT NULL AND m.team IS NOT NULL THEN jsonb_build_array(m.tribe, m.team)
                    WHEN m.tribe IS NOT NULL THEN jsonb_build_array(m.tribe)
                    WHEN m.team IS NOT NULL THEN jsonb_build_array(m.team)
                  END,
                  m.manager_email, m.title, m.generated_at
           FROM org_snapshot_members m
           JOIN users u ON u.id = m.user_id
           ORDER BY lower(trim(u.email)), u.created_at, u.id"""
    )
    op.drop_index("ix_org_snapshot_members_source", table_name="org_snapshot_members")
    op.drop_table("org_snapshot_members")
    op.drop_table("org_snapshots")


def downgrade() -> None:
    op.drop_index("ix_user_org_attributes_unit", table_name="user_org_attributes")
    op.drop_index("ix_user_org_attributes_source", table_name="user_org_attributes")
    op.drop_table("user_org_attributes")
    op.drop_table("org_sources")
    op.create_table(
        "org_snapshots",
        sa.Column("source", sa.String(), primary_key=True),
        sa.Column("generated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("imported_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("imported_by", sa.String(), nullable=True),
        sa.Column("row_count", sa.Integer(), nullable=False),
        sa.Column("matched_count", sa.Integer(), nullable=False),
        sa.Column("unmatched_count", sa.Integer(), nullable=False),
    )
    op.create_table(
        "org_snapshot_members",
        sa.Column("user_id", sa.String(), sa.ForeignKey("users.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("source", sa.String(), sa.ForeignKey("org_snapshots.source", ondelete="CASCADE"), nullable=False),
        sa.Column("manager_email", sa.String(), nullable=True),
        sa.Column("manager_name", sa.String(), nullable=True),
        sa.Column("tribe", sa.String(), nullable=True),
        sa.Column("team", sa.String(), nullable=True),
        sa.Column("leader", sa.String(), nullable=True),
        sa.Column("title", sa.String(), nullable=True),
        sa.Column("generated_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_org_snapshot_members_source", "org_snapshot_members", ["source"])
