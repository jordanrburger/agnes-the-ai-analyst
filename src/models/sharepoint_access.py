from __future__ import annotations

from datetime import datetime
from enum import StrEnum

import sqlalchemy as sa
from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from src.db_pg import Base


class SpContentDependency(Base):
    __tablename__ = "sp_content_dependencies"

    id: Mapped[int] = mapped_column(BigInteger, sa.Identity(always=False), primary_key=True)
    subject_kind: Mapped[str] = mapped_column(String, nullable=False)
    subject_id: Mapped[str] = mapped_column(Text, nullable=False)
    record_kind: Mapped[str] = mapped_column(String, nullable=False)
    corpus_file_id: Mapped[str | None] = mapped_column(String, nullable=True)
    sha256: Mapped[str | None] = mapped_column(String, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("CURRENT_TIMESTAMP"), nullable=False
    )

    __table_args__ = (
        CheckConstraint(
            "subject_kind IN ('digest_version', 'memory_revision', 'agent_memory', 'chat_turn', 'chat_delivery')",
            name="ck_sp_content_dependencies_subject_kind",
        ),
        CheckConstraint(
            "record_kind IN ('legacy', 'none', 'file', 'unknown')",
            name="ck_sp_content_dependencies_record_kind",
        ),
        Index(
            "uq_sp_content_dependencies_subject",
            "subject_kind",
            "subject_id",
            unique=True,
            postgresql_where=text("corpus_file_id IS NULL"),
        ),
        Index(
            "uq_sp_content_dependencies_subject_file",
            "subject_kind",
            "subject_id",
            "corpus_file_id",
            unique=True,
            postgresql_where=text("corpus_file_id IS NOT NULL"),
        ),
    )


class PrincipalKind(StrEnum):
    ENTRA_USER = "entra_user"
    ENTRA_GROUP = "entra_group"
    M365_GROUP_OWNERS = "m365_group_owners"
    SP_SITE_GROUP = "sp_site_group"
    TENANT_MEMBERS = "tenant_members"
    TENANT_ALL = "tenant_all"


class ExclusionReason(StrEnum):
    UNMAPPED_SHAPE = "unmapped_shape"
    UNKNOWN_ROLE = "unknown_role"
    REDEEMED_LINK = "redeemed_link"


def _enum_check(column: str, values: type[StrEnum] | tuple[str, ...], name: str) -> CheckConstraint:
    allowed = [v.value for v in values] if isinstance(values, type) else list(values)
    return CheckConstraint(f"{column} IN ({', '.join(repr(v) for v in allowed)})", name=name)


DELTA_STATUSES = ("never", "running", "ok", "failed")
ACL_SET_STATUSES = ("ok", "partial", "error")
ATTEMPT_STATUSES = ("ok", "failed")
BINDING_STATES = ("verified", "unverified")
SITE_POLICY_STATUSES = ("ok", "unknown", "error")
SITE_GROUP_STATUSES = ("ok", "forbidden", "error")
POLICY_LISTS = ("access_allowed", "root_granted")
WALK_ITEM_KINDS = ("root", "folder", "file", "other")
WALK_READ_STATUSES = ("set", "not_root", "failed")


def _ts(nullable: bool = True) -> Mapped[datetime | None]:
    return mapped_column(DateTime(timezone=True), nullable=nullable)


