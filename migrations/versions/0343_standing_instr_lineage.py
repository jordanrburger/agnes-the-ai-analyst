from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0343_standing_instr_lineage"
down_revision: str | None = "0342_standing_instructions"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("standing_instructions", sa.Column("legacy_rule_id", sa.String(), nullable=True))
    op.execute(
        "UPDATE standing_instructions i SET legacy_rule_id = r.legacy_rule_id "
        "FROM standing_instruction_revisions r "
        "WHERE r.id = i.current_revision_id AND r.legacy_rule_id IS NOT NULL"
    )


def downgrade() -> None:
    op.drop_column("standing_instructions", "legacy_rule_id")
