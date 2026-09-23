"""artifacts — a user's default watch channel.

"Watch" on a row of the artifacts list asks for a channel the first time and
reuses it afterwards. That needs the reuse target recorded:
``artifact_watch_channels.is_default``, at most one TRUE per user (a partial
unique index — the service flips the old default off and the new one on in
one transaction). Existing channels: each user's oldest becomes the default,
so a reader who already set up a channel is not asked again.

PG-ONLY (A3 PG-first ratchet): Alembic is the only schema step, no
``_vN_to_v(N+1)`` in ``src/db.py``.

Revision ID: 0155_artifact_watch_default
Revises: 0154_artifact_watches
Create Date: 2026-09-23
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0155_artifact_watch_default"
down_revision: str | None = "0154_artifact_watches"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_CHANNELS = "artifact_watch_channels"
_INDEX = "uq_artifact_watch_channels_default"


def upgrade() -> None:
    bind = op.get_bind()
    if _CHANNELS not in set(sa.inspect(bind).get_table_names()):
        return
    if "is_default" not in {c["name"] for c in sa.inspect(bind).get_columns(_CHANNELS)}:
        op.add_column(_CHANNELS, sa.Column("is_default", sa.Boolean(), nullable=False, server_default=sa.text("false")))
        op.execute(
            sa.text(
                f"UPDATE {_CHANNELS} c SET is_default = TRUE WHERE c.id = ("
                f"SELECT c2.id FROM {_CHANNELS} c2 WHERE c2.user_id = c.user_id ORDER BY c2.created_at, c2.id LIMIT 1)"
            )
        )
    op.create_index(
        _INDEX,
        _CHANNELS,
        ["user_id"],
        unique=True,
        postgresql_where=sa.text("is_default"),
        if_not_exists=True,
    )


def downgrade() -> None:
    bind = op.get_bind()
    if _CHANNELS not in set(sa.inspect(bind).get_table_names()):
        return
    op.drop_index(_INDEX, table_name=_CHANNELS, if_exists=True)
    if "is_default" in {c["name"] for c in sa.inspect(bind).get_columns(_CHANNELS)}:
        op.drop_column(_CHANNELS, "is_default")
