"""brief_document_subject: a brief can be about one document

Revision ID: 0724_brief_document_subject
Revises: 0723_artifact_query_timing
Create Date: 2026-12-02
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0724_brief_document_subject"
down_revision: str | Sequence[str] | None = "0723_artifact_query_timing"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

NAME = "ck_memory_signal_placements_subject_kind"
TABLE = "memory_signal_placements"


def upgrade() -> None:
    op.drop_constraint(NAME, TABLE, type_="check")
    op.create_check_constraint(
        NAME, TABLE, "subject_kind IS NULL OR subject_kind IN ('existing_table', 'new_table', 'access', 'document')"
    )


def downgrade() -> None:
    op.execute(f"UPDATE {TABLE} SET subject_kind = 'existing_table' WHERE subject_kind = 'document'")
    op.drop_constraint(NAME, TABLE, type_="check")
    op.create_check_constraint(
        NAME, TABLE, "subject_kind IS NULL OR subject_kind IN ('existing_table', 'new_table', 'access')"
    )
