from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0467_home_pin_kind"
down_revision: str | Sequence[str] | None = "0466_artifact_space_rename"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "home_pins", sa.Column("kind", sa.String(), server_default=sa.text("'artifact'"), nullable=False)
    )
    op.create_check_constraint("ck_home_pins_kind", "home_pins", "kind IN ('artifact', 'usage')")


def downgrade() -> None:
    op.execute("DELETE FROM home_pins WHERE kind <> 'artifact'")
    op.drop_constraint("ck_home_pins_kind", "home_pins", type_="check")
    op.drop_column("home_pins", "kind")
