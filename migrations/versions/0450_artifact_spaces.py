import sqlalchemy as sa
from alembic import op

revision = "0450_artifact_spaces"
down_revision = "0449_knowledge_repo_capture"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "artifact_agent_content_grants",
        sa.Column("artifact_id", sa.String, sa.ForeignKey("artifacts.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("agent_id", sa.String, sa.ForeignKey("agents.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("granted_by", sa.String, sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
    )
    op.create_table(
        "artifact_pages",
        sa.Column("id", sa.String, primary_key=True),
        sa.Column("artifact_id", sa.String, sa.ForeignKey("artifacts.id", ondelete="CASCADE"), nullable=False),
        sa.Column("title", sa.Text, nullable=False),
        sa.Column("position", sa.Integer, nullable=False, server_default=sa.text("0")),
        sa.Column("head_version", sa.Integer, nullable=True),
        sa.Column("latest_version", sa.Integer, nullable=False, server_default=sa.text("0")),
        sa.Column("trashed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
    )
    op.create_index("ix_artifact_pages_parent", "artifact_pages", ["artifact_id"])
    op.create_table(
        "artifact_page_versions",
        sa.Column("page_id", sa.String, sa.ForeignKey("artifact_pages.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("number", sa.Integer, primary_key=True),
        sa.Column("state", sa.String, nullable=False, server_default=sa.text("'reserved'")),
        sa.Column("title", sa.Text, nullable=False),
        sa.Column("note", sa.Text, nullable=True),
        sa.Column("base_version", sa.Integer, nullable=True),
        sa.Column("author_user_id", sa.String, nullable=True),
        sa.Column("author_agent_id", sa.String, nullable=True),
        sa.Column("html_key", sa.Text, nullable=False),
        sa.Column("source_key", sa.Text, nullable=False),
        sa.Column("html_bytes", sa.BigInteger, nullable=False, server_default=sa.text("0")),
        sa.Column("source_bytes", sa.BigInteger, nullable=False, server_default=sa.text("0")),
        sa.Column("html_sha256", sa.String, nullable=True),
        sa.Column("publish_token", sa.String, nullable=True),
        sa.Column("reserved_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("finalized_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint("state IN ('reserved', 'live')", name="ck_artifact_page_versions_state"),
        sa.UniqueConstraint("page_id", "publish_token", name="uq_artifact_page_versions_token"),
    )
    op.create_table(
        "artifact_collections",
        sa.Column("artifact_id", sa.String, sa.ForeignKey("artifacts.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("created_by", sa.String, sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
    )
    op.create_table(
        "artifact_collection_members",
        sa.Column(
            "collection_artifact_id",
            sa.String,
            sa.ForeignKey("artifact_collections.artifact_id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("member_artifact_id", sa.String, sa.ForeignKey("artifacts.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("position", sa.Integer, nullable=False, server_default=sa.text("0")),
        sa.Column("created_by", sa.String, sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.CheckConstraint("collection_artifact_id <> member_artifact_id", name="ck_artifact_collection_members_self"),
        sa.CheckConstraint("position >= 0", name="ck_artifact_collection_members_position"),
    )
    op.create_index("ix_artifact_collection_members_member", "artifact_collection_members", ["member_artifact_id"])


def downgrade() -> None:
    op.drop_table("artifact_agent_content_grants")
    op.drop_table("artifact_collection_members")
    op.drop_table("artifact_collections")
    op.drop_table("artifact_page_versions")
    op.drop_table("artifact_pages")
