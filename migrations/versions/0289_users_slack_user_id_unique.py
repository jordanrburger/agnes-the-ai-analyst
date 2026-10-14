"""one account per Slack identity: clear ambiguous users.slack_user_id values and make the column unique

Revision ID: 0289_users_slack_user_id_unique
Revises: 0288_drop_empty_analyst_facets
Create Date: 2026-10-14
"""

from __future__ import annotations

import logging
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0289_users_slack_user_id_unique"
down_revision: str | Sequence[str] | None = "0288_drop_empty_analyst_facets"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

logger = logging.getLogger("alembic.runtime.migration")

CONSTRAINT = "users_slack_user_id_key"

CLEAR_AMBIGUOUS = """
UPDATE users SET slack_user_id = NULL
WHERE slack_user_id IN (
    SELECT slack_user_id FROM users
    WHERE slack_user_id IS NOT NULL
    GROUP BY slack_user_id
    HAVING COUNT(*) > 1
)
"""


def upgrade() -> None:
    cleared = op.get_bind().execute(sa.text(CLEAR_AMBIGUOUS)).rowcount
    if cleared:
        logger.warning("cleared %d ambiguous users.slack_user_id values; affected users must re-bind Slack", cleared)
    op.create_unique_constraint(CONSTRAINT, "users", ["slack_user_id"])


def downgrade() -> None:
    op.drop_constraint(CONSTRAINT, "users", type_="unique")
