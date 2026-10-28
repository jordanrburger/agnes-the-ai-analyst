"""A note recorded with every workflow activation

Revision ID: 0423_workflow_activation_note
Revises: 0422_mcp_source_instructions
Create Date: 2026-10-28
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0423_workflow_activation_note"
down_revision: str | Sequence[str] | None = "0422_mcp_source_instructions"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("workflow_activations", sa.Column("note", sa.Text(), nullable=True))
    op.create_check_constraint(
        "ck_workflow_activations_note_length", "workflow_activations", "char_length(note) <= 500"
    )


def downgrade() -> None:
    op.drop_constraint("ck_workflow_activations_note_length", "workflow_activations", type_="check")
    op.drop_column("workflow_activations", "note")
