from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0471_home_pin_metric_kind"
down_revision: str | Sequence[str] | None = "0470_issue_comment_author_team"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.drop_constraint("ck_home_pins_kind", "home_pins", type_="check")
    op.create_check_constraint("ck_home_pins_kind", "home_pins", "kind IN ('artifact', 'usage', 'metric')")


def downgrade() -> None:
    op.execute("DELETE FROM home_pins WHERE kind = 'metric'")
    op.drop_constraint("ck_home_pins_kind", "home_pins", type_="check")
    op.create_check_constraint("ck_home_pins_kind", "home_pins", "kind IN ('artifact', 'usage')")