class SpDrive(Base):
    __tablename__ = "sp_drives"

    connection_id: Mapped[str] = mapped_column(String, primary_key=True)
    drive_id: Mapped[str] = mapped_column(String, primary_key=True)
    site_id: Mapped[str] = mapped_column(String, nullable=False)
    web_url: Mapped[str] = mapped_column(Text, nullable=False)
    content_cursor: Mapped[str | None] = mapped_column(Text, nullable=True)
    acl_cursor: Mapped[str | None] = mapped_column(Text, nullable=True)
    delta_status: Mapped[str] = mapped_column(String, nullable=False, server_default=text("'never'"))
    delta_synced_at: Mapped[datetime | None] = _ts()
    content_synced_at: Mapped[datetime | None] = _ts()
    requested_gen: Mapped[int] = mapped_column(BigInteger, nullable=False, server_default=text("0"))
    completed_gen: Mapped[int] = mapped_column(BigInteger, nullable=False, server_default=text("0"))
    lease_epoch: Mapped[int] = mapped_column(BigInteger, nullable=False, server_default=text("0"))
    binding_version: Mapped[int] = mapped_column(BigInteger, nullable=False, server_default=text("0"))
    walk_started_at: Mapped[datetime | None] = _ts()
    walk_finished_at: Mapped[datetime | None] = _ts()
    walk_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    walk_stats: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    walk_epoch: Mapped[int] = mapped_column(BigInteger, nullable=False, server_default=text("0"))
    content_lease_epoch: Mapped[int] = mapped_column(BigInteger, nullable=False, server_default=text("0"))
    content_completed_gen: Mapped[int] = mapped_column(BigInteger, nullable=False, server_default=text("0"))
    content_read_at: Mapped[datetime | None] = _ts()
    acl_read_at: Mapped[datetime | None] = _ts()
    acl_gap_since: Mapped[datetime | None] = _ts()
    reconciled_at: Mapped[datetime | None] = _ts()
    walk_checkpoint: Mapped[dict | None] = mapped_column(JSONB, nullable=True)

    __table_args__ = (_enum_check("delta_status", DELTA_STATUSES, "ck_sp_drives_delta_status"),)


class SpDriveFolder(Base):
    __tablename__ = "sp_drive_folders"

    connection_id: Mapped[str] = mapped_column(String, primary_key=True)
    drive_id: Mapped[str] = mapped_column(String, primary_key=True)
    item_id: Mapped[str] = mapped_column(String, primary_key=True)
    parent_item_id: Mapped[str | None] = mapped_column(String, nullable=True)

    __table_args__ = (
        ForeignKeyConstraint(
            ["connection_id", "drive_id"],
            ["sp_drives.connection_id", "sp_drives.drive_id"],
            ondelete="CASCADE",
            name="fk_sp_drive_folders_drive",
        ),
        Index("ix_sp_drive_folders_parent", "connection_id", "drive_id", "parent_item_id"),
    )


class SpAclSet(Base):
    __tablename__ = "sp_acl_sets"

    id: Mapped[int] = mapped_column(BigInteger, sa.Identity(always=False), primary_key=True)
    connection_id: Mapped[str] = mapped_column(String, nullable=False)
    drive_id: Mapped[str] = mapped_column(String, nullable=False)
    root_item_id: Mapped[str] = mapped_column(String, nullable=False)
    parent_acl_set_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("sp_acl_sets.id", ondelete="SET NULL"), nullable=True
    )
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    principals_hash: Mapped[str | None] = mapped_column(String, nullable=True)
    status: Mapped[str] = mapped_column(String, nullable=False)
    fetched_at: Mapped[datetime | None] = _ts()
    last_attempt_at: Mapped[datetime | None] = _ts()
    last_attempt_status: Mapped[str | None] = mapped_column(String, nullable=True)
    error_detail: Mapped[str | None] = mapped_column(Text, nullable=True)

    __table_args__ = (
        ForeignKeyConstraint(
            ["connection_id", "drive_id"],
            ["sp_drives.connection_id", "sp_drives.drive_id"],
            ondelete="CASCADE",
            name="fk_sp_acl_sets_drive",
        ),
        UniqueConstraint("connection_id", "drive_id", "root_item_id", name="uq_sp_acl_sets_root"),
        _enum_check("status", ACL_SET_STATUSES, "ck_sp_acl_sets_status"),
        _enum_check("last_attempt_status", ATTEMPT_STATUSES, "ck_sp_acl_sets_last_attempt_status"),
    )


