"""Chat uploads: one row per (owner, chat, filename), and where the bytes sit.

A user's uploads used to be unique on ``(owner_email, filename)`` with the
bytes at ``uploads/<filename>``, so the same file name uploaded in a second
chat replaced the first chat's file for every chat it was attached to. The
uniqueness is now per owning chat, and a ``storage`` column records the
on-disk layout: ``flat`` for every row that exists today
(``uploads/<filename>``), ``by_id`` for new uploads
(``uploads/.objects/<id>/<filename>``).

Revision ID: 0184_chat_upload_storage
Revises: 0183_artifact_search_reindex
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0184_chat_upload_storage"
down_revision: str | None = "0183_artifact_search_reindex"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_TABLE = "chat_uploads"
_OLD_UNIQUE = "uq_chat_uploads_owner_filename"
_NEW_UNIQUE = "uq_chat_uploads_owner_chat_filename"


def upgrade() -> None:
    inspector = sa.inspect(op.get_bind())
    if _TABLE not in inspector.get_table_names():
        return
    columns = {c["name"] for c in inspector.get_columns(_TABLE)}
    if "storage" not in columns:
        op.add_column(_TABLE, sa.Column("storage", sa.String(), nullable=False, server_default="flat"))
    if _OLD_UNIQUE in {c["name"] for c in inspector.get_unique_constraints(_TABLE)}:
        op.drop_constraint(_OLD_UNIQUE, _TABLE, type_="unique")
    if _NEW_UNIQUE not in {i["name"] for i in inspector.get_indexes(_TABLE)}:
        op.create_index(_NEW_UNIQUE, _TABLE, ["owner_email", "owner_chat_id", "filename"], unique=True)


def downgrade() -> None:
    inspector = sa.inspect(op.get_bind())
    if _TABLE not in inspector.get_table_names():
        return
    if "storage" in {c["name"] for c in inspector.get_columns(_TABLE)}:
        by_id = op.get_bind().execute(sa.text(f"SELECT count(*) FROM {_TABLE} WHERE storage = 'by_id'")).scalar_one()
        if by_id:
            raise RuntimeError(
                f"{by_id} chat upload(s) are stored by id under uploads/.objects/<id>/ and would be unreadable "
                "at the flat path the previous schema assumes; delete or re-upload them before downgrading"
            )
    if _NEW_UNIQUE in {i["name"] for i in inspector.get_indexes(_TABLE)}:
        op.drop_index(_NEW_UNIQUE, table_name=_TABLE)
    op.execute(
        sa.text(
            f"""
            DELETE FROM {_TABLE} older
             USING {_TABLE} newer
             WHERE older.owner_email = newer.owner_email
               AND older.filename = newer.filename
               AND (older.created_at, older.id) < (newer.created_at, newer.id)
            """
        )
    )
    if _OLD_UNIQUE not in {c["name"] for c in inspector.get_unique_constraints(_TABLE)}:
        op.create_unique_constraint(_OLD_UNIQUE, _TABLE, ["owner_email", "filename"])
    if "storage" in {c["name"] for c in inspector.get_columns(_TABLE)}:
        op.drop_column(_TABLE, "storage")
