"""artifact_working_copies and artifact_versions.publish_token: private editor drafts and publish idempotency

Revision ID: 0381_artifact_working_copies
Revises: 0380_knowledge_repository_index
Create Date: 2026-10-22
"""

from __future__ import annotations

import logging
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0381_artifact_working_copies"
down_revision: str | Sequence[str] | None = "0380_knowledge_repository_index"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

logger = logging.getLogger(__name__)

_UNIQUE_TOKEN = "uq_artifact_versions_publish_token"
_LOOKUP_TOKEN = "ix_artifact_versions_publish_token"
_LARGE_TABLE_ROW_THRESHOLD = 1_000_000
_CONCURRENT_BUILD_SQL = (
    f"CREATE UNIQUE INDEX CONCURRENTLY IF NOT EXISTS {_UNIQUE_TOKEN} "
    "ON artifact_versions (artifact_id, publish_token) WHERE publish_token IS NOT NULL; "
    f"CREATE INDEX CONCURRENTLY IF NOT EXISTS {_LOOKUP_TOKEN} "
    "ON artifact_versions (publish_token) WHERE publish_token IS NOT NULL;"
)


def _indexes(table: str) -> set[str]:
    return {i["name"] for i in sa.inspect(op.get_bind()).get_indexes(table)}


def upgrade() -> None:
    inspector = sa.inspect(op.get_bind())
    tables = set(inspector.get_table_names())
    if "artifact_versions" in tables:
        if "publish_token" not in {c["name"] for c in inspector.get_columns("artifact_versions")}:
            op.add_column("artifact_versions", sa.Column("publish_token", sa.String(), nullable=True))
        existing = _indexes("artifact_versions")
        row_count = op.get_bind().execute(sa.text("SELECT COUNT(*) FROM artifact_versions")).scalar() or 0
        if row_count > _LARGE_TABLE_ROW_THRESHOLD:
            logger.warning(
                "artifact_versions has %d rows (over the %d in-place-build threshold), so the publish_token "
                "indexes are not built during the startup migration. Publishing still works without them; "
                "the token lookup is slower and the duplicate-token backstop is absent. "
                "Run this once, off-peak: %s",
                row_count,
                _LARGE_TABLE_ROW_THRESHOLD,
                _CONCURRENT_BUILD_SQL,
            )
        else:
            if _UNIQUE_TOKEN not in existing:
                op.create_index(
                    _UNIQUE_TOKEN,
                    "artifact_versions",
                    ["artifact_id", "publish_token"],
                    unique=True,
                    postgresql_where=sa.text("publish_token IS NOT NULL"),
                )
            if _LOOKUP_TOKEN not in existing:
                op.create_index(
                    _LOOKUP_TOKEN,
                    "artifact_versions",
                    ["publish_token"],
                    postgresql_where=sa.text("publish_token IS NOT NULL"),
                )
    if "artifact_working_copies" not in tables:
        op.create_table(
            "artifact_working_copies",
            sa.Column("id", sa.String(), nullable=False),
            sa.Column("owner_user_id", sa.String(), nullable=False),
            sa.Column("artifact_id", sa.String(), nullable=True),
            sa.Column("title", sa.Text(), server_default=sa.text("''"), nullable=False),
            sa.Column("markdown", sa.Text(), server_default=sa.text("''"), nullable=False),
            sa.Column("mode", sa.String(), server_default=sa.text("'document'"), nullable=False),
            sa.Column("revision", sa.Integer(), server_default=sa.text("1"), nullable=False),
            sa.Column("base_version", sa.Integer(), nullable=True),
            sa.Column("published_revision", sa.Integer(), nullable=True),
            sa.Column("published_version", sa.Integer(), nullable=True),
            sa.Column(
                "created_at", sa.DateTime(timezone=True), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False
            ),
            sa.Column(
                "updated_at", sa.DateTime(timezone=True), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False
            ),
            sa.CheckConstraint("mode IN ('document', 'slides')", name="ck_artifact_working_copies_mode"),
            sa.ForeignKeyConstraint(["owner_user_id"], ["users.id"], ondelete="CASCADE"),
            sa.ForeignKeyConstraint(["artifact_id"], ["artifacts.id"], ondelete="SET NULL"),
            sa.PrimaryKeyConstraint("id"),
        )
        op.create_index("ix_artifact_working_copies_owner", "artifact_working_copies", ["owner_user_id", "updated_at"])
        op.create_index(
            "uq_artifact_working_copies_artifact_owner",
            "artifact_working_copies",
            ["artifact_id", "owner_user_id"],
            unique=True,
            postgresql_where=sa.text("artifact_id IS NOT NULL"),
        )


def downgrade() -> None:
    inspector = sa.inspect(op.get_bind())
    tables = set(inspector.get_table_names())
    if "artifact_working_copies" in tables:
        op.drop_table("artifact_working_copies")
    if "artifact_versions" in tables:
        existing = _indexes("artifact_versions")
        for name in (_LOOKUP_TOKEN, _UNIQUE_TOKEN):
            if name in existing:
                op.drop_index(name, table_name="artifact_versions")
        if "publish_token" in {c["name"] for c in inspector.get_columns("artifact_versions")}:
            op.drop_column("artifact_versions", "publish_token")
