from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0569_artifact_composed_parts"
down_revision: str | None = "0568_artifact_edit_details"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_ROLES = "('manifest', 'design', 'behaviour', 'content', 'data')"


def upgrade() -> None:
    op.create_table(
        "artifact_parts",
        sa.Column("artifact_id", sa.String(), nullable=False),
        sa.Column("sha256", sa.Text(), nullable=False),
        sa.Column("role", sa.Text(), nullable=False),
        sa.Column("bytes", sa.BigInteger(), nullable=False),
        sa.Column("claim_token", sa.Text(), nullable=False),
        sa.Column("claimed_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint(f"role IN {_ROLES}", name="ck_artifact_parts_role"),
        sa.ForeignKeyConstraint(
            ["artifact_id"], ["artifacts.id"], name="fk_artifact_parts_artifact", ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("artifact_id", "sha256"),
    )
    op.create_index("ix_artifact_parts_claimed_at", "artifact_parts", ["claimed_at"])
    op.create_table(
        "artifact_version_parts",
        sa.Column("artifact_id", sa.String(), nullable=False),
        sa.Column("number", sa.Integer(), nullable=False),
        sa.Column("sha256", sa.Text(), nullable=False),
        sa.Column("role", sa.Text(), nullable=False),
        sa.Column("name", sa.Text(), nullable=False, server_default=sa.text("''")),
        sa.CheckConstraint(f"role IN {_ROLES}", name="ck_artifact_version_parts_role"),
        sa.ForeignKeyConstraint(
            ["artifact_id", "number"],
            ["artifact_versions.artifact_id", "artifact_versions.number"],
            name="fk_artifact_version_parts_version",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["artifact_id", "sha256"],
            ["artifact_parts.artifact_id", "artifact_parts.sha256"],
            name="fk_artifact_version_parts_part",
        ),
        sa.PrimaryKeyConstraint("artifact_id", "number", "role", "name"),
    )
    op.create_index("ix_artifact_version_parts_part", "artifact_version_parts", ["artifact_id", "sha256"])
    op.create_table(
        "artifact_look_locks",
        sa.Column("artifact_id", sa.String(), nullable=False),
        sa.Column("design_sha256", sa.Text(), nullable=False),
        sa.Column("behaviour_sha256", sa.Text(), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("locked_by_user_id", sa.String(), nullable=True),
        sa.Column("locked_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(
            ["artifact_id"], ["artifacts.id"], name="fk_artifact_look_locks_artifact", ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("artifact_id"),
    )


def downgrade() -> None:
    op.drop_table("artifact_look_locks")
    op.drop_index("ix_artifact_version_parts_part", table_name="artifact_version_parts")
    op.drop_table("artifact_version_parts")
    op.drop_index("ix_artifact_parts_claimed_at", table_name="artifact_parts")
    op.drop_table("artifact_parts")
