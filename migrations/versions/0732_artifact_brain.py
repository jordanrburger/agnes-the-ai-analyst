from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0732_artifact_brain"
down_revision: str | Sequence[str] | None = "0731_ontology_draft_auto"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("artifacts", sa.Column("brain_state", sa.String(), nullable=True))
    op.add_column("artifacts", sa.Column("brain_changed_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("artifacts", sa.Column("brain_changed_by", sa.String(), nullable=True))
    op.add_column("artifacts", sa.Column("brain_domain_id", sa.String(), nullable=True))
    op.create_check_constraint(
        "ck_artifacts_brain_state", "artifacts", "brain_state IN ('added', 'declined')"
    )
    op.create_index(
        "ix_artifacts_brain_added",
        "artifacts",
        ["brain_state"],
        postgresql_where=sa.text("brain_state = 'added'"),
    )


def downgrade() -> None:
    op.drop_index("ix_artifacts_brain_added", table_name="artifacts")
    op.drop_constraint("ck_artifacts_brain_state", "artifacts", type_="check")
    op.drop_column("artifacts", "brain_domain_id")
    op.drop_column("artifacts", "brain_changed_by")
    op.drop_column("artifacts", "brain_changed_at")
    op.drop_column("artifacts", "brain_state")
