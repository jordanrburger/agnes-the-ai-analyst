"""sharepoint chat marks: a sticky unknown record for a chat turn whose mark could not be written

Revision ID: 0307_sharepoint_chat_marks
Revises: 0305_sp_binding_corpus_id
Create Date: 2026-10-13
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0307_sharepoint_chat_marks"
down_revision: str | Sequence[str] | None = "0305_sp_binding_corpus_id"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_TABLE = "sp_content_dependencies"
_CHECK = "ck_sp_content_dependencies_record_kind"


def upgrade() -> None:
    op.drop_constraint(_CHECK, _TABLE, type_="check")
    op.create_check_constraint(_CHECK, _TABLE, "record_kind IN ('legacy', 'none', 'file', 'unknown')")


def downgrade() -> None:
    op.execute(f"DELETE FROM {_TABLE} WHERE record_kind = 'unknown'")
    op.drop_constraint(_CHECK, _TABLE, type_="check")
    op.create_check_constraint(_CHECK, _TABLE, "record_kind IN ('legacy', 'none', 'file')")