class SpAclSetPrincipal(Base):
    __tablename__ = "sp_acl_set_principals"

    acl_set_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("sp_acl_sets.id", ondelete="CASCADE"), primary_key=True
    )
    version: Mapped[int] = mapped_column(Integer, primary_key=True)
    principal_kind: Mapped[str] = mapped_column(String, primary_key=True)
    principal_ref: Mapped[str] = mapped_column(String, primary_key=True)

    __table_args__ = (_enum_check("principal_kind", PrincipalKind, "ck_sp_acl_set_principals_kind"),)


class SpAclEntryExclusion(Base):
    __tablename__ = "sp_acl_entry_exclusions"

    acl_set_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("sp_acl_sets.id", ondelete="CASCADE"), primary_key=True
    )
    version: Mapped[int] = mapped_column(Integer, primary_key=True)
    permission_id: Mapped[str] = mapped_column(String, primary_key=True)
    entry_kind: Mapped[str] = mapped_column(String, nullable=False)
    principal: Mapped[str | None] = mapped_column(Text, nullable=True)
    reason: Mapped[str] = mapped_column(String, nullable=False)
    redeemer_ids: Mapped[list | None] = mapped_column(JSONB, nullable=True)

    __table_args__ = (_enum_check("reason", ExclusionReason, "ck_sp_acl_entry_exclusions_reason"),)


class SpFileBinding(Base):
    __tablename__ = "sp_file_bindings"

    corpus_file_id: Mapped[str] = mapped_column(
        String, ForeignKey("corpus_files.id", ondelete="CASCADE"), primary_key=True
    )
    connection_id: Mapped[str] = mapped_column(String, nullable=False)
    site_id: Mapped[str] = mapped_column(String, nullable=False)
    drive_id: Mapped[str] = mapped_column(String, nullable=False)
    item_id: Mapped[str] = mapped_column(String, nullable=False)
    corpus_id: Mapped[str] = mapped_column(String, nullable=False)
    acl_set_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("sp_acl_sets.id", ondelete="SET NULL"), nullable=True
    )
    binding_state: Mapped[str] = mapped_column(String, nullable=False)
    binding_version: Mapped[int] = mapped_column(BigInteger, nullable=False)
    parent_item_id: Mapped[str | None] = mapped_column(String, nullable=True)
    bound_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("CURRENT_TIMESTAMP"), nullable=False
    )

    __table_args__ = (
        ForeignKeyConstraint(
            ["connection_id", "drive_id"],
            ["sp_drives.connection_id", "sp_drives.drive_id"],
            ondelete="CASCADE",
            name="fk_sp_file_bindings_drive",
        ),
        ForeignKeyConstraint(
            ["corpus_file_id", "corpus_id"],
            ["corpus_files.id", "corpus_files.corpus_id"],
            onupdate="CASCADE",
            ondelete="CASCADE",
            name="fk_sp_file_bindings_file_corpus",
        ),
        _enum_check("binding_state", BINDING_STATES, "ck_sp_file_bindings_state"),
        Index(
            "ix_sp_file_bindings_verified_set",
            "acl_set_id",
            "corpus_file_id",
            postgresql_where=text("binding_state = 'verified'"),
        ),
        Index("ix_sp_file_bindings_item", "connection_id", "drive_id", "item_id"),
        Index(
            "ix_sp_file_bindings_corpus_set",
            "corpus_id",
            "acl_set_id",
            postgresql_where=text("binding_state = 'verified'"),
        ),
        Index("ix_sp_file_bindings_parent", "connection_id", "drive_id", "parent_item_id"),
    )


class SpSitePolicy(Base):
    __tablename__ = "sp_site_policies"

    connection_id: Mapped[str] = mapped_column(String, primary_key=True)
    site_id: Mapped[str] = mapped_column(String, primary_key=True)
    web_url: Mapped[str] = mapped_column(Text, nullable=False)
    restricted_access: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    restricted_discovery: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    status: Mapped[str] = mapped_column(String, nullable=False)
    fetched_at: Mapped[datetime | None] = _ts()
    role_definitions_status: Mapped[str | None] = mapped_column(String, nullable=True)
    levels_without_open_items: Mapped[list | None] = mapped_column(JSONB, nullable=True)

    __table_args__ = (
        _enum_check("status", SITE_POLICY_STATUSES, "ck_sp_site_policies_status"),
        _enum_check("role_definitions_status", ATTEMPT_STATUSES, "ck_sp_site_policies_role_definitions_status"),
    )


