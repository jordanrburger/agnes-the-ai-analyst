from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0498_copilot_gateway_foreground"
down_revision = "0497_copilot_background_runs"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "copilot_background_runs",
        sa.Column("parent_executor_kind", sa.String(), nullable=False, server_default=sa.text("'native'")),
    )
    op.create_check_constraint(
        "ck_copilot_background_executor_kind",
        "copilot_background_runs",
        "parent_executor_kind IN ('native', 'gateway')",
    )
    op.create_check_constraint(
        "ck_copilot_background_executor_ref",
        "copilot_background_runs",
        "(parent_executor_kind='gateway' AND sandbox_id ~ '^copilot-gateway:[0-9a-f]{32}$') OR (parent_executor_kind='native' AND sandbox_id NOT LIKE 'copilot-gateway:%')",
    )


def downgrade() -> None:
    if (
        op.get_bind()
        .execute(sa.text("SELECT 1 FROM copilot_background_runs WHERE parent_executor_kind='gateway' LIMIT 1"))
        .first()
    ):
        raise RuntimeError("Retire gateway background bindings before downgrading")
    op.drop_constraint("ck_copilot_background_executor_ref", "copilot_background_runs", type_="check")
    op.drop_constraint("ck_copilot_background_executor_kind", "copilot_background_runs", type_="check")
    op.drop_column("copilot_background_runs", "parent_executor_kind")
