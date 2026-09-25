"""artifacts — self-contained documents published at a stable link.

Port of the KBC Artifact Hub into Agnes (issue #2502); spec
``docs/superpowers/specs/2026-09-15-publications-design.md`` §5. Ten new
tables: the artifact and its numbered versions, the above-read grant
levels, inline comment threads and their replies, guest invitations, the
quota counters, the durable blob-deletion outbox, and design systems with
their versions.

PG-ONLY (A3 PG-first ratchet — ``CLAUDE.md`` -> "Dual-backend discipline"):
brand-new app-state tables, so this Alembic revision is the ONLY schema
step. There is deliberately no matching ``_vN_to_v(N+1)`` in ``src/db.py``
and no DuckDB repository sibling; a DuckDB-backed instance answers the
typed ``501 requires_postgres_backend`` instead.

Two modelling notes worth keeping next to the DDL:

- ``artifacts.head_version`` carries NO composite FK to
  ``artifact_versions``. Promote/delete recompute the head inside the
  same transaction that moves the version, and a real FK would have to be
  DEFERRABLE to survive the intermediate state. The single writer is
  ``ArtifactsPgRepository.recompute_head``.
- ``artifact_counters`` puts the time bucket IN the primary key, so a
  quota window rolls over by writing a different row rather than by
  resetting one — which is what keeps ``bump_counter`` a single atomic
  upsert with no read-modify-write.

Revision ID: 0153_artifacts
Revises: 0152_feedback_external_outcome
Create Date: 2026-09-15
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0153_artifacts"
down_revision: str | None = "0152_feedback_external_outcome"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    bind = op.get_bind()
    insp = sa.inspect(bind)
    if "artifacts" in set(insp.get_table_names()):
        return

    op.create_table(
        "artifacts",
        sa.Column("id", sa.String(), primary_key=True),
        sa.Column("share_id", sa.String(), nullable=False, unique=True),
        sa.Column("owner_user_id", sa.String(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("created_by_agent_id", sa.String(), nullable=True),
        sa.Column("created_by_context", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("visibility", sa.String(), nullable=False, server_default=sa.text("'instance'")),
        sa.Column("instance_audience", sa.String(), nullable=False, server_default=sa.text("'shared'")),
        sa.Column("password_hash", sa.Text(), nullable=True),
        sa.Column("password_epoch", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("status", sa.String(), nullable=False, server_default=sa.text("'draft'")),
        sa.Column("trashed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("head_mode", sa.String(), nullable=False, server_default=sa.text("'latest'")),
        sa.Column("head_version", sa.Integer(), nullable=True),
        sa.Column("next_version", sa.Integer(), nullable=False, server_default=sa.text("1")),
        sa.Column("accept_versions_mode", sa.String(), nullable=False, server_default=sa.text("'off'")),
        sa.Column("comments_mode", sa.String(), nullable=False, server_default=sa.text("'anyone'")),
        sa.Column("reader_menu", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column("design_system_ref", sa.String(), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")
        ),
    )
    op.create_index("ix_artifacts_owner", "artifacts", ["owner_user_id"])
    op.create_index("ix_artifacts_status", "artifacts", ["status"])

    op.create_table(
        "artifact_versions",
        sa.Column(
            "artifact_id",
            sa.String(),
            sa.ForeignKey("artifacts.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("number", sa.Integer(), primary_key=True),
        sa.Column("state", sa.String(), nullable=False, server_default=sa.text("'reserved'")),
        sa.Column("author_user_id", sa.String(), nullable=True),
        sa.Column("author_guest_id", sa.String(), nullable=True),
        sa.Column("author_agent_id", sa.String(), nullable=True),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("note", sa.Text(), nullable=True),
        sa.Column("base_version", sa.Integer(), nullable=True),
        sa.Column("source_type", sa.String(), nullable=False),
        sa.Column("html_key", sa.Text(), nullable=False),
        sa.Column("source_key", sa.Text(), nullable=True),
        sa.Column("html_bytes", sa.BigInteger(), nullable=False, server_default=sa.text("0")),
        sa.Column("source_bytes", sa.BigInteger(), nullable=False, server_default=sa.text("0")),
        sa.Column("html_sha256", sa.String(), nullable=True),
        sa.Column("design_system_ref", sa.String(), nullable=True),
        sa.Column(
            "reserved_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")
        ),
        sa.Column("finalized_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index("ix_artifact_versions_state", "artifact_versions", ["artifact_id", "state"])

    op.create_table(
        "artifact_grants",
        sa.Column(
            "artifact_id",
            sa.String(),
            sa.ForeignKey("artifacts.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column(
            "group_id",
            sa.String(),
            sa.ForeignKey("user_groups.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("level", sa.String(), nullable=False),
        sa.Column("assigned_by", sa.String(), nullable=True),
        sa.Column(
            "assigned_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")
        ),
    )

    op.create_table(
        "artifact_comment_threads",
        sa.Column("id", sa.String(), primary_key=True),
        sa.Column(
            "artifact_id",
            sa.String(),
            sa.ForeignKey("artifacts.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("version_number", sa.Integer(), nullable=False),
        sa.Column("selector", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("body", sa.Text(), nullable=False),
        sa.Column("author_user_id", sa.String(), nullable=True),
        sa.Column("author_guest_id", sa.String(), nullable=True),
        sa.Column("resolved", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("resolved_by", sa.String(), nullable=True),
        sa.Column("resolved_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")
        ),
    )
    op.create_index(
        "ix_pub_comment_threads_pub_version",
        "artifact_comment_threads",
        ["artifact_id", "version_number"],
    )

    op.create_table(
        "artifact_comment_replies",
        sa.Column("id", sa.String(), primary_key=True),
        sa.Column(
            "thread_id",
            sa.String(),
            sa.ForeignKey("artifact_comment_threads.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("body", sa.Text(), nullable=False),
        sa.Column("author_user_id", sa.String(), nullable=True),
        sa.Column("author_guest_id", sa.String(), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")
        ),
    )
    op.create_index("ix_pub_comment_replies_thread", "artifact_comment_replies", ["thread_id"])

    op.create_table(
        "artifact_invitations",
        sa.Column("id", sa.String(), primary_key=True),
        sa.Column(
            "artifact_id",
            sa.String(),
            sa.ForeignKey("artifacts.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("secret_hash", sa.Text(), nullable=False),
        sa.Column("created_by", sa.String(), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_used_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")
        ),
    )
    op.create_index("ix_pub_invitations_pub", "artifact_invitations", ["artifact_id"])

    op.create_table(
        "artifact_counters",
        sa.Column("scope", sa.String(), primary_key=True),
        sa.Column("key", sa.String(), primary_key=True),
        sa.Column("bucket", sa.String(), primary_key=True),
        sa.Column("value", sa.Integer(), nullable=False, server_default=sa.text("0")),
    )

    op.create_table(
        "artifact_blob_deletions",
        sa.Column("id", sa.String(), primary_key=True),
        sa.Column("object_key", sa.Text(), nullable=False),
        sa.Column("artifact_id", sa.String(), nullable=True),
        sa.Column(
            "requested_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")
        ),
        sa.Column("attempts", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.Column("done_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index("ix_pub_blob_deletions_pending", "artifact_blob_deletions", ["done_at"])

    op.create_table(
        "design_systems",
        sa.Column("id", sa.String(), primary_key=True),
        sa.Column("slug", sa.String(), nullable=False, unique=True),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("owner_user_id", sa.String(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("forked_from", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("next_version", sa.Integer(), nullable=False, server_default=sa.text("1")),
        sa.Column("head_version", sa.Integer(), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")
        ),
    )
    op.create_index("ix_design_systems_owner", "design_systems", ["owner_user_id"])

    op.create_table(
        "design_system_versions",
        sa.Column(
            "design_system_id",
            sa.String(),
            sa.ForeignKey("design_systems.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("number", sa.Integer(), primary_key=True),
        sa.Column("bundle_key", sa.Text(), nullable=False),
        sa.Column("bundle_sha256", sa.String(), nullable=False),
        sa.Column("bundle_bytes", sa.BigInteger(), nullable=False),
        sa.Column("author_user_id", sa.String(), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")
        ),
    )


def downgrade() -> None:
    bind = op.get_bind()
    insp = sa.inspect(bind)
    present = set(insp.get_table_names())

    # Reverse dependency order: children before the tables they reference.
    for table, indexes in (
        ("design_system_versions", ()),
        ("design_systems", ("ix_design_systems_owner",)),
        ("artifact_blob_deletions", ("ix_pub_blob_deletions_pending",)),
        ("artifact_counters", ()),
        ("artifact_invitations", ("ix_pub_invitations_pub",)),
        ("artifact_comment_replies", ("ix_pub_comment_replies_thread",)),
        ("artifact_comment_threads", ("ix_pub_comment_threads_pub_version",)),
        ("artifact_grants", ()),
        ("artifact_versions", ("ix_artifact_versions_state",)),
        ("artifacts", ("ix_artifacts_status", "ix_artifacts_owner")),
    ):
        if table not in present:
            continue
        existing = {ix["name"] for ix in insp.get_indexes(table)}
        for index in indexes:
            if index in existing:
                op.drop_index(index, table_name=table)
        op.drop_table(table)
