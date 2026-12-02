"""directory absences: a read-only view behind the agnes_absences internal table

Revision ID: 0693_directory_absences_view
Revises: 0692_session_claude_account
Create Date: 2026-11-28
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0693_directory_absences_view"
down_revision: str | Sequence[str] | None = "0692_session_claude_account"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

VIEW = """
CREATE OR REPLACE VIEW directory_absences_view AS
SELECT DISTINCT
       lower(p.primary_email) AS email,
       COALESCE(NULLIF(btrim(u.name), ''), NULLIF(btrim(o.name), '')) AS name,
       a.start_date,
       a.end_date,
       a.start_half_day,
       a.end_half_day
  FROM directory_absences a
  JOIN directory_people p ON p.id = a.person_id
  LEFT JOIN users u ON u.id = p.user_id
  LEFT JOIN user_org_attributes o ON o.email = lower(p.primary_email)
"""


def upgrade() -> None:
    op.execute(VIEW)


def downgrade() -> None:
    op.execute("DROP VIEW IF EXISTS directory_absences_view")
