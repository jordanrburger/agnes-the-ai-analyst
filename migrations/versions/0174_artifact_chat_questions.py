"""artifacts — an Editor's suggested questions for "Ask Agnes" (issue #2983).

One new column on ``artifacts``: ``chat_suggested_questions`` (JSONB, a
list of short strings, NULL when none are set). An artifact's Editor writes
a few questions a reader would ask; the companion page
(``/artifacts/{ref}/ask``) and a "Discuss in Agnes" conversation
(``/chat?artifact=…``) offer them as one-click chips until the conversation
has its first message. Validated by ``ArtifactsService.update_settings``
(at most five, 1-200 characters each after trimming, no newlines, deduped);
the column itself carries no constraint beyond the type.

PG-ONLY (A3 PG-first ratchet — ``CLAUDE.md`` -> "Dual-backend discipline"):
Alembic is the only schema step, no ``_vN_to_v(N+1)`` in ``src/db.py``.

Revision ID: 0174_artifact_chat_questions
Revises: 0173_artifact_reader_menu_hidden
Create Date: 2026-09-28
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0174_artifact_chat_questions"
down_revision: str | None = "0173_artifact_reader_menu_hidden"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_COLUMN = "chat_suggested_questions"


def upgrade() -> None:
    bind = op.get_bind()
    insp = sa.inspect(bind)
    if "artifacts" not in set(insp.get_table_names()):
        return
    existing = {c["name"] for c in insp.get_columns("artifacts")}
    if _COLUMN not in existing:
        op.add_column("artifacts", sa.Column(_COLUMN, postgresql.JSONB(), nullable=True))


def downgrade() -> None:
    bind = op.get_bind()
    insp = sa.inspect(bind)
    if "artifacts" not in set(insp.get_table_names()):
        return
    existing = {c["name"] for c in insp.get_columns("artifacts")}
    if _COLUMN in existing:
        op.drop_column("artifacts", _COLUMN)
