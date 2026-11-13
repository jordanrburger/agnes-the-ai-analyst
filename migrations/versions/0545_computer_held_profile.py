"""computers.held_profile: the agent profile whose screen a hold hands the owner

Revision ID: 0545_computer_held_profile
Revises: 0544_semantic_dataset_links
Create Date: 2026-11-13
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0545_computer_held_profile"
down_revision: str | Sequence[str] | None = "0544_semantic_dataset_links"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("computers", sa.Column("held_profile", sa.Text(), nullable=True))


def downgrade() -> None:
    op.drop_column("computers", "held_profile")
