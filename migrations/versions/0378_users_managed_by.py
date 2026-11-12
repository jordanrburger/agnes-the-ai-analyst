"""users.managed_by: the operator-set mark of a protected identity

Revision ID: 0378_users_managed_by
Revises: 0377_directory_attributes
Create Date: 2026-10-21
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0378_users_managed_by"
down_revision: str | Sequence[str] | None = "0377_directory_attributes"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("users", sa.Column("managed_by", sa.String(), nullable=True))


def downgrade() -> None:
    op.drop_column("users", "managed_by")
