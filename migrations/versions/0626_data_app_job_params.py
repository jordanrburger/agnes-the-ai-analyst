from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSON, JSONB

revision = "0626_data_app_job_params"
down_revision = "0625_watch_google_chat"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("data_app_jobs", sa.Column("params", JSON(), nullable=True))
    op.add_column(
        "data_app_job_runs",
        sa.Column("params", JSONB(), nullable=False, server_default=sa.text("'{}'::jsonb")),
    )


def downgrade() -> None:
    op.drop_column("data_app_job_runs", "params")
    op.drop_column("data_app_jobs", "params")
