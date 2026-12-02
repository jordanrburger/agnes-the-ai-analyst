from __future__ import annotations

from alembic import op

revision = "0636_outline_source_kind"
down_revision = "0635_session_facets_rule_version"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE artifact_revision_outlines ADD COLUMN IF NOT EXISTS source_kind text")
    op.execute("ALTER TABLE artifact_revision_outlines ADD COLUMN IF NOT EXISTS parser_settings jsonb")


def downgrade() -> None:
    op.execute("ALTER TABLE artifact_revision_outlines DROP COLUMN IF EXISTS parser_settings")
    op.execute("ALTER TABLE artifact_revision_outlines DROP COLUMN IF EXISTS source_kind")