class SpSitePolicyPrincipal(Base):
    __tablename__ = "sp_site_policy_principals"

    connection_id: Mapped[str] = mapped_column(String, primary_key=True)
    site_id: Mapped[str] = mapped_column(String, primary_key=True)
    list: Mapped[str] = mapped_column(String, primary_key=True)
    principal_kind: Mapped[str] = mapped_column(String, primary_key=True)
    principal_ref: Mapped[str] = mapped_column(String, primary_key=True)

    __table_args__ = (
        ForeignKeyConstraint(
            ["connection_id", "site_id"],
            ["sp_site_policies.connection_id", "sp_site_policies.site_id"],
            ondelete="CASCADE",
            name="fk_sp_site_policy_principals_site",
        ),
        _enum_check("list", POLICY_LISTS, "ck_sp_site_policy_principals_list"),
        _enum_check("principal_kind", PrincipalKind, "ck_sp_site_policy_principals_kind"),
    )


class SpMembershipSnapshot(Base):
    __tablename__ = "sp_membership_snapshots"

    user_id: Mapped[str] = mapped_column(String, ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(String, nullable=False)
    object_id: Mapped[str] = mapped_column(String, nullable=False)
    generation: Mapped[int] = mapped_column(BigInteger, nullable=False, server_default=text("0"))
    completed_at: Mapped[datetime | None] = _ts()
    account_enabled: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    user_type: Mapped[str | None] = mapped_column(String, nullable=True)
    last_attempt_at: Mapped[datetime | None] = _ts()
    last_attempt_status: Mapped[str | None] = mapped_column(String, nullable=True)
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    refresh_requested_at: Mapped[datetime | None] = _ts()
    attempt_started_at: Mapped[datetime | None] = _ts()

    __table_args__ = (
        _enum_check("last_attempt_status", ATTEMPT_STATUSES, "ck_sp_membership_snapshots_last_attempt_status"),
    )


DIRECTORY_RESOURCES = ("groups", "users")


class SpDirectorySync(Base):
    __tablename__ = "sp_directory_sync"

    connection_id: Mapped[str] = mapped_column(String, primary_key=True)
    resource: Mapped[str] = mapped_column(String, primary_key=True)
    delta_link: Mapped[str | None] = mapped_column(Text, nullable=True)
    next_link: Mapped[str | None] = mapped_column(Text, nullable=True)
    requested_gen: Mapped[int] = mapped_column(BigInteger, nullable=False, server_default=text("0"))
    completed_gen: Mapped[int] = mapped_column(BigInteger, nullable=False, server_default=text("0"))
    escalated_gen: Mapped[int] = mapped_column(BigInteger, nullable=False, server_default=text("0"))
    oldest_unprocessed_at: Mapped[datetime | None] = _ts()
    last_ok_at: Mapped[datetime | None] = _ts()
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    consent_denied_until: Mapped[datetime | None] = _ts()
    subscription_id: Mapped[str | None] = mapped_column(String, nullable=True)
    subscription_expires_at: Mapped[datetime | None] = _ts()
    client_state_fp: Mapped[str | None] = mapped_column(String, nullable=True)

    __table_args__ = (
        _enum_check("resource", DIRECTORY_RESOURCES, "ck_sp_directory_sync_resource"),
        Index("ix_sp_directory_sync_subscription", "subscription_id"),
    )


class SpMembershipSnapshotMember(Base):
    __tablename__ = "sp_membership_snapshot_members"

    user_id: Mapped[str] = mapped_column(
        String, ForeignKey("sp_membership_snapshots.user_id", ondelete="CASCADE"), primary_key=True
    )
    generation: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    principal_kind: Mapped[str] = mapped_column(String, primary_key=True)
    principal_ref: Mapped[str] = mapped_column(String, primary_key=True)

    __table_args__ = (_enum_check("principal_kind", PrincipalKind, "ck_sp_membership_snapshot_members_kind"),)


class SpSiteGroupSnapshot(Base):
    __tablename__ = "sp_site_group_snapshots"

    connection_id: Mapped[str] = mapped_column(String, primary_key=True)
    site_id: Mapped[str] = mapped_column(String, primary_key=True)
    group_id: Mapped[str] = mapped_column(String, primary_key=True)
    title: Mapped[str | None] = mapped_column(Text, nullable=True)
    generation: Mapped[int] = mapped_column(BigInteger, nullable=False, server_default=text("0"))
    status: Mapped[str] = mapped_column(String, nullable=False)
    completed_at: Mapped[datetime | None] = _ts()
    last_attempt_at: Mapped[datetime | None] = _ts()
    last_attempt_status: Mapped[str | None] = mapped_column(String, nullable=True)
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)

    __table_args__ = (
        _enum_check("status", SITE_GROUP_STATUSES, "ck_sp_site_group_snapshots_status"),
        _enum_check("last_attempt_status", ATTEMPT_STATUSES, "ck_sp_site_group_snapshots_last_attempt_status"),
    )


