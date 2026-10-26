from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0399_agent_max_run_minutes"
down_revision: str | Sequence[str] | None = "0398_agent_instruction_revisions"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    columns = {c["name"] for c in sa.inspect(op.get_bind()).get_columns("agent_execution_profiles")}
    if "max_run_minutes" in columns:
        return
    op.add_column("agent_execution_profiles", sa.Column("max_run_minutes", sa.Integer(), nullable=True))


def downgrade() -> None:
    op.drop_column("agent_execution_profiles", "max_run_minutes")
