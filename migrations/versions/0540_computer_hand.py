from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0540_computer_hand"
down_revision: str | Sequence[str] | None = "0539_computers"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_COLUMNS = (
    ("held_by_user_id", sa.Text()),
    ("held_at", sa.DateTime(timezone=True)),
    ("hand_request_reason", sa.Text()),
    ("hand_request_session_id", sa.Text()),
    ("hand_requested_at", sa.DateTime(timezone=True)),
)


def upgrade() -> None:
    for name, kind in _COLUMNS:
        op.add_column("computers", sa.Column(name, kind, nullable=True))


def downgrade() -> None:
    for name, _ in reversed(_COLUMNS):
        op.drop_column("computers", name)
