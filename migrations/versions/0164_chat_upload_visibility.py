"""chat_uploads — per-chat visibility for uploaded files (TEAG-212).

An upload previously landed in one flat per-user directory
(``app/chat/workdir.py::user_uploads_dir``) with nothing tying it to the chat
it was attached in, so every delivery path (the sandbox tarball and the
mid-conversation turn channel) pulled newest-first from the whole pool into
EVERY chat that user has, including unrelated running ones — a file uploaded
in one conversation leaked into another's sandbox.

This table does not change where the file lives on disk (still one flat
directory, one physical file per name) — it scopes DELIVERY: ``owner_chat_id``
is the chat the file was uploaded into, and ``visible_chat_ids`` is the set
of chats allowed to see it. It starts as ``[owner_chat_id]`` and grows only
via an explicit "attach an existing upload" action (``POST
/api/chat/uploads/{id}/attach``) — never automatically.

PG-ONLY (A3 PG-first ratchet): Alembic is the only schema step, no
``_vN_to_v(N+1)`` in ``src/db.py``.

Revision ID: 0164_chat_upload_visibility
Revises: 0163_artifact_code_review_reruns
Create Date: 2026-09-24
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision: str = "0164_chat_upload_visibility"
down_revision: str | None = "0163_artifact_code_review_reruns"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_TABLE = "chat_uploads"


def upgrade() -> None:
    bind = op.get_bind()
    existing = set(sa.inspect(bind).get_table_names())
    if _TABLE in existing:
        return
    op.create_table(
        _TABLE,
        sa.Column("id", sa.String(), primary_key=True),
        sa.Column("owner_email", sa.String(), nullable=False),
        sa.Column("owner_chat_id", sa.String(), nullable=True),
        sa.Column("filename", sa.String(), nullable=False),
        sa.Column("visible_chat_ids", JSONB(), nullable=False, server_default=sa.text("'[]'::jsonb")),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")
        ),
        sa.UniqueConstraint("owner_email", "filename", name="uq_chat_uploads_owner_filename"),
    )
    # The two read shapes: "is this file visible in chat X" (delivery
    # scoping, via the JSONB containment index) and "everything this user
    # owns" (the attach picker).
    op.create_index("ix_chat_uploads_owner", _TABLE, ["owner_email"])
    op.execute(f"CREATE INDEX ix_chat_uploads_visible_gin ON {_TABLE} USING GIN (visible_chat_ids)")


def downgrade() -> None:
    bind = op.get_bind()
    existing = set(sa.inspect(bind).get_table_names())
    if _TABLE not in existing:
        return
    op.drop_index("ix_chat_uploads_visible_gin", table_name=_TABLE)
    op.drop_index("ix_chat_uploads_owner", table_name=_TABLE)
    op.drop_table(_TABLE)
