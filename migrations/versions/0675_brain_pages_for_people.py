from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0675_brain_pages_for_people"
down_revision = "0674_brain_pages"
branch_labels = None
depends_on = None

_NOW = sa.text("CURRENT_TIMESTAMP")
_NEW_KINDS = "kind in ('pending','correction','new_knowledge','structure','none')"
_OLD_KINDS = "kind in ('statement','page','structure')"


def upgrade() -> None:
    op.add_column("brain_topics", sa.Column("artifact_id", sa.String(), nullable=True))
    op.create_index("ix_brain_topics_artifact_id", "brain_topics", ["artifact_id"])
    op.drop_index("ix_brain_topics_page_id", table_name="brain_topics")
    op.drop_column("brain_topics", "page_id")
    op.drop_column("brain_page_state", "summary")
    op.add_column(
        "brain_page_state",
        sa.Column("sentences", JSONB(), server_default=sa.text("'{}'::jsonb"), nullable=False),
    )
    op.drop_constraint("ck_brain_comment_links_kind", "brain_comment_links", type_="check")
    op.execute("UPDATE brain_comment_links SET kind = 'correction' WHERE kind = 'statement'")
    op.execute("UPDATE brain_comment_links SET kind = 'new_knowledge' WHERE kind = 'page'")
    op.create_check_constraint("ck_brain_comment_links_kind", "brain_comment_links", _NEW_KINDS)
    op.create_table(
        "brain_comment_link_items",
        sa.Column(
            "thread_id",
            sa.String(),
            sa.ForeignKey("brain_comment_links.thread_id", ondelete="CASCADE"),
            primary_key=True,
            nullable=False,
        ),
        sa.Column("item_id", sa.String(), primary_key=True, nullable=False),
        sa.Column("signal_id", sa.String(), nullable=True),
        sa.Column("outcome", sa.String(), nullable=True),
    )
    op.create_table(
        "brain_audit_runs",
        sa.Column("id", sa.String(), primary_key=True, nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), server_default=_NOW, nullable=False),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("model", sa.String(), nullable=False),
        sa.Column("pages", sa.Integer(), server_default="0", nullable=False),
        sa.Column("pages_with_findings", sa.Integer(), server_default="0", nullable=False),
        sa.Column("claims", sa.Integer(), server_default="0", nullable=False),
        sa.Column("unsupported", sa.Integer(), server_default="0", nullable=False),
        sa.Column("dropped", sa.Integer(), server_default="0", nullable=False),
        sa.Column("blended", sa.Integer(), server_default="0", nullable=False),
        sa.Column("failed", sa.Integer(), server_default="0", nullable=False),
        sa.Column("error_rate", sa.Float(), nullable=True),
    )
    op.create_table(
        "brain_page_audits",
        sa.Column("id", sa.String(), primary_key=True, nullable=False),
        sa.Column("run_id", sa.String(), sa.ForeignKey("brain_audit_runs.id"), nullable=False),
        sa.Column("artifact_id", sa.String(), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column("findings", JSONB(), nullable=False),
        sa.Column("claims", sa.Integer(), nullable=False),
        sa.Column("problems", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=_NOW, nullable=False),
        sa.Column("resolved_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index("ix_brain_page_audits_artifact_open", "brain_page_audits", ["artifact_id", "resolved_at"])


def downgrade() -> None:
    op.drop_index("ix_brain_page_audits_artifact_open", table_name="brain_page_audits")
    op.drop_table("brain_page_audits")
    op.drop_table("brain_audit_runs")
    op.drop_table("brain_comment_link_items")
    op.drop_constraint("ck_brain_comment_links_kind", "brain_comment_links", type_="check")
    op.execute("UPDATE brain_comment_links SET kind = 'statement' WHERE kind IN ('correction','pending','none')")
    op.execute("UPDATE brain_comment_links SET kind = 'page' WHERE kind = 'new_knowledge'")
    op.create_check_constraint("ck_brain_comment_links_kind", "brain_comment_links", _OLD_KINDS)
    op.drop_column("brain_page_state", "sentences")
    op.add_column(
        "brain_page_state",
        sa.Column("summary", sa.String(), server_default="", nullable=False),
    )
    op.alter_column("brain_page_state", "summary", server_default=None)
    op.add_column("brain_topics", sa.Column("page_id", sa.String(), nullable=True))
    op.create_index("ix_brain_topics_page_id", "brain_topics", ["page_id"])
    op.drop_index("ix_brain_topics_artifact_id", table_name="brain_topics")
    op.drop_column("brain_topics", "artifact_id")
