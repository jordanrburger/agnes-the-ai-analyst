"""directory absences view: the people the People page lists, no one else

Revision ID: 0694_absences_view_people
Revises: 0693_directory_absences_view
Create Date: 2026-11-30
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0694_absences_view_people"
down_revision: str | Sequence[str] | None = "0693_directory_absences_view"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

PEOPLE_POPULATION = """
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
  LEFT JOIN users u
    ON lower(u.email) = lower(p.primary_email) AND COALESCE(u.kind, 'human') NOT IN ('service', 'system')
  LEFT JOIN user_org_attributes o ON o.email = lower(p.primary_email)
 WHERE o.email IS NOT NULL
    OR (u.id IS NOT NULL AND u.deactivated_at IS NULL AND u.active IS NOT FALSE)
"""

EVERY_DIRECTORY_PERSON = """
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
    op.execute(PEOPLE_POPULATION)


def downgrade() -> None:
    op.execute(EVERY_DIRECTORY_PERSON)
