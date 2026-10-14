"""sharepoint chat marks: a sticky unknown record kind, and a chat_delivery subject for memory given to a sandbox

Revision ID: 0311_sharepoint_chat_marks
Revises: 0306_artifact_follows_and_events
Create Date: 2026-10-13
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0311_sharepoint_chat_marks"
down_revision: str | Sequence[str] | None = "0306_artifact_follows_and_events"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_TABLE = "sp_content_dependencies"
_CHECK = "ck_sp_content_dependencies_record_kind"
_SUBJECT_CHECK = "ck_sp_content_dependencies_subject_kind"
_SUBJECTS = "'digest_version', 'memory_revision', 'agent_memory', 'chat_turn'"


def upgrade() -> None:
    op.drop_constraint(_CHECK, _TABLE, type_="check")
    op.create_check_constraint(_CHECK, _TABLE, "record_kind IN ('legacy', 'none', 'file', 'unknown')")
    op.drop_constraint(_SUBJECT_CHECK, _TABLE, type_="check")
    op.create_check_constraint(_SUBJECT_CHECK, _TABLE, f"subject_kind IN ({_SUBJECTS}, 'chat_delivery')")


def downgrade() -> None:
    op.execute(f"DELETE FROM {_TABLE} WHERE record_kind = 'unknown' OR subject_kind = 'chat_delivery'")
    op.drop_constraint(_SUBJECT_CHECK, _TABLE, type_="check")
    op.create_check_constraint(_SUBJECT_CHECK, _TABLE, f"subject_kind IN ({_SUBJECTS})")
    op.drop_constraint(_CHECK, _TABLE, type_="check")
    op.create_check_constraint(_CHECK, _TABLE, "record_kind IN ('legacy', 'none', 'file')")
