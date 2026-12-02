"""Directory absences: who is away, imported per source for a window around today.

Revision ID: 0627_directory_absences
Revises: 0626_data_app_job_params
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0627_directory_absences"
down_revision: str | None = "0626_data_app_job_params"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE directory_absences (
            source varchar NOT NULL,
            person_id varchar NOT NULL REFERENCES directory_people (id) ON DELETE CASCADE,
            start_date date NOT NULL,
            end_date date NOT NULL,
            start_half_day boolean NOT NULL DEFAULT false,
            end_half_day boolean NOT NULL DEFAULT false,
            created_at timestamptz NOT NULL DEFAULT now(),
            imported_at timestamptz NOT NULL DEFAULT now(),
            PRIMARY KEY (source, person_id, start_date, end_date),
            CONSTRAINT ck_directory_absences_dates CHECK (end_date >= start_date)
        )
        """
    )
    op.execute("CREATE INDEX ix_directory_absences_person_id ON directory_absences (person_id)")
    op.execute("CREATE INDEX ix_directory_absences_end_date ON directory_absences (end_date)")


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS directory_absences")
