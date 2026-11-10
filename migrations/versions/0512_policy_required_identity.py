"""table_registry.access_policy_required_identity: a rule may require a linked identity

Revision ID: 0512_policy_required_identity
Revises: 0511_facets_correct_refusal
Create Date: 2026-11-10
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0512_policy_required_identity"
down_revision: str | Sequence[str] | None = "0511_facets_correct_refusal"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("table_registry", sa.Column("access_policy_required_identity", sa.String(), nullable=True))


def downgrade() -> None:
    op.drop_column("table_registry", "access_policy_required_identity")
