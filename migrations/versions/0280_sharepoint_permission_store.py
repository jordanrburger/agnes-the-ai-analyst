"""sharepoint permission store: drives, ACL sets, bindings, site policies and membership snapshots

Revision ID: 0280_sharepoint_permission_store
Revises: 0279_sharepoint_read_foundation
Create Date: 2026-10-12
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0280_sharepoint_permission_store"
down_revision: str | Sequence[str] | None = "0279_sharepoint_read_foundation"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_TABLES = (
    "sp_site_group_snapshot_members",
    "sp_site_group_snapshots",
    "sp_membership_snapshot_members",
    "sp_membership_snapshots",
    "sp_site_policy_principals",
    "sp_site_policies",
    "sp_file_bindings",
    "sp_acl_entry_exclusions",
    "sp_acl_set_principals",
    "sp_acl_sets",
    "sp_drives",
)


def upgrade() -> None:
    op.create_table(
        "sp_drives",
        sa.Column("connection_id", sa.String(), nullable=False),
        sa.Column("drive_id", sa.String(), nullable=False),
        sa.Column("site_id", sa.String(), nullable=False),
        sa.Column("web_url", sa.Text(), nullable=False),
        sa.Column("content_cursor", sa.Text(), nullable=True),
        sa.Column("acl_cursor", sa.Text(), nullable=True),
        sa.Column("delta_status", sa.String(), server_default=sa.text("'never'"), nullable=False),
        sa.Column("delta_synced_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("content_synced_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("requested_gen", sa.BigInteger(), server_default=sa.text("0"), nullable=False),
        sa.Column("completed_gen", sa.BigInteger(), server_default=sa.text("0"), nullable=False),
        sa.Column("lease_epoch", sa.BigInteger(), server_default=sa.text("0"), nullable=False),
        sa.Column("binding_version", sa.BigInteger(), server_default=sa.text("0"), nullable=False),
        sa.Column("walk_started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("walk_finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("walk_error", sa.Text(), nullable=True),
        sa.Column("walk_stats", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.CheckConstraint("delta_status IN ('never', 'running', 'ok', 'failed')", name="ck_sp_drives_delta_status"),
        sa.PrimaryKeyConstraint("connection_id", "drive_id"),
    )
    op.create_table(
        "sp_acl_sets",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=False), nullable=False),
        sa.Column("connection_id", sa.String(), nullable=False),
        sa.Column("drive_id", sa.String(), nullable=False),
        sa.Column("root_item_id", sa.String(), nullable=False),
        sa.Column("parent_acl_set_id", sa.BigInteger(), nullable=True),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("principals_hash", sa.String(), nullable=True),
        sa.Column("status", sa.String(), nullable=False),
        sa.Column("fetched_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_attempt_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_attempt_status", sa.String(), nullable=True),
        sa.Column("error_detail", sa.Text(), nullable=True),
        sa.CheckConstraint("last_attempt_status IN ('ok', 'failed')", name="ck_sp_acl_sets_last_attempt_status"),
        sa.CheckConstraint("status IN ('ok', 'partial', 'error')", name="ck_sp_acl_sets_status"),
        sa.ForeignKeyConstraint(
            ["connection_id", "drive_id"],
            ["sp_drives.connection_id", "sp_drives.drive_id"],
            name="fk_sp_acl_sets_drive",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(["parent_acl_set_id"], ["sp_acl_sets.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("connection_id", "drive_id", "root_item_id", name="uq_sp_acl_sets_root"),
    )
    op.create_table(
        "sp_acl_set_principals",
        sa.Column("acl_set_id", sa.BigInteger(), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("principal_kind", sa.String(), nullable=False),
        sa.Column("principal_ref", sa.String(), nullable=False),
        sa.CheckConstraint(
            "principal_kind IN ('entra_user', 'entra_group', 'm365_group_owners', 'sp_site_group', 'tenant_members', 'tenant_all')",
            name="ck_sp_acl_set_principals_kind",
        ),
        sa.ForeignKeyConstraint(["acl_set_id"], ["sp_acl_sets.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("acl_set_id", "version", "principal_kind", "principal_ref"),
    )
    op.create_table(
        "sp_acl_entry_exclusions",
        sa.Column("acl_set_id", sa.BigInteger(), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("permission_id", sa.String(), nullable=False),
        sa.Column("entry_kind", sa.String(), nullable=False),
        sa.Column("principal", sa.Text(), nullable=True),
        sa.Column("reason", sa.String(), nullable=False),
        sa.Column("redeemer_ids", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.CheckConstraint(
            "reason IN ('unmapped_shape', 'unknown_role', 'redeemed_link')", name="ck_sp_acl_entry_exclusions_reason"
        ),
        sa.ForeignKeyConstraint(["acl_set_id"], ["sp_acl_sets.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("acl_set_id", "version", "permission_id"),
    )
    op.create_table(
        "sp_file_bindings",
        sa.Column("corpus_file_id", sa.String(), nullable=False),
        sa.Column("connection_id", sa.String(), nullable=False),
        sa.Column("site_id", sa.String(), nullable=False),
        sa.Column("drive_id", sa.String(), nullable=False),
        sa.Column("item_id", sa.String(), nullable=False),
        sa.Column("acl_set_id", sa.BigInteger(), nullable=True),
        sa.Column("binding_state", sa.String(), nullable=False),
        sa.Column("binding_version", sa.BigInteger(), nullable=False),
        sa.Column("bound_at", sa.DateTime(timezone=True), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False),
        sa.CheckConstraint("binding_state IN ('verified', 'unverified')", name="ck_sp_file_bindings_state"),
        sa.ForeignKeyConstraint(["acl_set_id"], ["sp_acl_sets.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(
            ["connection_id", "drive_id"],
            ["sp_drives.connection_id", "sp_drives.drive_id"],
            name="fk_sp_file_bindings_drive",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(["corpus_file_id"], ["corpus_files.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("corpus_file_id"),
    )
    op.create_index(
        "ix_sp_file_bindings_item", "sp_file_bindings", ["connection_id", "drive_id", "item_id"], unique=False
    )
    op.create_index(
        "ix_sp_file_bindings_verified_set",
        "sp_file_bindings",
        ["acl_set_id", "corpus_file_id"],
        unique=False,
        postgresql_where=sa.text("binding_state = 'verified'"),
    )
    op.create_table(
        "sp_site_policies",
        sa.Column("connection_id", sa.String(), nullable=False),
        sa.Column("site_id", sa.String(), nullable=False),
        sa.Column("web_url", sa.Text(), nullable=False),
        sa.Column("restricted_access", sa.Boolean(), nullable=True),
        sa.Column("restricted_discovery", sa.Boolean(), nullable=True),
        sa.Column("status", sa.String(), nullable=False),
        sa.Column("fetched_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("role_definitions_status", sa.String(), nullable=True),
        sa.Column("levels_without_open_items", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.CheckConstraint(
            "role_definitions_status IN ('ok', 'failed')", name="ck_sp_site_policies_role_definitions_status"
        ),
        sa.CheckConstraint("status IN ('ok', 'unknown', 'error')", name="ck_sp_site_policies_status"),
        sa.PrimaryKeyConstraint("connection_id", "site_id"),
    )
    op.create_table(
        "sp_site_policy_principals",
        sa.Column("connection_id", sa.String(), nullable=False),
        sa.Column("site_id", sa.String(), nullable=False),
        sa.Column("list", sa.String(), nullable=False),
        sa.Column("principal_kind", sa.String(), nullable=False),
        sa.Column("principal_ref", sa.String(), nullable=False),
        sa.CheckConstraint("list IN ('access_allowed', 'root_granted')", name="ck_sp_site_policy_principals_list"),
        sa.CheckConstraint(
            "principal_kind IN ('entra_user', 'entra_group', 'm365_group_owners', 'sp_site_group', 'tenant_members', 'tenant_all')",
            name="ck_sp_site_policy_principals_kind",
        ),
        sa.ForeignKeyConstraint(
            ["connection_id", "site_id"],
            ["sp_site_policies.connection_id", "sp_site_policies.site_id"],
            name="fk_sp_site_policy_principals_site",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("connection_id", "site_id", "list", "principal_kind", "principal_ref"),
    )
    op.create_table(
        "sp_membership_snapshots",
        sa.Column("user_id", sa.String(), nullable=False),
        sa.Column("tenant_id", sa.String(), nullable=False),
        sa.Column("object_id", sa.String(), nullable=False),
        sa.Column("generation", sa.BigInteger(), server_default=sa.text("0"), nullable=False),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("account_enabled", sa.Boolean(), nullable=True),
        sa.Column("user_type", sa.String(), nullable=True),
        sa.Column("last_attempt_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_attempt_status", sa.String(), nullable=True),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.CheckConstraint(
            "last_attempt_status IN ('ok', 'failed')", name="ck_sp_membership_snapshots_last_attempt_status"
        ),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("user_id"),
    )
    op.create_table(
        "sp_membership_snapshot_members",
        sa.Column("user_id", sa.String(), nullable=False),
        sa.Column("generation", sa.BigInteger(), nullable=False),
        sa.Column("principal_kind", sa.String(), nullable=False),
        sa.Column("principal_ref", sa.String(), nullable=False),
        sa.CheckConstraint(
            "principal_kind IN ('entra_user', 'entra_group', 'm365_group_owners', 'sp_site_group', 'tenant_members', 'tenant_all')",
            name="ck_sp_membership_snapshot_members_kind",
        ),
        sa.ForeignKeyConstraint(["user_id"], ["sp_membership_snapshots.user_id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("user_id", "generation", "principal_kind", "principal_ref"),
    )
    op.create_table(
        "sp_site_group_snapshots",
        sa.Column("connection_id", sa.String(), nullable=False),
        sa.Column("site_id", sa.String(), nullable=False),
        sa.Column("group_id", sa.String(), nullable=False),
        sa.Column("title", sa.Text(), nullable=True),
        sa.Column("generation", sa.BigInteger(), server_default=sa.text("0"), nullable=False),
        sa.Column("status", sa.String(), nullable=False),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_attempt_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_attempt_status", sa.String(), nullable=True),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.CheckConstraint(
            "last_attempt_status IN ('ok', 'failed')", name="ck_sp_site_group_snapshots_last_attempt_status"
        ),
        sa.CheckConstraint("status IN ('ok', 'forbidden', 'error')", name="ck_sp_site_group_snapshots_status"),
        sa.PrimaryKeyConstraint("connection_id", "site_id", "group_id"),
    )
    op.create_table(
        "sp_site_group_snapshot_members",
        sa.Column("connection_id", sa.String(), nullable=False),
        sa.Column("site_id", sa.String(), nullable=False),
        sa.Column("group_id", sa.String(), nullable=False),
        sa.Column("generation", sa.BigInteger(), nullable=False),
        sa.Column("principal_kind", sa.String(), nullable=False),
        sa.Column("principal_ref", sa.String(), nullable=False),
        sa.CheckConstraint(
            "principal_kind IN ('entra_user', 'entra_group', 'm365_group_owners', 'sp_site_group', 'tenant_members', 'tenant_all')",
            name="ck_sp_site_group_snapshot_members_kind",
        ),
        sa.ForeignKeyConstraint(
            ["connection_id", "site_id", "group_id"],
            [
                "sp_site_group_snapshots.connection_id",
                "sp_site_group_snapshots.site_id",
                "sp_site_group_snapshots.group_id",
            ],
            name="fk_sp_site_group_snapshot_members_group",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint(
            "connection_id", "site_id", "group_id", "generation", "principal_kind", "principal_ref"
        ),
    )


def downgrade() -> None:
    for table in _TABLES:
        op.drop_table(table)
