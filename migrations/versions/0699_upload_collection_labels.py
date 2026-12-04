"""Use collection names in legacy uploaded table descriptions.

Revision ID: 0699_upload_collection_labels
Revises: 0696_user_agent_admin_tools, 0698_agent_flags
"""

import sqlalchemy as sa
from alembic import op

from src.registry_view_name import collection_label, renamed_upload_description

revision = "0699_upload_collection_labels"
down_revision = ("0696_user_agent_admin_tools", "0698_agent_flags")
branch_labels = None
depends_on = None


def upgrade() -> None:
    if op.get_context().as_sql:
        raise RuntimeError("The upload description backfill requires a live Postgres database.")
    bind = op.get_bind()
    rows = bind.execute(
        sa.text(
            """SELECT t.id, t.description, c.id AS collection_id, c.name AS collection_name
               FROM table_registry AS t
               JOIN file_corpora AS c ON c.id = t.bucket
               WHERE t.source_type = 'collection'
                 AND t.description ~ '^Uploaded file .* in collection col_[0-9a-f]{16}$'"""
        )
    ).mappings()
    updates = []
    for row in rows:
        collection_id = row["collection_id"]
        label = collection_label(row["collection_name"], collection_id)
        renamed = renamed_upload_description(row["description"], (collection_id,), label)
        if renamed is not None:
            updates.append({"id": row["id"], "original": row["description"], "description": renamed})
    if updates:
        bind.execute(
            sa.text(
                """UPDATE table_registry
                   SET description = :description
                   WHERE id = :id AND description = :original"""
            ),
            updates,
        )


def downgrade() -> None:
    pass
