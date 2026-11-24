from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0642_pkg_quality_reports"
down_revision = "0641_chat_card_facts"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "data_package_quality_reports",
        sa.Column(
            "package_id",
            sa.String(),
            sa.ForeignKey("data_packages.id", ondelete="CASCADE"),
            primary_key=True,
            nullable=False,
        ),
        sa.Column("document", JSONB(), nullable=False),
        sa.Column("schema", sa.String(), nullable=False),
        sa.Column("measured_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("published_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "received_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.Column("received_by", sa.String(), nullable=True),
    )
    op.create_index(
        "ix_data_package_quality_reports_measured_at",
        "data_package_quality_reports",
        ["measured_at"],
    )


def downgrade() -> None:
    op.drop_index("ix_data_package_quality_reports_measured_at", table_name="data_package_quality_reports")
    op.drop_table("data_package_quality_reports")
