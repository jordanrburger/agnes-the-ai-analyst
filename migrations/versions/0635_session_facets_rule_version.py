"""session_facets.reconcile_version and agnes_release: what produced the verdict

Revision ID: 0635_session_facets_rule_version
Revises: 0634_artifact_section_templates
Create Date: 2026-11-23
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0635_session_facets_rule_version"
down_revision: str | Sequence[str] | None = "0634_artifact_section_templates"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("session_facets", sa.Column("reconcile_version", sa.Integer(), nullable=True))
    op.add_column("session_facets", sa.Column("agnes_release", sa.String(), nullable=True))


def downgrade() -> None:
    op.drop_column("session_facets", "agnes_release")
    op.drop_column("session_facets", "reconcile_version")
