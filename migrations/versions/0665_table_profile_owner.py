"""Every table profile belongs to one registered table

Revision ID: 0665_table_profile_owner
Revises: 0664_revoke_orphan_credentials
Create Date: 2026-11-26
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0665_table_profile_owner"
down_revision: str | Sequence[str] | None = "0664_revoke_orphan_credentials"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

FK_NAME = "fk_table_profiles_table_registry"


def upgrade() -> None:
    op.execute(sa.text("DELETE FROM table_profiles"))
    op.create_foreign_key(FK_NAME, "table_profiles", "table_registry", ["table_id"], ["id"], ondelete="CASCADE")


def downgrade() -> None:
    op.drop_constraint(FK_NAME, "table_profiles", type_="foreignkey")
