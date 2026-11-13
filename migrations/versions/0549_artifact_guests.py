from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0549_artifact_guests"
down_revision: str | Sequence[str] | None = "0548_artifact_comment_asset_refs"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "artifact_guests",
        sa.Column("id", sa.String(), primary_key=True),
        sa.Column("artifact_id", sa.String(), sa.ForeignKey("artifacts.id", ondelete="CASCADE"), nullable=False),
        sa.Column("email_canonical", sa.Text(), nullable=False),
        sa.Column("display_name", sa.Text(), nullable=False),
        sa.Column("level", sa.String(), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("invited_by", sa.String(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("last_sign_in_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("generation", sa.BigInteger(), nullable=False, server_default=sa.text("0")),
        sa.CheckConstraint("level IN ('read', 'contribute')", name="ck_artifact_guests_level"),
        sa.CheckConstraint(
            "char_length(email_canonical) BETWEEN 3 AND 254 AND email_canonical = lower(email_canonical)",
            name="ck_artifact_guests_email",
        ),
        sa.CheckConstraint("char_length(display_name) BETWEEN 1 AND 120", name="ck_artifact_guests_name"),
        sa.CheckConstraint("generation >= 0", name="ck_artifact_guests_generation"),
    )
    op.create_index(
        "uq_artifact_guests_artifact_email", "artifact_guests", ["artifact_id", "email_canonical"], unique=True
    )
    op.create_table(
        "artifact_guest_challenges",
        sa.Column("id", sa.String(), primary_key=True),
        sa.Column("guest_id", sa.String(), sa.ForeignKey("artifact_guests.id", ondelete="CASCADE"), nullable=False),
        sa.Column("link_verifier", sa.Text(), nullable=False),
        sa.Column("code_verifier", sa.Text(), nullable=False),
        sa.Column("attempts", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("consumed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("generation", sa.BigInteger(), nullable=False),
        sa.Column("epoch", sa.BigInteger(), nullable=False),
        sa.CheckConstraint("attempts >= 0", name="ck_artifact_guest_challenges_attempts"),
    )
    op.create_index(
        "ix_artifact_guest_challenges_guest_created", "artifact_guest_challenges", ["guest_id", "created_at"]
    )
    op.create_table(
        "artifact_guest_epoch",
        sa.Column("id", sa.SmallInteger(), primary_key=True, autoincrement=False),
        sa.Column("epoch", sa.BigInteger(), nullable=False, server_default=sa.text("0")),
        sa.Column("observed_on", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.CheckConstraint("id = 1", name="ck_artifact_guest_epoch_single_row"),
        sa.CheckConstraint("epoch >= 0", name="ck_artifact_guest_epoch_epoch"),
    )
    op.execute("INSERT INTO artifact_guest_epoch (id, epoch, observed_on) VALUES (1, 0, false)")
    for table, name in (
        ("artifact_comment_threads", "ck_pub_comment_threads_one_author"),
        ("artifact_comment_replies", "ck_pub_comment_replies_one_author"),
    ):
        op.add_column(
            table,
            sa.Column(
                "author_guest_id",
                sa.String(),
                sa.ForeignKey("artifact_guests.id", ondelete="SET NULL"),
                nullable=True,
            ),
        )
        op.create_check_constraint(name, table, "author_user_id IS NULL OR author_guest_id IS NULL")


def downgrade() -> None:
    for table, name in (
        ("artifact_comment_replies", "ck_pub_comment_replies_one_author"),
        ("artifact_comment_threads", "ck_pub_comment_threads_one_author"),
    ):
        op.drop_constraint(name, table, type_="check")
        op.drop_column(table, "author_guest_id")
    op.drop_table("artifact_guest_epoch")
    op.drop_index("ix_artifact_guest_challenges_guest_created", table_name="artifact_guest_challenges")
    op.drop_table("artifact_guest_challenges")
    op.drop_index("uq_artifact_guests_artifact_email", table_name="artifact_guests")
    op.drop_table("artifact_guests")
