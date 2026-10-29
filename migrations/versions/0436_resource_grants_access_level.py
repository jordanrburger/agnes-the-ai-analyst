from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0436_resource_grants_access_level"
down_revision: str | Sequence[str] | None = "0435_ops_memory_cost_columns"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_CHECK = "ck_resource_grants_access_level"


def upgrade() -> None:
    columns = {c["name"] for c in sa.inspect(op.get_bind()).get_columns("resource_grants")}
    if "access_level" not in columns:
        op.add_column(
            "resource_grants",
            sa.Column("access_level", sa.String(), nullable=False, server_default=sa.text("'read'")),
        )
    checks = {c["name"] for c in sa.inspect(op.get_bind()).get_check_constraints("resource_grants")}
    if _CHECK not in checks:
        op.create_check_constraint(
            _CHECK,
            "resource_grants",
            "access_level = 'read' OR (access_level = 'edit' AND resource_type = 'collection')",
        )


def downgrade() -> None:
    op.drop_constraint(_CHECK, "resource_grants", type_="check")
    op.drop_column("resource_grants", "access_level")
