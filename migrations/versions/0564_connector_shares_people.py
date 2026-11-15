"""issue_connectors.shares_people: a connector opted in to the people of each group responder

Revision ID: 0564_connector_shares_people
Revises: 0563_issue_answer_holds
Create Date: 2026-11-15
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0564_connector_shares_people"
down_revision: str | Sequence[str] | None = "0563_issue_answer_holds"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "issue_connectors", sa.Column("shares_people", sa.Boolean(), nullable=False, server_default=sa.text("false"))
    )


def downgrade() -> None:
    op.drop_column("issue_connectors", "shares_people")
