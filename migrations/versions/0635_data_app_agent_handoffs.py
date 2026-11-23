from __future__ import annotations

from alembic import op
import sqlalchemy as sa

revision = "0635_data_app_agent_handoffs"
down_revision = "0634_artifact_section_templates"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "data_app_agent_access",
        sa.Column("handoffs_approved", sa.Boolean(), nullable=False, server_default=sa.text("false")),
    )


def downgrade() -> None:
    op.drop_column("data_app_agent_access", "handoffs_approved")
