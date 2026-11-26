from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0672_brain_pages"
down_revision = "0671_orphan_corpus_file_grants"
branch_labels = None
depends_on = None

_NOW = sa.text("CURRENT_TIMESTAMP")


def upgrade() -> None:
    op.create_table(
        "brain_areas",
        sa.Column("id", sa.String(), primary_key=True, nullable=False),
        sa.Column("slug", sa.String(), nullable=False, unique=True),
        sa.Column("title", sa.String(), nullable=False),
        sa.Column("audience_key", sa.String(), nullable=False),
        sa.Column("artifact_id", sa.String(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=_NOW, nullable=False),
        sa.Column("retired_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index("ix_brain_areas_artifact_id", "brain_areas", ["artifact_id"])
    op.create_table(
        "brain_topics",
        sa.Column("id", sa.String(), primary_key=True, nullable=False),
        sa.Column("area_slug", sa.String(), nullable=False),
        sa.Column("slug", sa.String(), nullable=False),
        sa.Column("title", sa.String(), nullable=False),
        sa.Column("page_id", sa.String(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=_NOW, nullable=False),
        sa.Column("moved_to_topic_id", sa.String(), nullable=True),
        sa.Column("intended_area", sa.String(), nullable=True),
        sa.UniqueConstraint("area_slug", "slug", name="uq_brain_topics_area_slug"),
    )
    op.create_index("ix_brain_topics_page_id", "brain_topics", ["page_id"])
    op.create_table(
        "brain_assignments",
        sa.Column("item_id", sa.String(), primary_key=True, nullable=False),
        sa.Column("topic_id", sa.String(), sa.ForeignKey("brain_topics.id"), nullable=False),
        sa.Column("section_key", sa.String(), nullable=False),
        sa.Column("assigned_at", sa.DateTime(timezone=True), server_default=_NOW, nullable=False),
    )
    op.create_index("ix_brain_assignments_topic_id", "brain_assignments", ["topic_id"])
    op.create_table(
        "brain_restructures",
        sa.Column("id", sa.String(), primary_key=True, nullable=False),
        sa.Column("kind", sa.String(), nullable=False),
        sa.Column("from_ids", JSONB(), nullable=False),
        sa.Column("to_ids", JSONB(), nullable=False),
        sa.Column("previous", JSONB(), server_default=sa.text("'{}'::jsonb"), nullable=False),
        sa.Column("reason", sa.String(), nullable=False),
        sa.Column("requested_by_thread_id", sa.String(), nullable=True),
        sa.Column("applied_at", sa.DateTime(timezone=True), server_default=_NOW, nullable=False),
        sa.Column("reverted_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint("kind in ('rename','split','merge','move')", name="ck_brain_restructures_kind"),
    )
    op.create_table(
        "brain_comment_links",
        sa.Column("thread_id", sa.String(), primary_key=True, nullable=False),
        sa.Column("artifact_id", sa.String(), nullable=False),
        sa.Column("page_id", sa.String(), nullable=False),
        sa.Column("kind", sa.String(), nullable=False),
        sa.Column("item_id", sa.String(), nullable=True),
        sa.Column("signal_id", sa.String(), nullable=True),
        sa.Column("state", sa.String(), server_default="open", nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=_NOW, nullable=False),
        sa.Column("replied_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_checked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("arranged_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint("kind in ('statement','page','structure')", name="ck_brain_comment_links_kind"),
        sa.CheckConstraint("state in ('open','replied')", name="ck_brain_comment_links_state"),
    )
    op.create_index("ix_brain_comment_links_state_created", "brain_comment_links", ["state", "created_at"])
    op.create_index("ix_brain_comment_links_page_id", "brain_comment_links", ["page_id"])
    op.create_table(
        "brain_page_state",
        sa.Column("page_id", sa.String(), primary_key=True, nullable=False),
        sa.Column("statements_hash", sa.String(), nullable=False),
        sa.Column("summary", sa.String(), nullable=False),
        sa.Column("published_revision", sa.Integer(), nullable=False),
    )


def downgrade() -> None:
    op.drop_table("brain_page_state")
    op.drop_index("ix_brain_comment_links_page_id", table_name="brain_comment_links")
    op.drop_index("ix_brain_comment_links_state_created", table_name="brain_comment_links")
    op.drop_table("brain_comment_links")
    op.drop_table("brain_restructures")
    op.drop_index("ix_brain_assignments_topic_id", table_name="brain_assignments")
    op.drop_table("brain_assignments")
    op.drop_index("ix_brain_topics_page_id", table_name="brain_topics")
    op.drop_table("brain_topics")
    op.drop_index("ix_brain_areas_artifact_id", table_name="brain_areas")
    op.drop_table("brain_areas")
