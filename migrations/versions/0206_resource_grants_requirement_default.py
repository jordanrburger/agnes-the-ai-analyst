from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0206_grant_requirement_default"
down_revision: str | None = "0205_cs_example_imports"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("UPDATE resource_grants SET requirement = 'available' WHERE requirement IS NULL")
    op.alter_column(
        "resource_grants",
        "requirement",
        existing_type=sa.String(),
        server_default=sa.text("'available'"),
        nullable=False,
    )


def downgrade() -> None:
    op.alter_column(
        "resource_grants",
        "requirement",
        existing_type=sa.String(),
        server_default=None,
        nullable=True,
    )
