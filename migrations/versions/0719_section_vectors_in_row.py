"""artifact_search_sections.embedding: keep the vector in its row (storage MAIN)

Revision ID: 0719_section_vectors_in_row
Revises: 0718_session_event_telemetry_row
Create Date: 2026-12-02
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0719_section_vectors_in_row"
down_revision: str | Sequence[str] | None = "0718_session_event_telemetry_row"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_SET_STORAGE = """
DO $$
BEGIN
    IF (
        SELECT format_type(a.atttypid, a.atttypmod) FROM pg_attribute a
        WHERE a.attrelid = to_regclass('artifact_search_sections') AND a.attname = 'embedding'
        AND NOT a.attisdropped
    ) LIKE 'vector%' THEN
        ALTER TABLE artifact_search_sections ALTER COLUMN embedding SET STORAGE {storage};
    END IF;
END $$
"""


def upgrade() -> None:
    op.execute(_SET_STORAGE.format(storage="MAIN"))


def downgrade() -> None:
    op.execute(_SET_STORAGE.format(storage="EXTERNAL"))
