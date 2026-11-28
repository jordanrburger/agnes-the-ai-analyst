from __future__ import annotations

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "0633_data_app_agent_list"
down_revision = "0632_nav_pins"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "data_app_agent_access",
        sa.Column("allowed_agent_ids", postgresql.JSONB(), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("data_app_agent_access", "allowed_agent_ids")
