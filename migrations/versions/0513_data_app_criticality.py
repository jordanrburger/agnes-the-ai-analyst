from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0513_data_app_criticality"
down_revision: str | None = "0512_policy_required_identity"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "data_apps",
        sa.Column("criticality", sa.Integer(), nullable=False, server_default="3"),
    )
    op.create_check_constraint("ck_data_apps_criticality", "data_apps", "criticality IN (1, 2, 3)")


def downgrade() -> None:
    op.drop_constraint("ck_data_apps_criticality", "data_apps", type_="check")
    op.drop_column("data_apps", "criticality")
