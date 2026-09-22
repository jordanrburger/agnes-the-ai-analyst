"""artifacts — personal tags (private per-user labels on artifacts).

``artifact_user_tags`` holds one row per ``(user, artifact, tag)``. A tag is
PRIVATE to the user who set it: nobody else ever reads another user's rows,
and the artifact's owner does not see the labels its readers file it under.
Tags let an author who publishes dozens of artifacts a day keep order in
the ``/artifacts`` list, where they act as folders and as a search term.

Both foreign keys cascade: purging an artifact or deleting an account drops
the labels with it, so a tag never outlives what it labels.

PG-ONLY (A3 PG-first ratchet): Alembic is the only schema step, no
``_vN_to_v(N+1)`` in ``src/db.py``.

Revision ID: 0125_artifact_user_tags
Revises: 0124_artifacts_snapshot_attempts
Create Date: 2026-09-22
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0125_artifact_user_tags"
down_revision: str | None = "0124_artifacts_snapshot_attempts"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_TABLE = "artifact_user_tags"
_TAG_INDEX = "ix_artifact_user_tags_user_tag"


def upgrade() -> None:
    bind = op.get_bind()
    if _TABLE in set(sa.inspect(bind).get_table_names()):
        return
    op.create_table(
        _TABLE,
        sa.Column("user_id", sa.String(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("publication_id", sa.String(), sa.ForeignKey("publications.id", ondelete="CASCADE"), nullable=False),
        sa.Column("tag", sa.String(), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")
        ),
        sa.PrimaryKeyConstraint("user_id", "publication_id", "tag"),
    )
    # "my artifacts tagged X" is the folder read; the PK already serves
    # "my tags on this artifact".
    op.create_index(_TAG_INDEX, _TABLE, ["user_id", "tag"])


def downgrade() -> None:
    bind = op.get_bind()
    if _TABLE in set(sa.inspect(bind).get_table_names()):
        op.drop_index(_TAG_INDEX, table_name=_TABLE)
        op.drop_table(_TABLE)
