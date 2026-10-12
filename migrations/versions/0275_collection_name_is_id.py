"""collection table registrations use the physical table id as their name

Revision ID: 0275_collection_name_is_id
Revises: 0274_agent_memory_client_session
Create Date: 2026-10-12
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0275_collection_name_is_id"
down_revision: str | Sequence[str] | None = "0274_agent_memory_client_session"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


RENAMABLE = """
    t.source_type = 'collection'
    AND t.name <> t.id
    AND NOT EXISTS (SELECT 1 FROM table_registry o WHERE o.name = t.id AND o.id <> t.id)
"""


def upgrade() -> None:
    op.execute(
        sa.text(
            f"""UPDATE metric_definitions AS m
               SET table_name = t.id
               FROM table_registry t
               WHERE {RENAMABLE}
                 AND m.table_name = t.name
                 AND (SELECT count(*) FROM table_registry n WHERE n.name = t.name) = 1"""
        )
    )
    op.execute(
        sa.text(
            f"""UPDATE metric_definitions AS m
               SET tables = array_replace(m.tables, t.name, t.id)
               FROM table_registry t
               WHERE {RENAMABLE}
                 AND m.tables IS NOT NULL
                 AND t.name = ANY(m.tables)
                 AND (SELECT count(*) FROM table_registry n WHERE n.name = t.name) = 1"""
        )
    )
    op.execute(
        sa.text(
            f"""UPDATE table_registry AS t
               SET name = t.id,
                   description = CASE
                       WHEN t.description LIKE 'Uploaded file in collection %'
                       THEN 'Uploaded file ' || t.name || substr(t.description, length('Uploaded file') + 1)
                       ELSE t.description
                   END
               WHERE {RENAMABLE}"""
        )
    )


def downgrade() -> None:
    pass