class SpSiteGroupSnapshotMember(Base):
    __tablename__ = "sp_site_group_snapshot_members"

    connection_id: Mapped[str] = mapped_column(String, primary_key=True)
    site_id: Mapped[str] = mapped_column(String, primary_key=True)
    group_id: Mapped[str] = mapped_column(String, primary_key=True)
    generation: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    principal_kind: Mapped[str] = mapped_column(String, primary_key=True)
    principal_ref: Mapped[str] = mapped_column(String, primary_key=True)

    __table_args__ = (
        ForeignKeyConstraint(
            ["connection_id", "site_id", "group_id"],
            [
                "sp_site_group_snapshots.connection_id",
                "sp_site_group_snapshots.site_id",
                "sp_site_group_snapshots.group_id",
            ],
            ondelete="CASCADE",
            name="fk_sp_site_group_snapshot_members_group",
        ),
        _enum_check("principal_kind", PrincipalKind, "ck_sp_site_group_snapshot_members_kind"),
    )


class SpWalkItem(Base):
    __tablename__ = "sp_walk_items"

    connection_id: Mapped[str] = mapped_column(String, primary_key=True)
    drive_id: Mapped[str] = mapped_column(String, primary_key=True)
    epoch: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    item_id: Mapped[str] = mapped_column(String, primary_key=True)
    parent_id: Mapped[str | None] = mapped_column(String, nullable=True)
    kind: Mapped[str] = mapped_column(String, nullable=False)
    shared: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"))

    __table_args__ = (
        ForeignKeyConstraint(
            ["connection_id", "drive_id"],
            ["sp_drives.connection_id", "sp_drives.drive_id"],
            ondelete="CASCADE",
            name="fk_sp_walk_items_drive",
        ),
        _enum_check("kind", WALK_ITEM_KINDS, "ck_sp_walk_items_kind"),
    )


class SpWalkRead(Base):
    __tablename__ = "sp_walk_reads"

    connection_id: Mapped[str] = mapped_column(String, primary_key=True)
    drive_id: Mapped[str] = mapped_column(String, primary_key=True)
    epoch: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    item_id: Mapped[str] = mapped_column(String, primary_key=True)
    status: Mapped[str] = mapped_column(String, nullable=False)
    principals: Mapped[list | None] = mapped_column(JSONB, nullable=True)
    exclusions: Mapped[list | None] = mapped_column(JSONB, nullable=True)
    site_group_entries: Mapped[list | None] = mapped_column(JSONB, nullable=True)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)

    __table_args__ = (
        ForeignKeyConstraint(
            ["connection_id", "drive_id"],
            ["sp_drives.connection_id", "sp_drives.drive_id"],
            ondelete="CASCADE",
            name="fk_sp_walk_reads_drive",
        ),
        _enum_check("status", WALK_READ_STATUSES, "ck_sp_walk_reads_status"),
    )
